"""Registration and profile editing.

Both use the same steps. FSM data holds `mode` ("reg" or "edit"), the list of
`steps` to run and `pos`. Each step stores its value in the FSM data. When the
last step is done, `finish` either creates the profile (reg) or writes only the
edited fields (edit).
"""

from __future__ import annotations

from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.age_policy import MIN_AGE, age_change_problem, age_from_birth_year
from app.core.countries import country_name, search_countries
from app.core.i18n import t
from app.core.validators import clean_text, has_contact_or_link, normalize_city, parse_age
from app.db.models import Rank, Server, User
from app.services import profiles as svc
from app.services.premium import is_premium
from app.states import Flow
from app.ui import keyboards as kb
from app.ui.helpers import esc, show
from app.ui.screens import show_main_menu, show_profile

router = Router(name="flow")

REG_STEPS = ["name", "country", "city", "age", "gender", "photo", "games", "bio"]
EDIT_STEPS = {
    "name": ["name"],
    "photo": ["photo"],
    "location": ["country", "city"],
    "bio": ["bio"],
    "gender": ["gender"],
    "age": ["age"],
}


def _arg(callback: CallbackQuery, index: int = 1) -> str:
    parts = (callback.data or "").split(":")
    return parts[index] if len(parts) > index else ""


def _int_arg(callback: CallbackQuery, index: int = 2) -> int | None:
    try:
        return int(_arg(callback, index))
    except ValueError:
        return None


def _default_name(user: User) -> str:
    return clean_text(user.first_name or "", 32, min_len=2) or "Player"


# ── Engine ───────────────────────────────────────────────────────────────────
async def start_flow(
    event: Message | CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    lang: str,
    user: User,
    mode: str,
    steps: list[str],
    **extra: object,
) -> None:
    await state.clear()
    initial: dict[str, object] = {"results": [], "queue": [], **extra}
    await state.update_data(mode=mode, steps=steps, pos=0, **initial)
    await prompt(steps[0], event, state, session, lang, user)


async def advance(
    event: Message | CallbackQuery, state: FSMContext, session: AsyncSession, lang: str, user: User
) -> None:
    data = await state.get_data()
    pos = data["pos"] + 1
    if pos < len(data["steps"]):
        await state.update_data(pos=pos)
        await prompt(data["steps"][pos], event, state, session, lang, user)
    else:
        await finish(event, state, session, lang, user)


async def prompt(
    step: str,
    event: Message | CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    lang: str,
    user: User,
) -> None:
    data = await state.get_data()
    edit = data.get("mode") == "edit"
    cancel = kb.build(kb.cancel_row(lang, edit))

    if step == "name":
        await state.set_state(Flow.name)
        rows = [[kb.btn(t(lang, "reg.use_name", name=esc(_default_name(user))), "name:use")]]
        await show(event, t(lang, "reg.name"), kb.build(rows + kb.cancel_row(lang, edit)))
    elif step == "country":
        await state.set_state(Flow.country)
        await show(event, t(lang, "reg.country"), kb.country_picker(lang, edit))
    elif step == "city":
        await state.set_state(Flow.city)
        await show(event, t(lang, "reg.city"), cancel)
    elif step == "age":
        await state.set_state(Flow.age)
        await show(event, t(lang, "reg.age"), cancel)
    elif step == "gender":
        await state.set_state(Flow.gender)
        await show(event, t(lang, "reg.gender"), kb.gender_picker(lang, edit))
    elif step == "photo":
        await state.set_state(Flow.photo)
        await show(event, t(lang, "reg.photo"), cancel)
    elif step == "games":
        if data.get("queue"):  # editing one existing game: go straight to its questions
            await ask_next_game(event, state, session, lang, user)
            return
        games = await svc.active_games(session, set(data.get("owned", [])))
        if not games:
            await state.clear()
            await show(event, t(lang, "err.no_more_games"), kb.back_to_menu(lang))
            return
        await state.set_state(Flow.games)
        selected = set(data.get("selected", []))
        await show(event, t(lang, "reg.games"), kb.games_picker(lang, games, selected, edit))
    elif step == "bio":
        await state.set_state(Flow.bio)
        rows = [[kb.btn(t(lang, "btn.skip"), "bio:skip")]]
        await show(event, t(lang, "reg.bio"), kb.build(rows + kb.cancel_row(lang, edit)))
    else:  # pragma: no cover - a programming error, not user input
        raise ValueError(f"unknown step {step!r}")


async def finish(
    event: Message | CallbackQuery, state: FSMContext, session: AsyncSession, lang: str, user: User
) -> None:
    data = await state.get_data()
    if data["mode"] == "reg":
        await svc.create_profile(session, user, data)
    else:
        await svc.apply_edit(session, user, data)

    await state.clear()
    if data["mode"] == "reg":
        text = t(lang, "reg.done")
        if not user.tg_username:
            text += "\n\n" + t(lang, "reg.no_username")
        await show(event, text, kb.main_menu(lang))
    else:
        await show_profile(event, session, user, lang)


# ── Shared handlers ──────────────────────────────────────────────────────────
@router.callback_query(F.data == "flow:cancel")
async def cancel(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    if user.is_registered:
        await show_profile(callback, session, user, lang)
    else:
        await show_main_menu(callback, session, user, lang)


@router.message(StateFilter(Flow), F.text.startswith("/"))
async def command_inside_flow(message: Message, lang: str) -> None:
    await message.answer(t(lang, "err.command_in_flow"))


# ── name ─────────────────────────────────────────────────────────────────────
@router.callback_query(Flow.name, F.data == "name:use")
async def use_telegram_name(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    await state.update_data(name=_default_name(user))
    await advance(callback, state, session, lang, user)


@router.message(Flow.name, F.text)
async def on_name(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    name = clean_text(message.text, 32, min_len=2)
    if name is None:
        await message.answer(t(lang, "err.name"))
        return
    if has_contact_or_link(name):
        await message.answer(t(lang, "err.no_links"))
        return
    await state.update_data(name=name)
    await advance(message, state, session, lang, user)


# ── country, city ────────────────────────────────────────────────────────────
@router.callback_query(Flow.country, F.data.startswith("country:"))
async def on_country_button(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    code = _arg(callback)
    if not code.isalpha() or len(code) != 2 or country_name(code, "en") == code.upper():
        await callback.answer(t(lang, "err.country"), show_alert=True)
        return
    await state.update_data(country=code.upper())
    await advance(callback, state, session, lang, user)


@router.callback_query(Flow.country, F.data == "countries:more")
async def more_countries(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    edit = (await state.get_data()).get("mode") == "edit"
    await show(callback, t(lang, "reg.country"), kb.country_picker(lang, edit, more=True))


@router.message(Flow.country, F.text)
async def on_country_text(message: Message, lang: str) -> None:
    codes = search_countries(message.text, lang)
    if not codes:
        await message.answer(t(lang, "err.country"))
        return
    await message.answer(t(lang, "reg.country_pick"), reply_markup=kb.country_results(lang, codes))


@router.message(Flow.city, F.text)
async def on_city(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    city = normalize_city(message.text)
    if city is None:
        await message.answer(t(lang, "err.city"))
        return
    await state.update_data(city=city[0], city_norm=city[1])
    await advance(message, state, session, lang, user)


# ── age ──────────────────────────────────────────────────────────────────────
async def _age_problem(state: FSMContext, session: AsyncSession, user: User, age: int) -> str | None:
    """Why this user may not give this age, as a translation key, or None."""
    now = datetime.now(UTC)
    if (await state.get_data()).get("mode") == "edit":
        profile = await svc.load_profile(session, user.id)
        birth_year, changed_at = profile.birth_year, profile.age_changed_at
    else:  # someone who deleted their account cannot come back on the other side of 18
        birth_year, changed_at = user.past_birth_year, None
    if birth_year is None:
        return None
    problem = age_change_problem(
        age_from_birth_year(birth_year, now.year), age, changed_at, now, unlimited=is_premium(user.premium_until)
    )
    return f"err.age_{problem}" if problem else None


@router.message(Flow.age, F.text)
async def on_age(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    age = parse_age(message.text, MIN_AGE)
    if age is None:
        key = "err.age_young" if message.text.strip().isdecimal() and int(message.text.strip()) < MIN_AGE else "err.age"
        await message.answer(t(lang, key))
        return
    problem = await _age_problem(state, session, user, age)
    if problem:
        edit = (await state.get_data()).get("mode") == "edit"
        await message.answer(t(lang, problem), reply_markup=kb.build(kb.cancel_row(lang, edit)) if edit else None)
        return
    await state.update_data(age=age)
    await state.set_state(Flow.age_confirm)
    edit = (await state.get_data()).get("mode") == "edit"
    rows = [[kb.btn(t(lang, "age.yes", age=age), "age:ok"), kb.btn(t(lang, "age.redo"), "age:redo")]]
    rows += kb.cancel_row(lang, edit)
    await message.answer(t(lang, "reg.age_confirm", age=age), reply_markup=kb.build(rows))


@router.callback_query(Flow.age_confirm, F.data == "age:ok")
async def age_ok(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await advance(callback, state, session, lang, user)


@router.callback_query(Flow.age_confirm, F.data == "age:redo")
async def age_redo(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await prompt("age", callback, state, session, lang, user)


# ── gender, photo, bio ───────────────────────────────────────────────────────
@router.callback_query(Flow.gender, F.data.startswith("gender:"))
async def on_gender(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    value = _arg(callback)
    if value != "skip" and value not in {g.value for g in kb.SELECTABLE_GENDERS}:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await state.update_data(gender=None if value == "skip" else value)
    await advance(callback, state, session, lang, user)


@router.message(Flow.photo, F.photo)
async def on_photo(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.update_data(photo=message.photo[-1].file_id)
    await advance(message, state, session, lang, user)


@router.message(Flow.photo)
async def on_photo_wrong(message: Message, lang: str) -> None:
    await message.answer(t(lang, "err.photo"))


@router.callback_query(Flow.bio, F.data == "bio:skip")
async def bio_skip(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.update_data(bio="")
    await advance(callback, state, session, lang, user)


@router.message(Flow.bio, F.text)
async def on_bio(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    bio = clean_text(message.text, 300, allow_newlines=True)
    if bio is None:
        await message.answer(t(lang, "err.bio"))
        return
    if has_contact_or_link(bio):
        await message.answer(t(lang, "err.no_links"))
        return
    await state.update_data(bio=bio)
    await advance(message, state, session, lang, user)


# ── games: pick one or more, then rank and server for each ───────────────────
@router.callback_query(Flow.games, F.data.startswith("games:toggle:"))
async def toggle_game(callback: CallbackQuery, state: FSMContext, session: AsyncSession, lang: str) -> None:
    game_id = _int_arg(callback)
    data = await state.get_data()
    if game_id is None or await svc.get_game(session, game_id) is None:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    selected: list[int] = list(data.get("selected", []))
    if game_id in selected:
        selected.remove(game_id)
    else:
        selected.append(game_id)
    await state.update_data(selected=selected)
    games = await svc.active_games(session, set(data.get("owned", [])))
    await show(callback, t(lang, "reg.games"), kb.games_picker(lang, games, set(selected), data.get("mode") == "edit"))


@router.callback_query(Flow.games, F.data == "games:done")
async def games_done(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    data = await state.get_data()
    selected = data.get("selected", [])
    if not selected:
        await callback.answer(t(lang, "err.pick_game"), show_alert=True)
        return
    await state.update_data(queue=list(selected), results=[])
    await ask_next_game(callback, state, session, lang, user)


async def ask_next_game(
    event: Message | CallbackQuery, state: FSMContext, session: AsyncSession, lang: str, user: User
) -> None:
    data = await state.get_data()
    queue: list[int] = list(data.get("queue", []))
    game = None
    while queue:
        game = await svc.get_game(session, queue[0])
        if game is not None:
            break
        queue.pop(0)  # the game was disabled meanwhile
    if game is None:
        await state.update_data(queue=[])
        await advance(event, state, session, lang, user)
        return
    await state.update_data(queue=queue, current={"game_id": game.id})
    await state.set_state(Flow.rank)
    ranks = await svc.game_ranks(session, game.id)
    await show(
        event,
        t(lang, "reg.rank", game=esc(game.name)),
        kb.ranks_picker(lang, ranks, data.get("mode") == "edit"),
    )


@router.callback_query(Flow.rank, F.data.startswith("rank:"))
async def on_rank(callback: CallbackQuery, state: FSMContext, session: AsyncSession, lang: str) -> None:
    rank_id = _int_arg(callback, 1)
    data = await state.get_data()
    current = data["current"]
    rank = await session.get(Rank, rank_id) if rank_id is not None else None
    if rank is None or rank.game_id != current["game_id"] or not rank.is_active:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    await state.update_data(current={**current, "rank_id": rank.id})
    await state.set_state(Flow.server)
    game = await svc.get_game(session, current["game_id"])
    servers = await svc.game_servers(session, current["game_id"])
    await show(
        callback,
        t(lang, "reg.server", game=esc(game.name if game else "")),
        kb.servers_picker(lang, servers, data.get("mode") == "edit"),
    )


@router.callback_query(Flow.server, F.data.startswith("server:"))
async def on_server(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    server_id = _int_arg(callback, 1)
    data = await state.get_data()
    current = data["current"]
    server = await session.get(Server, server_id) if server_id is not None else None
    if server is None or server.game_id != current["game_id"] or not server.is_active:
        await callback.answer(t(lang, "err.expired"), show_alert=True)
        return
    results = [*data.get("results", []), {**current, "server_id": server.id}]
    await state.update_data(results=results, queue=data["queue"][1:], current=None)
    await ask_next_game(callback, state, session, lang, user)


# Anything else typed or sent while a step is waiting for a different kind of input.
@router.message(StateFilter(Flow))
async def wrong_input(message: Message, lang: str) -> None:
    await message.answer(t(lang, "err.use_buttons"))
