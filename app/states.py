from aiogram.fsm.state import State, StatesGroup


class Flow(StatesGroup):
    """Registration and profile editing share these steps.

    FSM data keys: mode ("reg" | "edit"), steps (list of step names), pos (index into steps),
    plus the collected values: name, country, city, age, gender, photo, bio, looking_for,
    style, and for games: queue, current, results.
    """

    name = State()
    country = State()
    city = State()
    age = State()
    age_confirm = State()
    gender = State()
    photo = State()
    games = State()
    player_id = State()
    rank = State()
    server = State()
    bio = State()
    looking_for = State()
    style = State()


class FilterInput(StatesGroup):
    """Waiting for typed text on the Search Filters screens."""

    country = State()
    city = State()
    age = State()


class ReportFlow(StatesGroup):
    """FSM data: target (user id), reason, src (where to continue afterwards)."""

    details = State()


class AdminInput(StatesGroup):
    """Admin panel: waiting for typed text. What it is for lives in the FSM data."""

    lookup = State()
    ban_reason = State()
    ban_confirm = State()
    age = State()
    game_field = State()
    new_name = State()
    new_slug = State()
    new_emoji = State()
    new_label = State()
    new_pattern = State()
    new_example = State()
    item_add = State()
    item_rename = State()
    broadcast_text = State()
    broadcast_ready = State()
