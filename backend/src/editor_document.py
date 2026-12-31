"""Versioned, non-destructive clip drafts and deterministic render instructions.

Editor files live beside generated media on the shared temp volume. Originals are
never modified. A file lock and revision check protect concurrent API workers.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from . import file_lock as fcntl
import hashlib
import json
import os
import subprocess
import time
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Segment(Model):
    id: str = Field(min_length=1, max_length=100)
    start: float = Field(ge=0)
    end: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.end - self.start < 0.04:
            raise ValueError("Cada trecho deve ter pelo menos um quadro")
        return self


class Word(Model):
    id: str = Field(min_length=1, max_length=100)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(max_length=120)
    highlight: bool = False

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("O fim da legenda deve vir depois do início")
        return self


class CaptionStyle(Model):
    enabled: bool = True
    # Any installed font (font_registry): the clip's own may be one the user uploaded.
    font: str = Field(default="Poppins-ExtraBold", pattern=r"^\w[\w .-]{0,99}$")
    size: int = Field(default=54, ge=20, le=132)
    color: str = Field(default="#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    accent: str = Field(default="#FACC15", pattern=r"^#[0-9a-fA-F]{6}$")
    y: float = Field(default=0.78, ge=0.1, le=0.9)
    background: bool = True
    wordsPerLine: int = Field(default=4, ge=1, le=8)
    # The ready clip's own caption look (caption_templates): the word being said lights up,
    # with that template's outline. None = the editor's plain styles.
    template: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,40}$")


class Title(Model):
    """The on-screen title, in the same styles as the clip's (media/title_styles.py)."""

    enabled: bool = False
    text: str = Field(default="", max_length=120)
    preset: Literal["classico", "faixa", "duas_cores", "faixa_cor", "destaque"] = "duas_cores"
    position: Literal["auto", "top", "upper", "middle", "lower", "bottom"] = "auto"
    color: str = Field(default="#E11D2E", pattern=r"^#[0-9a-fA-F]{6}$")
    size: Literal["s", "m", "l"] = "m"
    duration: Literal["start", "always"] = "start"


class WebcamBox(Model):
    """Where the streamer's webcam sits, as 0-1 fractions of the source frame."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(ge=0.02, le=1)
    h: float = Field(ge=0.02, le=1)

    @model_validator(mode="after")
    def inside(self):
        if self.x + self.w > 1.001 or self.y + self.h > 1.001:
            raise ValueError("A área da webcam precisa ficar dentro do vídeo")
        return self


class SplitBoxes(Model):
    """The two people of a split screen, as 0-1 fractions of the source frame."""

    top: WebcamBox
    bottom: WebcamBox


class Framing(Model):
    aspect: Literal["vertical", "square", "original"] = "vertical"
    fit: Literal["contain", "cover"] = "cover"
    # zoom/x/y place the picture; in the gameplay layout they place the game cut.
    zoom: float = Field(default=1, ge=1, le=3)
    x: float = Field(default=0.5, ge=0, le=1)
    y: float = Field(default=0.5, ge=0, le=1)
    # "gameplay": webcam and game stacked (camPosition says which is on top);
    # "float": the game fills the screen and the webcam floats top-left;
    # "split": two people stacked, each cut from their own box.
    layout: Literal["single", "gameplay", "float", "split"] = "single"
    webcam: WebcamBox | None = None
    split: SplitBoxes | None = None
    # The picture follows whoever is talking (the clip's own camera path, kept with the
    # prepared files as "camera"); ``x`` is only used with this off. Zoom goes on top.
    follow: bool = False
    camPosition: Literal["top", "bottom"] = "top"
    # A picture fitted whole ("contain") sits on black or on a blurred fill.
    background: Literal["black", "blur"] = "black"

    @model_validator(mode="after")
    def gameplay_needs_webcam(self):
        if self.layout in {"gameplay", "float"} and self.webcam is None:
            raise ValueError("Marque a webcam para usar este layout")
        if self.layout == "split" and self.split is None:
            raise ValueError("Este corte não tem duas pessoas para dividir a tela")
        return self


class Effects(Model):
    brightness: float = Field(default=100, ge=40, le=180)
    contrast: float = Field(default=100, ge=40, le=180)
    saturation: float = Field(default=100, ge=0, le=220)
    blur: float = Field(default=0, ge=0, le=8)
    hue: float = Field(default=0, ge=-180, le=180)


class EditDocument(Model):
    version: Literal[1] = 1
    segments: list[Segment] = Field(min_length=1, max_length=100)
    words: list[Word] = Field(default_factory=list, max_length=5000)
    captions: CaptionStyle = Field(default_factory=CaptionStyle)
    title: Title = Field(default_factory=Title)
    framing: Framing = Field(default_factory=Framing)
    effects: Effects = Field(default_factory=Effects)
    volume: float = Field(default=1, ge=0, le=2)
    muted: bool = False

    def validate_duration(self, duration: float):
        if any(s.end > duration + 0.05 for s in self.segments):
            raise ValueError("Uma edição ultrapassa o clipe original")
        if any(w.end > duration + 0.05 for w in self.words):
            raise ValueError("Uma legenda ultrapassa o clipe original")
        if len({s.id for s in self.segments}) != len(self.segments) or len(
            {w.id for w in self.words}
        ) != len(self.words):
            raise ValueError("O rascunho tem itens repetidos. Recarregue a versão salva.")
        return self


def editor_dir(temp_dir: str, task_id: str, clip_id: str, filename: str) -> Path:
    # No request-controlled string is ever used as a path component.
    key = hashlib.sha256(f"{task_id}:{clip_id}:{filename}".encode()).hexdigest()
    return Path(temp_dir) / "editor" / key


def _while_in_use(action, seconds: float):
    """Windows refuses to replace a file someone has open, and to open one being
    replaced ("Acesso negado"): the page reads an export's status while the worker
    writes it, and an antivirus looks at every new video. Try again for a moment."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def read_json(path: Path) -> dict:
    return json.loads(_while_in_use(path.read_text, 5))


def atomic_json(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    try:
        temporary.write_text(json.dumps(value, allow_nan=False))
        _while_in_use(lambda: os.replace(temporary, path), 5)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def editor_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class RevisionConflict(ValueError):
    pass


def save_document(
    directory: Path, document: EditDocument, revision: int, duration: float
):
    document.validate_duration(duration)
    with editor_lock(directory):
        path = directory / "draft.json"
        current = read_json(path) if path.exists() else {"revision": 0}
        if revision != current["revision"]:
            raise RevisionConflict(
                "Este corte foi editado em outra aba. Recarregue o rascunho salvo antes de continuar."
            )
        payload = {"revision": revision + 1, "document": document.model_dump()}
        atomic_json(path, payload)
        return payload


def is_gameplay(framing: Framing) -> bool:
    """A layout built from the webcam cut and the game cut."""
    return framing.layout in {"gameplay", "float"} and framing.webcam is not None


# Floating webcam, as fractions of a 1080x1920 output (same as the clip render).
FLOAT_CAM_X, FLOAT_CAM_Y, FLOAT_CAM_W, FLOAT_CAM_BORDER = 40 / 1080, 300 / 1920, 480 / 1080, 6 / 1080


# Share of the frame height taken by the webcam tile (768 of 1920).
GAMEPLAY_CAM_SHARE = 768 / 1920


def webcam_cut(box: WebcamBox, sw: float, sh: float, aspect: float):
    """Source rect (x, y, w, h) for the webcam tile: the box cover-fitted to the
    tile aspect around its centre, so the tile fills without stretching."""
    bw, bh = box.w * sw, box.h * sh
    if bw / bh > aspect:
        cw, ch = bh * aspect, bh
    else:
        cw, ch = bw, bw / aspect
    cx, cy = (box.x + box.w / 2) * sw, (box.y + box.h / 2) * sh
    return (
        min(max(cx - cw / 2, 0), sw - cw),
        min(max(cy - ch / 2, 0), sh - ch),
        cw,
        ch,
    )


def game_cut(framing: Framing, sw: float, sh: float, aspect: float):
    """Source rect for the game tile: a full-height cut at the tile aspect,
    narrowed by ``zoom`` and slid by ``x``/``y``."""
    gh = sh / framing.zoom
    gw = gh * aspect
    if gw > sw:
        gw, gh = sw, sw / aspect
    return (sw - gw) * framing.x, (sh - gh) * framing.y, gw, gh


def gameplay_tile_heights(height: int):
    cam = round(height * GAMEPLAY_CAM_SHARE / 2) * 2
    return cam, height - cam


def _even_crop(rect, sw: int, sh: int) -> str:
    x, y, w, h = rect
    cw = max(2, min(sw, int(w) // 2 * 2))
    ch = max(2, min(sh, int(h) // 2 * 2))
    return f"crop={cw}:{ch}:{min(int(x), sw - cw)}:{min(int(y), sh - ch)}"


def gameplay_geometry(framing: Framing, sw: int, sh: int, width: int, height: int) -> str:
    """Filter chain body that builds the webcam + game layout."""
    if framing.layout == "float":
        cam_w = max(2, round(width * FLOAT_CAM_W / 2) * 2)
        cam_h = max(2, round(cam_w * 768 / 1080 / 2) * 2)
        border = max(2, round(width * FLOAT_CAM_BORDER))
        cam = webcam_cut(framing.webcam, sw, sh, cam_w / cam_h)
        game = game_cut(framing, sw, sh, width / height)
        x, y = round(width * FLOAT_CAM_X) - border, round(height * FLOAT_CAM_Y) - border
        return (
            "split=2[gpcam][gpgame];"
            f"[gpgame]{_even_crop(game, sw, sh)},scale={width}:{height},setsar=1[gpgamev];"
            f"[gpcam]{_even_crop(cam, sw, sh)},scale={cam_w}:{cam_h},"
            f"pad={cam_w + 2 * border}:{cam_h + 2 * border}:{border}:{border}:white,setsar=1[gpcamv];"
            f"[gpgamev][gpcamv]overlay={x}:{y},setsar=1"
        )
    cam_h, game_h = gameplay_tile_heights(height)
    cam = webcam_cut(framing.webcam, sw, sh, width / cam_h)
    game = game_cut(framing, sw, sh, width / game_h)
    order = "[gpcamv][gpgamev]" if framing.camPosition == "top" else "[gpgamev][gpcamv]"
    return (
        "split=2[gpcam][gpgame];"
        f"[gpcam]{_even_crop(cam, sw, sh)},scale={width}:{cam_h},setsar=1[gpcamv];"
        f"[gpgame]{_even_crop(game, sw, sh)},scale={width}:{game_h},setsar=1[gpgamev];"
        f"{order}vstack,setsar=1"
    )



def zoom_box(box: WebcamBox, zoom: float) -> WebcamBox:
    """The box narrowed around its centre."""
    w, h = max(0.02, box.w / zoom), max(0.02, box.h / zoom)
    return WebcamBox(
        x=min(max(box.x + (box.w - w) / 2, 0), 1 - w), y=min(max(box.y + (box.h - h) / 2, 0), 1 - h), w=w, h=h
    )


def split_geometry(framing: Framing, sw: int, sh: int, width: int, height: int) -> str:
    """Filter chain body that stacks the two people of a split screen."""
    from .media.common import UPSCALE_SHARPEN_FILTER

    tile_h = height // 2 // 2 * 2
    tiles = []
    for name, box, tall in (("top", framing.split.top, tile_h), ("bottom", framing.split.bottom, height - tile_h)):
        cut = webcam_cut(zoom_box(box, framing.zoom), sw, sh, width / tall)
        tiles.append(
            f"[sp{name}]{_even_crop(cut, sw, sh)},scale={width}:{tall}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[sp{name}v]"
        )
    return f"split=2[sptop][spbottom];{';'.join(tiles)};[sptopv][spbottomv]vstack,setsar=1"


def follows_camera(framing: Framing, camera: dict | None) -> bool:
    return bool(framing.follow and framing.layout == "single" and framing.fit == "cover" and camera and camera.get("pieces"))


def camera_filter(
    framing: Framing, camera: dict, sw: int, sh: int, width: int, height: int, start: float, end: float, fps: int
) -> str:
    """The clip's camera path over one stretch (``start``-``end``) of the source, zoomed by the user.

    ``camera``: "pieces" are [start, end, centre at start, centre at end] (fractions of the width, linear),
    "push" the slow zoom-in of a still camera over ``duration``. Mirrored in the page's document.ts (cameraRect).
    """
    from .media.common import UPSCALE_SHARPEN_FILTER
    from .media.speaker_framing import build_crop_x_expression

    scale = max(width / sw, height / sh) * framing.zoom
    cw, ch = max(2, min(sw, int(width / scale)) // 2 * 2), max(2, min(sh, int(height / scale)) // 2 * 2)
    y = int((sh - ch) * framing.y) // 2 * 2

    def left(centre: float) -> float:
        return min(max(centre * sw - cw / 2, 0.0), sw - cw)

    pieces = [
        (a, b, left(x0), left(x1)) for a, b, x0, x1 in camera["pieces"] if b > start and a < end
    ] or [(start, end, left(camera["pieces"][-1][3]), left(camera["pieces"][-1][3]))]
    if pieces[-1][1] < end + 0.5:
        pieces.append((pieces[-1][1], end + 1, pieces[-1][3], pieces[-1][3]))  # stays where it stopped
    crop = f"crop={cw}:{ch}:x='{build_crop_x_expression(pieces)}':y={y},setpts=PTS-STARTPTS"
    push, length = float(camera.get("push") or 0), float(camera.get("duration") or 0)
    if not push or length <= 0:
        return f"{crop},scale={width}:{height}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1"
    zoom = f"if(isnan(it)\\,1\\,1+{push}*min((it+{start:.3f})/{length:.3f}\\,1))"
    return (
        # Zoomed over a 1.5x picture, so the steps stay under a pixel (see kenburns_zoom_fragment).
        f"{crop},scale={width * 3 // 2 // 2 * 2}:{height * 3 // 2 // 2 * 2}:flags=lanczos,fps={fps},"
        f"zoompan=z='{zoom}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*0.35':d=1:s={width}x{height}:fps={fps},"
        f"{UPSCALE_SHARPEN_FILTER},setsar=1"
    )


def output_size(document: EditDocument, width: int, height: int):
    if is_gameplay(document.framing) or document.framing.layout == "split":
        return 1080, 1920
    if document.framing.aspect == "square":
        return 1080, 1080
    if document.framing.aspect == "vertical":
        return 1080, 1920
    scale = min(1, 1920 / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def mapped_words(document: EditDocument):
    result = []
    cursor = 0.0
    ordered_words = sorted(document.words, key=lambda w: w.start)
    for segment in document.segments:
        for word in ordered_words:
            start, end = max(segment.start, word.start), min(segment.end, word.end)
            if end > start and word.text.strip():
                result.append(
                    {
                        **word.model_dump(),
                        "start": cursor + start - segment.start,
                        "end": cursor + end - segment.start,
                    }
                )
        cursor += segment.end - segment.start
    return result


def caption_groups(words: list[dict], count: int):
    groups, group = [], []
    for word in words:
        if group and (len(group) >= count or word["start"] - group[-1]["end"] > 0.6):
            groups.append(group)
            group = []
        group.append(word)
    if group:
        groups.append(group)
    return groups


def title_format(framing: Framing) -> str | None:
    """The clip format whose "auto" title place matches this framing (title_styles.title_center)."""
    if framing.layout == "gameplay":
        return "vertical_gameplay" if framing.camPosition == "top" else "vertical_gameplay_bottom"
    return None


def title_look(title: Title) -> dict:
    return title.model_dump(include={"preset", "position", "color", "size", "duration"})


def write_clip_look_ass(path: Path, document: EditDocument, width: int, height: int) -> bool:
    """Captions (and title) drawn by the very code that draws them on the ready clips."""
    from .caption_templates import get_template
    from .media.captions import build_assemblyai_ass_subtitles

    style, title = document.captions, document.title
    template = get_template(style.template or "default")
    changes = {"highlight_color": style.accent, "max_words_per_line": style.wordsPerLine}
    if style.accent.upper() != str(template["highlight_color"]).upper():
        # A colour of the user's own takes the place of the template's pair.
        changes["emphasis_color"] = style.accent
        if template.get("word_box"):
            changes["word_box_color"] = style.accent
    return build_assemblyai_ass_subtitles(
        path.with_name("no-transcript.mp4"),
        0.0,
        sum(s.end - s.start for s in document.segments),
        width,
        height,
        path,
        font_family=style.font,
        font_color=style.color,
        caption_template=style.template or "default",
        hook_title=title.text.strip() if title.enabled and title.text.strip() else None,
        include_captions=style.enabled,
        caption_words=mapped_words(document) if style.enabled else None,
        position_y_override=style.y,
        title_style=title_look(title),
        output_format=title_format(document.framing),
        font_px=max(12, round(style.size * width / 1080)),
        template_changes=changes,
        marked_words=True,
    )


def write_ass(path: Path, document: EditDocument, width: int, height: int):
    if document.captions.template and write_clip_look_ass(path, document, width, height):
        return
    from .caption_templates import get_template
    from .media.captions import build_hook_title_ass
    from .clip_editor import _ass_color, _ass_timestamp, _escape_ass_text
    from .font_registry import get_font_family_name, find_font_path
    from .media.captions import CaptionFontCoverage

    style = document.captions
    size = style.size * width / 1080
    font_path = find_font_path(style.font)
    font = (get_font_family_name(font_path) if font_path else None) or "Arial"
    coverage = CaptionFontCoverage(style.font if font_path else None, font)
    title_styles, title_events = "", []
    if document.title.enabled and document.title.text.strip():
        title_styles, title_events = build_hook_title_ass(
            document.title.text.strip(), get_template("default"), width, height,
            sum(s.end - s.start for s in document.segments), font, round(size), coverage,
            style=title_look(document.title), output_format=title_format(document.framing),
        )
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},{_ass_color(style.color)},&H000000FF,&H00101010,&H80101010,0,0,0,0,100,100,0,0,{3 if style.background else 1},{max(1, size * 0.1) if style.background else max(1, size * 0.04)},0,5,{int(width * 0.08)},{int(width * 0.08)},0,1
{title_styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if style.enabled:
        for group in caption_groups(mapped_words(document), style.wordsPerLine):
            text = " ".join(
                "{\\c"
                + _ass_color(style.accent if word["highlight"] else style.color)
                + "}"
                + coverage.render(
                    _escape_ass_text(coverage.prepare(word["text"]))
                    .replace("\n", " ")
                    .replace("\r", " "),
                    size,
                )
                for word in group
            )
            position = f"{{\\pos({width / 2:.2f},{height * style.y:.2f})}}"
            lines.append(
                f"Dialogue: 0,{_ass_timestamp(group[0]['start'])},{_ass_timestamp(max(w['end'] for w in group))},Default,,0,0,0,,{position}{text}\n"
            )
    # Windows' own encoding has no emoji or arrow: one in a caption failed the export.
    path.write_text(header + "".join(f"{event}\n" for event in title_events) + "".join(lines), encoding="utf-8")


def run_render(
    command: list[str], directory: Path, job_id: str, duration: float, cancel_dir: Path | None = None
):
    """Poll a cancellable child without buffering unbounded ffmpeg logs.

    The cancel marker is looked up in ``cancel_dir`` (default: ``directory``).
    """
    cancel_path = (cancel_dir or directory) / f"cancel-{job_id}"
    status_path = directory / f"job-{job_id}.json"
    progress_path = directory / f"progress-{job_id}.txt"
    log_path = directory / f"log-{job_id}.txt"
    try:
        with log_path.open("w+", encoding="utf-8", errors="replace") as log:
            process = subprocess.Popen(
                command[:1] + ["-progress", str(progress_path), "-nostats"] + command[1:],
                stdout=subprocess.DEVNULL,
                stderr=log,
            )
            try:
                while process.poll() is None:
                    if cancel_path.exists():
                        raise InterruptedError("Export cancelled")
                    percent = 0
                    try:
                        if progress_path.exists():
                            for line in progress_path.read_text().splitlines():
                                if line.startswith("out_time_us="):
                                    try:
                                        percent = min(
                                            99,
                                            int(
                                                float(line.split("=", 1)[1])
                                                / 1_000_000
                                                / duration
                                                * 100
                                            ),
                                        )
                                    except ValueError:
                                        pass
                        atomic_json(status_path, {"status": "rendering", "progress": percent})
                    except OSError:
                        pass  # only the percentage: never worth the video
                    time.sleep(0.25)
                if process.returncode:
                    log.seek(0)
                    raise RuntimeError("Video rendering failed: " + log.read()[-1500:])
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
    finally:
        # After the log is closed: Windows cannot delete a file that is still open.
        for leftover in (progress_path, log_path):
            try:
                _while_in_use(lambda: leftover.unlink(missing_ok=True), 2)
            except OSError:
                pass


def render_document(
    directory: Path, job_id: str, document: EditDocument, preset: str, cancel_dir: Path | None = None
):
    from .clip_editor import _ffprobe_size, _escape_filter_path
    from .video_utils import ass_fonts_dir

    source = directory / "clean.mp4"
    sw, sh = _ffprobe_size(source)
    width, height = output_size(document, sw, sh)
    framing, fx = document.framing, document.effects
    asset_path = directory / "asset.json"
    camera = read_json(asset_path).get("camera") if framing.follow and asset_path.exists() else None
    camera = camera if follows_camera(framing, camera) else None
    scale = (max if framing.fit == "cover" else min)(
        width / sw, height / sh
    ) * framing.zoom
    rw, rh = max(2, round(sw * scale / 2) * 2), max(2, round(sh * scale / 2) * 2)
    # Crop overflow and position letterboxing using the same normalized anchor.
    cw, ch = min(width, rw), min(height, rh)
    if is_gameplay(framing):
        geometry = gameplay_geometry(framing, sw, sh, width, height)
    elif framing.layout == "split":
        geometry = split_geometry(framing, sw, sh, width, height)
    elif camera:
        geometry = "null"  # each stretch below is already cropped by the camera path
    elif framing.fit == "contain" and framing.background == "blur":
        # The whole picture over a blurred, cropped copy of itself.
        geometry = (
            "split=2[blbg][blfg];"
            f"[blbg]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"boxblur={max(2, round(20 * width / 1080))}:2,setsar=1[blbgv];"
            f"[blfg]scale={rw}:{rh},crop={cw}:{ch}:{(rw - cw) * framing.x}:{(rh - ch) * framing.y},setsar=1[blfgv];"
            f"[blbgv][blfgv]overlay={(width - cw) * framing.x}:{(height - ch) * framing.y},setsar=1"
        )
    else:
        geometry = f"scale={rw}:{rh},crop={cw}:{ch}:{(rw - cw) * framing.x}:{(rh - ch) * framing.y},pad={width}:{height}:{(width - cw) * framing.x}:{(height - ch) * framing.y}:black,setsar=1"
    # CSS brightness/contrast use RGB multiplication followed by a midpoint shift.
    gain = fx.brightness / 100 * fx.contrast / 100
    offset = 128 * (1 - fx.contrast / 100)
    effects = f"lutrgb=r='clip(val*{gain}+{offset},0,255)':g='clip(val*{gain}+{offset},0,255)':b='clip(val*{gain}+{offset},0,255)',hue=h={fx.hue}:s={fx.saturation / 100}"
    if fx.blur:
        effects += f",gblur=sigma={fx.blur * width / 1080}"
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(source),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    audio = bool(probe.stdout.strip())
    filters, joins = [], []
    if camera:
        from .media.ffmpeg import output_fps_for

        fps = output_fps_for(source)
    for index, segment in enumerate(document.segments):
        # The path is on the source's clock: it goes before the stretch starts counting from zero.
        placed = (
            camera_filter(framing, camera, sw, sh, width, height, segment.start, segment.end, fps)
            if camera else "setpts=PTS-STARTPTS"
        )
        filters.append(f"[0:v]trim=start={segment.start}:end={segment.end},{placed}[v{index}]")
        joins.append(f"[v{index}]")
        if audio:
            filters.append(
                f"[0:a]atrim=start={segment.start}:end={segment.end},asetpts=PTS-STARTPTS[a{index}]"
            )
            joins.append(f"[a{index}]")
    filters.append(
        "".join(joins)
        + f"concat=n={len(document.segments)}:v=1:a={int(audio)}[video]"
        + ("[audio]" if audio else "")
    )
    ass = directory / f"captions-{job_id}.ass"
    write_ass(ass, document, width, height)
    fonts = ass_fonts_dir(document.captions.font)
    filters.append(
        f"[video]{geometry},{effects},ass={_escape_filter_path(ass)}:fontsdir={_escape_filter_path(fonts or Path('fonts'))}[outv]"
    )
    if audio:
        filters.append(
            f"[audio]volume={0 if document.muted else document.volume}[outa]"
        )
    output = directory / f"export-{job_id}.mp4"
    temporary = directory / f".export-{job_id}.mp4"
    command = [
        "ffmpeg",
        "-y",
        "-i",
        str(source),
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[outv]",
    ]
    if audio:
        command += ["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
    command += [
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-maxrate",
        "12M" if preset == "reels" else "10M",
        "-bufsize",
        "24M",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(temporary),
    ]
    try:
        run_render(
            command, directory, job_id, sum(s.end - s.start for s in document.segments),
            **({"cancel_dir": cancel_dir} if cancel_dir else {}),
        )
        if ((cancel_dir or directory) / f"cancel-{job_id}").exists():
            raise InterruptedError("Export cancelled")
        _while_in_use(lambda: temporary.replace(output), 30)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        ass.unlink(missing_ok=True)
