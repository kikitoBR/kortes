"""Kortes Desktop: transcription through the Kortes site, with nothing for the customer to connect.

The audio goes in short parts to ``/api/v1/transcribe`` (site/src/lib/speech.ts), which passes each one to an
AssemblyAI or Groq account of Kortes. The keys never come to this PC. A part no account can take is transcribed
here, by local Whisper, so a video never stops because of a limit.
"""

from __future__ import annotations

import json
import random
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx

from .common import logger

# The site (on Vercel) takes bodies up to 4.5 MB and answers within 60 s: 5 min at 48 kbps is 1.8 MB.
PART_SECONDS = 300.0
# Each part also hears the start of the next one, so the cut falls between two words.
OVERLAP_SECONDS = 6.0
# How far apart two parts may place the same word.
SEAM_SLACK_SECONDS = 3.0
PARALLEL_PARTS = 3
PART_TIMEOUT_SECONDS = 600
POLL_SECONDS = 3.0
# After "no account available", how long this PC goes on by itself before asking again.
PAUSE_SECONDS = 300.0
LOCAL_ONLY_SETTING = "KORTES_LOCAL_TRANSCRIPTION"

_pause_until = 0.0


class NoCapacity(Exception):
    """The site has no account for this right now (or this customer's day is used up).

    ``report``: why, when the site cannot know by itself (Painel → Problemas): unreachable or slow.
    """

    def __init__(self, message: str, report: str = ""):
        super().__init__(message)
        self.report = report


def _session() -> Optional[str]:
    from ..desktop import account_token

    return account_token()


def _local_only() -> bool:
    from ..runtime_settings import get_cached_setting

    return get_cached_setting(LOCAL_ONLY_SETTING) == "1"


def _client(config: Any) -> httpx.Client:
    import os

    from ..desktop import device_headers

    return httpx.Client(
        base_url=f"{config.kortes_site_url}/api/v1",
        headers={
            **device_headers(),
            "x-kortes-version": os.getenv("KORTES_APP_VERSION", ""),
            "Authorization": f"Bearer {_session()}",
        },
        timeout=httpx.Timeout(90.0, connect=15.0),
    )


def _pause() -> None:
    global _pause_until
    _pause_until = time.monotonic() + PAUSE_SECONDS


def allowed(config: Any) -> bool:
    """Signed in, in the desktop edition, and the customer did not choose to keep the audio on the PC."""
    return bool(getattr(config, "desktop", False)) and bool(_session()) and not _local_only()


def available(config: Any) -> bool:
    """Whether the site would transcribe now. Never raises: any doubt means this PC does it."""
    if not allowed(config) or time.monotonic() < _pause_until:
        return False
    try:
        with _client(config) as client:
            response = client.get("/transcribe", timeout=20)
        if response.status_code == 200 and response.json().get("available"):
            return True
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        logger.warning("Kortes transcription unreachable: %s", type(exc).__name__)
    _pause()
    return False


def _cut_audio(audio: Path, start: float, seconds: float) -> bytes:
    process = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", str(audio),
            "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", "-f", "mp3", "-",
        ],
        capture_output=True,
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if process.returncode != 0 or not process.stdout:
        raise RuntimeError(f"ffmpeg could not cut the audio: {process.stderr.decode(errors='replace')[-300:]}")
    return process.stdout


def _send(client: httpx.Client, data: bytes, params: Dict[str, Any]) -> Dict[str, Any]:
    """One part to the site; a lost connection gets one second try."""
    for attempt in (1, 2):
        try:
            response = client.post("/transcribe", params=params, content=data, headers={"Content-Type": "audio/mpeg"})
        except httpx.TransportError as exc:
            if attempt == 2:
                raise NoCapacity(f"site unreachable ({type(exc).__name__})", "unreachable") from exc
            time.sleep(2.0)
            continue
        if response.status_code == 200:
            return response.json()
        try:
            code = str(response.json().get("code") or "")
        except (ValueError, AttributeError):
            code = ""
        raise NoCapacity(code or f"HTTP {response.status_code}", "" if code else "unreachable")
    raise NoCapacity("site unreachable", "unreachable")


def _transcribe_part(client: httpx.Client, data: bytes, seconds: float, language: Optional[str], speakers: bool) -> List[Dict[str, Any]]:
    """The lines of one part, on its own clock (seconds)."""
    params: Dict[str, Any] = {"seconds": f"{seconds:.1f}"}
    if language:
        params["language"] = language
    if speakers:
        params["speakers"] = "1"
    answer = _send(client, data, params)
    deadline = time.monotonic() + PART_TIMEOUT_SECONDS
    failures = 0
    job = answer.get("id")
    while answer.get("status") == "working":
        if time.monotonic() > deadline:
            raise NoCapacity("took too long", "slow")
        job = answer["id"]
        time.sleep(POLL_SECONDS * random.uniform(0.75, 1.25))
        try:
            response = client.get(f"/transcribe/{answer['id']}", timeout=30)
            if response.status_code == 200:
                answer, failures = response.json(), 0
                continue
            final = response.status_code < 500 or response.status_code == 502
        except httpx.TransportError:
            final = False
        failures += 1
        if final:
            # That provider could not do this part: let the other one try.
            answer = _send(client, data, {**params, "skip": "assemblyai"})
        elif failures >= 5:
            raise NoCapacity("site unreachable while waiting", "unreachable")
    if job:
        try:  # the provider keeps the text until told otherwise
            client.delete(f"/transcribe/{job}", timeout=20)
        except httpx.HTTPError:
            pass
    return list(answer.get("segments") or [])


def _report(client: httpx.Client, code: str, detail: str) -> None:
    """Tell the panel why this PC went on by itself. Best effort."""
    try:
        client.post("/transcribe/report", json={"code": code, "detail": detail[:400]}, timeout=20)
    except httpx.HTTPError:
        logger.warning("Could not report the transcription problem")


def _shift(segment: Dict[str, Any], offset: float, speaker_prefix: str = "") -> Dict[str, Any]:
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
                # Speakers are named per part: "A" of one part may not be "A" of the next.
                "speaker": f"{speaker_prefix}{word['speaker']}" if word.get("speaker") else None,
            }
            for word in segment.get("words") or []
        ],
    }


def _between(segments: List[Dict[str, Any]], start: float, end: float) -> List[Dict[str, Any]]:
    """The lines with only the words whose middle is inside [start, end)."""
    kept = []
    for segment in segments:
        words = [w for w in segment["words"] if start <= _middle(w) < end]
        if len(words) == len(segment["words"]) and words:
            kept.append(segment)
        elif words:
            kept.append({
                **segment, "words": words, "start": words[0]["start"], "end": words[-1]["end"],
                "text": " ".join(w["word"].strip() for w in words),
            })
    return kept


def _middle(word: Dict[str, Any]) -> float:
    return (word["start"] + word["end"]) / 2


def _plain(word: Dict[str, Any]) -> str:
    return "".join(c for c in word["word"].casefold() if c.isalnum())


def _same_words(before: List[Dict[str, Any]], after: List[Dict[str, Any]], start: float, end: float) -> Optional[tuple[float, float]]:
    """The hand-over inside the longest run of words both parts wrote, at the word whose times agree best.

    A provider may squeeze the last words of a part into a few hundredths of a second: by the clock alone,
    a sentence would then be kept from both parts.
    """
    ours = [w for s in before for w in s["words"] if w["end"] > start - SEAM_SLACK_SECONDS and _plain(w)]
    theirs = [w for s in after for w in s["words"] if w["start"] < end + SEAM_SLACK_SECONDS and _plain(w)]
    run = SequenceMatcher(None, [_plain(w) for w in ours], [_plain(w) for w in theirs], autojunk=False).find_longest_match()
    # Two words in a row may be a coincidence, unless they were also said at the same time.
    limit = SEAM_SLACK_SECONDS if run.size >= 3 else 0.5
    if run.size < 2:
        return None
    # Between equals, the middle of the run: a part's first and last words are the least sure.
    apart, _, mine, other = min(
        ((round(abs(m["start"] - o["start"]), 1), abs(i - run.size // 2), m, o)
         for i, (m, o) in enumerate(zip(ours[run.a:run.a + run.size], theirs[run.b:run.b + run.size]))),
        key=lambda pair: pair[:2],
    )
    if apart > limit:
        return None
    return _middle(mine), _middle(other)


def _seam(before: List[Dict[str, Any]], after: List[Dict[str, Any]], start: float, end: float) -> tuple[float, float]:
    """Where one part hands over to the next, in the stretch [start, end] both heard: the first part keeps its
    words before the first time, the next one its words from the second time on. At the same word when both wrote
    it, else in the longest pause. When only one of them heard words there, that one keeps the stretch."""
    heard = [[w for s in part for w in s["words"] if w["end"] > start and w["start"] < end] for part in (before, after)]
    if not heard[0]:
        return start, start
    if not heard[1]:
        return end, end
    same = _same_words(before, after, start, end)
    if same:
        return same
    words = heard[0]
    edges = [start, *(t for w in words for t in (w["start"], w["end"])), end]
    pauses = [(min(edges[i + 1], end) - max(edges[i], start), i) for i in range(0, len(edges) - 1, 2)]
    longest, i = max(pauses, key=lambda pause: pause[0])
    middle = (start + end) / 2 if longest <= 0 else (max(edges[i], start) + min(edges[i + 1], end)) / 2
    return middle, middle


def transcribe(
    audio: Path,
    duration: float,
    language: Optional[str],
    config: Any,
    saved_path: Path,
    local: Callable[[float, float], List[Dict[str, Any]]],
    on_progress: Optional[Callable[[float], None]] = None,
    speakers: bool = True,
) -> Dict[str, Any]:
    """The whole recording, as a Whisper result (segments with words, in seconds).

    ``local(start, seconds)`` transcribes one stretch on this PC. The parts already done stay in
    ``saved_path``, so closing the app or "Retomar" goes on from there.
    """
    language = language.split("_", 1)[0] if language else None
    count = max(1, int(-(-max(0.0, duration - OVERLAP_SECONDS) // PART_SECONDS)))
    done: Dict[int, List[Dict[str, Any]]] = {}
    try:
        saved = json.loads(saved_path.read_text(encoding="utf-8")) if saved_path.exists() else {}
        if abs(float(saved.get("duration") or 0) - duration) < 1 and saved.get("part_seconds") == PART_SECONDS:
            done = {int(k): v for k, v in saved["parts"].items() if int(k) < count}
            logger.info("Going on with a transcription: %d of %d parts done", len(done), count)
    except Exception:
        logger.warning("Ignoring an unreadable partial transcription %s", saved_path)
        done = {}

    lock = threading.Lock()
    local_turn = threading.Lock()
    stopped = threading.Event()
    on_pc: List[int] = []
    reports: List[tuple[str, str]] = []

    def span(index: int) -> tuple[float, float]:
        start = index * PART_SECONDS
        end = duration if index == count - 1 else start + PART_SECONDS + OVERLAP_SECONDS
        return start, end - start

    def finish(index: int, segments: List[Dict[str, Any]]) -> None:
        with lock:
            done[index] = segments
            if count > 1:
                temporary = saved_path.with_name(f".{saved_path.name}.tmp")
                temporary.write_text(
                    json.dumps({"duration": duration, "part_seconds": PART_SECONDS, "parts": done}), encoding="utf-8"
                )
                temporary.replace(saved_path)
            if on_progress:
                on_progress(len(done) / count)

    def run(client: httpx.Client, index: int) -> None:
        start, seconds = span(index)
        if not stopped.is_set():
            try:
                found = _transcribe_part(client, _cut_audio(audio, start, seconds), seconds, language, speakers)
                finish(index, [_shift(s, start, str(index + 1) if speakers else "") for s in found])
                return
            except NoCapacity as exc:
                logger.warning("Kortes transcription stopped at part %d (%s): this PC goes on", index + 1, exc)
                stopped.set()
                _pause()
                if exc.report:
                    reports.append((exc.report, str(exc)))
            except Exception as exc:
                # A surprise in this path must not cost the customer the video.
                logger.warning("Kortes transcription failed at part %d: this PC goes on", index + 1, exc_info=True)
                stopped.set()
                reports.append(("app", f"{type(exc).__name__}: {exc}"))
        with local_turn:
            on_pc.append(index)
            finish(index, [_shift(s, start) for s in local(start, seconds)])

    missing = [i for i in range(count) if i not in done]
    with _client(config) as client, ThreadPoolExecutor(max_workers=PARALLEL_PARTS) as pool:
        jobs = [pool.submit(run, client, index) for index in missing]
        try:
            for job in jobs:
                job.result()
        except BaseException:
            for job in jobs:
                job.cancel()
            raise
        finally:
            for code, detail in dict(reports).items():
                _report(client, code, detail)

    segments: List[Dict[str, Any]] = []
    begin = 0.0
    for index in range(count):
        last = index == count - 1
        boundary = (index + 1) * PART_SECONDS
        end, following = (
            (float("inf"), 0.0) if last else _seam(done[index], done[index + 1], boundary, boundary + OVERLAP_SECONDS)
        )
        segments.extend(_between(done[index], begin, end))
        begin = following
    logger.info("Kortes transcription: %d parts, %d of them on this PC", count, len(on_pc))
    return {"segments": segments, "text": " ".join(s["text"].strip() for s in segments), "language": language}
