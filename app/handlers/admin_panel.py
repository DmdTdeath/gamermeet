"""Admin panel: entry, statistics, audit log. Only for Telegram IDs in ADMIN_IDS."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.countries import country_flag
from app.core.i18n import t
from app.filters import IsAdmin
from app.services import admin as svc
from app.ui import keyboards as kb
from app.ui.admin import L, home_row
from app.ui.helpers import esc, show

router = Router(name="admin_panel")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


async def show_home(event: Message | CallbackQuery, session: AsyncSession) -> None:
    open_reports = await svc.open_report_count(session)
    rows = [
        [kb.btn(t(L, "adm.btn.stats"), "ad:stats"), kb.btn(t(L, "adm.btn.find_user"), "ad:u")],
        [kb.btn(t(L, "adm.btn.reports", n=open_reports), "ad:rp"), kb.btn(t(L, "adm.btn.games"), "ad:g")],
        [kb.btn(t(L, "adm.btn.broadcast"), "ad:b"), kb.btn(t(L, "adm.btn.log"), "ad:log")],
        [kb.btn(t(L, "btn.menu"), "menu:main")],
    ]
    await show(event, t(L, "adm.home", reports=open_reports), kb.build(rows))


@router.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_home(message, session)


@router.callback_query(F.data == "ad:home")
async def home(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_home(callback, session)


@router.callback_query(F.data == "ad:stats")
async def stats(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    s = await svc.get_stats(session)
    games = "\n".join(f"• {esc(name)}: {n}" for name, n in s.players_by_game) or "—"
    countries = ", ".join(f"{country_flag(code)} {n}" for code, n in s.top_countries) or "—"
    text = t(
        L, "adm.stats",
        users=s.users, registered=s.registered, new_24h=s.new_24h, new_7d=s.new_7d,
        active_24h=s.active_24h, active_7d=s.active_7d, banned=s.banned, premium=s.premium,
        matches=s.matches, likes=s.likes_24h, supers=s.super_likes_24h, reports=s.open_reports,
        payments=s.payments, stars=s.stars, refunded=s.refunded, games=games, countries=countries,
    )
    rows = [[kb.btn(t(L, "adm.btn.refresh"), "ad:stats")], home_row()]
    await show(callback, text, kb.build(rows))


@router.callback_query(F.data == "ad:log")
async def audit_log(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    actions = await svc.recent_actions(session)
    lines = []
    for a in actions:
        when = a.created_at.strftime("%m-%d %H:%M") if a.created_at else "—"
        target = f" {a.target_type}#{a.target_id}" if a.target_type else ""
        extra = f" {esc(str(a.details)[:120])}" if a.details else ""
        lines.append(f"{when} · {a.admin_tg_id} · <b>{esc(a.action)}</b>{target}{extra}")
    body = "\n".join(lines) if lines else t(L, "adm.log_empty")
    await show(callback, t(L, "adm.log", body=body), kb.build([home_row()]))
