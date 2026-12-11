import re

from sqlalchemy import func, select

from app.data.catalog import GAMES, UNRANKED
from app.db.models import Game, Rank, Server
from app.db.seed import seed_catalog


def test_twelve_games_with_unique_slugs():
    assert len(GAMES) == 12
    assert len({g.slug for g in GAMES}) == 12
    assert len({g.name for g in GAMES}) == 12


def test_every_game_is_complete():
    for g in GAMES:
        assert g.ranks and g.servers, g.slug
        assert len(set(g.ranks)) == len(g.ranks), g.slug
        assert len(set(g.servers)) == len(g.servers), g.slug
        # The example ID in the catalog must pass its own pattern.
        assert re.fullmatch(g.id_pattern, g.id_example), g.slug
        re.compile(g.id_pattern)


async def test_seed_creates_everything(session):
    assert await seed_catalog(session) == 12
    assert await session.scalar(select(func.count()).select_from(Game)) == 12
    ranks = await session.scalar(select(func.count()).select_from(Rank))
    assert ranks == sum(len(g.ranks) + 1 for g in GAMES)
    servers = await session.scalar(select(func.count()).select_from(Server))
    assert servers == sum(len(g.servers) for g in GAMES)
    # Every game has the "Unranked" choice at the bottom.
    unranked = await session.scalar(select(func.count()).select_from(Rank).where(Rank.name == UNRANKED))
    assert unranked == 12


async def test_seed_is_idempotent_and_keeps_admin_edits(session):
    await seed_catalog(session)
    game = await session.scalar(select(Game).where(Game.slug == "valorant"))
    game.name = "VALORANT (edited)"
    await session.commit()
    ranks_before = await session.scalar(select(func.count()).select_from(Rank))

    assert await seed_catalog(session) == 0
    game = await session.scalar(select(Game).where(Game.slug == "valorant"))
    assert game.name == "VALORANT (edited)"
    assert await session.scalar(select(func.count()).select_from(Rank)) == ranks_before
