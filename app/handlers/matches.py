"""My Matches: the list, a match's card with the chat link, and unmatch."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.db.models import Profile, User
from app.filters import IsRegistered
from app.services import profiles as svc
from app.services.discovery import load_card
from app.services.matching import active_match, list_matches, unmatch
from app.ui import keyboards as kb
from app.ui.cards import render_card
from app.ui.helpers import esc, show, show_photo

router = Router(name="matches")
router.callback_query.filter(IsRegistered())

PAGE_SIZE = 8


def _args(callback: CallbackQuery, count: int) -> list[int] | None:
    parts = (callback.data or "").split(":")[2:]
    try:
        values = [int(p) for p in parts]
    except ValueError:
        return None
    return values if len(values) == count else None


async def show_matches(event: Message | CallbackQuery, session: AsyncSession, user: User, lang: str, page: int) -> None:
    ids, total = await list_matches(session, user.id, page, PAGE_SIZE)
    if page > 0 and not ids:  # the last match on this page disappeared
        page, (ids, total) = 0, await list_matches(session, user.id, 0, PAGE_SIZE)
    if total == 0:
        await show(event, t(lang, "matches.empty"), kb.back_to_menu(lang))
        return
    names = dict(
        (await session.execute(select(Profile.user_id, Profile.display_name).where(Profile.user_id.in_(ids)))).all()
    )
    rows = [[kb.btn(f"💬 {names.get(uid, '?')}", f"mm:v:{uid}:{page}")] for uid in ids]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(kb.btn("◀️", f"mm:l:{page - 1}"))
    if (page + 1) * PAGE_SIZE < total:
        nav.append(kb.btn("▶️", f"mm:l:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([kb.btn(t(lang, "btn.menu"), "menu:main")])
    await show(event, t(lang, "matches.title", n=total), kb.build(rows))


@router.callback_query(F.data == "menu:matches")
async def matches_home(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    await state.clear()
    await show_matches(callback, session, user, lang, 0)


@router.callback_query(F.data.startswith("mm:l:"))
async def matches_page(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    args = _args(callback, 1)
    await show_matches(callback, session, user, lang, max(args[0], 0) if args else 0)


@router.callback_query(F.data.startswith("mm:v:"))
async def match_view(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    args = _args(callback, 2)
    if args is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    other_id, page = args
    other = await session.get(User, other_id)
    if await active_match(session, user.id, other_id) is None or other is None or other.is_banned or not other.tg_username:
        await callback.answer(t(lang, "matches.gone"), show_alert=True)
        await show_matches(callback, session, user, lang, 0)
        return
    my_games = {e.game_id for e in await svc.load_entries(session, user.id)}
    card = await load_card(session, other_id, my_games, None)
    if card is None:
        await callback.answer(t(lang, "matches.gone"), show_alert=True)
        return
    rows = [
        [InlineKeyboardButton(text=t(lang, "match.open_chat"), url=f"https://t.me/{other.tg_username}")],
        [kb.btn(t(lang, "matches.unmatch"), f"mm:un:{other_id}:{page}")],
        [kb.btn(t(lang, "act.block"), f"bl:{other_id}:m"), kb.btn(t(lang, "act.report"), f"rp:{other_id}:m")],
        [kb.btn(t(lang, "btn.back"), f"mm:l:{page}")],
    ]
    caption = render_card(card.profile, card.entries, lang, show_age=card.show_age)
    await show_photo(callback, card.profile.photo_file_id, f"{caption}\n\n💬 @{esc(other.tg_username)}", kb.build(rows))


@router.callback_query(F.data.startswith("mm:un:"))
async def unmatch_confirm(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    args = _args(callback, 2)
    profile = await svc.load_profile(session, args[0]) if args else None
    if args is None or profile is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    rows = [[kb.btn(t(lang, "btn.yes_unmatch"), f"mm:unok:{args[0]}:{args[1]}"), kb.btn(t(lang, "btn.cancel"), f"mm:v:{args[0]}:{args[1]}")]]
    await show(callback, t(lang, "matches.confirm_unmatch", name=esc(profile.display_name)), kb.build(rows))


@router.callback_query(F.data.startswith("mm:unok:"))
async def unmatch_do(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    args = _args(callback, 2)
    if args is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await unmatch(session, user.id, args[0])
    await callback.answer(t(lang, "matches.unmatched"))
    await show_matches(callback, session, user, lang, 0)
