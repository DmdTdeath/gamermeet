from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import available_languages, t
from app.db.models import User
from app.filters import IsRegistered
from app.services import profiles as svc
from app.ui import keyboards as kb
from app.ui.helpers import show
from app.ui.screens import welcome_keyboard

router = Router(name="settings")
router.callback_query.filter(IsRegistered())


def _state(lang: str, on: bool) -> str:
    return t(lang, "on" if on else "off")


async def show_settings(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    prefs = await svc.get_preferences(session, user.id)
    profile = await svc.load_profile(session, user.id)
    visible = profile.is_visible if profile else True
    rows = []
    if len(available_languages()) > 1:
        rows.append([kb.btn(t(lang, "settings.language"), "set:lang")])
    rows += [
        [kb.btn(t(lang, "settings.show_age", state=_state(lang, prefs.show_age)), "set:age")],
        [kb.btn(t(lang, "settings.notify_matches", state=_state(lang, prefs.notify_matches)), "set:nm")],
        [kb.btn(t(lang, "settings.notify_super", state=_state(lang, prefs.notify_super_likes)), "set:ns")],
        [kb.btn(t(lang, "settings.hide", state=_state(lang, not visible)), "set:vis")],
        [kb.btn(t(lang, "settings.delete"), "set:del")],
        [kb.btn(t(lang, "btn.menu"), "menu:main")],
    ]
    await show(callback, t(lang, "settings.title"), kb.build(rows))


@router.callback_query(F.data == "set:home")
async def home(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await show_settings(callback, session, user, lang)


@router.callback_query(F.data == "set:lang")
async def choose_language(callback: CallbackQuery, lang: str) -> None:
    await show(callback, t(lang, "choose_language"), kb.language_picker("setlang"))


@router.callback_query(F.data.startswith("setlang:"))
async def set_language(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    code = (callback.data or "").split(":", 1)[1]
    if code not in {language.code for language in available_languages()}:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    user.language = code
    await show_settings(callback, session, user, code)


@router.callback_query(F.data.in_({"set:age", "set:nm", "set:ns", "set:vis"}))
async def toggle(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    prefs = await svc.get_preferences(session, user.id)
    profile = await svc.load_profile(session, user.id)
    which = callback.data
    if which == "set:age":
        prefs.show_age = not prefs.show_age
    elif which == "set:nm":
        prefs.notify_matches = not prefs.notify_matches
    elif which == "set:ns":
        prefs.notify_super_likes = not prefs.notify_super_likes
    elif which == "set:vis" and profile is not None:
        profile.is_visible = not profile.is_visible
    await session.flush()
    await show_settings(callback, session, user, lang)


@router.callback_query(F.data == "set:del")
async def delete_confirm(callback: CallbackQuery, lang: str) -> None:
    rows = [[kb.btn(t(lang, "btn.yes_delete"), "set:delok"), kb.btn(t(lang, "btn.cancel"), "set:home")]]
    await show(callback, t(lang, "settings.confirm_delete"), kb.build(rows))


@router.callback_query(F.data == "set:delok")
async def delete_account(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    await state.clear()
    await svc.delete_account(session, user)
    await show(callback, t(lang, "settings.deleted"))
    # A fresh message below it, so the start button is the last thing in the chat.
    await callback.bot.send_message(callback.from_user.id, t(lang, "welcome"), reply_markup=welcome_keyboard(lang))
