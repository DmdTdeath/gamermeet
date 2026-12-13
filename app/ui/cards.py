"""Text of a player card, the same layout on every screen."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.age_policy import age_from_birth_year
from app.core.countries import country_flag, country_name
from app.core.i18n import t
from app.db.models import Profile, UserGame
from app.ui.helpers import esc


MAX_CARD_GAMES = 6  # a photo caption is limited to 1024 characters


def render_card(profile: Profile, entries: list[UserGame], lang: str, *, show_age: bool = True) -> str:
    """One card with all the player's games. Each entry must have game, rank and server loaded."""
    name = esc(profile.display_name)
    if show_age:
        age = age_from_birth_year(profile.birth_year, datetime.now(UTC).year)
        name = f"{name}, {age}"
    lines = [
        f"👤 <b>{name}</b>",
        f"🌍 {esc(country_name(profile.country_code, lang))} {country_flag(profile.country_code)}, {esc(profile.city)}",
        "",
    ]
    for entry in entries[:MAX_CARD_GAMES]:
        lines.append(
            f"{entry.game.emoji} <b>{esc(entry.game.name)}</b> — 🏆 {esc(entry.rank.name)} · {esc(entry.server.name)}"
        )
    if len(entries) > MAX_CARD_GAMES:
        lines.append(f"+{len(entries) - MAX_CARD_GAMES}")
    if profile.bio:
        lines += ["", f"“{esc(profile.bio)}”"]
    return "\n".join(lines)


def render_sample(lang: str) -> str:
    """A made-up card, clearly labelled, to show new users what cards look like.

    It is never stored, never shown as a real player, has no photo, age or contact,
    and cannot be liked, so nobody can mistake it for a person or contact anyone through it.
    """
    lines = [
        t(lang, "sample.note"),
        "",
        "👤 <b>Nova</b>",
        f"🌍 {esc(country_name('DE', lang))} {country_flag('DE')}, Berlin",
        "",
        "🪖 <b>PUBG Mobile</b> — 🏆 Diamond · Europe",
        "💥 <b>Brawl Stars</b> — 🏆 Gold · Europe",
    ]
    return "\n".join(lines)
