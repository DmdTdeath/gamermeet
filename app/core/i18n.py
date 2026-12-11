"""Translations from app/locales/<code>.json, with fallback to English."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.core.languages import LANGUAGES, Language

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"
FALLBACK = "en"


@lru_cache
def _load(code: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{code}.json"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError(f"{path.name}: must be a flat JSON object of strings")
    return data


def available_languages() -> list[Language]:
    """Languages that have a locale file, in registry order."""
    return [lang for lang in LANGUAGES if (LOCALES_DIR / f"{lang.code}.json").is_file()]


def pick_language(telegram_code: str | None, default: str = FALLBACK) -> str:
    """Map Telegram's language_code (like "ru" or "pt-br") to an available language."""
    if telegram_code:
        base = telegram_code.lower().replace("_", "-").split("-")[0]
        if any(lang.code == base for lang in available_languages()):
            return base
    return default


def t(lang: str, key: str, **params: object) -> str:
    """Translate `key`. Falls back to English, then to the key itself."""
    text = _load(lang).get(key) or _load(FALLBACK).get(key) or key
    if params:
        try:
            return text.format(**params)
        except (KeyError, IndexError):
            return text
    return text
