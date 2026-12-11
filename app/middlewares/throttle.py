from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update

from app.config import Settings
from app.core.i18n import pick_language, t
from app.core.limiter import RateLimiter


class ThrottleMiddleware(BaseMiddleware):
    """Drops updates from a user who sends too many too fast."""

    def __init__(self, limiter: RateLimiter, settings: Settings) -> None:
        self.limiter = limiter
        self.limit = settings.actions_per_10s
        self.default_language = settings.default_language

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or not isinstance(event, Update):
            return await handler(event, data)
        # Payment steps must never be dropped: Telegram only waits a few seconds for them.
        if event.pre_checkout_query is not None or (
            event.message is not None and event.message.successful_payment is not None
        ):
            return await handler(event, data)

        if await self.limiter.hit(f"act:{tg_user.id}", self.limit, 10):
            return await handler(event, data)

        bot = data["bot"]
        lang = pick_language(tg_user.language_code, self.default_language)
        if event.callback_query is not None:
            await bot.answer_callback_query(event.callback_query.id, t(lang, "slow_down"))
        elif await self.limiter.hit(f"warn:{tg_user.id}", 1, 10):  # warn once per window
            await bot.send_message(tg_user.id, t(lang, "slow_down"))
        return None
