"""This instance's own subscriber.

One process serves one subscriber, so no route here takes a tenant id. The dashboard
password middleware in server.py already covers every route under /api/tenant.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from index_ai import tenant

router = APIRouter(prefix="/api/tenant", tags=["tenant"])


@router.get("/status", include_in_schema=False)
async def tenant_status() -> dict[str, Any]:
    """This instance's own subscriber: id, pause flag, size limits, lots and plain notices. Read-only."""
    # status reads SQLite and two small files -- never on the event loop
    return await asyncio.to_thread(tenant.status)


@router.post("/pause", include_in_schema=False)
async def set_pause(request: Request) -> dict[str, Any]:
    """Pause or resume this subscriber's NEW automated trades. Absolute true/false, never a toggle.
    Open trades keep their stops; manual Close still works."""
    # read the raw body and check it by hand so junk gets a plain 400, never FastAPI's 422
    try:
        body = json.loads(await request.body())
    except ValueError:
        body = None
    value = body.get("paused") if isinstance(body, dict) else None
    if not isinstance(value, bool):
        raise HTTPException(400, "Send paused as true or false.")

    def _apply() -> dict[str, Any]:
        tenant.set_paused(value)
        return tenant.status()

    # the file write and the SQLite read stay off the event loop
    return await asyncio.to_thread(_apply)
