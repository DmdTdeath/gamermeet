from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    code: str  # also the Babel locale and the locales/<code>.json file name
    native_name: str
    flag: str
    rtl: bool = False


# The ten planned languages. One only appears in the bot once its locale file exists.
LANGUAGES: tuple[Language, ...] = (
    Language("en", "English", "🇬🇧"),
    Language("ru", "Русский", "🇷🇺"),
    Language("uz", "Oʻzbekcha", "🇺🇿"),
    Language("tr", "Türkçe", "🇹🇷"),
    Language("es", "Español", "🇪🇸"),
    Language("hi", "हिन्दी", "🇮🇳"),
    Language("ar", "العربية", "🇸🇦", rtl=True),
    Language("pt", "Português", "🇧🇷"),
    Language("id", "Bahasa Indonesia", "🇮🇩"),
    Language("fa", "فارسی", "🇮🇷", rtl=True),
)

LANGUAGE_BY_CODE = {lang.code: lang for lang in LANGUAGES}
