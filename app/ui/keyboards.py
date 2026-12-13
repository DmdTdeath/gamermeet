from __future__ import annotations

from collections.abc import Iterable, Sequence
from urllib.parse import urlencode

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.core.countries import country_flag, country_name
from app.core.i18n import available_languages, t
from app.db.models import Game, Gender, Rank, Server

# The country step shows these first. "Other" adds MORE_COUNTRIES; typing a name always works.
MAIN_COUNTRIES = ["UZ", "RU", "KZ", "ID", "IR"]
MORE_COUNTRIES = [
    "IN", "US", "BR", "TR", "EG", "UA", "BY", "KG", "TJ", "TM", "AZ", "PK", "BD",
    "VN", "PH", "MY", "SA", "AE", "IQ", "DZ", "MA", "NG", "MX", "ES", "DE", "GB",
]
# Offered in the bot. The database still accepts "other" for profiles saved earlier.
SELECTABLE_GENDERS = [Gender.MALE, Gender.FEMALE]


def build(rows: Iterable[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def invite_button(lang: str, bot_username: str) -> InlineKeyboardButton:
    """Opens Telegram's share sheet with a link to the bot."""
    query = urlencode({"url": f"https://t.me/{bot_username}", "text": t(lang, "invite.text")})
    return InlineKeyboardButton(text=t(lang, "btn.invite"), url=f"https://t.me/share/url?{query}")


def grid(buttons: list[InlineKeyboardButton], per_row: int) -> list[list[InlineKeyboardButton]]:
    return [buttons[i : i + per_row] for i in range(0, len(buttons), per_row)]


def cancel_row(lang: str, edit: bool) -> list[list[InlineKeyboardButton]]:
    return [[btn(t(lang, "btn.cancel"), "flow:cancel")]] if edit else []


def main_menu(lang: str) -> InlineKeyboardMarkup:
    return build(
        [
            [btn(t(lang, "menu.find"), "menu:find")],
            [btn(t(lang, "menu.matches"), "menu:matches"), btn(t(lang, "menu.likes"), "menu:likes")],
            [btn(t(lang, "menu.filters"), "menu:filters"), btn(t(lang, "menu.profile"), "prof:view")],
            [btn(t(lang, "menu.settings"), "set:home"), btn(t(lang, "menu.help"), "menu:help")],
            [btn(t(lang, "menu.premium"), "prem:home")],
        ]
    )


def back_to_menu(lang: str) -> InlineKeyboardMarkup:
    return build([[btn(t(lang, "btn.menu"), "menu:main")]])


def language_picker(prefix: str) -> InlineKeyboardMarkup:
    buttons = [btn(f"{lang.flag} {lang.native_name}", f"{prefix}:{lang.code}") for lang in available_languages()]
    return build(grid(buttons, 2))


def country_buttons(lang: str, codes: list[str], prefix: str) -> list[InlineKeyboardButton]:
    return [btn(f"{country_flag(c)} {country_name(c, lang)}", f"{prefix}:{c}") for c in codes]


def country_picker(lang: str, edit: bool, *, more: bool = False) -> InlineKeyboardMarkup:
    rows = grid(country_buttons(lang, MAIN_COUNTRIES + (MORE_COUNTRIES if more else []), "country"), 2)
    if not more:
        rows.append([btn(t(lang, "btn.other_country"), "countries:more")])
    return build(rows + cancel_row(lang, edit))


def country_results(lang: str, codes: list[str]) -> InlineKeyboardMarkup:
    buttons = [btn(f"{country_flag(c)} {country_name(c, lang)}", f"country:{c}") for c in codes]
    return build(grid(buttons, 1))


def gender_picker(lang: str, edit: bool) -> InlineKeyboardMarkup:
    rows = [
        [btn(t(lang, f"gender.{g.value}"), f"gender:{g.value}") for g in SELECTABLE_GENDERS],
        [btn(t(lang, "gender.skip"), "gender:skip")],
    ]
    return build(rows + cancel_row(lang, edit))


def games_picker(lang: str, games: list[Game], selected: set[int], edit: bool) -> InlineKeyboardMarkup:
    buttons = [
        btn(("✅ " if g.id in selected else "") + f"{g.emoji} {g.name}", f"games:toggle:{g.id}") for g in games
    ]
    done = [[btn(t(lang, "btn.done", n=len(selected)), "games:done")]]
    return build(grid(buttons, 2) + done + cancel_row(lang, edit))


def ranks_picker(lang: str, ranks: list[Rank], edit: bool) -> InlineKeyboardMarkup:
    return build(grid([btn(r.name, f"rank:{r.id}") for r in ranks], 2) + cancel_row(lang, edit))


def servers_picker(lang: str, servers: list[Server], edit: bool) -> InlineKeyboardMarkup:
    return build(grid([btn(s.name, f"server:{s.id}") for s in servers], 2) + cancel_row(lang, edit))


# ── Discovery ────────────────────────────────────────────────────────────────
def card_keyboard(lang: str, target_id: int, src: str, *, can_super: bool = True) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(t(lang, "act.skip"), f"a:skip:{target_id}:{src}"),
            btn(t(lang, "act.like"), f"a:like:{target_id}:{src}"),
            btn(t(lang, "act.super"), f"a:super:{target_id}:{src}"),
        ],
        [btn(t(lang, "act.block"), f"bl:{target_id}:{src}"), btn(t(lang, "act.report"), f"rp:{target_id}:{src}")],
        [btn(t(lang, "menu.filters"), "menu:filters"), btn(t(lang, "btn.menu"), "menu:main")],
    ]
    return build(rows)


def match_keyboard(lang: str, username: str, src: str) -> InlineKeyboardMarkup:
    return build(
        [
            [InlineKeyboardButton(text=t(lang, "match.open_chat"), url=f"https://t.me/{username}")],
            [btn(t(lang, "match.continue"), f"nx:{src}")],
        ]
    )


REPORT_REASONS = ["spam", "fake_profile", "harassment", "underage", "inappropriate_photo", "other"]


def report_reasons(lang: str, target_id: int, src: str) -> InlineKeyboardMarkup:
    rows = [[btn(t(lang, f"report.reason.{r}"), f"rpr:{target_id}:{r}:{src}")] for r in REPORT_REASONS]
    rows.append([btn(t(lang, "btn.cancel"), f"nx:{src}")])
    return build(rows)
