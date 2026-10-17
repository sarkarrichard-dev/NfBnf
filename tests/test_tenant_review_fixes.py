from __future__ import annotations

import pytest

from index_ai import tenant


class _Unreadable:
    """A path whose stat call fails the way a permissions problem does."""

    def exists(self):
        raise PermissionError("denied")

    def read_text(self, **kw):
        raise PermissionError("denied")


def test_a_permission_error_on_the_pause_file_holds_new_entries(monkeypatch):
    monkeypatch.setattr(tenant, "PAUSE_PATH", _Unreadable())
    assert tenant.paused() is True  # fail closed for NEW entries; exits are never gated
    assert tenant.pause_state()["unreadable"] is True


def test_a_permission_error_on_the_limit_file_never_raises(monkeypatch):
    monkeypatch.setattr(tenant, "TENANT_FILE", _Unreadable())
    tenant.limits()  # documented as "never raises"


@pytest.mark.parametrize(
    "name",
    [
        "CRYPTO_LEVERAGE",
        "CRYPTO_MAX_DAILY_LOSS_USD",
        "CRYPTO_BTC_STRADDLE_SIZE_BTC",
        "CRYPTO_BTC_STRANGLE_SIZE_BTC",
        "COMMODITY_LOTS",
        "CRYPTO_MAX_CONCURRENT",
        "CRYPTO_MAX_OPEN_TOTAL",
    ],
)
def test_copy_strategy_never_copies_sizes_or_leverage(name):
    from scripts import tenant_admin

    assert tenant_admin._denied(name)
