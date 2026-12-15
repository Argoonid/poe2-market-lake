from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from companion.api.deps import get_container
from companion.container import CompanionContainer

router = APIRouter(prefix="/api", tags=["market"])


@router.get("/market")
def get_market(
    group: str = Query(default="exchange", pattern="^(exchange|item)$"),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=150, ge=1, le=500),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    return {
        "meta": c.store.get_market_meta(),
        "items": c.store.list_market(item_group=group, category=category, search=search, limit=limit),
    }


@router.post("/sync-neon")
async def sync_neon(c: CompanionContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        stats = await asyncio.to_thread(c.store.sync_from_neon)
        c.scorer.reload_config()
        await c.hub.broadcast({"type": "market_synced", "payload": stats})
        return stats
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка синхронизации Neon: {exc}") from exc


@router.post("/reload-config")
def reload_config(c: CompanionContainer = Depends(get_container)) -> dict[str, Any]:
    return c.scorer.reload_config()