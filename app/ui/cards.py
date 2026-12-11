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
