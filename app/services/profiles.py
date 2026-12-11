"""Reading and writing profiles, games and preferences."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.age_policy import birth_year_from_age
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


async def player_id_taken(session: AsyncSession, game_id: int, norm: str, user_id: int) -> bool:
    """True if another account already uses this in-game ID (banned accounts keep theirs reserved)."""
    stmt = select(func.count()).select_from(UserGame).where(
        UserGame.game_id == game_id, UserGame.player_id_norm == norm, UserGame.user_id != user_id
    )
    return (await session.scalar(stmt) or 0) > 0


# ── Writing ──────────────────────────────────────────────────────────────────
async def save_game_entries(session: AsyncSession, user_id: int, results: list[dict[str, Any]]) -> None:
    """Add or update the user's games. Raises IntegrityError if an in-game ID was taken meanwhile."""
    existing = {e.game_id: e for e in await load_entries(session, user_id)}
    has_primary = any(e.is_primary for e in existing.values())
    for r in results:
        entry = existing.get(r["game_id"])
        if entry is None:
            entry = UserGame(user_id=user_id, game_id=r["game_id"], is_primary=not has_primary)
            has_primary = True
            session.add(entry)
        entry.player_id = r["player_id"]
        entry.player_id_norm = r["norm"]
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
    profile.looking_for = data["looking_for"]
    profile.play_style = data["style"]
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
    if "looking_for" in steps:
        profile.looking_for = data["looking_for"]
    if "style" in steps:
        profile.play_style = data["style"]
    if "games" in steps:
        await save_game_entries(session, user.id, data["results"])
    await session.flush()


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
