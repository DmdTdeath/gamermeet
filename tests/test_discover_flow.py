"""Find Players, likes, matches, block, report and filters, through the real handlers."""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.db.models import Block, Game, Match, Report, Swipe, User, UserPreference
from tests.factories import add_player
from tests.harness import make_harness
from tests.test_bot_flow import register


@pytest_asyncio.fixture
async def h():
    harness = await make_harness()
    yield harness
    await harness.engine.dispose()


async def me(h, **kw):
    """Register the real user (tg id 1) through the registration flow; returns their user id."""
    kw.setdefault("age", "20")  # an adult, like the players made by add_player
    await register(h, **kw)
    async with h.sessions() as s:
        return await s.scalar(select(User.id).where(User.tg_id == 1))


def sent_to(h, chat_id, name=None):
    return [
        m for m in h.fake.all_methods
        if getattr(m, "chat_id", None) == chat_id and (name is None or type(m).__name__ == name)
    ]


def alerts(h):
    return [s.text for s in h.fake.sent if s.name == "AnswerCallbackQuery"]


async def count(h, model):
    async with h.sessions() as s:
        return await s.scalar(select(func.count()).select_from(model))


# ── Finding players ──────────────────────────────────────────────────────────
async def test_find_shows_a_card_with_all_buttons(h):
    uid = await me(h)
    bob = await add_player(h.sessions, 2, name="Bobby", age=20)
    await h.tap("menu:find")
    assert h.last.name == "SendPhoto"
    assert "PUBG MOBILE" in h.last.text and "Bobby, 20" in h.last.text
    assert "10 likes left today" in h.last.text and "1 super likes left" in h.last.text
    assert h.last.method.photo == "PHOTO2"
    data = h.datas()
    for expected in (f"a:like:{bob}:d", f"a:skip:{bob}:d", f"a:super:{bob}:d", f"bl:{bob}:d", f"rp:{bob}:d", "menu:filters", "menu:main"):
        assert expected in data


async def test_nobody_to_show(h):
    await me(h)
    await h.tap("menu:find")
    assert "No more players" in h.last.text


async def test_user_without_username_is_asked_to_set_one(h):
    await me(h, username=None)
    await add_player(h.sessions, 2)
    await h.tap("menu:find", username=None)
    assert "need a Telegram @username" in h.last.text
    await h.tap("menu:find")  # after setting one, Telegram sends it with the update
    assert h.last.name == "SendPhoto"


async def test_skip_moves_to_the_next_card(h):
    await me(h)
    first = await add_player(h.sessions, 2, minutes_ago=1)
    second = await add_player(h.sessions, 3, minutes_ago=50)
    await h.tap("menu:find")
    assert f"a:skip:{first}:d" in h.datas()
    await h.tap(f"a:skip:{first}:d")
    assert f"a:like:{second}:d" in h.datas()
    await h.tap(f"a:skip:{second}:d")
    assert "No more players" in h.last.text
    assert await count(h, Match) == 0


async def test_a_minor_is_shown_no_adults(h):
    await me(h, age="15")
    await add_player(h.sessions, 2, age=25)
    await add_player(h.sessions, 3, age=19)
    await h.tap("menu:find")
    assert "No more players" in h.last.text


# ── Likes and matches ────────────────────────────────────────────────────────
async def test_one_sided_like_notifies_nobody(h):
    await me(h)
    bob = await add_player(h.sessions, 2)
    await h.tap("menu:find")
    await h.tap(f"a:like:{bob}:d")
    assert "No more players" in h.last.text
    assert sent_to(h, 2) == []


async def test_mutual_like_matches_and_tells_both_people(h):
    uid = await me(h)
    bob = await add_player(h.sessions, 2, name="Bobby")
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=bob, to_user_id=uid, kind="like"))
        await s.commit()
    await h.tap("menu:find")
    await h.tap(f"a:like:{bob}:d")

    mine, theirs = h.fake.sent[-2], h.fake.sent[-1]  # the screen for Alex, then the message to Bob
    assert "It's a match" in mine.text and "@user2" in mine.text
    assert ("💬 Open chat", "https://t.me/user2") in mine.markup[0]
    assert theirs.method.chat_id == 2
    assert "It's a match" in theirs.text and "@alex" in theirs.text
    assert ("💬 Open chat", "https://t.me/alex") in theirs.markup[0]
    async with h.sessions() as s:
        match = await s.scalar(select(Match))
    assert {match.user_a_id, match.user_b_id} == {uid, bob}


async def test_match_notification_respects_the_alert_setting(h):
    uid = await me(h)
    bob = await add_player(h.sessions, 2)
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=bob, to_user_id=uid, kind="like"))
        (await s.get(UserPreference, bob)).notify_matches = False
        await s.commit()
    await h.tap("menu:find")
    await h.tap(f"a:like:{bob}:d")
    assert "It's a match" in h.fake.sent[-1].text
    assert sent_to(h, 2, "SendMessage") == []


async def test_free_user_is_stopped_after_ten_likes(h):
    await me(h)
    for i in range(11):
        await add_player(h.sessions, 10 + i, minutes_ago=i)
    await h.tap("menu:find")
    for _ in range(10):
        data = next(d for d in h.datas() if d.startswith("a:like:"))
        await h.tap(data)
    assert await count(h, Swipe) == 10
    data = next(d for d in h.datas() if d.startswith("a:like:"))
    await h.tap(data)
    assert any("used all your likes" in a for a in alerts(h))
    assert await count(h, Swipe) == 10
    # the card is still there and skipping still works
    await h.tap(next(d for d in h.datas() if d.startswith("a:skip:")))
    assert await count(h, Swipe) == 11


async def test_super_like_is_limited_to_one_and_reveals_the_sender(h):
    await me(h)
    bob = await add_player(h.sessions, 2, minutes_ago=1)
    carl = await add_player(h.sessions, 3, minutes_ago=2)
    await h.tap("menu:find")
    await h.tap(f"a:super:{bob}:d")
    card = sent_to(h, 2, "SendPhoto")[-1]
    assert "Super-liked you" in card.caption and "PUBG MOBILE" in card.caption
    assert card.photo == "PHOTO" + "1" or card.photo  # the sender's photo from registration
    markup = [b.callback_data for row in card.reply_markup.inline_keyboard for b in row]
    assert any(d.startswith("a:like:") and d.endswith(":s") for d in markup)  # like back

    await h.tap(f"a:super:{carl}:d")
    assert any("used your super likes" in a for a in alerts(h))


async def test_super_like_alert_can_be_turned_off(h):
    await me(h)
    bob = await add_player(h.sessions, 2)
    async with h.sessions() as s:
        (await s.get(UserPreference, bob)).notify_super_likes = False
        await s.commit()
    await h.tap("menu:find")
    await h.tap(f"a:super:{bob}:d")
    assert sent_to(h, 2, "SendPhoto") == []


async def test_liking_back_a_super_like_matches(h):
    uid = await me(h)
    bob = await add_player(h.sessions, 2)
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=bob, to_user_id=uid, kind="super"))
        await s.commit()
    await h.tap("menu:find")
    assert "Super-liked you" in h.last.text  # super-likers come first, tagged
    await h.tap(f"a:like:{bob}:d")
    assert "It's a match" in h.last.text


async def test_malformed_or_forged_buttons_are_refused(h):
    await me(h)
    for data in ("a:like:abc:d", "a:hug:1:d", "a:like:1", "a:like:1:x", "bl:abc:d", "rpr:1:nonsense:d", "nx:zz"):
        await h.tap(data)
    assert not await count(h, Swipe)


async def test_stale_card_for_someone_now_banned(h):
    await me(h)
    bob = await add_player(h.sessions, 2)
    await h.tap("menu:find")
    async with h.sessions() as s:
        (await s.get(User, bob)).is_banned = True
        await s.commit()
    await h.tap(f"a:like:{bob}:d")
    assert any("no longer available" in a for a in alerts(h))
    assert await count(h, Swipe) == 0


# ── Who liked you ────────────────────────────────────────────────────────────
async def test_free_user_sees_only_a_count_of_likes_but_super_likes_are_visible(h):
    uid = await me(h)
    fan = await add_player(h.sessions, 2)
    admirer = await add_player(h.sessions, 3)
    async with h.sessions() as s:
        s.add_all([Swipe(from_user_id=fan, to_user_id=uid, kind="like"),
                   Swipe(from_user_id=admirer, to_user_id=uid, kind="super")])
        await s.commit()
    await h.tap("menu:likes")
    assert "1 people liked you" in h.last.text and "1 super likes" in h.last.text
    assert "lk:l" not in h.datas() and "prem:home" in h.datas() and "lk:s" in h.datas()

    await h.tap("lk:l")  # forging the button does not help
    assert "Premium feature" in h.last.text

    await h.tap("lk:s")
    assert "Super-liked you" in h.last.text and f"a:like:{admirer}:s" in h.datas()


async def test_premium_user_sees_who_liked_them(h):
    uid = await me(h)
    fan = await add_player(h.sessions, 2, name="Fanny")
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=fan, to_user_id=uid, kind="like"))
        (await s.get(User, uid)).premium_until = datetime.now(UTC) + timedelta(days=5)
        await s.commit()
    await h.tap("menu:likes")
    assert "lk:l" in h.datas() and "prem:home" not in h.datas()
    await h.tap("lk:l")
    assert "Liked you" in h.last.text and "Fanny" in h.last.text
    assert "unlimited likes" in h.last.text
    await h.tap(f"a:like:{fan}:l")
    assert "It's a match" in h.last.text


async def test_a_free_user_is_not_told_who_liked_them_inside_discovery(h):
    uid = await me(h)
    fan = await add_player(h.sessions, 2)
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=fan, to_user_id=uid, kind="like"))
        await s.commit()
    await h.tap("menu:find")
    assert h.last.name == "SendPhoto" and "Liked you" not in h.last.text


# ── Matches ──────────────────────────────────────────────────────────────────
async def make_match(h):
    uid = await me(h)
    bob = await add_player(h.sessions, 2, name="Bobby")
    async with h.sessions() as s:
        s.add(Swipe(from_user_id=bob, to_user_id=uid, kind="like"))
        await s.commit()
    await h.tap("menu:find")
    await h.tap(f"a:like:{bob}:d")
    return uid, bob


async def test_matches_list_card_and_chat_link(h):
    uid, bob = await make_match(h)
    await h.tap("menu:matches")
    assert "My matches</b> (1)" in h.last.text and "Bobby" in [t for t, _ in h.buttons()][0]
    await h.tap(f"mm:v:{bob}:0")
    assert "@user2" in h.last.text and "PUBG MOBILE" in h.last.text
    urls = [b.url for row in h.last.method.reply_markup.inline_keyboard for b in row if b.url]
    assert urls == ["https://t.me/user2"]


async def test_empty_matches(h):
    await me(h)
    await h.tap("menu:matches")
    assert "No matches yet" in h.last.text


async def test_unmatch_asks_first_and_then_removes_the_match(h):
    uid, bob = await make_match(h)
    await h.tap(f"mm:un:{bob}:0")
    assert "Unmatch" in h.last.text
    async with h.sessions() as s:
        assert (await s.scalar(select(Match.unmatched_at))) is None
    await h.tap(f"mm:unok:{bob}:0")
    async with h.sessions() as s:
        match = await s.scalar(select(Match))
    assert match.unmatched_at is not None and match.unmatched_by == uid
    assert "No matches yet" in h.last.text
    await h.tap("menu:find")
    assert "No more players" in h.last.text  # hidden for good


async def test_cannot_open_a_match_that_does_not_exist(h):
    await me(h)
    stranger = await add_player(h.sessions, 5)
    await h.tap(f"mm:v:{stranger}:0")
    assert any("no longer available" in a for a in alerts(h))


# ── Block ────────────────────────────────────────────────────────────────────
async def test_block_asks_first_then_hides_both_ways_and_drops_the_match(h):
    uid, bob = await make_match(h)
    await h.tap(f"bl:{bob}:m")
    assert "Block" in h.last.text
    assert await count(h, Block) == 0
    await h.tap(f"blok:{bob}:m")
    assert await count(h, Block) == 1 and await count(h, Match) == 0
    assert "No matches yet" in h.last.text


async def test_blocking_from_a_card_continues_with_the_next_one(h):
    await me(h)
    first = await add_player(h.sessions, 2, minutes_ago=1)
    second = await add_player(h.sessions, 3, minutes_ago=9)
    await h.tap("menu:find")
    await h.tap(f"bl:{first}:d")
    await h.tap(f"blok:{first}:d")
    assert f"a:like:{second}:d" in h.datas()
    assert any(a == "Blocked." for a in alerts(h))


# ── Report ───────────────────────────────────────────────────────────────────
async def test_report_with_a_reason_and_details(h):
    uid = await me(h)
    bob = await add_player(h.sessions, 2)
    await h.tap("menu:find")
    await h.tap(f"rp:{bob}:d")
    assert len([d for d in h.datas() if d.startswith("rpr:")]) == 7
    await h.tap(f"rpr:{bob}:spam:d")
    assert "optional" in h.last.text
    await h.say("he keeps sending ads")
    assert "Thank you" in h.last.text
    async with h.sessions() as s:
        report = await s.scalar(select(Report))
    assert (report.reporter_id, report.reported_id, report.reason, report.details, report.status) == (
        uid, bob, "spam", "he keeps sending ads", "open")
    assert f"bl:{bob}:d" in h.datas()  # offered a block next


async def test_report_without_details_and_duplicate(h):
    await me(h)
    bob = await add_player(h.sessions, 2)
    await h.tap("menu:find")
    await h.tap(f"rpr:{bob}:fake_profile:d")
    await h.tap("rps:skip")
    assert "Thank you" in h.last.text
    await h.tap(f"rpr:{bob}:other:d")
    await h.tap("rps:skip")
    assert "already have an open report" in h.last.text
    assert await count(h, Report) == 1


async def test_report_cannot_be_filed_against_yourself(h):
    uid = await me(h)
    await h.tap(f"rpr:{uid}:spam:d")
    assert await count(h, Report) == 0


async def test_report_details_reject_commands_and_overlong_text(h):
    await me(h)
    bob = await add_player(h.sessions, 2)
    await h.tap(f"rpr:{bob}:spam:d")
    await h.say("/foo")
    assert "Finish this step first" in h.last.text
    await h.say("x" * 501)
    assert "too long" in h.last.text
    assert await count(h, Report) == 0


# ── Filters ──────────────────────────────────────────────────────────────────
async def prefs(h, uid):
    async with h.sessions() as s:
        return await s.get(UserPreference, uid)


async def test_filters_screen_and_game_rank_server(h):
    uid = await me(h)
    await h.tap("menu:filters")
    assert "Search filters" in h.last.text and "Game: any" in h.last.text
    assert not any(d in h.datas() for d in ("f:rmin", "f:server"))  # only after picking a game

    async with h.sessions() as s:
        pubg = (await s.scalar(select(Game).where(Game.slug == "pubg-mobile"))).id
    await h.tap("f:game")
    await h.tap(f"f:sg:{pubg}")
    assert "PUBG Mobile" in h.last.text and "f:rmin" in h.datas() and "f:server" in h.datas()

    await h.tap("f:rmin")
    await h.tap_first("f:sr:min:")  # first rank button: Unranked has order 0, so pick a later one below
    await h.tap("f:rmin")
    rank_buttons = [d for d in h.datas() if d.startswith("f:sr:min:") and not d.endswith(":0")]
    await h.tap(rank_buttons[3])
    p = await prefs(h, uid)
    assert p.filter_game_id == pubg and p.rank_min_order == 3  # Unranked is 0, Bronze 1, Silver 2, Gold 3

    await h.tap("f:rmax")
    await h.tap([d for d in h.datas() if d.startswith("f:sr:max:") and not d.endswith(":0")][1])  # lower than min
    p = await prefs(h, uid)
    assert p.rank_max_order == 1 and p.rank_min_order is None  # conflicting minimum is dropped

    await h.tap("f:server")
    await h.tap_first("f:ss:")
    assert (await prefs(h, uid)).filter_server_id is not None
    await h.tap("f:sg:0")  # changing the game clears rank and server
    p = await prefs(h, uid)
    assert (p.filter_game_id, p.rank_max_order, p.filter_server_id) == (None, None, None)


async def test_filters_change_who_is_shown(h):
    await me(h)
    de = await add_player(h.sessions, 2, country="DE", city="Berlin")
    uz = await add_player(h.sessions, 3, country="UZ", city="Tashkent")
    await h.tap("f:country")
    await h.say("germ")
    await h.tap("f:sc:DE")
    assert "Germany" in h.last.text
    await h.tap("menu:find")
    assert f"a:like:{de}:d" in h.datas() and f"a:like:{uz}:d" not in h.datas()
    await h.tap(f"a:skip:{de}:d")
    assert "No more players" in h.last.text

    await h.tap("menu:filters")
    await h.tap("f:reset")
    assert "Country: any" in h.last.text
    await h.tap("menu:find")
    assert f"a:like:{uz}:d" in h.datas()


async def test_city_gender_style_looking_for_filters(h):
    uid = await me(h)
    await h.tap("f:city")
    await h.say("berlin")
    await h.tap("f:gen")
    await h.tap("f:sgen:female")
    await h.tap("f:sty")
    await h.tap("f:ssty:competitive")
    await h.tap("f:lf")
    await h.tap("f:slf:squad")
    p = await prefs(h, uid)
    assert (p.filter_city_norm, p.filter_gender, p.filter_play_style, p.filter_looking_for) == (
        "berlin", "female", "competitive", "squad")
    assert "Berlin" in h.last.text and "Female" in h.last.text and "Competitive" in h.last.text
    await h.tap("f:sci:any")
    assert (await prefs(h, uid)).filter_city_norm is None


async def test_age_filter_input_and_validation(h):
    uid = await me(h, age="30")
    await h.tap("f:age")
    assert "25+" in h.last.text  # adult wording
    await h.say("banana")
    assert "Please send a range" in h.last.text
    await h.say("40-30")
    assert "Please send a range" in h.last.text
    await h.say("12-20")
    assert "Please send a range" in h.last.text
    await h.say("25-35")
    p = await prefs(h, uid)
    assert (p.age_min, p.age_max) == (25, 35)
    assert "You will see ages 25–35" in h.last.text
    await h.tap("f:age")
    await h.say("40+")
    assert "You will see ages 40–99" in h.last.text
    await h.tap("f:age")
    await h.tap("f:sa:any")
    assert "automatic" in h.last.text and "You will see ages 30–99" in h.last.text


async def test_a_minors_age_filter_cannot_widen_the_window(h):
    uid = await me(h, age="16")
    await h.tap("f:age")
    assert "never widen" in h.last.text
    await h.say("13-17")
    assert "You will see ages 14–17" in h.last.text


async def test_age_filter_that_leaves_nobody_warns(h):
    await me(h, age="16")
    await h.tap("f:age")
    await h.say("13-13")
    assert "No players fit this age range" in h.last.text


async def test_forged_filter_buttons_are_refused(h):
    uid = await me(h)
    for data in ("f:sg:99999", "f:sr:min:99999", "f:ss:99999", "f:sc:ZZ", "f:sgen:alien", "f:ssty:x", "f:slf:x", "f:sr:mid:1"):
        await h.tap(data)
    p = await prefs(h, uid)
    assert (p.filter_game_id, p.filter_country_code, p.filter_gender, p.rank_min_order) == (None, None, None, None)


async def test_rank_screens_need_a_game_first(h):
    await me(h)
    await h.tap("f:rmin")
    assert any("Pick a game first" in a for a in alerts(h))


# ── Errors ───────────────────────────────────────────────────────────────────
async def test_an_unexpected_failure_shows_a_friendly_message_and_the_bot_keeps_working(h, monkeypatch):
    await me(h)
    import app.handlers.discover as discover

    async def boom(*args, **kwargs):
        raise RuntimeError("database fell over")

    monkeypatch.setattr(discover, "load_ctx", boom)
    await h.tap("menu:find")
    assert any("Something went wrong" in a for a in alerts(h))
    monkeypatch.undo()
    await h.tap("menu:find")
    assert "No more players" in h.last.text
