"""Deploy config: secrets are checked when the app starts, not at build time."""
import os
import subprocess
import sys
from pathlib import Path

import app

ROOT = Path(__file__).resolve().parents[1]
SECRETS = {"ANTHROPIC_API_KEY": "k", "WEB_SESSION_SECRET": "s", "USER_KEY_SALT": "salt"}


def test_compose_needs_no_secrets_to_build():
    # Coolify runs `docker compose build` without runtime variables; a ":?"
    # (required) interpolation would fail the build before anything starts.
    compose = (ROOT / "docker-compose.yml").read_text()
    assert ":?" not in compose
    assert 'REQUIRE_SECRETS: "1"' in compose
    for name in app.REQUIRED_SECRETS:
        assert f"{name}: ${{{name}:-}}" in compose


def test_missing_secrets_only_in_production():
    assert app.missing_secrets({}) == []
    assert app.missing_secrets({"REQUIRE_SECRETS": "1", **SECRETS}) == []
    assert app.missing_secrets({"REQUIRE_SECRETS": "1", "ANTHROPIC_API_KEY": "k",
                                "WEB_SESSION_SECRET": " "}) == ["WEB_SESSION_SECRET", "USER_KEY_SALT"]


def _start(env):
    clean = {k: v for k, v in os.environ.items() if k not in SECRETS}
    return subprocess.run([sys.executable, "-c", "import app"], cwd=ROOT, env={**clean, **env},
                          capture_output=True, text=True, timeout=60)


def test_app_refuses_to_start_without_secrets(tmp_path):
    r = _start({"REQUIRE_SECRETS": "1", "ANTHROPIC_API_KEY": "k", "DB_PATH": str(tmp_path / "x.db")})
    assert r.returncode != 0
    assert "set WEB_SESSION_SECRET, USER_KEY_SALT" in r.stderr


def test_app_starts_with_secrets(tmp_path):
    r = _start({"REQUIRE_SECRETS": "1", **SECRETS, "DB_PATH": str(tmp_path / "x.db")})
    assert r.returncode == 0, r.stderr
