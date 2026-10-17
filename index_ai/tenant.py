"""One running instance serves one subscriber. This module holds that subscriber's own
small files: who they are, the size limit the operator set for them, and their pause flag.

Nothing here takes a tenant id from a request -- which subscriber this is gets decided
once, by TENANT_HOME in the process environment (see index_ai.config).

Top-level imports are kept to stdlib + config/atomic_io/market_clock so that other
modules (crypto.config, trade_lots) can import this one later without an import cycle.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any

from index_ai.atomic_io import atomic_write_json
from index_ai.config import SHARED_READ_ONLY, TENANT_DIR
from index_ai.market_clock import now_ist_iso

logger = logging.getLogger(__name__)

# tenant.json is written by the operator only: {"tenant_id", "max_lots", "max_margin_usd"}.
# At runtime it is read-only here.
TENANT_FILE = TENANT_DIR / "tenant.json"
# pause.json: {"paused": bool, "changed_at": IST ISO string}. An absolute overwrite, no lock.
PAUSE_PATH = TENANT_DIR / "pause.json"

_NO_LIMIT_SET = (
    "No size limit is set for this account yet, so trade sizes are held at the "
    "smallest (1 lot, $1) until one is set."
)
_LIMIT_UNREADABLE = (
    "This account's size limit could not be read, so trade sizes are held at the "
    "smallest (1 lot, $1) until it is fixed."
)


def _read_object(path: Any) -> dict[str, Any] | None:
    """The file's JSON object, or None when it is absent. Raises ValueError if unreadable."""
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def tenant_id() -> str:
    try:
        data = _read_object(TENANT_FILE)
    except ValueError:
        data = None
    name = (data or {}).get("tenant_id")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return TENANT_DIR.name if SHARED_READ_ONLY else "default"


def limits() -> dict[str, Any]:
    """The operator's size ceiling. Never raises.

    Richard's default instance with no tenant.json has no extra limit. In a subscriber's
    home a missing, unreadable or invalid limit holds that size at the smallest, with a
    plain notice -- never silently unlimited.
    """
    from index_ai.trade_lots import MAX_LOTS_PER_TRADE, MIN_LOTS_PER_TRADE

    try:
        data = _read_object(TENANT_FILE)
    except ValueError as exc:
        logger.warning("tenant.json could not be read (%s); holding size at the smallest", exc)
        return {"max_lots": 1, "max_margin_usd": 1.0, "problem": _LIMIT_UNREADABLE}
    if data is None:
        if not SHARED_READ_ONLY:
            return {"max_lots": None, "max_margin_usd": None, "problem": None}
        return {"max_lots": 1, "max_margin_usd": 1.0, "problem": _NO_LIMIT_SET}

    bad = False
    lots = data.get("max_lots")
    if (
        isinstance(lots, int)
        and not isinstance(lots, bool)
        and MIN_LOTS_PER_TRADE <= lots <= MAX_LOTS_PER_TRADE
    ):
        max_lots = lots
    else:
        max_lots, bad = 1, True
    margin = data.get("max_margin_usd")
    if (
        isinstance(margin, (int, float))
        and not isinstance(margin, bool)
        and math.isfinite(margin)
        and margin >= 1.0
    ):
        max_margin = float(margin)
    else:
        max_margin, bad = 1.0, True
    if bad:
        logger.warning(
            "tenant.json has a missing or invalid size limit; holding it at the smallest"
        )
    return {
        "max_lots": max_lots,
        "max_margin_usd": max_margin,
        "problem": _LIMIT_UNREADABLE if bad else None,
    }


def pause_state() -> dict[str, Any]:
    """Absent file = not paused. Unreadable file = paused for NEW entries (fail closed);
    exits are never gated, so holding new trades is the safe side."""
    try:
        data = _read_object(PAUSE_PATH)
        if data is not None and not isinstance(data.get("paused"), bool):
            raise ValueError("'paused' is not true/false")
    except ValueError as exc:
        logger.warning("pause.json could not be read (%s); holding new entries", exc)
        return {"paused": True, "changed_at": None, "unreadable": True}
    if data is None:
        return {"paused": False, "changed_at": None, "unreadable": False}
    changed = data.get("changed_at")
    return {
        "paused": data["paused"],
        "changed_at": changed if isinstance(changed, str) else None,
        "unreadable": False,
    }


def paused() -> bool:
    return pause_state()["paused"]


def set_paused(value: bool) -> dict[str, Any]:
    """Absolute overwrite (atomic, no lock): repeating it gives the same result."""
    if not isinstance(value, bool):
        raise TypeError("paused must be true or false")
    state = {"paused": value, "changed_at": now_ist_iso()}
    atomic_write_json(PAUSE_PATH, state)
    logger.info("The dashboard user %s automated trading.", "paused" if value else "resumed")
    return state


def exposure_notice() -> dict[str, Any]:
    """Plain-words view of the risk manager's day state (read only). Never raises.

    The numbers come from risk_manager.account_day(), and the size from the same
    india_lots() that sizes new orders, so the words cannot disagree with the orders.
    """
    from index_ai.risk_manager import account_day, india_lots
    from index_ai.trade_lots import get_lots_per_trade

    normal: dict[str, Any] = {
        "level": "normal",
        "headline": None,
        "detail": None,
        "configured_lots": None,
        "effective_lots": None,
        "lost_rupees": None,
        "limit_rupees": None,
        "used_pct": None,
    }
    try:
        day = account_day()
        configured = get_lots_per_trade()
        effective = india_lots(configured)
    except Exception:
        logger.warning("could not read today's loss figures for the notice", exc_info=True)
        return normal

    lost = f"₹{day['lost_rupees']:,.0f}"
    limit = f"₹{day['limit_rupees']:,.0f}"
    level = {"TIGHTENED": "tightened", "STOPPED": "stopped"}.get(day["state"], "normal")
    headline = detail = None
    if level == "tightened" and configured > 1:
        headline = f"New India trades are 1 lot today instead of {configured}."
        detail = (
            f"You have lost {lost} today, more than half of your {limit} daily safety limit. "
            "Trades already open are not changed. Your normal size comes back tomorrow."
        )
    elif level == "tightened":
        headline = "More than half of today's safety limit is used."
        detail = (
            f"You have lost {lost} of your {limit} daily safety limit. Your trades are "
            f"already at the smallest size (1 lot). If the loss reaches {limit}, new trades "
            "stop for today."
        )
    elif level == "stopped":
        headline = "New trades are stopped for today."
        detail = (
            f"You have lost {lost}, which reaches your {limit} daily safety limit (India and "
            "crypto together). Trades already open keep their stops, and you can still close "
            "them yourself. New trades start again tomorrow."
        )
    return {
        "level": level,
        "headline": headline,
        "detail": detail,
        "configured_lots": configured,
        "effective_lots": effective,
        "lost_rupees": day["lost_rupees"],
        "limit_rupees": day["limit_rupees"],
        "used_pct": day["used_pct"],
    }


def status() -> dict[str, Any]:
    from index_ai.trade_lots import get_lots_per_trade

    pause = pause_state()
    lim = limits()
    notices: list[dict[str, str]] = []
    if pause["unreadable"]:
        notices.append(
            {
                "level": "paused",
                "headline": "Your pause setting could not be read, so new automated trades are held.",
                "detail": (
                    "Trades already open keep their stops, and you can still close them "
                    "yourself. Press Resume to clear it."
                ),
            }
        )
    elif pause["paused"]:
        notices.append(
            {
                "level": "paused",
                "headline": "Your automated trading is paused.",
                "detail": (
                    "No new automated trades will be opened. Trades already open keep "
                    "their stops, and you can still close them yourself."
                ),
            }
        )
    if lim["problem"]:
        notices.append(
            {
                "level": "tightened",
                "headline": "Your trade size is held at the smallest.",
                "detail": lim["problem"],
            }
        )
    exposure = exposure_notice()
    if exposure["level"] != "normal":
        notices.append({k: exposure[k] for k in ("level", "headline", "detail")})
    return {
        "tenant_id": tenant_id(),
        "own_home": SHARED_READ_ONLY,
        "paused": pause["paused"],
        "paused_at": pause["changed_at"],
        "limits": lim,
        "lots_per_trade": get_lots_per_trade(),
        "exposure": exposure,
        "notices": notices,
    }
