from itertools import product

import pytest

from app.core.age_policy import (
    MAX_AGE,
    MIN_AGE,
    birth_year_bounds,
    can_see,
    default_range,
    effective_range,
    is_minor,
)

AGES = range(MIN_AGE, MAX_AGE + 1)


@pytest.mark.parametrize(
    "age,expected",
    [(13, (13, 15)), (14, (13, 16)), (16, (14, 17)), (17, (15, 17)), (18, (18, 99)), (30, (18, 99)), (70, (18, 99))],
)
def test_default_ranges(age, expected):
    assert default_range(age) == expected


def test_sixteen_sees_fourteen_to_seventeen():
    assert [a for a in AGES if can_see(16, a)] == [14, 15, 16, 17]


def test_adults_see_every_adult_and_no_minor():
    assert all(can_see(30, a) for a in (18, 29, 30, 31, 70, 99))
    assert can_see(18, 60) and can_see(60, 18)  # it works both ways
    assert not can_see(30, 17) and not can_see(18, 17)


def test_minors_and_adults_never_see_each_other_whatever_the_filters():
    filters = [(None, None), (13, 99), (1, 200), (0, 17), (18, 99), (17, 18), (5, None), (None, 99)]
    for viewer, candidate, (fmin, fmax) in product(AGES, AGES, filters):
        if is_minor(viewer) != is_minor(candidate):
            assert not can_see(viewer, candidate, fmin, fmax), (viewer, candidate, fmin, fmax)


def test_minor_filters_can_only_narrow_never_widen():
    assert effective_range(16, 13, 99) == (14, 17)  # tried to widen: still the 2-year window
    assert effective_range(16, 16, 17) == (16, 17)  # narrowed
    assert effective_range(16, 17, 17) == (17, 17)
    assert effective_range(13, 17, None) is None  # nothing left


def test_adult_filters_can_change_range_but_never_below_18():
    assert effective_range(40, 18, 30) == (18, 30)  # can look younger
    assert effective_range(40, None, 30) == (18, 30)  # only a maximum set
    assert effective_range(40, 25, None) == (25, 99)
    assert effective_range(25, 10, 99) == (18, 99)  # clamped to 18
    assert effective_range(25, 90, 30) is None


def test_birth_year_bounds():
    assert birth_year_bounds((14, 17), 2026) == (2009, 2012)
    assert birth_year_bounds((18, 99), 2026) == (1927, 2008)
