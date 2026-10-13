"""Chronos-Bolt forecast band (Apache-2.0, amazon-science/chronos-forecasting) as optional, UNSCORED context.

Tested 2026-10-14 (research/chronos_eval.py, chronos_range_eval.py), zero-shot, walk-forward, on crypto, gold and
the India indices: direction hit-rate 47-53% (a coin flip, no better than "always up") and a cost-aware long/short
rule lost money everywhere; its 10-90% band is well calibrated (holds 76-82%) and ranks the size of the next move
about as well as trailing volatility (rank corr 0.30-0.40 vs 0.30-0.40; 0.20 vs 0.14 on 1h BTC). So it does NOT
decide anything: ``band()`` only returns numbers the trade brain lists as context beside a verdict.

ON by default whenever ``pip install -e ".[forecast]"`` (chronos-forecasting; torch is already installed) is present;
ENABLE_CHRONOS_CONTEXT=false switches it off. The model (CHRONOS_MODEL, default amazon/chronos-bolt-small, 48M params) loads lazily on first use
(~20 s once, then ~0.1 s per forecast on CPU). ``band()`` never raises.
"""

from __future__ import annotations

import importlib.util
import logging
import math
import os
from typing import Any

logger = logging.getLogger(__name__)
CTX = 256
_pipe: Any = None
_failed = False


def enabled() -> bool:
    return (
        os.getenv("ENABLE_CHRONOS_CONTEXT", "true").strip().lower() not in {"0", "false", "no", "off"}
        and importlib.util.find_spec("chronos") is not None
    )


def _load() -> Any:
    global _pipe, _failed
    if _pipe is not None or _failed:
        return _pipe
    try:
        import torch
        from chronos import BaseChronosPipeline

        _pipe = BaseChronosPipeline.from_pretrained(
            os.getenv("CHRONOS_MODEL", "amazon/chronos-bolt-small"),
            device_map="cpu",
            torch_dtype=torch.float32,
        )
    except Exception:
        _failed = True
        logger.warning("chronos model could not be loaded", exc_info=True)
    return _pipe


def prewarm() -> None:
    """Load the model in a background thread at scanner start, so the first trade decision does not wait ~20 s."""
    if enabled():
        import threading

        threading.Thread(target=_load, name="chronos-prewarm", daemon=True).start()


def band(closes: list[float], h: int = 12) -> dict[str, float] | None:
    """Forecast ``h`` bars ahead from the last ``CTX`` closes: median / 10% / 90% return and band width as a
    fraction of price. None when off, too little history, or anything fails."""
    try:
        if not enabled() or len(closes) < 64 or min(closes) <= 0:
            return None
        pipe = _load()
        if pipe is None:
            return None
        import numpy as np
        import torch

        lp = np.log(np.asarray(closes[-CTX:], dtype=float))
        q, _ = pipe.predict_quantiles(
            torch.tensor(lp, dtype=torch.float32),
            prediction_length=h,
            quantile_levels=[0.1, 0.5, 0.9],
        )
        lo, med, hi = (float(q[0, h - 1, i]) for i in range(3))
        last = float(lp[-1])
        out = {
            "h": h,
            "median_ret": math.expm1(med - last),
            "lo_ret": math.expm1(lo - last),
            "hi_ret": math.expm1(hi - last),
            "width": math.expm1(hi - last) - math.expm1(lo - last),
        }
        return {k: (round(v, 5) if k != "h" else v) for k, v in out.items()}
    except Exception:
        logger.warning("chronos forecast failed", exc_info=True)
        return None


def context_text(b: dict[str, float] | None) -> str | None:
    if not b:
        return None
    return (
        f"Chronos next {b['h']} bars: median {b['median_ret']:+.2%}, 80% band "
        f"{b['lo_ret']:+.2%} to {b['hi_ret']:+.2%}"
    )


if (
    __name__ == "__main__"
):  # self-check: off by default, and a fake pipeline is shaped like the real one
    os.environ["ENABLE_CHRONOS_CONTEXT"] = "false"
    assert band([100.0] * 300) is None  # switched off
    os.environ["ENABLE_CHRONOS_CONTEXT"] = "true"
    if importlib.util.find_spec("chronos") is None:
        print("forecast_chronos self-check ok (chronos not installed: band stays None)")
    else:
        import torch

        class Fake:
            def predict_quantiles(self, ctx, prediction_length, quantile_levels):
                last = float(ctx[-1])
                q = torch.zeros(1, prediction_length, 3)
                q[0, :, 0], q[0, :, 1], q[0, :, 2] = last - 0.01, last + 0.002, last + 0.012
                return q, q[:, :, 1]

        _pipe = Fake()
        b = band([100.0 + i * 0.01 for i in range(300)], h=6)
        assert (
            b and b["hi_ret"] > b["median_ret"] > b["lo_ret"] and abs(b["width"] - 0.0222) < 0.002
        ), b
        print("forecast_chronos self-check ok", context_text(b))
