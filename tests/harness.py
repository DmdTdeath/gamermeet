"""Drives the real dispatcher with fake Telegram updates and records what the bot sends."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import StaticPool

from app.bot import build_dispatcher
from app.config import Settings
from app.core.limiter import MemoryLimiter
from app.db import Base
from app.db.seed import seed_catalog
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
from app.db.session import make_session_factory
from sqlalchemy import text


@dataclass
class Sent:
    name: str
    text: str
    markup: list[list[tuple[str, str]]]
    method: Any


class FakeSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[Sent] = []
        self.all_methods: list[Any] = []
        self._next_id = 1000

    async def close(self) -> None:
        pass

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield b""

    async def make_request(self, bot: Bot, method: Any, timeout: Any = None) -> Any:
        self.all_methods.append(method)
        name = type(method).__name__
        text = getattr(method, "text", None) or getattr(method, "caption", None) or ""
        markup = getattr(method, "reply_markup", None)
        rows = []
        if markup is not None and getattr(markup, "inline_keyboard", None):
            rows = [[(b.text, b.callback_data or b.url or "") for b in row] for row in markup.inline_keyboard]
        # Plain "stop the spinner" answers (no text) are noise; keep only the ones that say something.
        if name in {"SendMessage", "SendPhoto", "EditMessageText", "SendInvoice"} or (
            name == "AnswerCallbackQuery" and text
        ):
            self.sent.append(Sent(name, text or getattr(method, "title", "") or "", rows, method))
        if name in {"SendMessage", "SendPhoto", "SendInvoice"}:
            self._next_id += 1
            return Message.model_validate(
                {"message_id": self._next_id, "date": 0, "chat": {"id": 1, "type": "private"}},
                context={"bot": bot},
            )
        return True


@dataclass
class Harness:
    dp: Any
    bot: Bot
    fake: FakeSession
    sessions: Any
    engine: AsyncEngine
    settings: Settings
    _update_id: int = 0
    _msg_id: int = 0
    seen: int = field(default=0)

    def _user(self, uid: int, username: str | None, lang: str = "en") -> dict:
        user = {"id": uid, "is_bot": False, "first_name": "Alex", "language_code": lang}
        if username:
            user["username"] = username
        return user

    async def _feed(self, **update: Any) -> None:
        self._update_id += 1
        await self.dp.feed_raw_update(self.bot, {"update_id": self._update_id, **update})

    async def say(
        self, text: str | None = None, *, photo: bool = False, uid: int = 1, username: str | None = "alex", lang: str = "en"
    ) -> None:
        self._msg_id += 1
        msg: dict[str, Any] = {
            "message_id": self._msg_id,
            "date": 0,
            "chat": {"id": uid, "type": "private"},
            "from": self._user(uid, username, lang),
        }
        if text is not None:
            msg["text"] = text
        if photo:
            msg["photo"] = [{"file_id": "PHOTO1", "file_unique_id": "u1", "width": 1, "height": 1}]
        await self._feed(message=msg)

    async def tap(self, data: str, *, uid: int = 1, username: str | None = "alex", lang: str = "en") -> None:
        self._msg_id += 1
        await self._feed(
            callback_query={
                "id": str(self._update_id + 1),
                "from": self._user(uid, username, lang),
                "chat_instance": "ci",
                "data": data,
                "message": {
                    "message_id": 7,
                    "date": 0,
                    "chat": {"id": uid, "type": "private"},
                    "from": {"id": 999, "is_bot": True, "first_name": "bot"},
                    "text": "previous screen",
                },
            }
        )

    async def feed_payment(self, *, uid: int = 1, payload: str, amount: int, charge_id: str, currency: str = "XTR") -> None:
        self._msg_id += 1
        await self._feed(
            message={
                "message_id": self._msg_id,
                "date": 0,
                "chat": {"id": uid, "type": "private"},
                "from": self._user(uid, "alex"),
                "successful_payment": {
                    "currency": currency,
                    "total_amount": amount,
                    "invoice_payload": payload,
                    "telegram_payment_charge_id": charge_id,
                    "provider_payment_charge_id": "",
                },
            }
        )

    async def pre_checkout(self, *, uid: int = 1, payload: str, amount: int, currency: str = "XTR") -> Any:
        await self._feed(
            pre_checkout_query={
                "id": "pc1",
                "from": self._user(uid, "alex"),
                "currency": currency,
                "total_amount": amount,
                "invoice_payload": payload,
            }
        )
        return [m for m in self.fake.all_methods if type(m).__name__ == "AnswerPreCheckoutQuery"][-1]

    # ── reading what the bot said ──
    @property
    def last(self) -> Sent:
        return self.fake.sent[-1]

    def texts(self) -> list[str]:
        return [s.text for s in self.fake.sent]

    def buttons(self) -> list[tuple[str, str]]:
        for s in reversed(self.fake.sent):
            if s.markup:
                return [b for row in s.markup for b in row]
        return []

    def datas(self) -> list[str]:
        return [d for _, d in self.buttons()]

    async def tap_first(self, prefix: str, **kw: Any) -> str:
        data = next(d for d in self.datas() if d.startswith(prefix))
        await self.tap(data, **kw)
        return data


async def make_harness(**settings_kw: Any) -> Harness:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.execute(text("PRAGMA foreign_keys=ON"))
        await conn.run_sync(Base.metadata.create_all)
    sessions = make_session_factory(engine)
    async with sessions() as s:
        await seed_catalog(s)

    settings_kw.setdefault("actions_per_10s", 100000)
    settings_kw.setdefault("channel_url", "")  # tests that need the channel step set it
    settings = Settings(bot_token="123456:" + "A" * 30, **settings_kw)
    fake = FakeSession()
    bot = Bot(settings.bot_token.get_secret_value(), session=fake, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    # Routers are module-level singletons and can belong to one dispatcher only.
    # The real bot builds one dispatcher; each test builds its own, so detach them first.
    for module in (
        start, admin_panel, admin_users, admin_reports, admin_catalog, admin_broadcast,
        flow, profile, settings_handlers, premium, discover, matches, filters, menu,
    ):
        module.router._parent_router = None
    dp = build_dispatcher(settings, sessions, MemoryStorage(), MemoryLimiter())
    return Harness(dp=dp, bot=bot, fake=fake, sessions=sessions, engine=engine, settings=settings)
