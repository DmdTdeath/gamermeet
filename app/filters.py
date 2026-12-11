from aiogram.filters import Filter

from app.db.models import User


class IsRegistered(Filter):
    """Passes only for users who finished registration."""

    async def __call__(self, event: object, user: User) -> bool:
        return user.is_registered


class IsAdmin(Filter):
    """Passes only for Telegram IDs listed in ADMIN_IDS. Checked on every update, never cached."""

    async def __call__(self, event: object, is_admin: bool = False) -> bool:
        return is_admin
