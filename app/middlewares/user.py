from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update

from app.config import Settings
from app.core.i18n import t
from app.services.users import get_or_create_user
from app.ui.helpers import esc


class UserMiddleware(BaseMiddleware):
    """Loads (or creates) the user, blocks banned users, and passes `user` and `lang` to handlers."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or tg_user.is_bot or not isinstance(event, Update):
            return None  # not from a person (channel posts, etc.)

        user = await get_or_create_user(data["session"], tg_user, self.settings.default_language)
        data["user"] = user
        data["lang"] = user.language
        data["is_admin"] = tg_user.id in self.settings.admin_id_set

        if user.is_banned:
            await self._tell_banned(event, data, user.language, user.ban_reason)
            return None
        return await handler(event, data)

    @staticmethod
    async def _tell_banned(event: Update, data: dict[str, Any], lang: str, reason: str | None) -> None:
        bot = data["bot"]
        plain = t(lang, "banned", reason=reason or "—")  # alerts and payment errors are plain text
        if event.callback_query is not None:
            await bot.answer_callback_query(event.callback_query.id, plain, show_alert=True)
        elif event.pre_checkout_query is not None:
            await bot.answer_pre_checkout_query(event.pre_checkout_query.id, ok=False, error_message=plain)
        elif event.message is not None:
            # Messages are sent as HTML, so the admin-typed reason must be escaped.
            await bot.send_message(event.message.chat.id, t(lang, "banned", reason=esc(reason or "—")))
