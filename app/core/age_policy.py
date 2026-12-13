"""Who may see whom, by age.

Rules:
- Telegram requires users to be 13 or older, so 13 is the lowest age.
- Under 18 ("minor"): only other minors, within 2 years of their own age.
  A minor can narrow that window with filters but never widen it.
- 18 and over ("adult"): only other adults. By default, all of them (18 to 99).
  An adult can narrow the age range in filters; it never goes below 18.
- Minors and adults are never shown to each other, whatever the filters say.

Changing your own age: you can never move yourself between the two groups, except
17 -> 18 (a birthday), and once in 30 days (Premium: no wait). Anything else needs
an admin.

Ages are stored as a birth year (see Profile.birth_year), so they move up on their own.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

MIN_AGE = 13
ADULT_AGE = 18
MAX_AGE = 99
MINOR_GAP = 2
AGE_CHANGE_COOLDOWN = timedelta(days=30)


def is_minor(age: int) -> bool:
    return age < ADULT_AGE


def age_change_problem(
    current: int, new: int, changed_at: datetime | None, now: datetime, *, unlimited: bool = False
) -> str | None:
    """Why a user may not change their own age: "group", "cooldown", or None if they may.

    `unlimited` (Premium) lifts the 30-day wait only. It never lets anyone cross the 18 line.
    """
    if new == current:
        return None
    if is_minor(current) != is_minor(new) and not (current == ADULT_AGE - 1 and new == ADULT_AGE):
        return "group"
    if changed_at is not None and not unlimited:
        if changed_at.tzinfo is None:  # SQLite drops the timezone
            changed_at = changed_at.replace(tzinfo=UTC)
        if now - changed_at < AGE_CHANGE_COOLDOWN:
            return "cooldown"
    return None


def hard_bounds(age: int) -> tuple[int, int]:
    """The widest age range this user may ever see."""
    return (MIN_AGE, ADULT_AGE - 1) if is_minor(age) else (ADULT_AGE, MAX_AGE)


def default_range(age: int) -> tuple[int, int]:
    if is_minor(age):
        return max(MIN_AGE, age - MINOR_GAP), min(ADULT_AGE - 1, age + MINOR_GAP)
    return ADULT_AGE, MAX_AGE


def effective_range(age: int, filter_min: int | None = None, filter_max: int | None = None) -> tuple[int, int] | None:
    """The ages shown to this user, or None if their filters leave nothing.

    With no age filter, the default range applies. With a filter, the saved
    bounds apply inside the hard bounds (and, for minors, inside the 2-year window).
    """
    h_lo, h_hi = hard_bounds(age)
    if filter_min is None and filter_max is None:
        lo, hi = default_range(age)
    else:
        lo = h_lo if filter_min is None else max(h_lo, filter_min)
        hi = h_hi if filter_max is None else min(h_hi, filter_max)
        if is_minor(age):
            d_lo, d_hi = default_range(age)
            lo, hi = max(lo, d_lo), min(hi, d_hi)
    return (lo, hi) if lo <= hi else None


def can_see(viewer_age: int, candidate_age: int, filter_min: int | None = None, filter_max: int | None = None) -> bool:
    rng = effective_range(viewer_age, filter_min, filter_max)
    return rng is not None and rng[0] <= candidate_age <= rng[1]


def age_from_birth_year(birth_year: int, current_year: int) -> int:
    return current_year - birth_year


def birth_year_from_age(age: int, current_year: int) -> int:
    return current_year - age


def birth_year_bounds(age_range: tuple[int, int], current_year: int) -> tuple[int, int]:
    """(earliest, latest) birth year for an age range, for SQL BETWEEN."""
    lo_age, hi_age = age_range
    return current_year - hi_age, current_year - lo_age
