"""
Worker tasks - background jobs processed by arq workers.
"""

import logging
import os
from typing import Dict, Any, Optional
import json
from arq import Retry, cron
from arq.worker import func
from .media_cleanup import cleanup_media, purge_expired_source_videos, sweep_orphaned_media
from ..repositories.task_run_guard import TaskRunBusy

from ..observability import configure_logging, set_trace_id

configure_logging()

logger = logging.getLogger(__name__)


async def process_video_task(
    ctx: Dict[str, Any],
    task_id: str,
    url: str,
    source_type: str,
    user_id: str,
    font_family: Optional[str] = None,
    font_size: Optional[int] = None,
    font_color: Optional[str] = None,
    caption_template: str = "default",
    processing_mode: str = "fast",
    output_format: str = "vertical",
    add_subtitles: bool = True,
    cleanup_settings: Dict[str, Any] | None = None,
    clip_duration: Optional[str] = "auto",
    webcam_region: Dict[str, float] | None = None,
    hook_intro: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Background worker task to process a video.

    Args:
        ctx: arq context (provides Redis connection and other utilities)
        task_id: Task ID to update
        url: Video URL or file path
        source_type: "youtube" or "upload"
        user_id: User ID who created the task
        font_family: Font family for subtitles
        font_size: Font size for subtitles
        font_color: Font color for subtitles

    Returns:
        Dict with processing results
    """
    from ..database import AsyncSessionLocal
    from ..media.common import normalize_webcam_region
    from ..runtime_settings import load_runtime_settings_cache
    from ..services.task_service import TaskService
    from ..workers.progress import ProgressTracker
    from ..show import ShowReporter

    set_trace_id(f"task-{task_id}")
    logger.info(f"Worker processing task {task_id}")

    # Create progress tracker
    progress = ProgressTracker(ctx["redis"], task_id)
    stage = {"now": ""}  # the step on screen, told to the panel if the video fails

    async with AsyncSessionLocal() as db:
        await load_runtime_settings_cache(db)
        task_service = TaskService(db)

        try:
            # Progress callback
            async def update_progress(
                percent: int, message: str, status: str = "processing"
            ):
                if status == "processing":
                    stage["now"] = message
                await progress.update(percent, message, status)
                logger.info(f"Task {task_id}: {percent}% - {message}")

            async def should_cancel() -> bool:
                cancelled = await ctx["redis"].get(f"task_cancel:{task_id}")
                return bool(cancelled)

            async def clip_ready_callback(
                clip_index: int, total_clips: int, clip_data: dict
            ):
                await progress.clip_ready(clip_index, total_clips, clip_data)

            # Process the video
            result = await task_service.process_task(
                task_id=task_id,
                url=url,
                source_type=source_type,
                user_id=user_id,
                font_family=font_family,
                font_size=font_size,
                font_color=font_color,
                caption_template=caption_template,
                processing_mode=processing_mode,
                output_format=output_format,
                add_subtitles=add_subtitles,
                clip_duration=clip_duration,
                progress_callback=update_progress,
                should_cancel=should_cancel,
                clip_ready_callback=clip_ready_callback,
                show_reporter=ShowReporter(ctx["redis"], task_id),
                cleanup_settings=cleanup_settings,
                webcam_region=normalize_webcam_region(webcam_region),
                hook_intro=hook_intro if isinstance(hook_intro, bool) else None,
            )

            logger.info(f"Task {task_id} completed successfully")
            # Free plan: cuts reserved but not made (a short video) go back.
            from ..desktop import settle_task_free_cuts

            await settle_task_free_cuts(task_id)
            return result

        except TaskRunBusy:
            # A resume request may still own the guard while publishing this job.
            # Retry without rewriting task state or creating a dead-letter entry.
            raise Retry(defer=2)
        except Exception as e:
            logger.error(f"Task {task_id} failed: {e}", exc_info=True)
            try:
                job_try = int(ctx.get("job_try", 1))
                max_tries = int(getattr(WorkerSettings, "max_tries", 3))
                if job_try >= max_tries:
                    payload = {
                        "task_id": task_id,
                        "error": str(e),
                        "tries": job_try,
                    }
                    await ctx["redis"].set(
                        f"dead_letter:{task_id}", json.dumps(payload)
                    )
                    await ctx["redis"].sadd("tasks:dead_letter", task_id)
                    await progress.error("Não deu para terminar este vídeo depois de várias tentativas. Clique em Retomar para tentar de novo.")
            except Exception:
                logger.exception("Failed to persist dead-letter payload")
            # Free plan: a cancelled or failed video keeps only the cuts it saved;
            # the rest of its reservation goes back (all of it when none came out).
            from ..desktop import settle_task_free_cuts
            from ..failures import failure_report

            await settle_task_free_cuts(task_id, error=failure_report(e, stage["now"]))
            # Error will be caught by arq and task status will be updated
            raise


async def regenerate_task_clips(
    ctx: Dict[str, Any], task_id: str, previous_status: str, settings: Dict[str, Any]
) -> Dict[str, Any]:
    """Remake every clip of a finished task with new styling ("apply to all").

    The task is "processing" while it runs; at the end it goes back to the
    status it had. A clip that fails keeps its previous version.
    """
    from ..database import AsyncSessionLocal
    from ..repositories.edit_transaction import TaskCancelled
    from ..runtime_settings import load_runtime_settings_cache
    from ..services.task_service import TaskService
    from ..workers.progress import ProgressTracker

    set_trace_id(f"task-{task_id}")
    progress = ProgressTracker(ctx["redis"], task_id)
    final_status = previous_status if previous_status in ("completed", "error", "cancelled") else "completed"

    async with AsyncSessionLocal() as db:
        await load_runtime_settings_cache(db)
        service = TaskService(db)

        async def report(index: int, total: int) -> None:
            percent = int(100 * index / max(1, total))
            message = f"Refazendo o clipe {index + 1} de {total}…"
            await service.task_repo.update_task_status(
                db, task_id, "processing", progress=percent, progress_message=message,
                expected_statuses=["processing"],
            )
            await progress.update(percent, message)

        async def finish(message: str) -> None:
            await service.task_repo.update_task_status(
                db, task_id, final_status, progress=100, progress_message=message,
                expected_statuses=["processing"],
            )
            await progress.update(100, message, final_status)

        try:
            result = await service.regenerate_all_clips_for_task(
                task_id,
                settings.get("font_family"),
                settings.get("font_size"),
                settings.get("font_color"),
                settings.get("caption_template") or "default",
                cleanup_settings=settings.get("cleanup_settings"),
                recompute_cleanup=settings.get("recompute_cleanup"),
                progress_callback=report,
            )
        except TaskCancelled:
            logger.info("Clip regeneration for task %s stopped: the task was cancelled", task_id)
            return {"task_id": task_id, "cancelled": True}
        except Exception as exc:
            logger.error("Clip regeneration for task %s failed: %s", task_id, exc, exc_info=True)
            await db.rollback()
            await finish(
                "Não deu para refazer os clipes. Eles continuam como estavam; tente aplicar de novo."
            )
            return {"task_id": task_id, "error": str(exc)}

        failed = result["failed"]
        if not failed and settings.get("remove_watermark"):
            # Every cut was remade on a paid plan: nothing carries the mark any more.
            await service.task_repo.remove_source_metadata(
                db, task_id, ["watermark", "free_source", "free_clips"]
            )
        await finish(
            "Clipes refeitos com as novas configurações."
            + (f" {failed} não deu certo e ficou como estava." if failed == 1 else "")
            + (f" {failed} não deram certo e ficaram como estavam." if failed > 1 else "")
        )
        logger.info("Regenerated %s clips of task %s (%s failed)", result["done"], task_id, failed)
        return {"task_id": task_id, **result}


async def purge_live_archives(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: drop finished lives' clip minutes after LIVE_ARCHIVE_DAYS."""
    from ..live.archive import purge_expired_live_archives
    from ..utils.async_helpers import run_in_thread

    return {"removed": await run_in_thread(purge_expired_live_archives)}


async def _social_service(db):
    from ..runtime_settings import load_runtime_settings_cache
    from ..services.social_service import SocialService

    await load_runtime_settings_cache(db)
    return SocialService(db)


async def publish_social_post(ctx: Dict[str, Any], post_id: str) -> Dict[str, Any]:
    """Upload one queued social post to its platform."""
    from ..database import AsyncSessionLocal

    set_trace_id(f"social-{post_id}")
    logger.info("Worker publishing social post %s", post_id)
    async with AsyncSessionLocal() as db:
        service = await _social_service(db)
        try:
            post = await service.publish_post(post_id)
        except Exception as exc:
            # Failures are recorded on the post row; never let arq retry blindly.
            # Cancellation (job timeout, shutdown) propagates; the stale
            # publishing sweep fails that post. Logged without a traceback
            # because provider errors can carry request URLs.
            from ..social.base import redact

            logger.error(
                "Publishing social post %s crashed (%s): %s",
                post_id,
                type(exc).__name__,
                redact(exc),
            )
            return {"post_id": post_id, "status": "error"}
    return {"post_id": post_id, "status": post.get("status")}


async def dispatch_scheduled_social_posts(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: move due scheduled posts onto the publish queue."""
    from ..database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        service = await _social_service(db)
        dispatched = await service.dispatch_scheduled_posts()
        resolved = await service.resolve_pending_posts()
        # Covers workers that crashed or were cancelled mid-upload.
        swept = await service.sweep_stale_publishing()
    return {
        "dispatched": len(dispatched),
        "pending_checked": resolved,
        "stale_failed": len(swept),
    }


async def refresh_social_metrics(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Cron: pull fresh audience metrics for recently published posts."""
    from ..database import AsyncSessionLocal
    from ..repositories.social_repository import SocialRepository

    async with AsyncSessionLocal() as db:
        service = await _social_service(db)
        refreshed = await service.refresh_due_metrics()
        purged = await SocialRepository.purge_expired_oauth_states(db)
    return {"refreshed": refreshed, "purged_oauth_states": purged}


from ..services.editor_service import prepare_editor, export_editor, combine_editor
from ..services.social_service import PUBLISH_JOB_TIMEOUT_SECONDS

async def send_pending_settlements(ctx: Dict[str, Any]) -> int:
    from ..desktop import send_pending_settlements as send

    return await send(ctx)


async def check_live_schedules(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Kortes Desktop "Lives agendadas": cut each saved channel's live as it starts."""
    from ..services.live_schedule import check_live_schedules as check

    return await check(ctx)


# Worker configuration for arq
async def warm_up(ctx):
    """Load the video modules before the first job, so the first editor opens 3-6 s sooner."""
    import importlib
    import threading

    threading.Thread(target=importlib.import_module, args=("src.services.task_service",), daemon=True).start()
    from ..desktop import release_dead_jobs, report_restart

    await release_dead_jobs(ctx["redis"], WorkerSettings.queue_name)
    await report_restart()


class WorkerSettings:
    """Configuration for arq worker."""

    from ..config import Config, env_or_default
    from arq.connections import RedisSettings

    config = Config()

    # Functions to run
    functions = [
        process_video_task,
        # Closing the app mid-way reruns it on the next start (from the first clip).
        regenerate_task_clips,
        prepare_editor,
        export_editor,
        combine_editor,
        # Results are not kept so a finished job's id ("social:{post}:{attempt}")
        # frees up; a dead job's post is failed by the stale-publishing sweep.
        func(publish_social_post, timeout=PUBLISH_JOB_TIMEOUT_SECONDS, keep_result=0),
    ]
    on_startup = warm_up
    queue_name = "supoclip_tasks"
    health_check_interval = 30

    # Redis settings from environment
    redis_settings = RedisSettings(
        host=config.redis_host, port=config.redis_port, password=config.redis_password, database=0
    )

    # Retry settings
    max_tries = 3  # Retry failed jobs up to 3 times
    job_timeout = int(env_or_default("WORKER_JOB_TIMEOUT_SECONDS", "36000"))  # Up to 10 hours for long videos

    # Worker pool settings
    max_jobs = 4  # Process up to 4 jobs simultaneously
    cron_jobs = [
        cron(cleanup_media, minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55}, run_at_startup=True),
        cron(sweep_orphaned_media, hour={0, 6, 12, 18}, minute=15),
        # Daily: drop uploaded sources past SOURCE_VIDEO_RETENTION_DAYS (off by default).
        cron(purge_expired_source_videos, hour=3, minute=30, timeout=1800),
        cron(purge_live_archives, hour=4, minute=10, timeout=1800),
    ]
    if config.desktop:
        # "Lives agendadas": every minute, start cutting the saved channels that went live.
        cron_jobs += [
            cron(check_live_schedules, second=20, timeout=300, run_at_startup=True),
            cron(send_pending_settlements, minute=set(range(0, 60, 5)), second=40, timeout=300, run_at_startup=True),
        ]
    if not config.desktop:  # Kortes Desktop has no social publishing
        cron_jobs += [
            # Every minute: promote due scheduled posts and poll async publishes.
            cron(dispatch_scheduled_social_posts, second=0, timeout=300),
            # Hourly: pull audience metrics back for the performance loop.
            cron(refresh_social_metrics, minute=7, second=0, timeout=1800),
        ]
