"""Admin: find a user, ban and unban, fix an age, give or take premium, refund a payment."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.age_policy import MIN_AGE
from app.core.countries import country_flag, country_name
from app.core.i18n import t
from app.core.validators import clean_text, parse_age
from app.db.models import Payment, User
from app.filters import IsAdmin
from app.handlers.admin_reports import show_next_report
from app.handlers.discover import safe_send
from app.services import admin as svc
from app.services.premium import is_premium
from app.states import AdminInput
from app.ui import keyboards as kb
from app.ui.admin import L, home_row, num
from app.ui.helpers import esc, show, show_photo

log = logging.getLogger(__name__)
router = Router(name="admin_users")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


# ── The user screen ──────────────────────────────────────────────────────────
def user_text(s: svc.UserSummary) -> str:
    u, p = s.user, s.profile
    if u.is_banned:
        status = t(L, "adm.status.banned", reason=esc(u.ban_reason or "—"))
    elif u.deleted_at is not None:
        status = t(L, "adm.status.deleted")
    elif u.is_registered:
        status = t(L, "adm.status.active")
    else:
        status = t(L, "adm.status.new")
    premium = u.premium_until.date().isoformat() if is_premium(u.premium_until) else "—"
    games = "\n".join(
        f"• {esc(name)}" + (f": {esc(pid)}" if pid else "") + (f" ({esc(rank)})" if rank else "") for name, pid, rank in s.games[:6]
    )
    who = f"@{esc(u.tg_username)}" if u.tg_username else "—"
    if p is not None:
        about = t(
            L, "adm.user.profile",
            name=esc(p.display_name), age=s.age,
            place=f"{country_flag(p.country_code)} {esc(country_name(p.country_code, L))}, {esc(p.city)}",
        )
    else:
        about = t(L, "adm.user.no_profile", name=esc(u.first_name))
    return t(
        L, "adm.user.card",
        id=u.id, tg_id=u.tg_id, username=who, about=about, status=status, premium=premium,
        games=games or "—", matches=s.matches, ra=s.reports_against, rm=s.reports_made, pays=s.payments,
    )


def user_keyboard(s: svc.UserSummary):
    u = s.user
    ban = (
        kb.btn(t(L, "adm.btn.unban"), f"ad:unban:{u.id}")
        if u.is_banned
        else kb.btn(t(L, "adm.btn.ban"), f"ad:ban:{u.id}")
    )
    rows = [
        [ban],
        [kb.btn(t(L, "adm.btn.age"), f"ad:age:{u.id}"), kb.btn(t(L, "adm.btn.premium"), f"ad:prem:{u.id}")],
        [kb.btn(t(L, "adm.btn.payments"), f"ad:pay:{u.id}"), kb.btn(t(L, "adm.btn.find_other"), "ad:u")],
        home_row(),
    ]
    return kb.build(rows)


async def show_user(event: Message | CallbackQuery, session: AsyncSession, user_id: int, note: str | None = None) -> None:
    summary = await svc.user_summary(session, user_id)
    if summary is None:
        await show(event, t(L, "adm.user.none"), kb.build([[kb.btn(t(L, "adm.btn.find_other"), "ad:u")], home_row()]))
        return
    text = (note + "\n\n" if note else "") + user_text(summary)
    keyboard = user_keyboard(summary)
    if summary.profile is not None and summary.profile.photo_file_id:
        try:
            await show_photo(event, summary.profile.photo_file_id, text[:1024], keyboard)
            return
        except TelegramBadRequest:  # an old photo Telegram no longer serves
            log.warning("photo of user %s could not be shown", user_id)
    await show(event, text, keyboard)


# ── Lookup ───────────────────────────────────────────────────────────────────
@router.callback_query(F.data == "ad:u")
async def ask_lookup(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminInput.lookup)
    await show(callback, t(L, "adm.lookup.ask"), kb.build([home_row()]))


@router.callback_query(F.data.startswith("ad:u:"))
async def open_user(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    uid = num(callback, 2)
    if uid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await show_user(callback, session, uid)


@router.message(AdminInput.lookup, F.text)
async def lookup_text(message: Message, session: AsyncSession, state: FSMContext) -> None:
    if message.text.startswith("/"):
        await message.answer(t(L, "err.command_in_flow"))
        return
    user = await svc.find_user(session, message.text)
    if user is None:
        await message.answer(t(L, "adm.lookup.none"))
        return
    await state.clear()
    await show_user(message, session, user.id)


# ── Ban and unban ────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith("ad:ban:"))
async def ask_ban_reason(callback: CallbackQuery, state: FSMContext) -> None:
    uid = num(callback, 2)
    if uid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await state.set_state(AdminInput.ban_reason)
    await state.update_data(uid=uid, rid=0)
    await show(callback, t(L, "adm.ban.ask"), kb.build([[kb.btn(t(L, "btn.cancel"), f"ad:u:{uid}")]]))


@router.message(AdminInput.ban_reason, F.text)
async def ban_reason_text(message: Message, state: FSMContext) -> None:
    if message.text.startswith("/"):
        await message.answer(t(L, "err.command_in_flow"))
        return
    reason = clean_text(message.text, svc.BAN_REASON_MAX, min_len=3)
    if reason is None:
        await message.answer(t(L, "adm.ban.bad_reason", max=svc.BAN_REASON_MAX))
        return
    data = await state.get_data()
    await state.set_state(AdminInput.ban_confirm)
    await state.update_data(reason=reason)
    back = f"ad:rpn:{data['rid'] - 1}" if data.get("rid") else f"ad:u:{data['uid']}"
    rows = [[kb.btn(t(L, "adm.btn.yes_ban"), "ad:banok")], [kb.btn(t(L, "btn.cancel"), back)]]
    await message.answer(t(L, "adm.ban.confirm", id=data["uid"], reason=esc(reason)), reply_markup=kb.build(rows))


@router.callback_query(AdminInput.ban_confirm, F.data == "ad:banok")
async def ban_confirmed(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, settings: Settings
) -> None:
    data = await state.get_data()
    uid, rid, reason = data.get("uid"), data.get("rid", 0), data.get("reason")
    await state.clear()
    if uid is None or not reason:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    admin = callback.from_user.id
    result = await svc.ban_user(session, admin, uid, reason, settings.admin_id_set)
    if result == "already" and rid:
        result = "ok"  # banned meanwhile: the report is settled all the same
    if result in {"missing", "protected", "already"}:
        await callback.answer(t(L, f"adm.ban.{result}"), show_alert=True)
        await show_user(callback, session, uid)
        return
    if rid:
        await svc.resolve_reports(session, admin, rid, "actioned", reason)
        await callback.answer(t(L, "adm.ban.done"))
        await show_next_report(callback, session, after_id=rid)
        return
    await show_user(callback, session, uid, note=t(L, "adm.ban.done"))


@router.callback_query(F.data.startswith("ad:unban:"))
async def unban(callback: CallbackQuery, session: AsyncSession) -> None:
    uid = num(callback, 2)
    if uid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    result = await svc.unban_user(session, callback.from_user.id, uid)
    note = t(L, "adm.unban.done") if result == "ok" else t(L, "adm.unban.nothing")
    await show_user(callback, session, uid, note=note)


# ── Age ──────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith("ad:age:"))
async def ask_age(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    uid = num(callback, 2)
    summary = await svc.user_summary(session, uid) if uid is not None else None
    if summary is None or summary.profile is None:
        await callback.answer(t(L, "adm.age.no_profile"), show_alert=True)
        return
    await state.set_state(AdminInput.age)
    await state.update_data(uid=uid)
    await show(
        callback,
        t(L, "adm.age.ask", age=summary.age, min=MIN_AGE),
        kb.build([[kb.btn(t(L, "btn.cancel"), f"ad:u:{uid}")]]),
    )


@router.message(AdminInput.age, F.text)
async def age_text(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text.startswith("/"):
        await message.answer(t(L, "err.command_in_flow"))
        return
    age = parse_age(message.text, MIN_AGE)
    if age is None:
        await message.answer(t(L, "adm.age.bad", min=MIN_AGE))
        return
    uid = (await state.get_data()).get("uid")
    await state.clear()
    result = await svc.correct_age(session, message.from_user.id, uid, age)
    note = t(L, "adm.age.done", age=age) if result == "ok" else t(L, "adm.age.no_profile")
    await show_user(message, session, uid, note=note)


# ── Premium by hand ──────────────────────────────────────────────────────────
async def _premium_screen(event: Message | CallbackQuery, session: AsyncSession, uid: int, note: str = "") -> None:
    user = await session.get(User, uid)
    if user is None:
        await show(event, t(L, "adm.user.none"), kb.build([home_row()]))
        return
    until = user.premium_until.date().isoformat() if is_premium(user.premium_until) else "—"
    rows = [[kb.btn(t(L, "adm.prem.grant", n=m), f"ad:pg:{uid}:{m}") for m in (1, 3, 6, 12)]]
    rows.append([kb.btn(t(L, "adm.prem.revoke"), f"ad:pr:{uid}")])
    rows.append([kb.btn(t(L, "btn.back"), f"ad:u:{uid}")])
    await show(event, (note + "\n\n" if note else "") + t(L, "adm.prem.screen", id=uid, until=until), kb.build(rows))


@router.callback_query(F.data.startswith("ad:prem:"))
async def premium_screen(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    uid = num(callback, 2)
    if uid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await _premium_screen(callback, session, uid)


@router.callback_query(F.data.startswith("ad:pg:"))
async def grant(callback: CallbackQuery, session: AsyncSession) -> None:
    uid, months = num(callback, 2), num(callback, 3)
    until = await svc.grant_premium(session, callback.from_user.id, uid, months) if uid and months else None
    if until is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await _premium_screen(callback, session, uid, t(L, "adm.prem.granted", n=months))


@router.callback_query(F.data.startswith("ad:pr:"))
async def revoke(callback: CallbackQuery, session: AsyncSession) -> None:
    uid = num(callback, 2)
    if uid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    done = await svc.revoke_premium(session, callback.from_user.id, uid)
    await _premium_screen(callback, session, uid, t(L, "adm.prem.revoked" if done else "adm.prem.not_premium"))


# ── Payments and refunds ─────────────────────────────────────────────────────
def _payment_line(p: Payment) -> str:
    return f"#{p.id} · {p.months} mo · {p.stars} ⭐ · {p.status} · {p.created_at:%Y-%m-%d}"


@router.callback_query(F.data.startswith("ad:pay:"))
async def payments(callback: CallbackQuery, session: AsyncSession) -> None:
    uid = num(callback, 2)
    if uid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    rows = [[kb.btn(_payment_line(p), f"ad:payv:{p.id}")] for p in await svc.user_payments(session, uid)]
    rows.append([kb.btn(t(L, "btn.back"), f"ad:u:{uid}")])
    await show(callback, t(L, "adm.pay.list" if len(rows) > 1 else "adm.pay.none", id=uid), kb.build(rows))


@router.callback_query(F.data.startswith("ad:payv:"))
async def payment_view(callback: CallbackQuery, session: AsyncSession) -> None:
    pid = num(callback, 2)
    payment = await session.get(Payment, pid) if pid is not None else None
    if payment is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    text = t(
        L, "adm.pay.card",
        id=payment.id, user=payment.user_id, months=payment.months, stars=payment.stars,
        status=payment.status, date=f"{payment.created_at:%Y-%m-%d %H:%M}", charge=esc(payment.telegram_charge_id),
    )
    rows = []
    if payment.status == "paid":
        rows.append([kb.btn(t(L, "adm.pay.refund"), f"ad:ref:{payment.id}")])
    rows.append([kb.btn(t(L, "btn.back"), f"ad:pay:{payment.user_id}")])
    await show(callback, text, kb.build(rows))


@router.callback_query(F.data.startswith("ad:ref:"))
async def refund_ask(callback: CallbackQuery, session: AsyncSession) -> None:
    pid = num(callback, 2)
    payment = await session.get(Payment, pid) if pid is not None else None
    if payment is None or payment.status != "paid":
        await callback.answer(t(L, "adm.pay.not_refundable"), show_alert=True)
        return
    rows = [
        [kb.btn(t(L, "adm.pay.yes_refund"), f"ad:refok:{pid}")],
        [kb.btn(t(L, "btn.cancel"), f"ad:payv:{pid}")],
    ]
    await show(callback, t(L, "adm.pay.confirm", stars=payment.stars, months=payment.months), kb.build(rows))


@router.callback_query(F.data.startswith("ad:refok:"))
async def refund_do(callback: CallbackQuery, session: AsyncSession) -> None:
    pid = num(callback, 2)
    payment = await session.get(Payment, pid) if pid is not None else None
    owner = await session.get(User, payment.user_id) if payment is not None else None
    if payment is None or owner is None or payment.status != "paid":
        await callback.answer(t(L, "adm.pay.not_refundable"), show_alert=True)
        return
    try:
        await callback.bot.refund_star_payment(
            user_id=owner.tg_id, telegram_payment_charge_id=payment.telegram_charge_id
        )
    except TelegramAPIError as exc:
        # If an earlier attempt reached Telegram but our record was lost, bring the record up to date.
        if "ALREADY_REFUNDED" not in str(exc).upper():
            log.warning("refund of payment %s failed: %s", pid, exc)
            await callback.answer(t(L, "adm.pay.failed", error=str(exc)[:150]), show_alert=True)
            return
    result = await svc.mark_refunded(session, callback.from_user.id, pid)
    if result == "ok":
        await safe_send(callback.bot.send_message, owner.tg_id, t(owner.language, "premium.refunded"))
    await callback.answer(t(L, "adm.pay.refunded"))
    await show_user(callback, session, owner.id, note=t(L, "adm.pay.refunded"))

