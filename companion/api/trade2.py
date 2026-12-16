from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from companion.api.deps import get_container
from companion.container import CompanionContainer
from companion.domain.trade2.query_builder import DEFAULT_TRADE_LEAGUE
from companion.ingest.item_parser import ParsedItem

router = APIRouter(prefix="/trade2", tags=["trade2"])


class Trade2PricecheckPayload(BaseModel):
    scan_id: int | None = None
    project_id: int | None = None
    preset_key: str = Field(default="core_85", pattern="^(core_85|broad_count|as_base)$")
    status_option: str = Field(default="securable", pattern="^(securable|available|online)$")
    league: str = Field(default=DEFAULT_TRADE_LEAGUE, min_length=2, max_length=80)
    allow_relax: bool = True
    force_refresh: bool = False


def _resolve_item_target(
    c: CompanionContainer,
    scan_id: int | None,
    project_id: int | None,
) -> tuple[ParsedItem, str | None]:
    if project_id is not None:
        proj = c.projects_store.get_project(project_id)
        if proj is None or not proj.get("latest_step"):
            raise HTTPException(status_code=404, detail="Проект не найден.")
        parsed = ParsedItem.model_validate(proj["latest_step"]["parsed"])
        return parsed, None
    if scan_id is not None:
        scan = c.store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="Скан не найден.")
        parsed = ParsedItem.model_validate(scan["parsed"])
        return parsed, scan.get("raw_text")
    raise HTTPException(status_code=400, detail="Передай scan_id или project_id.")


@router.get("/status")
def get_trade2_status(c: CompanionContainer = Depends(get_container)) -> dict[str, Any]:
    return {
        "league": DEFAULT_TRADE_LEAGUE,
        "catalog": c.trade2_stats.get_status(),
        "rate_limit": c.trade2_client.limiter.snapshot(),
    }


@router.post("/sync-stats")
def sync_trade2_stats(c: CompanionContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        return c.trade2_stats.sync_from_ggg()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Не удалось скачать /api/trade2/data/stats: {exc}") from exc


@router.get("/presets/scan/{scan_id}")
def get_scan_trade2_presets(
    scan_id: int,
    status_option: str = Query(default="securable", pattern="^(securable|available|online)$"),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    item, raw_text = _resolve_item_target(c, scan_id=scan_id, project_id=None)
    return c.trade2_client.build_presets_only(item, raw_text=raw_text, status_option=status_option)


@router.get("/presets/project/{project_id}")
def get_project_trade2_presets(
    project_id: int,
    status_option: str = Query(default="securable", pattern="^(securable|available|online)$"),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    item, raw_text = _resolve_item_target(c, scan_id=None, project_id=project_id)
    return c.trade2_client.build_presets_only(item, raw_text=raw_text, status_option=status_option)


@router.post("/pricecheck")
def run_trade2_pricecheck(
    payload: Trade2PricecheckPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    item, raw_text = _resolve_item_target(c, scan_id=payload.scan_id, project_id=payload.project_id)
    return c.trade2_client.pricecheck_item(
        item=item,
        raw_text=raw_text,
        preset_key=payload.preset_key,
        league=payload.league,
        status_option=payload.status_option,
        allow_relax=payload.allow_relax,
        force_refresh=payload.force_refresh,
    )