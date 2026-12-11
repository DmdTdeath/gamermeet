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
