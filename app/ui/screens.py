"""Screens that more than one handler needs."""

from __future__ import annotations

from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import available_languages, t
from app.db.models import User
from app.services import profiles as svc
from app.ui import keyboards as kb
from app.ui.cards import render_card
from app.ui.helpers import show, show_photo


def welcome_keyboard(lang: str) -> InlineKeyboardMarkup:
    rows = [[kb.btn(t(lang, "btn.create_profile"), "reg:begin")]]
    if len(available_languages()) > 1:
        rows.append([kb.btn(t(lang, "btn.language"), "lang:pick")])
    return kb.build(rows)


async def show_welcome(event: Message | CallbackQuery, lang: str) -> None:
    await show(event, t(lang, "welcome"), welcome_keyboard(lang))


async def show_channel_invite(message: Message, lang: str, channel_url: str) -> None:
    """Asks a new user to follow the channel. Nothing is checked: "I followed" always continues."""
    rows = [
        [InlineKeyboardButton(text=t(lang, "channel.follow"), url=channel_url)],
        [kb.btn(t(lang, "channel.done"), "chan:done")],
    ]
    await show(message, t(lang, "channel.text"), kb.build(rows))


async def show_main_menu(event: Message | CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    if not user.is_registered:
        await show_welcome(event, lang)
        return
    await show(event, t(lang, "menu.title"), kb.main_menu(lang))


async def show_profile(
    event: Message | CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
) -> None:
    """The user's own card, as other players see it, with edit buttons."""
    profile = await svc.load_profile(session, user.id)
    entries = await svc.load_entries(session, user.id)
    if profile is None or not entries:
        await show_welcome(event, lang)
        return
    prefs = await svc.get_preferences(session, user.id)
    caption = render_card(profile, entries, lang, show_age=prefs.show_age)
    if not profile.is_visible:
        caption += "\n\n" + t(lang, "prof.hidden")

    rows = []
    rows.append([kb.btn(t(lang, "prof.edit"), "prof:edit"), kb.btn(t(lang, "prof.games"), "prof:games")])
    rows.append([kb.btn(t(lang, "btn.menu"), "menu:main")])
    await show_photo(event, profile.photo_file_id, caption, kb.build(rows))
