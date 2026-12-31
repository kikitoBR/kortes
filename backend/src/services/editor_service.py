"""Background preparation and rendering for the clip studio."""

from pathlib import Path
import asyncio
import json
import logging
import os
import shutil
import subprocess
import uuid

from ..editor_document import (
    EditDocument,
    atomic_json,
    editor_dir,
    read_json,
    editor_lock,
    render_document,
)
from ..editor_look import LOOK_VERSION
from ..utils.async_helpers import run_in_thread
from ..media_storage import MediaStorage, STORAGE_ERRORS, media_work
from ..media.common import WEBCAM_OUTPUT_FORMATS


# One download per YouTube video at a time. Every download of a video writes
# the same "<video_id>.mp4", so concurrent clip preparations used to delete or
# overwrite each other's source mid-render.
_youtube_source_locks: dict[str, asyncio.Lock] = {}


async def _shared_youtube_source(video_service, url: str, temp_dir: str):
    """Reuse a finished download of this video, or download it once.

    The file is left in place for the other clips of the same video; the media
    sweep removes it after MEDIA_ORPHAN_GRACE_SECONDS like any other download.
    """
    from ..youtube_utils import get_youtube_video_id

    video_id = get_youtube_video_id(url)
    lock = _youtube_source_locks.setdefault(video_id or url, asyncio.Lock())
    async with lock:
        if video_id:
            # yt-dlp only writes this name once merging has finished.
            existing = Path(temp_dir) / f"{video_id}.mp4"
            if existing.is_file() and existing.stat().st_size > 0:
                os.utime(existing)  # keep the sweep from collecting it mid-edit
                return existing
        downloaded = await video_service.download_video(url)
        return Path(downloaded) if downloaded else None


def read_state(directory: Path):
    path = directory / "asset.json"
    if not path.exists():
        return {"status": "unprepared"}
    state = read_json(path)
    if state.get("status") == "ready" and state.get("look") != LOOK_VERSION:
        # Prepared by an older version, or carried to a clip with new settings: preparing it again
        # takes a moment (the video is there) and keeps the person's edits.
        return {"status": "unprepared"}
    if state.get("status") == "ready":
        state["draft"] = read_json(directory / "draft.json")
        state["original"] = read_json(directory / "original.json")
    return state


# What Chromium plays and seeks well as it is.
COPY_CODECS = {"h264", "av1"}
COPY_MAX_SIDE = 1920
COPY_MAX_KEYFRAME_GAP = 9.0


def _has_sound_of(file: Path, seconds: float) -> bool:
    """The finished clip's sound is AAC and as long as the picture it would go with."""
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name,duration",
         "-of", "json", str(file)],
        capture_output=True, text=True, check=True, timeout=60,
    )
    found = json.loads(probe.stdout)["streams"]
    return bool(found) and found[0]["codec_name"] == "aac" and abs(float(found[0]["duration"]) - seconds) < 0.1


def encode_clean(source: Path, ranges, clean: Path, render_source=None, rendered: Path | None = None) -> bool:
    """clean.mp4 for a clip of several cuts: they are joined in one encode, and the sound
    comes levelled from the finished clip. False = the usual render, which levels it again."""
    import tempfile
    from ..media.ffmpeg import ffprobe_duration, render_source_ranges_ffmpeg
    from ..media.timeline import hook_rewind_point

    # The rewind beat after a teaser is only in the finished clip, never in the editor's picture.
    if not rendered or hook_rewind_point(ranges) is not None:
        return False
    path, offset = render_source or (source, 0.0)
    if min(start for start, _ in ranges) - offset < -0.05:
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="kortes_clean_", dir=clean.parent) as folder:
            joined, made = Path(folder) / "joined.mp4", Path(folder) / "clean.mp4"
            length = sum(end - start for start, end in ranges)
            if len(ranges) == 1 and not _has_sound_of(rendered, length):
                return False
            cuts = [(max(0.0, start - offset), end - offset) for start, end in ranges]
            if not render_source_ranges_ffmpeg(path, cuts, joined):
                return False
            if not _has_sound_of(rendered, ffprobe_duration(joined)):
                return False
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", str(joined), "-i", str(rendered), "-map", "0:v:0",
                 "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(made)],
                capture_output=True, check=True, timeout=300,
            )
            made.replace(clean)
        return True
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        logging.getLogger(__name__).info("The clip's sound cannot be reused; levelling it again", exc_info=True)
        return False


def copy_clean(source: Path, ranges, clean: Path, render_source=None, rendered: Path | None = None) -> bool:
    """clean.mp4 without encoding the picture again (under 1 s instead of 10-20 s).

    Only for a clip that is one straight stretch of the source: the file starts at the
    keyframe before it and tells the player where the clip begins, exact to the frame. The
    sound is taken from ``rendered``, the finished clip, already levelled (several seconds of
    work); without one of the same length it is cut and levelled again. False = encode it (several cuts, a codec or
    size the page does not play well, keyframes too far apart to seek).
    """
    import tempfile
    from ..media.ffmpeg import (
        audio_stream_map_args,
        build_audio_output_args,
        loudnorm_filter_for,
        select_audio_stream_index,
    )

    if len(ranges) != 1:
        return False
    path, offset = render_source or (source, 0.0)
    start, length = ranges[0][0] - offset, ranges[0][1] - ranges[0][0]
    if start < -0.05 or length <= 0:
        return False
    cut = ["-ss", f"{max(0.0, start):.3f}", "-t", f"{length:.3f}", "-i", str(path)]

    def run(*command):
        return subprocess.run(command, capture_output=True, text=True, check=True, timeout=300).stdout

    def probe(file, *entries):
        return json.loads(run("ffprobe", "-v", "error", "-select_streams", "v:0", *entries, "-of", "json", str(file)))

    try:
        video = probe(path, "-show_streams")["streams"][0]
        if (
            video.get("codec_name") not in COPY_CODECS
            or video.get("pix_fmt") != "yuv420p"
            or max(video["width"], video["height"]) > COPY_MAX_SIDE
            or any(data.get("rotation") for data in video.get("side_data_list", []))
        ):
            return False
        audio = select_audio_stream_index(path)
        with tempfile.TemporaryDirectory(prefix="kortes_copy_", dir=clean.parent) as folder:
            sound, made = Path(folder) / "sound.wav", Path(folder) / "clean.mp4"
            if audio is not None and rendered and _has_sound_of(rendered, length):
                streams = ["-i", str(rendered), "-map", "0:v:0", "-map", "1:a:0", "-c", "copy"]
            else:
                levels = None
                if audio is not None:
                    run("ffmpeg", "-v", "error", "-y", *cut, "-map", f"0:a:{audio}", "-vn", str(sound))
                    levels = loudnorm_filter_for(sound)
                streams = [
                    *audio_stream_map_args(audio), "-c:v", "copy",
                    *build_audio_output_args(audio is not None, loudnorm_filter=levels),
                ]
            run("ffmpeg", "-v", "error", "-y", *cut, *streams, "-movflags", "+faststart", str(made))
            checked = probe(made, "-show_streams", "-show_packets", "-show_entries", "packet=pts_time,flags")
            if abs(float(checked["streams"][0]["duration"]) - length) > 0.15:
                return False
            keys = [float(p["pts_time"]) for p in checked["packets"] if "K" in p["flags"]]
            if not keys or keys[0] > 0.05:
                return False
            if max(b - a for a, b in zip(keys, [*keys[1:], length])) > COPY_MAX_KEYFRAME_GAP:
                return False
            made.replace(clean)
        return True
    except (OSError, KeyError, IndexError, TypeError, ValueError, subprocess.SubprocessError):
        logging.getLogger(__name__).info("Clip cannot be copied for the editor; encoding it", exc_info=True)
        return False


def make_thumbnails(source: Path, duration: float, output: Path) -> None:
    """The timeline's 12 pictures, each read on its own instead of decoding the whole clip."""
    fit = "scale=160:90:force_original_aspect_ratio=decrease,pad=160:90:(ow-iw)/2:(oh-ih)/2,setsar=1"
    inputs, filters = [], []
    for i in range(12):
        inputs += ["-threads", "4", "-ss", f"{duration * i / 12:.3f}", "-i", str(source)]
        filters.append(f"[{i}:v:0]trim=end_frame=1,{fit}[t{i}]")
    row = "".join(f"[t{i}]" for i in range(12))
    try:
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
                f"{';'.join(filters)};{row}hstack=inputs=12[row]", "-map", "[row]",
                "-frames:v", "1", str(output),
            ],
            capture_output=True, check=True, timeout=120,
        )
    except subprocess.SubprocessError:
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-i", str(source), "-vf", f"fps={12 / duration},{fit},tile=12x1",
                "-frames:v", "1", str(output),
            ],
            capture_output=True, check=True,
        )


def make_assets(directory: Path):
    from concurrent.futures import ThreadPoolExecutor

    import numpy as np

    source = directory / "clean.mp4"
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(source),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    metadata = json.loads(probe.stdout)
    video = next(
        stream for stream in metadata["streams"] if stream["codec_type"] == "video"
    )
    numerator, denominator = video.get("avg_frame_rate", "30/1").split("/")
    fps = float(numerator) / max(1, float(denominator))
    duration = float(metadata["format"]["duration"])
    audio = any(stream["codec_type"] == "audio" for stream in metadata["streams"])

    def sound_wave():
        samples = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "f32le",
                "-",
            ],
            capture_output=True,
            check=True,
        )
        values = np.frombuffer(samples.stdout, dtype="float32")
        return [
            round(float(np.max(np.abs(chunk))), 4) if len(chunk) else 0
            for chunk in np.array_split(values, 160)
        ]

    with ThreadPoolExecutor(max_workers=2) as pool:
        pictures = pool.submit(make_thumbnails, source, duration, directory / "thumbnails.jpg")
        wave = pool.submit(sound_wave) if audio else None
        pictures.result()
        waveform = wave.result() if wave else []
    return {
        "status": "ready",
        "width": video["width"],
        "height": video["height"],
        "fps": fps or 30,
        "duration": duration,
        "hasAudio": audio,
        "waveform": waveform,
    }


def gameplay_framing(clip_path: Path, webcam_region=None, output_format: str = "vertical_gameplay"):
    """Editor framing that matches the generated gameplay clip, or None.

    Uses the same planner as the clip render (picked box, else detection), then
    expresses it in editor terms: the webcam box as fractions and the game cut
    as zoom/x/y, so the draft opens looking like the clip.
    """
    from ..media.reframing import detect_gameplay_plan
    from ..media.ffmpeg import ffprobe_video_size

    regions = detect_gameplay_plan(clip_path, webcam_region)
    if not regions:
        return None
    width, height = ffprobe_video_size(clip_path)
    cam, game = regions["cam"], regions["game"]
    x, y = max(0.0, cam["x"] / width), max(0.0, cam["y"] / height)
    floating = output_format == "vertical_cam_float"
    if floating:
        # The floating layout cuts the game at 9:16 around the same centre.
        cut_w = min(width, game["h"] * 9 / 16)
        centre = game["x"] + game["w"] / 2
        game = {**game, "w": cut_w, "x": max(0.0, min(width - cut_w, centre - cut_w / 2))}
    return {
        "layout": "float" if floating else "gameplay",
        "camPosition": "bottom" if output_format == "vertical_gameplay_bottom" else "top",
        "webcam": {
            "x": round(x, 4),
            "y": round(y, 4),
            "w": round(min(cam["w"] / width, 1 - x), 4),
            "h": round(min(cam["h"] / height, 1 - y), 4),
        },
        "zoom": round(max(1.0, min(3.0, height / max(1, game["h"]))), 4),
        "x": round(game["x"] / (width - game["w"]), 4) if width > game["w"] else 0.5,
        "y": round(game["y"] / (height - game["h"]), 4) if height > game["h"] else 0.5,
    }


CARRIED = "carried.json"  # a draft waiting to be moved over a clip whose cuts changed


def _same_ranges(first, second) -> bool:
    return len(first) == len(second) and all(
        abs(a - c) < 0.02 and abs(b - d) < 0.02 for (a, b), (c, d) in zip(first, second)
    )


def carried_draft(directory: Path, initial: dict, ranges, duration: float) -> dict:
    """The draft a clip had before its moment changed, over the new cut (``initial`` without one)."""
    from ..editor_look import move_document

    path = directory / CARRIED
    if not path.exists():
        return initial
    try:
        old = read_json(path)
        moved = move_document(
            old["draft"], old["original"], initial, [tuple(r) for r in old["ranges"]], ranges, old["duration"], duration
        )
        return EditDocument.model_validate(moved).validate_duration(duration).model_dump()
    except Exception:
        logging.getLogger(__name__).warning("The draft could not be moved to the new cut", exc_info=True)
        return initial


async def prefetch_next_clip(task_id: str, clip_id: str, window: int):
    """Start preparing the first unprepared clip among the next ``window`` ones.

    Clips follow the list order. The prepared clip carries on with what is left
    of the window, so prefetching takes one worker slot at a time. Returns the
    clip id it started, or None.
    """
    if window <= 0:
        return None
    from ..config import get_config
    from ..database import AsyncSessionLocal
    from ..media_storage import is_s3
    from ..repositories.clip_repository import ClipRepository
    from ..workers.job_queue import JobQueue

    async with AsyncSessionLocal() as db:
        clips = await ClipRepository.get_clips_by_task(db, task_id)
    ids = [clip["id"] for clip in clips]
    if clip_id not in ids:
        return None
    start = ids.index(clip_id) + 1
    for step, clip in enumerate(clips[start : start + window], start=1):
        directory = editor_dir(get_config().temp_dir, task_id, clip["id"], clip["filename"])
        await run_in_thread(
            MediaStorage().restore_editor, directory, s3_backed=is_s3(clip.get("file_path") or "")
        )
        with editor_lock(directory):
            # Ready, already being prepared, or failed before: leave it.
            if read_state(directory)["status"] != "unprepared":
                continue
            atomic_json(directory / "asset.json", {"status": "preparing"})
        try:
            await JobQueue.enqueue_job(
                "prepare_editor", task_id, clip["id"], clip["filename"], prefetch=window - step
            )
        except Exception:
            # Opening the clip later prepares it the usual way.
            (directory / "asset.json").unlink(missing_ok=True)
            logging.getLogger(__name__).warning("Editor prefetch could not be queued", exc_info=True)
            return None
        return clip["id"]
    return None


def carry_editor(
    temp_dir: str, task_id: str, clip_id: str, old: str, new: str, old_ranges=None, new_ranges=None,
    new_text: bool = False, new_title: bool = False,
) -> bool:
    """A clip rendered again keeps what was prepared and edited in the editor.

    With the same cuts the editor's picture (no title, no captions) did not change and goes along;
    the next opening gives the parts nobody touched the new look (``editor_look``). With other cuts
    (``old_ranges``/``new_ranges``) or another text (``new_text``) only the draft goes, for the next
    preparation to move it over. A title just typed outside the editor (``new_title``) wins over
    the one in the draft.
    """
    source, target = (editor_dir(temp_dir, task_id, clip_id, name) for name in (old, new))
    names = ("clean.mp4", "thumbnails.jpg", "original.json", "draft.json", "asset.json")
    same_cuts = not new_text and (old_ranges is None or _same_ranges(old_ranges, new_ranges))
    try:
        with editor_lock(source):
            if (source / CARRIED).exists() and not (source / "draft.json").exists():
                # Remade twice without opening the editor in between.
                target.mkdir(parents=True, exist_ok=True)
                carried = read_json(source / CARRIED)
                if new_title:
                    carried["draft"]["title"] = None
                atomic_json(target / CARRIED, carried)
                MediaStorage().save_editor(target)
                return True
            if not all((source / n).exists() for n in names) or read_json(source / "asset.json").get("status") != "ready":
                return False
            target.mkdir(parents=True, exist_ok=True)
            if not same_cuts:
                atomic_json(target / CARRIED, {
                    "draft": read_json(source / "draft.json")["document"],
                    "original": read_json(source / "original.json"),
                    "duration": read_json(source / "asset.json")["duration"],
                    "ranges": [list(item) for item in old_ranges],
                })
                MediaStorage().save_editor(target)
                return True
            try:
                os.link(source / names[0], target / names[0])
            except OSError:
                shutil.copy2(source / names[0], target / names[0])
            for name in names[1:-1]:
                shutil.copy2(source / name, target / name)
            if new_title:
                draft = read_json(target / "draft.json")
                draft["document"]["title"] = None
                atomic_json(target / "draft.json", draft)
            # Last: it is what says "ready". Without the look's version it is refreshed when opened.
            asset = read_json(source / names[-1])
            atomic_json(target / names[-1], {key: value for key, value in asset.items() if key not in {"look", "camera"}})
        MediaStorage().save_editor(target)
        return True
    except Exception:
        logging.getLogger(__name__).warning("The editor will prepare clip %s again", clip_id, exc_info=True)
        return False


@media_work
async def prepare_editor(ctx, task_id: str, clip_id: str, filename: str, prefetch: int = 0):
    from ..database import AsyncSessionLocal
    from .task_service import TaskService
    from ..config import get_config
    from ..video_utils import (
        create_optimized_clip,
        load_cached_transcript_data,
        get_words_for_keep_ranges,
    )
    from .. import editor_look
    from ..clip_editor import _caption_words_with_timings
    from ..clip_source_map import load_clip_caption_settings, load_clip_framing, source_range_bounds
    from .clip_source import ClipSource

    directory = editor_dir(get_config().temp_dir, task_id, clip_id, filename)
    storage = MediaStorage()
    shared_youtube_source = False
    source_url = None
    source = None
    clip_source = None
    render_source = None
    prepared = False
    try:
        await run_in_thread(storage.restore_editor, directory)
        async with AsyncSessionLocal() as db:
            service = TaskService(db)
            clip = await service.clip_repo.get_clip_by_id(db, clip_id)
            task = await service.task_repo.get_task_by_id(db, task_id)
            if (
                not task
                or not clip
                or clip["task_id"] != task_id
                or clip["filename"] != filename
            ):
                raise ValueError("O clipe original mudou. Abra o editor de novo.")
            ranges = await run_in_thread(service._get_clip_source_ranges, clip)
            source_url, source_type = task.get("source_url"), task.get("source_type")
            mode = task.get("processing_mode") or service.config.default_processing_mode
            cache = await service.cache_repo.get_cache(
                db, service._build_cache_key(source_url, source_type, mode)
            )
            source = (
                await run_in_thread(storage.local_path, cache["video_path"]) if cache and cache.get("video_path") else None
            )
            source_settings = await service._load_task_source_settings(task_id)
            caption_path = await run_in_thread(storage.local_path, clip["file_path"], metadata_only=True)
            caption_settings = load_clip_caption_settings(caption_path) or {}
            clip_framing = await run_in_thread(load_clip_framing, caption_path)
            output_format = source_settings.get("output_format")
            await db.close()

            async def framing(clean, turns=None, words=None):
                """(webcam layout, camera path, split screen) of the ready clip."""

                def look():
                    found = None
                    if output_format in WEBCAM_OUTPUT_FORMATS:
                        found = gameplay_framing(clean, source_settings.get("webcam_region"), output_format)
                        if found:
                            return found, None
                    elif output_format not in editor_look.SPEAKER_FORMATS:
                        return None, None
                    return None, clip_framing or editor_look.plan_framing(clean, output_format, turns, words)

                try:
                    return await run_in_thread(look)
                except Exception:
                    logging.getLogger(__name__).warning("Framing the clip for the editor failed", exc_info=True)
                    return None, None

            def dress(metadata, gameplay, plan):
                """What the page needs to show the clip as it is, and the draft's parts that say so."""
                camera = editor_look.camera_from(plan, metadata["duration"])
                split = editor_look.split_from(plan)
                # Offered again when the user switches the draft to webcam + game (or to split screen).
                metadata.update(gameplay=gameplay, camera=camera, split=split, look=LOOK_VERSION)
                return {
                    "framing": editor_look.clip_framing_document(output_format, gameplay, camera, split),
                    "captions": editor_look.clip_captions(task, source_settings, caption_settings),
                    "title": editor_look.clip_title(clip, source_settings),
                }

            def mark(words):
                """The ready clip's words in the accent colour, marked so they can be seen and changed."""
                found = editor_look.emphasised(words, caption_settings.get("highlight_words") or [])
                return [{**word, "highlight": bool(word.get("highlight")) or i in found} for i, word in enumerate(words)]

            files = ("clean.mp4", "draft.json", "original.json")
            if all((directory / name).exists() for name in files):
                # The video is ready; only how the clip looks is read again.
                clean = directory / "clean.mp4"
                metadata, (gameplay, plan) = await asyncio.gather(
                    run_in_thread(make_assets, directory), framing(clean)
                )
                with editor_lock(directory):
                    before, draft = read_json(directory / "original.json"), read_json(directory / "draft.json")
                    first = not before["captions"].get("template")
                    look = dress(metadata, gameplay, plan)
                    fresh = {**before, **look, "words": mark(before["words"]) if first else before["words"]}
                    if filename.startswith("combined_"):
                        fresh = before  # joined in the editor: it already looks like its own draft
                    fresh = EditDocument.model_validate(fresh).model_dump()
                    document = editor_look.refresh_document(draft["document"], before, fresh)
                    document = EditDocument.model_validate(document).model_dump()
                    atomic_json(directory / "original.json", fresh)
                    # A new revision, so a copy kept by the page does not win over it.
                    atomic_json(directory / "draft.json", {"revision": draft["revision"] + 1, "document": document})
                    atomic_json(directory / "asset.json", metadata)
                prepared = True
                return
            if source_type == "live":
                # A live keeps only the minutes around each clip.
                from ..live.archive import LiveClipSource

                clip_source = LiveClipSource(task_id)
                render_source = await clip_source.render_source(*source_range_bounds(ranges))
                source = clip_source.timing_path
            elif not source or not source.exists():
                if source_type == "youtube" and get_config().youtube_partial_download:
                    # Only this clip's minutes, not the whole (maybe hours-long) video.
                    clip_source = await ClipSource.for_task(
                        service.video_service, source_url, source_type
                    )
                    bounds = source_range_bounds(ranges)
                    render_source = await clip_source.render_source(*bounds)
                    source = clip_source.timing_path
                elif source_type == "youtube":
                    source = await _shared_youtube_source(
                        service.video_service, source_url, get_config().temp_dir
                    )
                    shared_youtube_source = True
                else:
                    source = await run_in_thread(service.video_service.resolve_local_video_path, source_url)
            if not source or not (source.exists() or render_source):
                raise ValueError(
                    "O vídeo original não está disponível. Restaure o arquivo original para editar este clipe."
                )
            directory.mkdir(parents=True, exist_ok=True)
            clean = directory / "clean.mp4"
            # The webcam search reads frames with OpenCV, slow on a copied AV1 picture.
            # Joined in the editor, a clip carries its own volume and speed, not the source's.
            finished = caption_path if caption_path.is_file() and not filename.startswith("combined_") else None
            rendered = output_format not in WEBCAM_OUTPUT_FORMATS and await run_in_thread(
                copy_clean, source, ranges, clean, render_source, finished
            )
            rendered = rendered or await run_in_thread(
                encode_clean, source, ranges, clean, render_source, finished
            )
            rendered = rendered or await run_in_thread(
                create_optimized_clip,
                source,
                ranges[0][0],
                ranges[-1][1],
                clean,
                add_subtitles=False,
                output_format="original",
                keep_ranges=ranges,
                hook_title=None,
                extend_to_sentence=False,
                render_source=render_source,
            )
            if not rendered:
                raise ValueError("Não foi possível preparar o vídeo original")

            turns, spoken = [], []
            if not clip_framing and output_format in editor_look.SPEAKER_FORMATS and get_config().speaker_framing:
                try:
                    from ..media.speaker_framing import build_clip_speaker_turns

                    turns, spoken = await run_in_thread(build_clip_speaker_turns, source, ranges)
                except Exception:
                    logging.getLogger(__name__).warning("Speaker turns for the editor failed", exc_info=True)
            # Both only read clean.mp4: thumbnails/waveform and the framing at once.
            metadata, (gameplay, plan) = await asyncio.gather(
                run_in_thread(make_assets, directory), framing(clean, turns, spoken)
            )
            transcript = load_cached_transcript_data(source)
            timed = get_words_for_keep_ranges(transcript, ranges) if transcript else []
            words = _caption_words_with_timings(
                (clip.get("text") or "").split(), timed, metadata["duration"]
            )
            duration = metadata["duration"]
            initial = (
                EditDocument.model_validate(
                    {
                        "segments": [{"id": "original", "start": 0, "end": duration}],
                        **dress(metadata, gameplay, plan),
                        "words": mark([
                            {
                                "id": f"word-{i}",
                                "start": max(0, min(w["start"], duration - 0.01)),
                                "end": max(0.01, min(w["end"], duration)),
                                "text": w["text"][:120],
                            }
                            for i, w in enumerate(words)
                            if w["start"] < duration and w["end"] > 0
                        ]),
                    }
                )
                .validate_duration(duration)
                .model_dump()
            )
            with editor_lock(directory):
                if not (directory / "draft.json").exists():
                    atomic_json(
                        directory / "draft.json",
                        {"revision": 0, "document": carried_draft(directory, initial, ranges, duration)},
                    )
                    atomic_json(directory / "original.json", initial)
                    (directory / CARRIED).unlink(missing_ok=True)
                atomic_json(directory / "asset.json", metadata)
            prepared = True
    except Exception as exc:
        logging.getLogger(__name__).exception("Editor preparation failed")
        await report_failure(exc, "Abrir um corte no editor")
        from ..youtube_utils import youtube_blocked_by_bot_check, youtube_bot_check_message

        error = (
            youtube_bot_check_message()
            if source_url and youtube_blocked_by_bot_check(source_url)
            else "Não foi possível preparar o vídeo original. Confira se ele está disponível e tente de novo."
        )
        atomic_json(directory / "asset.json", {"status": "failed", "error": error})
    finally:
        if clip_source is not None:
            clip_source.release(render_source)
            # A whole-video fallback stays for this video's other clips; the
            # media sweep removes it like any other download.
            clip_source.close(delete_full=False)
        elif shared_youtube_source:
            pass  # other clips of this video reuse it; the media sweep removes it
        elif source is not None:
            await run_in_thread(storage.save_source_metadata, source)
        await run_in_thread(storage.save_editor, directory)
        if prepared and prefetch > 0:
            try:
                await prefetch_next_clip(task_id, clip_id, prefetch)
            except Exception:
                logging.getLogger(__name__).warning("Editor prefetch failed", exc_info=True)


@media_work
async def export_editor(ctx, task_id: str, clip_id: str, filename: str, job_id: str):
    from ..config import get_config
    from ..database import AsyncSessionLocal
    from .task_service import TaskService

    directory = editor_dir(get_config().temp_dir, task_id, clip_id, filename)
    try:
        await run_in_thread(MediaStorage().restore_editor, directory, media=True)
        async with AsyncSessionLocal() as db:
            service = TaskService(db)
            clip = await service.clip_repo.get_clip_by_id(db, clip_id)
            if not clip or clip["task_id"] != task_id:
                raise ValueError("O clipe não existe mais")
        payload = json.loads((directory / f"request-{job_id}.json").read_text())
        if (directory / f"cancel-{job_id}").exists():
            raise InterruptedError()
        document = EditDocument.model_validate(payload["document"])
        await run_in_thread(
            render_document, directory, job_id, document, payload["preset"]
        )
        # Kortes Desktop free plan: the exported file carries the Kortes mark too.
        async with AsyncSessionLocal() as db:
            free_plan = (await TaskService(db)._load_task_source_settings(task_id)).get("watermark")
        if free_plan:
            from ..media.watermark import apply_watermark

            if not await run_in_thread(apply_watermark, directory / f"export-{job_id}.mp4"):
                raise RuntimeError("watermark failed")
        await run_in_thread(MediaStorage().persist_editor_export, directory, job_id)
        from ..desktop import export_clip

        title = document.title.text.strip() if document.title.enabled else ""
        saved = await export_clip(
            task_id, str(directory / f"export-{job_id}.mp4"), int(clip.get("clip_order") or 1),
            title or clip.get("hook_title"), edited=True,
        )
        atomic_json(
            directory / f"job-{job_id}.json",
            {"status": "completed", "progress": 100, **({"saved": saved.name} if saved else {})},
        )
    except InterruptedError:
        atomic_json(
            directory / f"job-{job_id}.json", {"status": "cancelled", "progress": 0}
        )
    except Exception as exc:
        logging.getLogger(__name__).exception("Editor export failed")
        await report_failure(exc, "Exportar no editor")
        atomic_json(
            directory / f"job-{job_id}.json",
            {
                "status": "failed",
                "error": "A exportação falhou. Sua edição está salva; tente exportar de novo.",
                "progress": 0,
            },
        )
    finally:
        await run_in_thread(MediaStorage().save_editor, directory)


async def report_failure(error: Exception, step: str) -> None:
    """Painel → Problemas: the site sees nothing of what happens in the editor."""
    from ..desktop import report_problem
    from ..failures import failure_report

    await report_problem("editor", failure_report(error, step))


def joined_camera(entries: list[dict], duration: float) -> dict | None:
    """The camera path over clips joined end to end, each following its own (or staying where it was put)."""
    from ..editor_look import slice_camera

    if not any(entry["state"].get("camera") for entry in entries):
        return None
    pieces, cursor = [], 0.0
    for entry in entries:
        framing, state = EditDocument.model_validate(entry["document"]).framing, entry["state"]
        for segment in entry["document"]["segments"]:
            length = segment["end"] - segment["start"]
            path = slice_camera(state.get("camera"), segment["start"], segment["end"], cursor) if framing.follow else []
            if not path:
                shown = min(1.0, state["height"] * 9 / 16 / state["width"]) / framing.zoom
                centre = round(framing.x * (1 - shown) + shown / 2, 4)
                path = [[round(cursor, 3), round(cursor + length, 3), centre, centre]]
            pieces += path
            cursor += length
    return {"pieces": pieces, "push": 0, "duration": round(duration, 3)} if pieces else None


@media_work
async def combine_editor(ctx, task_id: str, clip_id: str, filename: str, job_id: str):
    """Create a new clip from draft cuts, keeping every input clip and its draft."""
    import shutil
    import tempfile
    from ..config import get_config
    from ..database import AsyncSessionLocal
    from ..repositories.edit_transaction import task_edit_transaction
    from ..clip_source_map import save_clip_source_ranges, slice_source_ranges
    from ..editor_document import mapped_words, run_render
    from .task_service import TaskService

    directory = editor_dir(get_config().temp_dir, task_id, clip_id, filename)
    storage = MediaStorage()
    committed = False
    destination = None
    clip_path = None
    reference = None
    try:
        await run_in_thread(MediaStorage().restore_editor, directory)
        payload = json.loads((directory / f"request-{job_id}.json").read_text())
        entries = payload["inputs"]
        commands, filters, joins, all_words, ranges = ["ffmpeg", "-y"], [], [], [], []
        cursor = 0.0
        width, height = entries[0]["state"]["width"], entries[0]["state"]["height"]
        scale = min(1, 1920 / max(width, height))
        width, height = int(width * scale) // 2 * 2, int(height * scale) // 2 * 2
        # Keep the fastest input's frame rate (clips follow their source, 24-60 fps).
        fps = max(round(float(entry["state"].get("fps") or 30)) for entry in entries)
        fps = max(min(24, get_config().max_output_fps), min(get_config().max_output_fps, fps))
        for i, entry in enumerate(entries):
            source_dir = editor_dir(
                get_config().temp_dir, task_id, entry["id"], entry["filename"]
            )
            await run_in_thread(MediaStorage().restore_editor, source_dir, media=True)
            commands += ["-i", str(source_dir / "clean.mp4")]
            document = EditDocument.model_validate(entry["document"])
            all_words += [
                {
                    **w,
                    "id": uuid.uuid4().hex,
                    "start": w["start"] + cursor,
                    "end": w["end"] + cursor,
                }
                for w in mapped_words(document)
            ]
            for j, segment in enumerate(document.segments):
                key = f"{i}_{j}"
                filters.append(
                    f"[{i}:v]trim=start={segment.start}:end={segment.end},setpts=PTS-STARTPTS,scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}[v{key}]"
                )
                if entry["state"]["hasAudio"]:
                    filters.append(
                        f"[{i}:a]atrim=start={segment.start}:end={segment.end},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a{key}]"
                    )
                else:
                    filters.append(
                        f"anullsrc=r=48000:cl=stereo,atrim=duration={segment.end - segment.start}[a{key}]"
                    )
                joins += [f"[v{key}][a{key}]"]
                cursor += segment.end - segment.start
                ranges += slice_source_ranges(
                    entry["ranges"], segment.start, segment.end
                )
        filters.append("".join(joins) + f"concat=n={len(joins)}:v=1:a=1[v][a]")
        initial = {
            **entries[0]["document"],
            "segments": [{"id": "combined", "start": 0, "end": cursor}],
            "words": all_words,
        }
        document = EditDocument.model_validate(initial).validate_duration(cursor)
        camera = joined_camera(entries, cursor)
        with tempfile.TemporaryDirectory(prefix="combine_", dir=directory) as temp:
            work = Path(temp)
            # Cancellation/progress files share the parent job for both render passes.
            commands += [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "18",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(work / "clean.mp4"),
            ]
            await run_in_thread(run_render, commands, directory, job_id, cursor)
            if (directory / f"cancel-{job_id}").exists():
                raise InterruptedError()
            # The second pass watches the job's own cancel marker (no symlink:
            # Windows only lets administrators create them).
            atomic_json(work / "asset.json", {"camera": camera})
            await run_in_thread(render_document, work, job_id, document, "tiktok", directory)
            # Kortes Desktop free plan: joined cuts carry the Kortes mark like the others.
            async with AsyncSessionLocal() as db:
                free_plan = (await TaskService(db)._load_task_source_settings(task_id)).get("watermark")
            if free_plan:
                from ..media.watermark import apply_watermark

                if not await run_in_thread(apply_watermark, work / f"export-{job_id}.mp4"):
                    raise RuntimeError("watermark failed")
            new_filename = f"combined_{uuid.uuid4().hex}.mp4"
            clip_path = Path(get_config().temp_dir) / "clips" / new_filename
            clip_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(work / f"export-{job_id}.mp4", clip_path)
            save_clip_source_ranges(clip_path, ranges)
            metadata = {
                **await run_in_thread(make_assets, work), "camera": camera, "split": entries[0]["state"].get("split"),
                "gameplay": entries[0]["state"].get("gameplay"), "look": LOOK_VERSION,
            }
            # Finish durable export delivery before committing the new clip.
            # Cleanup may reclaim clip_path immediately after that commit.
            shutil.copy2(work / f"export-{job_id}.mp4", directory / f"export-{job_id}.mp4")
            await run_in_thread(MediaStorage().persist_editor_export, directory, job_id)
            reference = await run_in_thread(storage.persist_clip, str(clip_path), task_id)
            new_id = str(uuid.uuid4())
            destination = editor_dir(get_config().temp_dir, task_id, new_id, new_filename)
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copy2(work / "clean.mp4", destination / "clean.mp4")
            shutil.copy2(work / "thumbnails.jpg", destination / "thumbnails.jpg")
            atomic_json(destination / "draft.json", {"revision": 0, "document": document.model_dump()})
            atomic_json(destination / "original.json", document.model_dump())
            atomic_json(destination / "asset.json", metadata)
            await run_in_thread(storage.save_editor, destination)
            async with AsyncSessionLocal() as db:
                service = TaskService(db)
                async with task_edit_transaction(db, task_id):
                    clips = await service.clip_repo.get_clips_by_task(db, task_id)
                    if not all(
                        any(
                            c["id"] == entry["id"]
                            and c["filename"] == entry["filename"]
                            for c in clips
                        )
                        for entry in entries
                    ):
                        raise ValueError("Um dos clipes mudou durante a combinação")
                    new_id = await service.clip_repo.create_clip(
                        db,
                        task_id,
                        new_filename,
                        reference,
                        "00:00",
                        service._seconds_to_mmss(cursor),
                        cursor,
                        " ".join(w["text"] for w in all_words),
                        0,
                        "Combined in the clip editor",
                        max(c["clip_order"] for c in clips) + 1,
                        hook_title=document.title.text.strip() or None,
                        clip_id=new_id,
                        edited=True,
                    )
                    if reference != str(clip_path):
                        from ..repositories.media_repository import queue_delete
                        await queue_delete(db, str(clip_path))
                    await service.clip_repo.reorder_task_clips(db, task_id)
                committed = True
        atomic_json(
            directory / f"job-{job_id}.json",
            {"status": "completed", "progress": 100, "clip_id": new_id},
        )
    except InterruptedError:
        atomic_json(
            directory / f"job-{job_id}.json", {"status": "cancelled", "progress": 0}
        )
    except Exception as exc:
        logging.getLogger(__name__).exception("Combining editor drafts failed")
        await report_failure(exc, "Juntar cortes no editor")
        atomic_json(
            directory / f"job-{job_id}.json",
            {
                "status": "failed",
                "progress": 0,
                "error": "Não foi possível juntar os cortes. Os originais continuam como estavam.",
            },
        )
    finally:
        if not committed:
            # Queue exact staged objects. A fresh DB reference check protects
            # against a commit that succeeded before its response was lost.
            from ..repositories.media_repository import queue_delete
            async with AsyncSessionLocal() as db:
                for path, prefix in [(str(directory / f"export-{job_id}.mp4"), False),
                                     (storage.editor_reference(directory, f"export-{job_id}.mp4"), False) if storage.enabled else (None, False),
                                     (reference, False),
                                     (str(clip_path) if clip_path else None, False),
                                     (str(destination) if destination else None, True),
                                     (storage.editor_reference(destination) if storage.enabled and destination else None, True)]:
                    if path:
                        await queue_delete(db, path, prefix=prefix)
                await db.commit()
        try:
            await run_in_thread(storage.save_editor, directory)
        except STORAGE_ERRORS:
            logging.getLogger(__name__).warning("Editor job snapshot retained for upload retry")
