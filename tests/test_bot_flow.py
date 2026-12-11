from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.db.models import Game, Payment, Profile, Rank, Server, User, UserGame
from tests.harness import make_harness


@pytest_asyncio.fixture
async def h():
    harness = await make_harness()
    yield harness
    await harness.engine.dispose()


async def game_id(h, slug):
    async with h.sessions() as s:
        return await s.scalar(select(Game.id).where(Game.slug == slug))


async def register(h, *, uid=1, username="alex", age="17", slug="pubg-mobile", pid="5123456789", bio="Looking for a duo"):
    """Walk through the whole registration with button taps and typed answers."""
    kw = {"uid": uid, "username": username}
    await h.say("/start", **kw)
    await h.tap("reg:begin", **kw)
    await h.tap("name:use", **kw)
    await h.tap("country:UZ", **kw)
    await h.say("tashkent", **kw)
    await h.say(age, **kw)
    await h.tap("age:ok", **kw)
    await h.tap("gender:skip", **kw)
    await h.say(photo=True, **kw)
    await h.tap(f"games:toggle:{await game_id(h, slug)}", **kw)
    await h.tap("games:done", **kw)
    await h.say(pid, **kw)
    await h.tap_first("rank:", **kw)
    await h.tap_first("server:", **kw)
    await h.say(bio, **kw)
    await h.tap("look:duo", **kw)
    await h.tap("style:casual", **kw)


async def get_user(h, uid=1):
    async with h.sessions() as s:
        return await s.scalar(select(User).where(User.tg_id == uid))


# ── start and registration ───────────────────────────────────────────────────
async def test_new_user_sees_welcome_and_start_button(h):
    await h.say("/start")
    assert "Welcome to GamerMeet" in h.last.text
    assert "reg:begin" in h.datas()


async def test_full_registration_creates_profile_and_game(h):
    await register(h)
    assert "Your profile is ready" in h.last.text
    assert "no Telegram @username" not in h.last.text

    user = await get_user(h)
    assert user.is_registered
    async with h.sessions() as s:
        profile = await s.get(Profile, user.id)
        entries = (await s.scalars(select(UserGame).where(UserGame.user_id == user.id))).all()
    assert profile.display_name == "Alex"
    assert profile.country_code == "UZ" and profile.city == "Tashkent" and profile.city_norm == "tashkent"
    assert profile.birth_year == datetime.now(UTC).year - 17
    assert profile.gender is None and profile.bio == "Looking for a duo"
    assert (profile.looking_for, profile.play_style, profile.photo_file_id) == ("duo", "casual", "PHOTO1")
    assert len(entries) == 1 and entries[0].player_id == "5123456789" and entries[0].is_primary


async def test_registration_warns_when_user_has_no_username(h):
    await register(h, username=None)
    assert "no Telegram @username" in h.last.text


async def test_two_games_each_get_their_own_questions(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")
    await h.tap("country:DE")
    await h.say("Berlin")
    await h.say("25")
    await h.tap("age:ok")
    await h.tap("gender:male")
    await h.say(photo=True)
    await h.tap(f"games:toggle:{await game_id(h, 'valorant')}")
    await h.tap(f"games:toggle:{await game_id(h, 'brawl-stars')}")
    await h.tap("games:done")
    assert "Riot ID" in h.last.text
    await h.say("Player #EUW1")
    await h.tap_first("rank:")
    await h.tap_first("server:")
    assert "Player Tag" in h.last.text  # now asks for the second game
    await h.say("2pp0q8l")
    await h.tap_first("rank:")
    await h.tap_first("server:")
    await h.say("hi there")
    await h.tap("look:squad")
    await h.tap("style:competitive")
    async with h.sessions() as s:
        ids = sorted((await s.scalars(select(UserGame.player_id))).all())
    assert ids == ["#2PP0Q8L", "Player#EUW1"]


# ── validation ───────────────────────────────────────────────────────────────
async def test_age_validation(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("abc")
    assert "send your age as a number" in h.last.text
    await h.say("12")
    assert "at least 13" in h.last.text
    await h.say("13")
    assert "13</b> years old" in h.last.text


async def test_age_can_be_corrected_before_it_is_locked(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("40")
    await h.tap("age:redo")
    assert "How old are you" in h.last.text
    await h.say("30")
    assert "30</b>" in h.last.text


async def test_bio_and_name_refuse_links_and_contacts(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.say("call +998 90 123 45 67")
    assert "links, @usernames or phone numbers" in h.last.text
    await h.say("Cool Name")
    assert "Which country" in h.last.text
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("20")
    await h.tap("age:ok")
    await h.tap("gender:skip")
    await h.say(photo=True)
    await h.tap(f"games:toggle:{await game_id(h, 'pubg-mobile')}")
    await h.tap("games:done")
    await h.say("5123456789")
    await h.tap_first("rank:")
    await h.tap_first("server:")
    await h.say("add me @someone or t.me/x")
    assert "links, @usernames or phone numbers" in h.last.text


async def test_invalid_player_id_is_rejected(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("20")
    await h.tap("age:ok")
    await h.tap("gender:skip")
    await h.say(photo=True)
    await h.tap(f"games:toggle:{await game_id(h, 'pubg-mobile')}")
    await h.tap("games:done")
    await h.say("not an id")
    assert "doesn't look like a valid Character ID" in h.last.text


async def test_same_player_id_cannot_be_used_by_two_accounts(h):
    await register(h, uid=1, username="alex")
    await h.say("/start", uid=2, username="bob")
    await h.tap("reg:begin", uid=2, username="bob")
    await h.tap("name:use", uid=2, username="bob")
    await h.tap("country:UZ", uid=2, username="bob")
    await h.say("Tashkent", uid=2, username="bob")
    await h.say("20", uid=2, username="bob")
    await h.tap("age:ok", uid=2, username="bob")
    await h.tap("gender:skip", uid=2, username="bob")
    await h.say(photo=True, uid=2, username="bob")
    await h.tap(f"games:toggle:{await game_id(h, 'pubg-mobile')}", uid=2, username="bob")
    await h.tap("games:done", uid=2, username="bob")
    await h.say("5123456789", uid=2, username="bob")
    assert "already linked to another GamerMeet account" in h.last.text


async def test_must_pick_a_game_before_continuing(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")
    await h.tap("country:UZ")
    await h.say("Tashkent")
    await h.say("20")
    await h.tap("age:ok")
    await h.tap("gender:skip")
    await h.say(photo=True)
    await h.tap("games:done")
    alerts = [s for s in h.fake.sent if s.name == "AnswerCallbackQuery" and "at least one game" in s.text]
    assert alerts


async def test_country_can_be_typed(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.tap("name:use")
    await h.say("germ")
    assert "country:DE" in h.datas()
    await h.say("zzzzzz")
    assert "couldn't find that country" in h.last.text


async def test_command_in_the_middle_of_a_step_is_not_taken_as_an_answer(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.say("/foo")
    assert "Finish this step first" in h.last.text


# ── profile, edit, games ─────────────────────────────────────────────────────
async def test_my_profile_shows_card_in_the_spec_format(h):
    await register(h)
    await h.tap("prof:view")
    card = h.last.text
    assert "PUBG MOBILE" in card
    assert "👤 Alex, 17" in card
    assert "Uzbekistan" in card and "Tashkent" in card
    assert "🆔 Character ID: <code>5123456789</code>" in card
    assert "“Looking for a duo”" in card


async def test_card_escapes_html_in_user_text(h):
    await register(h, bio="<b>bold</b> & <i>x</i>")
    await h.tap("prof:view")
    assert "&lt;b&gt;bold&lt;/b&gt; &amp;" in h.last.text


async def test_hide_age_removes_it_from_the_card(h):
    await register(h)
    await h.tap("set:age")
    await h.tap("prof:view")
    assert "👤 Alex\n" in h.last.text and "Alex, 17" not in h.last.text


async def test_edit_name(h):
    await register(h)
    await h.tap("ed:name")
    await h.say("Nova")
    async with h.sessions() as s:
        assert (await s.scalar(select(Profile.display_name))) == "Nova"


async def test_edit_location_runs_country_then_city(h):
    await register(h)
    await h.tap("ed:location")
    await h.tap("country:TR")
    await h.say("istanbul")
    async with h.sessions() as s:
        profile = (await s.scalars(select(Profile))).one()
    assert (profile.country_code, profile.city) == ("TR", "Istanbul")


async def test_cancel_returns_to_profile_without_changes(h):
    await register(h)
    await h.tap("ed:name")
    await h.tap("flow:cancel")
    async with h.sessions() as s:
        assert (await s.scalar(select(Profile.display_name))) == "Alex"
    assert any(s.name == "SendPhoto" for s in h.fake.sent[-3:])


async def test_add_a_second_game_then_cannot_remove_the_last(h):
    await register(h)
    valorant, pubg = await game_id(h, "valorant"), await game_id(h, "pubg-mobile")
    await h.tap("mg:add")
    assert f"games:toggle:{pubg}" not in h.datas()  # the game already owned is not offered again
    assert f"games:toggle:{valorant}" in h.datas()
    await h.tap(f"games:toggle:{valorant}")
    await h.tap("games:done")
    await h.say("Gamer#1234")
    await h.tap_first("rank:")
    await h.tap_first("server:")
    async with h.sessions() as s:
        assert (await s.scalar(select(func.count()).select_from(UserGame))) == 2

    await h.tap(f"mg:del:{pubg}")
    await h.tap(f"mg:delok:{pubg}")
    async with h.sessions() as s:
        remaining = (await s.scalars(select(UserGame))).all()
    assert len(remaining) == 1 and remaining[0].game_id == valorant and remaining[0].is_primary

    await h.tap(f"mg:del:{valorant}")  # the last one
    assert any("at least one game" in s.text for s in h.fake.sent if s.name == "AnswerCallbackQuery")


async def test_edit_an_existing_game_replaces_its_id(h):
    await register(h)
    pubg = await game_id(h, "pubg-mobile")
    await h.tap(f"mg:edit:{pubg}")
    assert "Character ID" in h.last.text
    await h.say("5999999999")
    await h.tap_first("rank:")
    await h.tap_first("server:")
    async with h.sessions() as s:
        entry = (await s.scalars(select(UserGame))).one()
    assert entry.player_id == "5999999999"


# ── settings ─────────────────────────────────────────────────────────────────
async def test_hide_profile_toggle(h):
    await register(h)
    await h.tap("set:vis")
    async with h.sessions() as s:
        assert (await s.scalar(select(Profile.is_visible))) is False
    await h.tap("set:vis")
    async with h.sessions() as s:
        assert (await s.scalar(select(Profile.is_visible))) is True


async def test_delete_account_erases_personal_data_and_frees_ids(h):
    await register(h)
    await h.tap("set:del")
    assert "cannot be undone" in h.last.text
    await h.tap("set:delok")
    user = await get_user(h)
    assert user.is_registered is False and user.deleted_at is not None
    async with h.sessions() as s:
        assert (await s.scalar(select(func.count()).select_from(Profile))) == 0
        assert (await s.scalar(select(func.count()).select_from(UserGame))) == 0
    assert "reg:begin" in h.datas()


async def test_deleted_user_can_register_again(h):
    await register(h)
    await h.tap("set:del")
    await h.tap("set:delok")
    await register(h)
    user = await get_user(h)
    assert user.is_registered and user.deleted_at is None


async def test_banned_user_is_stopped(h):
    await register(h)
    async with h.sessions() as s:
        u = await s.scalar(select(User))
        u.is_banned, u.ban_reason = True, "spam"
        await s.commit()
    await h.say("/start")
    assert "suspended" in h.last.text and "spam" in h.last.text
    await h.tap("prof:view")
    assert "suspended" in h.last.text


async def test_menu_and_stale_buttons(h):
    await register(h)
    await h.tap("menu:main")
    assert "What do you want to do?" in h.last.text
    await h.tap("menu:find")
    assert "No more players" in h.last.text  # nobody else is registered yet
    await h.tap("totally:unknown")
    assert any("expired" in s.text for s in h.fake.sent if s.name == "AnswerCallbackQuery")


async def test_unregistered_user_cannot_open_menu_screens(h):
    await h.say("/start")
    await h.tap("prof:view")
    assert "Welcome to GamerMeet" in h.last.text


async def test_help_mentions_age_groups_and_limits(h):
    await register(h)
    await h.tap("menu:help")
    assert "Under 18" in h.last.text and "10 likes and 1 super like" in h.last.text


async def test_flow_state_is_cleared_by_cancel_command(h):
    await h.say("/start")
    await h.tap("reg:begin")
    await h.say("/cancel")
    assert "Welcome to GamerMeet" in h.last.text


# ── premium and Stars ────────────────────────────────────────────────────────
async def test_premium_screen_lists_plans_with_discounts(h):
    await register(h)
    await h.tap("prem:home")
    labels = [text for text, _ in h.buttons()]
    assert "1 month — 385 ⭐" in labels
    assert "3 months — 1097 ⭐ (−5%)" in labels
    assert "6 months — 2079 ⭐ (−10%)" in labels
    assert "12 months — 3927 ⭐ (−15%)" in labels


async def test_buying_sends_a_stars_invoice(h):
    await register(h)
    await h.tap("prem:buy:3")
    invoice = next(m for m in h.fake.all_methods if type(m).__name__ == "SendInvoice")
    assert invoice.currency == "XTR" and invoice.provider_token == ""
    assert invoice.prices[0].amount == 1097 and invoice.payload == "premium:3"


async def test_pre_checkout_accepts_only_the_right_price(h):
    await register(h)
    assert (await h.pre_checkout(payload="premium:3", amount=1097)).ok is True
    assert (await h.pre_checkout(payload="premium:3", amount=1)).ok is False
    assert (await h.pre_checkout(payload="premium:99", amount=1097)).ok is False
    assert (await h.pre_checkout(payload="premium:3", amount=1097, currency="USD")).ok is False


async def test_payment_grants_premium_once(h):
    await register(h)
    await h.feed_payment(payload="premium:3", amount=1097, charge_id="charge-1")
    user = await get_user(h)
    assert user.premium_until is not None
    first_until = user.premium_until
    assert "Premium is active until" in h.last.text

    await h.feed_payment(payload="premium:3", amount=1097, charge_id="charge-1")  # duplicate delivery
    user = await get_user(h)
    assert user.premium_until == first_until
    async with h.sessions() as s:
        assert (await s.scalar(select(func.count()).select_from(Payment))) == 1


async def test_second_purchase_adds_time(h):
    await register(h)
    await h.feed_payment(payload="premium:1", amount=385, charge_id="c1")
    one = (await get_user(h)).premium_until
    await h.feed_payment(payload="premium:1", amount=385, charge_id="c2")
    two = (await get_user(h)).premium_until
    assert two > one
    await h.tap("prem:home")
    assert "Premium is active until" in h.last.text


async def test_unrecognised_payment_grants_nothing_and_asks_to_contact_admin(h):
    await register(h)
    await h.feed_payment(payload="mystery", amount=50, charge_id="c9")
    assert (await get_user(h)).premium_until is None
    assert "contact the admin" in h.last.text


# ── anti-spam ────────────────────────────────────────────────────────────────
async def test_too_many_taps_are_throttled():
    h = await make_harness(actions_per_10s=3)
    try:
        await h.say("/start")
        for _ in range(6):
            await h.tap("lang:pick")
        assert any("Slow down" in s.text for s in h.fake.sent)
    finally:
        await h.engine.dispose()
