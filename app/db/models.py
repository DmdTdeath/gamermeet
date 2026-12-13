"""Database schema. See docs/ARCHITECTURE.md for how the tables relate."""

from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, BigPK


# ── Enumerations (stored as short strings guarded by CHECK constraints) ──────
class Gender(enum.StrEnum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"


class LookingFor(enum.StrEnum):
    DUO = "duo"
    SQUAD = "squad"
    CASUAL = "casual"
    COMPETITIVE = "competitive"
    FRIENDS = "friends"


class PlayStyle(enum.StrEnum):
    CASUAL = "casual"
    COMPETITIVE = "competitive"
    HARDCORE = "hardcore"


class SwipeKind(enum.StrEnum):
    LIKE = "like"
    SUPER = "super"
    SKIP = "skip"


class ReportReason(enum.StrEnum):
    SPAM = "spam"
    FAKE_PROFILE = "fake_profile"
    HARASSMENT = "harassment"
    UNDERAGE = "underage"
    INAPPROPRIATE_PHOTO = "inappropriate_photo"
    STOLEN_ID = "stolen_id"
    OTHER = "other"


class ReportStatus(enum.StrEnum):
    OPEN = "open"
    ACTIONED = "actioned"
    DISMISSED = "dismissed"


class BroadcastStatus(enum.StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    DONE = "done"
    FAILED = "failed"


def _in(column: str, enum_cls: type[enum.StrEnum]) -> str:
    values = ", ".join(f"'{m.value}'" for m in enum_cls)
    return f"{column} IN ({values})"


# ── Users ────────────────────────────────────────────────────────────────────
class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_last_active_at", "last_active_at"),
        Index("ix_users_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    tg_username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str] = mapped_column(String(128), default="")
    language: Mapped[str] = mapped_column(String(8), default="en", server_default="en")

    is_registered: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    ban_reason: Mapped[str | None] = mapped_column(String(300))
    banned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Soft delete: the row stays so bans and reserved game IDs survive a delete.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    premium_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Kept only when an account is deleted, so it cannot be re-created on the other side of 18.
    past_birth_year: Mapped[int | None] = mapped_column(SmallInteger)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    profile: Mapped[Profile | None] = relationship(back_populates="user", uselist=False)
    preferences: Mapped[UserPreference | None] = relationship(back_populates="user", uselist=False)
    games: Mapped[list[UserGame]] = relationship(back_populates="user")


# Case-insensitive @username lookup for the admin panel.
Index("ix_users_tg_username_lower", func.lower(User.tg_username))


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint("birth_year BETWEEN 1900 AND 2100", name="birth_year_range"),
        CheckConstraint(f"gender IS NULL OR {_in('gender', Gender)}", name="gender_values"),
        CheckConstraint(_in("looking_for", LookingFor), name="looking_for_values"),
        CheckConstraint(_in("play_style", PlayStyle), name="play_style_values"),
        Index("ix_profiles_country_city", "country_code", "city_norm"),
        Index("ix_profiles_birth_year", "birth_year"),
        Index("ix_profiles_visible", "is_visible"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    display_name: Mapped[str] = mapped_column(String(64))
    # Age is asked once and stored as a birth year, so it keeps rising by itself.
    # It is required: the age rules (minors only see minors) depend on it.
    birth_year: Mapped[int] = mapped_column(SmallInteger)
    age_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # by the user
    gender: Mapped[str | None] = mapped_column(String(10))
    country_code: Mapped[str] = mapped_column(String(2))
    city: Mapped[str] = mapped_column(String(80))
    city_norm: Mapped[str] = mapped_column(String(80))  # casefolded, for filters
    photo_file_id: Mapped[str] = mapped_column(String(255))  # Telegram file_id, no files on disk
    bio: Mapped[str] = mapped_column(String(300), default="", server_default="")
    looking_for: Mapped[str | None] = mapped_column(String(20))  # no longer asked
    play_style: Mapped[str] = mapped_column(String(20), default="casual", server_default="casual")
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User] = relationship(back_populates="profile")


# ── Game catalog (admin-editable) ────────────────────────────────────────────
class Game(Base):
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    emoji: Mapped[str] = mapped_column(String(16), default="🎮", server_default="🎮")
    id_label: Mapped[str] = mapped_column(String(32), default="Player ID", server_default="Player ID")
    id_pattern: Mapped[str] = mapped_column(String(255))  # regex the normalized ID must fully match
    id_example: Mapped[str] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    ranks: Mapped[list[Rank]] = relationship(back_populates="game", order_by="Rank.sort_order")
    servers: Mapped[list[Server]] = relationship(back_populates="game", order_by="Server.sort_order")


class Rank(Base):
    __tablename__ = "ranks"
    __table_args__ = (
        UniqueConstraint("game_id", "name", name="uq_ranks_game_name"),
        Index("ix_ranks_game_order", "game_id", "sort_order"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # low → high
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))

    game: Mapped[Game] = relationship(back_populates="ranks")


class Server(Base):
    __tablename__ = "servers"
    __table_args__ = (UniqueConstraint("game_id", "name", name="uq_servers_game_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))

    game: Mapped[Game] = relationship(back_populates="servers")


class UserGame(Base):
    """One game a user plays: self-reported rank and server. (Player IDs are no longer asked.)"""

    __tablename__ = "user_games"
    __table_args__ = (
        UniqueConstraint("user_id", "game_id", name="uq_user_games_user_game"),
        # One in-game ID can belong to one account only. Banned and soft-deleted
        # users keep their rows, so their IDs stay reserved.
        UniqueConstraint("game_id", "player_id_norm", name="uq_user_games_game_player"),
        Index("ix_user_games_game_rank", "game_id", "rank_id"),
        Index("ix_user_games_game_server", "game_id", "server_id"),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="RESTRICT"))
    player_id: Mapped[str | None] = mapped_column(String(64))
    player_id_norm: Mapped[str | None] = mapped_column(String(64))
    rank_id: Mapped[int] = mapped_column(ForeignKey("ranks.id", ondelete="RESTRICT"))
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="RESTRICT"))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(back_populates="games")
    game: Mapped[Game] = relationship()
    rank: Mapped[Rank] = relationship()
    server: Mapped[Server] = relationship()


# ── Social graph ─────────────────────────────────────────────────────────────
class Swipe(Base):
    """A like, super like or skip. One row per ordered pair of users."""

    __tablename__ = "swipes"
    __table_args__ = (
        UniqueConstraint("from_user_id", "to_user_id", name="uq_swipes_pair"),
        CheckConstraint("from_user_id <> to_user_id", name="not_self"),
        CheckConstraint(_in("kind", SwipeKind), name="kind_values"),
        Index("ix_swipes_incoming", "to_user_id", "kind"),
        Index("ix_swipes_outgoing", "from_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    from_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    to_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(8))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Match(Base):
    """A mutual like. user_a_id < user_b_id, so each pair exists once."""

    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint("user_a_id", "user_b_id", name="uq_matches_pair"),
        CheckConstraint("user_a_id < user_b_id", name="ordered_pair"),
        Index("ix_matches_user_b", "user_b_id"),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    user_a_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    user_b_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    unmatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unmatched_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))


class Block(Base):
    __tablename__ = "blocks"
    __table_args__ = (
        UniqueConstraint("blocker_id", "blocked_id", name="uq_blocks_pair"),
        CheckConstraint("blocker_id <> blocked_id", name="not_self"),
        Index("ix_blocks_blocked", "blocked_id"),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    blocker_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    blocked_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Report(Base):
    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint(_in("reason", ReportReason), name="reason_values"),
        CheckConstraint(_in("status", ReportStatus), name="status_values"),
        CheckConstraint("reporter_id <> reported_id", name="not_self"),
        Index("ix_reports_status_created", "status", "created_at"),
        Index("ix_reports_reported", "reported_id"),
        # A reporter cannot flood the queue: one open report per target.
        Index(
            "uq_reports_open_pair",
            "reporter_id",
            "reported_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    reporter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    reported_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(String(24))
    details: Mapped[str] = mapped_column(String(500), default="", server_default="")
    status: Mapped[str] = mapped_column(String(12), default="open", server_default="open")
    reviewed_by_tg_id: Mapped[int | None] = mapped_column(BigInteger)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ── Limits and premium ───────────────────────────────────────────────────────
class DailyUsage(Base):
    """How many likes and super likes a user has spent on a given UTC day."""

    __tablename__ = "daily_usage"
    __table_args__ = (
        CheckConstraint("likes >= 0 AND super_likes >= 0", name="non_negative"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    likes: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    super_likes: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")


class PaymentStatus(enum.StrEnum):
    PAID = "paid"
    REFUNDED = "refunded"


class Payment(Base):
    """A Telegram Stars purchase of premium time. Kept for accounting, never deleted."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("stars > 0 AND months > 0", name="positive"),
        CheckConstraint("status IN ('paid', 'refunded')", name="status_values"),
        Index("ix_payments_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"))
    months: Mapped[int] = mapped_column(SmallInteger)
    stars: Mapped[int] = mapped_column(Integer)
    # Telegram's unique id for the payment. Unique here, so a repeated delivery
    # of the same payment can never grant premium twice.
    telegram_charge_id: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="paid", server_default="paid")
    premium_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # expiry after this purchase
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ── Preferences ──────────────────────────────────────────────────────────────
class UserPreference(Base):
    """Saved search filters plus notification and privacy settings."""

    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(
            "age_min IS NULL OR age_max IS NULL OR age_min <= age_max", name="age_order"
        ),
        CheckConstraint(
            "rank_min_order IS NULL OR rank_max_order IS NULL OR rank_min_order <= rank_max_order",
            name="rank_order",
        ),
        CheckConstraint(f"filter_gender IS NULL OR {_in('filter_gender', Gender)}", name="gender_values"),
        CheckConstraint(
            f"filter_play_style IS NULL OR {_in('filter_play_style', PlayStyle)}", name="play_style_values"
        ),
        CheckConstraint(
            f"filter_looking_for IS NULL OR {_in('filter_looking_for', LookingFor)}",
            name="looking_for_values",
        ),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Filters: NULL means "any".
    filter_game_id: Mapped[int | None] = mapped_column(ForeignKey("games.id", ondelete="SET NULL"))
    rank_min_order: Mapped[int | None] = mapped_column(Integer)
    rank_max_order: Mapped[int | None] = mapped_column(Integer)
    filter_country_code: Mapped[str | None] = mapped_column(String(2))
    filter_city_norm: Mapped[str | None] = mapped_column(String(80))
    filter_server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="SET NULL"))
    age_min: Mapped[int | None] = mapped_column(SmallInteger)
    age_max: Mapped[int | None] = mapped_column(SmallInteger)
    filter_gender: Mapped[str | None] = mapped_column(String(10))
    filter_play_style: Mapped[str | None] = mapped_column(String(20))
    filter_looking_for: Mapped[str | None] = mapped_column(String(20))
    # Settings.
    notify_matches: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    notify_super_likes: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    show_age: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))

    user: Mapped[User] = relationship(back_populates="preferences")


# ── Admin side ───────────────────────────────────────────────────────────────
class Broadcast(Base):
    __tablename__ = "broadcasts"
    __table_args__ = (CheckConstraint(_in("status", BroadcastStatus), name="status_values"),)

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    admin_tg_id: Mapped[int] = mapped_column(BigInteger)
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminAction(Base):
    """Audit log of every admin action."""

    __tablename__ = "admin_actions"
    __table_args__ = (Index("ix_admin_actions_created", "created_at"),)

    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    admin_tg_id: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
