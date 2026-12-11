"""Admin: the report queue. Oldest open report first; ban, dismiss or skip."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.db.models import Profile, Report, User
from app.filters import IsAdmin
from app.services import admin as svc
from app.states import AdminInput
from app.ui import keyboards as kb
from app.ui.admin import L, home_row, num
from app.ui.helpers import esc, show, show_photo

log = logging.getLogger(__name__)
router = Router(name="admin_reports")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


async def _who(session: AsyncSession, user_id: int) -> str:
    user = await session.get(User, user_id)
    profile = await session.get(Profile, user_id)
    name = esc(profile.display_name) if profile else esc(user.first_name if user else "?")
    handle = f" @{esc(user.tg_username)}" if user is not None and user.tg_username else ""
    return f"{name}{handle} (#{user_id})"


async def show_next_report(event: CallbackQuery, session: AsyncSession, after_id: int = 0) -> None:
    report = await svc.next_open_report(session, after_id)
    if report is None:
        await show(event, t(L, "adm.rp.none"), kb.build([home_row()]))
        return
    total = await svc.open_report_count(session)
    others = int(
        await session.scalar(
            select(func.count()).select_from(Report).where(
                Report.status == "open", Report.reported_id == report.reported_id, Report.id != report.id
            )
        )
        or 0
    )
    reported = await session.get(User, report.reported_id)
    profile = await session.get(Profile, report.reported_id)
    text = t(
        L, "adm.rp.card",
        id=report.id, total=total, reason=t(L, f"report.reason.{report.reason}"),
        details=esc(report.details) if report.details else "—",
        reporter=await _who(session, report.reporter_id), reported=await _who(session, report.reported_id),
        others=others,
        status=t(L, "adm.rp.already_banned") if reported is not None and reported.is_banned else "",
    )
    rows = [
        [kb.btn(t(L, "adm.rp.ban"), f"ad:rpban:{report.id}"), kb.btn(t(L, "adm.rp.dismiss"), f"ad:rpno:{report.id}")],
        [kb.btn(t(L, "adm.rp.next"), f"ad:rpn:{report.id}"), kb.btn(t(L, "adm.rp.user"), f"ad:u:{report.reported_id}")],
        home_row(),
    ]
    keyboard = kb.build(rows)
    if profile is not None and profile.photo_file_id:
        try:
            await show_photo(event, profile.photo_file_id, text[:1024], keyboard)
            return
        except TelegramBadRequest:
            log.warning("photo for report %s could not be shown", report.id)
    await show(event, text, keyboard)


@router.callback_query(F.data == "ad:rp")
async def queue(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_next_report(callback, session)


@router.callback_query(F.data.startswith("ad:rpn:"))
async def skip(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    after = num(callback, 2)
    await show_next_report(callback, session, after if after is not None and after >= 0 else 0)


@router.callback_query(F.data.startswith("ad:rpno:"))
async def dismiss(callback: CallbackQuery, session: AsyncSession) -> None:
    rid = num(callback, 2)
    closed = await svc.resolve_reports(session, callback.from_user.id, rid, "dismissed") if rid else 0
    await callback.answer(t(L, "adm.rp.dismissed" if closed else "adm.rp.gone"))
    await show_next_report(callback, session, after_id=rid or 0)


@router.callback_query(F.data.startswith("ad:rpban:"))
async def ban_from_report(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    rid = num(callback, 2)
    report = await session.get(Report, rid) if rid is not None else None
    if report is None or report.status != "open":
        await callback.answer(t(L, "adm.rp.gone"), show_alert=True)
        await show_next_report(callback, session)
        return
    await state.set_state(AdminInput.ban_reason)
    await state.update_data(uid=report.reported_id, rid=report.id)
    rows = [[kb.btn(t(L, "btn.cancel"), f"ad:rpn:{report.id - 1}")]]
    await show(callback, t(L, "adm.ban.ask"), kb.build(rows))
