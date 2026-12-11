"""Input validation and normalization for user-supplied text."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Unicode categories we never allow in profile text: control, format
# (zero-width, bidi overrides), surrogate, private use, unassigned.
_BAD_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn"}

# Two format characters are real parts of writing and must survive: the zero-width non-joiner
# (the half-space inside Persian words) and the zero-width joiner (Hindi conjuncts, emoji sequences).
_KEEP = {"\u200c", "\u200d"}


def clean_text(raw: str, max_len: int, *, min_len: int = 0, allow_newlines: bool = False) -> str | None:
    """Return the cleaned text, or None if it is too short, too long or empty after cleaning."""
    text = unicodedata.normalize("NFKC", raw)
    kept: list[str] = []
    for ch in text:
        if ch == "\n" and allow_newlines:
            kept.append(ch)
        elif ch in _KEEP:
            kept.append(ch)
        elif unicodedata.category(ch) in _BAD_CATEGORIES:
            continue
        else:
            kept.append(ch)
    text = "".join(kept)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < max(min_len, 0) or len(text) > max_len:
        return None
    if min_len > 0 and not text:
        return None
    return text


def parse_age(raw: str, min_age: int) -> int | None:
    """Return the age if it is a whole number between min_age and 99."""
    raw = raw.strip()
    if not raw.isdecimal() or len(raw) > 3:
        return None
    age = int(raw)
    return age if min_age <= age <= 99 else None


def normalize_city(raw: str) -> tuple[str, str] | None:
    """Return (display city, casefolded city) or None if invalid."""
    city = clean_text(raw, 80, min_len=2)
    if city is None or not re.fullmatch(r"[^\W\d_][\w .'\-]*", city, flags=re.UNICODE):
        return None
    display = " ".join(part.capitalize() if part.islower() else part for part in city.split(" "))
    return display, city.casefold()


@dataclass(frozen=True)
class PlayerId:
    display: str  # shown on cards
    norm: str  # casefolded, used for the uniqueness constraint


_MLBB = re.compile(r"(\d{6,12})\s*[(\[]?\s*(\d{3,5})\s*[)\]]?")


def normalize_player_id(slug: str, pattern: str, raw: str) -> PlayerId | None:
    """Normalize `raw` for the game `slug`, then check it fully matches `pattern`.

    Returns None when the ID has the wrong format. This checks the shape only.
    The bot cannot know whether the account really exists.
    """
    value = unicodedata.normalize("NFKC", raw).strip()
    value = re.sub(r"\s+", " ", value)
    if not value or len(value) > 64:
        return None

    if slug == "brawl-stars":
        value = value.upper().replace("O", "0")  # tags never contain the letter O
        if not value.startswith("#"):
            value = "#" + value
    elif slug == "mlbb":
        m = _MLBB.fullmatch(value)
        if m:
            value = f"{m.group(1)} ({m.group(2)})"
    elif slug in ("valorant", "league-of-legends"):
        value = re.sub(r"\s*#\s*", "#", value)
    elif slug == "fortnite" or slug == "roblox":
        pass
    else:
        # Numeric IDs: allow people to paste them with spaces or dashes.
        compact = re.sub(r"[\s\-]", "", value)
        if compact.isdecimal():
            value = compact

    try:
        matches = re.fullmatch(pattern, value)
    except re.error:  # an admin saved a broken pattern: refuse the ID rather than crash
        log.error("invalid player ID pattern for %s: %r", slug, pattern)
        return None
    if not matches:
        return None
    return PlayerId(display=value, norm=value.casefold())


# Links, @usernames, phone numbers and web addresses. Names and bios must not carry
# contact details: contacts are shared only after a match.
_CONTACT = re.compile(
    r"(https?://|www\.|t\.me|telegram\.me|@\w{3,}|\+?\d[\d\s\-().]{7,}\d"
    r"|\b[\w-]+\.(com|ru|uz|net|org|io|me|gg|tv|xyz|info|app)\b)",
    re.IGNORECASE,
)


def has_contact_or_link(text: str) -> bool:
    return _CONTACT.search(text) is not None
