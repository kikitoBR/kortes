"""Kortes Desktop: pick up what was running when the program closed.

The app's queue lives only in Redis's memory. When Kortes closes, updates or the PC turns
off, the jobs are gone but their tasks still say "processing". The backend calls this at
startup, before the workers start: videos and lives go back to the queue (finished cuts are
kept) and a restyle that was cut short is closed.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

import redis.asyncio as redis
from sqlalchemy import text

from ..config import get_config
from ..database import AsyncSessionLocal
from ..repositories.task_repository import TaskRepository

logger = logging.getLogger(__name__)

# In Redis's memory: while it is there, Redis did not restart and no job was lost.
QUEUE_ALIVE_KEY = "kortes:queue_alive"
# A task that takes the program down with it is not tried forever.
MAX_RECOVERIES = 3
REGENERATION_PREFIX = "Refazendo o"


async def recover_interrupted_tasks() -> Dict[str, int]:
    config = get_config()
    client = redis.Redis(
        host=config.redis_host, port=config.redis_port, password=config.redis_password, decode_responses=True
    )
    counts = {"requeued": 0, "closed": 0}
    try:
        if not await client.set(QUEUE_ALIVE_KEY, "1", nx=True):
            return counts
        async with AsyncSessionLocal() as db:
            rows = await db.execute(
                text("SELECT id FROM tasks WHERE status IN ('queued', 'processing') ORDER BY created_at")
            )
            for task_id in [row.id for row in rows]:
                try:
                    counts[await _recover(db, client, task_id)] += 1
                except Exception:
                    logger.exception("Could not recover task %s", task_id)
                    await db.rollback()
                    await TaskRepository.update_task_status(
                        db, task_id, "error", progress=0,
                        progress_message="O Kortes foi fechado antes de terminar. Clique em Retomar para continuar.",
                    )
                    counts["closed"] += 1
    finally:
        await client.aclose()
    if any(counts.values()):
        logger.info("Tasks interrupted when Kortes closed: %s", counts)
    return counts


async def _recover(db, client, task_id: str) -> str:
    from ..api.routes.tasks import enqueue_task_again

    task: Dict[str, Any] = await TaskRepository.get_task_by_id(db, task_id) or {}
    metadata = await TaskRepository.load_source_metadata(db, task_id)

    if str(task.get("progress_message") or "").startswith(REGENERATION_PREFIX):
        previous = metadata.get("status_before_remake")
        await TaskRepository.update_task_status(
            db, task_id, previous if previous in ("cancelled", "error") else "completed", progress=100,
            progress_message="O Kortes foi fechado enquanto refazia os clipes. Os que faltaram ficaram "
            "como estavam: aplique de novo para terminar.",
        )
        return "closed"

    recoveries = int(metadata.get("recoveries") or 0) + 1
    source_url = task.get("source_url") or metadata.get("url")
    source_type = task.get("source_type") or metadata.get("source_type")
    if recoveries > MAX_RECOVERIES or not source_url or not source_type:
        await TaskRepository.remove_source_metadata(db, task_id, ["recoveries"])
        await TaskRepository.update_task_status(
            db, task_id, "error", progress=0,
            progress_message="O Kortes foi fechado várias vezes antes de terminar. Clique em Retomar para continuar.",
        )
        from ..desktop import settle_task_free_cuts

        await settle_task_free_cuts(task_id, error="O app foi fechado várias vezes antes de terminar")
        return "closed"

    metadata["recoveries"] = recoveries
    if metadata.get("live_stop_requested"):
        # Stopped before closing: only the cuts already chosen are finished.
        await client.setex(f"live_stop:{task_id}", 86400, "1")
    await enqueue_task_again(
        db, {**task, "source_url": source_url, "source_type": source_type}, metadata,
        "Voltando para a live..." if source_type == "live" else "Continuando de onde parou...",
    )
    return "requeued"
