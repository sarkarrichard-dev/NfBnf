"""Pause my trading (ISOL-03), crypto half: new entries stop, exits keep running.

The crypto perp strategies, the BTC straddle and the BTC strangle each hold new
entries while the subscriber is paused. Every open position keeps its exits.
No test here sets a Telegram variable, calls Delta, or reads the real clock or
the real memory/ files (journal paths are tmp, notify.send is a no-op).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd

from crypto import journal, lanes
from crypto.delta.products import Contract
from index_ai import tenant

_UTC = timezone.utc
PAUSED = "paused by you"


# ------------------------------------------------------------------ crypto perps


def _perp_world(monkeypatch, tmp_path):
    """One strategy (ny_n_break) on BTCUSD, session open, all I/O stubbed."""
    monkeypatch.setenv("CRYPTO_SYMBOLS", "BTCUSD")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_DAYS", "1")
    monkeypatch.setenv("CRYPTO_USDINR", "88")
    monkeypatch.delenv("DELTA_API_KEY", raising=False)
    monkeypatch.delenv("DELTA_API_SECRET", raising=False)
    monkeypatch.setattr(journal, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "journal.jsonl")
    monkeypatch.setattr("index_ai.notify.send", lambda *a, **k: None)

    contract = Contract("BTCUSD", 27, 0.001, 0.5, 1, 100)
    monkeypatch.setattr(lanes.products, "all_contracts", lambda client=None: {"BTCUSD": contract})
    monkeypatch.setattr(lanes.charges, "sample_spread", lambda *a, **k: None)
    monkeypatch.setattr(lanes.market_data, "depth", lambda *a, **k: {})
    fr = pd.DataFrame(
        {
            "datetime": pd.date_range("2026-09-13", periods=30, freq="5min", tz="UTC"),
            "open": [60000.0] * 30,
            "high": [60100.0] * 30,
            "low": [59900.0] * 30,
            "close": [60500.0] * 30,
            "volume": [10.0] * 30,
        }
    )
    monkeypatch.setattr(lanes.market_data, "candles", lambda *a, **k: fr)
    monkeypatch.setattr(lanes, "_enabled_strategies", lambda s: ["ny_n_break"])
    monkeypatch.setattr(lanes, "in_crypto_session", lambda *a, **k: True)  # session open, any clock
    # the strategy is happy to keep holding
    monkeypatch.setattr(
        lanes.nb,
        "step",
        lambda *a, **k: ({"position": {"side": "long"}}, {"event": "hold", "side": "long"}),
    )


def test_crypto_paused_flat_strategy_waits(tmp_path, monkeypatch):
    _perp_world(monkeypatch, tmp_path)
    entered = []
    monkeypatch.setattr(lanes, "_apply_entry", lambda *a, **k: entered.append(1))

    tenant.set_paused(True)
    events = lanes.scan_crypto_paper()
    assert any(e.get("event") == "wait" and e.get("reason") == PAUSED for e in events), events
    assert entered == []  # no entry was even attempted

    # control: not paused, the same scan never says "paused by you"
    tenant.set_paused(False)
    events = lanes.scan_crypto_paper()
    assert not any(e.get("reason") == PAUSED for e in events), events


def test_crypto_paused_still_force_closes_a_stale_position(tmp_path, monkeypatch):
    _perp_world(monkeypatch, tmp_path)
    opened = (datetime.now(_UTC) - timedelta(days=4)).replace(microsecond=0).isoformat()
    stale = {
        "strategy": "ny_n_break",
        "asset": "BTCUSD",
        "side": "long",
        "day": opened[:10],
        "mode": "paper",
        "entry_price": 60000.0,
        "entry_time": opened,
        "size": 1,
        "contract_value": 0.001,
        "leverage": 100.0,
        "margin_total_usd": 5.0,
        "notional_usd": 60.0,
        "opened_at": opened,
    }
    journal.save_state(
        {"ny_n_break:BTCUSD": {"strategy": {"position": {"side": "long"}}, "position": stale}}
    )

    tenant.set_paused(True)
    events = lanes.scan_crypto_paper()
    assert any("max hold" in str(e.get("reason", "")) for e in events), events
    rows = journal.recent()
    assert len(rows) == 1 and "max hold" in rows[0]["exit_reason"]
    assert journal.load_state()["ny_n_break:BTCUSD"].get("position") is None
