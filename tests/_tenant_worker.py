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


_PROBE = """
    import importlib, os
    from pathlib import Path
    result = {}
    for mod, attr in json.loads(os.environ["TENANT_SPECS"]):
        m = importlib.import_module(mod)
        call = attr.endswith("()")
        v = getattr(m, attr[:-2] if call else attr)
        v = v() if call else v
        result[mod + ":" + attr] = str(Path(v).resolve())
"""


def probe_paths(home: Path | str | None, specs: list[tuple[str, str]]) -> dict:
    """Resolved path of every (module, attribute) in a fresh process; an attribute
    ending in "()" is called first."""
    return run(home, _PROBE, TENANT_SPECS=json.dumps(specs))


def _check(got: dict, entries: list[tuple[str, str, str]], expected) -> list[str]:
    return [
        f"{mod}:{attr} is {got[f'{mod}:{attr}']}, expected {want}"
        for mod, attr, rel in entries
        if Path(got[f"{mod}:{attr}"]) != (want := expected(rel))
    ]


def assert_default_unchanged(moved: list, shared: list) -> None:
    """With TENANT_HOME unset every path is exactly today's."""
    got = probe_paths(None, [(m, a) for m, a, _ in moved + shared])
    bad = _check(
        got,
        moved + shared,
        lambda rel: REPO / ".env" if rel == ".env" else (REPO / "memory" / rel).resolve(),
    )
    assert not bad, "default instance paths changed:\n" + "\n".join(bad)


def assert_inside_home(tmp_path: Path, moved: list, shared: list) -> None:
    """With TENANT_HOME set, moved paths sit in the home and shared ones stay shared."""
    home = tmp_path / "t2"
    home.mkdir()
    got = probe_paths(home, [(m, a) for m, a, _ in moved + shared])
    bad = _check(got, moved, lambda rel: (home / rel).resolve())
    bad += _check(got, shared, lambda rel: (REPO / "memory" / rel).resolve())
    bad += [
        f"{m}:{a} (shared) is inside the home"
        for m, a, _ in shared
        if home.resolve() in [Path(got[f"{m}:{a}"]), *Path(got[f"{m}:{a}"]).parents]
    ]
    assert not bad, "tenant paths wrong:\n" + "\n".join(bad)
