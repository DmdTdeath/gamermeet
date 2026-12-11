from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.redis import DefaultKeyBuilder, RedisStorage
from redis.asyncio import Redis

from app.bot import build_dispatcher
from app.config import get_settings
from app.core.limiter import RedisLimiter
from app.db.seed import seed_catalog
from app.db.session import make_engine, make_session_factory
from app.services.broadcast import mark_interrupted

log = logging.getLogger("gamermeet")


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    if not settings.admin_id_set:
        log.warning("ADMIN_IDS is empty: nobody can open the admin panel")
    if "change-me" in settings.database_url:
        log.warning("DATABASE_URL still uses the example password 'change-me': set a real POSTGRES_PASSWORD")

    engine = make_engine(settings.database_url)
    sessions = make_session_factory(engine)
    async with sessions() as session:
        added = await seed_catalog(session)
        if added:
            log.info("seeded %d games", added)
    cut_off = await mark_interrupted(sessions)
    if cut_off:
        log.warning("%d broadcast(s) were cut off by the last shutdown and are marked failed", cut_off)

    redis = Redis.from_url(settings.redis_url)
    storage = RedisStorage(
        redis,
        key_builder=DefaultKeyBuilder(with_destiny=True),
        state_ttl=24 * 3600,  # an abandoned registration expires after a day
        data_ttl=24 * 3600,
    )
    bot = Bot(settings.bot_token.get_secret_value(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = build_dispatcher(settings, sessions, storage, RedisLimiter(redis))

    me = await bot.get_me()
    log.info("starting @%s", me.username)
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
