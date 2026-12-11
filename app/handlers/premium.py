"""Premium: plan list and payment with Telegram Stars (currency XTR)."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.i18n import t
from app.db.models import Payment, User
from app.filters import IsRegistered
from app.services.premium import PLAN_BY_MONTHS, PLANS, Plan, extend_premium, is_premium, stars_for
from app.ui import keyboards as kb
from app.ui.helpers import show

log = logging.getLogger(__name__)
router = Router(name="premium")

PAYLOAD_PREFIX = "premium:"


def _plan_from_payload(payload: str) -> Plan | None:
    if not payload.startswith(PAYLOAD_PREFIX):
        return None
    try:
        return PLAN_BY_MONTHS.get(int(payload[len(PAYLOAD_PREFIX) :]))
    except ValueError:
        return None


def plan_label(lang: str, plan: Plan, stars: int) -> str:
    label = f"{t(lang, f'premium.months.{plan.months}')} — {stars} ⭐"
    return f"{label} (−{plan.discount_pct}%)" if plan.discount_pct else label


@router.callback_query(F.data == "prem:home", IsRegistered())
async def home(callback: CallbackQuery, user: User, lang: str, settings: Settings) -> None:
    text = t(
        lang,
        "premium.info",
        free_likes=settings.free_likes_per_day,
        free_super=settings.free_super_likes_per_day,
        prem_super=settings.premium_super_likes_per_day,
    )
    if is_premium(user.premium_until):
        text = t(lang, "premium.active", date=user.premium_until.date().isoformat()) + "\n\n" + text
    rows = [
        [kb.btn(plan_label(lang, p, stars_for(settings.premium_month_stars, p)), f"prem:buy:{p.months}")]
        for p in PLANS
    ]
    rows.append([kb.btn(t(lang, "btn.menu"), "menu:main")])
    await show(callback, text, kb.build(rows))


@router.callback_query(F.data.startswith("prem:buy:"), IsRegistered())
async def buy(callback: CallbackQuery, lang: str, settings: Settings) -> None:
    try:
        plan = PLAN_BY_MONTHS.get(int((callback.data or "").split(":")[2]))
    except (IndexError, ValueError):
        plan = None
    if plan is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    stars = stars_for(settings.premium_month_stars, plan)
    title = t(lang, "premium.invoice_title")
    await callback.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=title,
        description=t(lang, "premium.invoice_desc", period=t(lang, f"premium.months.{plan.months}")),
        payload=f"{PAYLOAD_PREFIX}{plan.months}",
        provider_token="",  # Telegram Stars need no provider
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=stars)],
    )


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery, lang: str, settings: Settings) -> None:
    plan = _plan_from_payload(query.invoice_payload)
    ok = (
        plan is not None
        and query.currency == "XTR"
        and query.total_amount == stars_for(settings.premium_month_stars, plan)
    )
    await query.answer(ok=ok, error_message=None if ok else t(lang, "premium.price_changed"))


@router.message(F.successful_payment)
async def paid(message: Message, session: AsyncSession, user: User, lang: str, settings: Settings) -> None:
    payment = message.successful_payment
    plan = _plan_from_payload(payment.invoice_payload)
    if plan is None or payment.currency != "XTR":
        # Money arrived for something we do not recognise. Do not guess: log it and tell the user.
        log.error("unrecognised payment %s from user %s", payment.telegram_payment_charge_id, user.id)
        await message.answer(t(lang, "premium.contact_admin"))
        return

    charge_id = payment.telegram_payment_charge_id
    if await session.scalar(select(Payment.id).where(Payment.telegram_charge_id == charge_id)):
        return  # Telegram delivered the same payment twice: premium is already granted

    until = extend_premium(user.premium_until, plan.months)
    session.add(
        Payment(
            user_id=user.id,
            months=plan.months,
            stars=payment.total_amount,
            telegram_charge_id=charge_id,
            premium_until=until,
        )
    )
    try:
        await session.flush()
    except IntegrityError:  # the same payment arrived in parallel
        await session.rollback()
        return
    user.premium_until = until
    await message.answer(t(lang, "premium.thanks", date=until.date().isoformat()), reply_markup=kb.back_to_menu(lang))
