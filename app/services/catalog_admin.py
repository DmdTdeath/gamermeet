"""Admin editing of games, ranks and servers, with validation.

Nothing is ever deleted: players may already point at a game, rank or server, so
"removing" one means switching it off. It then disappears from every picker and
filter, while existing profiles keep showing it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validators import clean_text, normalize_player_id
from app.data.catalog import UNRANKED
from app.db.models import Game, Rank, Server, UserGame, UserPreference
from app.services.admin import log_action

MAX_PATTERN_LEN = 120
MAX_LINES = 30
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Nested quantifiers such as (a+)+ can make a regex take forever on a crafted ID.
_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\d+,\d*\})")

Kind = type[Rank] | type[Server]
KINDS: dict[str, Kind] = {"r": Rank, "s": Server}


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    return slug[:32].strip("-")


def valid_slug(slug: str) -> bool:
    return 2 <= len(slug) <= 32 and _SLUG.fullmatch(slug) is not None


def check_pattern(slug: str, pattern: str, example: str) -> str | None:
    """None if the pattern is usable and accepts the example, else the reason."""
    if not pattern or len(pattern) > MAX_PATTERN_LEN:
        return "pattern_length"
    try:
        re.compile(pattern)
    except re.error:
        return "pattern_invalid"
    if _NESTED_QUANTIFIER.search(pattern):
        return "pattern_unsafe"
    if normalize_player_id(slug, pattern, example) is None:
        return "example_mismatch"
    return None


# ── Reading ──────────────────────────────────────────────────────────────────
async def all_games(session: AsyncSession) -> list[Game]:
    return list((await session.scalars(select(Game).order_by(Game.sort_order, Game.id))).all())


async def player_count(session: AsyncSession, game_id: int) -> int:
    stmt = select(func.count()).select_from(UserGame).where(UserGame.game_id == game_id)
    return int(await session.scalar(stmt) or 0)


async def items(session: AsyncSession, kind: str, game_id: int) -> list[Rank | Server]:
    model = KINDS[kind]
    stmt = select(model).where(model.game_id == game_id).order_by(model.sort_order, model.id)
    return list((await session.scalars(stmt)).all())


async def get_item(session: AsyncSession, kind: str, item_id: int) -> Rank | Server | None:
    return await session.get(KINDS[kind], item_id) if kind in KINDS else None


# ── Games ────────────────────────────────────────────────────────────────────
@dataclass
class NewGame:
    name: str
    slug: str
    emoji: str
    id_label: str
    id_pattern: str
    id_example: str


def clean_name(raw: str, max_len: int = 64, min_len: int = 2) -> str | None:
    return clean_text(raw, max_len, min_len=min_len)


async def create_game(session: AsyncSession, admin: int, data: NewGame) -> tuple[str, Game | None]:
    if not valid_slug(data.slug):
        return "slug_invalid", None
    if await session.scalar(select(Game.id).where(Game.slug == data.slug)):
        return "slug_taken", None
    if await session.scalar(select(Game.id).where(func.lower(Game.name) == data.name.lower())):
        return "name_taken", None
    problem = check_pattern(data.slug, data.id_pattern, data.id_example)
    if problem:
        return problem, None
    last = await session.scalar(select(func.max(Game.sort_order))) or 0
    game = Game(
        slug=data.slug,
        name=data.name,
        emoji=data.emoji,
        id_label=data.id_label,
        id_pattern=data.id_pattern,
        id_example=data.id_example,
        sort_order=last + 10,
        is_active=False,  # off until it has servers; switching on is a deliberate step
    )
    game.ranks = [Rank(name=UNRANKED, sort_order=0)]
    session.add(game)
    await session.flush()
    await log_action(session, admin, "game_create", "game", game.id, slug=game.slug)
    return "ok", game


async def edit_game(session: AsyncSession, admin: int, game_id: int, field: str, raw: str) -> str:
    """field: name | emoji | id_label | id_pattern (optional second line = new example) | id_example."""
    game = await session.get(Game, game_id)
    if game is None:
        return "missing"
    if field == "name":
        value = clean_name(raw)
        if value is None:
            return "name_invalid"
        taken = await session.scalar(
            select(Game.id).where(func.lower(Game.name) == value.lower(), Game.id != game_id)
        )
        if taken:
            return "name_taken"
        game.name = value
    elif field == "emoji":
        value = clean_text(raw, 8, min_len=1)
        if value is None or value.isascii() and value.isalnum():
            return "emoji_invalid"
        game.emoji = value
    elif field == "id_label":
        value = clean_name(raw, 32)
        if value is None:
            return "label_invalid"
        game.id_label = value
    elif field == "id_pattern":
        lines = raw.strip().splitlines()
        pattern = lines[0].strip() if lines else ""
        example = lines[1].strip() if len(lines) > 1 else game.id_example
        problem = check_pattern(game.slug, pattern, example)
        if problem:
            return problem
        game.id_pattern, game.id_example = pattern, example
    elif field == "id_example":
        example = raw.strip()
        problem = check_pattern(game.slug, game.id_pattern, example)
        if problem:
            return problem
        game.id_example = example
    else:
        return "missing"
    await session.flush()
    await log_action(session, admin, "game_edit", "game", game_id, field=field)
    return "ok"


async def _active_count(session: AsyncSession, model: Kind, game_id: int) -> int:
    stmt = select(func.count()).select_from(model).where(model.game_id == game_id, model.is_active.is_(True))
    return int(await session.scalar(stmt) or 0)


async def toggle_game(session: AsyncSession, admin: int, game_id: int) -> str:
    game = await session.get(Game, game_id)
    if game is None:
        return "missing"
    if not game.is_active:
        # Players must be able to finish registration: they pick a rank and a server.
        if not await _active_count(session, Rank, game_id) or not await _active_count(session, Server, game_id):
            return "needs_items"
        game.is_active = True
    else:
        others = await session.scalar(select(func.count()).select_from(Game).where(Game.is_active.is_(True), Game.id != game_id))
        if not others:
            return "last_active"
        game.is_active = False
    await session.flush()
    await log_action(session, admin, "game_toggle", "game", game_id, active=game.is_active)
    return "ok"


async def _renumber(session: AsyncSession, rows: list, step: int, start: int) -> None:
    for i, row in enumerate(rows):
        row.sort_order = start + i * step
    await session.flush()


async def _reset_rank_filters(session: AsyncSession, game_id: int) -> None:
    """Saved rank filters store a position, so any reordering would silently change their meaning."""
    await session.execute(
        update(UserPreference)
        .where(UserPreference.filter_game_id == game_id)
        .values(rank_min_order=None, rank_max_order=None)
    )


async def move_game(session: AsyncSession, admin: int, game_id: int, direction: str) -> bool:
    games = await all_games(session)
    await _renumber(session, games, 10, 10)
    return await _swap(session, admin, games, game_id, direction, "game_move", "game")


async def _swap(
    session: AsyncSession, admin: int, rows: list, row_id: int, direction: str, action: str, target: str
) -> bool:
    index = next((i for i, r in enumerate(rows) if r.id == row_id), None)
    if index is None or direction not in {"up", "down"}:
        return False
    other = index - 1 if direction == "up" else index + 1
    if not 0 <= other < len(rows):
        return False
    rows[index].sort_order, rows[other].sort_order = rows[other].sort_order, rows[index].sort_order
    await session.flush()
    await log_action(session, admin, action, target, row_id, direction=direction)
    return True


# ── Ranks and servers ────────────────────────────────────────────────────────
async def add_items(session: AsyncSession, admin: int, kind: str, game_id: int, raw: str) -> tuple[list[str], list[str]]:
    """Add one item per line. Returns (added, skipped)."""
    model = KINDS[kind]
    existing = {i.name.casefold() for i in await items(session, kind, game_id)}
    rows = await items(session, kind, game_id)
    order = max((r.sort_order for r in rows), default=-1)
    added: list[str] = []
    skipped: list[str] = []
    for line in raw.splitlines()[:MAX_LINES]:
        name = clean_name(line, 64, 1)
        if name is None:
            if line.strip():
                skipped.append(line.strip()[:30])
            continue
        if name.casefold() in existing:
            skipped.append(name)
            continue
        existing.add(name.casefold())
        order += 1
        session.add(model(game_id=game_id, name=name, sort_order=order))
        added.append(name)
    await session.flush()
    if added:
        if kind == "r":
            await _reset_rank_filters(session, game_id)
        await log_action(session, admin, f"{'rank' if kind == 'r' else 'server'}_add", "game", game_id, names=added)
    return added, skipped


async def rename_item(session: AsyncSession, admin: int, kind: str, item_id: int, raw: str) -> str:
    row = await get_item(session, kind, item_id)
    if row is None:
        return "missing"
    name = clean_name(raw, 64, 1)
    if name is None:
        return "name_invalid"
    model = KINDS[kind]
    clash = await session.scalar(
        select(model.id).where(model.game_id == row.game_id, func.lower(model.name) == name.lower(), model.id != item_id)
    )
    if clash:
        return "item_taken"
    row.name = name
    await session.flush()
    await log_action(session, admin, f"{'rank' if kind == 'r' else 'server'}_rename", "game", row.game_id, id=item_id)
    return "ok"


async def toggle_item(session: AsyncSession, admin: int, kind: str, item_id: int) -> str:
    row = await get_item(session, kind, item_id)
    if row is None:
        return "missing"
    model = KINDS[kind]
    game = await session.get(Game, row.game_id)
    if row.is_active and game is not None and game.is_active and await _active_count(session, model, row.game_id) <= 1:
        return "last_active"  # registration needs something to pick
    row.is_active = not row.is_active
    await session.flush()
    if kind == "r":
        await _reset_rank_filters(session, row.game_id)
    await log_action(
        session, admin, f"{'rank' if kind == 'r' else 'server'}_toggle", "game", row.game_id, id=item_id, active=row.is_active
    )
    return "ok"


async def move_item(session: AsyncSession, admin: int, kind: str, item_id: int, direction: str) -> bool:
    row = await get_item(session, kind, item_id)
    if row is None:
        return False
    rows = await items(session, kind, row.game_id)
    await _renumber(session, rows, 1, 0)
    label = "rank" if kind == "r" else "server"
    moved = await _swap(session, admin, rows, item_id, direction, f"{label}_move", label)
    if moved and kind == "r":
        await _reset_rank_filters(session, row.game_id)
    return moved
