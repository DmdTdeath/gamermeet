from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.db.models import User
from app.filters import IsRegistered
from app.handlers.flow import EDIT_STEPS, start_flow
from app.services import profiles as svc
from app.ui import keyboards as kb
from app.ui.helpers import esc, show
from app.ui.screens import show_profile

router = Router(name="profile")
router.callback_query.filter(IsRegistered())


@router.callback_query(F.data == "prof:view")
async def view(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await show_profile(callback, session, user, lang)


@router.callback_query(F.data.startswith("prof:game:"))
async def view_game(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    try:
        game_id = int((callback.data or "").split(":")[2])
    except (IndexError, ValueError):
        game_id = None
    await show_profile(callback, session, user, lang, game_id)


# ── edit menu ────────────────────────────────────────────────────────────────
@router.callback_query(F.data == "prof:edit")
async def edit_menu(callback: CallbackQuery, lang: str) -> None:
    rows = [
        [kb.btn(t(lang, "edit.name"), "ed:name"), kb.btn(t(lang, "edit.photo"), "ed:photo")],
        [kb.btn(t(lang, "edit.location"), "ed:location"), kb.btn(t(lang, "edit.bio"), "ed:bio")],
        [kb.btn(t(lang, "edit.gender"), "ed:gender"), kb.btn(t(lang, "edit.looking_for"), "ed:looking_for")],
        [kb.btn(t(lang, "edit.style"), "ed:style"), kb.btn(t(lang, "prof.games"), "prof:games")],
        [kb.btn(t(lang, "btn.back"), "prof:view")],
    ]
    await show(callback, t(lang, "edit.title"), kb.build(rows))


@router.callback_query(F.data.startswith("ed:"))
async def edit_field(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    steps = EDIT_STEPS.get((callback.data or "").split(":", 1)[1])
    if steps is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await start_flow(callback, state, session, lang, user, "edit", list(steps))


# ── my games ─────────────────────────────────────────────────────────────────
async def _games_screen(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    entries = await svc.load_entries(session, user.id)
    lines = [t(lang, "games.title")]
    rows = []
    for e in entries:
        lines.append(f"{e.game.emoji} <b>{esc(e.game.name)}</b> — {esc(e.rank.name)}, {esc(e.server.name)}")
        rows.append(
            [
                kb.btn(f"✏️ {e.game.emoji} {e.game.name}", f"mg:edit:{e.game_id}"),
                kb.btn("🗑", f"mg:del:{e.game_id}"),
            ]
        )
    rows.append([kb.btn(t(lang, "games.add"), "mg:add")])
    rows.append([kb.btn(t(lang, "btn.back"), "prof:view")])
    await show(callback, "\n".join(lines), kb.build(rows))


@router.callback_query(F.data == "prof:games")
async def my_games(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await _games_screen(callback, session, user, lang)


@router.callback_query(F.data == "mg:add")
async def add_game(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    owned = [e.game_id for e in await svc.load_entries(session, user.id)]
    await start_flow(callback, state, session, lang, user, "edit", ["games"], owned=owned, selected=[])


@router.callback_query(F.data.startswith("mg:edit:"))
async def edit_game(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    try:
        game_id = int((callback.data or "").split(":")[2])
    except (IndexError, ValueError):
        game_id = None
    owned = {e.game_id for e in await svc.load_entries(session, user.id)}
    if game_id not in owned:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    # A non-empty queue makes the games step skip the picker and ask this game's questions.
    await start_flow(callback, state, session, lang, user, "edit", ["games"], queue=[game_id])


@router.callback_query(F.data.startswith("mg:del:"))
async def delete_game_confirm(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    try:
        game_id = int((callback.data or "").split(":")[2])
    except (IndexError, ValueError):
        game_id = None
    entries = await svc.load_entries(session, user.id)
    entry = next((e for e in entries if e.game_id == game_id), None)
    if entry is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    if len(entries) <= 1:
        await callback.answer(t(lang, "games.keep_one"), show_alert=True)
        return
    rows = [
        [kb.btn(t(lang, "btn.yes_delete"), f"mg:delok:{game_id}"), kb.btn(t(lang, "btn.cancel"), "prof:games")]
    ]
    await show(callback, t(lang, "games.confirm_delete", game=esc(entry.game.name)), kb.build(rows))


@router.callback_query(F.data.startswith("mg:delok:"))
async def delete_game(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    try:
        game_id = int((callback.data or "").split(":")[2])
    except (IndexError, ValueError):
        game_id = None
    if game_id is None or not await svc.remove_game(session, user.id, game_id):
        await callback.answer(t(lang, "games.keep_one"), show_alert=True)
        return
    await _games_screen(callback, session, user, lang)
