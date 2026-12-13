"""Find Players, likes, super likes, who-liked-you, block and report."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.age_policy import age_from_birth_year
from app.core.i18n import t
from app.core.limiter import RateLimiter
from app.core.validators import clean_text
from app.db.models import Profile, Swipe, User, UserPreference
from app.filters import IsRegistered
from app.services import profiles as svc
from app.services.discovery import CardData, Source, count_incoming, load_card, next_candidate
from app.services.matching import block_user, create_report, do_swipe
from app.services.premium import Limits, is_premium, limits_for
from app.services.usage import used_today
from app.states import ReportFlow
from app.ui import keyboards as kb
from app.ui.cards import render_card, render_sample
from app.ui.helpers import esc, show, show_photo
from app.ui.screens import show_main_menu, show_welcome

log = logging.getLogger(__name__)
router = Router(name="discover")

SOURCES = {"d", "s", "l", "m"}  # discovery, super likes, likes, matches (m: block/report only)


@dataclass
class Ctx:
    profile: Profile
    prefs: UserPreference
    age: int
    year: int
    premium: bool
    limits: Limits


async def load_ctx(session: AsyncSession, user: User, settings: Settings) -> Ctx | None:
    profile = await svc.load_profile(session, user.id)
    if profile is None:
        return None
    year = datetime.now(UTC).year
    premium = is_premium(user.premium_until)
    return Ctx(
        profile=profile,
        prefs=await svc.get_preferences(session, user.id),
        age=age_from_birth_year(profile.birth_year, year),
        year=year,
        premium=premium,
        limits=limits_for(premium, settings),
    )


def _parts(callback: CallbackQuery) -> list[str]:
    return (callback.data or "").split(":")


def _int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


async def safe_send(send, chat_id: int, *args, **kwargs) -> bool:
    """Send to another user. They may have blocked the bot; that must never break this user's action."""
    try:
        await send(chat_id, *args, **kwargs)
        return True
    except TelegramAPIError as exc:
        log.info("could not message %s: %s", chat_id, exc)
        return False


# ── Showing the next card ────────────────────────────────────────────────────
async def show_next(
    event: Message | CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    settings: Settings,
    src: str,
) -> None:
    if src == "m":
        from app.handlers.matches import show_matches

        await show_matches(event, session, user, lang, 0)
        return
    ctx = await load_ctx(session, user, settings)
    if ctx is None:
        await show_welcome(event, lang)
        return
    if not user.tg_username:
        rows = [[kb.btn(t(lang, "find.username_done"), "menu:find")], [kb.btn(t(lang, "btn.menu"), "menu:main")]]
        await show(event, t(lang, "find.need_username"), kb.build(rows))
        return
    if src == "l" and not ctx.limits.sees_who_liked:
        await show(event, t(lang, "likes.premium_only"), kb.build([[kb.btn(t(lang, "menu.premium"), "prem:home")]]))
        return

    candidate_id = await next_candidate(
        session, user.id, ctx.age, ctx.prefs, src, ctx.year, datetime.now(UTC)  # type: ignore[arg-type]
    )
    if candidate_id is None:
        key = "find.empty" if src == "d" else "likes.empty"
        rows = []
        if src == "d":  # a young community: help the user fill it, and show what cards look like
            rows += [
                [kb.btn(t(lang, "menu.filters"), "menu:filters")],
                [kb.invite_button(lang, settings.bot_username)],
                [kb.btn(t(lang, "btn.sample"), "find:sample")],
            ]
        rows.append([kb.btn(t(lang, "btn.menu"), "menu:main")])
        await show(event, t(lang, key), kb.build(rows))
        return

    my_games = {e.game_id for e in await svc.load_entries(session, user.id)}
    card = await load_card(session, candidate_id, my_games, ctx.prefs.filter_game_id)
    if card is None:  # data changed under us; try again from the menu rather than loop
        await show(event, t(lang, "error"), kb.back_to_menu(lang))
        return
    await show_photo(
        event, card.profile.photo_file_id, await _caption(session, user, lang, ctx, card), kb.card_keyboard(lang, card.user.id, src)
    )


async def _caption(session: AsyncSession, user: User, lang: str, ctx: Ctx, card: CardData) -> str:
    text = render_card(card.profile, card.entries, lang, show_age=card.show_age)
    kind = await session.scalar(
        select(Swipe.kind).where(Swipe.from_user_id == card.user.id, Swipe.to_user_id == user.id)
    )
    if kind == "super":
        text = t(lang, "tag.super") + "\n\n" + text
    elif kind == "like" and ctx.premium:  # free users must not learn who liked them
        text = t(lang, "tag.liked") + "\n\n" + text
    supers = max(ctx.limits.super_likes - await used_today(session, user.id, "super_likes"), 0)
    if ctx.limits.likes is None:
        counters = t(lang, "left.premium", supers=supers)
    else:
        likes = max(ctx.limits.likes - await used_today(session, user.id, "likes"), 0)
        counters = t(lang, "left.free", likes=likes, supers=supers)
    return f"{text}\n\n<i>{counters}</i>"


@router.callback_query(F.data == "menu:find", IsRegistered())
async def find(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str, settings: Settings
) -> None:
    await state.clear()
    await show_next(callback, session, user, lang, settings, "d")


@router.callback_query(F.data == "find:sample", IsRegistered())
async def sample_card(callback: CallbackQuery, state: FSMContext, lang: str, settings: Settings) -> None:
    await state.clear()
    rows = [
        [kb.invite_button(lang, settings.bot_username)],
        [kb.btn(t(lang, "btn.back"), "menu:find")],
        [kb.btn(t(lang, "btn.menu"), "menu:main")],
    ]
    await show(callback, render_sample(lang), kb.build(rows))


@router.callback_query(F.data.startswith("nx:"), IsRegistered())
async def next_card(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str, settings: Settings
) -> None:
    await state.clear()
    src = _parts(callback)[1] if len(_parts(callback)) > 1 else "d"
    await show_next(callback, session, user, lang, settings, src if src in SOURCES else "d")


# ── Like, super like, skip ───────────────────────────────────────────────────
@router.callback_query(F.data.startswith("a:"), IsRegistered())
async def act(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    settings: Settings,
    limiter: RateLimiter,
) -> None:
    parts = _parts(callback)
    if len(parts) != 4 or parts[1] not in {"like", "super", "skip"} or parts[3] not in {"d", "s", "l"}:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    kind, target_id, src = parts[1], _int(parts[2]), parts[3]
    ctx = await load_ctx(session, user, settings)
    if target_id is None or ctx is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return

    result = await do_swipe(
        session, user, ctx.age, target_id, kind, ctx.prefs.filter_game_id, ctx.limits, limiter, settings, ctx.year  # type: ignore[arg-type]
    )
    if result.status == "limit":
        key = "limit.likes" if kind == "like" else "limit.super"
        await callback.answer(t(lang, key), show_alert=True)  # the card stays, so they can still skip
        return
    if result.status == "hourly":
        await callback.answer(t(lang, "limit.hourly"), show_alert=True)
        return
    if result.status == "invalid":
        await callback.answer(t(lang, "card.unavailable"))
    elif result.status == "matched":
        await _announce_match(callback, session, user, lang, target_id, src)
        return
    elif result.status == "ok" and kind == "super":
        await _notify_super_like(callback, session, user, ctx, target_id)
    await show_next(callback, session, user, lang, settings, src)


async def _announce_match(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, other_id: int, src: str
) -> None:
    other = await session.get(User, other_id)
    other_profile = await svc.load_profile(session, other_id)
    my_profile = await svc.load_profile(session, user.id)
    if other is None or other_profile is None or my_profile is None or not other.tg_username or not user.tg_username:
        await show(callback, t(lang, "error"), kb.back_to_menu(lang))
        return
    text = t(lang, "match.text", name=esc(other_profile.display_name), username=esc(other.tg_username))
    await show(callback, text, kb.match_keyboard(lang, other.tg_username, src))

    prefs = await session.get(UserPreference, other_id)
    if prefs is None or prefs.notify_matches:
        other_text = t(other.language, "match.text", name=esc(my_profile.display_name), username=esc(user.tg_username))
        await safe_send(
            callback.bot.send_message, other.tg_id, other_text,
            reply_markup=kb.match_keyboard(other.language, user.tg_username, "d"),
        )


async def _notify_super_like(
    callback: CallbackQuery, session: AsyncSession, user: User, ctx: Ctx, target_id: int
) -> None:
    """A super like reveals the sender to the receiver, as a card they can like back."""
    target = await session.get(User, target_id)
    prefs = await session.get(UserPreference, target_id)
    if target is None or (prefs is not None and not prefs.notify_super_likes):
        return
    target_games = {e.game_id for e in await svc.load_entries(session, target_id)}
    card = await load_card(session, user.id, target_games, None)
    if card is None:
        return
    caption = t(target.language, "tag.super") + "\n\n" + render_card(
        card.profile, card.entries, target.language, show_age=card.show_age
    )
    await safe_send(
        callback.bot.send_photo, target.tg_id, card.profile.photo_file_id,
        caption=caption, reply_markup=kb.card_keyboard(target.language, user.id, "s"),
    )


# ── Who liked you ────────────────────────────────────────────────────────────
@router.callback_query(F.data == "menu:likes", IsRegistered())
async def likes_home(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str, settings: Settings
) -> None:
    await state.clear()
    ctx = await load_ctx(session, user, settings)
    if ctx is None:
        await show_welcome(callback, lang)
        return
    n_super = await count_incoming(session, user.id, ctx.age, "super", ctx.year)
    n_like = await count_incoming(session, user.id, ctx.age, "like", ctx.year)
    rows = []
    if n_super:
        rows.append([kb.btn(t(lang, "likes.view_super", n=n_super), "lk:s")])
    if ctx.limits.sees_who_liked:
        if n_like:
            rows.append([kb.btn(t(lang, "likes.view_likes", n=n_like), "lk:l")])
        text = t(lang, "likes.premium", likes=n_like, supers=n_super)
    else:
        rows.append([kb.btn(t(lang, "likes.see_who"), "prem:home")])
        text = t(lang, "likes.free", likes=n_like, supers=n_super)
    rows.append([kb.btn(t(lang, "btn.menu"), "menu:main")])
    await show(callback, text, kb.build(rows))


@router.callback_query(F.data.in_({"lk:s", "lk:l"}), IsRegistered())
async def view_likes(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, settings: Settings) -> None:
    await show_next(callback, session, user, lang, settings, _parts(callback)[1])


# ── Block ────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith("bl:"), IsRegistered())
async def block_confirm(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    parts = _parts(callback)
    target_id = _int(parts[1]) if len(parts) == 3 else None
    profile = await svc.load_profile(session, target_id) if target_id else None
    if profile is None or parts[2] not in SOURCES:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    rows = [[kb.btn(t(lang, "btn.yes_block"), f"blok:{target_id}:{parts[2]}"), kb.btn(t(lang, "btn.cancel"), f"nx:{parts[2]}")]]
    await show(callback, t(lang, "block.confirm", name=esc(profile.display_name)), kb.build(rows))


@router.callback_query(F.data.startswith("blok:"), IsRegistered())
async def block_do(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, settings: Settings
) -> None:
    parts = _parts(callback)
    target_id = _int(parts[1]) if len(parts) == 3 else None
    if target_id is None or parts[2] not in SOURCES or target_id == user.id:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await block_user(session, user.id, target_id)
    await callback.answer(t(lang, "block.done"))
    await show_next(callback, session, user, lang, settings, parts[2])


# ── Report ───────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith("rp:"), IsRegistered())
async def report_start(callback: CallbackQuery, lang: str) -> None:
    parts = _parts(callback)
    target_id = _int(parts[1]) if len(parts) == 3 else None
    if target_id is None or parts[2] not in SOURCES:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await show(callback, t(lang, "report.title"), kb.report_reasons(lang, target_id, parts[2]))


@router.callback_query(F.data.startswith("rpr:"), IsRegistered())
async def report_reason(callback: CallbackQuery, state: FSMContext, user: User, lang: str) -> None:
    parts = _parts(callback)
    target_id = _int(parts[1]) if len(parts) == 4 else None
    if target_id is None or target_id == user.id or parts[2] not in kb.REPORT_REASONS or parts[3] not in SOURCES:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await state.clear()
    await state.set_state(ReportFlow.details)
    await state.update_data(target=target_id, reason=parts[2], src=parts[3])
    rows = [[kb.btn(t(lang, "btn.skip"), "rps:skip")], [kb.btn(t(lang, "btn.cancel"), f"nx:{parts[3]}")]]
    await show(callback, t(lang, "report.details"), kb.build(rows))


async def _submit_report(
    event: Message | CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str, details: str
) -> None:
    data = await state.get_data()
    await state.clear()
    result = await create_report(session, user.id, data["target"], data["reason"], details)
    rows = [
        [kb.btn(t(lang, "act.block"), f"bl:{data['target']}:{data['src']}")],
        [kb.btn(t(lang, "match.continue"), f"nx:{data['src']}")],
    ]
    await show(event, t(lang, "report.thanks" if result == "ok" else "report.duplicate"), kb.build(rows))


@router.callback_query(ReportFlow.details, F.data == "rps:skip")
async def report_skip(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await _submit_report(callback, state, session, user, lang, "")


@router.message(ReportFlow.details, F.text)
async def report_details(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    if message.text.startswith("/"):
        await message.answer(t(lang, "err.command_in_flow"))
        return
    details = clean_text(message.text, 500, allow_newlines=True)
    if details is None:
        await message.answer(t(lang, "report.too_long"))
        return
    await _submit_report(message, state, session, user, lang, details)


@router.message(ReportFlow.details)
async def report_wrong_input(message: Message, lang: str) -> None:
    await message.answer(t(lang, "err.use_buttons"))
