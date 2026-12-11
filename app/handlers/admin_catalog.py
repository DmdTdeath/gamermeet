"""Admin: add and edit games, ranks and servers."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.core.validators import clean_text
from app.db.models import Game, Rank
from app.filters import IsAdmin
from app.services import catalog_admin as svc
from app.states import AdminInput
from app.ui import keyboards as kb
from app.ui.admin import L, home_row, num, word
from app.ui.helpers import esc, show

router = Router(name="admin_catalog")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

FIELDS = {"name": "adm.field.name", "emoji": "adm.field.emoji", "id_label": "adm.field.id_label",
          "id_pattern": "adm.field.id_pattern", "id_example": "adm.field.id_example"}
ERROR_CODES = (
    "slug_invalid", "slug_taken", "name_taken", "item_taken", "name_invalid", "emoji_invalid", "label_invalid",
    "pattern_length", "pattern_invalid", "pattern_unsafe", "example_mismatch", "missing",
)


def _err(code: str) -> str:
    return t(L, f"adm.err.{code}") if code in ERROR_CODES else t(L, "error")


def _cancel(data: str):
    return kb.build([[kb.btn(t(L, "btn.cancel"), data)]])


# ── Games ────────────────────────────────────────────────────────────────────
async def show_games(event: Message | CallbackQuery, session: AsyncSession, note: str = "") -> None:
    games = await svc.all_games(session)
    rows = [[kb.btn(f"{'✅' if g.is_active else '⛔'} {g.emoji} {g.name}", f"ad:g:{g.id}")] for g in games]
    rows.append([kb.btn(t(L, "adm.game.new"), "ad:gn")])
    rows.append(home_row())
    await show(event, (note + "\n\n" if note else "") + t(L, "adm.games"), kb.build(rows))


async def show_game(event: Message | CallbackQuery, session: AsyncSession, game_id: int, note: str = "") -> None:
    game = await session.get(Game, game_id)
    if game is None:
        await show_games(event, session)
        return
    ranks = await svc.items(session, "r", game_id)
    servers = await svc.items(session, "s", game_id)
    text = t(
        L, "adm.game.card",
        emoji=esc(game.emoji), name=esc(game.name), slug=esc(game.slug),
        status=t(L, "adm.on" if game.is_active else "adm.off"),
        label=esc(game.id_label), pattern=esc(game.id_pattern), example=esc(game.id_example),
        ranks=sum(r.is_active for r in ranks), servers=sum(s.is_active for s in servers),
        players=await svc.player_count(session, game_id),
    )
    rows = [
        [kb.btn(t(L, "adm.field.name"), f"ad:ge:{game_id}:name"), kb.btn(t(L, "adm.field.emoji"), f"ad:ge:{game_id}:emoji")],
        [kb.btn(t(L, "adm.field.id_label"), f"ad:ge:{game_id}:id_label"), kb.btn(t(L, "adm.field.id_pattern"), f"ad:ge:{game_id}:id_pattern")],
        [kb.btn(t(L, "adm.field.id_example"), f"ad:ge:{game_id}:id_example")],
        [kb.btn(t(L, "adm.game.ranks"), f"ad:i:r:{game_id}"), kb.btn(t(L, "adm.game.servers"), f"ad:i:s:{game_id}")],
        [
            kb.btn(t(L, "adm.game.switch_off" if game.is_active else "adm.game.switch_on"), f"ad:gt:{game_id}"),
            kb.btn("⬆️", f"ad:gm:{game_id}:up"),
            kb.btn("⬇️", f"ad:gm:{game_id}:down"),
        ],
        [kb.btn(t(L, "btn.back"), "ad:g")],
    ]
    await show(event, (note + "\n\n" if note else "") + text, kb.build(rows))


@router.callback_query(F.data == "ad:g")
async def games(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    await show_games(callback, session)


@router.callback_query(F.data.startswith("ad:g:"))
async def game(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    gid = num(callback, 2)
    if gid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await show_game(callback, session, gid)


@router.callback_query(F.data.startswith("ad:gt:"))
async def toggle(callback: CallbackQuery, session: AsyncSession) -> None:
    gid = num(callback, 2)
    result = await svc.toggle_game(session, callback.from_user.id, gid) if gid is not None else "missing"
    note = "" if result == "ok" else t(L, f"adm.game.err.{result}") if result in {"needs_items", "last_active"} else t(L, "err.expired")
    await show_game(callback, session, gid or 0, note)


@router.callback_query(F.data.startswith("ad:gm:"))
async def move(callback: CallbackQuery, session: AsyncSession) -> None:
    gid, direction = num(callback, 2), word(callback, 3)
    if gid is not None and direction:
        await svc.move_game(session, callback.from_user.id, gid, direction)
    await show_game(callback, session, gid or 0)


# ── Editing one field ────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith("ad:ge:"))
async def edit_field(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    gid, field = num(callback, 2), word(callback, 3)
    if gid is None or field not in FIELDS or await session.get(Game, gid) is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await state.set_state(AdminInput.game_field)
    await state.update_data(gid=gid, field=field)
    await show(callback, t(L, f"adm.ask.{field}"), _cancel(f"ad:g:{gid}"))


@router.message(AdminInput.game_field, F.text)
async def edit_field_text(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.text.startswith("/"):
        await message.answer(t(L, "err.command_in_flow"))
        return
    data = await state.get_data()
    result = await svc.edit_game(session, message.from_user.id, data["gid"], data["field"], message.text)
    if result != "ok":
        await message.answer(_err(result))
        return
    await state.clear()
    await show_game(message, session, data["gid"], t(L, "adm.saved"))


# ── New game, step by step ───────────────────────────────────────────────────
@router.callback_query(F.data == "ad:gn")
async def new_game(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminInput.new_name)
    await show(callback, t(L, "adm.new.name"), _cancel("ad:g"))


async def _next(message: Message, state: FSMContext, next_state, key: str) -> None:
    await state.set_state(next_state)
    await message.answer(t(L, key), reply_markup=_cancel("ad:g"))


async def _text(message: Message) -> str | None:
    if message.text.startswith("/"):
        await message.answer(t(L, "err.command_in_flow"))
        return None
    return message.text


@router.message(AdminInput.new_name, F.text)
async def new_name(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = await _text(message)
    if raw is None:
        return
    name = svc.clean_name(raw)
    if name is None:
        await message.answer(_err("name_invalid"))
        return
    if await session.scalar(select(Game.id).where(func.lower(Game.name) == name.lower())):
        await message.answer(_err("name_taken"))
        return
    slug = svc.slugify(name)
    await state.update_data(name=name, slug=slug)
    if svc.valid_slug(slug) and not await session.scalar(select(Game.id).where(Game.slug == slug)):
        await _next(message, state, AdminInput.new_emoji, "adm.new.emoji")
        return
    await _next(message, state, AdminInput.new_slug, "adm.new.slug")


@router.message(AdminInput.new_slug, F.text)
async def new_slug(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = await _text(message)
    if raw is None:
        return
    slug = raw.strip().lower()
    if not svc.valid_slug(slug):
        await message.answer(_err("slug_invalid"))
        return
    if await session.scalar(select(Game.id).where(Game.slug == slug)):
        await message.answer(_err("slug_taken"))
        return
    await state.update_data(slug=slug)
    await _next(message, state, AdminInput.new_emoji, "adm.new.emoji")


@router.message(AdminInput.new_emoji, F.text)
async def new_emoji(message: Message, state: FSMContext) -> None:
    raw = await _text(message)
    if raw is None:
        return
    emoji = clean_text(raw, 8, min_len=1)
    if emoji is None or (emoji.isascii() and emoji.isalnum()):
        await message.answer(_err("emoji_invalid"))
        return
    await state.update_data(emoji=emoji)
    await _next(message, state, AdminInput.new_label, "adm.new.label")


@router.message(AdminInput.new_label, F.text)
async def new_label(message: Message, state: FSMContext) -> None:
    raw = await _text(message)
    if raw is None:
        return
    label = svc.clean_name(raw, 32)
    if label is None:
        await message.answer(_err("label_invalid"))
        return
    await state.update_data(id_label=label)
    await _next(message, state, AdminInput.new_pattern, "adm.new.pattern")


@router.message(AdminInput.new_pattern, F.text)
async def new_pattern(message: Message, state: FSMContext) -> None:
    raw = await _text(message)
    if raw is None:
        return
    pattern = raw.strip()
    # The pattern is fully checked together with the example, when the game is created.
    if not pattern or len(pattern) > svc.MAX_PATTERN_LEN:
        await message.answer(_err("pattern_length"))
        return
    await state.update_data(id_pattern=pattern)
    await _next(message, state, AdminInput.new_example, "adm.new.example")


@router.message(AdminInput.new_example, F.text)
async def new_example(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = await _text(message)
    if raw is None:
        return
    data = await state.get_data()
    new = svc.NewGame(
        name=data["name"], slug=data["slug"], emoji=data["emoji"], id_label=data["id_label"],
        id_pattern=data["id_pattern"], id_example=raw.strip(),
    )
    code, created = await svc.create_game(session, message.from_user.id, new)
    if code in {"pattern_length", "pattern_invalid", "pattern_unsafe"}:
        await state.set_state(AdminInput.new_pattern)  # the pattern is the problem: ask for it again
        await message.answer(_err(code) + "\n\n" + t(L, "adm.new.pattern"), reply_markup=_cancel("ad:g"))
        return
    if code == "example_mismatch":
        await message.answer(_err(code))
        return
    if code == "slug_taken" or code == "slug_invalid":
        await state.set_state(AdminInput.new_slug)
        await message.answer(_err(code) + "\n\n" + t(L, "adm.new.slug"), reply_markup=_cancel("ad:g"))
        return
    if created is None:
        await state.clear()
        await message.answer(_err(code))
        return
    await state.clear()
    await show_game(message, session, created.id, t(L, "adm.new.done"))


# ── Ranks and servers ────────────────────────────────────────────────────────
def _kind(callback: CallbackQuery) -> str | None:
    kind = word(callback, 2)
    return kind if kind in svc.KINDS else None


async def show_items(event: Message | CallbackQuery, session: AsyncSession, kind: str, game_id: int, note: str = "") -> None:
    game = await session.get(Game, game_id)
    if game is None:
        await show_games(event, session)
        return
    rows_db = await svc.items(session, kind, game_id)
    rows = [
        [kb.btn(f"{i}. {'✅' if r.is_active else '⛔'} {r.name}", f"ad:iv:{kind}:{r.id}")]
        for i, r in enumerate(rows_db, start=1)
    ]
    rows.append([kb.btn(t(L, "adm.item.add"), f"ad:ia:{kind}:{game_id}")])
    rows.append([kb.btn(t(L, "btn.back"), f"ad:g:{game_id}")])
    title = t(L, "adm.item.title_r" if kind == "r" else "adm.item.title_s", game=esc(game.name))
    await show(event, (note + "\n\n" if note else "") + title, kb.build(rows))


async def show_item(event: Message | CallbackQuery, session: AsyncSession, kind: str, item_id: int, note: str = "") -> None:
    row = await svc.get_item(session, kind, item_id)
    if row is None:
        await show_games(event, session)
        return
    rows = [
        [kb.btn(t(L, "adm.item.rename"), f"ad:ir:{kind}:{item_id}")],
        [
            kb.btn(t(L, "adm.item.switch_off" if row.is_active else "adm.item.switch_on"), f"ad:it:{kind}:{item_id}"),
            kb.btn("⬆️", f"ad:im:{kind}:{item_id}:up"),
            kb.btn("⬇️", f"ad:im:{kind}:{item_id}:down"),
        ],
        [kb.btn(t(L, "btn.back"), f"ad:i:{kind}:{row.game_id}")],
    ]
    text = t(L, "adm.item.card", name=esc(row.name), status=t(L, "adm.on" if row.is_active else "adm.off"))
    if isinstance(row, Rank):
        text += "\n" + t(L, "adm.item.rank_note")
    await show(event, (note + "\n\n" if note else "") + text, kb.build(rows))


@router.callback_query(F.data.startswith("ad:i:"))
async def list_items(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    kind, gid = _kind(callback), num(callback, 3)
    if kind is None or gid is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await show_items(callback, session, kind, gid)


@router.callback_query(F.data.startswith("ad:iv:"))
async def view_item(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    kind, item_id = _kind(callback), num(callback, 3)
    if kind is None or item_id is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await show_item(callback, session, kind, item_id)


@router.callback_query(F.data.startswith("ad:it:"))
async def toggle_item(callback: CallbackQuery, session: AsyncSession) -> None:
    kind, item_id = _kind(callback), num(callback, 3)
    if kind is None or item_id is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    result = await svc.toggle_item(session, callback.from_user.id, kind, item_id)
    note = t(L, "adm.item.last_active") if result == "last_active" else ""
    await show_item(callback, session, kind, item_id, note)


@router.callback_query(F.data.startswith("ad:im:"))
async def move_item(callback: CallbackQuery, session: AsyncSession) -> None:
    kind, item_id, direction = _kind(callback), num(callback, 3), word(callback, 4)
    if kind is None or item_id is None or direction is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    row = await svc.get_item(session, kind, item_id)
    await svc.move_item(session, callback.from_user.id, kind, item_id, direction)
    if row is None:
        await show_games(callback, session)
        return
    await show_items(callback, session, kind, row.game_id)


@router.callback_query(F.data.startswith("ad:ia:"))
async def ask_add(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    kind, gid = _kind(callback), num(callback, 3)
    if kind is None or gid is None or await session.get(Game, gid) is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await state.set_state(AdminInput.item_add)
    await state.update_data(kind=kind, gid=gid)
    await show(callback, t(L, "adm.item.ask_add_r" if kind == "r" else "adm.item.ask_add_s"), _cancel(f"ad:i:{kind}:{gid}"))


@router.message(AdminInput.item_add, F.text)
async def add_text(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = await _text(message)
    if raw is None:
        return
    data = await state.get_data()
    added, skipped = await svc.add_items(session, message.from_user.id, data["kind"], data["gid"], raw)
    if not added:
        await message.answer(t(L, "adm.item.none_added"))
        return
    await state.clear()
    note = t(L, "adm.item.added", n=len(added))
    if skipped:
        note += "\n" + t(L, "adm.item.skipped", names=esc(", ".join(skipped)))
    await show_items(message, session, data["kind"], data["gid"], note)


@router.callback_query(F.data.startswith("ad:ir:"))
async def ask_rename(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    kind, item_id = _kind(callback), num(callback, 3)
    row = await svc.get_item(session, kind, item_id) if kind and item_id is not None else None
    if row is None:
        await callback.answer(t(L, "err.expired"), show_alert=True)
        return
    await state.set_state(AdminInput.item_rename)
    await state.update_data(kind=kind, item_id=item_id)
    await show(callback, t(L, "adm.item.ask_rename", name=esc(row.name)), _cancel(f"ad:iv:{kind}:{item_id}"))


@router.message(AdminInput.item_rename, F.text)
async def rename_text(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = await _text(message)
    if raw is None:
        return
    data = await state.get_data()
    result = await svc.rename_item(session, message.from_user.id, data["kind"], data["item_id"], raw)
    if result != "ok":
        await message.answer(_err(result))
        return
    await state.clear()
    await show_item(message, session, data["kind"], data["item_id"], t(L, "adm.saved"))
