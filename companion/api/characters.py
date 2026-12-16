from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from companion.api.deps import get_container
from companion.container import CompanionContainer
from companion.domain.scorer import suggest_equip_slot
from companion.domain.stats import (
    compute_build_health,
    compute_calibration_offsets,
    extract_item_stats,
)
from companion.ingest.item_parser import ParsedItem
from companion.storage.characters import VALID_EQUIP_SLOTS

router = APIRouter(prefix="/api/characters", tags=["characters"])


class CharacterUpsertPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    class_name: str = Field(default="Shadow", min_length=1, max_length=48)
    archetype: str = Field(default="shadow_blade_of_night_assassin", min_length=1, max_length=80)
    level: int = Field(default=30, ge=1, le=100)
    campaign_stage: str = Field(default="act_3", min_length=1, max_length=32)
    activate: bool = True


class EquipSlotPayload(BaseModel):
    slot: str | None = None


class CalibrateResPayload(BaseModel):
    fire_res: int = Field(..., ge=-200, le=500)
    cold_res: int = Field(..., ge=-200, le=500)
    lightning_res: int = Field(..., ge=-200, le=500)
    chaos_res: int = Field(default=0, ge=-200, le=500)
    weapon_set: int = Field(default=1, ge=1, le=2)


@router.get("")
def get_characters(
    weapon_set: int = Query(default=1, ge=1, le=2),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    active = c.char_store.get_active_character()
    return {
        "active": active,
        "build_health": compute_build_health(active, weapon_set=weapon_set),
        "characters": c.char_store.list_characters(),
        "archetypes": c.scorer.list_archetypes(),
        "client_log_path": c.client_log_path,
    }


@router.post("")
async def upsert_character(
    payload: CharacterUpsertPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    saved = c.char_store.upsert_character(
        name=payload.name,
        class_name=payload.class_name,
        archetype=payload.archetype,
        level=payload.level,
        campaign_stage=payload.campaign_stage,
        activate=payload.activate,
    )
    await c.hub.broadcast({"type": "character_updated", "payload": saved})
    return saved


@router.post("/{char_id}/activate")
async def activate_character(
    char_id: int,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    updated = c.char_store.set_active_character(char_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await c.hub.broadcast({"type": "character_updated", "payload": updated})
    return updated


@router.post("/{char_id}/calibrate-res")
async def calibrate_character_res(
    char_id: int,
    payload: CalibrateResPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    char = c.char_store.get_character(char_id)
    if char is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    offsets = compute_calibration_offsets(
        char,
        in_game_fire=payload.fire_res,
        in_game_cold=payload.cold_res,
        in_game_lightning=payload.lightning_res,
        in_game_chaos=payload.chaos_res,
        weapon_set=payload.weapon_set,
    )
    updated = c.char_store.update_res_offsets(char_id, offsets)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await c.hub.broadcast({"type": "character_updated", "payload": updated})
    return {
        "character": updated,
        "build_health": compute_build_health(updated, weapon_set=payload.weapon_set),
    }


@router.delete("/{char_id}/calibrate-res")
async def reset_character_res_calibration(
    char_id: int,
    weapon_set: int = Query(default=1, ge=1, le=2),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    updated = c.char_store.update_res_offsets(char_id, {})
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await c.hub.broadcast({"type": "character_updated", "payload": updated})
    return {
        "character": updated,
        "build_health": compute_build_health(updated, weapon_set=weapon_set),
    }


@router.post("/{char_id}/equip-from-scan/{scan_id}")
async def equip_from_scan(
    char_id: int,
    scan_id: int,
    payload: EquipSlotPayload | None = None,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    char = c.char_store.get_character(char_id)
    if char is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")

    scan = c.store.get_scan(scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Скан не найден.")

    parsed_dict = scan.get("parsed") or {}
    target_slot = (
        payload.slot
        if payload and payload.slot
        else suggest_equip_slot(scan["item_class"], char.get("equipped") or {})
    )
    if not target_slot or target_slot not in VALID_EQUIP_SLOTS:
        raise HTTPException(
            status_code=400,
            detail=f"Класс «{scan['item_class']}» нельзя закрепить в слот экипировки.",
        )

    parsed_item = ParsedItem.model_validate(parsed_dict)
    build_score = c.scorer.compute_item_build_score(parsed_item, char)
    item_stats = extract_item_stats(parsed_item)

    summary = {
        "content_hash": scan.get("content_hash"),
        "name": scan["name"],
        "base_type": scan.get("base_type"),
        "rarity": scan["rarity"],
        "item_class": scan["item_class"],
        "item_level": scan.get("item_level"),
        "icon_url": scan.get("icon_url"),
        "sockets": parsed_item.sockets,
        "sockets_filled": parsed_item.sockets_filled,
        "quality": parsed_item.quality,
        "total_dps": parsed_item.total_dps,
        "phys_dps": parsed_item.phys_dps,
        "aps": parsed_item.attacks_per_second,
        "build_score": build_score,
        "stats": item_stats,
    }
    updated = c.char_store.pin_equipped_slot(char_id, target_slot, summary)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await c.hub.broadcast({"type": "character_updated", "payload": updated})
    return updated


@router.delete("/{char_id}/equip/{slot}")
async def unequip_slot(
    char_id: int,
    slot: str,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    updated = c.char_store.unpin_equipped_slot(char_id, slot)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await c.hub.broadcast({"type": "character_updated", "payload": updated})
    return updated