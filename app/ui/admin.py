"""Small helpers shared by the admin screens. The admin panel is English only."""

from __future__ import annotations

from aiogram.types import CallbackQuery, InlineKeyboardButton

from app.ui import keyboards as kb

L = "en"


def parts(callback: CallbackQuery) -> list[str]:
    return (callback.data or "").split(":")


def num(callback: CallbackQuery, index: int) -> int | None:
    try:
        return int(parts(callback)[index])
    except (IndexError, ValueError):
        return None


def word(callback: CallbackQuery, index: int) -> str | None:
    try:
        return parts(callback)[index]
    except IndexError:
        return None


def home_row() -> list[InlineKeyboardButton]:
    return [kb.btn("🛠 Admin", "ad:home")]
