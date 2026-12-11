from __future__ import annotations

import logging

from aiogram import Dispatcher
from aiogram.fsm.storage.base import BaseStorage
from aiogram.types import ErrorEvent
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.core.i18n import pick_language, t
from app.core.limiter import RateLimiter
from app.handlers import (
    admin_broadcast,
    admin_catalog,
    admin_panel,
    admin_reports,
    admin_users,
    discover,
    filters,
    flow,
    matches,
    menu,
    premium,
    profile,
    start,
)
from app.handlers import settings as settings_handlers
from app.middlewares.callback_answer import SafeCallbackAnswerMiddleware
from app.middlewares.db import DbSessionMiddleware
from app.middlewares.throttle import ThrottleMiddleware
from app.middlewares.user import UserMiddleware

log = logging.getLogger(__name__)


async def on_error(event: ErrorEvent) -> bool:
    """Any failure inside a handler: log it, tell the user, keep the bot running."""
    log.error("update %s failed", event.update.update_id, exc_info=event.exception)
    update = event.update
    try:
        if update.callback_query is not None:
            lang = pick_language(update.callback_query.from_user.language_code)
            await update.callback_query.answer(t(lang, "error"), show_alert=True)
        elif update.message is not None and update.message.from_user is not None:
            lang = pick_language(update.message.from_user.language_code)
            await update.message.answer(t(lang, "error"))
        elif update.pre_checkout_query is not None:
            await update.pre_checkout_query.answer(ok=False, error_message=t("en", "error"))
    except Exception:  # noqa: BLE001 - nothing more we can do for this user
        log.debug("could not report the error to the user", exc_info=True)
    return True


def build_dispatcher(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    storage: BaseStorage,
    limiter: RateLimiter,
) -> Dispatcher:
    dp = Dispatcher(storage=storage)
    dp["settings"] = settings
    dp["limiter"] = limiter
    dp["sessions"] = sessions  # background tasks (broadcasts) need their own database sessions

    # Order matters: rate limit first (cheap), then the database session, then the user.
    dp.update.outer_middleware(ThrottleMiddleware(limiter, settings))
    dp.update.outer_middleware(DbSessionMiddleware(sessions))
    dp.update.outer_middleware(UserMiddleware(settings))
    dp.callback_query.middleware(SafeCallbackAnswerMiddleware())  # always stops the button's spinner
    dp.errors.register(on_error)

    # Order matters here too: specific handlers first, fallbacks (menu) last.
    dp.include_routers(
        start.router,  # /start, /menu, /cancel first: they must work in the middle of any step
        admin_panel.router,
        admin_users.router,
        admin_reports.router,
        admin_catalog.router,
        admin_broadcast.router,
        flow.router,
        profile.router,
        settings_handlers.router,
        premium.router,
        discover.router,
        matches.router,
        filters.router,
        menu.router,
    )
    return dp
