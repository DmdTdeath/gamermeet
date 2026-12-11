"""Search Filters: game, rank, server, country, city, age range, gender, play style, looking for."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.age_policy import MAX_AGE, MIN_AGE, age_from_birth_year, effective_range
from app.core.countries import country_flag, country_name, search_countries
from app.core.i18n import t
from app.core.validators import normalize_city
from app.db.models import Gender, LookingFor, PlayStyle, Rank, Server, User
from app.filters import IsRegistered
from app.services import profiles as svc
from app.states import FilterInput
from app.ui import keyboards as kb
from app.ui.helpers import esc, show

router = Router(name="filters")
router.callback_query.filter(IsRegistered())


def parse_age_range(raw: str) -> tuple[int | None, int | None] | None:
    """'16-18' -> (16, 18); '18+' -> (18, None). None if it is not a valid range."""
    raw = raw.strip().replace("–", "-").replace("—", "-")
    if m := re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", raw):
        lo, hi = int(m[1]), int(m[2])
    elif m := re.fullmatch(r"(\d{1,2})\s*\+", raw):
        lo, hi = int(m[1]), None
    else:
        return None
    if not MIN_AGE <= lo <= MAX_AGE or (hi is not None and (hi < lo or hi > MAX_AGE)):
        return None
    return lo, hi


async def _value_lines(session: AsyncSession, user: User, lang: str) -> tuple[str, bool]:
    prefs = await svc.get_preferences(session, user.id)
    profile = await svc.load_profile(session, user.id)
    any_ = t(lang, "fil.any")
    game = await svc.get_game(session, prefs.filter_game_id) if prefs.filter_game_id else None

    async def rank_name(order: int | None) -> str:
        if order is None or game is None:
            return any_
        name = await session.scalar(
            select(Rank.name).where(Rank.game_id == game.id, Rank.sort_order == order, Rank.is_active.is_(True))
        )
        return esc(name or any_)

    server = await session.get(Server, prefs.filter_server_id) if prefs.filter_server_id else None
    country = (
        f"{country_flag(prefs.filter_country_code)} {esc(country_name(prefs.filter_country_code, lang))}"
        if prefs.filter_country_code
        else any_
    )
    year = datetime.now(UTC).year
    age = age_from_birth_year(profile.birth_year, year) if profile else 18
    if prefs.age_min is None and prefs.age_max is None:
        age_text = t(lang, "fil.default")
    else:
        age_text = f"{prefs.age_min or MIN_AGE}–{prefs.age_max or MAX_AGE}"
    rng = effective_range(age, prefs.age_min, prefs.age_max)
    note = t(lang, "fil.age_shown", lo=rng[0], hi=rng[1]) if rng else t(lang, "fil.age_none")

    def pick(prefix: str, value: str | None) -> str:
        return t(lang, f"{prefix}.{value}") if value else any_

    lines = [
        t(lang, "fil.title"),
        "",
        f"🎮 {t(lang, 'fil.game')}: {esc(f'{game.emoji} {game.name}') if game else any_}",
    ]
    if game:
        lines += [
            f"🏆 {t(lang, 'fil.rank_from')}: {await rank_name(prefs.rank_min_order)}",
            f"🏆 {t(lang, 'fil.rank_to')}: {await rank_name(prefs.rank_max_order)}",
            f"🌐 {t(lang, 'fil.server')}: {esc(server.name) if server else any_}",
        ]
    lines += [
        f"🌍 {t(lang, 'fil.country')}: {country}",
        f"🏙 {t(lang, 'fil.city')}: {esc(prefs.filter_city_norm.title()) if prefs.filter_city_norm else any_}",
        f"🎂 {t(lang, 'fil.age')}: {age_text}",
        f"   <i>{note}</i>",
        f"⚧ {t(lang, 'fil.gender')}: {pick('gender', prefs.filter_gender)}",
        f"🕹 {t(lang, 'fil.style')}: {pick('style', prefs.filter_play_style)}",
        f"🎯 {t(lang, 'fil.looking_for')}: {pick('looking', prefs.filter_looking_for)}",
    ]
    return "\n".join(lines), game is not None


async def show_filters(event: Message | CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    text, has_game = await _value_lines(session, user, lang)
    b = kb.btn
    rows = [[b(f"🎮 {t(lang, 'fil.game')}", "f:game")]]
    if has_game:
        rows.append([b(f"🏆 {t(lang, 'fil.rank_from')}", "f:rmin"), b(f"🏆 {t(lang, 'fil.rank_to')}", "f:rmax")])
        rows.append([b(f"🌐 {t(lang, 'fil.server')}", "f:server")])
    rows += [
        [b(f"🌍 {t(lang, 'fil.country')}", "f:country"), b(f"🏙 {t(lang, 'fil.city')}", "f:city")],
        [b(f"🎂 {t(lang, 'fil.age')}", "f:age"), b(f"⚧ {t(lang, 'fil.gender')}", "f:gen")],
        [b(f"🕹 {t(lang, 'fil.style')}", "f:sty"), b(f"🎯 {t(lang, 'fil.looking_for')}", "f:lf")],
        [b(t(lang, "fil.reset"), "f:reset")],
        [b(t(lang, "fil.search"), "menu:find"), b(t(lang, "btn.menu"), "menu:main")],
    ]
    await show(event, text, kb.build(rows))


def _any_row(lang: str, data: str) -> list:
    return [kb.btn(t(lang, "fil.any_btn"), data)]


def _back_row(lang: str) -> list:
    return [kb.btn(t(lang, "btn.back"), "f:home")]


# ── Entry points ─────────────────────────────────────────────────────────────
@router.callback_query(F.data.in_({"menu:filters", "f:home"}))
async def home(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await show_filters(callback, session, user, lang)


@router.callback_query(F.data == "f:reset")
async def reset(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    prefs = await svc.get_preferences(session, user.id)
    for field in (
        "filter_game_id", "rank_min_order", "rank_max_order", "filter_country_code", "filter_city_norm",
        "filter_server_id", "age_min", "age_max", "filter_gender", "filter_play_style", "filter_looking_for",
    ):
        setattr(prefs, field, None)
    await session.flush()
    await show_filters(callback, session, user, lang)


# ── Game, rank, server ───────────────────────────────────────────────────────
@router.callback_query(F.data == "f:game")
async def pick_game(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    games = await svc.active_games(session)
    buttons = [kb.btn(f"{g.emoji} {g.name}", f"f:sg:{g.id}") for g in games]
    rows = kb.grid(buttons, 2) + [_any_row(lang, "f:sg:0"), _back_row(lang)]
    await show(callback, t(lang, "fil.pick_game"), kb.build(rows))


@router.callback_query(F.data.startswith("f:sg:"))
async def set_game(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    value = _num(callback)
    prefs = await svc.get_preferences(session, user.id)
    game = await svc.get_game(session, value) if value else None
    if value and game is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    if (game.id if game else None) != prefs.filter_game_id:  # rank and server belong to one game
        prefs.rank_min_order = prefs.rank_max_order = prefs.filter_server_id = None
    prefs.filter_game_id = game.id if game else None
    await session.flush()
    await show_filters(callback, session, user, lang)


async def _rank_picker(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, which: str) -> None:
    prefs = await svc.get_preferences(session, user.id)
    if not prefs.filter_game_id:
        await callback.answer(t(lang, "fil.pick_game_first"), show_alert=True)
        return
    ranks = await svc.game_ranks(session, prefs.filter_game_id)
    rows = kb.grid([kb.btn(r.name, f"f:sr:{which}:{r.id}") for r in ranks], 2)
    rows += [_any_row(lang, f"f:sr:{which}:0"), _back_row(lang)]
    await show(callback, t(lang, f"fil.pick_rank_{which}"), kb.build(rows))


@router.callback_query(F.data == "f:rmin")
async def pick_rank_min(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await _rank_picker(callback, session, user, lang, "min")


@router.callback_query(F.data == "f:rmax")
async def pick_rank_max(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await _rank_picker(callback, session, user, lang, "max")


@router.callback_query(F.data.startswith("f:sr:"))
async def set_rank(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    parts = (callback.data or "").split(":")
    prefs = await svc.get_preferences(session, user.id)
    rank = await session.get(Rank, int(parts[3])) if len(parts) == 4 and parts[3].isdigit() and int(parts[3]) else None
    if len(parts) != 4 or parts[2] not in {"min", "max"} or not prefs.filter_game_id or (
        parts[3] != "0" and (rank is None or rank.game_id != prefs.filter_game_id)
    ):
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    order = rank.sort_order if rank else None
    if parts[2] == "min":
        prefs.rank_min_order = order
        if order is not None and prefs.rank_max_order is not None and prefs.rank_max_order < order:
            prefs.rank_max_order = None
    else:
        prefs.rank_max_order = order
        if order is not None and prefs.rank_min_order is not None and prefs.rank_min_order > order:
            prefs.rank_min_order = None
    await session.flush()
    await show_filters(callback, session, user, lang)


@router.callback_query(F.data == "f:server")
async def pick_server(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    prefs = await svc.get_preferences(session, user.id)
    if not prefs.filter_game_id:
        await callback.answer(t(lang, "fil.pick_game_first"), show_alert=True)
        return
    servers = await svc.game_servers(session, prefs.filter_game_id)
    rows = kb.grid([kb.btn(s.name, f"f:ss:{s.id}") for s in servers], 2) + [_any_row(lang, "f:ss:0"), _back_row(lang)]
    await show(callback, t(lang, "fil.pick_server"), kb.build(rows))


@router.callback_query(F.data.startswith("f:ss:"))
async def set_server(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    value = _num(callback)
    prefs = await svc.get_preferences(session, user.id)
    server = await session.get(Server, value) if value else None
    if value and (server is None or server.game_id != prefs.filter_game_id):
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    prefs.filter_server_id = server.id if server else None
    await session.flush()
    await show_filters(callback, session, user, lang)


def _num(callback: CallbackQuery) -> int | None:
    value = (callback.data or "").rsplit(":", 1)[-1]
    return int(value) if value.isdigit() else None


# ── Country, city, age (typed) ───────────────────────────────────────────────
@router.callback_query(F.data == "f:country")
async def ask_country(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(FilterInput.country)
    rows = [[kb.btn(f"{country_flag(c)} {country_name(c, lang)}", f"f:sc:{c}")] for c in kb.POPULAR_COUNTRIES[:6]]
    rows += [_any_row(lang, "f:sc:any"), _back_row(lang)]
    await show(callback, t(lang, "fil.ask_country"), kb.build(rows))


@router.message(FilterInput.country, F.text)
async def country_text(message: Message, lang: str) -> None:
    if message.text.startswith("/"):
        await message.answer(t(lang, "err.command_in_flow"))
        return
    codes = search_countries(message.text, lang)
    if not codes:
        await message.answer(t(lang, "err.country"))
        return
    rows = [[kb.btn(f"{country_flag(c)} {country_name(c, lang)}", f"f:sc:{c}")] for c in codes]
    await message.answer(t(lang, "reg.country_pick"), reply_markup=kb.build(rows + [_back_row(lang)]))


@router.callback_query(F.data.startswith("f:sc:"))
async def set_country(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    code = (callback.data or "").rsplit(":", 1)[-1]
    if code != "any" and (len(code) != 2 or not code.isalpha() or country_name(code, "en") == code.upper()):
        await callback.answer(t(lang, "err.country"), show_alert=True)
        return
    await state.clear()
    prefs = await svc.get_preferences(session, user.id)
    prefs.filter_country_code = None if code == "any" else code.upper()
    await session.flush()
    await show_filters(callback, session, user, lang)


@router.callback_query(F.data == "f:city")
async def ask_city(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(FilterInput.city)
    await show(callback, t(lang, "fil.ask_city"), kb.build([_any_row(lang, "f:sci:any"), _back_row(lang)]))


@router.message(FilterInput.city, F.text)
async def city_text(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    city = normalize_city(message.text)
    if city is None:
        await message.answer(t(lang, "err.city"))
        return
    prefs = await svc.get_preferences(session, user.id)
    prefs.filter_city_norm = city[1]
    await session.flush()
    await state.clear()
    await show_filters(message, session, user, lang)


@router.callback_query(F.data == "f:sci:any")
async def clear_city(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    prefs = await svc.get_preferences(session, user.id)
    prefs.filter_city_norm = None
    await session.flush()
    await show_filters(callback, session, user, lang)


@router.callback_query(F.data == "f:age")
async def ask_age(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    profile = await svc.load_profile(session, user.id)
    age = age_from_birth_year(profile.birth_year, datetime.now(UTC).year) if profile else 18
    await state.set_state(FilterInput.age)
    key = "fil.ask_age_minor" if age < 18 else "fil.ask_age_adult"
    await show(callback, t(lang, key), kb.build([_any_row(lang, "f:sa:any"), _back_row(lang)]))


@router.message(FilterInput.age, F.text)
async def age_text(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    parsed = parse_age_range(message.text)
    if parsed is None:
        await message.answer(t(lang, "fil.err_age"))
        return
    prefs = await svc.get_preferences(session, user.id)
    prefs.age_min, prefs.age_max = parsed
    await session.flush()
    await state.clear()
    await show_filters(message, session, user, lang)


@router.callback_query(F.data == "f:sa:any")
async def clear_age(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    prefs = await svc.get_preferences(session, user.id)
    prefs.age_min = prefs.age_max = None
    await session.flush()
    await show_filters(callback, session, user, lang)


@router.message(FilterInput.country)
@router.message(FilterInput.city)
@router.message(FilterInput.age)
async def wrong_input(message: Message, lang: str) -> None:
    await message.answer(t(lang, "err.use_buttons"))


# ── Gender, style, looking for ───────────────────────────────────────────────
async def _choice_screen(callback: CallbackQuery, lang: str, prefix: str, values, data_prefix: str) -> None:
    rows = [[kb.btn(t(lang, f"{prefix}.{v.value}"), f"{data_prefix}:{v.value}")] for v in values]
    rows += [_any_row(lang, f"{data_prefix}:any"), _back_row(lang)]
    await show(callback, t(lang, "fil.pick_one"), kb.build(rows))


@router.callback_query(F.data == "f:gen")
async def pick_gender(callback: CallbackQuery, lang: str) -> None:
    await _choice_screen(callback, lang, "gender", Gender, "f:sgen")


@router.callback_query(F.data == "f:sty")
async def pick_style(callback: CallbackQuery, lang: str) -> None:
    await _choice_screen(callback, lang, "style", PlayStyle, "f:ssty")


@router.callback_query(F.data == "f:lf")
async def pick_looking(callback: CallbackQuery, lang: str) -> None:
    await _choice_screen(callback, lang, "looking", LookingFor, "f:slf")


async def _set_choice(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, field: str, allowed) -> None:
    value = (callback.data or "").rsplit(":", 1)[-1]
    if value != "any" and value not in {v.value for v in allowed}:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    prefs = await svc.get_preferences(session, user.id)
    setattr(prefs, field, None if value == "any" else value)
    await session.flush()
    await show_filters(callback, session, user, lang)


@router.callback_query(F.data.startswith("f:sgen:"))
async def set_gender(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await _set_choice(callback, session, user, lang, "filter_gender", Gender)


@router.callback_query(F.data.startswith("f:ssty:"))
async def set_style(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await _set_choice(callback, session, user, lang, "filter_play_style", PlayStyle)


@router.callback_query(F.data.startswith("f:slf:"))
async def set_looking(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await _set_choice(callback, session, user, lang, "filter_looking_for", LookingFor)
