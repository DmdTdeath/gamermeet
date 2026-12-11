import pytest

from app.core.validators import (
    clean_text,
    has_contact_or_link,
    normalize_city,
    normalize_player_id,
    parse_age,
)
from app.data.catalog import GAMES

PATTERN = {g.slug: g.id_pattern for g in GAMES}


def pid(slug, raw):
    return normalize_player_id(slug, PATTERN[slug], raw)


@pytest.mark.parametrize(
    "slug,raw,display",
    [
        ("pubg-mobile", "5123 456 789", "5123456789"),
        ("pubg-mobile", "51234567-89", "5123456789"),
        ("mlbb", "12345678 (1234)", "12345678 (1234)"),
        ("mlbb", "12345678 1234", "12345678 (1234)"),
        ("mlbb", "12345678(1234)", "12345678 (1234)"),
        ("brawl-stars", "2pp0q8l", "#2PP0Q8L"),
        ("brawl-stars", "#2PPOQ8L", "#2PP0Q8L"),  # letter O becomes zero
        ("valorant", "Player # EUW1", "Player#EUW1"),
        ("league-of-legends", "Summoner#EUW", "Summoner#EUW"),
        ("cs2", "76561198012345678", "76561198012345678"),
        ("cs2", "1234567890", "1234567890"),
        ("roblox", "Builder_123", "Builder_123"),
        ("fortnite", "Some Name", "Some Name"),
        ("dota-2", "123456789", "123456789"),
        ("free-fire", "123456789", "123456789"),
        ("cod-mobile", "6742301823410962817", "6742301823410962817"),
        ("standoff-2", "12345678", "12345678"),
    ],
)
def test_valid_player_ids(slug, raw, display):
    result = pid(slug, raw)
    assert result is not None
    assert result.display == display


@pytest.mark.parametrize(
    "slug,raw",
    [
        ("pubg-mobile", "abc"),
        ("pubg-mobile", "123"),
        ("pubg-mobile", "1" * 20),
        ("mlbb", "12345678"),
        ("brawl-stars", "#ABCDEFG"),  # letters outside the tag alphabet
        ("valorant", "NoTag"),
        ("valorant", "ab#1234"),  # name too short
        ("roblox", "bad name"),
        ("roblox", "ab"),
        ("cs2", "12345"),
        ("dota-2", "12"),
        ("pubg-mobile", ""),
        ("pubg-mobile", "1" * 100),
    ],
)
def test_invalid_player_ids(slug, raw):
    assert pid(slug, raw) is None


def test_player_id_norm_is_case_insensitive():
    assert pid("valorant", "Player#ABCD").norm == pid("valorant", "PLAYER#abcd").norm


def test_clean_text_strips_control_and_invisible_chars():
    assert clean_text("hel​lo\x00 world", 50) == "hello world"
    assert clean_text("a‮b", 50) == "ab"  # bidi override removed


def test_clean_text_limits():
    assert clean_text("x" * 301, 300) is None
    assert clean_text("   ", 300, min_len=1) is None
    assert clean_text("", 300) == ""
    assert clean_text("a\n\n\n\nb", 50, allow_newlines=True) == "a\n\nb"
    assert clean_text("a\nb", 50) == "ab"


@pytest.mark.parametrize("raw,expected", [("19", 19), (" 25 ", 25), ("15", None), ("100", None), ("abc", None), ("-5", None), ("", None)])
def test_parse_age(raw, expected):
    assert parse_age(raw, 16) == expected


def test_normalize_city():
    assert normalize_city("berlin") == ("Berlin", "berlin")
    assert normalize_city("New York") == ("New York", "new york")
    assert normalize_city("Tashkent") == ("Tashkent", "tashkent")
    assert normalize_city("123") is None
    assert normalize_city("x") is None
    assert normalize_city("<script>") is None


@pytest.mark.parametrize(
    "text",
    [
        "add me @someone",
        "t.me/somegroup",
        "https://discord.gg/abc",
        "www.example.com",
        "call +998 90 123 45 67",
        "my number 998901234567",
        "visit cool.com",
    ],
)
def test_contact_details_are_detected(text):
    assert has_contact_or_link(text)


@pytest.mark.parametrize(
    "text",
    ["Looking for a serious duo partner", "I play at 8pm, rank Ace", "@ me later", "Dota 2 main since 2014", "GG!"],
)
def test_normal_text_is_not_flagged(text):
    assert not has_contact_or_link(text)
