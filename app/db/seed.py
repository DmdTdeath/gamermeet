from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.data.catalog import GAMES, UNRANKED
from app.db.models import Game, Rank, Server


async def seed_catalog(session: AsyncSession) -> int:
    """Insert default games that are missing. Returns how many games were added.

    A game that already exists is left alone, including its ranks and servers,
    so admin edits and deletions are never undone by a restart.
    """
    existing = set((await session.scalars(select(Game.slug))).all())
    added = 0
    for order, seed in enumerate(GAMES, start=1):
        if seed.slug in existing:
            continue
        game = Game(
            slug=seed.slug,
            name=seed.name,
            emoji=seed.emoji,
            id_label=seed.id_label,
            id_pattern=seed.id_pattern,
            id_example=seed.id_example,
            sort_order=order * 10,
        )
        game.ranks = [Rank(name=UNRANKED, sort_order=0)] + [
            Rank(name=name, sort_order=i) for i, name in enumerate(seed.ranks, start=1)
        ]
        game.servers = [Server(name=name, sort_order=i) for i, name in enumerate(seed.servers, start=1)]
        session.add(game)
        added += 1
    await session.commit()
    return added
