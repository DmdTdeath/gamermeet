from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.services.premium import PLANS, add_months, extend_premium, is_premium, limits_for, stars_for

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)


def settings(**kw):
    return Settings(bot_token="1" * 30, **kw)


def test_discounts_are_5_10_15_for_3_6_12_months():
    assert [(p.months, p.discount_pct) for p in PLANS] == [(1, 0), (3, 5), (6, 10), (12, 15)]


def test_prices_for_200_stars_a_month():
    assert settings().premium_month_stars == 200
    assert {p.months: stars_for(200, p) for p in PLANS} == {1: 200, 3: 570, 6: 1080, 12: 2040}


def test_other_base_prices_stay_round_and_the_month_price_is_exact():
    assert {p.months: stars_for(385, p) for p in PLANS} == {1: 385, 3: 1100, 6: 2080, 12: 3930}
    assert [stars_for(1, p) for p in PLANS] == [1, 3, 5, 10]  # tiny test prices never round to zero


def test_longer_plans_cost_less_per_month():
    per_month = [stars_for(200, p) / p.months for p in PLANS]
    assert per_month == sorted(per_month, reverse=True)


def test_add_months_handles_month_ends_and_year_change():
    assert add_months(datetime(2026, 1, 31, tzinfo=UTC), 1) == datetime(2026, 2, 28, tzinfo=UTC)
    assert add_months(datetime(2026, 11, 15, tzinfo=UTC), 3) == datetime(2027, 2, 15, tzinfo=UTC)
    assert add_months(datetime(2026, 12, 12, tzinfo=UTC), 12) == datetime(2027, 12, 12, tzinfo=UTC)


def test_is_premium():
    assert not is_premium(None, NOW)
    assert not is_premium(datetime(2026, 12, 1, tzinfo=UTC), NOW)
    assert is_premium(datetime(2026, 12, 20, tzinfo=UTC), NOW)
    assert is_premium(datetime(2026, 12, 20), NOW)  # naive datetimes are read as UTC


def test_buying_again_adds_to_remaining_time():
    assert extend_premium(None, 1, NOW) == datetime(2027, 1, 12, 10, 0, tzinfo=UTC)
    active = datetime(2026, 12, 20, tzinfo=UTC)
    assert extend_premium(active, 1, NOW) == datetime(2027, 1, 20, tzinfo=UTC)
    expired = datetime(2026, 11, 1, tzinfo=UTC)
    assert extend_premium(expired, 1, NOW) == datetime(2027, 1, 12, 10, 0, tzinfo=UTC)


def test_limits():
    free, prem = limits_for(False, settings()), limits_for(True, settings())
    assert (free.likes, free.super_likes, free.sees_who_liked) == (10, 1, False)
    assert (prem.likes, prem.super_likes, prem.sees_who_liked) == (None, 5, True)


@pytest.mark.parametrize("bad", [0, -1])
def test_price_must_be_positive(bad):
    with pytest.raises(ValueError):
        settings(premium_month_stars=bad)
