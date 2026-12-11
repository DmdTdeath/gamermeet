"""Country list and localized country names (from Babel, so no per-language files)."""

from __future__ import annotations

from functools import lru_cache

from babel import Locale

# Babel's territory list also holds regions (EU, UN, 419...) and codes that are not countries.
_NOT_COUNTRIES = {"EU", "EZ", "UN", "QO", "ZZ", "XA", "XB", "AC", "CP", "DG", "EA", "IC", "TA"}


@lru_cache
def _territories(lang: str) -> dict[str, str]:
    try:
        locale = Locale.parse(lang)
    except Exception:
        locale = Locale.parse("en")
    return {
        code: name
        for code, name in locale.territories.items()
        if len(code) == 2 and code.isalpha() and code not in _NOT_COUNTRIES
    }


def country_codes() -> list[str]:
    return sorted(_territories("en"))


def country_name(code: str, lang: str = "en") -> str:
    names = _territories(lang)
    return names.get(code) or _territories("en").get(code, code)


def country_flag(code: str) -> str:
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code.upper())


def search_countries(query: str, lang: str = "en", limit: int = 8) -> list[str]:
    """Country codes whose localized or English name contains `query`, best matches first."""
    q = query.strip().casefold()
    if len(q) < 2:
        return []
    local, english = _territories(lang), _territories("en")
    scored: list[tuple[int, str, str]] = []
    for code in english:
        names = [local.get(code, "").casefold(), english[code].casefold()]
        if code.casefold() == q:
            scored.append((0, english[code], code))
        elif any(n.startswith(q) for n in names):
            scored.append((1, english[code], code))
        elif any(q in n for n in names):
            scored.append((2, english[code], code))
    scored.sort()
    return [code for _, _, code in scored[:limit]]
