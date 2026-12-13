"""Create ready-made players directly in the database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db.models import Game, Profile, Rank, Server, User, UserGame, UserPreference


async def add_player(
    sessions,
    tg_id: int,
    *,
    age: int = 20,
    username: bool = True,
    country: str = "UZ",
    city: str = "Tashkent",
    game: str = "pubg-mobile",
    rank_index: int = 1,
    server_index: int = 0,
    gender: str | None = None,
    style: str = "casual",
    looking: str = "duo",
    visible: bool = True,
    banned: bool = False,
    name: str | None = None,
    minutes_ago: int = 0,
) -> int:
    """Returns the new user's id."""
    async with sessions() as s:
        g = await s.scalar(select(Game).where(Game.slug == game))
        ranks = (await s.scalars(select(Rank).where(Rank.game_id == g.id).order_by(Rank.sort_order))).all()
        servers = (await s.scalars(select(Server).where(Server.game_id == g.id).order_by(Server.sort_order))).all()
        user = User(
            tg_id=tg_id,
            tg_username=f"user{tg_id}" if username else None,
            first_name=f"P{tg_id}",
            is_registered=True,
            is_banned=banned,
            last_active_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        )
        s.add(user)
        await s.flush()
        s.add(
            Profile(
                user_id=user.id,
                display_name=name or f"Player{tg_id}",
                birth_year=datetime.now(UTC).year - age,
                gender=gender,
                country_code=country,
                city=city,
                city_norm=city.casefold(),
                photo_file_id=f"PHOTO{tg_id}",
                bio="hello",
                looking_for=looking,
                play_style=style,
                is_visible=visible,
            )
        )
        s.add(
            UserGame(
                user_id=user.id,
                game_id=g.id,
                player_id=f"{tg_id}00000000",
                player_id_norm=f"{tg_id}00000000",
                rank_id=ranks[min(rank_index, len(ranks) - 1)].id,
                server_id=servers[min(server_index, len(servers) - 1)].id,
                is_primary=True,
            )
        )
        s.add(UserPreference(user_id=user.id))
        await s.commit()
        return user.id


class Env:
    """Wraps the shared test session so each helper opens its own like the bot does."""

    def __init__(self, session):
        self.session = session

        class _Factory:
            def __call__(inner):
                return _Ctx(session)

        self.sessions = _Factory()


class _Ctx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        return False


async def add_game(sessions, user_id: int, slug: str) -> None:
    """Give an existing player one more game."""
    async with sessions() as s:
        g = await s.scalar(select(Game).where(Game.slug == slug))
        rank = await s.scalar(select(Rank).where(Rank.game_id == g.id).order_by(Rank.sort_order).limit(1))
        server = await s.scalar(select(Server).where(Server.game_id == g.id).order_by(Server.sort_order).limit(1))
        s.add(UserGame(user_id=user_id, game_id=g.id, rank_id=rank.id, server_id=server.id, is_primary=False))
        await s.commit()
