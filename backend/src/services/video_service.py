"""
Video service - handles video processing business logic.
"""

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, List, Dict, Any, Optional, Callable, Awaitable
import logging
import json
import subprocess
import time
import uuid

from .. import source_parts
from ..utils.async_helpers import run_in_thread
from ..youtube_utils import (
    async_download_youtube_video,
    async_get_youtube_video_info,
    async_get_youtube_video_title,
    cleanup_downloaded_files,
    get_youtube_video_id,
    youtube_blocked_by_bot_check,
    youtube_bot_check_message,
)
from ..video_utils import (
    get_video_transcript,
    create_clips_with_transitions,
    create_optimized_clip,
    load_cached_transcript_data,
    parse_timestamp_to_seconds,
    build_clip_keep_ranges,
    build_keep_ranges_from_source_ranges,
    build_clip_signal_summary,
    get_words_for_keep_ranges,
    apply_segment_hook_teaser,
    extend_keep_ranges_to_sentence_boundary,
    keep_ranges_transcript_text,
    snap_clip_start_to_sentence,
    seconds_to_mmss,
    get_transcript_text_in_range,
)
from ..media.timeline import extend_keep_ranges_to_min_duration
from ..media.title_styles import normalize_title_style
from ..clip_source_map import (
    normalize_source_ranges,
    save_clip_source_ranges,
    source_range_bounds,
)
from ..ai import get_clip_duration_profile, get_most_relevant_parts_by_transcript
from ..config import get_config
from ..media.transcription import (
    time_left_label,
    transcribes_on_this_pc,
    update_transcript_cache,
    whisper_is_busy,
    whisper_needs_download,
    download_fast_whisper,
)
from ..media.voice_energy import energy_zscores, measure_voice_energy
from ..media_storage import MediaStorage
from ..youtube_sections import download_youtube_audio

from ..show import caption_look, caption_words_per_line, clip_voice, teaser_count

if TYPE_CHECKING:
    from .clip_source import ClipSource
    from ..show import ShowReporter

logger = logging.getLogger(__name__)
UPLOAD_URL_PREFIX = "upload://"
# From here on, transcribing on the PC takes long enough to tell how much is left.
LONG_TRANSCRIPTION_SECONDS = 20 * 60


class VideoService:
    """Service for video processing operations."""

    @staticmethod
    def _ground_segment_text(
        segment_payload: Dict[str, Any],
        transcript_data: Optional[Dict[str, Any]],
    ) -> str:
        if not transcript_data:
            return str(segment_payload.get("text") or "").strip()

        start_time = str(segment_payload.get("start_time") or "").strip()
        end_time = str(segment_payload.get("end_time") or "").strip()
        if not start_time or not end_time:
            return str(segment_payload.get("text") or "").strip()

        start_seconds = parse_timestamp_to_seconds(start_time)
        end_seconds = parse_timestamp_to_seconds(end_time)
        if end_seconds <= start_seconds:
            return str(segment_payload.get("text") or "").strip()

        grounded_text = get_transcript_text_in_range(
            transcript_data,
            start_seconds,
            end_seconds,
        ).strip()
        return grounded_text or str(segment_payload.get("text") or "").strip()

    @staticmethod
    def _get_file_duration(path: Path) -> Optional[float]:
        """Return video duration in seconds via ffprobe, or None on failure."""
        try:
            result = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "csv=p=0",
                    str(path),
                ],
                capture_output=True, text=True, check=True,
            )
            return float(result.stdout.strip())
        except Exception:
            return None

    @staticmethod
    def _build_fallback_segment(
        video_duration: Optional[float],
        transcript: str,
        target_duration: int,
    ) -> Dict[str, Any]:
        """Create a bounded starter clip when AI analysis selects no segments."""
        fallback_duration = max(1.0, float(target_duration or 30))
        if video_duration and video_duration > 0:
            fallback_duration = min(fallback_duration, max(1.0, video_duration))

        transcript_preview = " ".join((transcript or "").split())
        if len(transcript_preview) > 240:
            transcript_preview = f"{transcript_preview[:237]}..."

        return {
            "start_time": "00:00",
            "end_time": seconds_to_mmss(fallback_duration),
            "text": transcript_preview,
            "relevance_score": 0.25,
            "reasoning": (
                "AI analysis did not identify a strong standalone segment, "
                "so SupoClip generated the first available portion of the video."
            ),
            "virality_score": 0,
            "hook_score": 0,
            "engagement_score": 0,
            "value_score": 0,
            "shareability_score": 0,
            "hook_type": "fallback",
            "hook_title": None,
        }

    @staticmethod
    def resolve_local_video_path(url: str) -> Path:
        """Resolve uploaded-video references without exposing server filesystem paths."""
        if url.startswith(UPLOAD_URL_PREFIX):
            if url.startswith("upload://s3/"):
                storage = MediaStorage()
                return storage.local_path(storage.source_reference(url))
            filename = Path(url.removeprefix(UPLOAD_URL_PREFIX)).name
            return Path(get_config().temp_dir) / "uploads" / filename
        raise ValueError("Only upload:// references are allowed for local video sources")

    @staticmethod
    async def download_video(url: str, task_id: Optional[str] = None) -> Optional[Path]:
        """
        Download a YouTube video asynchronously.
        """
        kept = await run_in_thread(source_parts.whole_video, get_youtube_video_id(url))
        if kept:
            logger.info("Using the copy of this video already on this PC: %s", kept.name)
            return kept
        logger.info(f"Starting video download: {url}")
        video_path = await async_download_youtube_video(url, 3, task_id)

        if not video_path:
            logger.error(f"Failed to download video: {url}")
            return None

        logger.info(f"Video downloaded successfully: {video_path}")
        video_id = get_youtube_video_id(url)
        if video_id:
            try:
                await run_in_thread(MediaStorage().restore_youtube_metadata, video_id, Path(video_path))
            except BaseException:
                await run_in_thread(cleanup_downloaded_files, video_id, source_path=Path(video_path))
                raise
        return video_path

    @staticmethod
    async def download_audio(
        url: str, on_progress: Optional[Callable[[float], Awaitable[None]]] = None
    ) -> Optional[Path]:
        """Audio-only download of a YouTube video (for long sources)."""
        loop = asyncio.get_running_loop()

        def report(share: float) -> None:
            asyncio.run_coroutine_threadsafe(on_progress(share), loop)

        audio_path = await run_in_thread(download_youtube_audio, url, report if on_progress else None)
        if not audio_path:
            logger.warning("Audio-first download failed; downloading the whole video")
            return None
        video_id = get_youtube_video_id(url)
        if video_id:
            try:
                await run_in_thread(MediaStorage().restore_youtube_metadata, video_id, audio_path)
            except BaseException:
                await run_in_thread(cleanup_downloaded_files, video_id, source_path=audio_path)
                raise
        return audio_path

    @staticmethod
    async def get_video_title(url: str) -> str:
        """
        Get video title asynchronously.
        Returns a default title if retrieval fails.
        """
        try:
            title = await async_get_youtube_video_title(url)
            return title or "YouTube Video"
        except Exception as e:
            logger.warning(f"Failed to get video title: {e}")
            return "YouTube Video"

    @staticmethod
    async def generate_transcript(
        video_path: Path,
        processing_mode: str = "balanced",
        source_url: Optional[str] = None,
        on_progress: Optional[Callable[[float], Awaitable[None]]] = None,
    ) -> str:
        """
        Generate transcript from video using the configured provider
        (assemblyai, whisper, or youtube_captions).
        Runs in thread pool to avoid blocking. ``on_progress`` gets the share
        done (0-1) while local Whisper works (other providers do not report it).
        """
        logger.info(f"Generating transcript for: {video_path}")
        speech_model = "best"
        runtime_config = get_config()
        # The fast-mode model selector is only meaningful for AssemblyAI; the
        # other providers ignore it and would otherwise silently change behaviour.
        if processing_mode == "fast" and runtime_config.transcription_provider == "assemblyai":
            speech_model = runtime_config.fast_mode_transcript_model

        thread_progress = None
        if on_progress:
            loop = asyncio.get_running_loop()
            last = {"share": -1.0}

            def thread_progress(share: float) -> None:
                # Whisper calls this per 30 s window; send a step every 2%.
                if share - last["share"] < 0.02 and share < 1.0:
                    return
                last["share"] = share
                asyncio.run_coroutine_threadsafe(on_progress(share), loop)

        transcript = await run_in_thread(
            get_video_transcript, video_path, speech_model, source_url, thread_progress
        )
        logger.info(f"Transcript generated: {len(transcript)} characters")
        return transcript

    @staticmethod
    async def download_whisper(model_name: str, progress_callback: Callable) -> None:
        """The first transcription on this PC: get Whisper's model, saying how far it is."""
        loop = asyncio.get_running_loop()
        last = {"percent": 0}

        def message(percent: int) -> str:
            return f"Baixando o transcritor (só na primeira vez)... {percent}%"

        def on_download(share: float) -> None:
            percent = int(share * 100)
            if percent > last["percent"]:
                last["percent"] = percent
                asyncio.run_coroutine_threadsafe(progress_callback(30, message(percent), "processing"), loop)

        await progress_callback(30, message(0), "processing")
        await run_in_thread(download_fast_whisper, model_name, on_download)
        await progress_callback(30, "Gerando a transcrição...", "processing")

    @staticmethod
    async def analyze_transcript(
        transcript: str,
        clip_signals: Optional[str] = None,
        performance_context: Optional[str] = None,
        clip_duration: Optional[str] = "auto",
        voice_energy: Optional[List[float]] = None,
        clip_count: Optional[int] = None,
        strictness: Optional[str] = None,
    ) -> Any:
        """
        Analyze transcript with AI to find relevant segments.
        This is already async, no need to wrap.
        """
        logger.info(f"Starting AI analysis of transcript (clip_duration={clip_duration})")
        relevant_parts = await get_most_relevant_parts_by_transcript(
            transcript,
            clip_signals=clip_signals,
            performance_context=performance_context,
            clip_duration=clip_duration,
            voice_energy=voice_energy,
            clip_count=clip_count,
            strictness=strictness,
        )
        logger.info(
            f"AI analysis complete: {len(relevant_parts.most_relevant_segments)} segments found"
        )
        return relevant_parts

    @staticmethod
    async def create_video_clips(
        video_path: Path,
        segments: List[Dict[str, Any]],
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        output_format: str = "vertical",
        add_subtitles: bool = True,
        cleanup_settings: Optional[Dict[str, Any]] = None,
        webcam_region: Optional[Dict[str, float]] = None,
        hook_intro: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """
        Create standalone video clips from segments with optional subtitles.
        Runs in thread pool as video processing is CPU-intensive.
        output_format: 'vertical' (9:16) or 'original' (keep source size, faster).
        add_subtitles: False skips subtitles; with original format uses ffmpeg stream copy (no re-encode).
        """
        logger.info(f"Creating {len(segments)} video clips subtitles={add_subtitles}")
        clips_output_dir = Path(get_config().temp_dir) / "clips"
        clips_output_dir.mkdir(parents=True, exist_ok=True)

        clips_info = await run_in_thread(
            create_clips_with_transitions,
            video_path,
            segments,
            clips_output_dir,
            font_family,
            font_size,
            font_color,
            caption_template,
            output_format,
            add_subtitles,
            cleanup_settings,
            webcam_region=webcam_region,
            hook_intro=hook_intro,
        )

        logger.info(f"Successfully created {len(clips_info)} clips")
        return clips_info

    @staticmethod
    async def create_single_clip(
        video_path: Path,
        segment: Dict[str, Any],
        clip_index: int,
        output_dir: Path,
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        output_format: str = "vertical",
        add_subtitles: bool = True,
        cleanup_settings: Optional[Dict[str, Any]] = None,
        webcam_region: Optional[Dict[str, float]] = None,
        hook_intro: Optional[bool] = None,
        clip_source: Optional["ClipSource"] = None,
        show: Optional["ShowReporter"] = None,
        watermark: bool = False,
        title_overlay: bool = True,
        title_style: Optional[Dict[str, Any]] = None,
        min_seconds: float = 0.0,
    ) -> Optional[Dict[str, Any]]:
        """Render a single clip in the thread pool and return clip_info dict, or None on failure.

        ``min_seconds``: the shortest an AI-chosen clip may come out once cut
        (``clip_min_seconds``); edited clips (given ranges) keep their length.

        ``watermark``: Kortes Desktop's free plan burns the Kortes mark into the clip
        (a clip without it is never handed out on that plan).

        ``video_path`` times the clip (word timings, sentence snapping, cleanup,
        teaser). With ``clip_source`` the picture comes from a section of the
        source downloaded just for this clip.
        """
        render_source = None
        try:
            provided_keep_ranges = normalize_source_ranges(segment.get("keep_ranges"))
            source_ranges = normalize_source_ranges(segment.get("source_ranges"))
            provided_bounds = source_range_bounds(provided_keep_ranges or source_ranges)
            if provided_bounds:
                start_seconds, end_seconds = provided_bounds
            else:
                start_seconds = parse_timestamp_to_seconds(segment["start_time"])
                end_seconds = parse_timestamp_to_seconds(segment["end_time"])
            duration = end_seconds - start_seconds

            if duration <= 0:
                logger.warning(
                    f"Skipping clip {clip_index + 1}: invalid duration {duration:.1f}s"
                )
                return None

            unique_suffix = uuid.uuid4().hex[:12]
            clip_filename = (
                f"clip_{clip_index + 1}_"
                f"{segment['start_time'].replace(':', '')}-"
                f"{segment['end_time'].replace(':', '')}_"
                f"{unique_suffix}.mp4"
            )
            clip_path = output_dir / clip_filename
            if provided_keep_ranges:
                keep_ranges = provided_keep_ranges
            elif source_ranges:
                keep_ranges = build_keep_ranges_from_source_ranges(
                    video_path,
                    source_ranges,
                    cleanup_settings,
                )
            else:
                start_seconds = snap_clip_start_to_sentence(
                    video_path, start_seconds, end_seconds
                )
                keep_ranges = build_clip_keep_ranges(
                    video_path,
                    start_seconds,
                    end_seconds,
                    cleanup_settings,
                )
            if not provided_keep_ranges:
                # Given cuts are the ready clip's own (a new title, new styling): longer, they would
                # show words that are not in its text and undo a trim made by hand.
                keep_ranges = extend_keep_ranges_to_sentence_boundary(video_path, keep_ranges)
            window_of = getattr(clip_source, "window", None) if clip_source is not None else None
            window = window_of(*source_range_bounds(keep_ranges)) if window_of and keep_ranges else None
            if window:
                # A live keeps only the minutes around each clip: snapping must not reach past them.
                keep_ranges = [
                    (max(a, window[0]), min(b, window[1]))
                    for a, b in keep_ranges
                    if min(b, window[1]) - max(a, window[0]) > 0.05
                ]
            clip_text = segment.get("text", "")
            if min_seconds and not provided_keep_ranges and not source_ranges:
                # The creator's length is a floor ("Longo" = 60 s+, YouTube only pays from 60 s):
                # what cleanup, snapping and the review took off comes back after the end.
                keep_ranges = await run_in_thread(
                    extend_keep_ranges_to_min_duration,
                    video_path, keep_ranges, min_seconds, cleanup_settings, window,
                )
            if not provided_keep_ranges and not source_ranges:
                keep_ranges = apply_segment_hook_teaser(
                    video_path, keep_ranges, segment,
                    enabled=hook_intro, rewind=hook_intro is True,
                )
                # Snapping, cleanup and the teaser change what is spoken; keep
                # the stored text word-for-word with the rendered timeline.
                clip_text = keep_ranges_transcript_text(video_path, keep_ranges) or clip_text

            if show is not None:
                # The page's show: the real cuts and every word on the clip's timeline.
                transcript = load_cached_transcript_data(video_path) or {}
                timed = get_words_for_keep_ranges(transcript, keep_ranges)
                await show.clip(
                    stage="cortes",
                    ranges=[[round(a, 2), round(b, 2)] for a, b in keep_ranges],
                    teaser=teaser_count(keep_ranges),
                    duration=round(sum(b - a for a, b in keep_ranges), 2),
                    words=[
                        {"text": w["text"], "start": round(w["start"], 2), "end": round(w["end"], 2)}
                        for w in timed
                    ],
                    title=segment.get("hook_title") if title_overlay else None,
                    words_per_line=caption_words_per_line(caption_template),
                    caption_look=caption_look(caption_template, font_family, font_color, font_size) if add_subtitles else None,
                    title_style=normalize_title_style(title_style),
                    voice=clip_voice(transcript.get("voice_energy_db"), keep_ranges),
                )
            if clip_source is not None:
                bounds = source_range_bounds(keep_ranges)
                if bounds:
                    if show is not None and getattr(clip_source, "sections", False):
                        await show.clip(stage="trecho")
                    render_source = await clip_source.render_source(*bounds)

            success = await run_in_thread(
                create_optimized_clip,
                video_path,
                start_seconds,
                end_seconds,
                clip_path,
                add_subtitles,
                font_family,
                font_size,
                font_color,
                caption_template,
                output_format,
                keep_ranges,
                # "Título no início" off: the title is kept on the clip, not drawn on it.
                segment.get("hook_title") if title_overlay else None,
                webcam_region=webcam_region,
                hook_rewind=hook_intro is True,
                render_source=render_source,
                show_hook=show.clip_threadsafe if show is not None else None,
                show_dir=show.clip_dir if show is not None else None,
                show_url=show.asset_url if show is not None else None,
                title_style=title_style,
            )

            if not success:
                logger.error(f"Failed to create clip {clip_index + 1}")
                return None
            if watermark:
                from ..media.watermark import apply_watermark

                if not await run_in_thread(apply_watermark, clip_path):
                    logger.error("Watermark failed on clip %d; dropping it", clip_index + 1)
                    clip_path.unlink(missing_ok=True)
                    return None

            save_clip_source_ranges(clip_path, keep_ranges)
            cleaned_duration = sum(end - start for start, end in keep_ranges)
            logger.info(
                f"Created clip {clip_index + 1}: {cleaned_duration:.1f}s"
            )
            return {
                "clip_id": clip_index + 1,
                "filename": clip_filename,
                "path": str(clip_path),
                "start_time": segment["start_time"],
                "end_time": segment["end_time"],
                "duration": cleaned_duration,
                "text": clip_text,
                "relevance_score": segment.get("relevance_score", 0.0),
                "reasoning": segment.get("reasoning", ""),
                "virality_score": segment.get("virality_score", 0),
                "hook_score": segment.get("hook_score", 0),
                "engagement_score": segment.get("engagement_score", 0),
                "value_score": segment.get("value_score", 0),
                "shareability_score": segment.get("shareability_score", 0),
                "hook_type": segment.get("hook_type"),
                "hook_title": segment.get("hook_title"),
                "keep_ranges": keep_ranges,
            }
        except Exception as e:
            logger.error(f"Error creating clip {clip_index + 1}: {e}", exc_info=True)
            return None
        finally:
            if clip_source is not None:
                clip_source.release(render_source)

    @staticmethod
    async def apply_single_transition(
        prev_clip_path: Path,
        current_clip_info: Dict[str, Any],
        clip_index: int,
        output_dir: Path,
    ) -> Dict[str, Any]:
        """Return the original clip info.

        Standalone exports intentionally do not depend on adjacent clips.
        """
        logger.info(
            "Skipping inter-clip transition for clip %s to preserve standalone exports",
            clip_index + 1,
        )
        return current_clip_info

    @staticmethod
    def determine_source_type(url: str) -> str:
        """Determine if source is YouTube or uploaded file."""
        video_id = get_youtube_video_id(url)
        if video_id:
            return "youtube"
        if url.startswith(UPLOAD_URL_PREFIX):
            return "video_url"
        raise ValueError("Só são aceitos links do YouTube ou referências upload://")

    @staticmethod
    async def process_video_complete(
        url: str,
        source_type: str,
        task_id: Optional[str] = None,
        font_family: Optional[str] = None,
        font_size: Optional[int] = None,
        font_color: Optional[str] = None,
        caption_template: str = "default",
        processing_mode: str = "fast",
        output_format: str = "vertical",
        add_subtitles: bool = True,
        max_video_duration: Optional[int] = None,
        cached_transcript: Optional[str] = None,
        cached_analysis_json: Optional[str] = None,
        progress_callback: Optional[Callable[[int, str, str], Awaitable[None]]] = None,
        should_cancel: Optional[Callable[[], Awaitable[bool]]] = None,
        performance_context: Optional[str] = None,
        clip_duration: Optional[str] = "auto",
        clip_count: Optional[int] = None,
        strictness: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Complete video processing pipeline.

        ``clip_count``: how many clips the user asked for (None: automatic).
        Returns dict with segments and clips info.

        progress_callback: Optional function to call with progress updates
                          Signature: async def callback(progress: int, message: str, status: str)
        """
        video_path: Optional[Path] = None
        source_media = "video"
        try:
            runtime_config = get_config()
            duration_limit = (
                runtime_config.max_video_duration
                if max_video_duration is None
                else max_video_duration
            )
            # Step 1: Get video path (download or use existing)
            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")

            if progress_callback:
                await progress_callback(10, "Baixando o vídeo...", "processing")

            if source_type == "youtube":
                video_info = await async_get_youtube_video_info(url, task_id=task_id)
                if video_info:
                    duration = video_info.get("duration", 0)
                    if duration and duration > duration_limit:
                        mins = duration_limit // 60
                        raise Exception(
                            f"O vídeo é longo demais ({duration // 60} min). "
                            f"A duração máxima permitida é de {mins} minutos."
                        )

                duration = (video_info or {}).get("duration") or 0
                if (
                    getattr(runtime_config, "youtube_partial_download", False)
                    and getattr(runtime_config, "youtube_download_provider", "yt_dlp") == "yt_dlp"
                    and (
                        duration >= getattr(runtime_config, "youtube_partial_download_min_seconds", 1200)
                        # Just ended: YouTube has no file of it yet, only slow pieces.
                        or (duration and (video_info or {}).get("live_status") == "post_live")
                    )
                ):
                    # Long video: sound first; each clip later fetches only
                    # the minutes it shows.
                    just_ended = (video_info or {}).get("live_status") == "post_live"
                    downloading = (
                        "A live acabou há pouco e o YouTube ainda a entrega aos poucos. Baixando o áudio..."
                        if just_ended
                        else "Baixando o áudio do vídeo..."
                    )
                    if progress_callback:
                        await progress_callback(10, downloading, "processing")

                    async def audio_progress(share: float) -> None:
                        if progress_callback:
                            await progress_callback(
                                10 + int(share * 9), f"{downloading} {int(share * 100)}%", "processing"
                            )

                    video_path = await VideoService.download_audio(url, audio_progress)
                    if video_path:
                        source_media = "audio"
                if not video_path:
                    video_path = await VideoService.download_video(url, task_id=task_id)
                if not video_path:
                    if youtube_blocked_by_bot_check(url):
                        raise Exception(youtube_bot_check_message())
                    raise Exception("Não foi possível baixar o vídeo")
            else:
                video_path = (
                    await run_in_thread(VideoService.resolve_local_video_path, url)
                    if url.startswith("upload://s3/")
                    else VideoService.resolve_local_video_path(url)
                )
                if not video_path.exists():
                    raise Exception("Video file not found")

            # Post-download duration guard (catches cases where preflight info was unavailable)
            file_duration = VideoService._get_file_duration(video_path)
            if file_duration and file_duration > duration_limit:
                mins = duration_limit // 60
                raise Exception(
                    f"O vídeo é longo demais ({int(file_duration) // 60} min). "
                    f"A duração máxima permitida é de {mins} minutos."
                )

            # Step 2: Generate transcript
            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")

            if progress_callback:
                await progress_callback(30, "Gerando a transcrição...", "processing")

            transcript = cached_transcript
            # Database text alone cannot recreate timed captions or cleanup.
            # Repair older caches whose word-timing sidecar was removed.
            needs_word_timings = (
                bool(transcript)
                and getattr(runtime_config, "transcription_provider", "assemblyai") != "youtube_captions"
                and not (load_cached_transcript_data(video_path) or {}).get("words")
            )
            if not transcript or needs_word_timings:
                # A long video on local Whisper takes a while: say so, and how long is left.
                on_pc = bool(progress_callback) and await run_in_thread(transcribes_on_this_pc, runtime_config)
                long_video = on_pc and bool(file_duration and file_duration >= LONG_TRANSCRIPTION_SECONDS)
                first: Dict[str, float] = {}

                async def transcription_progress(share: float) -> None:
                    if not progress_callback:
                        return
                    message = f"Gerando a transcrição... {int(share * 100)}%"
                    if long_video:
                        now = time.monotonic()
                        first.setdefault("share", share)
                        first.setdefault("at", now)
                        done = share - first["share"]
                        message = f"Gerando a transcrição neste PC... {int(share * 100)}%"
                        if done > 0 and share < 1:
                            left = (1 - share) * (now - first["at"]) / done
                            message += f", {time_left_label(left)}"
                    await progress_callback(30 + int(share * 15), message, "processing")

                if progress_callback and on_pc:
                    if await run_in_thread(whisper_needs_download, runtime_config):
                        await VideoService.download_whisper(runtime_config.whisper_model, progress_callback)
                    if whisper_is_busy():
                        await progress_callback(
                            30, "Esperando a transcrição do outro vídeo terminar...", "processing"
                        )
                    elif long_video:
                        await progress_callback(
                            30, "Gerando a transcrição neste PC... calculando o tempo", "processing"
                        )

                transcript = await VideoService.generate_transcript(
                    video_path,
                    processing_mode=processing_mode,
                    source_url=url if source_type == "youtube" else None,
                    on_progress=transcription_progress,
                )

            # Facts kept beside the word timings: later edits time clips from
            # this cache after the downloaded source is gone.
            if file_duration:
                await run_in_thread(
                    update_transcript_cache, video_path, source_duration=file_duration
                )
            voice_energy: Optional[List[float]] = None
            try:
                levels = await run_in_thread(measure_voice_energy, video_path)
                voice_energy = energy_zscores(levels) if levels else None
            except Exception as exc:
                logger.warning("Voice energy measurement failed: %s", exc)

            # Preserve paid word timings before any analysis/cancellation path.
            try:
                await run_in_thread(MediaStorage().save_source_metadata, video_path)
            except Exception:
                logger.warning("Source word timings retained locally for upload retry")

            # Step 3: AI analysis
            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")

            if progress_callback:
                await progress_callback(
                    50, "Analisando o conteúdo com IA...", "processing"
                )

            relevant_parts = None
            if cached_analysis_json:
                try:
                    cached_analysis = json.loads(cached_analysis_json)
                    segments = cached_analysis.get("most_relevant_segments", [])
                    if not segments:
                        logger.info(
                            "Ignoring cached transcript analysis with no clip segments"
                        )
                    else:

                        class _SimpleResult:
                            def __init__(self, payload: Dict[str, Any]):
                                self.summary = payload.get("summary")
                                self.key_topics = payload.get("key_topics")
                                self.most_relevant_segments = payload.get(
                                    "most_relevant_segments", []
                                )

                        relevant_parts = _SimpleResult(
                            {
                                "summary": cached_analysis.get("summary"),
                                "key_topics": cached_analysis.get("key_topics", []),
                                "most_relevant_segments": segments,
                            }
                        )
                except Exception:
                    relevant_parts = None

            if relevant_parts is None:
                try:
                    clip_signals = await run_in_thread(
                        build_clip_signal_summary,
                        video_path,
                        transcript,
                    )
                except Exception as exc:
                    logger.warning("Clip signal extraction failed: %s", exc)
                    clip_signals = None
                relevant_parts = await VideoService.analyze_transcript(
                    transcript,
                    clip_signals=clip_signals,
                    performance_context=performance_context,
                    clip_duration=clip_duration,
                    voice_energy=voice_energy,
                    clip_count=clip_count,
                    strictness=strictness,
                )

            # Step 4: Create clips
            if should_cancel and await should_cancel():
                raise Exception("Task cancelled")

            if progress_callback:
                await progress_callback(70, "Criando os clipes...", "processing")

            raw_segments = relevant_parts.most_relevant_segments
            segments_json: List[Dict[str, Any]] = []
            transcript_data = load_cached_transcript_data(video_path)
            for segment in raw_segments:
                if isinstance(segment, dict):
                    virality = segment.get("virality") or {}
                    if hasattr(virality, "model_dump"):
                        virality = virality.model_dump()
                    segment_payload = {
                        "start_time": segment.get("start_time"),
                        "end_time": segment.get("end_time"),
                        "text": segment.get("text", ""),
                        "relevance_score": segment.get("relevance_score", 0.0),
                        "reasoning": segment.get("reasoning", ""),
                        "virality_score": virality.get("total_score", 0),
                        "hook_score": virality.get("hook_score", 0),
                        "engagement_score": virality.get("engagement_score", 0),
                        "value_score": virality.get("value_score", 0),
                        "shareability_score": virality.get("shareability_score", 0),
                        "hook_type": virality.get("hook_type"),
                        "hook_title": segment.get("hook_title"),
                        "hook_start_time": segment.get("hook_start_time"),
                        "hook_end_time": segment.get("hook_end_time"),
                    }
                else:
                    virality = segment.virality.model_dump() if segment.virality else {}
                    segment_payload = {
                        "start_time": segment.start_time,
                        "end_time": segment.end_time,
                        "text": segment.text,
                        "relevance_score": segment.relevance_score,
                        "reasoning": segment.reasoning,
                        "virality_score": virality.get("total_score", 0),
                        "hook_score": virality.get("hook_score", 0),
                        "engagement_score": virality.get("engagement_score", 0),
                        "value_score": virality.get("value_score", 0),
                        "shareability_score": virality.get("shareability_score", 0),
                        "hook_type": virality.get("hook_type"),
                        "hook_title": getattr(segment, "hook_title", None),
                        "hook_start_time": getattr(segment, "hook_start_time", None),
                        "hook_end_time": getattr(segment, "hook_end_time", None),
                    }

                segment_payload["text"] = VideoService._ground_segment_text(
                    segment_payload,
                    transcript_data,
                )
                segments_json.append(segment_payload)

            clip_limit = runtime_config.max_clips
            if processing_mode == "fast":
                clip_limit = min(clip_limit, runtime_config.fast_mode_max_clips)
            if clip_count:
                clip_limit = clip_count
            segments_json = segments_json[: max(1, clip_limit)]

            if not segments_json:
                logger.warning(
                    "AI analysis selected no segments; using fallback clip window"
                )
                # The creator's chosen length when there is one ("Longo": 60 s).
                fallback_seconds = (
                    get_clip_duration_profile(clip_duration)["ideal_min"]
                    if clip_duration in {"short", "medium", "long"}
                    else runtime_config.clip_duration
                )
                segments_json = [
                    VideoService._build_fallback_segment(
                        file_duration,
                        transcript,
                        fallback_seconds,
                    )
                ]

            return {
                "segments": segments_json,
                "segments_to_render": segments_json,
                "video_path": str(video_path),
                # "audio": long YouTube video analysed from its sound; clips
                # download their own sections.
                "source_media": source_media,
                # Per-second z-scores; the final review reads them per clip.
                "voice_energy": voice_energy,
                "clips": [],
                "summary": relevant_parts.summary if relevant_parts else None,
                "key_topics": relevant_parts.key_topics if relevant_parts else None,
                "transcript": transcript,
                "analysis_json": json.dumps(
                    {
                        "summary": relevant_parts.summary if relevant_parts else None,
                        "key_topics": relevant_parts.key_topics
                        if relevant_parts
                        else [],
                        "most_relevant_segments": segments_json,
                    }
                ),
            }

        except (Exception, asyncio.CancelledError) as e:
            if source_type == "youtube" and video_path is not None:
                video_id = get_youtube_video_id(url)
                if video_id:
                    try:
                        cleanup_downloaded_files(video_id, source_path=video_path)
                    except Exception:
                        logger.exception("Could not clean up failed YouTube download")
            logger.error(f"Error in video processing pipeline: {e}")
            raise
