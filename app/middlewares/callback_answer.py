from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, TelegramObject

log = logging.getLogger(__name__)


class SafeCallbackAnswerMiddleware(BaseMiddleware):
    """Always stops the button's loading spinner, even if the handler forgot to.

    A handler may already have answered with an alert; Telegram then rejects a second
    answer ("query is too old / invalid"). That must never turn into an error for the user,
    so any Telegram failure while answering here is ignored.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, CallbackQuery):
            return await handler(event, data)
        try:
            return await handler(event, data)
        finally:
            try:
                await event.answer()
            except TelegramAPIError:
                log.debug("callback already answered or expired", exc_info=True)
