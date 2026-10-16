"""Run a snippet of Python as a separate "subscriber" process with its own TENANT_HOME.

Tests import this like ``_fake_brokers``: ``from _tenant_worker import run, start, finish``
(pytest puts ``tests/`` on sys.path). A snippet assigns a JSON-able dict to ``result``;
this helper prints it on a line starting ``TENANT_RESULT `` and parses it back.

Snippets must never import ``index_ai.server`` -- it has heavy startup side effects and
cost. (The one test that must import the server on purpose builds its own throwaway
process, like tests/test_dashboard_password.py.)

The worker environment is explicit: no TELEGRAM_* and no inherited TENANT_* variable, and
PYTEST_CURRENT_TEST is set so the real .env is never read (the .env loader and the
single-instance lock both skip under it).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_MARK = "TENANT_RESULT "


def tenant_env(home: Path | str | None, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TELEGRAM_", "TENANT_"))}
    env["PYTEST_CURRENT_TEST"] = "tenant-worker"
    if home is not None:
        env["TENANT_HOME"] = str(home)
    env.update(extra)
    return env


def start(home: Path | str | None, code: str, **extra: str) -> subprocess.Popen:
    script = (
        "import json\n"
        + textwrap.dedent(code)
        + f"\nprint({_MARK!r} + json.dumps(result, default=str))\n"
    )
    return subprocess.Popen(
        [sys.executable, "-c", script],
        cwd=REPO,
        env=tenant_env(home, **extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )


def finish(proc: subprocess.Popen, timeout: int = 180) -> dict:
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise AssertionError(f"tenant worker timed out; stderr tail:\n{err[-3000:]}")
    lines = [ln for ln in out.splitlines() if ln.startswith(_MARK)]
    if proc.returncode != 0 or not lines:
        raise AssertionError(
            f"tenant worker failed (exit {proc.returncode}); stderr tail:\n{err[-3000:]}"
        )
    return json.loads(lines[-1][len(_MARK) :])


def run(home: Path | str | None, code: str, **extra: str) -> dict:
    return finish(start(home, code, **extra))
