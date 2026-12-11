"""Every translation must have exactly the keys, placeholders and HTML tags of the English file.

Admin panel strings ("adm.*") stay English on purpose: other languages fall back to them.
"""

import json
import re

import pytest

from app.core.i18n import LOCALES_DIR, available_languages, t
from app.core.languages import LANGUAGES

ENGLISH = json.loads((LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
USER_KEYS = {k for k in ENGLISH if not k.startswith("adm.")}
OTHERS = [lang.code for lang in LANGUAGES if lang.code != "en"]

PLACEHOLDER = re.compile(r"{(\w+)}")
TAG = re.compile(r"</?[a-z]+>")


def load(code: str) -> dict[str, str]:
    return json.loads((LOCALES_DIR / f"{code}.json").read_text(encoding="utf-8"))


def test_all_ten_languages_are_available():
    assert [lang.code for lang in available_languages()] == [lang.code for lang in LANGUAGES]


@pytest.mark.parametrize("code", OTHERS)
def test_same_keys_as_english(code):
    data = load(code)
    assert sorted(set(USER_KEYS) - set(data)) == [], f"{code}: missing keys"
    assert sorted(set(data) - set(USER_KEYS)) == [], f"{code}: extra keys"


@pytest.mark.parametrize("code", OTHERS)
def test_same_placeholders_as_english(code):
    bad = {
        k: (sorted(PLACEHOLDER.findall(ENGLISH[k])), sorted(PLACEHOLDER.findall(v)))
        for k, v in load(code).items()
        if k in ENGLISH and sorted(PLACEHOLDER.findall(ENGLISH[k])) != sorted(PLACEHOLDER.findall(v))
    }
    assert not bad, f"{code}: placeholders differ: {bad}"


@pytest.mark.parametrize("code", OTHERS)
def test_same_html_tags_as_english(code):
    bad = [k for k, v in load(code).items() if k in ENGLISH and TAG.findall(ENGLISH[k]) != TAG.findall(v)]
    assert not bad, f"{code}: HTML tags differ in {bad}"


@pytest.mark.parametrize("code", OTHERS)
def test_no_empty_or_untranslated_blank_strings(code):
    data = load(code)
    assert [k for k, v in data.items() if not v.strip()] == []
    # Same line structure keeps screens laid out the same way.
    assert [k for k, v in data.items() if k in ENGLISH and v.count("\n") != ENGLISH[k].count("\n")] == []


@pytest.mark.parametrize("code", OTHERS)
def test_strings_format_without_errors_and_stay_in_telegram_limits(code):
    for key, text in load(code).items():
        params = {name: "7" for name in PLACEHOLDER.findall(text)}
        rendered = t(code, key, **params)
        assert "{" not in rendered, f"{code}.{key}: unreplaced placeholder"
        limit = 64 if key.startswith(("menu.", "btn.", "act.", "likes.view", "matches.unmatch")) else 3800
        if key.startswith(("menu.", "btn.", "act.")):
            assert len(rendered) <= limit, f"{code}.{key}: button text too long"
        else:
            assert len(rendered) <= limit, f"{code}.{key}: message too long"


@pytest.mark.parametrize("code", OTHERS)
def test_a_translated_language_really_differs_from_english(code):
    data = load(code)
    same = [k for k in USER_KEYS if data.get(k) == ENGLISH[k] and len(ENGLISH[k]) > 25]
    assert len(same) <= 2, f"{code}: long strings left in English: {same}"


@pytest.mark.parametrize("code", OTHERS)
def test_admin_panel_falls_back_to_english(code):
    assert t(code, "adm.home", reports=3) == ENGLISH["adm.home"].format(reports=3)


# A translation must be written in its own script. This catches letters from another
# alphabet slipped into a word (it has happened once already, in a draft).
FOREIGN = {
    "cyrillic": re.compile(r"[\u0400-\u04FF]"),
    "arabic": re.compile(r"[\u0600-\u06FF]"),
    "devanagari": re.compile(r"[\u0900-\u097F]"),
}
ALLOWED = {
    "ru": {"cyrillic"},
    "hi": {"devanagari"},
    "ar": {"arabic"},
    "fa": {"arabic"},
}


@pytest.mark.parametrize("code", OTHERS)
def test_only_the_languages_own_script_is_used(code):
    allowed = ALLOWED.get(code, set())
    for key, text in load(code).items():
        for script, pattern in FOREIGN.items():
            if script not in allowed and pattern.search(text):
                raise AssertionError(f"{code}.{key} contains {script} letters: {text!r}")


@pytest.mark.parametrize("code", ["ru", "hi", "ar", "fa"])
def test_non_latin_languages_are_really_written_in_their_script(code):
    script = next(iter(ALLOWED[code]))
    data = load(code)
    plain = [k for k in ("welcome", "reg.name", "help.text", "settings.confirm_delete") if not FOREIGN[script].search(data[k])]
    assert plain == []


@pytest.mark.parametrize("code", OTHERS)
def test_menu_names_used_inside_texts_match_the_buttons(code):
    # help and registration texts mention buttons by name: they must match the real button label
    data = load(code)
    for button in ("menu.find", "menu.profile"):
        label = data[button].split(" ", 1)[1]
        assert label in data["reg.done"], f"{code}: reg.done does not mention the button {button}"
    assert data["menu.filters"].split(" ", 1)[1] in data["help.text"]
