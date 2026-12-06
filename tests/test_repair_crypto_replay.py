import json

import pytest

from crypto import journal
from scripts import repair_crypto_replay as R

PHANTOM = dict(strategy="smc_retest_4h", asset="ETHUSD", entry_time="2026-10-21 16:00:00+00:00",
               opened_at="2026-10-26T10:32:05", pnl_usd=-70.8, entry_price=2493.0, exit_id="x1")  # fmt: skip
REAL_SMC = dict(strategy="smc_retest_4h", asset="BTCUSD", entry_time="2026-10-26 08:00:00+00:00",
                opened_at="2026-10-26T12:01:00", pnl_usd=12.0, entry_price=80000.0, exit_id="x2")  # fmt: skip
OTHER = dict(strategy="ak_roxx_pro", asset="BNBUSD", entry_time="2026-10-20 08:00:00+00:00",
             opened_at="2026-10-26T12:00:00", pnl_usd=-3.0, entry_price=700.0, exit_id="x3")  # fmt: skip
# an old-looking entry on a strategy that does NOT replay history must never be touched, whatever its dates


def test_phantom_rule() -> None:
    assert R.is_phantom("smc_retest_4h", PHANTOM["entry_time"], PHANTOM["opened_at"])
    assert not R.is_phantom("smc_retest_4h", REAL_SMC["entry_time"], REAL_SMC["opened_at"])  # 4h after its signal bar
    assert not R.is_phantom("ak_roxx_pro", OTHER["entry_time"], OTHER["opened_at"])  # other strategies are out of scope
    assert not R.is_phantom("smc_retest_4h", None, "2026-10-26T10:00:00")  # missing time: leave it alone
    assert not R.is_phantom("smc_retest_4h", "garbage", "2026-10-26T10:00:00")


def _state():
    pos = {"entry_time": "2026-10-18 04:00:00+00:00", "opened_at": "2026-10-26T10:30:34", "side": "short"}
    ok = {"entry_time": "2026-10-26 04:00:00+00:00", "opened_at": "2026-10-26T08:10:00", "side": "long"}
    return {
        "alphatrend_4h:BTCUSD": {"position": dict(pos), "strategy": {"position": {"side": "short", "entry_time": pos["entry_time"]}, "last_ts": "2026-10-26 08:00:00+00:00"}},
        "smc_retest_4h:SOLUSD": {"position": dict(ok), "strategy": {"position": {"side": "long"}, "last_ts": "2026-10-26 08:00:00+00:00"}},
        "cpr_trend:BTCUSD": {"position": {"entry_time": "2026-10-20 00:00:00+00:00", "opened_at": "2026-10-26T10:00:00"}, "strategy": {}},
        "smc_retest_4h:ETHUSD": {"position": None, "strategy": {"position": {"side": "long", "entry_time": "2026-10-21 16:00:00+00:00"}, "last_ts": "2026-10-26 08:00:00+00:00"}},
        "_live_reconciled": "2026-10-26",
    }  # fmt: skip


def test_plan_finds_only_phantoms() -> None:
    rows = [dict(PHANTOM), dict(REAL_SMC), dict(OTHER), dict(PHANTOM, asset="BTCUSD")]
    found = R.plan(rows, _state())
    assert len(found["rows"]) == 2 and found["pnl_usd"] == -141.6
    assert found["slots"] == ["alphatrend_4h:BTCUSD", "smc_retest_4h:ETHUSD"]  # not the fresh one, not another strategy


def test_apply_removes_phantoms_and_leaves_everything_else_byte_for_byte() -> None:
    rows = [dict(PHANTOM), dict(REAL_SMC), dict(OTHER)]
    state = _state()
    found = R.plan(rows, state)
    kept, new = R.apply(rows, state, found)
    assert kept == [REAL_SMC, OTHER]
    assert new["alphatrend_4h:BTCUSD"]["position"] is None and new["alphatrend_4h:BTCUSD"]["strategy"]["position"] is None
    assert new["smc_retest_4h:ETHUSD"]["strategy"]["position"] is None
    assert new["smc_retest_4h:SOLUSD"]["position"]["side"] == "long"  # the genuine fresh position survives
    assert new["cpr_trend:BTCUSD"]["position"] is not None and new["_live_reconciled"] == "2026-10-26"
    assert new["alphatrend_4h:BTCUSD"]["strategy"]["last_ts"] == "2026-10-26 08:00:00+00:00"  # cursors untouched


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "crypto_journal.jsonl")
    monkeypatch.setattr(journal, "STATE_PATH", tmp_path / "crypto_state.json")
    monkeypatch.setattr(journal, "CRYPTO_MEMORY", tmp_path)
    journal.JOURNAL_PATH.write_text(
        "\n".join(json.dumps(r) for r in (PHANTOM, REAL_SMC, OTHER)) + "\nthis line is not json\n", encoding="utf-8"
    )
    journal.STATE_PATH.write_text(json.dumps(_state()), encoding="utf-8")
    monkeypatch.setattr(R, "_server_is_up", lambda: False)
    return tmp_path


def test_dry_run_changes_nothing(files, capsys) -> None:
    before = (journal.JOURNAL_PATH.read_bytes(), journal.STATE_PATH.read_bytes())
    assert R.main([]) == 0
    assert (journal.JOURNAL_PATH.read_bytes(), journal.STATE_PATH.read_bytes()) == before
    assert "dry run" in capsys.readouterr().out


def test_apply_backs_up_then_repairs_and_keeps_unreadable_lines(files) -> None:
    original = journal.JOURNAL_PATH.read_bytes()
    assert R.main(["--apply"]) == 0
    backups = list((files / "backups").glob("crypto-replay-repair-*"))
    assert len(backups) == 1 and (backups[0] / "crypto_journal.jsonl").read_bytes() == original
    lines = journal.JOURNAL_PATH.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and lines[-1] == "this line is not json"  # phantom gone, unreadable line preserved
    assert [json.loads(x)["exit_id"] for x in lines[:2]] == ["x2", "x3"]
    assert R.main(["--apply"]) == 0  # idempotent: nothing left to do
    assert len(list((files / "backups").glob("*"))) == 1  # and no second backup for a no-op


def test_apply_refuses_while_the_server_is_running(files, monkeypatch) -> None:
    monkeypatch.setattr(R, "_server_is_up", lambda: True)
    before = journal.JOURNAL_PATH.read_bytes()
    assert R.main(["--apply"]) == 2
    assert journal.JOURNAL_PATH.read_bytes() == before and not (files / "backups").exists()
    assert R.main(["--apply", "--force"]) == 0
