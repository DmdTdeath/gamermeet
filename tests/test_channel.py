"""The optional "follow our channel" step before registration."""

import pytest
import pytest_asyncio
from pydantic import ValidationError

from app.config import Settings
from app.core.i18n import t
from app.core.languages import LANGUAGES
from tests.harness import make_harness
from tests.test_bot_flow import register

CHANNEL = "https://t.me/gamersmeet"


@pytest_asyncio.fixture
async def h():
    harness = await make_harness(channel_url=CHANNEL)
    yield harness
    await harness.engine.dispose()


def urls(h):
    return [b.url for row in h.last.method.reply_markup.inline_keyboard for b in row if b.url]


def test_the_default_channel_is_set_and_bad_links_are_rejected():
    assert Settings(bot_token="1" * 30).channel_url == CHANNEL
    with pytest.raises(ValidationError):
        Settings(bot_token="1" * 30, channel_url="https://evil.example/x")


@pytest.mark.parametrize("code", [lang.code for lang in LANGUAGES])
async def test_a_new_user_sees_the_channel_then_can_continue_without_joining(h, code):
    await h.say("/start", lang=code)
    assert h.last.text == t(code, "channel.text")
    assert urls(h) == [CHANNEL]
    assert (t(code, "channel.done"), "chan:done") in h.buttons()
    await h.tap("chan:done", lang=code)  # nothing is checked
    assert h.last.text == t(code, "welcome") and "reg:begin" in h.datas()


async def test_registered_users_are_not_asked_again(h):
    await h.say("/start")
    await h.tap("chan:done")
    await register(h)
    await h.say("/start")
    assert h.last.text == t("en", "menu.title")


async def test_menu_and_cancel_do_not_show_the_channel(h):
    for command in ("/menu", "/cancel"):
        await h.say(command)
        assert h.last.text == t("en", "welcome")


async def test_an_empty_setting_turns_the_step_off():
    off = await make_harness(channel_url="")
    try:
        await off.say("/start")
        assert off.last.text == t("en", "welcome")
    finally:
        await off.engine.dispose()
