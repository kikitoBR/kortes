"""Captions helpers for the video pipeline."""

from itertools import combinations
import unicodedata
from typing import Any
from typing import Dict
from ..font_registry import FONTS_DIR
from typing import List
from typing import Optional
from ..emoji_captions import POWER_WORDS
from pathlib import Path
from typing import Tuple
from ..emoji_captions import annotate_caption_words
from ..font_registry import find_font_path
from ..font_registry import get_font_family_name
from ..font_registry import get_font_glyph_map
from ..font_registry import font_draws_lowercase_as_capitals
from ..font_registry import font_cap_height_ratio
from ..caption_templates import get_template
from ..clip_source_map import normalize_source_ranges
from ..emoji_captions import normalize_token
import cv2
import numpy as np
import tempfile
from .common import (
    EMOJI_FONT_NAME,
    HOOK_TITLE_MIN_SECONDS,
    HOOK_TITLE_SECONDS,
    HOOK_TITLE_TOP_MARGIN_FRAC,
    _EMOJI_SUPPORT_CACHE,
    logger,
)
from .ffmpeg import (
    crossfade_fade_for_ranges,
    run_ffmpeg_command,
    subtitles_filter_fragment,
)
from .transcription import (
    load_cached_transcript_data,
)
from .timeline import (
    get_words_for_keep_ranges,
    get_words_in_range,
)


def get_scaled_font_size(base_font_size: int, video_width: int) -> int:
    """Scale caption font size by output width while preserving user choices.

    Template defaults remain readable on 1080-wide vertical clips, while the
    full 12-72 UI range produces a meaningful, monotonic size change.
    """
    scaled_size = round(base_font_size * (video_width / 560.0))
    return max(26, min(132, scaled_size))


def get_subtitle_max_width(video_width: int) -> int:
    """Return max subtitle text width with horizontal safe margins."""
    horizontal_padding = max(40, int(video_width * 0.06))
    return max(200, video_width - (horizontal_padding * 2))


def get_safe_vertical_position(
    video_height: int, text_height: int, position_y: float
) -> int:
    """Return subtitle y position clamped inside a top/bottom safe area."""
    min_top_padding = max(40, int(video_height * 0.05))
    min_bottom_padding = max(120, int(video_height * 0.10))

    desired_y = int(video_height * position_y - text_height // 2)
    max_y = video_height - min_bottom_padding - text_height
    return max(min_top_padding, min(desired_y, max_y))


def emoji_rendering_supported() -> bool:
    """Whether this environment's libass renders COLOUR emojis (cached, one-shot).

    Caption emojis are only injected when this returns True, so we never burn
    ugly ".notdef" tofu boxes if the runtime's libass/FreeType can't rasterise
    the bundled colour-emoji font. The captions still get keyword emphasis either
    way. The probe burns a single emoji and checks the frame for saturated colour.
    """
    global _EMOJI_SUPPORT_CACHE
    if _EMOJI_SUPPORT_CACHE is not None:
        return _EMOJI_SUPPORT_CACHE

    result = False
    try:
        with tempfile.TemporaryDirectory(prefix="supoclip_emojiprobe_") as probe_dir:
            root = Path(probe_dir)
            ass = root / "probe.ass"
            frame = root / "probe.png"
            ass.write_text(
                "[Script Info]\n"
                "ScriptType: v4.00+\nPlayResX: 120\nPlayResY: 120\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, "
                "BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, Encoding\n"
                f"Style: D,{EMOJI_FONT_NAME},90,&H00FFFFFF,&H00000000,&H00000000,0,1,0,0,5,1\n\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
                "Effect, Text\n"
                "Dialogue: 0,0:00:00.00,0:00:01.00,D,,0,0,0,,"
                "{\\pos(60,60)}\U0001F525\n",
                encoding="utf-8",
            )
            fonts = FONTS_DIR if FONTS_DIR.exists() else None
            fragment = subtitles_filter_fragment(ass, fonts)
            command = [
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=120x120:d=1",
                "-vf", fragment,
                "-frames:v", "1",
                str(frame),
            ]
            if run_ffmpeg_command(command, timeout=60).returncode == 0 and frame.exists():
                # Not imread: on Windows it cannot open a path with an accent.
                image = cv2.imdecode(np.frombuffer(frame.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise RuntimeError("probe frame unreadable")
                arr = image.astype(np.int16)
                spread = arr.max(axis=2) - arr.min(axis=2)  # 0 for grey/tofu
                result = int((spread > 40).sum()) > 30
    except Exception as exc:
        logger.info("Emoji support probe failed (%s); disabling caption emojis", exc)
        result = False

    _EMOJI_SUPPORT_CACHE = result
    logger.info("Caption colour-emoji rendering supported: %s", result)
    return result


def ass_timestamp(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds - (hours * 3600) - (minutes * 60)
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def hex_to_ass_color(
    value: Optional[str], fallback: str = "#FFFFFF", include_alpha: bool = True
) -> str:
    value = (value or fallback).strip()
    if value.startswith("#"):
        value = value[1:]
    alpha = 0
    if len(value) == 8:
        css_alpha = int(value[6:8], 16)
        alpha = 255 - css_alpha
        value = value[:6]
    if len(value) != 6:
        value = fallback.lstrip("#")
        if len(value) == 8:
            css_alpha = int(value[6:8], 16)
            alpha = 255 - css_alpha
            value = value[:6]
    red, green, blue = value[0:2], value[2:4], value[4:6]
    alpha_part = f"{alpha:02X}" if include_alpha else "00"
    return f"&H{alpha_part}{blue}{green}{red}&"


def escape_ass_text(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\n", " ")
        .strip()
    )


def ass_font_name(font_family: Optional[str]) -> str:
    if not font_family:
        return "Arial"
    font_path = find_font_path(font_family, allow_all_user_fonts=True)
    if font_path:
        return get_font_family_name(Path(font_path)) or Path(font_path).stem
    return font_family or "Arial"


def ass_fonts_dir(font_family: Optional[str]) -> Optional[Path]:
    if not font_family:
        return FONTS_DIR if FONTS_DIR.exists() else None
    font_path = find_font_path(font_family, allow_all_user_fonts=True)
    if font_path:
        return font_path.parent
    return FONTS_DIR if FONTS_DIR.exists() else None


# Heavy font with full Latin coverage, used only for letters the caption font
# cannot draw (e.g. THEBOLDFONT has no accented letters at all).
CAPTION_FALLBACK_FONT_FILE = FONTS_DIR / "Poppins-ExtraBold.ttf"


class CaptionFontCoverage:
    """Keeps accented words readable in display fonts with partial coverage.

    Without this, libass silently pulls missing letters from whatever system
    font it finds, so "ilusão" in a caps-only font renders as "ILUSãO".
    """

    def __init__(self, font_family: Optional[str], font_name: str):
        self.font_name = font_name
        font_path = (
            find_font_path(font_family, allow_all_user_fonts=True) if font_family else None
        )
        self.glyphs = get_font_glyph_map(str(font_path)) if font_path else None
        self.caps_only = bool(font_path) and font_draws_lowercase_as_capitals(str(font_path))
        self.fallback_name = (
            get_font_family_name(CAPTION_FALLBACK_FONT_FILE)
            if self.glyphs and CAPTION_FALLBACK_FONT_FILE.exists()
            else None
        )
        # Size the fallback letters so their capitals match the caption font's.
        self.fallback_scale = 1.0
        primary_caps = font_cap_height_ratio(str(font_path)) if font_path else None
        fallback_caps = (
            font_cap_height_ratio(str(CAPTION_FALLBACK_FONT_FILE)) if self.fallback_name else None
        )
        if primary_caps and fallback_caps:
            self.fallback_scale = min(1.8, max(0.6, primary_caps / fallback_caps))

    def prepare(self, text: str) -> str:
        # A caps-only font already shows a-z as capitals, so uppercasing only
        # changes how the fallback letters look.
        return text.upper() if self.caps_only else text

    def plain(self, text: str) -> str:
        """``text`` with only letters this font has (an accented one it lacks becomes its base letter)."""
        if not self.glyphs or not self.fallback_name:
            return text

        def own(char: str) -> str:
            if ord(char) <= 127 or ord(char) in self.glyphs or char.isspace():
                return char
            base = unicodedata.normalize("NFKD", char)[0]
            return base if ord(base) <= 127 else "O"

        return "".join(own(char) for char in text)

    def render(self, escaped: str, size: Optional[float] = None) -> str:
        """Wrap runs of letters the font lacks in a fallback-font override.

        ``size`` is the font size in effect, restored after each run.
        """
        if not self.glyphs or not self.fallback_name:
            return escaped
        scaled = size and abs(self.fallback_scale - 1.0) > 0.03
        enter = "{\\fn" + self.fallback_name
        leave = "{\\fn" + self.font_name
        if scaled:
            enter += f"\\fs{round(size * self.fallback_scale)}"
            leave += f"\\fs{round(size)}"
        enter += "}"
        leave += "}"
        out: List[str] = []
        in_fallback = False
        for char in escaped:
            missing = ord(char) > 127 and ord(char) not in self.glyphs and not char.isspace()
            if missing != in_fallback:
                out.append(enter if missing else leave)
                in_fallback = missing
            out.append(char)
        if in_fallback:
            out.append(leave)
        return "".join(out)


def _balance_title_lines(words: List[str], max_chars: int) -> List[str]:
    """Split title words into one line, or two lines balanced around the middle."""
    text = " ".join(words)
    if len(text) <= max_chars or len(words) < 2:
        return [text]
    best_lines = [text]
    best_longest = len(text)
    for i in range(1, len(words)):
        first = " ".join(words[:i])
        second = " ".join(words[i:])
        longest = max(len(first), len(second))
        if longest < best_longest:
            best_longest = longest
            best_lines = [first, second]
    return best_lines


def split_title_lines(words: List[str], max_chars: int, max_lines: int = 3) -> List[str]:
    """The fewest lines (up to ``max_lines``) whose longest fits ``max_chars``,
    split where the lines come out most even; the most even 3-line split otherwise."""
    if not words:
        return [""]
    best: List[str] = [" ".join(words)]
    for count in range(1, min(max_lines, len(words)) + 1):
        best_longest = None
        for cuts in combinations(range(1, len(words)), count - 1):
            bounds = (0, *cuts, len(words))
            lines = [" ".join(words[a:b]) for a, b in zip(bounds, bounds[1:])]
            longest = max(len(line) for line in lines)
            if best_longest is None or longest < best_longest:
                best_longest, candidate = longest, lines
        best = candidate
        if best_longest <= max_chars:
            break
    return best


def build_hook_title_ass(
    hook_title: str,
    template: Dict[str, Any],
    video_width: int,
    video_height: int,
    output_duration: float,
    font_name: str,
    caption_font_px: int,
    coverage: Optional[CaptionFontCoverage] = None,
    style: Optional[Dict[str, Any]] = None,
    output_format: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """Build the (style_lines, dialogue_events) for a burned-in hook title.

    ``style`` (`media/title_styles.py`) picks the band behind the text, where the
    block sits, its accent colour, size and whether it stays the whole clip. Every
    line is its own event placed with \\pos, so each can have its own band colour.
    Same font as the captions, power words and numbers in the accent colour on the
    outlined styles, and a quick fade+pop entrance.
    """
    from .title_styles import SIZES, normalize_title_style, title_center

    style = normalize_title_style(style)
    preset = style["preset"]
    boxed = preset in {"faixa", "duas_cores", "faixa_cor"}
    uppercase = boxed or bool(template.get("uppercase"))
    title_text = hook_title.upper() if uppercase else hook_title
    if coverage:
        title_text = coverage.prepare(title_text)

    accent = hex_to_ass_color(style["color"], "#E11D2E")
    white = hex_to_ass_color("#FFFFFF")
    black = hex_to_ass_color("#000000")
    template_primary = hex_to_ass_color(template.get("font_color"), "#FFFFFF")

    # Lines are balanced for a big headline, then the font grows until the longest
    # line fills ~82% of the width (bounded, and scaled by the chosen size).
    scale = SIZES[style["size"]]
    side = max(48, int(video_width * HOOK_TITLE_TOP_MARGIN_FRAC))
    usable_width = video_width - 2 * side
    char_w = 0.6 if uppercase else 0.54
    target_px = video_width * 0.068 * scale
    max_chars = max(10, int(usable_width / (target_px * char_w)))
    lines = split_title_lines(title_text.split(), max_chars)
    longest = max(len(line) for line in lines)
    fill_px = usable_width * 0.92 / (max(longest, 1) * char_w)
    hook_px = int(max(video_width * 0.04, min(fill_px, video_width * 0.085 * scale)))

    pad = max(8, hook_px // 4)  # band padding around the text
    if boxed:
        step = hook_px * 1.12 + pad * 1.7
        outline_px = pad
    else:
        step = hook_px * 1.14
        outline_px = max(3, round(hook_px / (7 if preset == "destaque" else 11)))
    shadow_px = 0 if boxed else max(2, hook_px // 20)

    block = step * len(lines)
    center = title_center(style, output_format) * video_height
    lowest, highest = 0.05 * video_height + block / 2, 0.95 * video_height - block / 2
    center = min(max(center, lowest), max(lowest, highest))
    first_y = center - step * (len(lines) - 1) / 2

    style_lines = [
        f"Style: Hook,{font_name},{hook_px},{white},&H000000FF,{black},&H80000000,"
        f"1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},5,0,0,0,1",
        f"Style: HookBox,{font_name},{hook_px},{white},&H000000FF,{accent},&H00000000,"
        f"1,0,0,0,100,100,0,0,3,{pad},0,5,0,0,0,1",
    ]

    def line_colors(index: int) -> Tuple[str, str, str]:
        """(style, text colour, band colour) of one line."""
        last = index == len(lines) - 1
        if preset == "faixa":
            return "HookBox", white, black
        if preset == "faixa_cor":
            return "HookBox", white, accent
        if preset == "duas_cores":
            return ("HookBox", white, accent) if last else ("HookBox", black, white)
        if preset == "destaque":
            return "Hook", accent, black
        return "Hook", template_primary, black

    start = 0.12
    end = min(HOOK_TITLE_SECONDS, max(HOOK_TITLE_MIN_SECONDS, output_duration - 0.25))
    if style["duration"] == "always":
        end = max(start + 0.5, output_duration - 0.05)
    if output_duration <= HOOK_TITLE_MIN_SECONDS:
        start, end = 0.0, max(0.5, output_duration)
    pop = r"\fscx90\fscy90\t(0,160,\fscx100\fscy100)" if template.get("word_pop", True) else ""

    events: List[str] = []
    for index, line in enumerate(lines):
        style_name, text_color, band_color = line_colors(index)
        spans: List[str] = []
        for word in line.split():
            disp = escape_ass_text(word)
            if coverage:
                disp = coverage.render(disp, hook_px)
            if preset == "classico":
                token = normalize_token(word)
                accented = bool(token) and (token in POWER_WORDS or any(c.isdigit() for c in token))
                spans.append(f"{{\\c{accent if accented else text_color}}}{disp}")
            else:
                spans.append(disp)
        y = first_y + index * step
        # Lines enter one after another (80 ms apart).
        delay = index * 80
        # The dark band of "faixa" lets a little of the video through.
        band_alpha = r"\3a&H38&" if preset == "faixa" else ""
        tags = (
            f"\\an5\\pos({video_width // 2},{round(y)})\\c{text_color}\\3c{band_color}{band_alpha}"
            f"\\fad({160 + delay},240){pop}"
        )
        if boxed and coverage and coverage.plain(line) != line:
            # A letter from the fallback font has a band of its own height, a bump on the line's:
            # the band is drawn by the same words without accents, unseen, and the text goes over it.
            events.append(
                f"Dialogue: 1,{ass_timestamp(start)},{ass_timestamp(end)},{style_name},,0,0,0,,"
                f"{{{tags}\\1a&HFF&}}{escape_ass_text(coverage.plain(line))}"
            )
            style_name, tags = "Hook", f"{tags}\\bord0\\shad0"
        events.append(
            f"Dialogue: 1,{ass_timestamp(start)},{ass_timestamp(end)},{style_name},,0,0,0,,"
            f"{{{tags}}}{' '.join(spans)}"
        )
    return "\n".join(style_lines), events


# A caption line ends at a pause this long, at the end of a sentence, or when the
# next word would not fit across the frame.
CAPTION_BREAK_GAP_SECONDS = 0.6
CAPTION_HOLD_SECONDS = 0.3
_SENTENCE_END = (".", "!", "?", "…")


def clean_caption_words(words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Words in spoken order with sane timings: no empty words, no word that
    starts before the previous one, none that ends before it starts or runs into
    the next one (Whisper and edited clips produce all of these)."""
    usable = []
    for word in words:
        text = str(word.get("text", "")).strip()
        try:
            start, end = float(word["start"]), float(word["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if text:
            usable.append({**word, "text": text, "start": start, "end": end})
    usable.sort(key=lambda item: item["start"])
    for index, word in enumerate(usable):
        if index:
            word["start"] = max(word["start"], usable[index - 1]["start"] + 0.01)
        word["end"] = max(word["end"], word["start"] + 0.05)
        if index + 1 < len(usable):
            word["end"] = min(word["end"], max(usable[index + 1]["start"], word["start"] + 0.05))
    return usable


def caption_chunks(
    words: List[Dict[str, Any]], max_words: int, max_chars: int
) -> List[List[int]]:
    """Group word indexes into caption lines: at most ``max_words`` words and
    ``max_chars`` characters, never across a pause or the end of a sentence."""
    chunks: List[List[int]] = []
    current: List[int] = []
    length = 0
    for index, word in enumerate(words):
        size = len(str(word["text"]))
        if current:
            previous = words[current[-1]]
            if (
                len(current) >= max_words
                or length + 1 + size > max_chars
                or word["start"] - previous["end"] > CAPTION_BREAK_GAP_SECONDS
                or str(previous["text"]).endswith(_SENTENCE_END)
            ):
                chunks.append(current)
                current, length = [], 0
        current.append(index)
        length += size + (1 if length else 0)
    if current:
        chunks.append(current)
    return chunks


def build_assemblyai_ass_subtitles(
    video_path: Path,
    clip_start: float,
    clip_end: float,
    video_width: int,
    video_height: int,
    output_ass_path: Path,
    font_family: Optional[str] = None,
    font_size: Optional[int] = None,
    font_color: Optional[str] = None,
    caption_template: str = "default",
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    caption_cues: Optional[List[Dict[str, Any]]] = None,
    hook_title: Optional[str] = None,
    include_captions: bool = True,
    caption_words: Optional[List[Dict[str, Any]]] = None,
    position_y_override: Optional[float] = None,
    highlight_words: Optional[List[str]] = None,
    title_style: Optional[Dict[str, Any]] = None,
    output_format: Optional[str] = None,
    font_px: Optional[int] = None,
    template_changes: Optional[Dict[str, Any]] = None,
    marked_words: bool = False,
) -> bool:
    """Generate animated word-synced ASS subtitles from cached AssemblyAI words.

    Renders OpusClip-style captions: a per-word active highlight that pops, an
    accent colour on emphasised power/keyword words, contextual emojis, a thick
    scaled outline + drop shadow, and an optional pill behind the active word.
    When ``hook_title`` is set, an AI-written headline is burned into the top
    safe area while the hook plays out (it renders even when word-synced
    captions are unavailable or disabled via ``include_captions``).

    The editor exports through here too: ``font_px`` is the size already in output
    pixels, ``template_changes`` what the person changed in the look, and with
    ``marked_words`` only the words carrying ``highlight`` are emphasised.
    """
    transcript_data = None if marked_words else load_cached_transcript_data(video_path)

    template = {**get_template(caption_template), **(template_changes or {})}
    effective_font_family = font_family or template["font_family"]
    effective_font_size = int(font_size) if font_size else int(template["font_size"])
    effective_font_color = font_color or template["font_color"]
    animation = template.get("animation", "karaoke")

    relevant_words: List[Dict[str, Any]] = list(caption_words or [])
    if (
        include_captions
        and not relevant_words
        and transcript_data
        and transcript_data.get("words")
    ):
        if keep_ranges:
            relevant_words = get_words_for_keep_ranges(transcript_data, keep_ranges)
        else:
            relevant_words = get_words_in_range(transcript_data, clip_start, clip_end)
    # Before the emoji/emphasis indexes are taken: they point into this list.
    relevant_words = clean_caption_words(relevant_words)
    if not relevant_words and not hook_title:
        logger.warning("No words or hook title available for ASS subtitles")
        return False

    # --- styling knobs (new template fields, all optional) ---
    uppercase = bool(template.get("uppercase"))
    # Only inject emojis when the runtime can actually render them in colour.
    enable_emoji = not marked_words and bool(template.get("emoji", True)) and emoji_rendering_supported()
    word_pop = bool(template.get("word_pop", True))
    word_box = bool(template.get("word_box"))
    glow = bool(template.get("glow"))
    has_outline = template.get("stroke_color") is not None
    # Emphasis colouring only makes sense when something distinguishes words.
    enable_emphasis = animation != "none" or bool(highlight_words)

    primary = hex_to_ass_color(effective_font_color)
    highlight = hex_to_ass_color(template.get("highlight_color"), "#FFE000")
    emphasis_color = hex_to_ass_color(
        template.get("emphasis_color") or template.get("highlight_color"), "#FFE000"
    )
    outline = hex_to_ass_color(template.get("stroke_color") or "#000000", "#000000")
    back_color = hex_to_ass_color(template.get("background_color"), "#00000080")
    box_color = hex_to_ass_color(
        template.get("word_box_color") or template.get("highlight_color"), "#00BF49"
    )

    font_px = font_px or get_scaled_font_size(effective_font_size, video_width)
    base_stroke = int(template.get("stroke_width", 3) or 0)
    # Scale the outline with the font so big captions keep a chunky, readable edge.
    outline_px = (
        max(base_stroke, round(font_px * base_stroke / 26))
        if (has_outline and base_stroke)
        else 0
    )
    shadow_px = max(2, font_px // 20) if template.get("shadow") else 0
    box_bord = max(outline_px + 2, font_px // 5)
    pos_y = (
        float(position_y_override)
        if position_y_override is not None
        else float(template.get("position_y", 0.80))
    )
    est_text_height = int(font_px * 1.5)
    y_pos = get_safe_vertical_position(video_height, est_text_height, pos_y)
    font_name = ass_font_name(effective_font_family)
    coverage = CaptionFontCoverage(effective_font_family, font_name)
    border_style = (
        3
        if template.get("background") and template.get("background_color")
        else 1
    )

    hook_style_block = ""
    hook_events: List[str] = []
    if hook_title:
        if keep_ranges:
            ranges = normalize_source_ranges(keep_ranges)
            fade = crossfade_fade_for_ranges(ranges)
            output_duration = sum(end - start for start, end in ranges) - fade * max(
                0, len(ranges) - 1
            )
        else:
            output_duration = max(0.0, clip_end - clip_start)
        hook_style_line, hook_events = build_hook_title_ass(
            hook_title,
            template,
            video_width,
            video_height,
            output_duration,
            font_name,
            font_px,
            coverage,
            style=title_style,
            output_format=output_format,
        )
        hook_style_block = f"{hook_style_line}\n"

    # Contextual emoji + emphasis annotations over the whole clip word list.
    emoji_by_idx, emphasis_idx = annotate_caption_words(
        relevant_words,
        caption_cues,
        enable_emoji=enable_emoji,
        enable_emphasis=enable_emphasis and not marked_words,
    )
    emphasis_idx.update(index for index, word in enumerate(relevant_words) if word.get("highlight"))
    requested_highlights = {
        normalize_token(word)
        for word in (highlight_words or [])
        if normalize_token(word)
    }
    emphasis_idx.update(
        index
        for index, word in enumerate(relevant_words)
        if normalize_token(str(word.get("text", ""))) in requested_highlights
    )

    max_words = max(1, int(template.get("max_words_per_line", 4) or 4))
    # The line never wraps (WrapStyle 2), so it must fit between the margins:
    # bold capitals are about 0.7 em wide, mixed case about 0.58 em.
    usable_width = max(200, video_width - 2 * 60)
    max_chars = max(8, int(usable_width / (font_px * (0.7 if uppercase else 0.58))))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {video_width}
PlayResY: {video_height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_px},{primary},&H000000FF,{outline},{back_color},1,0,0,0,100,100,0,0,{border_style},{outline_px},{shadow_px},5,60,60,60,1
{hook_style_block}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    line_prefix = f"{{\\pos({video_width // 2},{y_pos})" + ("\\blur4" if glow else "") + "}"

    # Every word span re-declares the caption font, so an emoji's \fn override
    # can never leak into the following word.
    font_tag = f"\\fn{font_name}"

    def render_text(global_idx: int, word: Dict[str, Any]) -> str:
        text = str(word.get("text", ""))
        if uppercase:
            text = text.upper()
        disp = coverage.render(escape_ass_text(coverage.prepare(text)), font_px)
        emoji = emoji_by_idx.get(global_idx)
        if emoji:
            # Force the colour-emoji font for the glyph; the next word's span
            # re-declares the caption font, so no explicit restore is needed.
            disp = f"{disp} {{\\fn{EMOJI_FONT_NAME}}}{emoji}"
        return disp

    # The active word is distinguished by COLOUR only (and an optional box). We
    # deliberately do NOT scale individual words: scaling a word changes its
    # advance width, which reflows the centre-anchored line and makes the whole
    # caption visibly vibrate as each word pops. The "pop" lives as a one-shot
    # line entrance instead (see below).
    def active_span(disp: str) -> str:
        tags = f"{font_tag}\\c{highlight}"
        if word_box:
            tags += f"\\3c{box_color}\\bord{box_bord}\\shad0"
        return f"{{{tags}}}{disp}"

    def idle_span(global_idx: int, disp: str) -> str:
        color = emphasis_color if (enable_emphasis and global_idx in emphasis_idx) else primary
        tags = f"{font_tag}\\c{color}"
        if word_box:
            tags += f"\\3c{outline}\\bord{outline_px}\\shad{shadow_px}"
        return f"{{{tags}}}{disp}"

    # Subtle one-shot entrance for the whole line (uniform scale, centred), shown
    # only as the first word of a chunk appears — gives a pop without any
    # per-word reflow/vibration.
    line_entrance = "\\fscx92\\fscy92\\t(0,140,\\fscx100\\fscy100)" if word_pop else ""

    events: List[str] = []
    word_chunks = caption_chunks(relevant_words, max_words, max_chars)
    for chunk_number, indices in enumerate(word_chunks):
        chunk = [relevant_words[index] for index in indices]
        # The line stays a moment after its last word, but never over the next line.
        chunk_end = float(chunk[-1]["end"]) + CAPTION_HOLD_SECONDS
        if chunk_number + 1 < len(word_chunks):
            chunk_end = min(chunk_end, float(relevant_words[word_chunks[chunk_number + 1][0]]["start"]))
        chunk_end = max(chunk_end, float(chunk[-1]["end"]))

        if animation == "karaoke":
            for local_i, word in enumerate(chunk):
                start = float(word["start"])
                end = (
                    float(chunk[local_i + 1]["start"])
                    if local_i + 1 < len(chunk)
                    else chunk_end
                )
                if end <= start:
                    end = start + 0.05
                parts = []
                for local_j, other in enumerate(chunk):
                    gj = indices[local_j]
                    disp = render_text(gj, other)
                    parts.append(active_span(disp) if local_j == local_i else idle_span(gj, disp))
                line = " ".join(parts)
                # Entrance only on the first word's event so it plays once, not
                # once per word.
                entrance = f"{{{line_entrance}}}" if (line_entrance and local_i == 0) else ""
                events.append(
                    f"Dialogue: 0,{ass_timestamp(start)},{ass_timestamp(end)},Default,,0,0,0,,{line_prefix}{entrance}{line}"
                )
        else:
            start = float(chunk[0]["start"])
            end = chunk_end
            if end <= start:
                end = start + 0.05
            spans = []
            for local_j, word in enumerate(chunk):
                gj = indices[local_j]
                disp = render_text(gj, word)
                color = emphasis_color if (enable_emphasis and gj in emphasis_idx) else primary
                spans.append(f"{{{font_tag}\\c{color}}}{disp}")
            chunk_text = " ".join(spans)

            effect = ""
            if animation == "fade":
                effect = "{\\fad(120,120)}"
            elif animation == "pop":
                effect = (
                    "{\\fscx88\\fscy88\\t(0,130,\\fscx106\\fscy106)"
                    "\\t(130,250,\\fscx100\\fscy100)}"
                )
            elif animation == "bounce":
                effect = (
                    "{\\fscx70\\fscy70\\t(0,120,\\fscx112\\fscy112)"
                    "\\t(120,240,\\fscx100\\fscy100)}"
                )
            events.append(
                f"Dialogue: 0,{ass_timestamp(start)},{ass_timestamp(end)},Default,,0,0,0,,{line_prefix}{effect}{chunk_text}"
            )

    all_events = hook_events + events
    output_ass_path.write_text(header + "\n".join(all_events) + "\n", encoding="utf-8")
    logger.info(
        "Wrote ASS subtitles: %s (%d events%s)",
        output_ass_path,
        len(all_events),
        ", hook title" if hook_events else "",
    )
    return True
