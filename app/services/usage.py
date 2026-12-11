"""Daily like and super-like counters, safe under concurrent taps."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DailyUsage

Kind = Literal["likes", "super_likes"]


def today_utc() -> date:
    return datetime.now(UTC).date()


async def _ensure_row(session: AsyncSession, user_id: int, day: date) -> None:
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(DailyUsage)
        .values(user_id=user_id, day=day, likes=0, super_likes=0)
        .on_conflict_do_nothing(index_elements=["user_id", "day"])
    )
    await session.execute(stmt)


async def used_today(session: AsyncSession, user_id: int, kind: Kind, day: date | None = None) -> int:
    day = day or today_utc()
    column = getattr(DailyUsage, kind)
    value = await session.scalar(select(column).where(DailyUsage.user_id == user_id, DailyUsage.day == day))
    return value or 0


async def try_spend(
    session: AsyncSession, user_id: int, kind: Kind, limit: int | None, day: date | None = None
) -> bool:
    """Use one like or super like. False if today's limit is already reached.

    The check and the increment are one UPDATE, so two quick taps cannot both
    get the last like. `limit=None` means unlimited (premium likes).
    """
    if limit is None:
        return True
    day = day or today_utc()
    await _ensure_row(session, user_id, day)
    column = getattr(DailyUsage, kind)
    result = await session.execute(
        update(DailyUsage)
        .where(DailyUsage.user_id == user_id, DailyUsage.day == day, column < limit)
        .values({kind: column + 1})
    )
    return result.rowcount == 1
