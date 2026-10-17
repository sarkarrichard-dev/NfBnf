"""The operator script that creates a subscriber's folder, limits and dashboard password.

Everything runs offline against tmp folders -- never the real .env or memory/.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys

import pytest
from dotenv import dotenv_values

from index_ai import config, tenant
from scripts import fresh_start as fs
from scripts import tenant_admin as ta


def _init(home, *extra, tenant_id="alice", lots="2", margin="50") -> int:
    return ta.main(
        [
            "init",
            str(home),
            "--tenant-id",
            tenant_id,
            "--max-lots",
            lots,
            "--max-margin-usd",
            margin,
            *extra,
        ]
    )


def _code(argv) -> int:
    """Exit code whether main returned it or argparse exited with it."""
    try:
        return ta.main(argv)
    except SystemExit as exc:
        return int(exc.code or 0)


def test_init_creates_the_folder_and_limits(tmp_path, monkeypatch):
    home = tmp_path / "alice"
    assert _init(home) == 0
    data = json.loads((home / "tenant.json").read_text(encoding="utf-8"))
    assert data["tenant_id"] == "alice"
    assert data["max_lots"] == 2 and data["max_margin_usd"] == 50.0
    assert data["updated_at"]
    monkeypatch.setattr(tenant, "TENANT_FILE", home / "tenant.json")
    assert tenant.limits() == {"max_lots": 2, "max_margin_usd": 50.0, "problem": None}


def test_init_sets_a_dashboard_password_printed_once(tmp_path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    alice, bob = tmp_path / "alice", tmp_path / "bob"
    assert _init(alice) == 0
    out = capsys.readouterr().out
    pw = dotenv_values(alice / ".env")["DASHBOARD_PASSWORD"]
    assert len(pw) >= 16
    assert out.count(pw) == 1
    assert pw not in caplog.text
    assert pw not in (alice / "tenant.json").read_text(encoding="utf-8")
    assert ta.main(["show", str(alice)]) == 0
    assert pw not in capsys.readouterr().out

    assert _init(bob, tenant_id="bob") == 0
    assert dotenv_values(bob / ".env")["DASHBOARD_PASSWORD"] != pw
    capsys.readouterr()

    # an existing .env is never overwritten
    carol = tmp_path / "carol"
    carol.mkdir()
    (carol / ".env").write_text("KEEP=me\n", encoding="utf-8")
    assert _init(carol, tenant_id="carol") != 0
    assert (carol / ".env").read_text(encoding="utf-8") == "KEEP=me\n"
    assert not (carol / "tenant.json").exists()


def test_init_requires_both_limits(tmp_path):
    home = tmp_path / "x"
    for argv in (
        ["init", str(home), "--tenant-id", "x", "--max-margin-usd", "50"],
        ["init", str(home), "--tenant-id", "x", "--max-lots", "2"],
        ["init", str(home), "--max-lots", "2", "--max-margin-usd", "50"],
    ):
        with pytest.raises(SystemExit) as exc:
            ta.main(argv)
        assert exc.value.code == 2
    assert not home.exists()


@pytest.mark.parametrize(
    "lots, margin",
    [
        ("0", "50"),
        ("11", "50"),
        ("2.5", "50"),
        ("2", "0.5"),
        ("2", "inf"),
        ("2", "nan"),
        ("2", "x"),
    ],
)
def test_init_refuses_bad_values(tmp_path, lots, margin):
    home = tmp_path / "bad"
    assert (
        _code(
            ["init", str(home), "--tenant-id", "t", "--max-lots", lots, "--max-margin-usd", margin]
        )
        != 0
    )
    assert not home.exists()


@pytest.mark.parametrize("where", ["root", "memory", "inside_memory"])
def test_init_refuses_bad_homes(where):
    home = {
        "root": config.ROOT,
        "memory": config.MEMORY_DIR,
        "inside_memory": config.MEMORY_DIR / "zz_tenant_admin_test",
    }[where]
    existed, had_file = home.exists(), (home / "tenant.json").exists()
    assert _init(home) != 0
    assert home.exists() == existed
    assert (home / "tenant.json").exists() == had_file  # nothing was written
    if where == "inside_memory":
        assert not home.exists()


def test_init_refuses_existing_tenant_file(tmp_path):
    home = tmp_path / "alice"
    home.mkdir()
    (home / "tenant.json").write_text('{"keep": true}', encoding="utf-8")
    assert _init(home) != 0
    assert (home / "tenant.json").read_text(encoding="utf-8") == '{"keep": true}'
    assert not (home / ".env").exists()


def test_limits_updates_one_value(tmp_path):
    home = tmp_path / "alice"
    assert _init(home) == 0
    assert ta.main(["limits", str(home), "--max-lots", "3"]) == 0
    data = json.loads((home / "tenant.json").read_text(encoding="utf-8"))
    assert data["max_lots"] == 3 and data["max_margin_usd"] == 50.0
    assert data["tenant_id"] == "alice"
    assert ta.main(["limits", str(home)]) != 0
    assert _code(["limits", str(home), "--max-lots", "11"]) != 0
    assert json.loads((home / "tenant.json").read_text(encoding="utf-8"))["max_lots"] == 3
    assert ta.main(["limits", str(tmp_path / "nobody"), "--max-lots", "1"]) != 0


def test_show_prints_the_file(tmp_path, capsys):
    home = tmp_path / "alice"
    assert _init(home) == 0
    capsys.readouterr()
    assert ta.main(["show", str(home)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["tenant"]["tenant_id"] == "alice"
    assert shown["tenant"]["max_lots"] == 2 and shown["paused"] is False
    (home / "pause.json").write_text('{"paused": true, "changed_at": "t"}', encoding="utf-8")
    assert ta.main(["show", str(home)]) == 0
    assert json.loads(capsys.readouterr().out)["paused"] is True


def test_copy_strategy_never_copies_secrets(tmp_path, capsys):
    src = tmp_path / "source.env"
    src.write_text(
        "\n".join(
            [
                "EMA_FAST_PERIOD=9",
                "CPR_CREDIT_CONFIDENCE_GATE=0.5",
                "CRYPTO_CPR_TREND_ENABLED=true",
                "DHAN_ACCESS_TOKEN=abc",
                "DHAN_CLIENT_ID=1",
                "DELTA_API_SECRET=s",
                "TELEGRAM_BOT_TOKEN=t",
                "ANTHROPIC_API_KEY=k",
                "DASHBOARD_PASSWORD=p",
                "ADMIN_API_SECRET=a",
                "TRADING_MODE=LIVE",
                "ALLOW_LIVE_TRADING=true",
                "CRYPTO_TRADING_MODE=LIVE",
                "CRYPTO_ALLOW_LIVE=true",
                "LOTS_PER_TRADE=5",
                "CRYPTO_MARGIN_PER_POSITION_USD=500",
                "ENABLE_S3_BACKUP=true",
                "TENANT_HOME=x",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    home = tmp_path / "alice"
    assert _init(home, "--copy-strategy-from", str(src)) == 0
    out = capsys.readouterr().out
    env = dotenv_values(home / ".env")
    assert set(env) == {
        "EMA_FAST_PERIOD",
        "CPR_CREDIT_CONFIDENCE_GATE",
        "CRYPTO_CPR_TREND_ENABLED",
        "DASHBOARD_PASSWORD",
    }
    assert env["EMA_FAST_PERIOD"] == "9" and env["CRYPTO_CPR_TREND_ENABLED"] == "true"
    assert env["DASHBOARD_PASSWORD"] != "p" and len(env["DASHBOARD_PASSWORD"]) >= 16
    # names only: the two summary lines list key names, and no secret value appears anywhere
    copied = next(ln for ln in out.splitlines() if ln.startswith("Copied:"))
    skipped = next(ln for ln in out.splitlines() if ln.startswith("Not copied:"))
    assert "EMA_FAST_PERIOD" in copied and "DHAN_ACCESS_TOKEN" in skipped
    assert "TRADING_MODE" in skipped and "LOTS_PER_TRADE" in skipped
    assert "abc" not in out
    for line in (copied, skipped):
        assert not re.search(r"=|\b(abc|s|t|k|p|a)\b", line.split(":", 1)[1])
    assert not re.search(r"=(abc|s|t|k|p|a)\b", out)


def test_help_lists_the_subcommands():
    out = subprocess.run(
        [sys.executable, "-m", "scripts.tenant_admin", "--help"],
        cwd=config.ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert out.returncode == 0
    for word in ("init", "limits", "show"):
        assert word in out.stdout


def test_fresh_start_refuses_in_a_subscriber_instance(monkeypatch, capsys):
    monkeypatch.setattr(config, "SHARED_READ_ONLY", True)

    def boom():
        raise AssertionError("fresh_start went on past the refusal")

    monkeypatch.setattr(fs, "_server_running", boom)
    assert fs.main([]) == 1
    assert capsys.readouterr().out.startswith("REFUSING")
