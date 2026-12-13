"""Reading and writing profiles, games and preferences."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.age_policy import ADULT_AGE, age_from_birth_year, birth_year_from_age, is_minor
from app.db.models import (
    Block,
    Game,
    Match,
    Profile,
    Rank,
    Server,
    Swipe,
    User,
    UserGame,
    UserPreference,
)


# ── Catalog lookups ──────────────────────────────────────────────────────────
async def active_games(session: AsyncSession, exclude_ids: set[int] | None = None) -> list[Game]:
    stmt = select(Game).where(Game.is_active.is_(True)).order_by(Game.sort_order, Game.id)
    games = list((await session.scalars(stmt)).all())
    return [g for g in games if g.id not in (exclude_ids or set())]


async def get_game(session: AsyncSession, game_id: int) -> Game | None:
    game = await session.get(Game, game_id)
    return game if game is not None and game.is_active else None


async def game_ranks(session: AsyncSession, game_id: int) -> list[Rank]:
    stmt = select(Rank).where(Rank.game_id == game_id, Rank.is_active.is_(True)).order_by(Rank.sort_order)
    return list((await session.scalars(stmt)).all())


async def game_servers(session: AsyncSession, game_id: int) -> list[Server]:
    stmt = select(Server).where(Server.game_id == game_id, Server.is_active.is_(True)).order_by(Server.sort_order)
    return list((await session.scalars(stmt)).all())


# ── Reading a user's profile ─────────────────────────────────────────────────
async def load_profile(session: AsyncSession, user_id: int) -> Profile | None:
    return await session.get(Profile, user_id)


async def load_entries(session: AsyncSession, user_id: int) -> list[UserGame]:
    stmt = (
        select(UserGame)
        .where(UserGame.user_id == user_id)
        .options(selectinload(UserGame.game), selectinload(UserGame.rank), selectinload(UserGame.server))
        .order_by(UserGame.is_primary.desc(), UserGame.id)
    )
    return list((await session.scalars(stmt)).all())


# ── Writing ──────────────────────────────────────────────────────────────────
async def save_game_entries(session: AsyncSession, user_id: int, results: list[dict[str, Any]]) -> None:
    """Add or update the user's games."""
    existing = {e.game_id: e for e in await load_entries(session, user_id)}
    has_primary = any(e.is_primary for e in existing.values())
    for r in results:
        entry = existing.get(r["game_id"])
        if entry is None:
            entry = UserGame(user_id=user_id, game_id=r["game_id"], is_primary=not has_primary)
            has_primary = True
            session.add(entry)
        entry.rank_id = r["rank_id"]
        entry.server_id = r["server_id"]
    await session.flush()


async def create_profile(session: AsyncSession, user: User, data: dict[str, Any]) -> None:
    year = datetime.now(UTC).year
    profile = await session.get(Profile, user.id)
    if profile is None:
        profile = Profile(user_id=user.id)
        session.add(profile)
    profile.display_name = data["name"]
    profile.birth_year = birth_year_from_age(data["age"], year)
    profile.gender = data.get("gender")
    profile.country_code = data["country"]
    profile.city = data["city"]
    profile.city_norm = data["city_norm"]
    profile.photo_file_id = data["photo"]
    profile.bio = data.get("bio", "")
    profile.is_visible = True

    # A returning user (after deleting the account) starts with fresh entries.
    await session.execute(delete(UserGame).where(UserGame.user_id == user.id))
    await save_game_entries(session, user.id, data["results"])

    if await session.get(UserPreference, user.id) is None:
        session.add(UserPreference(user_id=user.id))
    user.is_registered = True
    user.deleted_at = None
    await session.flush()


async def apply_edit(session: AsyncSession, user: User, data: dict[str, Any]) -> None:
    """Write the fields collected by an edit flow. `data["steps"]` says which ones."""
    steps: list[str] = data["steps"]
    profile = await session.get(Profile, user.id)
    assert profile is not None
    if "name" in steps:
        profile.display_name = data["name"]
    if "country" in steps:
        profile.country_code = data["country"]
    if "city" in steps:
        profile.city, profile.city_norm = data["city"], data["city_norm"]
    if "gender" in steps:
        profile.gender = data.get("gender")
    if "photo" in steps:
        profile.photo_file_id = data["photo"]
    if "bio" in steps:
        profile.bio = data.get("bio", "")
    if "age" in steps:  # the handler has already checked that the user may make this change
        now = datetime.now(UTC)
        old_age = age_from_birth_year(profile.birth_year, now.year)
        if data["age"] != old_age:
            profile.birth_year = birth_year_from_age(data["age"], now.year)
            profile.age_changed_at = now
            if is_minor(old_age) != is_minor(data["age"]):
                await session.flush()
                await purge_cross_group_links(session, user.id, now.year)
    if "games" in steps:
        await save_game_entries(session, user.id, data["results"])
    await session.flush()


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


async def remove_game(session: AsyncSession, user_id: int, game_id: int) -> bool:
    """Remove one game. A user must keep at least one, so the last one is refused."""
    entries = await load_entries(session, user_id)
    target = next((e for e in entries if e.game_id == game_id), None)
    if target is None or len(entries) <= 1:
        return False
    await session.delete(target)
    if target.is_primary:
        next(e for e in entries if e is not target).is_primary = True
    await session.flush()
    return True


async def delete_account(session: AsyncSession, user: User) -> None:
    """Erase the personal data of a user. Keeps what protects other people:
    the user row (so a ban holds), blocks against this user, reports, payments,
    and, for banned users only, their reserved game IDs."""
    uid = user.id
    profile = await session.get(Profile, uid)
    if profile is not None:
        user.past_birth_year = profile.birth_year
    await session.execute(delete(Swipe).where(or_(Swipe.from_user_id == uid, Swipe.to_user_id == uid)))
    await session.execute(delete(Match).where(or_(Match.user_a_id == uid, Match.user_b_id == uid)))
    await session.execute(delete(Block).where(Block.blocker_id == uid))
    await session.execute(delete(Profile).where(Profile.user_id == uid))
    await session.execute(delete(UserPreference).where(UserPreference.user_id == uid))
    if not user.is_banned:
        await session.execute(delete(UserGame).where(UserGame.user_id == uid))
    user.is_registered = False
    user.deleted_at = datetime.now(UTC)
    await session.flush()


async def get_preferences(session: AsyncSession, user_id: int) -> UserPreference:
    prefs = await session.get(UserPreference, user_id)
    if prefs is None:
        prefs = UserPreference(user_id=user_id)
        session.add(prefs)
        await session.flush()
    return prefs
