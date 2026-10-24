from index_ai import market_log
from scripts import decisions_today


def test_summary_counts_decisions_by_instrument_lane_and_event(tmp_path, monkeypatch):
    monkeypatch.setattr(market_log, "DB_PATH", tmp_path / "m.sqlite")
    monkeypatch.setenv("ENABLE_MARKET_LOG", "true")
    market_log.record_decision("NIFTY", "both", "no_trade", traded=False, reason="spot pinned near max pain")
    market_log.record_decision("NIFTY", "both", "no_trade", traded=False, reason="spot pinned near max pain")
    market_log.record_decision("NIFTY", "sell", "executed", traded=True)
    session = market_log.today_ist_date()
    rows = decisions_today.summarize(session, db_path=tmp_path / "m.sqlite")
    assert rows[0] == ("NIFTY", "both", "no_trade", 2)
    assert ("NIFTY", "sell", "executed", 1) in rows
    why = decisions_today.summarize(session, db_path=tmp_path / "m.sqlite", with_reasons=True)
    assert why[0][-2:] == ("spot pinned near max pain", 2)
    assert decisions_today.summarize("1999-01-01", db_path=tmp_path / "m.sqlite") == []
