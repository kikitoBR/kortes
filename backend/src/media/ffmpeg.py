"""Ffmpeg helpers for the video pipeline."""

from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from pathlib import Path
from ..clip_source_map import normalize_source_ranges
from ..config import get_config
import json
import math
import re
import subprocess
import tempfile
import threading
from .common import (
    AUDIO_BITRATE,
    CROSSFADE_MAX_SECONDS,
    FINAL_VIDEO_CRF,
    FINAL_VIDEO_PRESET,
    INTERMEDIATE_CRF,
    INTERMEDIATE_PRESET,
    LOUDNORM_FILTER,
    OUTPUT_FPS,
    logger,
)


def round_to_even(value: int) -> int:
    """Round integer to nearest even number for H.264 compatibility."""
    return value - (value % 2)


def clamp_even(value: int, minimum: int, maximum: int) -> int:
    """Clamp an integer to an even value within inclusive bounds."""
    if maximum < minimum:
        return round_to_even(minimum)
    return round_to_even(max(minimum, min(value, maximum)))


def run_ffmpeg_command(command: List[str], timeout: int = 900) -> subprocess.CompletedProcess:
    """Run ffmpeg/ffprobe and log stderr on failure."""
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        logger.error("Command failed: %s\n%s", " ".join(command), result.stderr[-4000:])
    return result


def run_ffmpeg_with_progress(
    command: List[str], duration: float, on_progress: Callable[[float], None], timeout: int = 900
) -> subprocess.CompletedProcess:
    """``run_ffmpeg_command`` for an encode of ``duration`` seconds, telling the share done (0-1)."""
    command = [command[0], "-progress", "pipe:1", "-nostats", *command[1:]]
    # stderr goes to a file: two pipes read one after the other could block ffmpeg.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True)
        stop = threading.Timer(timeout, process.kill)
        stop.start()
        try:
            for line in process.stdout:
                key, _, value = line.strip().partition("=")
                if key == "out_time_us" and value.lstrip("-").isdigit() and duration > 0:
                    try:
                        on_progress(min(1.0, max(0.0, int(value) / 1_000_000 / duration)))
                    except Exception:
                        logger.debug("Progress callback failed", exc_info=True)
            process.wait()
        finally:
            stop.cancel()
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
        errors.seek(0)
        stderr = errors.read().decode("utf-8", "replace")
    if process.returncode != 0:
        logger.error("Command failed: %s\n%s", " ".join(command), stderr[-4000:])
    return subprocess.CompletedProcess(command, process.returncode, "", stderr)


def ffprobe_has_audio(video_path: Path) -> bool:
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        timeout=60,
    )
    return result.returncode == 0 and "audio" in result.stdout


# ISO 639-1 → ISO 639-2 (B and T forms) for the languages container tags most
# often carry, so an explicit TRANSCRIPTION_LANGUAGE can pick the matching track.
_ISO_639_2_CODES = {
    "ar": {"ara"}, "bg": {"bul"}, "ca": {"cat"}, "cs": {"ces", "cze"},
    "da": {"dan"}, "de": {"deu", "ger"}, "el": {"ell", "gre"}, "en": {"eng"},
    "es": {"spa"}, "fa": {"fas", "per"}, "fi": {"fin"}, "fr": {"fra", "fre"},
    "he": {"heb"}, "hi": {"hin"}, "hr": {"hrv"}, "hu": {"hun"}, "id": {"ind"},
    "it": {"ita"}, "ja": {"jpn"}, "ko": {"kor"}, "ms": {"msa", "may"},
    "nl": {"nld", "dut"}, "no": {"nor", "nob", "nno"}, "pl": {"pol"},
    "pt": {"por"}, "ro": {"ron", "rum"}, "ru": {"rus"}, "sk": {"slk", "slo"},
    "sv": {"swe"}, "th": {"tha"}, "tr": {"tur"}, "uk": {"ukr"}, "ur": {"urd"},
    "vi": {"vie"}, "zh": {"zho", "chi"},
}
# Commentary, audio-description and dub tracks are never the primary dialogue.
_SECONDARY_AUDIO_DISPOSITIONS = ("comment", "visual_impaired", "hearing_impaired", "dub")


_LANGUAGE_KEYWORDS = {
    "pt": {"pt", "por", "pob", "português", "portugues", "portuguese", "brasil", "brazil"},
    "en": {"en", "eng", "english", "inglês", "ingles"},
    "es": {"es", "spa", "spanish", "español", "espanhol"},
    "fr": {"fr", "fra", "fre", "french", "français", "frances"},
    "de": {"de", "deu", "ger", "german", "deutsch", "alemão", "alemao"},
    "it": {"it", "ita", "italian", "italiano"},
    "ja": {"ja", "jpn", "japanese", "japonês", "japones"},
    "ru": {"ru", "rus", "russian", "russo"},
    "zh": {"zh", "zho", "chi", "chinese", "chinês", "chines"},
}


def _audio_language_matches(tag_or_tags: Any, preferred_language: str) -> bool:
    if not preferred_language:
        return False
    base = preferred_language.strip().lower().replace("-", "_").split("_", 1)[0]
    expected_iso = {base} | _ISO_639_2_CODES.get(base, set())
    keywords = expected_iso | _LANGUAGE_KEYWORDS.get(base, set())

    if isinstance(tag_or_tags, str):
        tag = tag_or_tags.strip().lower()
        if not tag:
            return False
        tag_base = tag.replace("-", "_").split("_", 1)[0]
        if tag == base or tag in expected_iso or tag_base in expected_iso:
            return True
        tokens = set(re.split(r"[^a-zA-Z0-9áéíóúâêîôûãõçÁÉÍÓÚÂÊÎÔÛÃÕÇ]+", tag))
        return bool(tokens & keywords) or any(len(kw) > 3 and kw in tag for kw in keywords)

    tags = tag_or_tags or {}
    lang_tag = (tags.get("language") or "").strip().lower()
    if lang_tag:
        lang_base = lang_tag.replace("-", "_").split("_", 1)[0]
        if lang_tag in expected_iso or lang_base in expected_iso:
            return True

    for key in ("title", "handler_name", "description", "name"):
        val = (tags.get(key) or "").strip().lower()
        if not val:
            continue
        tokens = set(re.split(r"[^a-zA-Z0-9áéíóúâêîôûãõçÁÉÍÓÚÂÊÎÔÛÃÕÇ]+", val))
        if bool(tokens & keywords) or any(len(kw) > 3 and kw in val for kw in keywords):
            return True

    return False


def select_audio_stream_index(
    video_path: Path, preferred_language: Optional[str] = None
) -> Optional[int]:
    """Pick the dialogue audio track, as an index for ``0:a:N``, or None if silent.

    Transcription and every render of the source must read the same track;
    ffmpeg's implicit choice (most channels) and ``[0:a]`` (first track) can
    differ on multi-track uploads, desyncing captions from the audio.
    ``preferred_language`` defaults to the configured TRANSCRIPTION_LANGUAGE.
    """
    if preferred_language is None:
        preferred_language = get_config().transcription_language
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index:stream_tags:stream_disposition",
            "-of",
            "json",
            str(video_path),
        ],
        timeout=60,
    )
    if result.returncode != 0:
        return None
    try:
        streams = json.loads(result.stdout or "{}").get("streams") or []
    except ValueError:
        return None
    if not streams:
        return None

    def rank(item: Tuple[int, dict]) -> Tuple[int, int, int, int]:
        position, stream = item
        disposition = stream.get("disposition") or {}
        tags = stream.get("tags") or {}
        language_miss = int(
            bool(preferred_language)
            and not _audio_language_matches(tags, preferred_language or "")
        )
        is_dub = (
            any(disposition.get(key) for key in _SECONDARY_AUDIO_DISPOSITIONS)
            or "dub" in (tags.get("title") or "").lower()
        )
        secondary = int(is_dub)
        not_primary = int(not (disposition.get("default") or disposition.get("original")))
        return language_miss, secondary, not_primary, position

    return min(enumerate(streams), key=rank)[0]


def audio_stream_map_args(audio_stream: Optional[int]) -> List[str]:
    """Explicit ``-map`` args for the first video track plus the chosen audio."""
    args = ["-map", "0:v:0"]
    if audio_stream is not None:
        args += ["-map", f"0:a:{audio_stream}"]
    return args


def ffprobe_video_size(video_path: Path) -> Tuple[int, int]:
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            str(video_path),
        ],
        timeout=60,
    )
    if result.returncode != 0 or "x" not in result.stdout:
        raise RuntimeError(f"Unable to read video size for {video_path}")
    width, height = result.stdout.strip().split("x", 1)
    return int(width), int(height)


def ffprobe_frame_rate(video_path: Path) -> Optional[float]:
    """The first video stream's average frame rate, or None when unreadable."""
    try:
        result = run_ffmpeg_command(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=avg_frame_rate",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            timeout=60,
        )
        numerator, _, denominator = result.stdout.strip().partition("/")
        rate = float(numerator) / float(denominator or 1)
    except (AttributeError, OSError, TypeError, ValueError, ZeroDivisionError, subprocess.SubprocessError):
        return None
    return rate if 1 <= rate <= 1000 else None


def output_fps_for(video_path: Path) -> int:
    """Render rate for a clip: the source rate (24-60 fps), capped by MAX_OUTPUT_FPS.

    Rounding maps 23.976/29.97/59.94 to 24/30/60. Unreadable sources keep the
    historical OUTPUT_FPS.
    """
    cap = get_config().max_output_fps
    source = ffprobe_frame_rate(video_path)
    if source is None:
        return min(OUTPUT_FPS, cap)
    return max(min(24, cap), min(cap, round(source)))


def known_source_duration(video_path: Path) -> Optional[float]:
    """Duration recorded in the source's transcript cache, if any."""
    cache = Path(video_path).with_suffix(".transcript_cache.json")
    try:
        value = json.loads(cache.read_text()).get("source_duration")
        return float(value) if value and float(value) > 0 else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def ffprobe_duration(video_path: Path) -> float:
    # A YouTube source analysed from its audio (or already cleaned up) still
    # has its duration on record next to its word timings.
    if not Path(video_path).exists():
        known = known_source_duration(video_path)
        if known:
            return known
    result = run_ffmpeg_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Unable to read duration for {video_path}")
    try:
        return max(0.0, float(result.stdout.strip()))
    except ValueError as exc:
        raise RuntimeError(f"Invalid duration for {video_path}") from exc


def ffmpeg_escape_filter_value(value: str) -> str:
    """Escape a value for use as a filter option inside an ffmpeg filtergraph.

    ffmpeg unescapes filter arguments twice: once when splitting the
    filtergraph (special: backslash, quote, ``[ ] , ;``) and once when
    splitting a filter's ``key=value:...`` options (special: backslash,
    quote, colon). Escaping for both levels keeps Windows drive colons,
    backslashes, apostrophes and brackets in paths intact.
    """
    option_level = re.sub(r"([\\':])", r"\\\1", str(value))
    return re.sub(r"([\\'\[\],;])", r"\\\1", option_level)


def ffmpeg_escape_filter_path(path: Path) -> str:
    """Escape a filesystem path for use as an ffmpeg filter option value.

    Forward slashes on every system: ffmpeg on Windows accepts ``C:/Users/...``,
    and the path then needs no escaped backslashes.
    """
    return ffmpeg_escape_filter_value(Path(path).as_posix())


def build_final_video_encode_args(
    crf: int = FINAL_VIDEO_CRF,
    preset: str = FINAL_VIDEO_PRESET,
    fps: int = OUTPUT_FPS,
) -> List[str]:
    """libx264 args for the quality-determining final pass (CFR, H.264 High)."""
    return [
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-level", "4.1",
        "-r", str(fps),
        "-x264-params", "keyint=120:min-keyint=30:scenecut=40",
    ]


def measure_loudness(media_path: Path) -> Optional[Dict[str, float]]:
    """EBU R128 measurement of a file's audio (loudnorm's first pass)."""
    try:
        result = run_ffmpeg_command(
            [
                "ffmpeg", "-hide_banner", "-nostdin", "-i", str(media_path),
                "-vn", "-sn", "-af", f"{LOUDNORM_FILTER}:print_format=json",
                "-f", "null", "-",
            ],
            timeout=300,
        )
    except Exception as exc:
        logger.debug("Loudness measurement failed: %s", exc)
        return None
    if result.returncode != 0:
        return None
    start = (result.stderr or "").rfind("{")
    end = (result.stderr or "").rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(result.stderr[start : end + 1])
        measured = {
            key: float(payload[key])
            for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
        }
    except (KeyError, TypeError, ValueError):
        return None
    return measured if all(math.isfinite(v) for v in measured.values()) else None


def loudnorm_filter_for(media_path: Path) -> str:
    """Two-pass loudnorm: measure first, then a linear gain to exactly -14 LUFS.

    Linear mode keeps the dynamics (no pumping); loudnorm itself falls back to
    dynamic mode when the gain would break the true-peak ceiling. Silence or a
    failed measurement keeps the single-pass filter.
    """
    measured = measure_loudness(media_path)
    if not measured or measured["input_i"] < -70:
        return LOUDNORM_FILTER
    return (
        f"{LOUDNORM_FILTER}:measured_I={measured['input_i']:.2f}"
        f":measured_TP={measured['input_tp']:.2f}"
        f":measured_LRA={measured['input_lra']:.2f}"
        f":measured_thresh={measured['input_thresh']:.2f}"
        f":offset={measured['target_offset']:.2f}:linear=true"
    )


def build_audio_output_args(
    has_audio: bool, loudnorm: bool = True, loudnorm_filter: Optional[str] = None
) -> List[str]:
    """Audio encode args (with optional loudness normalisation) or `-an`."""
    if not has_audio:
        return ["-an"]
    args: List[str] = []
    if loudnorm:
        args += ["-af", loudnorm_filter or LOUDNORM_FILTER]
    args += ["-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", "48000"]
    return args


def subtitles_filter_fragment(
    ass_path: Path, fonts_dir: Optional[Path] = None
) -> str:
    """ffmpeg `subtitles` filter fragment burning an ASS file (with fonts dir)."""
    fragment = f"subtitles=filename={ffmpeg_escape_filter_path(ass_path)}"
    if fonts_dir:
        fragment += f":fontsdir={ffmpeg_escape_filter_path(fonts_dir)}"
    return fragment


# Ranges closer than this in source order are cut from one seeked input window.
SOURCE_WINDOW_GAP_SECONDS = 20.0


def plan_source_windows(
    keep_ranges: List[Tuple[float, float]],
    max_gap: float = SOURCE_WINDOW_GAP_SECONDS,
) -> Tuple[List[Tuple[float, float]], List[Tuple[int, float, float]]]:
    """Seekable input windows for ranges cut out of a (possibly hours-long) source.

    Trimming ranges out of a single full input decodes the whole source up to
    the last range, which on a long livestream takes longer than the render
    timeout. When ranges play out of source order (a hook teaser before the
    clip), every frame of the earlier ranges also waits in memory until concat
    reaches them. Each window is therefore its own input, opened with a fast
    ``-ss`` seek. Ranges that follow each other closely in source order share
    a window; an out-of-order range or a long gap starts a new one.

    Returns the windows as (start, end) source seconds and, for every range in
    play order, (window index, start, end) relative to its window.
    """
    windows: List[List[float]] = []
    owners: List[int] = []
    for start, end in keep_ranges:
        if windows and windows[-1][1] - 0.001 <= start <= windows[-1][1] + max_gap:
            windows[-1][1] = max(windows[-1][1], end)
        else:
            windows.append([start, end])
        owners.append(len(windows) - 1)
    placed = [
        (owner, start - windows[owner][0], end - windows[owner][0])
        for owner, (start, end) in zip(owners, keep_ranges)
    ]
    return [(start, end) for start, end in windows], placed


def source_window_input_args(
    video_path: Path, windows: List[Tuple[float, float]]
) -> List[str]:
    """ffmpeg ``-ss/-t/-i`` arguments opening one input per source window."""
    args: List[str] = []
    for start, end in windows:
        args += ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video_path)]
    return args


def crossfade_fade_for_ranges(keep_ranges: List[Tuple[float, float]]) -> float:
    """Crossfade duration render_source_ranges will use, or 0.0 for hard concat.

    A single source of truth so caption timing (which compacts the same ranges)
    stays perfectly in sync with the crossfade-shortened video timeline.
    """
    ranges = normalize_source_ranges(keep_ranges)
    if len(ranges) < 2 or len(ranges) > 8:
        return 0.0
    # A hook teaser plays ranges out of source order; hard-cut out of the cold
    # open so persisted source maps (which assume concatenation) stay exact.
    if any(ranges[i + 1][0] < ranges[i][0] for i in range(len(ranges) - 1)):
        return 0.0
    durations = [end - start for start, end in ranges]
    if min(durations) < 0.45:
        return 0.0
    fade = min(CROSSFADE_MAX_SECONDS, min(durations) * 0.5)
    return fade if fade >= 0.06 else 0.0


def render_ranges_crossfade_ffmpeg(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    output_path: Path,
    audio_stream: Optional[int],
    transition: str = "fade",
) -> bool:
    """Stitch kept ranges together with short crossfades instead of hard cuts.

    Turns the abrupt jump cuts left by pause/filler removal into quick, smooth
    dissolves (video xfade + audio acrossfade), which read as intentional,
    polished transitions.
    """
    keep_ranges = normalize_source_ranges(keep_ranges)
    n = len(keep_ranges)
    if n < 2:
        return False
    durations = [end - start for start, end in keep_ranges]
    fade = crossfade_fade_for_ranges(keep_ranges)
    if fade <= 0:
        return False
    has_audio = audio_stream is not None
    fps = output_fps_for(video_path)
    windows, placed = plan_source_windows(keep_ranges)

    parts: List[str] = []
    for idx, (window, start, end) in enumerate(placed):
        parts.append(
            f"[{window}:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS,"
            f"fps={fps},format=yuv420p,setsar=1[v{idx}]"
        )
        if has_audio:
            parts.append(
                f"[{window}:a:{audio_stream}]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{idx}]"
            )

    cur_v = "[v0]"
    cumulative = durations[0]
    for i in range(1, n):
        offset = cumulative - fade
        out = f"[vx{i}]"
        parts.append(
            f"{cur_v}[v{i}]xfade=transition={transition}:duration={fade:.3f}:"
            f"offset={offset:.3f}{out}"
        )
        cumulative = cumulative + durations[i] - fade
        cur_v = out

    map_args = ["-map", cur_v]
    if has_audio:
        cur_a = "[a0]"
        for i in range(1, n):
            out = f"[ax{i}]"
            parts.append(f"{cur_a}[a{i}]acrossfade=d={fade:.3f}{out}")
            cur_a = out
        map_args += ["-map", cur_a]

    command = [
        "ffmpeg", "-y", *source_window_input_args(video_path, windows),
        "-filter_complex", ";".join(parts),
        *map_args,
        "-c:v", "libx264", "-preset", INTERMEDIATE_PRESET, "-crf", str(INTERMEDIATE_CRF),
        "-pix_fmt", "yuv420p",
    ]
    if has_audio:
        command += ["-c:a", "aac", "-b:a", "192k"]
    command += ["-movflags", "+faststart", str(output_path)]
    return run_ffmpeg_command(command, timeout=1800).returncode == 0


def render_source_ranges_ffmpeg(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    output_path: Path,
) -> bool:
    """Render source ranges into one intermediate clip using ffmpeg only."""
    keep_ranges = normalize_source_ranges(keep_ranges)
    if not keep_ranges:
        return False

    audio_stream = select_audio_stream_index(video_path)
    has_audio = audio_stream is not None

    if len(keep_ranges) == 1:
        start, end = keep_ranges[0]
        command = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(video_path),
            *audio_stream_map_args(audio_stream),
            "-t",
            f"{end - start:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            INTERMEDIATE_PRESET,
            "-crf",
            str(INTERMEDIATE_CRF),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        return run_ffmpeg_command(command).returncode == 0

    # Smooth a handful of substantial internal cuts with crossfades; fall back to
    # a hard concat for many tiny fragments (heavy filler edits) or on failure.
    if crossfade_fade_for_ranges(keep_ranges) > 0:
        if render_ranges_crossfade_ffmpeg(
            video_path, keep_ranges, output_path, audio_stream
        ):
            return True
        logger.info("Crossfade stitch failed; falling back to hard concat")

    windows, placed = plan_source_windows(keep_ranges)
    filter_parts: List[str] = []
    concat_inputs: List[str] = []
    for idx, (window, start, end) in enumerate(placed):
        filter_parts.append(
            f"[{window}:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{idx}]"
        )
        concat_inputs.append(f"[v{idx}]")
        if has_audio:
            filter_parts.append(
                f"[{window}:a:{audio_stream}]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{idx}]"
            )
            concat_inputs.append(f"[a{idx}]")

    if has_audio:
        filter_parts.append(
            f"{''.join(concat_inputs)}concat=n={len(keep_ranges)}:v=1:a=1[v][a]"
        )
        map_args = ["-map", "[v]", "-map", "[a]"]
    else:
        filter_parts.append(
            f"{''.join(concat_inputs)}concat=n={len(keep_ranges)}:v=1:a=0[v]"
        )
        map_args = ["-map", "[v]"]

    command = [
        "ffmpeg",
        "-y",
        *source_window_input_args(video_path, windows),
        "-filter_complex",
        ";".join(filter_parts),
        *map_args,
        "-c:v",
        "libx264",
        "-preset",
        INTERMEDIATE_PRESET,
        "-crf",
        str(INTERMEDIATE_CRF),
        "-pix_fmt",
        "yuv420p",
    ]
    if has_audio:
        command.extend(["-c:a", "aac", "-b:a", "192k"])
    command.extend(["-movflags", "+faststart", str(output_path)])
    return run_ffmpeg_command(command, timeout=1800).returncode == 0


def burn_ass_subtitles_ffmpeg(
    input_path: Path,
    ass_path: Path,
    output_path: Path,
    fonts_dir: Optional[Path] = None,
) -> bool:
    video_filter = f"{subtitles_filter_fragment(ass_path, fonts_dir)},setsar=1"

    command = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-vf",
        video_filter,
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    return run_ffmpeg_command(command).returncode == 0
