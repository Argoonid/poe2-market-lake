from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from companion.api.deps import get_container
from companion.container import CompanionContainer
from companion.ingest.item_parser import is_poe2_item_text

router = APIRouter(prefix="/api/scans", tags=["scans"])


class ScanPayload(BaseModel):
    raw_text: str


@router.get("")
def get_scans(
    limit: int = Query(default=100, ge=1, le=500),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"items": c.store.list_scans(limit=limit)}


@router.post("/evaluate")
async def evaluate_manual(
    payload: ScanPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    if not is_poe2_item_text(payload.raw_text):
        raise HTTPException(
            status_code=400,
            detail="Текст не похож на предмет PoE 2 (нужны Item Class:, Rarity: и --------).",
        )
    saved = c.process_raw_item(payload.raw_text)
    await c.hub.broadcast({"type": "scan", "payload": saved})
    return saved


@router.delete("")
async def clear_scans(c: CompanionContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = c.store.clear_scans()
    await c.hub.broadcast({"type": "clear"})
    return {"deleted": deleted}