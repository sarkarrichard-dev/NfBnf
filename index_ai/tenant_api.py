"""This instance's own subscriber, read-only.

One process serves one subscriber, so no route here takes a tenant id. The dashboard
password middleware in server.py already covers every route under /api/tenant.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter

from index_ai import tenant

router = APIRouter(prefix="/api/tenant", tags=["tenant"])


@router.get("/status", include_in_schema=False)
async def tenant_status() -> dict[str, Any]:
    """This instance's own subscriber: id, pause flag, size limits, lots and plain notices. Read-only."""
    # status reads SQLite and two small files -- never on the event loop
    return await asyncio.to_thread(tenant.status)
