"""Text of a player card, the same layout on every screen."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.age_policy import age_from_birth_year
from app.core.countries import country_flag, country_name
from app.core.i18n import t
from app.db.models import Profile, UserGame
from app.ui.helpers import esc


def render_card(profile: Profile, entry: UserGame, lang: str, *, show_age: bool = True) -> str:
    """One card for one game. `entry` must have game, rank and server loaded."""
    name = esc(profile.display_name)
    if show_age:
        age = age_from_birth_year(profile.birth_year, datetime.now(UTC).year)
        name = f"{name}, {age}"
    lines = [
        f"{entry.game.emoji} <b>{esc(entry.game.name.upper())}</b>",
        "",
        f"👤 {name}",
        f"🌍 {esc(country_name(profile.country_code, lang))} {country_flag(profile.country_code)}, {esc(profile.city)}",
        f"🏆 {esc(entry.rank.name)}",
        f"🌐 {t(lang, 'card.server', server=esc(entry.server.name))}",
        f"🆔 {esc(entry.game.id_label)}: <code>{esc(entry.player_id)}</code>",
        "",
        f"🎯 {t(lang, f'looking.{profile.looking_for}')}",
        f"🕹 {t(lang, f'style.{profile.play_style}')}",
    ]
    if profile.bio:
        lines += ["", f"“{esc(profile.bio)}”"]
    return "\n".join(lines)


def render_sample(lang: str) -> str:
    """A made-up card, clearly labelled, to show new users what cards look like.

    It is never stored, never shown as a real player, has no photo, age, contact or real game ID,
    and cannot be liked, so nobody can mistake it for a person or contact anyone through it.
    """
    lines = [
        t(lang, "sample.note"),
        "",
        "🎮 <b>PUBG MOBILE</b>",
        "",
        "👤 Nova",
        f"🌍 {esc(country_name('DE', lang))} {country_flag('DE')}, Berlin",
        "🏆 Diamond",
        f"🌐 {t(lang, 'card.server', server='Europe')}",
        "🆔 ID: <code>0000000000</code>",
        "",
        f"🎯 {t(lang, 'looking.duo')}",
        f"🕹 {t(lang, 'style.casual')}",
    ]
    return "\n".join(lines)
