"""The admin panel, driven through the real dispatcher the way an admin would use it."""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import func, select

from app.db.models import AdminAction, Game, Match, Payment, Profile, Rank, Report, Server, Swipe, User
from app.services import broadcast as bc
from tests.factories import add_player
from tests.harness import make_harness

ADMIN = 1  # the harness user "alex" is the admin; he never registers a profile


@pytest_asyncio.fixture
async def h():
    harness = await make_harness(admin_ids=str(ADMIN))
    yield harness
    await harness.engine.dispose()


def alerts(h):
    return [s.text for s in h.fake.sent if s.name == "AnswerCallbackQuery"]


async def count(h, model, *where):
    async with h.sessions() as s:
        return await s.scalar(select(func.count()).select_from(model).where(*where))


def sent_to(h, chat_id, name="SendMessage"):
    return [m for m in h.fake.all_methods if getattr(m, "chat_id", None) == chat_id and type(m).__name__ == name]


async def user_row(h, uid):
    async with h.sessions() as s:
        return await s.get(User, uid)


# ── Access ───────────────────────────────────────────────────────────────────
async def test_admin_command_opens_the_panel_without_a_profile(h):
    await h.say("/admin")
    assert "Admin panel" in h.last.text
    for data in ("ad:stats", "ad:u", "ad:rp", "ad:g", "ad:b", "ad:log"):
        assert data in h.datas()


async def test_a_normal_user_gets_nothing_from_the_admin_command_or_forged_buttons(h):
    uid = await add_player(h.sessions, 2)
    before = len(h.fake.sent)
    await h.say("/admin", uid=2, username="user2")
    assert all("Admin panel" not in s.text for s in h.fake.sent[before:])
    for data in ("ad:home", "ad:stats", "ad:log", "ad:g:1", "ad:ban:1", "ad:banok", "ad:refok:1", "ad:bgo", "ad:gt:1", "ad:pg:1:12"):
        await h.tap(data, uid=2, username="user2")
    assert not any(t in " ".join(s.text for s in h.fake.sent) for t in ("Statistics", "Audit", "Banned"))
    assert await count(h, AdminAction) == 0
    assert (await user_row(h, 1)) is None or not (await user_row(h, 1)).is_banned


async def test_admin_rights_come_only_from_the_settings_list(h):
    await add_player(h.sessions, 2)
    await h.say("/admin", uid=2, username="user2")
    assert "Admin panel" not in h.last.text


async def test_panel_state_is_cleared_by_admin_and_cancel(h):
    await h.say("/admin")
    await h.tap("ad:u")
    await h.say("/admin")
    assert "Admin panel" in h.last.text
    await h.tap("ad:u")
    await h.say("/cancel")
    await h.say("somebody")  # no longer treated as a lookup
    assert "No user found" not in h.last.text


# ── Statistics and log ───────────────────────────────────────────────────────
async def test_statistics_screen(h):
    await add_player(h.sessions, 2)
    await add_player(h.sessions, 3, country="DE")
    await h.tap("ad:stats")
    assert "Statistics" in h.last.text and "PUBG Mobile: 2" in h.last.text
    assert "Users: 3 (registered and active: 2)" in h.last.text  # the admin has a user row too


async def test_audit_log_lists_actions(h):
    uid = await add_player(h.sessions, 2)
    await h.tap("ad:log")
    assert "Nothing yet" in h.last.text
    await h.tap(f"ad:pg:{uid}:3")
    await h.tap("ad:log")
    assert "grant_premium" in h.last.text and "user#" in h.last.text


# ── Users ────────────────────────────────────────────────────────────────────
async def test_find_a_user_and_see_the_card_with_their_photo(h):
    uid = await add_player(h.sessions, 2, name="Bobby", age=22)
    await h.tap("ad:u")
    await h.say("nobody-here")
    assert "No user found" in h.last.text  # stays waiting
    await h.say("@User2")
    assert h.last.name == "SendPhoto" and h.last.method.photo == "PHOTO2"
    assert "Bobby, 22" in h.last.text and "Telegram ID" in h.last.text and "PUBG Mobile" in h.last.text
    assert {f"ad:ban:{uid}", f"ad:age:{uid}", f"ad:prem:{uid}", f"ad:pay:{uid}"} <= set(h.datas())


async def test_lookup_by_telegram_id_and_internal_id(h):
    uid = await add_player(h.sessions, 4242)
    for query in ("4242", f"#{uid}"):
        await h.tap("ad:u")
        await h.say(query)
        assert f"#{uid}" in h.last.text


async def test_ban_flow_asks_for_a_reason_then_confirms(h):
    uid = await add_player(h.sessions, 2)
    await h.tap(f"ad:ban:{uid}")
    await h.say("x")
    assert "3 to 300" in h.last.text or "must be 3" in h.last.text
    await h.say("sends spam links")
    assert "Ban user" in h.last.text and "sends spam links" in h.last.text
    assert not (await user_row(h, uid)).is_banned  # nothing happens until the second tap
    await h.tap("ad:banok")
    assert (await user_row(h, uid)).is_banned
    assert "Banned" in h.last.text and f"ad:unban:{uid}" in h.datas()
    # the banned person is stopped everywhere and told why
    await h.tap("menu:find", uid=2, username="user2")
    assert "sends spam links" in h.last.text


async def test_ban_confirmation_without_a_pending_ban_does_nothing(h):
    uid = await add_player(h.sessions, 2)
    await h.tap("ad:banok")
    assert not (await user_row(h, uid)).is_banned


async def test_cancel_during_ban_leaves_the_user_alone(h):
    uid = await add_player(h.sessions, 2)
    await h.tap(f"ad:ban:{uid}")
    await h.tap(f"ad:u:{uid}")  # the Cancel button
    await h.say("some reason")
    assert not (await user_row(h, uid)).is_banned


async def test_an_admin_cannot_ban_another_admin_or_themselves(h):
    boss = await add_player(h.sessions, 77)
    h.settings.admin_ids = f"{ADMIN},77"
    await h.tap(f"ad:ban:{boss}")
    await h.say("testing")
    await h.tap("ad:banok")
    assert any("cannot ban an admin" in a for a in alerts(h))
    assert not (await user_row(h, boss)).is_banned


async def test_unban(h):
    uid = await add_player(h.sessions, 2, banned=True)
    await h.tap(f"ad:u:{uid}")
    assert "banned" in h.last.text.lower() and f"ad:unban:{uid}" in h.datas()
    await h.tap(f"ad:unban:{uid}")
    assert "Unbanned" in h.last.text and not (await user_row(h, uid)).is_banned


async def test_fix_age_across_the_adult_line_removes_the_links(h):
    kid, liar = await add_player(h.sessions, 2, age=15), await add_player(h.sessions, 3, age=15)
    async with h.sessions() as s:
        s.add(Match(user_a_id=kid, user_b_id=liar))
        s.add(Swipe(from_user_id=kid, to_user_id=liar, kind="like"))
        await s.commit()
    await h.tap(f"ad:age:{liar}")
    await h.say("banana")
    assert "whole number" in h.last.text
    await h.say("12")
    assert "whole number" in h.last.text
    await h.say("24")
    assert "Age set to 24" in h.last.text
    assert await count(h, Match) == 0 and await count(h, Swipe) == 0
    async with h.sessions() as s:
        assert datetime.now(UTC).year - (await s.get(Profile, liar)).birth_year == 24


async def test_fix_age_for_someone_without_a_profile(h):
    await h.say("hello", uid=9, username="ghost")  # creates a user row only
    async with h.sessions() as s:
        ghost = await s.scalar(select(User.id).where(User.tg_id == 9))
    await h.tap(f"ad:age:{ghost}")
    assert any("no profile" in a for a in alerts(h))


async def test_give_and_remove_premium(h):
    uid = await add_player(h.sessions, 2)
    await h.tap(f"ad:prem:{uid}")
    await h.tap(f"ad:pg:{uid}:3")
    assert "Added 3" in h.last.text
    assert (await user_row(h, uid)).premium_until is not None
    await h.tap(f"ad:pr:{uid}")
    assert "Premium removed" in h.last.text and (await user_row(h, uid)).premium_until is None
    await h.tap(f"ad:pr:{uid}")
    assert "no active premium" in h.last.text
    await h.tap(f"ad:pg:{uid}:99")
    assert (await user_row(h, uid)).premium_until is None


# ── Refunds ──────────────────────────────────────────────────────────────────
async def paid_user(h):
    uid = await add_player(h.sessions, 2)
    async with h.sessions() as s:
        until = datetime.now(UTC) + timedelta(days=31)
        s.add(Payment(user_id=uid, months=1, stars=385, telegram_charge_id="CHARGE-1", premium_until=until))
        (await s.get(User, uid)).premium_until = until
        await s.commit()
        pid = await s.scalar(select(Payment.id))
    return uid, pid


async def test_refund_flow_asks_first_then_refunds_and_tells_the_user(h):
    uid, pid = await paid_user(h)
    await h.tap(f"ad:pay:{uid}")
    assert "385 ⭐" in h.buttons()[0][0]
    await h.tap(f"ad:payv:{pid}")
    assert "CHARGE-1" in h.last.text and f"ad:ref:{pid}" in h.datas()
    await h.tap(f"ad:ref:{pid}")
    assert "cannot be undone" in h.last.text
    refunds = [m for m in h.fake.all_methods if type(m).__name__ == "RefundStarPayment"]
    assert refunds == []  # not yet
    await h.tap(f"ad:refok:{pid}")
    refunds = [m for m in h.fake.all_methods if type(m).__name__ == "RefundStarPayment"]
    assert len(refunds) == 1 and (refunds[0].user_id, refunds[0].telegram_payment_charge_id) == (2, "CHARGE-1")
    async with h.sessions() as s:
        assert (await s.get(Payment, pid)).status == "refunded"
    assert (await user_row(h, uid)).premium_until is None
    assert any("refunded" in m.text for m in sent_to(h, 2))
    # a second tap cannot refund twice
    await h.tap(f"ad:refok:{pid}")
    assert len([m for m in h.fake.all_methods if type(m).__name__ == "RefundStarPayment"]) == 1


async def test_a_refund_telegram_refuses_changes_nothing(h):
    uid, pid = await paid_user(h)
    original = h.fake.make_request

    async def refuse(bot, method, timeout=None):
        if type(method).__name__ == "RefundStarPayment":
            raise TelegramBadRequest(method=method, message="Bad Request: CHARGE_NOT_FOUND")
        return await original(bot, method, timeout)

    h.fake.make_request = refuse
    await h.tap(f"ad:refok:{pid}")
    assert any("Telegram refused" in a for a in alerts(h))
    async with h.sessions() as s:
        assert (await s.get(Payment, pid)).status == "paid"
    assert (await user_row(h, uid)).premium_until is not None


async def test_an_already_refunded_charge_brings_our_records_up_to_date(h):
    uid, pid = await paid_user(h)
    original = h.fake.make_request

    async def already(bot, method, timeout=None):
        if type(method).__name__ == "RefundStarPayment":
            raise TelegramBadRequest(method=method, message="Bad Request: CHARGE_ALREADY_REFUNDED")
        return await original(bot, method, timeout)

    h.fake.make_request = already
    await h.tap(f"ad:refok:{pid}")
    async with h.sessions() as s:
        assert (await s.get(Payment, pid)).status == "refunded"


async def test_user_without_payments(h):
    uid = await add_player(h.sessions, 2)
    await h.tap(f"ad:pay:{uid}")
    assert "no payments" in h.last.text


# ── Reports ──────────────────────────────────────────────────────────────────
async def file_report(h, reporter, target, reason="spam", details="bad"):
    async with h.sessions() as s:
        s.add(Report(reporter_id=reporter, reported_id=target, reason=reason, details=details))
        await s.commit()


async def test_report_queue_shows_the_evidence_and_dismiss_moves_on(h):
    a, b, c = [await add_player(h.sessions, i, name=f"P{i}") for i in (2, 3, 4)]
    await file_report(h, a, c, "harassment", "insulted me")
    await file_report(h, b, c, "spam", "")
    await h.tap("ad:rp")
    assert "Report #1" in h.last.text and "open: 2" in h.last.text
    assert "Harassment" in h.last.text or "harassment" in h.last.text.lower()
    assert "insulted me" in h.last.text and "Other open reports about them: 1" in h.last.text
    assert h.last.method.photo == "PHOTO4"  # the reported player's photo
    await h.tap("ad:rpno:1")
    assert "Report #2" in h.last.text
    async with h.sessions() as s:
        assert (await s.get(Report, 1)).status == "dismissed" and (await s.get(Report, 2)).status == "open"
    await h.tap("ad:rpno:2")
    assert "No open reports" in h.last.text


async def test_banning_from_a_report_closes_all_reports_about_that_player(h):
    a, b, c = [await add_player(h.sessions, i) for i in (2, 3, 4)]
    await file_report(h, a, c)
    await file_report(h, b, c)
    await h.tap("ad:rp")
    await h.tap("ad:rpban:1")
    await h.say("confirmed spam")
    await h.tap("ad:banok")
    assert (await user_row(h, c)).is_banned
    assert await count(h, Report, Report.status == "actioned") == 2
    assert "No open reports" in h.last.text


async def test_skipping_goes_round_the_queue(h):
    a, b, c, d = [await add_player(h.sessions, i) for i in (2, 3, 4, 5)]
    await file_report(h, a, c)
    await file_report(h, b, d)
    await h.tap("ad:rp")
    assert "Report #1" in h.last.text
    await h.tap("ad:rpn:1")
    assert "Report #2" in h.last.text
    await h.tap("ad:rpn:2")
    assert "Report #1" in h.last.text


async def test_cancelling_a_ban_from_a_report_returns_to_the_same_report(h):
    a, c = await add_player(h.sessions, 2), await add_player(h.sessions, 3)
    await file_report(h, a, c)
    await h.tap("ad:rpban:1")
    await h.tap("ad:rpn:0")
    assert "Report #1" in h.last.text
    assert not (await user_row(h, c)).is_banned


async def test_report_about_a_player_who_is_already_banned_still_settles(h):
    a, c = await add_player(h.sessions, 2), await add_player(h.sessions, 3)
    await file_report(h, a, c)
    await h.tap("ad:rpban:1")
    await h.say("first reason")
    async with h.sessions() as s:
        (await s.get(User, c)).is_banned = True  # banned by someone else meanwhile
        await s.commit()
    await h.tap("ad:banok")
    assert await count(h, Report, Report.status == "open") == 0


# ── Games, ranks, servers ────────────────────────────────────────────────────
async def game_id(h, slug="pubg-mobile"):
    async with h.sessions() as s:
        return await s.scalar(select(Game.id).where(Game.slug == slug))


async def test_games_list_and_card(h):
    await h.tap("ad:g")
    assert len([d for d in h.datas() if d.startswith("ad:g:")]) == 12 and "ad:gn" in h.datas()
    gid = await game_id(h)
    await h.tap(f"ad:g:{gid}")
    assert "PUBG Mobile" in h.last.text and "Active ranks: 11" in h.last.text and "Players: 0" in h.last.text


async def test_edit_a_game_field_with_validation(h):
    gid = await game_id(h)
    await h.tap(f"ad:ge:{gid}:id_pattern")
    await h.say("([")
    assert "not a valid regular expression" in h.last.text
    await h.say("(a+)+")
    assert "repeat inside a repeat" in h.last.text
    await h.say("\\d{4,6}\n123456")
    assert "Saved" in h.last.text and "123456" in h.last.text
    await h.tap(f"ad:ge:{gid}:name")
    await h.say("Valorant")
    assert "already exists" in h.last.text
    await h.say("/foo")
    assert "Finish this step first" in h.last.text
    await h.say("PUBG M")
    assert "PUBG M" in h.last.text


async def test_forged_game_edit_buttons_are_refused(h):
    for data in ("ad:ge:999999:name", "ad:ge:1:bogus", "ad:ge:x:name", "ad:gt:999999", "ad:gm:1:sideways"):
        await h.tap(data)
    assert await count(h, AdminAction) == 0


async def test_create_a_whole_new_game_and_see_it_in_registration(h):
    await h.tap("ad:gn")
    await h.say("Apex Legends")
    await h.say("🔺")
    await h.say("Origin ID")
    await h.say("[A-Za-z0-9_]{3,20}")
    await h.say("!!")
    assert "does not match" in h.last.text
    await h.say("Pilot_01")
    assert "Game created" in h.last.text and "Apex Legends" in h.last.text
    gid = await game_id(h, "apex-legends")
    # switching on is refused until a server exists
    await h.tap(f"ad:gt:{gid}")
    assert "at least one active rank and one active server" in h.last.text
    await h.tap(f"ad:ia:s:{gid}")
    await h.say("Europe\nAsia")
    assert "Added 2" in h.last.text
    await h.tap(f"ad:ia:r:{gid}")
    await h.say("Bronze\nSilver\nBronze")
    assert "Added 2" in h.last.text and "Skipped" in h.last.text
    await h.tap(f"ad:gt:{gid}")
    assert "Status: on" in h.last.text
    from app.services.profiles import active_games

    async with h.sessions() as s:
        assert "Apex Legends" in [g.name for g in await active_games(s)]


async def test_new_game_checks_name_and_short_name_as_you_go(h):
    await h.tap("ad:gn")
    await h.say("valorant")  # same name as an existing game, whatever the case
    assert "name already exists" in h.last.text
    await h.say("Valorant!")  # a new name, but its short name "valorant" is taken
    assert "short name" in h.last.text
    await h.say("Bad Slug!")
    assert "short name needs" in h.last.text
    await h.say("valorant")
    assert "short name already exists" in h.last.text
    await h.say("valo-two")
    await h.say("🎯")
    await h.say("Riot ID")
    await h.say("[a-z]{3,8}")
    await h.say("ABC")  # does not match: asks for the example again
    assert "does not match" in h.last.text
    await h.say("abcd")
    assert "Game created" in h.last.text
    assert await game_id(h, "valo-two") is not None
    assert await count(h, Game) == 13


async def test_switch_a_game_off_and_it_disappears_from_registration_but_players_keep_it(h):
    uid = await add_player(h.sessions, 2)
    gid = await game_id(h)
    await h.tap(f"ad:gt:{gid}")
    assert "Status: off" in h.last.text
    from app.services.profiles import active_games

    async with h.sessions() as s:
        assert gid not in [g.id for g in await active_games(s)]
    # the existing player is still shown on cards and in admin, without errors
    await add_player(h.sessions, 3, game="valorant")
    await h.tap(f"ad:u:{uid}")
    assert "PUBG Mobile" in h.last.text
    await h.tap("menu:main", uid=2, username="user2")
    await h.tap("prof:view", uid=2, username="user2")
    assert h.last.name in {"SendPhoto", "SendMessage", "EditMessageText"}


async def test_rank_screens_add_rename_toggle_move(h):
    gid = await game_id(h)
    await h.tap(f"ad:i:r:{gid}")
    assert "Ranks of PUBG Mobile" in h.last.text
    assert h.buttons()[0][0].startswith("1. ✅ Unranked")
    first_rank = next(d for d in h.datas() if d.startswith("ad:iv:r:"))
    await h.tap(first_rank)
    assert "Status: on" in h.last.text and "saved rank filter" in h.last.text
    rid = int(first_rank.rsplit(":", 1)[1])
    await h.tap(f"ad:ir:r:{rid}")
    await h.say("Newbie")
    assert "Saved" in h.last.text and "Newbie" in h.last.text
    await h.tap(f"ad:ir:r:{rid}")
    await h.say("silver")
    assert "already used here" in h.last.text
    await h.tap(f"ad:it:r:{rid}")
    assert "Status: off" in h.last.text
    await h.tap(f"ad:im:r:{rid}:down")
    assert "Ranks of PUBG Mobile" in h.last.text
    async with h.sessions() as s:
        names = [r.name for r in (await s.scalars(select(Rank).where(Rank.game_id == gid).order_by(Rank.sort_order))).all()]
    assert names[1] == "Newbie" and names[0] == "Bronze"


async def test_the_last_active_server_cannot_be_switched_off(h):
    gid = await game_id(h)
    async with h.sessions() as s:
        servers = (await s.scalars(select(Server).where(Server.game_id == gid).order_by(Server.sort_order))).all()
        ids = [sv.id for sv in servers]
    for sid in ids[:-1]:
        await h.tap(f"ad:it:s:{sid}")
    await h.tap(f"ad:it:s:{ids[-1]}")
    assert "At least one must stay on" in h.last.text
    async with h.sessions() as s:
        assert (await s.get(Server, ids[-1])).is_active is True


async def test_forged_item_buttons_are_refused(h):
    for data in ("ad:iv:x:1", "ad:iv:r:999999", "ad:it:r:abc", "ad:im:r:1:diagonal", "ad:ia:r:999999", "ad:ir:s:999999", "ad:i:q:1"):
        await h.tap(data)
    assert await count(h, AdminAction) == 0


# ── Broadcast ────────────────────────────────────────────────────────────────
async def test_broadcast_end_to_end_with_a_test_message(h, monkeypatch):
    monkeypatch.setattr(bc, "SEND_PER_SECOND", 100000)
    await add_player(h.sessions, 2)
    await add_player(h.sessions, 3)
    await h.tap("ad:b")
    assert "None yet" in h.last.text
    await h.tap("ad:bn")
    await h.say("   ")
    assert "must be 1 to" in h.last.text
    await h.say("Weekend tournament! <b>join</b>")
    assert "Who should get it" in h.last.text
    assert "Everyone (2)" in " ".join(t for t, _ in h.buttons())
    await h.tap("ad:ba:all")
    assert "Preview" in h.last.text and "to 2 users" in h.last.text
    await h.tap("ad:bt")
    test = [m for m in sent_to(h, ADMIN) if "Weekend tournament" in (m.text or "")]
    assert len(test) == 1 and test[0].parse_mode is None  # plain text, as typed
    assert not sent_to(h, 2)  # nothing to users yet
    await h.tap("ad:bgo")
    assert "Broadcast #1 started" in h.last.text
    await bc.wait_for_broadcasts()
    assert [m.text for m in sent_to(h, 2)] == ["Weekend tournament! <b>join</b>"]
    assert len(sent_to(h, 3)) == 1
    async with h.sessions() as s:
        row = await s.get(bc.Broadcast, 1)
    assert (row.status, row.sent, row.failed, row.total) == ("done", 2, 0, 2)
    await h.tap("ad:b")
    assert "#1 · done · sent 2, failed 0 of 2" in h.last.text


async def test_broadcast_audience_premium_only(h, monkeypatch):
    monkeypatch.setattr(bc, "SEND_PER_SECOND", 100000)
    await add_player(h.sessions, 2)
    vip = await add_player(h.sessions, 3)
    async with h.sessions() as s:
        (await s.get(User, vip)).premium_until = datetime.now(UTC) + timedelta(days=9)
        await s.commit()
    await h.tap("ad:bn")
    await h.say("vip only")
    await h.tap("ad:ba:premium")
    await h.tap("ad:bgo")
    await bc.wait_for_broadcasts()
    assert len(sent_to(h, 3)) == 1 and not sent_to(h, 2)


async def test_second_broadcast_is_refused_while_one_is_unfinished_and_can_be_stopped(h):
    await add_player(h.sessions, 2)
    async with h.sessions() as s:
        s.add(bc.Broadcast(admin_tg_id=ADMIN, text="stuck", status="sending", total=5))
        await s.commit()
    await h.tap("ad:b")
    assert "ad:bx:1" in h.datas()
    await h.tap("ad:bn")
    await h.say("another")
    await h.tap("ad:ba:all")
    await h.tap("ad:bgo")
    assert any("still running" in a for a in alerts(h))
    await h.tap("ad:bx:1")
    assert "Stopped" in h.last.text
    await h.tap("ad:bx:1")
    assert "not running" in h.last.text


async def test_broadcast_confirm_buttons_do_nothing_without_a_draft(h):
    await add_player(h.sessions, 2)
    await h.tap("ad:bgo")
    await h.tap("ad:bt")
    await h.tap("ad:ba:all")
    assert await count(h, bc.Broadcast) == 0 and not sent_to(h, 2)


async def test_photos_and_commands_in_a_typed_step(h):
    await h.tap("ad:bn")
    await h.say(photo=True)
    assert "send text" in h.last.text.lower()
    await h.say("/start")  # /start still works: it leaves the step
    await h.say("hello")
    assert "Who should get it" not in h.last.text
