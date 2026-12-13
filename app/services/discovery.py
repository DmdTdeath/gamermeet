"""Who a player gets to see: the candidate query, with the safety rules built in.

Every query here applies, whatever the source or filters:
- not yourself, and only registered, visible, not banned, not deleted users with a @username
- the age wall (minors and adults never see each other)
- nobody blocked in either direction
- nobody you were ever matched with (an unmatch hides the pair for good)

Searching also needs at least one game in common, unless a game is chosen in the filters.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.age_policy import birth_year_bounds, effective_range, hard_bounds
from app.db.models import Block, Match, Profile, Rank, Swipe, User, UserGame, UserPreference
from app.services import profiles as profile_svc

# d = discovery, s = people who super-liked you, l = people who liked you
Source = Literal["d", "s", "l"]
SKIP_DAYS = 7


def _base(viewer_id: int, years: tuple[int, int]):
    """Users the viewer may ever see. `years` is the allowed (earliest, latest) birth year."""
    blocked_by_me = aliased(Block)
    blocked_me = aliased(Block)
    matched = aliased(Match)
    has_game = aliased(UserGame)
    return (
        select(User.id)
        .join(Profile, Profile.user_id == User.id)
        .where(
            User.id != viewer_id,
            User.is_registered.is_(True),
            User.is_banned.is_(False),
            User.deleted_at.is_(None),
            User.tg_username.is_not(None),
            Profile.is_visible.is_(True),
            Profile.birth_year.between(*years),
            exists().where(has_game.user_id == User.id),
            ~exists().where(blocked_by_me.blocker_id == viewer_id, blocked_by_me.blocked_id == User.id),
            ~exists().where(blocked_me.blocker_id == User.id, blocked_me.blocked_id == viewer_id),
            ~exists().where(
                or_(
                    and_(matched.user_a_id == viewer_id, matched.user_b_id == User.id),
                    and_(matched.user_a_id == User.id, matched.user_b_id == viewer_id),
                )
            ),
        )
    )


def _apply_filters(stmt, prefs: UserPreference):
    if prefs.filter_country_code:
        stmt = stmt.where(Profile.country_code == prefs.filter_country_code)
    if prefs.filter_city_norm:
        stmt = stmt.where(Profile.city_norm == prefs.filter_city_norm)
    if prefs.filter_gender:
        stmt = stmt.where(Profile.gender == prefs.filter_gender)

    ug, rk = aliased(UserGame), aliased(Rank)
    owns = select(ug.id).join(rk, rk.id == ug.rank_id).where(ug.user_id == User.id)
    if prefs.filter_game_id:
        owns = owns.where(ug.game_id == prefs.filter_game_id)
        if prefs.filter_server_id:
            owns = owns.where(ug.server_id == prefs.filter_server_id)
        if prefs.rank_min_order is not None:
            owns = owns.where(rk.sort_order >= prefs.rank_min_order)
        if prefs.rank_max_order is not None:
            owns = owns.where(rk.sort_order <= prefs.rank_max_order)
    return stmt.where(exists(owns))


def _incoming(stmt, viewer_id: int, kind: str):
    mine = aliased(Swipe)
    return stmt.join(
        Swipe, and_(Swipe.from_user_id == User.id, Swipe.to_user_id == viewer_id, Swipe.kind == kind)
    ).where(~exists().where(mine.from_user_id == viewer_id, mine.to_user_id == User.id))


async def next_candidate(
    session: AsyncSession,
    viewer_id: int,
    viewer_age: int,
    prefs: UserPreference,
    source: Source,
    year: int,
    now: datetime,
) -> int | None:
    if source == "d":
        age_range = effective_range(viewer_age, prefs.age_min, prefs.age_max)
        if age_range is None:
            return None
        seen = aliased(Swipe)
        cutoff = now - timedelta(days=SKIP_DAYS)
        stmt = _base(viewer_id, birth_year_bounds(age_range, year)).where(
            ~exists().where(
                seen.from_user_id == viewer_id,
                seen.to_user_id == User.id,
                or_(seen.kind.in_(("like", "super")), seen.created_at > cutoff),
            )
        )
        stmt = _apply_filters(stmt, prefs)
        liked_me = aliased(Swipe)
        super_first = case(
            (exists().where(liked_me.from_user_id == User.id, liked_me.to_user_id == viewer_id, liked_me.kind == "super"), 0),
            else_=1,
        )
        if not prefs.filter_game_id:  # choosing a game in the filters replaces the shared-game rule
            mine, theirs = aliased(UserGame), aliased(UserGame)
            my_games = select(mine.game_id).where(mine.user_id == viewer_id)
            stmt = stmt.where(exists().where(theirs.user_id == User.id, theirs.game_id.in_(my_games)))
        stmt = stmt.order_by(super_first, User.last_active_at.desc(), User.id).limit(1)
    else:
        # People who already like you are never hidden by your filters or the 2-year window,
        # but the minor / adult wall still applies.
        stmt = _incoming(
            _base(viewer_id, birth_year_bounds(hard_bounds(viewer_age), year)),
            viewer_id,
            "super" if source == "s" else "like",
        )
        stmt = stmt.order_by(Swipe.created_at.desc()).limit(1)
    return await session.scalar(stmt)


async def count_incoming(
    session: AsyncSession, viewer_id: int, viewer_age: int, kind: Literal["like", "super"], year: int
) -> int:
    stmt = _incoming(_base(viewer_id, birth_year_bounds(hard_bounds(viewer_age), year)), viewer_id, kind)
    return await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0


async def can_interact(session: AsyncSession, viewer_id: int, viewer_age: int, target_id: int, year: int) -> bool:
    """Safety check before a like, skip or super like. It ignores filters: a card
    that was on screen a while ago stays valid unless the person is now unsafe to show."""
    stmt = _base(viewer_id, birth_year_bounds(hard_bounds(viewer_age), year)).where(User.id == target_id)
    return await session.scalar(stmt) is not None


@dataclass
class CardData:
    user: User
    profile: Profile
    entries: list[UserGame]
    show_age: bool


async def load_card(
    session: AsyncSession, candidate_id: int, viewer_game_ids: set[int], filter_game_id: int | None
) -> CardData | None:
    user = await session.get(User, candidate_id)
    profile = await profile_svc.load_profile(session, candidate_id)
    entries = await profile_svc.load_entries(session, candidate_id)
    if user is None or profile is None or not entries:
        return None
    # The game the viewer filtered by comes first, then games both play (a stable sort keeps the rest).
    entries.sort(key=lambda e: (e.game_id != filter_game_id, e.game_id not in viewer_game_ids))
    prefs = await session.get(UserPreference, candidate_id)
    return CardData(user=user, profile=profile, entries=entries, show_age=prefs.show_age if prefs else True)
