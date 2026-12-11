from __future__ import annotations

import html
import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message

log = logging.getLogger(__name__)


def esc(value: object) -> str:
    """Escape user-provided text for Telegram HTML messages."""
    return html.escape(str(value), quote=False)


def _nonempty(kb: InlineKeyboardMarkup | None) -> InlineKeyboardMarkup | None:
    return kb if kb is not None and kb.inline_keyboard else None


def message_of(event: Message | CallbackQuery) -> Message | None:
    if isinstance(event, CallbackQuery):
        return event.message if isinstance(event.message, Message) else None
    return event


async def show(event: Message | CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    """Show a screen. On a button press, edit the message in place; otherwise send a new one."""
    kb = _nonempty(kb)
    msg = message_of(event)
    if msg is None:  # message too old to edit: send a fresh one
        if isinstance(event, CallbackQuery):
            await event.bot.send_message(event.from_user.id, text, reply_markup=kb)
        return
    if isinstance(event, CallbackQuery):
        if msg.photo:  # a photo message cannot become a text message
            try:
                await msg.delete()
            except TelegramBadRequest:
                pass
        else:
            try:
                await msg.edit_text(text, reply_markup=kb)
                return
            except TelegramBadRequest as exc:
                if "not modified" in str(exc):
                    return
                log.debug("edit failed, sending a new message: %s", exc)
    await msg.answer(text, reply_markup=kb)


async def show_photo(
    event: Message | CallbackQuery, photo_file_id: str, caption: str, kb: InlineKeyboardMarkup | None = None
) -> None:
    kb = _nonempty(kb)
    msg = message_of(event)
    if isinstance(event, CallbackQuery) and msg is not None and msg.photo:
        # Card to card: swap the picture in place, without the message jumping.
        try:
            await msg.edit_media(InputMediaPhoto(media=photo_file_id, caption=caption), reply_markup=kb)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
    if isinstance(event, CallbackQuery) and msg is not None:
        try:
            await msg.delete()
        except TelegramBadRequest:
            pass
    if msg is None:
        if isinstance(event, CallbackQuery):
            await event.bot.send_photo(event.from_user.id, photo_file_id, caption=caption, reply_markup=kb)
        return
    await msg.answer_photo(photo_file_id, caption=caption, reply_markup=kb)
