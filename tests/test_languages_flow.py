"""The bot in every language, through the real dispatcher."""

import json

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.countries import search_countries
from app.core.i18n import LOCALES_DIR, t
from app.core.languages import LANGUAGES
from app.db.models import Game, User
from tests.factories import add_player
from tests.harness import make_harness

CODES = [lang.code for lang in LANGUAGES]


@pytest_asyncio.fixture
async def h():
    harness = await make_harness()
    yield harness
    await harness.engine.dispose()


def all_text(h) -> str:
    parts = []
    for s in h.fake.sent:
        parts.append(s.text)
        parts.extend(label for row in s.markup for label, _ in row)
    return "\n".join(parts)


async def register_in(h, lang: str, *, uid: int = 1, username: str = "alex") -> None:
    kw = {"uid": uid, "username": username, "lang": lang}
    async with h.sessions() as s:
        pubg = await s.scalar(select(Game.id).where(Game.slug == "pubg-mobile"))
    await h.say("/start", **kw)
    await h.tap("reg:begin", **kw)
    await h.tap("name:use", **kw)
    await h.tap("country:UZ", **kw)
    await h.say("tashkent", **kw)
    await h.say("20", **kw)
    await h.tap("age:ok", **kw)
    await h.tap("gender:skip", **kw)
    await h.say(photo=True, **kw)
    await h.tap(f"games:toggle:{pubg}", **kw)
    await h.tap("games:done", **kw)
    await h.say("5123456789", **kw)
    await h.tap_first("rank:", **kw)
    await h.tap_first("server:", **kw)
    await h.say("hello team", **kw)
    await h.tap("look:duo", **kw)
    await h.tap("style:casual", **kw)


@pytest.mark.parametrize("code", CODES)
async def test_the_language_of_telegram_is_picked_automatically(h, code):
    await h.say("/start", lang=code)
    assert h.last.text == t(code, "welcome")
    assert (t(code, "btn.create_profile"), "reg:begin") in h.buttons()
    async with h.sessions() as s:
        assert (await s.scalar(select(User.language).where(User.tg_id == 1))) == code


async def test_regional_and_unknown_language_codes_fall_back_sensibly(h):
    await h.say("/start", lang="pt-BR", uid=11, username="b")
    assert h.last.text == t("pt", "welcome")
    await h.say("/start", lang="xx", uid=12, username="c")
    assert h.last.text == t("en", "welcome")


@pytest.mark.parametrize("code", CODES)
async def test_register_find_and_use_every_screen_in_each_language(h, code):
    await register_in(h, code)
    assert h.last.text == t(code, "reg.done")
    labels = [label for label, _ in h.buttons()]
    assert t(code, "menu.find") in labels and t(code, "menu.premium") in labels

    other = await add_player(h.sessions, 2, name="Bobby", age=21)
    await h.tap("menu:find", lang=code)
    assert h.last.name == "SendPhoto"
    assert t(code, "left.free", likes=10, supers=1) in h.last.text
    assert (t(code, "act.like"), f"a:like:{other}:d") in h.buttons()
    await h.tap(f"a:skip:{other}:d", lang=code)
    assert h.last.text == t(code, "find.empty")

    for data in ("menu:help", "prem:home", "set:home", "menu:likes", "menu:matches", "menu:filters", "f:game", "f:age", "f:gen",
                 "set:del", "prof:view", "menu:main"):
        await h.tap(data, lang=code)
    text = all_text(h)
    assert "{" not in text and "}" not in text, "an unreplaced placeholder reached the user"
    assert "Something went wrong" not in text


@pytest.mark.parametrize("code", CODES)
async def test_the_invoice_is_in_the_users_language(h, code):
    await register_in(h, code)
    await h.tap("prem:buy:3", lang=code)
    invoice = h.last.method
    assert invoice.title == t(code, "premium.invoice_title")
    assert t(code, "premium.months.3") in invoice.description
    assert invoice.currency == "XTR"


async def test_switching_language_in_settings(h):
    await register_in(h, "en")
    await h.tap("set:lang")
    assert len([d for d in h.datas() if d.startswith("setlang:")]) == 10
    await h.tap("setlang:ar")
    assert h.last.text == t("ar", "settings.title")  # Settings reopens in the new language
    await h.tap("setlang:fa", lang="ar")
    assert h.last.text == t("fa", "settings.title")
    await h.tap("setlang:en", lang="fa")
    assert h.last.text == t("en", "settings.title")
    async with h.sessions() as s:
        assert (await s.scalar(select(User.language).where(User.tg_id == 1))) == "en"
    await h.tap("setlang:xx")  # a forged button
    assert any("expired" in s.text for s in h.fake.sent if s.name == "AnswerCallbackQuery")


async def test_a_match_notification_goes_out_in_the_other_persons_language(h):
    await register_in(h, "en", uid=1, username="alex")
    other = await add_player(h.sessions, 2, name="Bobby", age=21)
    async with h.sessions() as s:
        (await s.get(User, other)).language = "ru"
        from app.db.models import Swipe

        me = await s.scalar(select(User.id).where(User.tg_id == 1))
        s.add(Swipe(from_user_id=other, to_user_id=me, kind="like"))
        await s.commit()
    await h.tap("menu:find")
    await h.tap(f"a:like:{other}:d")
    mine, theirs = h.fake.sent[-2], h.fake.sent[-1]
    assert "It's a match" in mine.text
    assert theirs.method.chat_id == 2 and theirs.text == t("ru", "match.text", name="Alex", username="alex")


async def test_a_refund_notice_uses_the_users_language(h):
    h2 = await make_harness(admin_ids="1")
    try:
        uid = await add_player(h2.sessions, 2)
        from datetime import UTC, datetime, timedelta

        from app.db.models import Payment

        async with h2.sessions() as s:
            (await s.get(User, uid)).language = "tr"
            until = datetime.now(UTC) + timedelta(days=30)
            s.add(Payment(user_id=uid, months=1, stars=385, telegram_charge_id="C1", premium_until=until))
            await s.commit()
        await h2.tap("ad:refok:1")
        notices = [m for m in h2.fake.all_methods if getattr(m, "chat_id", None) == 2 and type(m).__name__ == "SendMessage"]
        assert [m.text for m in notices] == [t("tr", "premium.refunded")]
    finally:
        await h2.engine.dispose()


@pytest.mark.parametrize(
    ("lang", "query", "expected"),
    [
        ("ru", "герм", "DE"), ("uz", "german", "DE"), ("tr", "almanya", "DE"), ("es", "alemania", "DE"),
        ("hi", "जर्मनी", "DE"), ("ar", "ألمانيا", "DE"), ("pt", "alemanha", "DE"), ("id", "jerman", "DE"),
        ("fa", "آلمان", "DE"), ("en", "germany", "DE"),
    ],
)
def test_countries_can_be_searched_in_every_language(lang, query, expected):
    assert expected in search_countries(query, lang)


def test_rtl_languages_are_flagged_and_everything_else_is_not():
    assert {lang.code for lang in LANGUAGES if lang.rtl} == {"ar", "fa"}


def test_locale_files_are_utf8_json_objects_with_string_values():
    for path in LOCALES_DIR.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in data.items())


# ── an empty or young community ──────────────────────────────────────────────
def url_buttons(h):
    return [b for row in h.last.method.reply_markup.inline_keyboard for b in row if b.url]


@pytest.mark.parametrize("code", CODES)
async def test_empty_discovery_offers_invite_and_a_labelled_sample(h, code):
    await register_in(h, code)
    await h.tap("menu:find", lang=code)
    assert h.last.text == t(code, "find.empty")
    assert ("find:sample" in h.datas()) and ("menu:filters" in h.datas())
    (invite,) = url_buttons(h)
    assert invite.text == t(code, "btn.invite")
    assert invite.url.startswith("https://t.me/share/url?") and "t.me%2Fgamermeetbot" in invite.url

    await h.tap("find:sample", lang=code)
    text = h.last.text
    assert text.startswith(t(code, "sample.note"))  # labelled as not a real player, first thing
    assert "0000000000" in text and "Nova" in text
    assert not any(d.startswith(("a:", "rep:", "blk:", "m:")) for d in h.datas())  # nothing to like, block or report
    assert "menu:find" in h.datas() and "menu:main" in h.datas()
    assert "{" not in text and "}" not in text


async def test_the_sample_is_never_a_database_row_and_hides_age_and_contacts(h):
    await register_in(h, "en")
    await h.tap("menu:find")
    async with h.sessions() as s:
        before = len((await s.scalars(select(User))).all())
    await h.tap("find:sample")
    async with h.sessions() as s:
        assert len((await s.scalars(select(User))).all()) == before
    assert "@" not in h.last.text and "Nova," not in h.last.text  # no username, no age


async def test_the_invite_link_uses_the_configured_bot_name():
    custom = await make_harness(bot_username="MyOwnBot")
    try:
        from tests.test_bot_flow import register

        await register(custom)
        await custom.tap("menu:find")
        (invite,) = url_buttons(custom)
        assert "t.me%2FMyOwnBot" in invite.url
    finally:
        await custom.engine.dispose()


async def test_sample_button_is_not_offered_when_there_are_real_players(h):
    await register_in(h, "en")
    await add_player(h.sessions, 2, name="Bobby", age=21)
    await h.tap("menu:find")
    assert h.last.name == "SendPhoto" and "find:sample" not in h.datas()
