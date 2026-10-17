"""The subscriber's own small files: size limit, pause flag, status route, password rule.

conftest points tenant.json / pause.json at tmp_path for every test."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

from index_ai import tenant

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_default_instance_has_no_extra_limit():
    assert tenant.limits() == {"max_lots": None, "max_margin_usd": None, "problem": None}
    assert tenant.tenant_id() == "default"


def test_subscriber_without_limit_file_is_held_at_smallest(monkeypatch):
    monkeypatch.setattr(tenant, "SHARED_READ_ONLY", True)
    lim = tenant.limits()
    assert lim["max_lots"] == 1 and lim["max_margin_usd"] == 1.0
    assert "No size limit is set" in lim["problem"]


@pytest.mark.parametrize(
    "raw, want_lots, want_margin",
    [
        ("not json", 1, 1.0),
        ("[]", 1, 1.0),
        ('{"max_lots": 0, "max_margin_usd": 40}', 1, 40.0),
        ('{"max_lots": 11, "max_margin_usd": 40}', 1, 40.0),
        ('{"max_lots": true, "max_margin_usd": 40}', 1, 40.0),
        ('{"max_lots": "2", "max_margin_usd": 40}', 1, 40.0),
        ('{"max_lots": 2, "max_margin_usd": Infinity}', 2, 1.0),
        ('{"max_lots": 2, "max_margin_usd": 0.5}', 2, 1.0),
    ],
)
def test_bad_limit_values_fall_to_smallest(raw, want_lots, want_margin):
    tenant.TENANT_FILE.write_text(raw, encoding="utf-8")
    lim = tenant.limits()
    assert (lim["max_lots"], lim["max_margin_usd"]) == (want_lots, want_margin)
    assert "could not be read" in lim["problem"]


def test_valid_limits_read_back():
    tenant.TENANT_FILE.write_text(
        json.dumps({"tenant_id": "tenant-2", "max_lots": 2, "max_margin_usd": 40}),
        encoding="utf-8",
    )
    lim = tenant.limits()
    assert (lim["max_lots"], lim["max_margin_usd"], lim["problem"]) == (2, 40.0, None)
    assert tenant.tenant_id() == "tenant-2"


def test_pause_is_absolute_and_fails_closed():
    assert tenant.paused() is False
    tenant.set_paused(True)
    tenant.set_paused(True)
    saved = json.loads(tenant.PAUSE_PATH.read_text(encoding="utf-8"))
    assert saved["paused"] is True and saved["changed_at"]
    assert tenant.paused() is True
    tenant.set_paused(False)
    assert tenant.paused() is False
    with pytest.raises(TypeError):
        tenant.set_paused("yes")  # type: ignore[arg-type]

    for bad in ("{oops", "[]", '{"paused": "no"}'):
        tenant.PAUSE_PATH.write_text(bad, encoding="utf-8")
        assert tenant.paused() is True
        assert tenant.pause_state()["unreadable"] is True
        notices = tenant.status()["notices"]
        assert any(n["level"] == "paused" and "could not be read" in n["headline"] for n in notices)
        tenant.set_paused(False)
        assert tenant.paused() is False
        assert json.loads(tenant.PAUSE_PATH.read_text(encoding="utf-8"))["paused"] is False


def _import_server(home, **env: str) -> subprocess.CompletedProcess:
    # like tests/test_dashboard_password.py: a throwaway process that imports the server
    # on purpose; PYTEST_CURRENT_TEST keeps the real .env out
    full = {k: v for k, v in os.environ.items() if not k.startswith(("TELEGRAM_", "TENANT_"))}
    full.update({"PYTEST_CURRENT_TEST": "subprocess", "DASHBOARD_PASSWORD": ""})
    if home is not None:
        full["TENANT_HOME"] = str(home)
    full.update(env)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent("import index_ai.server")],
        cwd=ROOT,
        env=full,
        capture_output=True,
        text=True,
        timeout=180,
    )


def test_subscriber_instance_needs_a_dashboard_password(tmp_path):
    home = tmp_path / "t2"
    home.mkdir()
    for pw in ({}, {"DASHBOARD_PASSWORD": "short"}):
        r = _import_server(home, **pw)
        assert r.returncode != 0 and "DASHBOARD_PASSWORD" in r.stderr
    ok = _import_server(home, DASHBOARD_PASSWORD="correct-horse-battery")
    assert ok.returncode == 0, ok.stderr[-2000:]
    # Richard's own local setup (no TENANT_HOME, no password) is unchanged
    local = _import_server(None)
    assert local.returncode == 0, local.stderr[-2000:]


def test_status_route_is_read_only(tmp_path):
    from fastapi.testclient import TestClient

    from index_ai.server import app

    c = TestClient(app)
    r = c.get("/api/tenant/status")
    assert r.status_code == 200
    assert set(r.json()) == {
        "tenant_id",
        "own_home",
        "paused",
        "paused_at",
        "limits",
        "lots_per_trade",
        "exposure",
        "notices",
    }
    assert c.post("/api/tenant/status").status_code == 405
    tenant.set_paused(True)
    body = c.get("/api/tenant/status")
    assert any(
        n["level"] == "paused" and n["headline"] == "Your automated trading is paused."
        for n in body.json()["notices"]
    )
    assert str(tmp_path) not in body.text
