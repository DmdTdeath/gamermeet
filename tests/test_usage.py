from datetime import date

from app.db.models import User
from app.services.usage import try_spend, used_today

DAY = date(2026, 12, 12)


async def make_user(session, tg_id=1):
    user = User(tg_id=tg_id)
    session.add(user)
    await session.commit()
    return user.id


async def test_free_user_gets_exactly_ten_likes_a_day(session):
    uid = await make_user(session)
    results = [await try_spend(session, uid, "likes", 10, DAY) for _ in range(12)]
    assert results == [True] * 10 + [False] * 2
    assert await used_today(session, uid, "likes", DAY) == 10


async def test_one_free_super_like(session):
    uid = await make_user(session)
    assert await try_spend(session, uid, "super_likes", 1, DAY) is True
    assert await try_spend(session, uid, "super_likes", 1, DAY) is False


async def test_likes_and_super_likes_are_counted_separately(session):
    uid = await make_user(session)
    for _ in range(10):
        await try_spend(session, uid, "likes", 10, DAY)
    assert await try_spend(session, uid, "super_likes", 1, DAY) is True


async def test_counters_reset_the_next_day(session):
    uid = await make_user(session)
    for _ in range(10):
        await try_spend(session, uid, "likes", 10, DAY)
    assert await try_spend(session, uid, "likes", 10, DAY) is False
    assert await try_spend(session, uid, "likes", 10, date(2026, 12, 13)) is True


async def test_users_do_not_share_counters(session):
    a, b = await make_user(session, 1), await make_user(session, 2)
    assert await try_spend(session, a, "super_likes", 1, DAY) is True
    assert await try_spend(session, b, "super_likes", 1, DAY) is True


async def test_unlimited_does_not_count(session):
    uid = await make_user(session)
    assert all([await try_spend(session, uid, "likes", None, DAY) for _ in range(50)])
    assert await used_today(session, uid, "likes", DAY) == 0
