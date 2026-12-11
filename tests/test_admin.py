"""Admin services: lookup, ban, age fixes, reports, premium, refunds, catalog editing, broadcasts."""

from datetime import UTC, datetime, timedelta

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import func, select

from app.db.models import (
    AdminAction, Broadcast, Game, Match, Payment, Profile, Rank, Report, Server, Swipe, User, UserPreference,
)
from app.db.seed import seed_catalog
from app.services import admin as svc
from app.services import broadcast as bc
from app.services import catalog_admin as cat
from tests.factories import Env, add_player

ADMIN = 999
YEAR = datetime.now(UTC).year


@pytest.fixture
async def env(session):
    await seed_catalog(session)
    return Env(session)


async def actions(session) -> list[str]:
    return [a.action for a in (await session.scalars(select(AdminAction).order_by(AdminAction.id))).all()]


# ── Lookup ───────────────────────────────────────────────────────────────────
async def test_find_user_by_username_telegram_id_and_internal_id(env):
    s = env.session
    uid = await add_player(env.sessions, 12345)
    assert (await svc.find_user(s, "@User12345")).id == uid
    assert (await svc.find_user(s, "user12345")).id == uid
    assert (await svc.find_user(s, "12345")).id == uid
    assert (await svc.find_user(s, f"#{uid}")).id == uid
    for bad in ("", "   ", "nobody", "99999", "#99999", "a" * 80, "'; drop table users;--", "%"):
        assert await svc.find_user(s, bad) is None


async def test_user_summary_collects_everything_for_the_card(env):
    s = env.session
    a, b = await add_player(env.sessions, 1, age=20), await add_player(env.sessions, 2, age=20)
    s.add(Report(reporter_id=b, reported_id=a, reason="spam"))
    await s.flush()
    summary = await svc.user_summary(s, a)
    assert summary.age == 20 and summary.reports_against == 1 and summary.reports_made == 0
    assert summary.games[0][0] == "PUBG Mobile"
    assert await svc.user_summary(s, 424242) is None


# ── Ban ──────────────────────────────────────────────────────────────────────
async def test_ban_blocks_the_user_removes_their_likes_and_is_logged(env):
    s = env.session
    a, b = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    s.add(Swipe(from_user_id=a, to_user_id=b, kind="like"))
    await s.flush()
    assert await svc.ban_user(s, ADMIN, a, "spamming", frozenset({ADMIN})) == "ok"
    user = await s.get(User, a)
    assert user.is_banned and user.ban_reason == "spamming" and user.banned_at is not None
    assert (await s.scalar(select(func.count()).select_from(Swipe))) == 0
    assert await actions(s) == ["ban"]
    assert await svc.ban_user(s, ADMIN, a, "again", frozenset()) == "already"
    assert await svc.ban_user(s, ADMIN, 424242, "x", frozenset()) == "missing"


async def test_an_admin_cannot_be_banned(env):
    s = env.session
    boss = await add_player(env.sessions, 77)
    assert await svc.ban_user(s, ADMIN, boss, "oops", frozenset({77})) == "protected"
    assert not (await s.get(User, boss)).is_banned


async def test_unban_restores_access(env):
    s = env.session
    a = await add_player(env.sessions, 1)
    await svc.ban_user(s, ADMIN, a, "x", frozenset())
    assert await svc.unban_user(s, ADMIN, a) == "ok"
    user = await s.get(User, a)
    assert not user.is_banned and user.ban_reason is None and user.banned_at is None
    assert await svc.unban_user(s, ADMIN, a) == "not_banned"
    assert await svc.unban_user(s, ADMIN, 424242) == "missing"


# ── Age correction ───────────────────────────────────────────────────────────
async def test_fixing_an_age_inside_the_same_group_keeps_matches(env):
    s = env.session
    a, b = await add_player(env.sessions, 1, age=16), await add_player(env.sessions, 2, age=16)
    s.add(Match(user_a_id=min(a, b), user_b_id=max(a, b)))
    s.add(Swipe(from_user_id=a, to_user_id=b, kind="like"))
    await s.flush()
    assert await svc.correct_age(s, ADMIN, a, 17) == "ok"
    assert YEAR - (await s.get(Profile, a)).birth_year == 17
    assert (await s.scalar(select(func.count()).select_from(Match))) == 1
    assert (await s.scalar(select(func.count()).select_from(Swipe))) == 1


async def test_a_minor_who_is_really_an_adult_loses_all_links_to_minors_only(env):
    s = env.session
    liar = await add_player(env.sessions, 1, age=15)
    kid = await add_player(env.sessions, 2, age=15)
    adult = await add_player(env.sessions, 3, age=25)
    s.add(Match(user_a_id=min(liar, kid), user_b_id=max(liar, kid)))
    s.add_all([Swipe(from_user_id=liar, to_user_id=kid, kind="like"), Swipe(from_user_id=kid, to_user_id=liar, kind="super"),
               Swipe(from_user_id=adult, to_user_id=kid, kind="skip")])
    await s.flush()
    assert await svc.correct_age(s, ADMIN, liar, 30) == "ok"
    assert (await s.scalar(select(func.count()).select_from(Match))) == 0
    remaining = (await s.scalars(select(Swipe))).all()
    assert [(w.from_user_id, w.to_user_id) for w in remaining] == [(adult, kid)]  # unrelated rows untouched
    log = (await s.scalar(select(AdminAction).where(AdminAction.action == "correct_age"))).details
    assert log == {"old": 15, "new": 30, "links_removed": 3}


async def test_an_adult_who_is_really_a_minor_loses_links_to_adults(env):
    s = env.session
    a = await add_player(env.sessions, 1, age=19)
    other_adult = await add_player(env.sessions, 2, age=30)
    s.add(Match(user_a_id=a, user_b_id=other_adult))
    await s.flush()
    await svc.correct_age(s, ADMIN, a, 14)
    assert (await s.scalar(select(func.count()).select_from(Match))) == 0


async def test_age_correction_rejects_bad_values_and_missing_profiles(env):
    s = env.session
    a = await add_player(env.sessions, 1)
    for bad in (0, 12, 100, -5):
        assert await svc.correct_age(s, ADMIN, a, bad) == "invalid"
    assert await svc.correct_age(s, ADMIN, 424242, 20) == "missing"


# ── Statistics ───────────────────────────────────────────────────────────────
async def test_statistics(env):
    s = env.session
    a, b, c = [await add_player(env.sessions, i, country="UZ" if i < 3 else "DE") for i in (1, 2, 3)]
    (await s.get(User, c)).is_banned = True
    (await s.get(User, a)).premium_until = datetime.now(UTC) + timedelta(days=3)
    s.add_all([Swipe(from_user_id=a, to_user_id=b, kind="super"), Swipe(from_user_id=b, to_user_id=a, kind="like"),
               Swipe(from_user_id=c, to_user_id=a, kind="skip"),
               Report(reporter_id=a, reported_id=c, reason="spam"),
               Payment(user_id=a, months=1, stars=385, telegram_charge_id="ch1", premium_until=datetime.now(UTC))])
    await s.flush()
    st = await svc.get_stats(s)
    assert (st.users, st.registered, st.banned, st.premium) == (3, 2, 1, 1)
    assert (st.likes_24h, st.super_likes_24h, st.open_reports) == (2, 1, 1)
    assert (st.payments, st.stars) == (1, 385)
    assert st.players_by_game[0] == ("PUBG Mobile", 3)
    assert dict(st.top_countries) == {"UZ": 2, "DE": 1}


# ── Reports ──────────────────────────────────────────────────────────────────
async def test_report_queue_is_oldest_first_and_wraps_around(env):
    s = env.session
    a, b, c = [await add_player(env.sessions, i) for i in (1, 2, 3)]
    r1, r2 = Report(reporter_id=a, reported_id=c, reason="spam"), Report(reporter_id=b, reported_id=c, reason="other")
    s.add_all([r1, r2])
    await s.flush()
    assert (await svc.next_open_report(s)).id == r1.id
    assert (await svc.next_open_report(s, r1.id)).id == r2.id
    assert (await svc.next_open_report(s, r2.id)).id == r1.id  # wraps
    assert await svc.open_report_count(s) == 2


async def test_actioning_a_report_closes_every_open_report_about_that_person(env):
    s = env.session
    a, b, c, d = [await add_player(env.sessions, i) for i in (1, 2, 3, 4)]
    r1, r2, other = (Report(reporter_id=a, reported_id=c, reason="spam"), Report(reporter_id=b, reported_id=c, reason="other"),
                     Report(reporter_id=a, reported_id=d, reason="spam"))
    s.add_all([r1, r2, other])
    await s.flush()
    assert await svc.resolve_reports(s, ADMIN, r1.id, "actioned", "banned") == 2
    assert [r.status for r in (r1, r2, other)] == ["actioned", "actioned", "open"]
    assert r1.reviewed_by_tg_id == ADMIN and r1.resolution_note == "banned" and r1.reviewed_at is not None
    assert await svc.resolve_reports(s, ADMIN, r1.id, "actioned") == 0  # already closed


async def test_dismissing_closes_only_that_report(env):
    s = env.session
    a, b, c = [await add_player(env.sessions, i) for i in (1, 2, 3)]
    r1, r2 = Report(reporter_id=a, reported_id=c, reason="spam"), Report(reporter_id=b, reported_id=c, reason="spam")
    s.add_all([r1, r2])
    await s.flush()
    assert await svc.resolve_reports(s, ADMIN, r1.id, "dismissed") == 1
    assert (r1.status, r2.status) == ("dismissed", "open")
    # the reporter may report the same person again once the first report is closed
    s.add(Report(reporter_id=a, reported_id=c, reason="harassment"))
    await s.flush()


# ── Premium and refunds ──────────────────────────────────────────────────────
async def test_grant_and_revoke_premium(env):
    s = env.session
    a = await add_player(env.sessions, 1)
    until = await svc.grant_premium(s, ADMIN, a, 3)
    assert until > datetime.now(UTC) + timedelta(days=85)
    until2 = await svc.grant_premium(s, ADMIN, a, 1)  # adds on top
    assert until2 > until
    assert await svc.grant_premium(s, ADMIN, a, 0) is None and await svc.grant_premium(s, ADMIN, a, 99) is None
    assert await svc.revoke_premium(s, ADMIN, a) is True
    assert (await s.get(User, a)).premium_until is None
    assert await svc.revoke_premium(s, ADMIN, a) is False


async def test_refund_takes_back_exactly_the_purchased_time(env):
    s = env.session
    a = await add_player(env.sessions, 1)
    bought_until = await svc.grant_premium(s, ADMIN, a, 4)  # 1 month bought + 3 granted earlier
    s.add(Payment(user_id=a, months=1, stars=385, telegram_charge_id="c1", premium_until=bought_until))
    await s.flush()
    pid = (await s.scalar(select(Payment.id)))
    assert await svc.mark_refunded(s, ADMIN, pid) == "ok"
    user = await s.get(User, a)
    remaining_days = (user.premium_until.replace(tzinfo=UTC) - datetime.now(UTC)).days
    assert 85 <= remaining_days <= 93  # about 3 months left
    assert (await s.get(Payment, pid)).status == "refunded"
    assert await svc.mark_refunded(s, ADMIN, pid) == "already"
    assert await svc.mark_refunded(s, ADMIN, 424242) == "missing"


async def test_refunding_the_only_purchase_ends_premium(env):
    s = env.session
    a = await add_player(env.sessions, 1)
    until = await svc.grant_premium(s, ADMIN, a, 1)
    s.add(Payment(user_id=a, months=1, stars=385, telegram_charge_id="c1", premium_until=until))
    await s.flush()
    await svc.mark_refunded(s, ADMIN, await s.scalar(select(Payment.id)))
    assert (await s.get(User, a)).premium_until is None


# ── Catalog ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("pattern", [r"\d{8,12}", r"[^#]{3,16}#[A-Za-z0-9]{3,5}", r"#[0-9A-Z]{3,12}", r"[A-Za-z0-9_]{3,20}"])
def test_normal_patterns_are_accepted(pattern):
    assert cat.check_pattern("x", pattern, "12345678" if "d" in pattern else "abc") in (None, "example_mismatch")


@pytest.mark.parametrize("pattern", [r"(a+)+", r"(\d+)*", r"(\w*)+$", r"([a-z]+){2,}"])
def test_patterns_with_a_repeat_inside_a_repeat_are_refused(pattern):
    assert cat.check_pattern("x", pattern, "aaaa") == "pattern_unsafe"


def test_pattern_checks_cover_length_syntax_and_example():
    assert cat.check_pattern("x", "", "1") == "pattern_length"
    assert cat.check_pattern("x", "a" * 121, "a") == "pattern_length"
    assert cat.check_pattern("x", "([", "1") == "pattern_invalid"
    assert cat.check_pattern("x", r"\d{3}", "12") == "example_mismatch"
    assert cat.check_pattern("x", r"\d{3}", "123") is None


def new_game(**kw):
    base = dict(name="Apex Legends", slug="apex", emoji="🔺", id_label="Origin ID", id_pattern=r"[A-Za-z0-9_\-]{3,20}", id_example="Pilot_01")
    return cat.NewGame(**{**base, **kw})


async def test_create_game_validates_and_starts_switched_off(env):
    s = env.session
    code, game = await cat.create_game(s, ADMIN, new_game())
    assert code == "ok" and game.is_active is False and game.sort_order > 120
    assert [r.name for r in await cat.items(s, "r", game.id)] == ["Unranked / not sure"]
    assert (await cat.create_game(s, ADMIN, new_game()))[0] == "slug_taken"
    assert (await cat.create_game(s, ADMIN, new_game(slug="apex-2")))[0] == "name_taken"
    assert (await cat.create_game(s, ADMIN, new_game(name="Other", slug="Bad Slug")))[0] == "slug_invalid"
    assert (await cat.create_game(s, ADMIN, new_game(name="Other", slug="other", id_pattern="(a+)+", id_example="aa")))[0] == "pattern_unsafe"
    assert (await cat.create_game(s, ADMIN, new_game(name="Other", slug="other", id_example="!!")))[0] == "example_mismatch"
    assert (await s.scalar(select(func.count()).select_from(Game))) == 13


async def test_a_new_game_can_be_switched_on_only_after_it_has_a_server(env):
    s = env.session
    _, game = await cat.create_game(s, ADMIN, new_game())
    assert await cat.toggle_game(s, ADMIN, game.id) == "needs_items"
    assert await cat.add_items(s, ADMIN, "s", game.id, "Europe\nAsia") == (["Europe", "Asia"], [])
    assert await cat.toggle_game(s, ADMIN, game.id) == "ok"
    assert (await s.get(Game, game.id)).is_active is True


async def test_the_last_active_game_cannot_be_switched_off(env):
    s = env.session
    games = await cat.all_games(s)
    for g in games[:-1]:
        assert await cat.toggle_game(s, ADMIN, g.id) == "ok"
    assert await cat.toggle_game(s, ADMIN, games[-1].id) == "last_active"


async def test_edit_game_fields(env):
    s = env.session
    g = (await cat.all_games(s))[0]
    assert await cat.edit_game(s, ADMIN, g.id, "name", "PUBG M") == "ok"
    assert await cat.edit_game(s, ADMIN, g.id, "name", "Valorant") == "name_taken"
    assert await cat.edit_game(s, ADMIN, g.id, "name", "x") == "name_invalid"
    assert await cat.edit_game(s, ADMIN, g.id, "emoji", "ab") == "emoji_invalid"
    assert await cat.edit_game(s, ADMIN, g.id, "emoji", "🎯") == "ok"
    assert await cat.edit_game(s, ADMIN, g.id, "id_label", "Player") == "ok"
    assert await cat.edit_game(s, ADMIN, g.id, "id_example", "abc") == "example_mismatch"
    assert await cat.edit_game(s, ADMIN, g.id, "id_pattern", r"\d{4,6}") == "example_mismatch"  # old example no longer fits
    assert await cat.edit_game(s, ADMIN, g.id, "id_pattern", "\\d{4,6}\n123456") == "ok"
    assert (g.id_pattern, g.id_example, g.name, g.emoji) == (r"\d{4,6}", "123456", "PUBG M", "🎯")
    assert await cat.edit_game(s, ADMIN, g.id, "bogus", "x") == "missing"


async def test_move_game_swaps_neighbours(env):
    s = env.session
    first, second = (await cat.all_games(s))[:2]
    assert await cat.move_game(s, ADMIN, first.id, "down") is True
    assert [g.id for g in (await cat.all_games(s))[:2]] == [second.id, first.id]
    assert await cat.move_game(s, ADMIN, first.id, "up") is True
    assert await cat.move_game(s, ADMIN, (await cat.all_games(s))[0].id, "up") is False  # already first
    assert await cat.move_game(s, ADMIN, first.id, "sideways") is False


async def test_adding_ranks_skips_duplicates_and_junk(env):
    s = env.session
    g = (await cat.all_games(s))[0]
    added, skipped = await cat.add_items(s, ADMIN, "r", g.id, "Legend\n bronze \n\nGrand Master\n" + "x" * 80)
    assert added == ["Legend", "Grand Master"] and "Bronze" not in added
    assert len(skipped) == 2
    ranks = await cat.items(s, "r", g.id)
    assert [r.name for r in ranks][-2:] == ["Legend", "Grand Master"]
    assert [r.sort_order for r in ranks] == sorted(r.sort_order for r in ranks)


async def test_changing_ranks_clears_saved_rank_filters_for_that_game_only(env):
    s = env.session
    me = await add_player(env.sessions, 1)
    pubg = (await cat.all_games(s))[0]
    other = (await cat.all_games(s))[1]
    prefs = await s.get(UserPreference, me)
    prefs.filter_game_id, prefs.rank_min_order, prefs.rank_max_order = pubg.id, 2, 5
    await s.flush()
    ranks = await cat.items(s, "r", pubg.id)
    assert await cat.move_item(s, ADMIN, "r", ranks[3].id, "up") is True
    assert (prefs.rank_min_order, prefs.rank_max_order) == (None, None)

    prefs.rank_min_order = 2
    await s.flush()
    await cat.add_items(s, ADMIN, "r", other.id, "Top")  # another game: untouched
    assert prefs.rank_min_order == 2
    await cat.toggle_item(s, ADMIN, "r", ranks[2].id)
    assert prefs.rank_min_order is None


async def test_rank_and_server_rename_toggle_and_the_last_active_guard(env):
    s = env.session
    g = (await cat.all_games(s))[0]
    servers = await cat.items(s, "s", g.id)
    assert await cat.rename_item(s, ADMIN, "s", servers[0].id, "Asia Pacific") == "ok"
    assert await cat.rename_item(s, ADMIN, "s", servers[0].id, servers[1].name.upper()) == "item_taken"
    assert await cat.rename_item(s, ADMIN, "s", servers[0].id, "") == "name_invalid"
    for sv in servers[:-1]:
        assert await cat.toggle_item(s, ADMIN, "s", sv.id) == "ok"
    assert await cat.toggle_item(s, ADMIN, "s", servers[-1].id) == "last_active"
    assert await cat.toggle_item(s, ADMIN, "s", servers[0].id) == "ok"  # switching back on is always fine


async def test_every_catalog_change_is_in_the_audit_log(env):
    s = env.session
    g = (await cat.all_games(s))[0]
    await cat.edit_game(s, ADMIN, g.id, "name", "Renamed")
    await cat.add_items(s, ADMIN, "s", g.id, "Moon")
    await cat.move_game(s, ADMIN, g.id, "down")
    assert await actions(s) == ["game_edit", "server_add", "game_move"]
    assert all(a.admin_tg_id == ADMIN for a in (await s.scalars(select(AdminAction))).all())


# ── Broadcast ────────────────────────────────────────────────────────────────
class FakeBot:
    def __init__(self, fail=(), retry_once=()):
        self.sent: list[tuple[int, str, object]] = []
        self.fail, self.retry_once, self._retried = set(fail), set(retry_once), set()

    async def send_message(self, chat_id, text, parse_mode="unset"):
        if chat_id in self.fail:
            raise TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user")
        if chat_id in self.retry_once and chat_id not in self._retried:
            self._retried.add(chat_id)
            raise TelegramRetryAfter(method=None, message="Too Many Requests", retry_after=1)
        self.sent.append((chat_id, text, parse_mode))


async def no_sleep(_: float) -> None:
    return None


@pytest.fixture
def sessions(env):
    return env.sessions


async def test_audience_counts_skip_banned_deleted_and_unregistered(env):
    s = env.session
    ids = [await add_player(env.sessions, i) for i in range(1, 7)]
    (await s.get(User, ids[0])).premium_until = datetime.now(UTC) + timedelta(days=5)
    (await s.get(User, ids[1])).premium_until = datetime.now(UTC) - timedelta(days=5)  # expired
    (await s.get(User, ids[2])).is_banned = True
    (await s.get(User, ids[3])).deleted_at = datetime.now(UTC)
    (await s.get(User, ids[4])).is_registered = False
    await s.flush()
    assert (await bc.count_audience(s, "all"), await bc.count_audience(s, "premium"), await bc.count_audience(s, "free")) == (3, 1, 2)
    assert await bc.count_audience(s, "bogus") == 0


async def test_create_broadcast_checks_text_audience_and_one_at_a_time(env):
    s = env.session
    await add_player(env.sessions, 1)
    assert await bc.create_broadcast(s, ADMIN, "  ", "all") is None
    assert await bc.create_broadcast(s, ADMIN, "x" * (bc.MAX_TEXT + 1), "all") is None
    assert await bc.create_broadcast(s, ADMIN, "hi", "nobody") is None
    first = await bc.create_broadcast(s, ADMIN, "hi", "all")
    assert first.total == 1 and first.status == "pending"
    assert await bc.create_broadcast(s, ADMIN, "again", "all") is None  # first one still pending
    assert await bc.cancel_broadcast(s, ADMIN, first.id) is True
    assert await bc.cancel_broadcast(s, ADMIN, first.id) is False
    assert await bc.create_broadcast(s, ADMIN, "again", "all") is not None


async def test_run_broadcast_sends_plain_text_counts_failures_and_retries(env):
    s = env.session
    ids = [await add_player(env.sessions, i) for i in (1, 2, 3, 4)]
    b = await bc.create_broadcast(s, ADMIN, "<b>hello</b> & bye", "all")
    await s.commit()
    bot = FakeBot(fail={3}, retry_once={2})
    await bc.run_broadcast(bot, env.sessions, b.id, "all", sleep=no_sleep)
    row = await s.get(Broadcast, b.id)
    await s.refresh(row)
    assert (row.status, row.sent, row.failed, row.total) == ("done", 3, 1, 4)
    assert row.finished_at is not None
    assert sorted(c for c, _, _ in bot.sent) == [1, 2, 4]
    assert all(text == "<b>hello</b> & bye" and mode is None for _, text, mode in bot.sent)  # no formatting applied
    assert ids  # all four were real users


async def test_run_broadcast_only_reaches_its_audience(env):
    s = env.session
    free, vip = await add_player(env.sessions, 1), await add_player(env.sessions, 2)
    (await s.get(User, vip)).premium_until = datetime.now(UTC) + timedelta(days=5)
    b = await bc.create_broadcast(s, ADMIN, "vip news", "premium")
    await s.commit()
    bot = FakeBot()
    await bc.run_broadcast(bot, env.sessions, b.id, "premium", sleep=no_sleep)
    assert [c for c, _, _ in bot.sent] == [2]
    assert free


async def test_a_cancelled_broadcast_stops_and_stays_failed(env):
    s = env.session
    for i in range(1, 6):
        await add_player(env.sessions, i)
    b = await bc.create_broadcast(s, ADMIN, "hello", "all")
    await s.commit()

    class CancellingBot(FakeBot):
        async def send_message(self, chat_id, text, parse_mode="unset"):
            await super().send_message(chat_id, text, parse_mode)
            if len(self.sent) == 2:
                await bc.cancel_broadcast(s, ADMIN, b.id)
                await s.commit()

    old_batch, bc.BATCH = bc.BATCH, 2
    try:
        bot = CancellingBot()
        await bc.run_broadcast(bot, env.sessions, b.id, "all", sleep=no_sleep)
    finally:
        bc.BATCH = old_batch
    row = await s.get(Broadcast, b.id)
    await s.refresh(row)
    assert row.status == "failed" and row.sent == 2 and len(bot.sent) == 2


async def test_a_broadcast_runs_only_once(env):
    s = env.session
    await add_player(env.sessions, 1)
    b = await bc.create_broadcast(s, ADMIN, "hello", "all")
    await s.commit()
    bot = FakeBot()
    await bc.run_broadcast(bot, env.sessions, b.id, "all", sleep=no_sleep)
    await bc.run_broadcast(bot, env.sessions, b.id, "all", sleep=no_sleep)  # e.g. a duplicate task
    assert len(bot.sent) == 1


async def test_interrupted_broadcasts_are_marked_failed_at_startup(env):
    s = env.session
    s.add_all([Broadcast(admin_tg_id=1, text="a", status="sending"), Broadcast(admin_tg_id=1, text="b", status="pending"),
               Broadcast(admin_tg_id=1, text="c", status="done")])
    await s.commit()
    assert await bc.mark_interrupted(env.sessions) == 2
    statuses = sorted(b.status for b in (await s.scalars(select(Broadcast))).all())
    assert statuses == ["done", "failed", "failed"]
