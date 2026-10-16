"""BRAIN — reads a quarterly result and says strong / good / mixed / weak / poor.

Plain growth rules, no LLM. Year-on-year counts more than quarter-on-quarter (seasonality),
profit counts more than revenue, margin change breaks ties. Thresholds are starting points."""

from __future__ import annotations

from investing.outlook.models import ResultMetrics


def _band(v: float | None, hi: float, lo: float) -> float:
    """+1 above hi, -1 below lo, else 0; None counts as 0."""
    if v is None:
        return 0.0
    return 1.0 if v >= hi else -1.0 if v <= lo else 0.0


def score_result(m: ResultMetrics) -> tuple[float, str, list[str]]:
    """(score -1..+1, label, reasons)."""
    parts = [
        (_band(m.profit_yoy, 0.15, -0.05), 0.35, "profit", m.profit_yoy),
        (_band(m.rev_yoy, 0.10, 0.0), 0.25, "revenue", m.rev_yoy),
        (_band(m.profit_qoq, 0.10, -0.10), 0.15, "profit vs last quarter", m.profit_qoq),
        (_band(m.rev_qoq, 0.05, -0.05), 0.10, "revenue vs last quarter", m.rev_qoq),
    ]
    score, reasons, weight = 0.0, [], 0.0
    for band, w, name, raw in parts:
        if raw is None:
            continue
        weight += w
        score += band * w
        if band:
            reasons.append(f"{name} {'up' if raw > 0 else 'down'} {abs(raw) * 100:.0f}%")
    if m.margin_change_pp is not None:
        weight += 0.15
        if abs(m.margin_change_pp) >= 1:
            score += (0.15 if m.margin_change_pp > 0 else -0.15)
            reasons.append(f"margin {'up' if m.margin_change_pp > 0 else 'down'} {abs(m.margin_change_pp):.1f} pts")
    score = 0.0 if weight == 0 else score / weight
    label = (
        "strong" if score >= 0.6 else "good" if score >= 0.25
        else "poor" if score <= -0.6 else "weak" if score <= -0.25 else "mixed"
    )
    return round(score, 2), label, reasons or ["no clear move in either direction"]
