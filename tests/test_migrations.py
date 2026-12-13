"""The container runs `alembic upgrade head` as a console script; it must find our package."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_alembic_console_script_can_import_the_app_and_migrate(tmp_path):
    exe = shutil.which("alembic", path=str(Path(sys.executable).parent)) or shutil.which("alembic")
    assert exe, "alembic is not installed"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}  # like a bare container
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{(tmp_path / 'm.db').as_posix()}"
    done = subprocess.run([exe, "upgrade", "head"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-800:]
    assert "Running upgrade" in done.stderr + done.stdout


def test_upgrading_a_database_that_already_has_players_keeps_them(tmp_path):
    """The running bot's database is at 0001 with real rows; 0002 must not lose them."""
    import sqlite3

    exe = shutil.which("alembic", path=str(Path(sys.executable).parent)) or shutil.which("alembic")
    db = tmp_path / "old.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}"}

    def alembic(*args):
        done = subprocess.run([exe, *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-800:]

    alembic("upgrade", "0001")
    con = sqlite3.connect(db)
    con.create_function("now", 0, lambda: "2026-01-01 00:00:00")
    stamp = "'2026-01-01 00:00:00'"
    con.execute(f"INSERT INTO users (id, tg_id, first_name, created_at, last_active_at) VALUES (1, 5, 'A', {stamp}, {stamp})")
    con.execute(
        "INSERT INTO profiles (user_id, display_name, birth_year, country_code, city, city_norm, photo_file_id, "
        f"looking_for, updated_at) VALUES (1, 'A', 2000, 'UZ', 'T', 't', 'P', 'duo', {stamp})")
    con.execute("INSERT INTO games (id, slug, name, id_pattern, id_example) VALUES (1, 'g', 'G', '.*', 'x')")
    con.execute("INSERT INTO ranks (id, game_id, name) VALUES (1, 1, 'R')")
    con.execute("INSERT INTO servers (id, game_id, name) VALUES (1, 1, 'S')")
    con.execute(
        "INSERT INTO user_games (id, user_id, game_id, player_id, player_id_norm, rank_id, server_id, created_at) "
        f"VALUES (1, 1, 1, '123', '123', 1, 1, {stamp})")
    con.commit()
    con.close()

    alembic("upgrade", "head")
    con = sqlite3.connect(db)
    assert con.execute("SELECT display_name, birth_year, age_changed_at FROM profiles").fetchall() == [("A", 2000, None)]
    assert con.execute("SELECT player_id, rank_id FROM user_games").fetchall() == [("123", 1)]
    assert con.execute("SELECT past_birth_year FROM users").fetchall() == [(None,)]
    con.close()
