from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.i18n import available_languages, t
from app.db.models import User
from app.handlers.flow import REG_STEPS, start_flow
from app.ui import keyboards as kb
from app.ui.helpers import show
from app.ui.screens import show_channel_invite, show_main_menu, show_welcome

router = Router(name="start")


@router.message(CommandStart())
async def start_command(
    message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str, settings: Settings
) -> None:
    await state.clear()
    if not user.is_registered and settings.channel_url:
        await show_channel_invite(message, lang, settings.channel_url)
        return
    await show_main_menu(message, session, user, lang)


@router.message(Command("menu"))
@router.message(Command("cancel"))
async def start(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await show_main_menu(message, session, user, lang)


@router.callback_query(F.data == "chan:done")
async def channel_done(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await show_main_menu(callback, session, user, lang)  # the welcome screen for a new user


@router.callback_query(F.data == "reg:begin")
async def begin_registration(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    if user.is_registered:
        await show_main_menu(callback, session, user, lang)
        return
    await start_flow(callback, state, session, lang, user, "reg", REG_STEPS)


@router.callback_query(F.data == "lang:pick")
async def pick_language(callback: CallbackQuery, lang: str) -> None:
    await show(callback, t(lang, "choose_language"), kb.language_picker("lang"))


@router.callback_query(F.data.startswith("lang:"))
async def set_language(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    code = (callback.data or "").split(":", 1)[1]
    if code not in {language.code for language in available_languages()}:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    user.language = code
    if user.is_registered:
        await show_main_menu(callback, session, user, code)
    else:
        await show_welcome(callback, code)
