"""Hardening checks: text cleaning, HTML escaping, forged buttons, banned users."""

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.validators import clean_text
from app.db.models import User
from tests.factories import add_player
from tests.harness import make_harness


@pytest_asyncio.fixture
async def h():
    harness = await make_harness(admin_ids="1")
    yield harness
    await harness.engine.dispose()


# ── text cleaning ────────────────────────────────────────────────────────────
def test_persian_half_space_and_hindi_joiner_survive():
    assert clean_text("می‌خواهم", 50) == "می‌خواهم"
    assert clean_text("क्‍ष", 50) == "क्‍ष"
    assert clean_text("👨‍👩‍👧", 50) == "👨‍👩‍👧"


def test_spoofing_characters_are_still_removed():
    assert clean_text("a‮b​c﻿d\x00e", 50) == "abcde"  # bidi override, zero-width space, BOM, NUL
    assert clean_text("​​", 50, min_len=1) is None


# ── HTML in user text never reaches Telegram as markup ───────────────────────
async def test_hostile_text_is_escaped_everywhere_it_is_shown(h):
    from tests.test_bot_flow import register

    await register(h, bio="<b>bold</b> & <a href='x'>link</a> <script>")
    await h.tap("prof:view")
    shown = [m for m in h.fake.sent if m.name in ("SendPhoto", "SendMessage", "EditMessageText")]
    assert shown
    for m in shown[-3:]:
        assert "<a href" not in m.text and "<script>" not in m.text
    assert any("&lt;b&gt;bold&lt;/b&gt;" in m.text for m in shown)


async def test_hostile_name_is_escaped_for_the_other_player(h):
    other = await add_player(h.sessions, 2, name="<i>Eve</i>&", age=25)
    await add_player(h.sessions, 3, name="Me", age=25)
    await h.tap("menu:find", uid=3, username="me")
    assert h.last.name == "SendPhoto"
    assert "<i>Eve</i>" not in h.last.text and "&lt;i&gt;Eve&lt;/i&gt;&amp;" in h.last.text
    assert other


# ── banned users ─────────────────────────────────────────────────────────────
async def test_banned_message_escapes_the_admin_typed_reason(h):
    async with h.sessions() as s:
        uid = await add_player(h.sessions, 2, banned=True)
        user = await s.get(User, uid)
        user.ban_reason = "<b>spam & <i>ads"
        await s.commit()
    await h.say("/start", uid=2, username="u2")
    sent = h.last
    assert sent.method.chat_id == 2
    assert "&lt;b&gt;spam &amp; &lt;i&gt;ads" in sent.text
    await h.tap("menu:find", uid=2, username="u2")
    alert = h.last
    assert alert.name == "AnswerCallbackQuery" and "<b>spam & <i>ads" in alert.text  # alerts are plain text


# ── forged and stale buttons ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    "data",
    [
        "a:like:999999:d", "a:like:abc:d", "a:like::d", "a:like:-1:d", "a:like:1:2:3:4", "a:super:0:d",
        "m:open:999999", "m:open:x", "likes:view:zzz", "f:gen:nonsense", "f:rank_min:99999", "f:srv:-5",
        "games:toggle:notanumber", "games:del:999999", "rep:reason:../etc", "rep:send:999999", "prem:buy:7", "prem:buy:-1",
        "ad:ban:abc", "ad:refok:999999", "reg:begin:extra", "setlang:" + "x" * 100, "country:ZZ", "name:use:use",
    ],
)
async def test_forged_callback_data_never_crashes_or_leaks_an_error(h, data):
    await add_player(h.sessions, 2, age=22)
    await add_player(h.sessions, 3, age=22)
    h.fake.sent.clear()
    await h.tap(data, uid=3, username="u3")
    texts = " ".join(m.text for m in h.fake.sent)
    assert "Traceback" not in texts and "Error" not in texts and "Exception" not in texts


async def test_a_normal_player_cannot_use_admin_buttons(h):
    await add_player(h.sessions, 2, age=22)
    victim = await add_player(h.sessions, 3, age=22)
    for data in ("ad:home", f"ad:ban:{victim}", f"ad:unban:{victim}", "ad:bc:start", "ad:refok:1", "ad:games"):
        h.fake.sent.clear()
        await h.tap(data, uid=2, username="u2")
        assert not any("Admin" in m.text for m in h.fake.sent), data
    async with h.sessions() as s:
        assert not (await s.get(User, victim)).is_banned
