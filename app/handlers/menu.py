from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.i18n import t
from app.db.models import User
from app.filters import IsRegistered
from app.ui import keyboards as kb
from app.ui.helpers import show
from app.ui.screens import show_main_menu, show_welcome

router = Router(name="menu")


@router.callback_query(F.data == "menu:main", IsRegistered())
async def main_menu(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await show_main_menu(callback, session, user, lang)


@router.callback_query(F.data == "menu:help", IsRegistered())
async def help_screen(callback: CallbackQuery, lang: str, settings: Settings) -> None:
    text = t(
        lang,
        "help.text",
        free_likes=settings.free_likes_per_day,
        free_super=settings.free_super_likes_per_day,
    )
    await show(callback, text, kb.back_to_menu(lang))


@router.message(F.text == "/help")
async def help_command(message: Message, lang: str, settings: Settings) -> None:
    text = t(lang, "help.text", free_likes=settings.free_likes_per_day, free_super=settings.free_super_likes_per_day)
    await message.answer(text, reply_markup=kb.back_to_menu(lang))


# ── Fallbacks: buttons that no longer match anything, and messages sent outside a flow ──
@router.callback_query()
async def stale_button(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    if not user.is_registered:
        await show_welcome(callback, lang)
        return
    await callback.answer(t(lang, "err.expired"), show_alert=True)
    await show_main_menu(callback, session, user, lang)


@router.message(StateFilter(None))
async def any_message(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    await show_main_menu(message, session, user, lang)
