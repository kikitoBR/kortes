"""Timeline helpers for the video pipeline."""

import logging
from typing import Any
from ..clip_cleanup import DEFAULT_PAUSE_THRESHOLD_MS, default_filtered_words
from typing import Dict
from typing import List
from typing import Optional
from pathlib import Path
from typing import Tuple
from ..clip_cleanup import clip_cleanup_enabled
from ..clip_source_map import normalize_source_ranges
import re

logger = logging.getLogger(__name__)

from .common import (
    CLIP_END_PADDING_SECONDS,
    CLIP_END_SENTENCE_EXTENSION_SECONDS,
    CLIP_START_LEAD_IN_SECONDS,
    CLIP_START_SNAP_WINDOW_SECONDS,
    HOOK_REWIND_SECONDS,
    HOOK_TEASER_MAX_SECONDS,
    HOOK_TEASER_MIN_OFFSET_SECONDS,
    HOOK_TEASER_MIN_SECONDS,
    PAUSE_EDGE_PADDING_SECONDS,
    PAUSE_LEAD_IN_SECONDS,
    PAUSE_TAIL_SECONDS,
    SENTENCE_END_RE,
    SENTENCE_PAUSE_BOUNDARY_SECONDS,
    get_config,
    logger,
)
from .ffmpeg import (
    crossfade_fade_for_ranges,
    ffprobe_duration,
    run_ffmpeg_command,
    select_audio_stream_index,
)
from .transcription import (
    _join_transcript_tokens,
    load_cached_transcript_data,
)


def word_ends_sentence(text: str) -> bool:
    return bool(SENTENCE_END_RE.search((text or "").strip()))


def _natural_end(words: List[Dict[str, Any]], last_end: float) -> Optional[float]:
    """The best place to stop when no sentence closes in reach: a comma, a breath, or at least a whole word."""
    best: Optional[Tuple[float, float]] = None
    for word, following in zip(words, words[1:]):
        word_end = float(word["end"])
        if word_end <= last_end + 0.05:
            continue
        gap = max(0.0, float(following["start"]) - word_end)
        comma = str(word.get("text", "")).rstrip("\"')]}").endswith((",", ";", ":"))
        score = gap + (0.5 if comma else 0.0)
        if best is None:
            # Nothing better than finishing the word being said.
            best = (0.2, word_end + min(gap / 2, CLIP_END_PADDING_SECONDS))
        if score > best[0]:
            best = (score, word_end + min(gap / 2, CLIP_END_PADDING_SECONDS))
    return best[1] if best else None


def extend_keep_ranges_to_sentence_boundary(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    max_extension_seconds: float = CLIP_END_SENTENCE_EXTENSION_SECONDS,
    padding_seconds: float = CLIP_END_PADDING_SECONDS,
) -> List[Tuple[float, float]]:
    """Extend the final source range when a clip end lands mid-sentence.

    The close of the sentence is looked for up to ``max_extension_seconds`` after the end; when it
    is farther away, the clip stops at the most natural break on the way (``_natural_end``).
    """
    normalized = normalize_source_ranges(keep_ranges)
    if not normalized:
        return []

    last_start, last_end = normalized[-1]
    transcript_data = load_cached_transcript_data(video_path)
    if not transcript_data or not transcript_data.get("words"):
        return normalized

    try:
        source_duration = ffprobe_duration(video_path)
    except Exception:
        source_duration = None

    cap_end = last_end + max(0.0, max_extension_seconds)
    if source_duration is not None:
        cap_end = min(cap_end, source_duration)
    if cap_end <= last_end:
        return normalized

    nearby_words = get_absolute_words_in_range(
        transcript_data,
        max(0.0, last_end - 6.0),
        cap_end,
    )
    if not nearby_words:
        return normalized

    boundary_words = [
        word for word in nearby_words if float(word["start"]) <= last_end + 0.05
    ]
    last_boundary_word = boundary_words[-1] if boundary_words else None
    if (
        last_boundary_word
        and float(last_boundary_word["end"]) <= last_end + 0.05
        and word_ends_sentence(str(last_boundary_word.get("text", "")))
    ):
        return normalized

    extended_end = last_end
    for word in nearby_words:
        word_end = float(word["end"])
        if word_end <= last_end + 0.05:
            continue
        extended_end = max(extended_end, word_end)
        if word_ends_sentence(str(word.get("text", ""))):
            # The breath after it, but never the start of the next word.
            padded = extended_end + max(0.0, padding_seconds)
            following = get_absolute_words_in_range(transcript_data, extended_end, padded)
            extended_end = max(extended_end, min(padded, float(following[0]["start"]) - 0.02)) if following else padded
            break
    else:
        extended_end = _natural_end(nearby_words, last_end) or extended_end

    if extended_end <= last_end:
        return normalized
    if source_duration is not None:
        extended_end = min(extended_end, source_duration)
    extended_end = min(extended_end, cap_end + max(0.0, padding_seconds))

    if extended_end - last_start <= 0.05:
        return normalized

    return [*normalized[:-1], (last_start, extended_end)]


def _word_starts_sentence(
    words: List[Dict[str, Any]],
    index: int,
    pause_seconds: float = SENTENCE_PAUSE_BOUNDARY_SECONDS,
) -> bool:
    """Whether ``words[index]`` opens a sentence (punctuation or a clear pause)."""
    if index <= 0:
        return True
    previous = words[index - 1]
    return word_ends_sentence(str(previous.get("text", ""))) or (
        float(words[index]["start"]) - float(previous["end"]) >= pause_seconds
    )


def _sentence_start_word_index(
    words: List[Dict[str, Any]],
    position: float,
    window_seconds: float,
) -> Optional[int]:
    """Index of the word a clip starting near ``position`` should open on.

    Transcript labels are floored to whole seconds, so the intended first word
    starts within one second after ``position``; a sentence opening in that
    second wins (this drops the previous sentence's tail and leading silence).
    Otherwise the start is mid-sentence, so walk back to the sentence's first
    word within ``window_seconds``, falling back to the first word touched.
    """
    for index, word in enumerate(words):
        word_start = float(word["start"])
        if word_start < position - 0.02:
            continue
        if word_start >= position + 1.0:
            break
        if _word_starts_sentence(words, index):
            return index

    first_index = next(
        (
            index
            for index, word in enumerate(words)
            if float(word["end"]) > position + 0.05
        ),
        None,
    )
    if first_index is None or float(words[first_index]["start"]) > position + window_seconds:
        return None

    index = first_index
    while not _word_starts_sentence(words, index):
        if float(words[index - 1]["start"]) < position - window_seconds:
            return first_index
        index -= 1
    return index


def _start_before_word(
    words: List[Dict[str, Any]], index: int, lead_in_seconds: float
) -> float:
    start = float(words[index]["start"]) - lead_in_seconds
    if index > 0:
        start = max(start, float(words[index - 1]["end"]))
    return max(0.0, start)


def _words_near(
    transcript_data: Dict, start: float, end: float
) -> List[Dict[str, Any]]:
    return sorted(
        get_absolute_words_in_range(transcript_data, max(0.0, start), end),
        key=lambda word: float(word["start"]),
    )


def snap_keep_ranges_to_sentence_start(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    window_seconds: float = CLIP_START_SNAP_WINDOW_SECONDS,
    lead_in_seconds: float = CLIP_START_LEAD_IN_SECONDS,
) -> List[Tuple[float, float]]:
    """Snap the clip's opening range to the first word of its sentence.

    The range with the earliest source start is the clip body's opening (a
    hook teaser may be played before it), so only that range moves.
    """
    normalized = normalize_source_ranges(keep_ranges)
    if not normalized:
        return []

    transcript_data = load_cached_transcript_data(video_path)
    if not transcript_data or not transcript_data.get("words"):
        return normalized

    body_index = min(range(len(normalized)), key=lambda i: normalized[i][0])
    range_start, range_end = normalized[body_index]
    # Load extra context so sentence boundaries before the window are visible.
    words = _words_near(
        transcript_data, range_start - window_seconds - 10.0, range_start + window_seconds + 1.0
    )
    if not words:
        return normalized

    index = _sentence_start_word_index(words, range_start, window_seconds)
    if index is None:
        return normalized
    snapped_start = _start_before_word(words, index, lead_in_seconds)
    if abs(snapped_start - range_start) < 0.01 or range_end - snapped_start < 0.5:
        return normalized

    snapped = list(normalized)
    snapped[body_index] = (snapped_start, range_end)
    return snapped


def snap_clip_start_to_sentence(
    video_path: Path, clip_start: float, clip_end: float
) -> float:
    """Sentence-aligned start for raw AI clip bounds (snap before cleanup)."""
    snapped = snap_keep_ranges_to_sentence_start(video_path, [(clip_start, clip_end)])
    return snapped[0][0] if snapped else clip_start


def keep_ranges_transcript_text(
    video_path: Path, keep_ranges: List[Tuple[float, float]]
) -> str:
    """Spoken text of the rendered timeline, in play order."""
    transcript_data = load_cached_transcript_data(video_path)
    words = get_words_for_keep_ranges(transcript_data, keep_ranges)
    return _join_transcript_tokens([str(word["text"]) for word in words])


def build_hook_teaser_range(
    transcript_data: Optional[Dict],
    body_start: float,
    body_end: float,
    hook_start: float,
    hook_end: float,
    min_seconds: float = HOOK_TEASER_MIN_SECONDS,
    max_seconds: float = HOOK_TEASER_MAX_SECONDS,
    min_offset_seconds: float = HOOK_TEASER_MIN_OFFSET_SECONDS,
) -> Optional[Tuple[float, float]]:
    """Word-aligned source range for a cold-open hook teaser, or None.

    ``hook_start``/``hook_end`` are second-floored labels from the analysis.
    The teaser must sit inside the clip body, start at least
    ``min_offset_seconds`` after the body opens (otherwise it is already the
    opening line) and its spoken words must last ``min_seconds``-``max_seconds``.
    """
    if not transcript_data or not transcript_data.get("words"):
        return None
    if hook_end <= hook_start or hook_start < body_start + min_offset_seconds:
        return None
    if hook_end > body_end + 1.0:
        return None

    words = _words_near(transcript_data, body_start, body_end)
    if not words:
        return None

    first = _sentence_start_word_index(words, hook_start, 1.0)
    if first is None:
        return None

    # The labelled end is floored too: the last word ends within a second of it.
    candidates = [
        index
        for index in range(first, len(words))
        if float(words[index]["end"]) <= hook_end + 1.0
    ]
    if not candidates:
        return None

    teaser_start = _start_before_word(words, first, 0.08)
    if teaser_start < body_start + min_offset_seconds:
        return None

    def spoken(index: int) -> float:
        return float(words[index]["end"]) - float(words[first]["start"])

    fitting = [index for index in candidates if spoken(index) <= max_seconds]
    if not fitting:
        return None
    sentence_ends = [
        index
        for index in fitting
        if word_ends_sentence(str(words[index].get("text", "")))
        or (
            index + 1 < len(words)
            and float(words[index + 1]["start"]) - float(words[index]["end"]) >= 0.4
        )
    ]
    last = (sentence_ends or fitting)[-1]
    if spoken(last) < min_seconds:
        return None

    teaser_end = float(words[last]["end"]) + 0.15
    if last + 1 < len(words):
        teaser_end = min(teaser_end, float(words[last + 1]["start"]))
    teaser_end = min(teaser_end, body_end)
    if teaser_end - teaser_start < min_seconds:
        return None
    return (teaser_start, teaser_end)


def add_hook_teaser_to_keep_ranges(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    hook_start: Optional[float],
    hook_end: Optional[float],
    rewind_seconds: float = 0.0,
) -> List[Tuple[float, float]]:
    """Prepend a cold-open teaser of the hook line before the clip body.

    The result is intentionally non-monotonic ([teaser, body...]); everything
    downstream (rendering, captions, source maps) walks ranges in list order.
    With ``rewind_seconds`` a placeholder range of exactly that length is
    appended right after the teaser; the rewind effect later paints over it
    (see ``hook_rewind_point``).
    """
    normalized = normalize_source_ranges(keep_ranges)
    if not normalized or hook_start is None or hook_end is None:
        return normalized
    if any(
        normalized[i][0] > normalized[i + 1][0] for i in range(len(normalized) - 1)
    ):
        return normalized  # already carries a teaser

    teaser = build_hook_teaser_range(
        load_cached_transcript_data(video_path),
        normalized[0][0],
        normalized[-1][1],
        float(hook_start),
        float(hook_end),
    )
    if not teaser:
        return normalized

    # Keep cleanup cuts (pauses, filler words) inside the teaser too.
    teaser_ranges = [
        (max(teaser[0], start), min(teaser[1], end))
        for start, end in normalized
        if min(teaser[1], end) - max(teaser[0], start) >= 0.12
    ]
    teaser_duration = sum(end - start for start, end in teaser_ranges)
    if teaser_duration < HOOK_TEASER_MIN_SECONDS:
        return normalized
    logger.info("Adding %.1fs hook teaser from %.2fs", teaser_duration, teaser[0])
    if rewind_seconds > 0:
        tail_start = teaser_ranges[-1][1]
        tail_end = tail_start + rewind_seconds
        try:
            fits = tail_end <= ffprobe_duration(video_path)
        except Exception:
            fits = False
        if fits:
            teaser_ranges.append((tail_start, tail_end))
    return [*teaser_ranges, *normalized]


def hook_rewind_point(
    keep_ranges: List[Tuple[float, float]],
    rewind_seconds: float = HOOK_REWIND_SECONDS,
) -> Optional[float]:
    """Clip time where the rewind beat starts, or None without one.

    The beat is marked by the teaser's last range: exactly ``rewind_seconds``
    long and contiguous with the range before it (cleanup cuts always leave a
    gap, so real teaser pieces never look like this).
    """
    ranges = normalize_source_ranges(keep_ranges)
    breaks = [i for i in range(1, len(ranges)) if ranges[i][0] < ranges[i - 1][0]]
    if not breaks:
        return None
    prefix = ranges[: breaks[0]]
    if len(prefix) < 2:
        return None
    (_, previous_end), (tail_start, tail_end) = prefix[-2], prefix[-1]
    if abs((tail_end - tail_start) - rewind_seconds) > 0.02 or abs(tail_start - previous_end) > 0.02:
        return None
    at = sum(end - start for start, end in prefix[:-1])
    # The beat replays the last 3x its length of the teaser backwards.
    return at if at >= rewind_seconds * 3 else None


def _parse_hook_label(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parts = [int(part) for part in str(value).strip().split(":")]
    except ValueError:
        return None
    if len(parts) == 2:
        return float(parts[0] * 60 + parts[1])
    if len(parts) == 3:
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    return None


def apply_segment_hook_teaser(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    segment: Dict[str, Any],
    enabled: Optional[bool] = None,
    rewind: bool = False,
) -> List[Tuple[float, float]]:
    """Add the segment's AI-picked hook teaser.

    ``enabled`` is the task's "Ganho inicial" choice; None (API clients that
    don't send it) follows HOOK_FIRST_TEASER. ``rewind`` adds the rewind beat.
    """
    use_teaser = get_config().hook_first_teaser if enabled is None else enabled
    if not use_teaser:
        return normalize_source_ranges(keep_ranges)
    return add_hook_teaser_to_keep_ranges(
        video_path,
        keep_ranges,
        _parse_hook_label(segment.get("hook_start_time")),
        _parse_hook_label(segment.get("hook_end_time")),
        rewind_seconds=HOOK_REWIND_SECONDS if rewind else 0.0,
    )


def parse_timestamp_to_seconds(timestamp_str: str) -> float:
    """Parse timestamp string to seconds."""
    try:
        timestamp_str = timestamp_str.strip()
        logger.info(f"Parsing timestamp: '{timestamp_str}'")  # Debug logging

        if ":" in timestamp_str:
            parts = timestamp_str.split(":")
            if len(parts) == 2:
                minutes, seconds = map(int, parts)
                result = minutes * 60 + seconds
                logger.info(f"Parsed '{timestamp_str}' -> {result}s")
                return result
            elif len(parts) == 3:  # HH:MM:SS format
                hours, minutes, seconds = map(int, parts)
                result = hours * 3600 + minutes * 60 + seconds
                logger.info(f"Parsed '{timestamp_str}' -> {result}s")
                return result

        # Try parsing as pure seconds
        result = float(timestamp_str)
        logger.info(f"Parsed '{timestamp_str}' as seconds -> {result}s")
        return result

    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse timestamp '{timestamp_str}': {e}")
        return 0.0


def seconds_to_mmss(seconds: float) -> str:
    """Format seconds as MM:SS with integer-second precision."""
    total = max(0, int(round(seconds)))
    minutes = total // 60
    secs = total % 60
    return f"{minutes:02d}:{secs:02d}"


def parse_transcript_lines(transcript: str) -> List[Dict[str, Any]]:
    """Parse formatted transcript lines into timestamped records."""
    lines: List[Dict[str, Any]] = []
    pattern = re.compile(
        r"^\[(?P<start>\d{1,3}:\d{2}(?::\d{2})?)\s*-\s*"
        r"(?P<end>\d{1,3}:\d{2}(?::\d{2})?)\]\s*(?P<text>.*)$"
    )
    for raw_line in transcript.splitlines():
        match = pattern.match(raw_line.strip())
        if not match:
            continue
        text = match.group("text").strip()
        speaker = None
        speaker_match = re.match(r"Speaker\s+([^:]+):\s*(.*)$", text)
        if speaker_match:
            speaker = speaker_match.group(1).strip()
            text = speaker_match.group(2).strip()
        lines.append(
            {
                "start": parse_timestamp_to_seconds(match.group("start")),
                "end": parse_timestamp_to_seconds(match.group("end")),
                "start_label": match.group("start"),
                "end_label": match.group("end"),
                "speaker": speaker,
                "text": text,
            }
        )
    return lines


def detect_audio_peak_times(video_path: Path, max_peaks: int = 8) -> List[float]:
    """Loudest seconds of the source (per-second voice energy, measured once)."""
    from .voice_energy import energy_peak_times, energy_zscores, measure_voice_energy

    levels = measure_voice_energy(video_path)
    return energy_peak_times(energy_zscores(levels), max_peaks=max_peaks) if levels else []


def build_clip_signal_summary(video_path: Path, transcript: str) -> str:
    """Build deterministic clipping hints for the LLM ranking step."""
    transcript_lines = parse_transcript_lines(transcript)
    if not transcript_lines:
        return ""

    trigger_pattern = re.compile(
        r"\b(wait|what|no way|seriously|actually|but|however|because|mistake|secret|"
        r"wild|crazy|insane|never|always|nobody|everybody|why|how|haha|laugh|lol|damn|"
        r"shit|fuck|"
        # Portuguese equivalents, so pt-BR recordings get the same hints.
        r"espera|peraí|pera|o quê|que isso|sério|na verdade|mas|porém|porque|por que|"
        r"erro|segredo|absurdo|loucura|insano|nunca|sempre|ninguém|todo mundo|como|"
        r"kkk+|hahaha+|rsrs|caramba|nossa|meu deus|cara|porra|caralho)\b",
        re.IGNORECASE,
    )
    story_turn_pattern = re.compile(
        r"\b(I|we)\s+(thought|realized|found|learned|made|lost|won)\b|"
        r"\b(eu|a gente|nós)\s+(pensei|achei|percebi|descobri|aprendi|fiz|perdi|ganhei|"
        r"pensamos|percebemos|descobrimos|aprendemos|fizemos|perdemos|ganhamos)\b",
        re.IGNORECASE,
    )
    candidates: List[Tuple[float, Dict[str, Any], str]] = []
    audio_peaks = detect_audio_peak_times(video_path)

    for idx, line in enumerate(transcript_lines):
        text = line["text"]
        score = 0.0
        reasons: List[str] = []
        if trigger_pattern.search(text):
            score += 2.0
            reasons.append("trigger phrase")
        if "?" in text:
            score += 1.5
            reasons.append("question/hook")
        if "!" in text:
            score += 1.0
            reasons.append("emphatic delivery")
        if story_turn_pattern.search(text):
            score += 1.0
            reasons.append("story turn")
        if len(text.split()) <= 8:
            score += 0.5
            reasons.append("short punchy line")

        previous_line = transcript_lines[idx - 1] if idx > 0 else None
        next_line = transcript_lines[idx + 1] if idx + 1 < len(transcript_lines) else None
        if previous_line and line["start"] - previous_line["end"] >= 1.0:
            score += 1.0
            reasons.append("pause before line")
        if previous_line and previous_line.get("speaker") and line.get("speaker"):
            if previous_line["speaker"] != line["speaker"] and line["end"] - line["start"] <= 6:
                score += 1.25
                reasons.append("rapid speaker turn")
        if next_line and next_line.get("speaker") and line.get("speaker"):
            if next_line["speaker"] != line["speaker"] and next_line["end"] - line["start"] <= 10:
                score += 1.0
                reasons.append("back-and-forth")
        if any(line["start"] <= peak <= line["end"] for peak in audio_peaks):
            score += 1.25
            reasons.append("audio energy peak")

        if score > 0:
            candidates.append((score, line, ", ".join(reasons)))

    candidates.sort(key=lambda item: item[0], reverse=True)
    summary_lines = [
        "Deterministic clip-worthiness signals to consider before ranking:",
    ]
    for score, line, reason in candidates[:12]:
        summary_lines.append(
            f"- [{line['start_label']} - {line['end_label']}] score={score:.1f}: {reason}; {line['text']}"
        )
    return "\n".join(summary_lines)


def get_words_in_range(
    transcript_data: Dict, clip_start: float, clip_end: float
) -> List[Dict]:
    """Extract words that fall within a clip timerange."""
    if not transcript_data or not transcript_data.get("words"):
        return []

    clip_start_ms = int(clip_start * 1000)
    clip_end_ms = int(clip_end * 1000)

    relevant_words = []
    for word_data in transcript_data["words"]:
        word_start = word_data["start"]
        word_end = word_data["end"]

        if word_start < clip_end_ms and word_end > clip_start_ms:
            relative_start = max(0, (word_start - clip_start_ms) / 1000.0)
            relative_end = min(
                (clip_end_ms - clip_start_ms) / 1000.0,
                (word_end - clip_start_ms) / 1000.0,
            )

            if relative_end > relative_start:
                relevant_words.append(
                    {
                        "text": word_data["text"],
                        "start": relative_start,
                        "end": relative_end,
                        "confidence": word_data.get("confidence", 1.0),
                    }
                )

    return relevant_words


def get_absolute_words_in_range(
    transcript_data: Dict, clip_start: float, clip_end: float
) -> List[Dict[str, Any]]:
    """Extract absolute-timing words that overlap a clip timerange."""
    if not transcript_data or not transcript_data.get("words"):
        return []

    clip_start_ms = int(clip_start * 1000)
    clip_end_ms = int(clip_end * 1000)

    relevant_words: List[Dict[str, Any]] = []
    for word_data in transcript_data["words"]:
        word_start = int(word_data["start"])
        word_end = int(word_data["end"])
        overlap_start = max(word_start, clip_start_ms)
        overlap_end = min(word_end, clip_end_ms)

        if overlap_end <= overlap_start:
            continue

        relevant_words.append(
            {
                "text": word_data["text"],
                "start": overlap_start / 1000.0,
                "end": overlap_end / 1000.0,
                "confidence": word_data.get("confidence", 1.0),
                "speaker": word_data.get("speaker"),
            }
        )

    return relevant_words


def _normalize_cleanup_token(value: str) -> str:
    return re.sub(r"[^a-z0-9']+", "", value.lower())


def _build_cleanup_phrases(
    remove_filler_words: bool,
    filtered_words: Optional[List[str]],
    language_code: Optional[str] = "en",
) -> List[List[str]]:
    raw_phrases: List[str] = []
    if remove_filler_words:
        raw_phrases.extend(default_filtered_words(language_code))
    raw_phrases.extend(filtered_words or [])

    normalized_phrases: List[List[str]] = []
    seen: set[tuple[str, ...]] = set()
    for phrase in raw_phrases:
        tokens = [
            _normalize_cleanup_token(part)
            for part in phrase.split()
            if _normalize_cleanup_token(part)
        ]
        if not tokens:
            continue
        key = tuple(tokens)
        if key in seen:
            continue
        seen.add(key)
        normalized_phrases.append(tokens)

    normalized_phrases.sort(key=len, reverse=True)
    return normalized_phrases


def _merge_intervals(intervals: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    if not intervals:
        return []

    merged: List[Tuple[float, float]] = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
            continue
        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def get_transcript_text_in_range(
    transcript_data: Dict, clip_start: float, clip_end: float
) -> str:
    """Return transcript text reconstructed from exact cached word timings."""
    relevant_words = get_words_in_range(transcript_data, clip_start, clip_end)
    if not relevant_words:
        return ""
    return _join_transcript_tokens([word["text"] for word in relevant_words])


def build_clip_keep_ranges(
    video_path: Path,
    clip_start: float,
    clip_end: float,
    cleanup_settings: Optional[Dict[str, Any]] = None,
) -> List[Tuple[float, float]]:
    """Build source-video keep ranges after removing pauses and filtered words."""
    if clip_end <= clip_start:
        return []

    settings = cleanup_settings or {}
    if not clip_cleanup_enabled(settings):
        return [(clip_start, clip_end)]

    transcript_data = load_cached_transcript_data(video_path)
    if not transcript_data or not transcript_data.get("words"):
        return [(clip_start, clip_end)]

    relevant_words = get_absolute_words_in_range(transcript_data, clip_start, clip_end)
    if not relevant_words:
        return [(clip_start, clip_end)]

    removal_intervals: List[Tuple[float, float]] = []
    pause_threshold_seconds = max(
        0.25, float(settings.get("pause_threshold_ms", DEFAULT_PAUSE_THRESHOLD_MS)) / 1000.0
    )
    cut_long_pauses = bool(settings.get("cut_long_pauses"))

    filler_indices: set[int] = set()
    phrase_tokens = _build_cleanup_phrases(
        bool(settings.get("remove_filler_words")),
        settings.get("filtered_words"),
        transcript_data.get("language_code"),
    )
    if phrase_tokens:
        normalized_words = [
            _normalize_cleanup_token(word["text"]) for word in relevant_words
        ]
        idx = 0
        while idx < len(relevant_words):
            matched_length = 0
            for phrase in phrase_tokens:
                end_idx = idx + len(phrase)
                if end_idx > len(normalized_words):
                    continue
                if normalized_words[idx:end_idx] == phrase:
                    matched_length = len(phrase)
                    break

            if matched_length:
                removal_intervals.append(
                    (
                        relevant_words[idx]["start"],
                        relevant_words[idx + matched_length - 1]["end"],
                    )
                )
                filler_indices.update(range(idx, idx + matched_length))
                idx += matched_length
                continue

            idx += 1

    # Removed fillers count as silence, so "point. um... next" compresses as one
    # pause rather than leaving dead air on both sides of the cut filler.
    spoken_words = [
        word for index, word in enumerate(relevant_words) if index not in filler_indices
    ]
    if not spoken_words:
        # Nothing but filtered words: cutting them would leave only dead air.
        return [(clip_start, clip_end)]
    if cut_long_pauses:
        # Compress long pauses instead of cutting them out entirely: keep a
        # short breath of silence on each side so the edit doesn't sound
        # clipped and the junction crossfade only blends silence.
        def compress_pause(
            silence_start: float, silence_end: float, keep_before: float, keep_after: float
        ) -> None:
            removal_start = silence_start + keep_before
            removal_end = silence_end - keep_after
            if removal_end - removal_start >= 0.05:
                removal_intervals.append((removal_start, removal_end))

        leading_gap = spoken_words[0]["start"] - clip_start
        if leading_gap >= pause_threshold_seconds:
            compress_pause(clip_start, spoken_words[0]["start"], 0.0, PAUSE_LEAD_IN_SECONDS)

        for current, nxt in zip(spoken_words, spoken_words[1:]):
            gap = nxt["start"] - current["end"]
            if gap >= pause_threshold_seconds:
                compress_pause(
                    current["end"],
                    nxt["start"],
                    PAUSE_EDGE_PADDING_SECONDS,
                    PAUSE_EDGE_PADDING_SECONDS,
                )

        trailing_gap = clip_end - spoken_words[-1]["end"]
        if trailing_gap >= pause_threshold_seconds:
            compress_pause(spoken_words[-1]["end"], clip_end, PAUSE_TAIL_SECONDS, 0.0)

    merged_removals = _merge_intervals(removal_intervals)
    if not merged_removals:
        return [(clip_start, clip_end)]

    keep_ranges: List[Tuple[float, float]] = []
    cursor = clip_start
    for removal_start, removal_end in merged_removals:
        if removal_start - cursor >= 0.12:
            keep_ranges.append((cursor, removal_start))
        cursor = max(cursor, removal_end)

    if clip_end - cursor >= 0.12:
        keep_ranges.append((cursor, clip_end))

    total_kept = sum(max(0.0, end - start) for start, end in keep_ranges)
    if not keep_ranges or total_kept < 0.5:
        return [(clip_start, clip_end)]

    return keep_ranges


MIN_DURATION_MARGIN_SECONDS = 0.5


def _append_ranges(
    ranges: List[Tuple[float, float]], extra: List[Tuple[float, float]]
) -> List[Tuple[float, float]]:
    """Join two ordered range lists, merging the pieces that touch."""
    joined = list(ranges)
    for start, end in extra:
        if joined and start - joined[-1][1] <= 0.01:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def extend_keep_ranges_to_min_duration(
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    min_seconds: float,
    cleanup_settings: Optional[Dict[str, Any]] = None,
    window: Optional[Tuple[float, float]] = None,
) -> List[Tuple[float, float]]:
    """Make a clip last at least ``min_seconds`` once cut (YouTube only pays 60 s+).

    Pause cleanup, sentence snapping and the review can leave a "Longo" clip at
    58 s. The missing time is taken after the end (cleaned the same way), then
    the end goes on to the close of that sentence; at the end of the source (or
    of a live's window) it is taken before the start instead.
    """
    ranges = normalize_source_ranges(keep_ranges)
    if not ranges or not min_seconds or min_seconds <= 0:
        return ranges

    def total(items: List[Tuple[float, float]]) -> float:
        return sum(end - start for start, end in items)

    if total(ranges) >= min_seconds:
        return ranges

    try:
        source_duration = ffprobe_duration(video_path)
    except Exception:
        source_duration = None
    lower = max(0.0, window[0]) if window else 0.0
    upper = source_duration
    if window:
        upper = window[1] if upper is None else min(upper, window[1])

    target = float(min_seconds) + MIN_DURATION_MARGIN_SECONDS
    for _ in range(6):
        missing = target - total(ranges)
        if missing <= 0:
            break
        last_end = ranges[-1][1]
        new_end = last_end + missing
        if upper is not None:
            new_end = min(new_end, upper)
        if new_end - last_end > 0.05:
            extra = build_clip_keep_ranges(video_path, last_end, new_end, cleanup_settings)
            # A cleaned stretch of pure silence keeps almost nothing: take it raw.
            if total(extra) < 0.05:
                extra = [(last_end, new_end)]
            ranges = _append_ranges(ranges, extra)
            continue
        first_start = ranges[0][0]
        new_start = max(lower, first_start - missing)
        if first_start - new_start <= 0.05:
            break
        extra = build_clip_keep_ranges(video_path, new_start, first_start, cleanup_settings)
        if total(extra) < 0.05:
            extra = [(new_start, first_start)]
        ranges = _append_ranges(extra, ranges)

    extended = extend_keep_ranges_to_sentence_boundary(video_path, ranges)
    if upper is not None and extended:
        last_start, last_end = extended[-1]
        extended[-1] = (last_start, min(last_end, upper))
    if total(extended) < min_seconds:
        logger.warning(
            "Clip stays at %.1fs: no more source to reach %.0fs", total(extended), min_seconds
        )
    return extended


def build_keep_ranges_from_source_ranges(
    video_path: Path,
    source_ranges: List[Tuple[float, float]],
    cleanup_settings: Optional[Dict[str, Any]] = None,
) -> List[Tuple[float, float]]:
    """Apply cleanup to a list of source ranges while preserving their ordering."""
    normalized_ranges = normalize_source_ranges(source_ranges)
    if not normalized_ranges:
        return []

    keep_ranges: List[Tuple[float, float]] = []
    for range_start, range_end in normalized_ranges:
        keep_ranges.extend(
            build_clip_keep_ranges(
                video_path,
                range_start,
                range_end,
                cleanup_settings,
            )
        )
    return normalize_source_ranges(keep_ranges)


def get_words_for_keep_ranges(
    transcript_data: Dict, keep_ranges: List[Tuple[float, float]]
) -> List[Dict[str, Any]]:
    """Project transcript word timings into the output timeline after cuts.

    When the kept ranges are stitched with crossfades (see
    ``crossfade_fade_for_ranges``) each junction shortens the timeline by the
    fade duration, so word offsets are pulled earlier by the same amount to keep
    captions locked to the spoken audio.
    """
    if not transcript_data or not transcript_data.get("words") or not keep_ranges:
        return []

    fade = crossfade_fade_for_ranges(keep_ranges)
    relevant_words: List[Dict[str, Any]] = []
    timeline_offset = 0.0

    for index, (keep_start, keep_end) in enumerate(keep_ranges):
        if index > 0:
            timeline_offset -= fade  # account for the crossfade overlap
        range_words = get_absolute_words_in_range(transcript_data, keep_start, keep_end)
        for word in range_words:
            relevant_words.append(
                {
                    "text": word["text"],
                    "start": timeline_offset + (word["start"] - keep_start),
                    "end": timeline_offset + (word["end"] - keep_start),
                    "confidence": word.get("confidence", 1.0),
                    "speaker": word.get("speaker"),
                }
            )
        timeline_offset += keep_end - keep_start

    return relevant_words
