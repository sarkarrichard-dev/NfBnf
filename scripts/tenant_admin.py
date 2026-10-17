"""Operator tool: create and manage a subscriber's own folder.

A subscriber folder holds one subscriber's own settings, journal, models and dashboard
password. It is separate from the main memory/ folder, which holds the shared market data.

The size limits are the operator's decision, and this script is the only way to set or
raise them -- no dashboard or API can. Before running "init", decide: "What is the
biggest size you want to allow this person to trade? For example 2 lots in India and
$50 per crypto trade." There is no default; both numbers are required.

Examples (PowerShell):

    python -m scripts.tenant_admin init C:\\algo\\tenants\\alice --tenant-id alice --max-lots 2 --max-margin-usd 50
    python -m scripts.tenant_admin init C:\\algo\\tenants\\alice --tenant-id alice --max-lots 2 --max-margin-usd 50 --copy-strategy-from .env
    python -m scripts.tenant_admin limits C:\\algo\\tenants\\alice --max-lots 3
    python -m scripts.tenant_admin show C:\\algo\\tenants\\alice

"init" prints the subscriber's dashboard password once. It is also saved in the new
folder's .env, which stays out of git. Keep it safe: nothing can show it again.

A subscriber's server is started with that folder as TENANT_HOME, on its own port:

    $env:TENANT_HOME = "C:\\algo\\tenants\\alice"; python -m uvicorn index_ai.server:app --port 8001

This script runs offline. It never reads the main .env (only a file you point
--copy-strategy-from at) and never touches memory/.
"""

from __future__ import annotations

import argparse
import json
import math
import secrets
from pathlib import Path

from dotenv import dotenv_values

from index_ai import config
from index_ai.atomic_io import atomic_write_json
from index_ai.market_clock import now_ist_iso
from index_ai.trade_lots import MAX_LOTS_PER_TRADE, MIN_LOTS_PER_TRADE

# --copy-strategy-from copies strategy settings only. Anything that is a secret, a broker or
# messaging setting, an arming/mode switch or a size is left out, so a new subscriber starts
# in Paper mode at the default size and the operator decides the rest.
_DENY_CONTAINS = (
    "TOKEN", "SECRET", "PASSWORD", "API_KEY", "CLIENT_ID", "TOTP",
    "SIZE_BTC", "LEVERAGE", "MAX_DAILY_LOSS", "MAX_CONCURRENT", "MAX_OPEN_TOTAL", "COMMODITY_LOTS",
)
_DENY_PREFIXES = (
    "DHAN_", "DELTA_", "TELEGRAM_", "AWS_", "S3_", "HF_",
    "DASHBOARD_", "ADMIN_", "WORKER_", "TENANT_", "PUBLIC_",
)
_DENY_NAMES = {
    "TRADING_MODE", "ALLOW_LIVE_TRADING", "CRYPTO_TRADING_MODE", "CRYPTO_ALLOW_LIVE",
    "LOTS_PER_TRADE", "CRYPTO_MARGIN_PER_POSITION_USD", "CRYPTO_DEPLOY_USD", "ENABLE_S3_BACKUP",
}


def _denied(name: str) -> bool:
    key = name.upper()
    return (
        key in _DENY_NAMES
        or key.startswith(_DENY_PREFIXES)
        or any(part in key for part in _DENY_CONTAINS)
    )


class _Refuse(Exception):
    """A plain-words reason the script will not go on."""


def _home(raw: str) -> Path:
    home = Path(raw).expanduser().resolve()
    root, memory = config.ROOT.resolve(), config.MEMORY_DIR.resolve()
    if home == root:
        raise _Refuse("That is the app folder itself. Pick a separate folder for the subscriber.")
    if home == memory or memory in home.parents:
        raise _Refuse("That is inside the shared memory folder. Pick a separate folder.")
    return home


def _max_lots(value: int) -> int:
    if not MIN_LOTS_PER_TRADE <= value <= MAX_LOTS_PER_TRADE:
        raise _Refuse(f"Max lots must be a whole number from {MIN_LOTS_PER_TRADE} to {MAX_LOTS_PER_TRADE}.")
    return value


def _max_margin(value: float) -> float:
    if not math.isfinite(value) or value < 1.0:
        raise _Refuse("Max margin must be a normal dollar amount of at least 1.")
    return float(value)


def _read_tenant(home: Path) -> dict:
    path = home / "tenant.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _Refuse(f"There is no readable tenant.json in {home}. Use init first.") from None
    if not isinstance(data, dict):
        raise _Refuse(f"{path} is not a settings object.")
    return data


def _strategy_lines(source: str) -> tuple[list[str], list[str], list[str]]:
    path = Path(source)
    if not path.is_file():
        raise _Refuse(f"Cannot find the settings file to copy from: {source}")
    lines: list[str] = []
    copied: list[str] = []
    skipped: list[str] = []
    for name, value in dotenv_values(path).items():
        if value is None:
            continue
        if _denied(name):
            skipped.append(name)
            continue
        clean = value.replace('"', "").replace("\r", " ").replace("\n", " ")
        lines.append(f'{name}="{clean}"')
        copied.append(name)
    return lines, copied, skipped


def cmd_init(args: argparse.Namespace) -> int:
    home = _home(args.home)
    lots, margin = _max_lots(args.max_lots), _max_margin(args.max_margin_usd)
    if (home / "tenant.json").exists():
        raise _Refuse("This folder already has its own limits file. Use limits to change it.")
    if (home / ".env").exists():
        raise _Refuse("This folder already has its own settings file (.env). Nothing was changed.")
    env_lines, copied, skipped = ([], [], [])
    if args.copy_strategy_from:
        env_lines, copied, skipped = _strategy_lines(args.copy_strategy_from)

    home.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        home / "tenant.json",
        {
            "tenant_id": args.tenant_id.strip(),
            "max_lots": lots,
            "max_margin_usd": margin,
            "updated_at": now_ist_iso(),
        },
    )
    # every subscriber server refuses to start without a dashboard password; 18 random
    # bytes -> 24 URL-safe characters, so no quoting is needed in .env
    password = secrets.token_urlsafe(18)
    (home / ".env").write_text("\n".join([f"DASHBOARD_PASSWORD={password}", *env_lines]) + "\n", encoding="utf-8")

    print(f"Created subscriber folder: {home}")
    print(f"Limits: up to {lots} lots per trade and ${margin:,.2f} per crypto position.")
    if args.copy_strategy_from:
        print("Copied: " + (", ".join(copied) or "(none)"))
        print("Not copied: " + (", ".join(skipped) or "(none)"))
    # the one and only place the password is shown -- never logged, never in tenant.json
    print(f"Dashboard password for this subscriber (shown once; it is also saved in {home / '.env'}): {password}")
    return 0


def cmd_limits(args: argparse.Namespace) -> int:
    home = _home(args.home)
    if args.max_lots is None and args.max_margin_usd is None:
        raise _Refuse("Give --max-lots and/or --max-margin-usd.")
    data = _read_tenant(home)
    if args.max_lots is not None:
        data["max_lots"] = _max_lots(args.max_lots)
    if args.max_margin_usd is not None:
        data["max_margin_usd"] = _max_margin(args.max_margin_usd)
    data["updated_at"] = now_ist_iso()
    atomic_write_json(home / "tenant.json", data)
    print(f"Limits now: {data.get('max_lots')} lots per trade, ${data.get('max_margin_usd')} per crypto position.")
    print("A running server picks this up on the next size check; no restart needed.")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    home = _home(args.home)
    data = _read_tenant(home)
    pause = {"paused": False, "changed_at": None}
    pause_file = home / "pause.json"
    if pause_file.exists():
        try:
            raw = json.loads(pause_file.read_text(encoding="utf-8"))
            pause = {"paused": bool(raw["paused"]), "changed_at": raw.get("changed_at")}
        except (OSError, ValueError, KeyError, TypeError):
            pause = {"paused": True, "changed_at": None, "unreadable": True}
    print(json.dumps({"tenant": data, **pause}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    init = sub.add_parser("init", help="create a subscriber folder with limits and a dashboard password")
    init.add_argument("home", help="the subscriber's folder (will be created)")
    init.add_argument("--tenant-id", required=True, help="short name, e.g. alice")
    init.add_argument("--max-lots", type=int, required=True, help="most India lots per trade")
    init.add_argument("--max-margin-usd", type=float, required=True, help="most crypto $ per position")
    init.add_argument("--copy-strategy-from", metavar="ENV_FILE",
                      help="copy strategy settings (never secrets, keys, mode or sizes) from this file")
    init.set_defaults(func=cmd_init)

    lim = sub.add_parser("limits", help="change a subscriber's limits")
    lim.add_argument("home")
    lim.add_argument("--max-lots", type=int)
    lim.add_argument("--max-margin-usd", type=float)
    lim.set_defaults(func=cmd_limits)

    show = sub.add_parser("show", help="print a subscriber's limits and pause state")
    show.add_argument("home")
    show.set_defaults(func=cmd_show)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except _Refuse as exc:
        print(f"REFUSING - {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
