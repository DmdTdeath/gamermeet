"""Premium plans, prices (in Telegram Stars) and daily limits."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import Settings


@dataclass(frozen=True)
class Plan:
    months: int
    discount_pct: int


# 1 month at the base price, longer plans cheaper per month.
PLANS: tuple[Plan, ...] = (Plan(1, 0), Plan(3, 5), Plan(6, 10), Plan(12, 15))
PLAN_BY_MONTHS = {p.months: p for p in PLANS}


def stars_for(month_stars: int, plan: Plan) -> int:
    """Total Stars for a plan. One month is the base price exactly; discounted totals are
    rounded to the nearest 10 so they read cleanly (750, not 753)."""
    if plan.months == 1:
        return month_stars
    exact = month_stars * plan.months * (100 - plan.discount_pct)  # in hundredths of a Star
    return (exact + 500) // 1000 * 10 if exact >= 10_000 else (exact + 50) // 100


def add_months(moment: datetime, months: int) -> datetime:
    index = moment.month - 1 + months
    year, month = moment.year + index // 12, index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def is_premium(premium_until: datetime | None, now: datetime | None = None) -> bool:
    if premium_until is None:
        return False
    now = now or datetime.now(UTC)
    if premium_until.tzinfo is None:  # SQLite returns naive datetimes
        premium_until = premium_until.replace(tzinfo=UTC)
    return premium_until > now


def extend_premium(premium_until: datetime | None, months: int, now: datetime | None = None) -> datetime:
    """New expiry: a purchase adds time on top of what is left."""
    now = now or datetime.now(UTC)
    if premium_until is not None and premium_until.tzinfo is None:
        premium_until = premium_until.replace(tzinfo=UTC)
    start = premium_until if premium_until is not None and premium_until > now else now
    return add_months(start, months)


@dataclass(frozen=True)
class Limits:
    likes: int | None  # None = unlimited
    super_likes: int
    # Skips are unlimited for everyone.
    sees_who_liked: bool


def limits_for(premium: bool, settings: Settings) -> Limits:
    if premium:
        return Limits(likes=None, super_likes=settings.premium_super_likes_per_day, sees_who_liked=True)
    return Limits(
        likes=settings.free_likes_per_day,
        super_likes=settings.free_super_likes_per_day,
        sees_who_liked=False,
    )
