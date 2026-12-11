"""Broadcasts: one message to many users, sent slowly enough to respect Telegram's limits.

A broadcast runs as a background task. It reads recipients in id order, a batch at a
time, so a large audience never sits in memory. Progress is written to the database.
A broadcast that was running when the bot stopped is marked failed on the next start
(it is never resumed, so nobody receives it twice).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Broadcast, User
from app.services.admin import log_action

log = logging.getLogger(__name__)

AUDIENCES = ("all", "premium", "free")
MAX_TEXT = 3500
BATCH = 100
SEND_PER_SECOND = 20  # Telegram allows about 30 a second to different users

_tasks: set[asyncio.Task] = set()


def _audience_filter(audience: str, now: datetime) -> list:
    conditions = [User.is_registered.is_(True), User.is_banned.is_(False), User.deleted_at.is_(None)]
    if audience == "premium":
        conditions.append(User.premium_until > now)
    elif audience == "free":
        conditions.append((User.premium_until.is_(None)) | (User.premium_until <= now))
    return conditions


async def count_audience(session: AsyncSession, audience: str) -> int:
    if audience not in AUDIENCES:
        return 0
    stmt = select(func.count()).select_from(User).where(*_audience_filter(audience, datetime.now(UTC)))
    return int(await session.scalar(stmt) or 0)


async def create_broadcast(session: AsyncSession, admin_tg_id: int, text: str, audience: str) -> Broadcast | None:
    if audience not in AUDIENCES or not text.strip() or len(text) > MAX_TEXT:
        return None
    busy = await session.scalar(select(Broadcast.id).where(Broadcast.status.in_(("pending", "sending"))).limit(1))
    if busy:
        return None  # one at a time: two at once would break Telegram's rate limit
    broadcast = Broadcast(
        admin_tg_id=admin_tg_id, text=text, status="pending", total=await count_audience(session, audience)
    )
    session.add(broadcast)
    await session.flush()
    await log_action(
        session, admin_tg_id, "broadcast", "broadcast", broadcast.id, audience=audience, total=broadcast.total
    )
    return broadcast


async def recent_broadcasts(session: AsyncSession, limit: int = 5) -> list[Broadcast]:
    return list((await session.scalars(select(Broadcast).order_by(Broadcast.id.desc()).limit(limit))).all())


async def cancel_broadcast(session: AsyncSession, admin_tg_id: int, broadcast_id: int) -> bool:
    row = await session.get(Broadcast, broadcast_id)
    if row is None or row.status not in ("pending", "sending"):
        return False
    row.status = "failed"
    row.finished_at = datetime.now(UTC)
    await log_action(session, admin_tg_id, "broadcast_cancel", "broadcast", broadcast_id)
    return True


async def mark_interrupted(sessions: async_sessionmaker[AsyncSession]) -> int:
    """At startup: anything still pending or sending was cut off by a restart."""
    async with sessions() as session:
        result = await session.execute(
            update(Broadcast)
            .where(Broadcast.status.in_(("pending", "sending")))
            .values(status="failed", finished_at=datetime.now(UTC))
        )
        await session.commit()
        return int(result.rowcount or 0)


async def run_broadcast(
    bot: Bot,
    sessions: async_sessionmaker[AsyncSession],
    broadcast_id: int,
    audience: str,
    *,
    per_second: int | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    async with sessions() as session:
        row = await session.get(Broadcast, broadcast_id)
        if row is None or row.status != "pending":
            return
        text = row.text
        row.status = "sending"
        await session.commit()

    sent = failed = 0
    last_id = 0
    delay = 1 / (per_second or SEND_PER_SECOND)
    cancelled = False
    while not cancelled:
        async with sessions() as session:
            recipients = (
                await session.execute(
                    select(User.id, User.tg_id)
                    .where(User.id > last_id, *_audience_filter(audience, datetime.now(UTC)))
                    .order_by(User.id)
                    .limit(BATCH)
                )
            ).all()
        if not recipients:
            break
        for user_id, tg_id in recipients:
            last_id = user_id
            if await _send(bot, tg_id, text, sleep):
                sent += 1
            else:
                failed += 1
            await sleep(delay)
        async with sessions() as session:
            row = await session.get(Broadcast, broadcast_id)
            cancelled = row is None or row.status != "sending"  # an admin pressed Cancel
            if row is not None:
                row.sent, row.failed = sent, failed
            await session.commit()

    async with sessions() as session:
        row = await session.get(Broadcast, broadcast_id)
        if row is not None:
            row.sent, row.failed = sent, failed
            if not cancelled:
                row.status = "done"
            row.finished_at = row.finished_at or datetime.now(UTC)
            await session.commit()


async def _send(bot: Bot, tg_id: int, text: str, sleep: Callable[[float], Awaitable[None]]) -> bool:
    for attempt in range(2):
        try:
            await bot.send_message(tg_id, text, parse_mode=None)
            return True
        except TelegramRetryAfter as exc:
            if attempt:
                return False
            await sleep(exc.retry_after)
        except TelegramAPIError:  # blocked the bot, deleted the chat, ...
            return False
    return False


def start_broadcast(bot: Bot, sessions: async_sessionmaker[AsyncSession], broadcast_id: int, audience: str) -> asyncio.Task:
    """Run in the background. Call only after the Broadcast row is committed."""

    async def guarded() -> None:
        try:
            await run_broadcast(bot, sessions, broadcast_id, audience)
        except Exception:
            log.exception("broadcast %s crashed", broadcast_id)
            async with sessions() as session:
                await session.execute(
                    update(Broadcast)
                    .where(Broadcast.id == broadcast_id, Broadcast.status.in_(("pending", "sending")))
                    .values(status="failed", finished_at=datetime.now(UTC))
                )
                await session.commit()

    task = asyncio.create_task(guarded())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def wait_for_broadcasts() -> None:
    """For shutdown and tests: wait until running broadcasts are finished."""
    if _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
