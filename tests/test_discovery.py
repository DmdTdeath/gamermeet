"""The rules of who sees whom, who can like whom, and how matches form."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.core.limiter import MemoryLimiter
from app.db.models import Block, Game, Match, Profile, Rank, Report, Server, Swipe, User, UserPreference
from app.db.seed import seed_catalog
from app.services.discovery import can_interact, count_incoming, next_candidate
from app.services.matching import block_user, create_report, do_swipe, list_matches, unmatch
from app.services.premium import limits_for
from tests.factories import Env, add_game, add_player

SETTINGS = Settings(bot_token="1" * 30)
YEAR = datetime.now(UTC).year


@pytest.fixture
async def env(session):
    await seed_catalog(session)
    return Env(session)


async def prefs_of(session, uid) -> UserPreference:
    return await session.get(UserPreference, uid)


async def age_of(session, uid) -> int:
    return YEAR - (await session.get(Profile, uid)).birth_year


async def feed(session, viewer_id, source="d"):
    """Everyone the viewer would be shown, in order, skipping each one after seeing it."""
    out = []
    prefs, age = await prefs_of(session, viewer_id), await age_of(session, viewer_id)
    while True:
        cid = await next_candidate(session, viewer_id, age, prefs, source, YEAR, datetime.now(UTC))
        if cid is None:
            return out
        out.append(cid)
        existing = await session.scalar(select(Swipe).where(Swipe.from_user_id == viewer_id, Swipe.to_user_id == cid))
        if existing is None:
            session.add(Swipe(from_user_id=viewer_id, to_user_id=cid, kind="skip"))
        else:
            existing.created_at = datetime.now(UTC)
        await session.flush()


async def swipe(session, viewer_id, target_id, kind="like", *, premium=False, limiter=None, year=YEAR):
    viewer = await session.get(User, viewer_id)
    return await do_swipe(
        session, viewer, await age_of(session, viewer_id), target_id, kind, None,
        limits_for(premium, SETTINGS), limiter or MemoryLimiter(), SETTINGS, year,
    )


# ── Age wall ─────────────────────────────────────────────────────────────────
async def test_sixteen_year_old_sees_exactly_fourteen_to_seventeen(env):
    s = env.session
    viewer = await add_player(env.sessions, 1, age=16)
    ids = {age: await add_player(env.sessions, 100 + age, age=age) for age in (13, 14, 15, 17, 18, 19, 30)}
    seen = await feed(s, viewer)
    assert set(seen) == {ids[14], ids[15], ids[17]}


async def test_adults_never_see_minors_and_minors_never_see_adults(env):
    s = env.session
    minors = [await add_player(env.sessions, 200 + a, age=a) for a in range(13, 18)]
    adults = [await add_player(env.sessions, 300 + a, age=a) for a in (18, 19, 25, 40)]
    for adult in adults:
        # even when the adult widens every filter as far as it goes
        prefs = await prefs_of(s, adult)
        prefs.age_min, prefs.age_max = 13, 99
        await s.flush()
        assert not set(await feed(s, adult)) & set(minors)
    for minor in minors:
        assert not set(await feed(s, minor)) & set(adults)


async def test_adult_default_is_same_age_or_older_and_filter_can_go_down_to_18(env):
    s = env.session
    viewer = await add_player(env.sessions, 1, age=30)
    young = await add_player(env.sessions, 2, age=22)
    same = await add_player(env.sessions, 3, age=30)
    old = await add_player(env.sessions, 4, age=70)
    assert set(await feed(s, viewer)) == {same, old}

    # clear the skips from the first pass, then widen the filter to start at 18
    await s.execute(Swipe.__table__.delete())
    prefs = await prefs_of(s, viewer)
    prefs.age_min = 18
    await s.flush()
    assert set(await feed(s, viewer)) == {young, same, old}


async def test_minor_cannot_widen_the_two_year_window_with_filters(env):
    s = env.session
    viewer = await add_player(env.sessions, 1, age=16)
    far = await add_player(env.sessions, 2, age=13)
    prefs = await prefs_of(s, viewer)
    prefs.age_min, prefs.age_max = 13, 17
    await s.flush()
    assert far not in await feed(s, viewer)


async def test_age_rises_with_the_calendar_year(env):
    s = env.session
    viewer = await add_player(env.sessions, 1, age=17)
    adult_next_year = await add_player(env.sessions, 2, age=18)
    assert adult_next_year not in await feed(s, viewer)  # today: 17 vs 18, different groups
    # a year later the 17-year-old is 18 and the groups change
    prefs, profile = await prefs_of(s, viewer), await s.get(Profile, viewer)
    cid = await next_candidate(s, viewer, YEAR + 1 - profile.birth_year, prefs, "d", YEAR + 1, datetime.now(UTC))
    assert cid is not None  # now an adult, and the 19-year-old adult is visible


# ── Who is hidden ────────────────────────────────────────────────────────────
async def test_hidden_banned_deleted_and_nameless_players_are_not_shown(env):
    s = env.session
    viewer = await add_player(env.sessions, 1)
    ok = await add_player(env.sessions, 2)
    await add_player(env.sessions, 3, visible=False)
    await add_player(env.sessions, 4, banned=True)
    await add_player(env.sessions, 5, username=False)
    deleted = await add_player(env.sessions, 6)
    (await s.get(User, deleted)).deleted_at = datetime.now(UTC)
    await s.flush()
    assert await feed(s, viewer) == [ok]


async def test_you_never_see_yourself(env):
    viewer = await add_player(env.sessions, 1)
    assert await feed(env.session, viewer) == []


async def test_blocked_players_vanish_in_both_directions(env):
    s = env.session
    a, b, c = [await add_player(env.sessions, i) for i in (1, 2, 3)]
    await block_user(s, a, b)
    assert await feed(s, a) == [c]
    assert await feed(s, b) == [c]  # b cannot see a either


async def test_super_likers_come_first_then_most_recently_active(env):
    s = env.session
    viewer = await add_player(env.sessions, 1)
    old = await add_player(env.sessions, 2, minutes_ago=500)
    recent = await add_player(env.sessions, 3, minutes_ago=1)
    admirer = await add_player(env.sessions, 4, minutes_ago=900)
    s.add(Swipe(from_user_id=admirer, to_user_id=viewer, kind="super"))
    await s.flush()
    assert await feed(s, viewer) == [admirer, recent, old]


async def test_a_skip_hides_for_seven_days_then_the_player_returns(env):
    s = env.session
    viewer = await add_player(env.sessions, 1)
    other = await add_player(env.sessions, 2)
    assert await feed(s, viewer) == [other]
    assert await feed(s, viewer) == []
    swipe_row = await s.scalar(select(Swipe))
    swipe_row.created_at = datetime.now(UTC) - timedelta(days=8)
    await s.flush()
    assert await feed(s, viewer) == [other]


async def test_liked_players_are_never_shown_again(env):
    s = env.session
    viewer = await add_player(env.sessions, 1)
    other = await add_player(env.sessions, 2)
    assert (await swipe(s, viewer, other)).status == "ok"
    assert await feed(s, viewer) == []


# ── Filters ──────────────────────────────────────────────────────────────────
async def test_filters_combine(env):
    s = env.session
    viewer = await add_player(env.sessions, 1)
    match = await add_player(env.sessions, 2, country="DE", city="Berlin", gender="female")
    await add_player(env.sessions, 3, country="DE", city="Munich", gender="female")
    await add_player(env.sessions, 4, country="TR", city="Berlin", gender="female")
    await add_player(env.sessions, 5, country="DE", city="Berlin", gender="male")
    prefs = await prefs_of(s, viewer)
    prefs.filter_country_code, prefs.filter_city_norm, prefs.filter_gender = "DE", "berlin", "female"
    # Values saved by the removed style / looking-for filters must not hide anyone.
    prefs.filter_play_style, prefs.filter_looking_for = "hardcore", "friends"
    await s.flush()
    assert await feed(s, viewer) == [match]


async def test_only_players_who_share_a_game_are_shown(env):
    s = env.session
    viewer = await add_player(env.sessions, 1, game="pubg-mobile")
    for slug in ("dota-2", "roblox"):
        await add_game(env.sessions, viewer, slug)
    roblox_only = await add_player(env.sessions, 2, game="roblox")
    valorant_only = await add_player(env.sessions, 3, game="valorant")
    assert await feed(s, viewer) == [roblox_only]
    assert await feed(s, roblox_only) == [viewer]  # and the other way round

    prefs = await prefs_of(s, viewer)
    prefs.filter_game_id = await s.scalar(select(Game.id).where(Game.slug == "valorant"))
    await s.flush()
    assert await feed(s, viewer) == [valorant_only]  # a game filter replaces the rule


async def test_game_rank_and_server_filters(env):
    s = env.session
    viewer = await add_player(env.sessions, 1)
    pubg = await s.scalar(select(Game).where(Game.slug == "pubg-mobile"))
    ranks = (await s.scalars(select(Rank).where(Rank.game_id == pubg.id).order_by(Rank.sort_order))).all()
    servers = (await s.scalars(select(Server).where(Server.game_id == pubg.id).order_by(Server.sort_order))).all()
    low = await add_player(env.sessions, 2, rank_index=1, server_index=0)
    mid = await add_player(env.sessions, 3, rank_index=4, server_index=0)
    high = await add_player(env.sessions, 4, rank_index=9, server_index=1)
    valorant = await add_player(env.sessions, 5, game="valorant")

    prefs = await prefs_of(s, viewer)
    prefs.filter_game_id = pubg.id
    await s.flush()
    assert set(await feed(s, viewer)) == {low, mid, high}  # valorant player excluded

    await s.execute(Swipe.__table__.delete())
    prefs.rank_min_order, prefs.rank_max_order = ranks[3].sort_order, ranks[9].sort_order
    await s.flush()
    assert set(await feed(s, viewer)) == {mid, high}

    await s.execute(Swipe.__table__.delete())
    prefs.filter_server_id = servers[1].id
    await s.flush()
    assert await feed(s, viewer) == [high]
    assert valorant not in await feed(s, viewer)


# ── Likes, limits and matches ────────────────────────────────────────────────
async def test_mutual_like_makes_a_match_and_one_like_does_not(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    first = await swipe(s, a, b)
    assert first.status == "ok" and first.match is None
    assert (await s.scalar(select(func.count()).select_from(Match))) == 0
    second = await swipe(s, b, a)
    assert second.status == "matched"
    match = await s.scalar(select(Match))
    assert (match.user_a_id, match.user_b_id) == tuple(sorted((a, b)))


async def test_liking_twice_does_not_spend_another_like(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    await swipe(s, a, b)
    assert (await swipe(s, a, b)).status == "already"


async def test_free_user_gets_five_likes_then_is_stopped_but_can_still_skip(env):
    s = env.session
    me = await add_player(env.sessions, 1)
    others = [await add_player(env.sessions, 10 + i) for i in range(7)]
    results = [(await swipe(s, me, o)).status for o in others[:5]]
    assert results == ["ok"] * 5
    assert (await swipe(s, me, others[5])).status == "limit"
    assert (await swipe(s, me, others[5], "skip")).status == "ok"  # skips are unlimited
    assert (await swipe(s, me, others[6], "skip")).status == "ok"


async def test_one_free_super_like_a_day(env):
    s = env.session
    me = await add_player(env.sessions, 1)
    a, b = await add_player(env.sessions, 2), await add_player(env.sessions, 3)
    assert (await swipe(s, me, a, "super")).status == "ok"
    assert (await swipe(s, me, b, "super")).status == "limit"
    assert (await swipe(s, me, b, "like")).status == "ok"  # normal likes are separate


async def test_premium_has_unlimited_likes_and_ten_super_likes(env):
    s = env.session
    me = await add_player(env.sessions, 1)
    others = [await add_player(env.sessions, 10 + i) for i in range(21)]
    limiter = MemoryLimiter()
    likes = [(await swipe(s, me, o, premium=True, limiter=limiter)).status for o in others[:12]]
    assert likes == ["ok"] * 12
    supers = [(await swipe(s, me, o, "super", premium=True)).status for o in others[12:21]]
    assert supers == ["ok"] * 9
    extra = await add_player(env.sessions, 99)
    assert (await swipe(s, me, extra, "super", premium=True)).status == "ok"  # the 10th
    extra2 = await add_player(env.sessions, 98)
    assert (await swipe(s, me, extra2, "super", premium=True)).status == "limit"


async def test_hourly_limit_stops_fast_liking(env):
    s = env.session
    me = await add_player(env.sessions, 1)
    limiter = MemoryLimiter()
    others = [await add_player(env.sessions, 10 + i) for i in range(5)]
    settings_small = Settings(bot_token="1" * 30, likes_per_hour=3)
    viewer = await s.get(User, me)
    statuses = []
    for o in others:
        r = await do_swipe(s, viewer, 20, o, "like", None, limits_for(True, settings_small), limiter, settings_small, YEAR)
        statuses.append(r.status)
    assert statuses == ["ok", "ok", "ok", "hourly", "hourly"]


async def test_you_cannot_like_across_the_age_wall_even_with_a_stale_card(env):
    s = env.session
    adult, minor = await add_player(env.sessions, 1, age=25), await add_player(env.sessions, 2, age=15)
    assert (await swipe(s, adult, minor)).status == "invalid"
    assert (await swipe(s, minor, adult)).status == "invalid"
    assert not await can_interact(s, adult, 25, minor, YEAR)


async def test_you_cannot_like_a_blocked_or_banned_player(env):
    s = env.session
    a, b, c = [await add_player(env.sessions, i) for i in (1, 2, 3)]
    await block_user(s, a, b)
    assert (await swipe(s, a, b)).status == "invalid"
    assert (await swipe(s, b, a)).status == "invalid"
    (await s.get(User, c)).is_banned = True
    await s.flush()
    assert (await swipe(s, a, c)).status == "invalid"


async def test_old_skip_can_become_a_like(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    await swipe(s, a, b, "skip")
    assert (await swipe(s, a, b, "like")).status == "ok"
    rows = (await s.scalars(select(Swipe).where(Swipe.from_user_id == a))).all()
    assert len(rows) == 1 and rows[0].kind == "like"


# ── Incoming likes ───────────────────────────────────────────────────────────
async def test_incoming_counts_and_the_likes_view(env):
    s = env.session
    me = await add_player(env.sessions, 1)
    fan1, fan2, admirer = [await add_player(env.sessions, i) for i in (2, 3, 4)]
    await swipe(s, fan1, me)
    await swipe(s, fan2, me)
    await swipe(s, admirer, me, "super")
    assert await count_incoming(s, me, 20, "like", YEAR) == 2
    assert await count_incoming(s, me, 20, "super", YEAR) == 1
    assert await feed(s, me, "s") == [admirer]
    assert set(await feed(s, me, "l")) == {fan1, fan2}


async def test_incoming_list_ignores_filters_but_not_the_age_wall_or_blocks(env):
    s = env.session
    me = await add_player(env.sessions, 1, age=20)
    fan = await add_player(env.sessions, 2, age=20, country="DE")
    await swipe(s, fan, me)
    prefs = await prefs_of(s, me)
    prefs.filter_country_code = "TR"  # would hide the fan in discovery
    await s.flush()
    assert await count_incoming(s, me, 20, "like", YEAR) == 1
    await block_user(s, me, fan)
    assert await count_incoming(s, me, 20, "like", YEAR) == 0


# ── Matches, unmatch, block ──────────────────────────────────────────────────
async def test_match_list_and_unmatch_hides_the_pair_for_good(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    await swipe(s, a, b)
    await swipe(s, b, a)
    ids, total = await list_matches(s, a, 0, 8)
    assert (ids, total) == ([b], 1)
    assert await unmatch(s, a, b) is True
    assert await list_matches(s, a, 0, 8) == ([], 0)
    assert await list_matches(s, b, 0, 8) == ([], 0)
    assert await feed(s, a) == [] and await feed(s, b) == []
    assert (await swipe(s, a, b)).status == "invalid"  # cannot match again
    assert await unmatch(s, a, b) is False


async def test_blocking_removes_the_match_and_all_likes(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    await swipe(s, a, b)
    await swipe(s, b, a)
    await block_user(s, a, b)
    assert (await s.scalar(select(func.count()).select_from(Match))) == 0
    assert (await s.scalar(select(func.count()).select_from(Swipe))) == 0
    assert (await s.scalar(select(func.count()).select_from(Block))) == 1
    await block_user(s, a, b)  # twice is harmless
    assert (await s.scalar(select(func.count()).select_from(Block))) == 1


async def test_match_list_hides_banned_people(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    await swipe(s, a, b)
    await swipe(s, b, a)
    (await s.get(User, b)).is_banned = True
    await s.flush()
    assert await list_matches(s, a, 0, 8) == ([], 0)


# ── Reports ──────────────────────────────────────────────────────────────────
async def test_report_is_stored_and_a_second_open_one_is_refused(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    assert await create_report(s, a, b, "spam", "sells stuff") == "ok"
    assert await create_report(s, a, b, "harassment", "") == "duplicate"
    assert await create_report(s, a, a, "spam", "") == "duplicate"  # not yourself
    report = await s.scalar(select(Report))
    assert (report.reporter_id, report.reported_id, report.reason, report.status) == (a, b, "spam", "open")
    assert await create_report(s, b, a, "spam", "") == "ok"  # others may report too
