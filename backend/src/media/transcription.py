"""Transcription helpers for the video pipeline."""

from types import SimpleNamespace
from typing import Any, Callable
import importlib.util
import io
import os
import threading
from typing import Dict
from typing import List
from typing import Optional
from pathlib import Path
import assemblyai as aai
from ..config import get_config
import httpx
import json
import re
import subprocess
import time
from .common import (
    ANALYSIS_LONG_UTTERANCE_MAX_DURATION_MS,
    ANALYSIS_LONG_UTTERANCE_MAX_WORDS,
    ANALYSIS_SEGMENT_MAX_DURATION_MS,
    ANALYSIS_SEGMENT_MAX_WORDS,
    ANALYSIS_SEGMENT_MIN_WORDS,
    ANALYSIS_UTTERANCE_SPLIT_THRESHOLD_MS,
    ANALYSIS_UTTERANCE_SPLIT_THRESHOLD_WORDS,
    TRANSCRIPT_CACHE_SCHEMA_VERSION,
    _WHISPER_AVAILABLE,
    _WHISPER_MODEL_CACHE,
    _whisper,
    logger,
)
from . import cloud_transcription
from .ffmpeg import (
    ffprobe_duration,
    run_ffmpeg_command,
    select_audio_stream_index,
)


def _prepare_audio_for_transcription(video_path: Path) -> Path:
    """Extract a compact audio-only file for transcription."""
    audio_path = video_path.with_name(f"{video_path.stem}.transcription.mp3")
    if audio_path.exists() and audio_path.stat().st_size > 0:
        return audio_path

    # Transcribe the same track the renderer cuts, not ffmpeg's implicit pick.
    audio_stream = select_audio_stream_index(video_path)
    command = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        *(["-map", f"0:a:{audio_stream}"] if audio_stream is not None else []),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "64k",
        str(audio_path),
    ]
    try:
        result = run_ffmpeg_command(command, timeout=900)
    except FileNotFoundError:
        logger.warning(
            "ffmpeg is not available; falling back to source video for transcription"
        )
        return video_path

    if result.returncode != 0 or not audio_path.exists() or audio_path.stat().st_size == 0:
        logger.warning(
            "Failed to extract transcription audio with ffmpeg; falling back to source video"
        )
        return video_path

    logger.info(
        "Prepared transcription audio: %s (%.2f MB)",
        audio_path,
        audio_path.stat().st_size / (1024 * 1024),
    )
    return audio_path


# Account-level failures (bad key, no balance, rate limit, outage) that another
# AssemblyAI account may not share. They are raised before a job exists, so
# trying the next key cannot pay for the same transcript twice.
_ASSEMBLYAI_FALLBACK_STATUS_CODES = {401, 402, 403, 429, 500, 502, 503, 504}


def _assemblyai_api_keys(runtime_config) -> List[Optional[str]]:
    """The primary key followed by ASSEMBLY_AI_FALLBACK_API_KEYS, without repeats."""
    keys = [
        runtime_config.assembly_ai_api_key,
        *(getattr(runtime_config, "assembly_ai_fallback_api_keys", None) or []),
    ]
    return list(dict.fromkeys(key for key in keys if key)) or [None]


def _submit_and_wait_for_assemblyai_transcript(
    transcriber,
    media_path: Path,
    config_obj,
    timeout_seconds: int,
):
    """Submit a transcript job and poll with a total timeout."""
    # Uploads are safe to retry: they do not create a paid transcript. Keep the
    # transcript POST outside this loop because a timeout may hide its success.
    for attempt in range(1, 4):
        try:
            audio_url = transcriber.upload_file(str(media_path))
            break
        except httpx.TransportError:
            if attempt == 3:
                raise
            logger.warning("AssemblyAI audio upload failed; retrying upload (%s/3)", attempt)
            time.sleep(2.0)
    submitted = transcriber.submit(audio_url, config=config_obj)
    if not submitted.id:
        raise RuntimeError("AssemblyAI did not return a transcript ID")

    logger.info("AssemblyAI transcript submitted: %s", submitted.id)
    deadline = time.monotonic() + timeout_seconds
    next_log_at = 0.0
    consecutive_timeouts = 0

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(
                f"AssemblyAI transcript {submitted.id} did not complete within {timeout_seconds}s"
            )
        # The SDK poller uses the upload timeout (often 900s) for every GET.
        # Bound each poll without changing the shared client's timeout.
        try:
            response = submitted._client.http_client.get(  # noqa: SLF001
                f"{aai.api.ENDPOINT_TRANSCRIPT}/{submitted.id}",
                timeout=min(30.0, remaining),
            )
            response.raise_for_status()
            response = aai.types.TranscriptResponse(**response.json())
            consecutive_timeouts = 0
        except httpx.TimeoutException:
            consecutive_timeouts += 1
            if consecutive_timeouts >= 3:
                raise TimeoutError("AssemblyAI status polling timed out repeatedly") from None
            logger.warning("AssemblyAI status polling timed out; retrying the existing transcript")
            time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
            continue
        transcript = aai.Transcript.from_response(
            client=submitted._client,  # noqa: SLF001
            response=response,
        )

        if transcript.status in (
            aai.TranscriptStatus.completed,
            aai.TranscriptStatus.error,
        ):
            return transcript

        now = time.monotonic()
        if now >= deadline:
            raise TimeoutError(
                f"AssemblyAI transcript {submitted.id} did not complete within {timeout_seconds}s"
            )

        if now >= next_log_at:
            logger.info(
                "AssemblyAI transcript %s still %s",
                submitted.id,
                transcript.status,
            )
            next_log_at = now + 30

        time.sleep(min(aai.settings.polling_interval, max(0.0, deadline - now)))


def _assemblyai_speech_models_value(speech_model: str) -> List[str]:
    """Map a model alias to the AssemblyAI ``speech_models`` list.

    AssemblyAI deprecated the singular ``speech_model`` parameter server-side;
    requests now require ``speech_models`` (a priority-ordered list) accepting
    only ``universal-3-pro`` and ``universal-2``. Legacy aliases are mapped
    onto those: fast/cheap mode prefers ``universal-2``; everything else uses
    ``universal-3-pro`` with ``universal-2`` as a fallback.
    """
    normalized = (speech_model or "universal").strip().lower()
    if normalized in {"nano", "universal-2"}:
        return ["universal-2"]
    # "best", "universal", "universal-3-pro", slam variants, and anything else
    # default to the highest-quality model with a cheaper fallback.
    return ["universal-3-pro", "universal-2"]


# One Whisper model is shared by every thread, and it is not safe to run at once:
# each transcribe hangs its key/value cache and word-timing hooks on the model's
# own layers, so two at a time mix their tensors (NaN logits, "cannot reshape
# tensor of 0 elements") and can bring the whole worker down (the live worker
# transcribes 3 pieces at once). Loading and transcribing take turns.
_whisper_lock = threading.Lock()


class FastWhisper:
    """Whisper on CTranslate2 (faster-whisper, int8), answering like openai-whisper's model.

    On the same CPU, "small" here takes as long as openai-whisper's "base" and less memory,
    with about half the wrong words in Portuguese.
    """

    def __init__(self, model_name: str):
        from faster_whisper import WhisperModel

        logical = os.cpu_count() or 4
        self._model = WhisperModel(
            download_fast_whisper(model_name),
            device="cpu",
            compute_type="int8",
            cpu_threads=min(8, max(4, logical // 2)),
        )

    def transcribe(self, audio: Any, **options: Any) -> Dict[str, Any]:
        if isinstance(audio, str):
            # Our ffmpeg reads it: faster-whisper's own reader breaks on newer PyAV versions.
            audio = _load_audio_part(Path(audio), 0.0, None)
        # One guess per window: five take 1.5x as long for about 1% fewer wrong words.
        # Music and shouting leave Whisper unsure, and by default it hears the window again up to
        # five more times, five guesses each: one second try is enough, in about half the time.
        options = {"beam_size": 1, "best_of": 1, "temperature": [0.0, 0.4], **options}
        found, info = self._model.transcribe(audio, **options)
        on_progress = getattr(_whisper_progress, "callback", None)
        segments = []
        for segment in found:  # a generator: the work happens here
            segments.append(self._as_dict(segment))
            if on_progress and info.duration:
                on_progress(min(1.0, float(segment.end) / info.duration))
        try:
            segments = self._fill_skipped(audio, segments, {**options, "language": info.language})
        except Exception:
            logger.warning("Could not look for skipped speech", exc_info=True)
        if on_progress:
            on_progress(1.0)
        return {"segments": segments, "text": "".join(s["text"] for s in segments), "language": info.language}

    @staticmethod
    def _as_dict(segment: Any) -> Dict[str, Any]:
        return {
            "start": float(segment.start),
            "end": float(segment.end),
            "text": segment.text,
            "no_speech_prob": float(segment.no_speech_prob),
            "avg_logprob": float(segment.avg_logprob),
            "words": [
                {
                    "word": word.word, "start": float(word.start), "end": float(word.end),
                    "probability": float(word.probability),
                }
                for word in segment.words or []
            ],
        }

    def _fill_skipped(self, audio: Any, segments: List[Dict[str, Any]], options: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Whisper now and then drops up to 30 s of clear speech, depending on where its
        window falls. A hole with a voice in it is transcribed again, on its own."""
        from faster_whisper.vad import get_speech_timestamps

        length = len(audio) / WHISPER_SAMPLE_RATE
        holes, heard = [], 0.0
        for start, end in [(s["start"], s["end"]) for s in segments] + [(length, length)]:
            if start - heard >= WHISPER_HOLE_SECONDS:
                holes.append((heard, start))
            heard = max(heard, end)
        filled = []
        for start, end in holes:
            piece = audio[int(start * WHISPER_SAMPLE_RATE):int(end * WHISPER_SAMPLE_RATE)]
            voice = sum(s["end"] - s["start"] for s in get_speech_timestamps(piece)) / WHISPER_SAMPLE_RATE
            if voice < WHISPER_HOLE_VOICE_SECONDS:
                continue
            found = [_shift_segment(self._as_dict(s), start) for s in self._model.transcribe(piece, **options)[0]]
            logger.info("Whisper skipped %.0f-%.0f s; read again: %d line(s)", start, end, len(found))
            filled.extend(found)
        return sorted(segments + filled, key=lambda s: s["start"]) if filled else segments


def fast_whisper_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _uses_fast_whisper() -> bool:
    return getattr(get_config(), "whisper_engine", "openai") == "faster" and fast_whisper_available()


def whisper_needs_download(runtime_config: Any) -> bool:
    """The first video on this PC's Whisper: its model is not here yet."""
    return _uses_fast_whisper() and fast_whisper_folder(runtime_config.whisper_model) is None


def fast_whisper_folder(model_name: str) -> Optional[str]:
    """Where the model is on this PC; None when it still has to be downloaded."""
    from faster_whisper.utils import download_model

    try:
        return download_model(model_name, local_files_only=True)
    except Exception:
        return None


def download_fast_whisper(model_name: str, on_download: Optional[Callable[[float], None]] = None) -> str:
    """The model's folder, downloading it the first time (about 480 MB for "small")."""
    folder = fast_whisper_folder(model_name)
    if folder:
        return folder
    import huggingface_hub
    from faster_whisper.utils import _MODELS
    from tqdm.auto import tqdm

    done = {"bytes": 0, "total": 0}

    class DownloadBar(tqdm):  # type: ignore[misc, valid-type]
        """Adds up the files' bytes for the page, printing nothing."""

        def __init__(self, *args: Any, **kwargs: Any):
            kwargs.pop("name", None)
            kwargs.update(disable=False, file=io.StringIO())
            super().__init__(*args, **kwargs)
            self._report()

        def update(self, n: float = 1) -> Any:
            result = super().update(n)
            self._report()
            return result

        def _report(self) -> None:
            # Only the big file counts: the others are a few kB, and one bar counts files.
            total = self.total or 0
            if self.unit != "B" or total < 50_000_000 or not on_download:
                return
            done["bytes"], done["total"] = max(done["bytes"], self.n), total
            try:
                on_download(min(1.0, done["bytes"] / total))
            except Exception:
                logger.debug("Download progress callback failed", exc_info=True)

    logger.info("Downloading Whisper model: %s", model_name)
    try:
        return huggingface_hub.snapshot_download(
            _MODELS.get(model_name, model_name),
            allow_patterns=["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"],
            tqdm_class=DownloadBar,
        )
    except Exception as exc:
        logger.warning("Could not download Whisper %s: %s", model_name, exc)
        raise RuntimeError(
            "Não foi possível baixar o transcritor do Kortes. Confira a internet e clique em Retomar."
        ) from exc


def _get_whisper_model(model_name: str = "base"):
    """Load and cache a Whisper model by name."""
    if _uses_fast_whisper():
        with _whisper_lock:
            key = f"faster:{model_name}"
            if key not in _WHISPER_MODEL_CACHE:
                logger.info("Loading Whisper model: %s (faster-whisper)", model_name)
                _WHISPER_MODEL_CACHE[key] = FastWhisper(model_name)
            return _WHISPER_MODEL_CACHE[key]
    if not _WHISPER_AVAILABLE:
        raise RuntimeError(
            "Whisper is not installed. Install it with: uv add openai-whisper"
        )
    with _whisper_lock:
        if model_name not in _WHISPER_MODEL_CACHE:
            logger.info("Loading Whisper model: %s", model_name)
            _WHISPER_MODEL_CACHE[model_name] = _whisper.load_model(model_name)
        return _WHISPER_MODEL_CACHE[model_name]


# Whisper reports how far it got through a tqdm bar. A bar of our own reads it
# and hands the share done to the callback of the thread transcribing (the
# live worker runs several transcriptions at once, each with its own).
_whisper_progress = threading.local()


def _install_whisper_progress_bar() -> None:
    try:
        # The module itself: ``whisper.transcribe`` is also the name of its function.
        whisper_transcribe = importlib.import_module("whisper.transcribe")
    except Exception:
        return
    base = whisper_transcribe.tqdm.tqdm
    if getattr(base, "_kortes_progress", False):
        return

    class ProgressBar(base):  # type: ignore[misc, valid-type]
        _kortes_progress = True

        def __init__(self, *args, **kwargs):
            self._on_progress = getattr(_whisper_progress, "callback", None)
            if self._on_progress:
                # Count frames even when Whisper hides its bar, without printing it.
                kwargs["disable"] = False
                kwargs["file"] = io.StringIO()
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            result = super().update(n)
            if self._on_progress and self.total:
                try:
                    self._on_progress(min(1.0, self.n / self.total))
                except Exception:
                    logger.debug("Whisper progress callback failed", exc_info=True)
            return result

    whisper_transcribe.tqdm = SimpleNamespace(tqdm=ProgressBar)


def transcribe_with_whisper(
    video_path: Path,
    model_name: str = "base",
    language: Optional[str] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Dict[str, Any]:
    """Transcribe video using local Whisper with word-level timestamps.

    ``language`` None lets Whisper detect it; AssemblyAI-style codes such as
    ``en_us`` are reduced to the ISO 639-1 base Whisper expects.
    ``on_progress`` gets the share of the audio done (0-1) as Whisper goes.
    """
    audio_path = _prepare_audio_for_transcription(video_path)
    model = _get_whisper_model(model_name)
    whisper_language = language.split("_", 1)[0] if language else None
    logger.info(
        "Starting Whisper transcription with model: %s (language: %s)",
        model_name,
        whisper_language or "auto",
    )
    if on_progress:
        _install_whisper_progress_bar()
    duration = _audio_seconds(audio_path)
    with _whisper_lock:
        if duration > WHISPER_WHOLE_SECONDS:
            result = _transcribe_in_parts(
                model, audio_path, duration, whisper_language, on_progress,
                video_path.with_name(f"{video_path.stem}.whisper_parts.json"), model_name,
            )
        else:
            result = _whisper_transcribe(model, str(audio_path), whisper_language, on_progress)
    return drop_whisper_hallucinations(result)


# Whisper holds the whole recording in memory (about 4 GB for a 2 h video), more than many
# customers' PCs have free. Longer audio goes through in parts, each about as light as a short video.
WHISPER_WHOLE_SECONDS = 15 * 60
WHISPER_PART_SECONDS = 10 * 60
# A line ending this close to the end of a part may have been cut in half.
WHISPER_PART_EDGE_SECONDS = 5.0
WHISPER_SAMPLE_RATE = 16000
# A stretch without lines this long, with this much voice in it, was skipped by Whisper.
WHISPER_HOLE_SECONDS = 5.0
WHISPER_HOLE_VOICE_SECONDS = 2.0


def transcribes_on_this_pc(runtime_config: Any) -> bool:
    """Whether the next transcription starts on local Whisper (a failing key or the site can still end there).
    May ask the Kortes site: not for the event loop."""
    if runtime_config.transcription_provider == "whisper":
        return True
    return (
        runtime_config.transcription_provider == "assemblyai"
        and getattr(runtime_config, "transcription_fallback", None) == "whisper"
        and not runtime_config.assembly_ai_api_key
        and not cloud_transcription.available(runtime_config)
    )


def whisper_is_busy() -> bool:
    """Another video is being transcribed on this PC: they take turns."""
    return _whisper_lock.locked()


def time_left_label(seconds: float) -> str:
    """"faltam cerca de 25 min", rounded to what an estimate can promise."""
    minutes = seconds / 60
    if minutes < 1.5:
        return "falta cerca de 1 min"
    step = 1 if minutes < 10 else 5
    minutes = int(round(minutes / step) * step)
    if minutes < 60:
        return f"faltam cerca de {minutes} min"
    hours, rest = divmod(minutes, 60)
    verb = "falta" if hours == 1 else "faltam"
    return f"{verb} cerca de {hours} h" + (f" {rest} min" if rest else "")


def _audio_seconds(audio_path: Path) -> float:
    try:
        return ffprobe_duration(audio_path)
    except Exception:
        logger.warning("Unknown audio length for %s; transcribing it whole", audio_path)
        return 0.0


def _whisper_transcribe(
    model: Any, audio: Any, language: Optional[str], on_progress: Optional[Callable[[float], None]]
) -> Dict[str, Any]:
    options: Dict[str, Any] = {
        "word_timestamps": True,
        "language": language,
        # Each window on its own: carrying the previous text over is what makes
        # Whisper loop a phrase or keep a wrong language for minutes.
        "condition_on_previous_text": False,
        # Skip what it "hears" in long silences (credits, "obrigado por assistir").
        "hallucination_silence_threshold": 2.0,
    }
    if language == "pt":
        # A punctuated Brazilian sentence: captions break on its full stops.
        options["initial_prompt"] = "Transcrição em português do Brasil, com pontuação: vírgulas, pontos e interrogações."
    _whisper_progress.callback = on_progress
    try:
        return model.transcribe(audio, **options)
    finally:
        _whisper_progress.callback = None


def _load_audio_part(audio_path: Path, start: float, seconds: Optional[float]) -> Any:
    """Mono 16 kHz samples of one stretch of the audio (None: to its end), as Whisper takes them."""
    import numpy as np

    process = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}",
            *(["-t", f"{seconds:.3f}"] if seconds is not None else []),
            "-i", str(audio_path), "-f", "s16le", "-ac", "1", "-ar", str(WHISPER_SAMPLE_RATE), "-",
        ],
        capture_output=True,
        timeout=600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if process.returncode != 0:
        raise RuntimeError(f"ffmpeg could not read the audio: {process.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(process.stdout, np.int16).astype(np.float32) / 32768.0


def _shift_segment(segment: Dict[str, Any], offset: float) -> Dict[str, Any]:
    """The segment on the whole recording's clock, with only what the transcript keeps."""
    return {
        "start": round(float(segment["start"]) + offset, 3),
        "end": round(float(segment["end"]) + offset, 3),
        "text": str(segment.get("text") or ""),
        "no_speech_prob": float(segment.get("no_speech_prob") or 0.0),
        "avg_logprob": float(segment.get("avg_logprob") or 0.0),
        "words": [
            {
                "word": str(word.get("word") or ""),
                "start": round(float(word["start"]) + offset, 3),
                "end": round(float(word["end"]) + offset, 3),
                "probability": float(word.get("probability") or 0.0),
            }
            for word in segment.get("words") or []
        ],
    }


def _transcribe_in_parts(
    model: Any,
    audio_path: Path,
    duration: float,
    language: Optional[str],
    on_progress: Optional[Callable[[float], None]],
    saved_path: Path,
    model_name: str,
) -> Dict[str, Any]:
    """Transcribe a long recording ``WHISPER_PART_SECONDS`` at a time.

    A line that touches the end of a part is left out and the next part starts at
    it, so no word is cut in half. What is done stays in ``saved_path``: closing
    the app, or "Retomar" after a failure, goes on from there.
    """
    position, segments = 0.0, []
    try:
        saved = json.loads(saved_path.read_text(encoding="utf-8")) if saved_path.exists() else {}
        if saved.get("model") == model_name and abs(float(saved.get("duration") or 0) - duration) < 1:
            position, segments = float(saved["position"]), list(saved["segments"])
            language = language or saved.get("language")
            logger.info("Going on with a transcription from %.0f of %.0f s", position, duration)
    except Exception:
        logger.warning("Ignoring an unreadable partial transcription %s", saved_path)
        position, segments = 0.0, []

    while duration - position > 0.5:
        length = min(float(WHISPER_PART_SECONDS), duration - position)
        last = position + length >= duration - 0.5
        audio = _load_audio_part(audio_path, position, length)
        if not len(audio):
            break  # the file is shorter than its header says

        def part_progress(share: float, begin: float = position, size: float = length) -> None:
            on_progress(min(1.0, (begin + share * size) / duration))

        result = _whisper_transcribe(model, audio, language, part_progress if on_progress else None)
        language = language or result.get("language")
        found = [_shift_segment(s, position) for s in result.get("segments") or []]
        end = position + length
        if not last and found and found[-1]["end"] > end - WHISPER_PART_EDGE_SECONDS:
            # Only when that still moves on by most of a part.
            if found[-1]["start"] > position + length / 2:
                end = found.pop()["start"]
        segments.extend(found)
        position = end
        if not last:
            temporary = saved_path.with_name(f".{saved_path.name}.tmp")
            temporary.write_text(
                json.dumps({
                    "model": model_name, "duration": duration, "language": language,
                    "position": position, "segments": segments,
                }),
                encoding="utf-8",
            )
            temporary.replace(saved_path)
        else:
            break
    text = " ".join(s["text"].strip() for s in segments)
    return {"segments": segments, "text": text, "language": language}


# Lines Whisper writes on silence or music, learned from subtitled videos.
_HALLUCINATION_PATTERNS = re.compile(
    r"amara\.org|legendas pela comunidade|legendado por|legendas por|tradução e legendas|"
    r"subtítulos (?:realizados )?por|subtitles by|transcrição por|www\.|\.com\b",
    re.IGNORECASE,
)


def drop_whisper_hallucinations(result: Dict[str, Any]) -> Dict[str, Any]:
    """Remove the segments Whisper made up: subtitle credits, silence it was
    unsure of, and phrases looping over and over."""
    segments = result.get("segments") or []
    kept = []
    for segment in segments:
        text = str(segment.get("text") or "").strip()
        if not text or _HALLUCINATION_PATTERNS.search(text):
            continue
        no_speech = float(segment.get("no_speech_prob") or 0.0)
        logprob = float(segment.get("avg_logprob") or 0.0)
        if no_speech > 0.6 and logprob < -1.0:
            continue
        words = re.findall(r"\w+", text.lower())
        if len(words) >= 9 and len(set(words)) <= len(words) / 3:
            continue  # "não não não não..." / one phrase repeated
        if kept and str(kept[-1].get("text") or "").strip().lower() == text.lower() and len(words) > 2:
            continue  # the same line twice in a row
        kept.append(segment)
    if len(kept) != len(segments):
        logger.info("Dropped %d made-up Whisper segment(s)", len(segments) - len(kept))
        result = {**result, "segments": kept, "text": " ".join(str(s.get("text") or "").strip() for s in kept)}
    return result


def _whisper_result_to_transcript_data(whisper_result: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a Whisper result dict to the standard transcript-cache format.

    Whisper reports timings in seconds; the cache (and AssemblyAI path) stores
    milliseconds, so each timestamp is multiplied by 1000 here.
    """
    words_data: List[Dict[str, Any]] = []
    utterances_data: List[Dict[str, Any]] = []

    for segment in whisper_result.get("segments") or []:
        seg_words = [
            {
                "text": w.get("word", w.get("text", "")),
                "start": int(w["start"] * 1000) if isinstance(w.get("start"), float) else int(w.get("start", 0)),
                "end": int(w["end"] * 1000) if isinstance(w.get("end"), float) else int(w.get("end", 0)),
                "confidence": w.get("probability", w.get("confidence", 1.0)),
                "speaker": w.get("speaker"),
            }
            for w in segment.get("words") or []
        ]
        utterances_data.append(
            {
                "text": segment.get("text", ""),
                "start": int(segment["start"] * 1000) if "start" in segment else 0,
                "end": int(segment["end"] * 1000) if "end" in segment else 0,
                "speaker": None,
                "words": seg_words,
            }
        )
        words_data.extend(seg_words)

    return {
        "version": TRANSCRIPT_CACHE_SCHEMA_VERSION,
        "words": words_data,
        "utterances": utterances_data,
        "text": whisper_result.get("text", ""),
        "language_code": whisper_result.get("language"),
    }


def transcribe_with_youtube_captions(video_url: str) -> Optional[str]:
    """Extract a plain-text transcript from a YouTube video's captions via yt-dlp.

    Only valid for YouTube-sourced videos. Returns plain text without word-level
    timestamps, so subtitle generation is not supported on this path.
    """
    try:
        import yt_dlp
        from ..youtube_utils import apply_ytdlp_network_options
    except ImportError:
        logger.error("yt-dlp is required for YouTube caption extraction")
        return None

    video_id = None
    match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", video_url)
    if match:
        video_id = match.group(1)

    if not video_id:
        logger.error("Could not extract YouTube video ID from URL: %s", video_url)
        return None

    temp_dir = Path(get_config().temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)
    subs_path = temp_dir / f"{video_id}.en.vtt"

    try:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["en"],
            "subtitlesformat": "vtt",
            "skip_download": True,
            "outtmpl": str(temp_dir / video_id),
        }
        apply_ytdlp_network_options(ydl_opts)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([video_url])

        if subs_path.exists():
            text = subs_path.read_text(encoding="utf-8")
            lines = []
            for line in text.splitlines():
                stripped = line.strip()
                if (
                    stripped
                    and not stripped.startswith("WEBVTT")
                    and not stripped.startswith("Kind:")
                    and not stripped.startswith("Language:")
                    and "-->" not in line
                    and not stripped.startswith("NOTE")
                    and not re.match(r"^\d+$", stripped)
                ):
                    lines.append(stripped)
            return " ".join(lines)

        logger.warning("No English captions found for video %s", video_id)
        return None

    except Exception as e:
        logger.error("Failed to extract YouTube captions: %s", e)
        return None
    finally:
        for f in temp_dir.glob(f"{video_id}.*"):
            if f.suffix in (".vtt", ".srt", ".ttml", ".json"):
                try:
                    f.unlink()
                except OSError:
                    pass


def get_video_transcript(
    video_path: Path,
    speech_model: str = "universal",
    source_url: Optional[str] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> str:
    """Get a video transcript using the configured provider.

    Dispatches to AssemblyAI, local Whisper, or YouTube captions based on
    ``TRANSCRIPTION_PROVIDER``. ``source_url`` enables the youtube_captions
    provider, which needs the original URL rather than a local file path.
    """
    logger.info(f"Getting transcript for: {video_path}")
    runtime_config = get_config()
    provider = runtime_config.transcription_provider

    if provider == "whisper":
        return _get_transcript_with_whisper(video_path, runtime_config, on_progress)
    if provider == "youtube_captions":
        if not source_url:
            raise ValueError(
                "youtube_captions provider requires a YouTube URL. "
                "Pass source_url to get_video_transcript()."
            )
        return _get_transcript_with_youtube_captions(source_url)
    if runtime_config.transcription_fallback == "whisper":
        # Kortes Desktop: the customer's AssemblyAI key when there is one, local
        # Whisper when there is none or it fails (no credit, revoked, offline).
        if not runtime_config.assembly_ai_api_key:
            return get_transcript_without_own_key(video_path, runtime_config, on_progress)
        try:
            return _get_transcript_with_assemblyai(video_path, speech_model, runtime_config)
        except Exception as exc:
            logger.warning("AssemblyAI failed (%s); transcribing without the customer's key", exc)
            return get_transcript_without_own_key(video_path, runtime_config, on_progress)
    return _get_transcript_with_assemblyai(video_path, speech_model, runtime_config)


def _get_transcript_with_assemblyai(
    video_path: Path, speech_model: str, runtime_config
) -> str:
    """Get transcript using AssemblyAI with word-level timing for precise subtitles."""
    aai.settings.api_key = runtime_config.assembly_ai_api_key
    aai.settings.http_timeout = runtime_config.assembly_ai_http_timeout_seconds
    api_keys = _assemblyai_api_keys(runtime_config)

    # AssemblyAI now requires the plural `speech_models` list; the singular
    # `best`/`nano`/`universal` values were deprecated server-side.
    speech_models_value = _assemblyai_speech_models_value(speech_model)

    # Without a language, AssemblyAI assumes US English and garbles everything
    # else; detection also routes to the first listed model that supports it.
    language = runtime_config.transcription_language
    config_obj = aai.TranscriptionConfig(
        speaker_labels=True,
        punctuate=True,
        format_text=True,
        speech_models=speech_models_value,
        language_code=language or None,
        language_detection=None if language else True,
    )

    try:
        logger.info("Starting AssemblyAI transcription")
        transcription_media_path = _prepare_audio_for_transcription(video_path)
        transcript = None
        for index, api_key in enumerate(api_keys):
            # One client per key: the global settings are shared by every job
            # running in this worker, so switching them would affect other videos.
            transcriber = aai.Transcriber(
                client=aai.Client(
                    settings=aai.Settings(
                        api_key=api_key,
                        http_timeout=runtime_config.assembly_ai_http_timeout_seconds,
                    )
                )
            )
            try:
                # Once submitted, a polling timeout must not submit another paid job or
                # restart the full transcription budget. Retry status GETs above instead.
                transcript = _submit_and_wait_for_assemblyai_transcript(
                    transcriber,
                    transcription_media_path,
                    config_obj,
                    runtime_config.assembly_ai_http_timeout_seconds,
                )
                break
            except aai.TranscriptError as exc:
                status_code = getattr(exc, "status_code", None)
                if index + 1 >= len(api_keys) or status_code not in _ASSEMBLYAI_FALLBACK_STATUS_CODES:
                    raise
                logger.warning(
                    "AssemblyAI key #%d failed (HTTP %s: %s); trying fallback key #%d",
                    index + 1,
                    status_code,
                    exc,
                    index + 2,
                )

        if transcript is None:
            raise RuntimeError("AssemblyAI transcription did not return a transcript")

        if transcript.status == aai.TranscriptStatus.error:
            logger.error(f"AssemblyAI transcription failed: {transcript.error}")
            raise Exception(f"Transcription failed: {transcript.error}")

        response = getattr(transcript, "json_response", None) or {}
        logger.info(
            "AssemblyAI transcript language: %s (confidence: %s)",
            response.get("language_code") or language or "unknown",
            response.get("language_confidence"),
        )

        formatted_lines = format_transcript_for_analysis(transcript)
        cache_transcript_data(video_path, transcript)

        result = "\n".join(formatted_lines)
        logger.info(
            f"Transcript formatted: {len(formatted_lines)} segments, {len(result)} chars"
        )
        return result

    except Exception as e:
        logger.error(f"Error in AssemblyAI transcription: {e}")
        raise


def get_transcript_without_own_key(
    video_path: Path, runtime_config, on_progress=None, speakers: bool = True
) -> str:
    """Kortes Desktop: through the Kortes site when it can take it, else local Whisper."""
    if not cloud_transcription.available(runtime_config):
        logger.info("Transcribing with local Whisper")
        return _get_transcript_with_whisper(video_path, runtime_config, on_progress)
    audio_path = _prepare_audio_for_transcription(video_path)
    duration = _audio_seconds(audio_path)
    language = runtime_config.transcription_language or None
    if not duration:
        return _get_transcript_with_whisper(video_path, runtime_config, on_progress)

    def on_this_pc(start: float, seconds: float) -> List[Dict[str, Any]]:
        model = _get_whisper_model(runtime_config.whisper_model)
        with _whisper_lock:
            result = _whisper_transcribe(
                model, _load_audio_part(audio_path, start, seconds), language.split("_", 1)[0] if language else None, None
            )
        return result.get("segments") or []

    saved_path = video_path.with_name(f"{video_path.stem}.cloud_parts.json")
    result = drop_whisper_hallucinations(cloud_transcription.transcribe(
        audio_path, duration, language, runtime_config, saved_path, on_this_pc, on_progress, speakers
    ))
    formatted_lines = format_transcript_for_analysis(result)
    cache_transcript_data(video_path, result)
    saved_path.unlink(missing_ok=True)
    return "\n".join(formatted_lines)


def _get_transcript_with_whisper(video_path: Path, runtime_config, on_progress=None) -> str:
    """Get transcript using local Whisper with word-level timestamps."""
    model_name = runtime_config.whisper_model
    logger.info("Starting Whisper transcription with model: %s", model_name)
    whisper_result = transcribe_with_whisper(
        video_path, model_name, runtime_config.transcription_language or None, on_progress
    )

    formatted_lines = format_transcript_for_analysis(whisper_result)
    cache_transcript_data(video_path, whisper_result)
    video_path.with_name(f"{video_path.stem}.whisper_parts.json").unlink(missing_ok=True)

    result = "\n".join(formatted_lines)
    logger.info(
        "Whisper transcript formatted: %d segments, %d chars",
        len(formatted_lines),
        len(result),
    )
    return result


def _get_transcript_with_youtube_captions(source_url: str) -> str:
    """Get transcript from YouTube captions (plain text, no word timings)."""
    logger.info("Extracting YouTube captions for: %s", source_url)
    transcript = transcribe_with_youtube_captions(source_url)
    if not transcript:
        raise RuntimeError(
            "YouTube caption extraction failed or returned no captions. "
            "Falling back requires a different TRANSCRIPTION_PROVIDER."
        )
    logger.info("YouTube caption transcript: %d chars", len(transcript))
    return transcript


def cache_transcript_data(video_path: Path, transcript) -> None:
    """Cache transcript data for subtitle generation.

    Handles both AssemblyAI transcript objects and Whisper result dicts.
    """
    cache_path = video_path.with_suffix(".transcript_cache.json")

    if isinstance(transcript, dict):
        cache_data = _whisper_result_to_transcript_data(transcript)
        with open(cache_path, "w") as f:
            json.dump(cache_data, f)
        logger.info("Cached %d words to %s", len(cache_data["words"]), cache_path)
        return

    words_data = []
    if transcript.words:
        words_data = [_serialize_transcript_word(word) for word in transcript.words]

    utterances_data = []
    if getattr(transcript, "utterances", None):
        utterances_data = [
            {
                "text": utterance.text,
                "start": utterance.start,
                "end": utterance.end,
                "speaker": getattr(utterance, "speaker", None),
                "words": [
                    _serialize_transcript_word(word)
                    for word in getattr(utterance, "words", []) or []
                ],
            }
            for utterance in transcript.utterances
        ]

    response = getattr(transcript, "json_response", None)
    language_code = response.get("language_code") if isinstance(response, dict) else None
    if not language_code:
        language_code = getattr(getattr(transcript, "config", None), "language_code", None)

    cache_data = {
        "version": TRANSCRIPT_CACHE_SCHEMA_VERSION,
        "words": words_data,
        "utterances": utterances_data,
        "text": transcript.text,
        # Lets language-specific cleanup (e.g. default filler words) avoid
        # cutting ordinary words in other languages.
        "language_code": language_code if isinstance(language_code, str) else None,
    }

    with open(cache_path, "w") as f:
        json.dump(cache_data, f)

    logger.info(f"Cached {len(words_data)} words to {cache_path}")


def update_transcript_cache(video_path: Path, **fields: Any) -> bool:
    """Add facts about the source (duration, voice energy) to its transcript cache.

    The cache outlives the downloaded media and is backed up with it, so these
    stay available to later edits after the source itself is gone.
    """
    cache_path = video_path.with_suffix(".transcript_cache.json")
    if not cache_path.exists():
        return False
    try:
        payload = json.loads(cache_path.read_text())
        payload.update(fields)
        temporary = cache_path.with_name(f".{cache_path.name}.tmp")
        temporary.write_text(json.dumps(payload))
        temporary.replace(cache_path)
        return True
    except Exception as exc:
        logger.warning("Could not update transcript cache %s: %s", cache_path, exc)
        return False


def load_cached_transcript_data(video_path: Path) -> Optional[Dict]:
    """Load cached AssemblyAI transcript data."""
    cache_path = video_path.with_suffix(".transcript_cache.json")

    if not cache_path.exists():
        return None

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
            if "version" not in payload:
                payload["version"] = TRANSCRIPT_CACHE_SCHEMA_VERSION
                payload.setdefault("utterances", [])
            return payload
    except Exception as e:
        logger.warning(f"Failed to load transcript cache: {e}")
        return None


def _serialize_transcript_word(word) -> Dict[str, Any]:
    if isinstance(word, dict):
        return {
            "text": word.get("word", word.get("text", "")),
            "start": int(word["start"] * 1000) if isinstance(word.get("start"), float) else int(word.get("start", 0)),
            "end": int(word["end"] * 1000) if isinstance(word.get("end"), float) else int(word.get("end", 0)),
            "confidence": word.get("probability", word.get("confidence", 1.0)),
            "speaker": word.get("speaker"),
        }
    return {
        "text": word.text,
        "start": word.start,
        "end": word.end,
        "confidence": word.confidence if hasattr(word, "confidence") else 1.0,
        "speaker": getattr(word, "speaker", None),
    }


def _join_transcript_tokens(tokens: List[str]) -> str:
    text = " ".join(token.strip() for token in tokens if token and token.strip())
    for before, after in (
        (" ,", ","),
        (" .", "."),
        (" !", "!"),
        (" ?", "?"),
        (" ;", ";"),
        (" :", ":"),
        (" n't", "n't"),
        (" 're", "'re"),
        (" 've", "'ve"),
        (" 'll", "'ll"),
        (" 'd", "'d"),
        (" 'm", "'m"),
        (" 's", "'s"),
    ):
        text = text.replace(before, after)
    return text.strip()


def _format_words_for_analysis(
    words: List[Any],
    speaker: Optional[str] = None,
    *,
    min_words_per_segment: int = ANALYSIS_SEGMENT_MIN_WORDS,
    max_words_per_segment: int = ANALYSIS_SEGMENT_MAX_WORDS,
    max_duration_ms: int = ANALYSIS_SEGMENT_MAX_DURATION_MS,
) -> List[str]:
    if not words:
        return []

    formatted_lines: List[str] = []
    current_words: List[Any] = []
    current_start: Optional[int] = None

    def flush_segment() -> None:
        nonlocal current_words, current_start
        if not current_words:
            return
        start_time = format_ms_to_timestamp(current_words[0].start)
        end_time = format_ms_to_timestamp(current_words[-1].end)
        text = _join_transcript_tokens([word.text for word in current_words])
        if text:
            speaker_prefix = f"Speaker {speaker}: " if speaker else ""
            formatted_lines.append(f"[{start_time} - {end_time}] {speaker_prefix}{text}")
        current_words = []
        current_start = None

    for word in words:
        if current_start is None:
            current_start = word.start

        current_words.append(word)
        duration_ms = word.end - current_start
        segment_word_count = len(current_words)
        ends_sentence = str(word.text).endswith((".", "!", "?"))

        should_flush = False
        if segment_word_count >= max_words_per_segment:
            should_flush = True
        elif (
            ends_sentence
            and segment_word_count >= min_words_per_segment
        ):
            should_flush = True
        elif (
            duration_ms >= max_duration_ms
            and segment_word_count >= min_words_per_segment
        ):
            should_flush = True

        if should_flush:
            flush_segment()

    flush_segment()
    return formatted_lines


def format_transcript_for_analysis(transcript) -> List[str]:
    """Format transcripts into readable timestamped segments for AI analysis.

    Handles both AssemblyAI transcript objects (utterances/words with ms
    timings) and Whisper result dicts (segments with second-based timings).
    """
    # Whisper result dict: treat each segment as an utterance, converting the
    # second-based timings to milliseconds to match the timestamp formatter.
    if isinstance(transcript, dict):
        formatted_lines = []
        for segment in transcript.get("segments") or []:
            start_ms = int(segment.get("start", 0) * 1000)
            end_ms = int(segment.get("end", 0) * 1000)
            formatted_lines.append(
                f"[{format_ms_to_timestamp(start_ms)} - {format_ms_to_timestamp(end_ms)}] "
                f"{segment.get('text', '').strip()}"
            )
        return formatted_lines

    utterances = getattr(transcript, "utterances", None) or []
    if utterances:
        formatted_lines = []
        for utterance in utterances:
            utterance_words = list(getattr(utterance, "words", []) or [])
            utterance_duration = max(0, int(utterance.end) - int(utterance.start))
            if utterance_words and (
                utterance_duration > ANALYSIS_UTTERANCE_SPLIT_THRESHOLD_MS
                or len(utterance_words) > ANALYSIS_UTTERANCE_SPLIT_THRESHOLD_WORDS
            ):
                formatted_lines.extend(
                    _format_words_for_analysis(
                        utterance_words,
                        getattr(utterance, "speaker", None),
                        max_words_per_segment=ANALYSIS_LONG_UTTERANCE_MAX_WORDS,
                        max_duration_ms=ANALYSIS_LONG_UTTERANCE_MAX_DURATION_MS,
                    )
                )
                continue

            start_time = format_ms_to_timestamp(utterance.start)
            end_time = format_ms_to_timestamp(utterance.end)
            speaker = getattr(utterance, "speaker", None)
            speaker_prefix = f"Speaker {speaker}: " if speaker else ""
            formatted_lines.append(
                f"[{start_time} - {end_time}] {speaker_prefix}{utterance.text}"
            )
        return formatted_lines

    formatted_lines = []
    words = getattr(transcript, "words", None) or []
    if not words:
        return formatted_lines

    logger.info(f"Processing {len(words)} words with precise timing")
    return _format_words_for_analysis(words)


def format_ms_to_timestamp(ms: int) -> str:
    """Format milliseconds to MM:SS format."""
    seconds = ms // 1000
    minutes = seconds // 60
    seconds = seconds % 60
    return f"{minutes:02d}:{seconds:02d}"
