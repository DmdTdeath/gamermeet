import json

from app.core.countries import country_codes, country_flag, country_name, search_countries
from app.core.i18n import FALLBACK, LOCALES_DIR, available_languages, t
from app.core.languages import LANGUAGE_BY_CODE, LANGUAGES


def test_ten_languages_registered():
    assert len(LANGUAGES) == 10
    assert len({lang.code for lang in LANGUAGES}) == 10


def test_every_locale_file_is_registered_and_has_no_unknown_keys():
    english = json.loads((LOCALES_DIR / f"{FALLBACK}.json").read_text(encoding="utf-8"))
    for path in LOCALES_DIR.glob("*.json"):
        assert path.stem in LANGUAGE_BY_CODE, f"{path.name} is not in the language registry"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert set(data) <= set(english), f"{path.name} has keys English lacks"


def test_available_languages_only_lists_existing_files():
    codes = [lang.code for lang in available_languages()]
    assert "en" in codes
    assert all((LOCALES_DIR / f"{c}.json").is_file() for c in codes)


def test_t_fallbacks():
    assert "GamerMeet" in t("en", "welcome")
    assert t("ru", "welcome") != t("en", "welcome")
    assert t("ru", "adm.home", reports=1) == t("en", "adm.home", reports=1)  # admin text has no translation: English
    assert t("en", "no.such.key") == "no.such.key"
    assert t("zz", "menu.find") == t("en", "menu.find")


def test_countries():
    codes = country_codes()
    assert "UZ" in codes and "DE" in codes and "EU" not in codes
    assert 180 < len(codes) < 260
    assert country_name("DE", "en") == "Germany"
    assert country_name("DE", "ru") == "Германия"
    assert country_flag("uz") == "🇺🇿"


def test_country_search_matches_local_and_english_names():
    assert "DE" in search_countries("germ")
    assert "DE" in search_countries("герм", lang="ru")
    assert search_countries("g") == []  # too short
    assert search_countries("zzzzzz") == []
