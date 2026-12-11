"""Likes, matches, blocks and reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import and_, delete, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.limiter import RateLimiter
from app.db.models import Block, Match, Report, Swipe, User
from app.services.discovery import can_interact
from app.services.premium import Limits
from app.services.usage import try_spend

SwipeStatus = Literal["invalid", "limit", "hourly", "already", "ok", "matched"]


@dataclass
class SwipeResult:
    status: SwipeStatus
    match: Match | None = None


async def _lock_pair(session: AsyncSession, a: int, b: int) -> None:
    """On PostgreSQL, make two people liking each other at the same instant take turns,
    so exactly one of them sees the other's like and creates the match."""
    if session.get_bind().dialect.name != "postgresql":
        return
    key = ((min(a, b) << 32) ^ max(a, b)) & 0x7FFFFFFFFFFFFFFF
    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})


async def do_swipe(
    session: AsyncSession,
    viewer: User,
    viewer_age: int,
    target_id: int,
    kind: Literal["like", "super", "skip"],
    game_id: int | None,
    limits: Limits,
    limiter: RateLimiter,
    settings: Settings,
    year: int,
) -> SwipeResult:
    if not await can_interact(session, viewer.id, viewer_age, target_id, year):
        return SwipeResult("invalid")
    await _lock_pair(session, viewer.id, target_id)
    now = datetime.now(UTC)
    existing = await session.scalar(
        select(Swipe).where(Swipe.from_user_id == viewer.id, Swipe.to_user_id == target_id)
    )

    if kind == "skip":  # unlimited
        if existing is None:
            session.add(Swipe(from_user_id=viewer.id, to_user_id=target_id, kind="skip", game_id=game_id))
        elif existing.kind == "skip":
            existing.created_at = now
        await session.flush()
        return SwipeResult("ok")

    if existing is not None and existing.kind in ("like", "super"):
        return SwipeResult("already")
    if not await limiter.hit(f"like:{viewer.id}", settings.likes_per_hour, 3600):
        return SwipeResult("hourly")
    limit = limits.likes if kind == "like" else limits.super_likes
    if not await try_spend(session, viewer.id, "likes" if kind == "like" else "super_likes", limit):
        return SwipeResult("limit")

    if existing is not None:  # an old skip becomes a like
        existing.kind, existing.created_at, existing.game_id = kind, now, game_id
    else:
        session.add(Swipe(from_user_id=viewer.id, to_user_id=target_id, kind=kind, game_id=game_id))
    await session.flush()

    reverse = await session.scalar(
        select(Swipe.id).where(
            Swipe.from_user_id == target_id, Swipe.to_user_id == viewer.id, Swipe.kind.in_(("like", "super"))
        )
    )
    if reverse is None:
        return SwipeResult("ok")
    a, b = sorted((viewer.id, target_id))
    match = await session.scalar(select(Match).where(Match.user_a_id == a, Match.user_b_id == b))
    if match is None:
        match = Match(user_a_id=a, user_b_id=b)
        session.add(match)
        await session.flush()
    return SwipeResult("matched", match)


# ── Matches ──────────────────────────────────────────────────────────────────
async def list_matches(session: AsyncSession, viewer_id: int, page: int, size: int) -> tuple[list[int], int]:
    """(other user ids for this page, total). Newest first; banned or deleted people are left out."""
    other = (
        select(
            Match.id,
            Match.created_at,
            ((Match.user_a_id + Match.user_b_id) - viewer_id).label("other_id"),
        )
        .where(or_(Match.user_a_id == viewer_id, Match.user_b_id == viewer_id), Match.unmatched_at.is_(None))
        .subquery()
    )
    stmt = (
        select(other.c.other_id)
        .join(User, User.id == other.c.other_id)
        .where(User.is_banned.is_(False), User.deleted_at.is_(None), User.is_registered.is_(True))
        .order_by(other.c.created_at.desc(), other.c.id.desc())
    )
    ids = list((await session.scalars(stmt)).all())
    return ids[page * size : (page + 1) * size], len(ids)


async def active_match(session: AsyncSession, a: int, b: int) -> Match | None:
    lo, hi = sorted((a, b))
    return await session.scalar(
        select(Match).where(Match.user_a_id == lo, Match.user_b_id == hi, Match.unmatched_at.is_(None))
    )


async def unmatch(session: AsyncSession, viewer_id: int, other_id: int) -> bool:
    match = await active_match(session, viewer_id, other_id)
    if match is None:
        return False
    match.unmatched_at, match.unmatched_by = datetime.now(UTC), viewer_id
    await session.flush()
    return True


# ── Block and report ─────────────────────────────────────────────────────────
async def block_user(session: AsyncSession, viewer_id: int, target_id: int) -> None:
    """Block someone: removes any match and every like between you, in both directions."""
    if viewer_id == target_id:
        return
    if await session.scalar(select(Block.id).where(Block.blocker_id == viewer_id, Block.blocked_id == target_id)) is None:
        session.add(Block(blocker_id=viewer_id, blocked_id=target_id))
    pair = or_(
        and_(Swipe.from_user_id == viewer_id, Swipe.to_user_id == target_id),
        and_(Swipe.from_user_id == target_id, Swipe.to_user_id == viewer_id),
    )
    await session.execute(delete(Swipe).where(pair))
    lo, hi = sorted((viewer_id, target_id))
    await session.execute(delete(Match).where(Match.user_a_id == lo, Match.user_b_id == hi))
    await session.flush()


async def create_report(
    session: AsyncSession, reporter_id: int, reported_id: int, reason: str, details: str
) -> Literal["ok", "duplicate"]:
    if reporter_id == reported_id:
        return "duplicate"
    open_report = await session.scalar(
        select(Report.id).where(
            Report.reporter_id == reporter_id, Report.reported_id == reported_id, Report.status == "open"
        )
    )
    if open_report is not None:
        return "duplicate"
    session.add(Report(reporter_id=reporter_id, reported_id=reported_id, reason=reason, details=details))
    try:
        await session.flush()
    except IntegrityError:  # the same report arrived at the same moment
        await session.rollback()
        return "duplicate"
    return "ok"
