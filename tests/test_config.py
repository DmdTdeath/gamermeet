import pytest
from pydantic import ValidationError

from app.config import Settings

TOKEN = "123456:" + "A" * 30


def test_the_token_never_shows_in_repr_or_str():
    s = Settings(bot_token=TOKEN)
    assert TOKEN not in repr(s) and TOKEN not in str(s) and TOKEN not in s.model_dump_json()
    assert s.bot_token.get_secret_value() == TOKEN


@pytest.mark.parametrize("bad", ["abc", "1,x", "-5", "0", "1.5", "12 34"])
def test_bad_admin_ids_fail_at_startup(bad):
    with pytest.raises(ValidationError):
        Settings(bot_token=TOKEN, admin_ids=bad)


def test_good_admin_ids():
    assert Settings(bot_token=TOKEN, admin_ids=" 1, 22 ,,333 ").admin_id_set == {1, 22, 333}
    assert Settings(bot_token=TOKEN, admin_ids="").admin_id_set == frozenset()


def test_a_missing_or_short_token_is_rejected():
    with pytest.raises(ValidationError):
        Settings(bot_token="short")
