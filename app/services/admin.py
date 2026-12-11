"""Admin actions on users, reports and payments. Every change is written to the audit log."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.age_policy import ADULT_AGE, MIN_AGE, birth_year_from_age
from app.db.models import (
    AdminAction,
    Game,
    Match,
    Payment,
    Profile,
    Rank,
    Report,
    Swipe,
    User,
    UserGame,
)
from app.services.premium import add_months, extend_premium, is_premium

BAN_REASON_MAX = 300


async def log_action(
    session: AsyncSession,
    admin_tg_id: int,
    action: str,
    target_type: str | None = None,
    target_id: int | None = None,
    **details: Any,
) -> None:
    session.add(
        AdminAction(
            admin_tg_id=admin_tg_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details or None,
        )
    )
    await session.flush()


async def recent_actions(session: AsyncSession, limit: int = 15) -> list[AdminAction]:
    stmt = select(AdminAction).order_by(AdminAction.id.desc()).limit(limit)
    return list((await session.scalars(stmt)).all())


# ── Statistics ───────────────────────────────────────────────────────────────
@dataclass
class Stats:
    users: int
    registered: int
    new_24h: int
    new_7d: int
    active_24h: int
    active_7d: int
    banned: int
    premium: int
    matches: int
    likes_24h: int
    super_likes_24h: int
    open_reports: int
    payments: int
    stars: int
    refunded: int
    players_by_game: list[tuple[str, int]]
    top_countries: list[tuple[str, int]]


async def _count(session: AsyncSession, *conditions: Any, model: Any = User) -> int:
    stmt = select(func.count()).select_from(model)
    if conditions:
        stmt = stmt.where(*conditions)
    return int(await session.scalar(stmt) or 0)


async def get_stats(session: AsyncSession, now: datetime | None = None) -> Stats:
    now = now or datetime.now(UTC)
    day, week = now - timedelta(days=1), now - timedelta(days=7)
    live = and_(User.is_registered.is_(True), User.is_banned.is_(False), User.deleted_at.is_(None))

    games = (
        await session.execute(
            select(Game.name, func.count(UserGame.id))
            .join(UserGame, UserGame.game_id == Game.id, isouter=True)
            .group_by(Game.id, Game.name)
            .order_by(func.count(UserGame.id).desc(), Game.name)
        )
    ).all()
    countries = (
        await session.execute(
            select(Profile.country_code, func.count())
            .group_by(Profile.country_code)
            .order_by(func.count().desc(), Profile.country_code)
            .limit(5)
        )
    ).all()
    paid = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(Payment.stars), 0)).where(Payment.status == "paid")
        )
    ).one()

    return Stats(
        users=await _count(session),
        registered=await _count(session, live),
        new_24h=await _count(session, User.created_at >= day),
        new_7d=await _count(session, User.created_at >= week),
        active_24h=await _count(session, User.last_active_at >= day),
        active_7d=await _count(session, User.last_active_at >= week),
        banned=await _count(session, User.is_banned.is_(True)),
        premium=await _count(session, User.premium_until > now),
        matches=await _count(session, Match.unmatched_at.is_(None), model=Match),
        likes_24h=await _count(session, Swipe.kind.in_(("like", "super")), Swipe.created_at >= day, model=Swipe),
        super_likes_24h=await _count(session, Swipe.kind == "super", Swipe.created_at >= day, model=Swipe),
        open_reports=await _count(session, Report.status == "open", model=Report),
        payments=int(paid[0]),
        stars=int(paid[1]),
        refunded=await _count(session, Payment.status == "refunded", model=Payment),
        players_by_game=[(n, int(c)) for n, c in games],
        top_countries=[(c, int(n)) for c, n in countries],
    )


# ── Finding a user ───────────────────────────────────────────────────────────
async def find_user(session: AsyncSession, query: str) -> User | None:
    """Look up by @username, Telegram ID, or internal id as `#12`."""
    query = query.strip()
    if not query or len(query) > 64:
        return None
    if query.startswith("#") and query[1:].isdecimal():
        return await session.get(User, int(query[1:]))
    if query.lstrip("@").replace("_", "").isalnum() and not query.isdecimal():
        name = query.lstrip("@").lower()
        return await session.scalar(select(User).where(func.lower(User.tg_username) == name).limit(1))
    if query.isdecimal() and len(query) <= 15:
        return await session.scalar(select(User).where(User.tg_id == int(query)))
    return None


@dataclass
class UserSummary:
    user: User
    profile: Profile | None
    age: int | None
    games: list[tuple[str, str, str | None]]  # (game name, player id, rank)
    matches: int
    reports_against: int
    reports_made: int
    payments: int


async def user_summary(session: AsyncSession, user_id: int, year: int | None = None) -> UserSummary | None:
    user = await session.get(User, user_id)
    if user is None:
        return None
    year = year or datetime.now(UTC).year
    profile = await session.get(Profile, user_id)
    rows = (
        await session.execute(
            select(Game.name, UserGame.player_id, Rank.name)
            .join(UserGame, UserGame.game_id == Game.id)
            .join(Rank, Rank.id == UserGame.rank_id, isouter=True)
            .where(UserGame.user_id == user_id)
            .order_by(UserGame.is_primary.desc(), Game.name)
        )
    ).all()
    return UserSummary(
        user=user,
        profile=profile,
        age=year - profile.birth_year if profile else None,
        games=[(g, p, r) for g, p, r in rows],
        matches=await _count(
            session,
            Match.unmatched_at.is_(None),
            or_(Match.user_a_id == user_id, Match.user_b_id == user_id),
            model=Match,
        ),
        reports_against=await _count(session, Report.reported_id == user_id, model=Report),
        reports_made=await _count(session, Report.reporter_id == user_id, model=Report),
        payments=await _count(session, Payment.user_id == user_id, model=Payment),
    )


# ── Ban / unban ──────────────────────────────────────────────────────────────
async def ban_user(
    session: AsyncSession, admin_tg_id: int, user_id: int, reason: str, protected: frozenset[int]
) -> str:
    """Returns "ok", "missing", "protected" (an admin) or "already"."""
    user = await session.get(User, user_id)
    if user is None:
        return "missing"
    if user.tg_id in protected:
        return "protected"
    if user.is_banned:
        return "already"
    user.is_banned = True
    user.ban_reason = reason[:BAN_REASON_MAX]
    user.banned_at = datetime.now(UTC)
    # Banned players disappear everywhere; their open reports against others stay valid.
    await session.execute(delete(Swipe).where(Swipe.from_user_id == user_id))
    await log_action(session, admin_tg_id, "ban", "user", user_id, reason=reason[:BAN_REASON_MAX])
    return "ok"


async def unban_user(session: AsyncSession, admin_tg_id: int, user_id: int) -> str:
    user = await session.get(User, user_id)
    if user is None:
        return "missing"
    if not user.is_banned:
        return "not_banned"
    user.is_banned = False
    user.ban_reason = None
    user.banned_at = None
    await log_action(session, admin_tg_id, "unban", "user", user_id)
    return "ok"


# ── Age correction ───────────────────────────────────────────────────────────
async def correct_age(
    session: AsyncSession, admin_tg_id: int, user_id: int, new_age: int, year: int | None = None
) -> str:
    """Set a user's age. Returns "ok", "missing" or "invalid".

    If it moves the user across the 18 line, every like and match with people on the other
    side is removed, because minors and adults must never be connected.
    """
    year = year or datetime.now(UTC).year
    if not MIN_AGE <= new_age <= 99:
        return "invalid"
    profile = await session.get(Profile, user_id)
    if profile is None:
        return "missing"
    old_age = year - profile.birth_year
    profile.birth_year = birth_year_from_age(new_age, year)
    removed = 0
    if (old_age < ADULT_AGE) != (new_age < ADULT_AGE):
        removed = await purge_cross_group_links(session, user_id, year)
    await log_action(
        session, admin_tg_id, "correct_age", "user", user_id, old=old_age, new=new_age, links_removed=removed
    )
    return "ok"


async def purge_cross_group_links(session: AsyncSession, user_id: int, year: int) -> int:
    """Delete likes, skips and matches between this user and anyone on the other side of 18."""
    profile = await session.get(Profile, user_id)
    adult_cutoff = year - ADULT_AGE  # birth_year <= cutoff means 18 or older
    me_adult = profile.birth_year <= adult_cutoff
    others = select(Profile.user_id).where(
        Profile.birth_year > adult_cutoff if me_adult else Profile.birth_year <= adult_cutoff
    )
    swipes = await session.execute(
        delete(Swipe).where(
            or_(
                and_(Swipe.from_user_id == user_id, Swipe.to_user_id.in_(others)),
                and_(Swipe.to_user_id == user_id, Swipe.from_user_id.in_(others)),
            )
        )
    )
    matches = await session.execute(
        delete(Match).where(
            or_(
                and_(Match.user_a_id == user_id, Match.user_b_id.in_(others)),
                and_(Match.user_b_id == user_id, Match.user_a_id.in_(others)),
            )
        )
    )
    return int((swipes.rowcount or 0) + (matches.rowcount or 0))


# ── Premium by hand ──────────────────────────────────────────────────────────
async def grant_premium(session: AsyncSession, admin_tg_id: int, user_id: int, months: int) -> datetime | None:
    user = await session.get(User, user_id)
    if user is None or not 1 <= months <= 24:
        return None
    user.premium_until = extend_premium(user.premium_until, months)
    await log_action(session, admin_tg_id, "grant_premium", "user", user_id, months=months)
    return user.premium_until


async def revoke_premium(session: AsyncSession, admin_tg_id: int, user_id: int) -> bool:
    user = await session.get(User, user_id)
    if user is None or not is_premium(user.premium_until):
        return False
    user.premium_until = None
    await log_action(session, admin_tg_id, "revoke_premium", "user", user_id)
    return True


# ── Payments and refunds ─────────────────────────────────────────────────────
async def user_payments(session: AsyncSession, user_id: int, limit: int = 8) -> list[Payment]:
    stmt = select(Payment).where(Payment.user_id == user_id).order_by(Payment.id.desc()).limit(limit)
    return list((await session.scalars(stmt)).all())


async def mark_refunded(session: AsyncSession, admin_tg_id: int, payment_id: int) -> str:
    """After Telegram has refunded the Stars: record it and take back the premium time."""
    payment = await session.get(Payment, payment_id)
    if payment is None:
        return "missing"
    if payment.status == "refunded":
        return "already"
    payment.status = "refunded"
    user = await session.get(User, payment.user_id)
    if user is not None and user.premium_until is not None:
        until = user.premium_until
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        reduced = add_months(until, -payment.months)
        user.premium_until = reduced if reduced > datetime.now(UTC) else None
    await log_action(
        session, admin_tg_id, "refund", "payment", payment_id, stars=payment.stars, months=payment.months
    )
    return "ok"


# ── Reports ──────────────────────────────────────────────────────────────────
async def next_open_report(session: AsyncSession, after_id: int = 0) -> Report | None:
    """The next open report after `after_id`, wrapping to the oldest one."""
    base = select(Report).where(Report.status == "open").order_by(Report.id)
    report = await session.scalar(base.where(Report.id > after_id).limit(1))
    return report or await session.scalar(base.limit(1))


async def open_report_count(session: AsyncSession) -> int:
    return await _count(session, Report.status == "open", model=Report)


async def resolve_reports(
    session: AsyncSession, admin_tg_id: int, report_id: int, status: str, note: str | None = None
) -> int:
    """Close this report and, when it was actioned, every other open report about the same person."""
    report = await session.get(Report, report_id)
    if report is None or report.status != "open":
        return 0
    stmt = select(Report).where(Report.status == "open")
    stmt = stmt.where(Report.reported_id == report.reported_id) if status == "actioned" else stmt.where(Report.id == report_id)
    rows = (await session.scalars(stmt)).all()
    now = datetime.now(UTC)
    for row in rows:
        row.status = status
        row.reviewed_by_tg_id = admin_tg_id
        row.reviewed_at = now
        row.resolution_note = (note or "")[:300] or None
    await log_action(
        session, admin_tg_id, f"report_{status}", "report", report_id, closed=len(rows), note=note
    )
    return len(rows)
