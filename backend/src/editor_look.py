"""How a clip opens in the editor: like the ready clip (who the camera follows, split screen,
captions, title), and how what the person did there survives a new version of the clip.

A prepared clip carries ``LOOK_VERSION`` in its asset.json. One without it (prepared by an older
version, or carried over to a clip rendered with new settings) is refreshed on the next opening:
whatever the person did not touch becomes like the ready clip, the rest stays as they left it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import copy
import logging
import re

logger = logging.getLogger(__name__)

LOOK_VERSION = 2
SPEAKER_FORMATS = {"vertical", "vertical_pan", "vertical_split"}
MIN_SEGMENT_SECONDS = 0.04
SAME_END_SECONDS = 2.0
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
Range = Tuple[float, float]


# ---------------------------------------------------------------- the picture
def read_plan(video_filter: str, width: int, height: int, duration: float) -> Optional[Dict[str, Any]]:
    """The crop of a render, with the slow zoom-in it may have ("push")."""
    from .media.common import KENBURNS_ZOOM_DELTA
    from .media.reframing import crop_framing

    framing = crop_framing(video_filter, width, height, duration)
    if framing and "zoompan=" in video_filter:
        framing["push"] = KENBURNS_ZOOM_DELTA
    return framing


def plan_framing(clean: Path, output_format: str, turns=None, words=None) -> Optional[Dict[str, Any]]:
    """The framing the clip's render makes, planned again (clips rendered before it was kept with them)."""
    from .config import get_config
    from .media.ffmpeg import ffprobe_duration, ffprobe_video_size
    from .media.reframing import build_vertical_filter_plan, detect_speaker_reframe_plan, split_boxes

    width, height = ffprobe_video_size(clean)
    if output_format == "vertical_split":
        plan = detect_speaker_reframe_plan(clean)
        if plan:
            return {"split": split_boxes(plan, width, height)}
    video_filter, _ = build_vertical_filter_plan(
        clean, width, height, turns, words, follow_speaker=get_config().speaker_framing
    )
    return read_plan(video_filter, width, height, ffprobe_duration(clean))


def camera_from(framing: Optional[Dict[str, Any]], duration: float) -> Optional[Dict[str, Any]]:
    """The camera path as the editor uses it: the centre of the crop over time."""
    if not framing or not framing.get("pieces"):
        return None
    half = float(framing["w"]) / 2
    return {
        "pieces": [[a, b, round(x0 + half, 4), round(x1 + half, 4)] for a, b, x0, x1 in framing["pieces"]],
        "push": float(framing.get("push") or 0),
        "duration": round(float(duration), 3),
    }


def split_from(framing: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The two boxes of a split screen, inside the frame."""
    boxes = (framing or {}).get("split")
    if not boxes or len(boxes) != 2:
        return None

    def inside(box):
        x, y = min(max(box["x"], 0), 0.98), min(max(box["y"], 0), 0.98)
        return {"x": x, "y": y, "w": round(max(0.02, min(box["w"], 1 - x)), 4), "h": round(max(0.02, min(box["h"], 1 - y)), 4)}

    return {"top": inside(boxes[0]), "bottom": inside(boxes[1])}


def clip_framing_document(
    output_format: Optional[str], gameplay=None, camera=None, split=None
) -> Dict[str, Any]:
    """The draft's framing that matches the ready clip."""
    if output_format == "original":
        return {"aspect": "original"}
    if gameplay:
        return {"aspect": "vertical", **gameplay}
    if output_format == "vertical_blur":
        return {"aspect": "vertical", "fit": "contain", "background": "blur"}
    if split:
        return {"aspect": "vertical", "layout": "split", "split": split, "follow": bool(camera)}
    return {"aspect": "vertical", "follow": bool(camera)}


# ---------------------------------------------------------------- captions and title
def clip_captions(task: Dict[str, Any], settings: Dict[str, Any], caption_settings: Dict[str, Any]) -> Dict[str, Any]:
    """The draft's caption style that matches the ready clip's."""
    from .caption_templates import CAPTION_TEMPLATES, get_template
    from .font_registry import find_font_path
    from .media.captions import get_scaled_font_size

    name = task.get("caption_template") or "default"
    name = name if name in CAPTION_TEMPLATES else "default"
    template = get_template(name)
    font = task.get("font_family") or template["font_family"]
    if not find_font_path(font, allow_all_user_fonts=True):
        font = template["font_family"]
    color = task.get("font_color") or template["font_color"]
    size = caption_settings.get("font_size") or task.get("font_size") or template["font_size"]
    y = caption_settings.get("position_y")
    return {
        "enabled": settings.get("add_subtitles", True) is not False,
        "font": font,
        "size": max(20, min(132, get_scaled_font_size(int(size), 1080))),
        "color": color if _HEX.match(str(color)) else template["font_color"],
        "accent": template["highlight_color"],
        "y": max(0.1, min(0.9, float(y if y is not None else template["position_y"]))),
        "background": bool(template.get("background")),
        "wordsPerLine": max(1, min(8, int(template["max_words_per_line"]))),
        "template": name,
    }


def title_shown(clip: Dict[str, Any], settings: Dict[str, Any]) -> bool:
    """Whether a ready clip is drawn with its title: what the person chose for it, else the video's setting."""
    shown = clip.get("title_shown")
    return settings.get("title_overlay") is not False if shown is None else bool(shown)


def clip_title_style(clip: Dict[str, Any], settings: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The style a ready clip's title is drawn in: the one picked for it, else the video's."""
    for style in (clip.get("title_style"), settings.get("title_style")):
        if isinstance(style, dict) and style:
            return style
    return None


def clip_title(clip: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    """The draft's title that matches the ready clip's."""
    from .media.title_styles import normalize_title_style

    text = " ".join(str(clip.get("hook_title") or "").split())[:120]
    return {"enabled": bool(text) and title_shown(clip, settings), "text": text, **normalize_title_style(clip_title_style(clip, settings))}


def emphasised(words: List[Dict[str, Any]], extra: Sequence[str] = ()) -> set[int]:
    """Words the ready clip draws in the accent colour (numbers, strong words, picked ones)."""
    from .emoji_captions import annotate_caption_words, normalize_token

    _, found = annotate_caption_words(words, enable_emoji=False)
    picked = {normalize_token(word) for word in extra if normalize_token(word)}
    return found | {i for i, word in enumerate(words) if normalize_token(str(word.get("text", ""))) in picked}


def caption_looks() -> Dict[str, Dict[str, Any]]:
    """What the page needs of each caption template to draw it like the render does."""
    from .caption_templates import CAPTION_TEMPLATES, get_template

    keys = (
        "name", "highlight_color", "emphasis_color", "stroke_color", "stroke_width", "background",
        "word_box", "word_box_color", "uppercase", "shadow", "glow", "animation", "word_pop", "font_color",
    )
    return {name: {key: get_template(name).get(key) for key in keys} for name in CAPTION_TEMPLATES}


def font_facts(names: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """How each font is drawn (font_registry.font_metrics), and "caps" for those whose small letters
    are drawn as capitals."""
    from .font_registry import find_font_path, font_draws_lowercase_as_capitals, font_metrics

    facts = {}
    for name in dict.fromkeys(names):
        path = find_font_path(name, allow_all_user_fonts=True)
        if path:
            facts[name] = {
                **(font_metrics(str(path)) or {"scale": 1.0, "ascent": 0.8, "weight": 400}),
                "caps": font_draws_lowercase_as_capitals(str(path)),
            }
    return facts


# ---------------------------------------------------------------- keeping the person's work
def refresh_document(draft: Dict[str, Any], original: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """``draft`` over a new version of the clip with the same cuts: ``new`` wins wherever the draft is still
    what it was opened with (``original``); zooming alone does not stop the camera from following."""
    result = copy.deepcopy(new)
    for part in ("segments", "effects", "volume", "muted"):
        if draft.get(part) != original.get(part):
            result[part] = copy.deepcopy(draft[part])
    if draft.get("captions") != original.get("captions"):
        result["captions"] = copy.deepcopy(draft["captions"])
    if draft.get("title") is not None and draft.get("title") != original.get("title"):
        result["title"] = copy.deepcopy(draft["title"])
    if draft.get("words") != original.get("words"):
        result["words"] = merge_words(draft["words"], original["words"], new["words"])
    result["framing"] = refresh_framing(draft["framing"], original["framing"], new["framing"])
    return result


def refresh_framing(draft: Dict[str, Any], original: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    if draft == original:
        return copy.deepcopy(new)
    kept = copy.deepcopy(draft)
    if "follow" not in draft:
        # Prepared before the editor followed anyone: only a picture never moved sideways follows now.
        kept["follow"] = bool(new.get("follow")) and draft.get("x", 0.5) == 0.5
    return kept


def merge_words(draft: List[dict], original: List[dict], new: List[dict]) -> List[dict]:
    """The person's corrections (text, timing, marks, deletions, additions) over the clip's words."""
    before = {word["id"]: word for word in original}
    kept = {word["id"]: word for word in draft}
    result = []
    for word in new:
        old = before.get(word["id"])
        if old is None:
            result.append(dict(word))
        elif word["id"] in kept:
            mine = kept[word["id"]]
            result.append({**word, **{key: mine[key] for key in ("start", "end", "text", "highlight") if mine[key] != old[key]}})
    known = {word["id"] for word in new} | set(before)
    result += [dict(word) for word in draft if word["id"] not in known]
    return sorted(result, key=lambda word: word["start"])


class CutMap:
    """Clip time <-> source time over a clip's cuts, the opening teaser apart from the clip itself."""

    def __init__(self, ranges: Sequence[Range]):
        from .show import teaser_count

        self.teaser = teaser_count(list(ranges))
        self.cuts: List[Tuple[float, float, float, bool]] = []  # clip start, source start, source end, teaser
        cursor = 0.0
        for index, (start, end) in enumerate(ranges):
            self.cuts.append((cursor, start, end, index < self.teaser))
            cursor += end - start
        self.duration = cursor

    def to_source(self, start: float, end: float) -> List[Tuple[float, float, bool]]:
        """The source stretches played between two clip times."""
        found = []
        for at, a, b, teaser in self.cuts:
            s, e = max(start, at), min(end, at + b - a)
            if e - s > 1e-6:
                found.append((a + s - at, a + e - at, teaser))
        return found

    def to_clip(self, start: float, end: float, teaser: bool) -> List[Range]:
        """Where a source stretch plays in the clip."""
        found = []
        for at, a, b, first in self.cuts:
            s, e = max(start, a), min(end, b)
            if first == teaser and e - s > 1e-6:
                found.append((at + s - a, at + e - a))
        return found


def _without(duration: float, removed: List[Range]) -> List[Range]:
    kept, cursor = [], 0.0
    for start, end in sorted(removed):
        if start - cursor >= MIN_SEGMENT_SECONDS:
            kept.append((cursor, start))
        cursor = max(cursor, end)
    if duration - cursor >= MIN_SEGMENT_SECONDS:
        kept.append((cursor, duration))
    return kept


def _touching(spots: List[Range], edge: float) -> List[Range]:
    """The spots that go on from ``edge`` without a gap. What was trimmed off an end is only trimmed
    there: when the new cut goes clearly further (asked for with "Ajustar com IA"), it would open a hole in
    the middle. A little further is the same end, settled again: the trim reaches the new one."""
    kept, cursor = [], edge
    if spots and spots[0][0] <= edge + SAME_END_SECONDS:
        spots = [(edge, spots[0][1]), *spots[1:]]
    for start, end in spots:
        if start > cursor + 0.1:
            break
        kept.append((start, end))
        cursor = max(cursor, end)
    return kept


def move_segments(
    segments: List[dict], old: CutMap, new: CutMap, old_duration: float, duration: float
) -> Optional[List[dict]]:
    """The person's cuts on a clip whose moment changed, or None when nothing of them is left."""
    ordered = all(a["end"] <= b["start"] + 1e-3 for a, b in zip(segments, segments[1:]))
    if not ordered:
        # Reordered in the editor: each piece goes where its own minutes play now.
        moved = [
            piece for segment in segments
            for start, end, teaser in old.to_source(segment["start"], segment["end"])
            for piece in new.to_clip(start, end, teaser)
        ]
    else:
        removed = []
        for start, end in _without(old_duration, [(s["start"], s["end"]) for s in segments]):
            spots = sorted(
                spot for a, b, teaser in old.to_source(start, end) for spot in new.to_clip(a, b, teaser)
            )
            if start <= 1e-3:
                spots = _touching(spots, 0.0)
            elif end >= old_duration - 1e-3:
                spots = [(-a, -b) for b, a in _touching(sorted((-b, -a) for a, b in spots), -duration)]
            removed += spots
        moved = _without(duration, removed)
    moved = [(max(0.0, a), min(duration, b)) for a, b in moved]
    moved = [(a, b) for a, b in moved if b - a >= MIN_SEGMENT_SECONDS]
    return [{"id": f"kept-{i}", "start": a, "end": b} for i, (a, b) in enumerate(moved[:100])] or None


def move_words(draft: List[dict], original: List[dict], new: List[dict], old: CutMap, now: CutMap, duration: float) -> List[dict]:
    """The person's corrections on the words of a clip whose moment changed, matched by when they are said."""

    def place(word: dict) -> Optional[Range]:
        for start, end, teaser in old.to_source(word["start"], word["end"]):
            for spot in now.to_clip(start, end, teaser):
                return spot
        return None

    kept = {word["id"]: word for word in draft}
    before = {word["id"] for word in original}
    result = [dict(word) for word in new]
    gone = set()
    for word in original:
        mine = kept.get(word["id"])
        if mine == word:
            continue
        spot = place(word)
        if not spot:
            continue
        middle = (spot[0] + spot[1]) / 2
        match = min(
            (i for i in range(len(result)) if i not in gone),
            key=lambda i: abs((result[i]["start"] + result[i]["end"]) / 2 - middle), default=None,
        )
        if match is None or abs((result[match]["start"] + result[match]["end"]) / 2 - middle) > 0.25:
            continue
        if mine is None:
            gone.add(match)
        else:
            result[match].update({key: mine[key] for key in ("text", "highlight") if mine[key] != word[key]})
    result = [word for i, word in enumerate(result) if i not in gone]
    for index, word in enumerate(word for word in draft if word["id"] not in before):
        spot = place(word)
        if spot and spot[1] <= duration + 0.05:
            result.append({**word, "id": f"mine-{index}", "start": spot[0], "end": spot[1]})
    return sorted(result, key=lambda word: word["start"])


def move_document(
    draft: Dict[str, Any], original: Dict[str, Any], new: Dict[str, Any],
    old_ranges: Sequence[Range], new_ranges: Sequence[Range], old_duration: float, duration: float,
) -> Dict[str, Any]:
    """``draft`` over a new version of the clip whose moment changed ("Ajustar com IA")."""
    old, now = CutMap(old_ranges), CutMap(new_ranges)
    result = refresh_document(
        {**draft, "words": original["words"], "segments": original["segments"]}, original, new
    )
    if draft["segments"] != original["segments"]:
        result["segments"] = move_segments(draft["segments"], old, now, old_duration, duration) or new["segments"]
    if draft["words"] != original["words"]:
        result["words"] = move_words(draft["words"], original["words"], new["words"], old, now, duration)
    return result


def slice_camera(camera: Optional[Dict[str, Any]], start: float, end: float, at: float) -> List[List[float]]:
    """The camera path of one stretch, moved to start at ``at`` (clips joined in the editor)."""
    pieces = []
    for a, b, x0, x1 in (camera or {}).get("pieces") or []:
        s, e = max(a, start), min(b, end)
        if e <= s:
            continue
        slope = (x1 - x0) / (b - a) if b > a else 0
        pieces.append([
            round(at + s - start, 3), round(at + e - start, 3),
            round(x0 + slope * (s - a), 4), round(x0 + slope * (e - a), 4),
        ])
    return pieces
