"""Admin: broadcasts. Write the text, pick who gets it, send yourself a test, then send."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.i18n import t
from app.db.models import Broadcast
from app.filters import IsAdmin
from app.services import broadcast as svc
from app.states import AdminInput
from app.ui import keyboards as kb
from app.ui.admin import L, home_row, num, word
from app.ui.helpers import esc, show

router = Router(name="admin_broadcast")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


def _status_line(b: Broadcast) -> str:
    return t(L, "adm.bc.line", id=b.id, status=b.status, sent=b.sent, failed=b.failed, total=b.total)


async def show_broadcasts(event: Message | CallbackQuery, session: AsyncSession, note: str = "") -> None:
    recent = await svc.recent_broadcasts(session)
    lines = "\n".join(_status_line(b) for b in recent) or t(L, "adm.bc.none")
    rows = [[kb.btn(t(L, "adm.bc.new"), "ad:bn")]]
    for b in recent:
        if b.status in ("pending", "sending"):
            rows.append([
                kb.btn(t(L, "adm.btn.refresh"), "ad:b"),
                kb.btn(t(L, "adm.bc.cancel", id=b.id), f"ad:bx:{b.id}"),
            ])
    rows.append(home_row())
    await show(event, (note + "\n\n" if note else "") + t(L, "adm.bc.home", lines=lines), kb.build(rows))


@router.callback_query(F.data == "ad:b")
async def home(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_broadcasts(callback, session)


@router.callback_query(F.data == "ad:bn")
async def new(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminInput.broadcast_text)
    await show(callback, t(L, "adm.bc.ask", max=svc.MAX_TEXT), kb.build([[kb.btn(t(L, "btn.cancel"), "ad:b")]]))


@router.message(AdminInput.broadcast_text, F.text)
async def got_text(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text.startswith("/"):
        await message.answer(t(L, "err.command_in_flow"))
        return
    text = message.text.strip()  # kept exactly as typed: no cleaning, so nothing is changed behind the admin's back
    if not text or len(text) > svc.MAX_TEXT:
        await message.answer(t(L, "adm.bc.bad_text", max=svc.MAX_TEXT))
        return
    await state.update_data(text=text)
    rows = []
    for audience in svc.AUDIENCES:
        n = await svc.count_audience(session, audience)
        rows.append([kb.btn(t(L, f"adm.bc.aud.{audience}", n=n), f"ad:ba:{audience}")])
    rows.append([kb.btn(t(L, "btn.cancel"), "ad:b")])
    await message.answer(t(L, "adm.bc.pick"), reply_markup=kb.build(rows))


@router.callback_query(AdminInput.broadcast_text, F.data.startswith("ad:ba:"))
async def audience(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    chosen = word(callback, 2)
    data = await state.get_data()
    if chosen not in svc.AUDIENCES or not data.get("text"):
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    n = await svc.count_audience(session, chosen)
    await state.set_state(AdminInput.broadcast_ready)
    await state.update_data(audience=chosen)
    rows = [
        [kb.btn(t(L, "adm.bc.test"), "ad:bt")],
        [kb.btn(t(L, "adm.bc.send", n=n), "ad:bgo")],
        [kb.btn(t(L, "btn.cancel"), "ad:b")],
    ]
    await show(callback, t(L, "adm.bc.preview", n=n, text=esc(data["text"])), kb.build(rows))


@router.callback_query(AdminInput.broadcast_ready, F.data == "ad:bt")
async def test_message(callback: CallbackQuery, state: FSMContext) -> None:
    text = (await state.get_data()).get("text")
    if not text:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    try:
        await callback.bot.send_message(callback.from_user.id, text, parse_mode=None)
    except TelegramAPIError as exc:
        await callback.answer(t(L, "adm.bc.test_failed", error=str(exc)[:150]), show_alert=True)
        return
    await callback.answer(t(L, "adm.bc.test_sent"))


@router.callback_query(AdminInput.broadcast_ready, F.data == "ad:bgo")
async def go(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    data = await state.get_data()
    await state.clear()
    text, chosen = data.get("text"), data.get("audience")
    if not text or chosen not in svc.AUDIENCES:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    broadcast = await svc.create_broadcast(session, callback.from_user.id, text, chosen)
    if broadcast is None:
        await callback.answer(t(L, "adm.bc.busy"), show_alert=True)
        await show_broadcasts(callback, session)
        return
    # The background task reads the row with its own connection, so it must be saved first.
    await session.commit()
    svc.start_broadcast(callback.bot, sessions, broadcast.id, chosen)
    await show_broadcasts(callback, session, t(L, "adm.bc.started", id=broadcast.id))


@router.callback_query(F.data.startswith("ad:bx:"))
async def cancel(callback: CallbackQuery, session: AsyncSession) -> None:
    bid = num(callback, 2)
    done = await svc.cancel_broadcast(session, callback.from_user.id, bid) if bid is not None else False
    await show_broadcasts(callback, session, t(L, "adm.bc.cancelled" if done else "adm.bc.not_running"))


# Any other message while the admin is in one of the typed steps (a photo, a sticker ...).
@router.message(StateFilter(AdminInput))
async def wrong_input(message: Message) -> None:
    await message.answer(t(L, "adm.text_only"))
