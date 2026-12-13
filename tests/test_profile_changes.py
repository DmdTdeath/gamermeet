"""Country buttons, gender choices, and changing your own age."""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.age_policy import age_change_problem
from app.db.models import Match, Profile, Swipe, User
from app.services import admin as admin_svc
from tests.factories import add_player
from tests.harness import make_harness
from tests.test_bot_flow import get_user, register

NOW = datetime.now(UTC)
YEAR = NOW.year


@pytest_asyncio.fixture
async def h():
    harness = await make_harness()
    yield harness
    await harness.engine.dispose()


async def to_country_step(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")


# ── countries and gender ─────────────────────────────────────────────────────
async def test_five_countries_then_other_opens_the_rest(h):
    await to_country_step(h)
    assert [d for d in h.datas() if d.startswith("country")] == [
        "country:UZ", "country:RU", "country:KZ", "country:ID", "country:IR"]
    assert "countries:more" in h.datas()
    await h.tap("countries:more")
    shown = [d for d in h.datas() if d.startswith("country:")]
    assert len(shown) == len(set(shown)) > 25 and "country:TR" in shown and "country:US" in shown
    await h.tap("country:TR")
    assert "city" in h.last.text.lower()


async def test_only_male_female_or_skip(h):
    await to_country_step(h)
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("20")
    await h.tap("age:ok")
    assert [d for d in h.datas() if d.startswith("gender:")] == ["gender:male", "gender:female", "gender:skip"]
    await h.tap("gender:other")  # a stale button from before the change
    assert any("expired" in m.text for m in h.fake.sent if m.name == "AnswerCallbackQuery")


# ── age rules ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("old", "new", "expected"), [
    (20, 25, None), (25, 18, None), (14, 16, None), (17, 18, None), (30, 30, None),
    (18, 17, "group"), (25, 15, "group"), (16, 18, "group"), (17, 25, "group"), (13, 40, "group"),
])
def test_who_may_change_to_what(old, new, expected):
    assert age_change_problem(old, new, None, NOW) == expected


def test_cooldown_is_thirty_days():
    assert age_change_problem(20, 21, NOW - timedelta(days=29), NOW) == "cooldown"
    assert age_change_problem(20, 21, NOW - timedelta(days=31), NOW) is None
    assert age_change_problem(20, 20, NOW, NOW) is None  # no change, no limit


async def change_age(h, value):
    await h.tap("ed:age")
    await h.say(value)


async def test_a_user_can_change_age_within_their_group(h):
    await register(h, age="20")
    await h.tap("prof:edit")
    assert "ed:age" in h.datas() and "ed:style" not in h.datas() and "ed:looking_for" not in h.datas()
    await change_age(h, "22")
    await h.tap("age:ok")
    async with h.sessions() as s:
        profile = (await s.scalars(select(Profile))).one()
    assert profile.birth_year == YEAR - 22 and profile.age_changed_at is not None
    assert "Alex, 22" in h.last.text
    await change_age(h, "23")  # again straight away
    assert "once every 30 days" in h.last.text
    async with h.sessions() as s:
        assert (await s.scalars(select(Profile))).one().birth_year == YEAR - 22


def test_premium_lifts_the_wait_but_never_the_age_line():
    assert age_change_problem(20, 21, NOW, NOW, unlimited=True) is None
    assert age_change_problem(20, 15, None, NOW, unlimited=True) == "group"
    assert age_change_problem(15, 25, None, NOW, unlimited=True) == "group"


async def test_premium_users_change_age_as_often_as_they_like(h):
    await register(h, age="20")
    async with h.sessions() as s:
        (await s.scalars(select(User))).one().premium_until = NOW + timedelta(days=30)
        await s.commit()
    for value in ("22", "23", "24"):
        await change_age(h, value)
        await h.tap("age:ok")
        async with h.sessions() as s:
            assert (await s.scalars(select(Profile))).one().birth_year == YEAR - int(value)
    await change_age(h, "15")
    assert "For safety" in h.last.text


@pytest.mark.parametrize(("old", "new"), [("25", "15"), ("18", "17"), ("15", "18"), ("17", "30")])
async def test_nobody_can_move_across_eighteen_themselves(h, old, new):
    await register(h, age=old)
    await change_age(h, new)
    assert "For safety" in h.last.text
    await h.tap("age:ok")  # a forged confirm does nothing: we are still waiting for an age
    async with h.sessions() as s:
        assert (await s.scalars(select(Profile))).one().birth_year == YEAR - int(old)


async def test_turning_eighteen_cuts_every_link_to_minors(h):
    await register(h, age="17")
    me = (await get_user(h)).id
    minor = await add_player(h.sessions, 2, age=16)
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=minor, to_user_id=me, kind="like"))
        s.add(Match(user_a_id=min(me, minor), user_b_id=max(me, minor)))
        await s.commit()
    await change_age(h, "18")
    await h.tap("age:ok")
    async with h.sessions() as s:
        assert (await s.scalars(select(Swipe))).all() == [] and (await s.scalars(select(Match))).all() == []


async def test_deleting_the_account_does_not_reset_the_age_group(h):
    await register(h, age="25")
    await h.tap("set:del")
    await h.tap("set:delok")
    assert (await get_user(h)).past_birth_year == YEAR - 25
    await to_country_step(h)
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("15")
    assert "For safety" in h.last.text
    await h.say("26")
    assert "26" in h.last.text and "age:ok" in h.datas()


async def test_an_admin_can_fix_a_wrong_remembered_age(h):
    await register(h, age="25")
    await h.tap("set:del")
    await h.tap("set:delok")
    async with h.sessions() as s:
        uid = (await s.scalars(select(User))).one().id
        assert await admin_svc.correct_age(s, 1, uid, 16) == "ok"
        await s.commit()
    assert (await get_user(h)).past_birth_year == YEAR - 16
