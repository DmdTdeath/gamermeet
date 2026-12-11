import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.models import Block, Game, Match, Profile, Rank, Report, Server, Swipe, User, UserGame
from app.db.seed import seed_catalog


async def make_user(session, tg_id):
    user = User(tg_id=tg_id, first_name=f"u{tg_id}")
    session.add(user)
    await session.commit()
    return user.id


async def test_tg_id_is_unique(session):
    await make_user(session, 1)
    session.add(User(tg_id=1))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_user_defaults(session):
    uid = await make_user(session, 1)
    u = await session.get(User, uid)
    assert u.is_banned is False and u.is_registered is False
    assert u.language == "en" and u.created_at is not None


async def test_age_check(session):
    u = await make_user(session, 1)
    session.add(Profile(user_id=u, display_name="A", birth_year=1800, country_code="DE", city="Berlin",
                        city_norm="berlin", photo_file_id="x", looking_for="duo"))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_enum_checks(session):
    u = await make_user(session, 1)
    session.add(Profile(user_id=u, display_name="A", birth_year=2006, country_code="DE", city="Berlin",
                        city_norm="berlin", photo_file_id="x", looking_for="marriage"))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_swipe_rules(session):
    a, b = await make_user(session, 1), await make_user(session, 2)
    session.add(Swipe(from_user_id=a, to_user_id=a, kind="like"))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    session.add(Swipe(from_user_id=a, to_user_id=b, kind="like"))
    await session.commit()
    session.add(Swipe(from_user_id=a, to_user_id=b, kind="super"))  # same pair twice
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    session.add(Swipe(from_user_id=b, to_user_id=a, kind="hug"))  # bad kind
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_match_pair_is_ordered_and_unique(session):
    a, b = await make_user(session, 1), await make_user(session, 2)
    session.add(Match(user_a_id=b, user_b_id=a))  # wrong order
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    session.add(Match(user_a_id=a, user_b_id=b))
    await session.commit()
    session.add(Match(user_a_id=a, user_b_id=b))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_block_unique_and_not_self(session):
    a, b = await make_user(session, 1), await make_user(session, 2)
    session.add(Block(blocker_id=a, blocked_id=a))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()
    session.add(Block(blocker_id=a, blocked_id=b))
    await session.commit()
    session.add(Block(blocker_id=a, blocked_id=b))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_one_open_report_per_pair_but_reportable_again_after_review(session):
    a, b = await make_user(session, 1), await make_user(session, 2)
    session.add(Report(reporter_id=a, reported_id=b, reason="spam"))
    await session.commit()
    session.add(Report(reporter_id=a, reported_id=b, reason="harassment"))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    await session.execute(text("UPDATE reports SET status = 'dismissed'"))
    await session.commit()
    session.add(Report(reporter_id=a, reported_id=b, reason="harassment"))
    await session.commit()  # allowed once the first one is closed


async def test_player_id_unique_per_game_across_users(session):
    await seed_catalog(session)
    game = await session.scalar(select(Game).where(Game.slug == "pubg-mobile"))
    rank = await session.scalar(select(Rank).where(Rank.game_id == game.id))
    server = await session.scalar(select(Server).where(Server.game_id == game.id))
    a, b = await make_user(session, 1), await make_user(session, 2)

    def entry(user):
        return UserGame(user_id=user, game_id=game.id, player_id="5123456789",
                        player_id_norm="5123456789", rank_id=rank.id, server_id=server.id)

    session.add(entry(a))
    await session.commit()
    session.add(entry(b))  # same in-game ID, different account
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_deleting_a_user_removes_their_data(session):
    a, b = await make_user(session, 1), await make_user(session, 2)
    session.add(Swipe(from_user_id=a, to_user_id=b, kind="like"))
    await session.commit()
    await session.execute(text("DELETE FROM users WHERE id = :i"), {"i": a})
    await session.commit()
    assert (await session.scalars(select(Swipe))).all() == []
