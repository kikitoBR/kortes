"""Kortes Desktop "Lives agendadas": the channels watched for their next live (``live_schedules``)."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "s.id, s.user_id, s.url, s.title, s.options, s.active, s.hours_from, s.hours_to, s.state, "
    "s.last_error, s.last_stream_id, s.last_task_id, s.last_started_at, s.checked_at, "
    "s.next_check_at, s.created_at, t.status AS task_status"
)
_FROM = "FROM live_schedules s LEFT JOIN tasks t ON t.id = s.last_task_id"


def _row(row: Any) -> Dict[str, Any]:
    item = dict(row._mapping)
    if isinstance(item.get("options"), str):
        try:
            item["options"] = json.loads(item["options"])
        except ValueError:
            item["options"] = {}
    return item


class LiveScheduleRepository:
    @staticmethod
    async def list_for_user(db: AsyncSession, user_id: str) -> List[Dict[str, Any]]:
        result = await db.execute(
            text(f"SELECT {_COLUMNS} {_FROM} WHERE s.user_id = :user_id ORDER BY s.created_at"),
            {"user_id": user_id},
        )
        return [_row(row) for row in result]

    @staticmethod
    async def get(db: AsyncSession, schedule_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        query = f"SELECT {_COLUMNS} {_FROM} WHERE s.id = :id"
        params: Dict[str, Any] = {"id": schedule_id}
        if user_id is not None:
            query += " AND s.user_id = :user_id"
            params["user_id"] = user_id
        row = (await db.execute(text(query), params)).first()
        return _row(row) if row else None

    @staticmethod
    async def upsert(
        db: AsyncSession, user_id: str, url: str, title: str, options: Dict[str, Any],
        hours_from: Optional[int], hours_to: Optional[int],
    ) -> str:
        """Save a channel (the same channel again replaces its options and turns it back on)."""
        result = await db.execute(
            text(
                """
                INSERT INTO live_schedules (id, user_id, url, title, options, hours_from, hours_to)
                VALUES (:id, :user_id, :url, :title, CAST(:options AS JSONB), :hours_from, :hours_to)
                ON CONFLICT (user_id, url) DO UPDATE SET
                    title = EXCLUDED.title, options = EXCLUDED.options, hours_from = EXCLUDED.hours_from,
                    hours_to = EXCLUDED.hours_to, active = TRUE, last_error = NULL,
                    next_check_at = NULL, updated_at = NOW()
                RETURNING id
                """
            ),
            {
                "id": str(uuid4()), "user_id": user_id, "url": url, "title": title[:300],
                "options": json.dumps(options), "hours_from": hours_from, "hours_to": hours_to,
            },
        )
        schedule_id = result.scalar_one()
        await db.commit()
        return schedule_id

    @staticmethod
    async def update_settings(
        db: AsyncSession, schedule_id: str, user_id: str, values: Dict[str, Any]
    ) -> bool:
        allowed = {key: values[key] for key in ("active", "hours_from", "hours_to", "title") if key in values}
        if not allowed:
            return True
        assignments = ", ".join(f"{key} = :{key}" for key in allowed)
        result = await db.execute(
            text(
                f"UPDATE live_schedules SET {assignments}, last_error = NULL, next_check_at = NULL, "
                "updated_at = NOW() WHERE id = :id AND user_id = :user_id"
            ),
            {**allowed, "id": schedule_id, "user_id": user_id},
        )
        await db.commit()
        return bool(result.rowcount)

    @staticmethod
    async def delete(db: AsyncSession, schedule_id: str, user_id: str) -> bool:
        result = await db.execute(
            text("DELETE FROM live_schedules WHERE id = :id AND user_id = :user_id"),
            {"id": schedule_id, "user_id": user_id},
        )
        await db.commit()
        return bool(result.rowcount)

    @staticmethod
    async def active(db: AsyncSession) -> List[Dict[str, Any]]:
        result = await db.execute(text(f"SELECT {_COLUMNS} {_FROM} WHERE s.active"))
        return [_row(row) for row in result]

    @staticmethod
    async def due(db: AsyncSession) -> List[Dict[str, Any]]:
        """Active channels whose next check has come."""
        result = await db.execute(
            text(
                f"SELECT {_COLUMNS} {_FROM} WHERE s.active "
                "AND (s.next_check_at IS NULL OR s.next_check_at <= NOW()) ORDER BY s.checked_at NULLS FIRST"
            )
        )
        return [_row(row) for row in result]

    @staticmethod
    async def record_check(
        db: AsyncSession, schedule_id: str, *, state: str, error: Optional[str] = None,
        next_check_seconds: int = 0, stream_id: Optional[str] = None, task_id: Optional[str] = None,
    ) -> None:
        await db.execute(
            text(
                """
                UPDATE live_schedules SET
                    state = :state,
                    last_error = :error,
                    checked_at = NOW(),
                    next_check_at = NOW() + CAST(:wait AS INTEGER) * INTERVAL '1 second',
                    last_stream_id = COALESCE(CAST(:stream_id AS TEXT), last_stream_id),
                    last_task_id = COALESCE(CAST(:task_id AS VARCHAR), last_task_id),
                    last_started_at = CASE WHEN CAST(:task_id AS VARCHAR) IS NULL THEN last_started_at ELSE NOW() END,
                    updated_at = NOW()
                WHERE id = :id
                """
            ),
            {
                "id": schedule_id, "state": state, "error": error, "wait": max(0, int(next_check_seconds)),
                "stream_id": stream_id, "task_id": task_id,
            },
        )
        await db.commit()
