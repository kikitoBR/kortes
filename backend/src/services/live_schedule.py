"""Kortes Desktop "Lives agendadas": start cutting a channel's live as soon as it goes on air.

The worker's cron (`check_live_schedules`, every minute) asks yt-dlp whether each saved
channel is live. When one is, the live task is created exactly as if the link had been
pasted in the home form, with the options saved with the channel. Each broadcast is cut
once: a live stopped by hand is not started again while it is still on air, but one whose
task failed is resumed until it works.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Optional

from fastapi import HTTPException

from ..repositories.live_schedule_repository import LiveScheduleRepository

logger = logging.getLogger(__name__)

CHECK_SECONDS = 60
# Retry later after a refusal: no free cuts left (30 min), anything else (5 min).
NO_CUTS_RETRY_SECONDS = 30 * 60
ERROR_RETRY_SECONDS = 5 * 60
# Lives with no stream id: a task started this recently is the same broadcast.
SAME_LIVE_SECONDS = 6 * 60 * 60
CONCURRENT_CHECKS = 3
# A failed live still on air is tried again after this.
FAILED_RETRY_SECONDS = 2 * 60
ACTIVE_TASK = {"queued", "processing"}


def within_hours(hours_from: Optional[int], hours_to: Optional[int], hour: int) -> bool:
    """Whether ``hour`` is inside the watch window (18→2 crosses midnight; none = all day)."""
    if hours_from is None or hours_to is None or hours_from == hours_to:
        return True
    if hours_from < hours_to:
        return hours_from <= hour < hours_to
    return hour >= hours_from or hour < hours_to


def _detail_message(exc: HTTPException) -> tuple[str, Optional[str]]:
    detail = exc.detail
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("detail") or "Erro"), detail.get("code")
    return str(detail or "Erro"), None


async def _default_probe(url: str):
    from ..api.routes.tasks import _detect_live_stream

    return await _detect_live_stream(url, requested=True, quiet=True)


async def _default_create(user_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    from ..api.routes.tasks import create_task_for_user
    from ..database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        return await create_task_for_user(db, user_id, data)


async def _default_resume(task_id: str) -> Dict[str, Any]:
    from ..api.routes.tasks import resume_task_by_id
    from ..database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        return await resume_task_by_id(db, task_id)


async def _default_record(schedule_id: str, **values: Any) -> None:
    from ..database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await LiveScheduleRepository.record_check(db, schedule_id, **values)


async def check_schedule(
    schedule: Dict[str, Any],
    *,
    now: Optional[datetime] = None,
    probe: Callable[[str], Awaitable[Any]] = _default_probe,
    create: Callable[[str, Dict[str, Any]], Awaitable[Dict[str, Any]]] = _default_create,
    record: Callable[..., Awaitable[None]] = _default_record,
    resume: Callable[[str], Awaitable[Dict[str, Any]]] = _default_resume,
) -> str:
    """Check one channel and start its live task when it is on air; returns the new state."""
    now = now or datetime.now().astimezone()
    schedule_id = schedule["id"]

    async def done(state: str, wait: int = CHECK_SECONDS, **values: Any) -> str:
        await record(schedule_id, state=state, next_check_seconds=wait, **values)
        return state

    if not within_hours(schedule.get("hours_from"), schedule.get("hours_to"), now.hour):
        return await done("offhours")
    if schedule.get("task_status") in ACTIVE_TASK:
        return await done("live")

    stream = await probe(schedule["url"])
    if not stream:
        return await done("waiting")

    stream_id = getattr(stream, "stream_id", None)
    same_live = False
    if stream_id:
        same_live = stream_id == schedule.get("last_stream_id")
    else:
        started = schedule.get("last_started_at")
        if started is not None:
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            same_live = (now - started).total_seconds() < SAME_LIVE_SECONDS
    if same_live and not (schedule.get("task_status") == "error" and schedule.get("last_task_id")):
        return await done("cut")  # this broadcast was already cut (or stopped by hand)

    data = {
        **(schedule.get("options") or {}),
        "source": {"url": schedule["url"], "title": None},
        "live": True,
    }
    try:
        if same_live:
            # It failed (the stream was not ready yet, a drop): the same task goes on.
            await resume(schedule["last_task_id"])
            logger.info("Scheduled live %s: task %s failed and was resumed", schedule["url"], schedule["last_task_id"])
            return await done("live", FAILED_RETRY_SECONDS)
        result = await create(schedule["user_id"], data)
    except HTTPException as exc:
        message, code = _detail_message(exc)
        if exc.status_code == 422 and code == "LIVE_NOT_ON_AIR":
            return await done("waiting")  # it went off air between the two looks
        wait = NO_CUTS_RETRY_SECONDS if exc.status_code == 402 else (
            CHECK_SECONDS if exc.status_code == 429 else ERROR_RETRY_SECONDS
        )
        logger.warning("Scheduled live %s could not start (%s): %s", schedule["url"], exc.status_code, message)
        return await done("error", wait, error=message[:500])
    except Exception as exc:
        logger.exception("Scheduled live %s could not start", schedule["url"])
        return await done("error", ERROR_RETRY_SECONDS, error=f"Erro ao iniciar: {type(exc).__name__}")

    logger.info("Scheduled live %s started as task %s", schedule["url"], result.get("task_id"))
    return await done("live", stream_id=stream_id or None, task_id=result.get("task_id"))


async def check_live_schedules(ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Cron: check every channel whose turn has come (a few at a time)."""
    from ..database import AsyncSessionLocal

    from ..runtime_settings import load_runtime_settings_cache

    async with AsyncSessionLocal() as db:
        schedules = await LiveScheduleRepository.due(db)
        if schedules:
            # The worker process only knows the saved account (session, license) once it
            # reads app_settings: without this every start failed as "signed out".
            await load_runtime_settings_cache(db)
    if not schedules:
        return {"checked": 0}
    gate = asyncio.Semaphore(CONCURRENT_CHECKS)
    states: Dict[str, int] = {}

    async def run(schedule: Dict[str, Any]) -> None:
        async with gate:
            try:
                state = await check_schedule(schedule)
            except Exception:
                logger.exception("Checking scheduled live %s failed", schedule.get("url"))
                state = "failed"
            states[state] = states.get(state, 0) + 1

    await asyncio.gather(*(run(schedule) for schedule in schedules))
    return {"checked": len(schedules), **states}
