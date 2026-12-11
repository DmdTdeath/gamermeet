from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aiogram.types import User as TgUser
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import pick_language
from app.db.models import User

_TOUCH_EVERY = timedelta(seconds=60)  # do not write last_active_at on every single tap


async def get_or_create_user(session: AsyncSession, tg: TgUser, default_language: str = "en") -> User:
    user = await session.scalar(select(User).where(User.tg_id == tg.id))
    if user is None:
        user = User(
            tg_id=tg.id,
            tg_username=tg.username,
            first_name=tg.first_name or "",
            language=pick_language(tg.language_code, default_language),
        )
        session.add(user)
        try:
            await session.flush()
        except IntegrityError:  # two first messages at once: the other one created it
            await session.rollback()
            user = await session.scalar(select(User).where(User.tg_id == tg.id))
            assert user is not None
        return user

    if user.tg_username != tg.username:
        user.tg_username = tg.username
    if tg.first_name and user.first_name != tg.first_name:
        user.first_name = tg.first_name
    now = datetime.now(UTC)
    last = user.last_active_at
    if last is None or (last.replace(tzinfo=UTC) if last.tzinfo is None else last) < now - _TOUCH_EVERY:
        user.last_active_at = now
    return user
