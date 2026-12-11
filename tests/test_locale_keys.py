"""Every translation key used in the code must exist in the English file."""

import json
import re
from pathlib import Path

from app.core.i18n import LOCALES_DIR
from app.db.models import Gender, LookingFor, PlayStyle
from app.services.premium import PLANS
from app.handlers.admin_catalog import ERROR_CODES, FIELDS
from app.services.broadcast import AUDIENCES
from app.ui.keyboards import REPORT_REASONS

APP = Path(__file__).resolve().parent.parent / "app"
ENGLISH = json.loads((LOCALES_DIR / "en.json").read_text(encoding="utf-8"))

# t(lang, "key"...) and t(lang, f"prefix.{x}") with a literal key
LITERAL = re.compile(r"""\bt\(\s*\w+\s*,\s*(?:"([\w.]+)"|'([\w.]+)')""")


def used_literal_keys() -> set[str]:
    keys: set[str] = set()
    for path in APP.rglob("*.py"):
        for m in LITERAL.finditer(path.read_text(encoding="utf-8")):
            keys.add(m.group(1) or m.group(2))
    return keys


def test_every_literal_key_exists():
    missing = sorted(k for k in used_literal_keys() if k not in ENGLISH)
    assert not missing, f"keys used in code but missing from en.json: {missing}"


def test_every_dynamic_key_exists():
    wanted = (
        [f"gender.{g.value}" for g in Gender]
        + [f"looking.{v.value}" for v in LookingFor]
        + [f"style.{v.value}" for v in PlayStyle]
        + [f"premium.months.{p.months}" for p in PLANS]
        + [f"report.reason.{r}" for r in REPORT_REASONS]
        + ["fil.pick_rank_min", "fil.pick_rank_max"]
        + [f"adm.err.{c}" for c in ERROR_CODES]
        + [f"adm.ask.{f}" for f in FIELDS]
        + ["adm.game.err.needs_items", "adm.game.err.last_active", "adm.ban.missing", "adm.ban.protected", "adm.ban.already"]
        + [f"adm.bc.aud.{a}" for a in AUDIENCES]
        + [f"adm.status.{s}" for s in ("active", "banned", "deleted", "new")]
        + [f"report.reason.{r}" for r in REPORT_REASONS]
    )
    assert [k for k in wanted if k not in ENGLISH] == []


def test_no_unused_keys():
    source = "\n".join(path.read_text(encoding="utf-8") for path in APP.rglob("*.py"))
    dynamic = ("gender.", "looking.", "style.", "premium.months.", "report.reason.", "fil.pick_rank_",
               "adm.err.", "adm.ask.", "adm.game.err.", "adm.bc.aud.", "adm.ban.missing", "adm.ban.protected",
               "adm.ban.already")
    # A key counts as used if it appears as a quoted string anywhere in the code
    # (some are chosen through a variable, like "on" / "off").
    unused = sorted(k for k in ENGLISH if f'"{k}"' not in source and f"'{k}'" not in source and not k.startswith(dynamic))
    assert not unused, f"keys in en.json that no code uses: {unused}"


def test_placeholders_in_strings_are_valid_format_fields():
    for key, text in ENGLISH.items():
        try:
            text.format_map({name: "x" for name in re.findall(r"{(\w+)}", text)})
        except (KeyError, ValueError, IndexError) as exc:  # pragma: no cover
            raise AssertionError(f"{key}: {exc}") from exc
