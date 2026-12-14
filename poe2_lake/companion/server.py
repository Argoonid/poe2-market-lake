from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from poe2_lake.companion.character_store import VALID_EQUIP_SLOTS, CharacterStore
from poe2_lake.companion.client_log_watcher import ClientLogWatcher, find_client_log
from poe2_lake.companion.clipboard_watcher import ClipboardWatcher
from poe2_lake.companion.local_store import LocalStore
from poe2_lake.companion.parser import ParsedItem, is_poe2_item_text, parse_item_text
from poe2_lake.companion.scorer import ItemScorer, suggest_equip_slot
from poe2_lake.config import get_settings

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ScanPayload(BaseModel):
    raw_text: str


class EquipSlotPayload(BaseModel):
    slot: str | None = None


class CharacterUpsertPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    class_name: str = Field(default="Shadow", min_length=1, max_length=48)
    archetype: str = Field(default="shadow_blade_of_night_assassin", min_length=1, max_length=80)
    level: int = Field(default=30, ge=1, le=100)
    campaign_stage: str = Field(default="act_3", min_length=1, max_length=32)
    activate: bool = True


class WebSocketHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


store = LocalStore()
char_store = CharacterStore()
scorer = ItemScorer(store)
hub = WebSocketHub()
_loop: asyncio.AbstractEventLoop | None = None
_client_log_path: str | None = None


def process_raw_item(raw_text: str) -> dict[str, Any]:
    parsed = parse_item_text(raw_text)
    active_char = char_store.get_active_character()
    scored = scorer.evaluate(parsed, active_char=active_char)
    return store.save_scan(scored)


def _handle_clipboard_item(raw_text: str) -> None:
    try:
        saved = process_raw_item(raw_text)
        cnt_tag = f" x{saved['scan_count']}" if saved.get("scan_count", 1) > 1 else ""
        print(
            f"[SCAN{cnt_tag}] {saved['verdict']:<12} | score={saved['score']:<5} | "
            f"{saved['name']} ({saved['item_class']}, ilvl={saved['item_level']})"
        )
        if _loop is not None and _loop.is_running():
            asyncio.run_coroutine_threadsafe(
                hub.broadcast({"type": "scan", "payload": saved}),
                _loop,
            )
    except Exception as exc:
        print(f"[SCAN ERROR] {exc}")


def _handle_log_event(ev: dict[str, Any]) -> None:
    try:
        updated = char_store.update_from_log(
            char_name=ev.get("char_name"),
            class_name=ev.get("class_name"),
            level=ev.get("level"),
            zone=ev.get("zone"),
            stage=ev.get("stage"),
        )
        print(
            f"[LOG] {updated['name']} ({updated['class_name']} lvl {updated['level']}, "
            f"{updated['campaign_stage']}) | zone={updated.get('last_zone') or '-'}"
        )
        if _loop is not None and _loop.is_running():
            asyncio.run_coroutine_threadsafe(
                hub.broadcast({"type": "character_updated", "payload": updated}),
                _loop,
            )
    except Exception as exc:
        print(f"[LOG ERROR] {exc}")


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _loop, _client_log_path
    _loop = asyncio.get_running_loop()

    clip_watcher = ClipboardWatcher(on_item_text=_handle_clipboard_item)
    clip_watcher.start()

    log_watcher: ClientLogWatcher | None = None
    found_log = find_client_log(get_settings().poe2_client_log)
    if found_log is not None:
        _client_log_path = str(found_log)
        print(f"[ClientLogWatcher] Подключён лог PoE 2: {found_log}")
        log_watcher = ClientLogWatcher(log_path=found_log, on_event=_handle_log_event)
        log_watcher.start()
    else:
        _client_log_path = None
        print("[ClientLogWatcher] Client.txt не найден автоматически — уровень/стадия управляются вручную (или задай POE2_CLIENT_LOG в .env).")

    try:
        yield
    finally:
        clip_watcher.stop()
        if log_watcher is not None:
            log_watcher.stop()


app = FastAPI(title="PoE 2 Companion Terminal", lifespan=lifespan)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/characters")
def get_characters() -> dict[str, Any]:
    return {
        "active": char_store.get_active_character(),
        "characters": char_store.list_characters(),
        "archetypes": scorer.list_archetypes(),
        "client_log_path": _client_log_path,
    }


@app.post("/api/characters")
async def upsert_character(payload: CharacterUpsertPayload) -> dict[str, Any]:
    saved = char_store.upsert_character(
        name=payload.name,
        class_name=payload.class_name,
        archetype=payload.archetype,
        level=payload.level,
        campaign_stage=payload.campaign_stage,
        activate=payload.activate,
    )
    await hub.broadcast({"type": "character_updated", "payload": saved})
    return saved


@app.post("/api/characters/{char_id}/activate")
async def activate_character(char_id: int) -> dict[str, Any]:
    updated = char_store.set_active_character(char_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await hub.broadcast({"type": "character_updated", "payload": updated})
    return updated


@app.post("/api/characters/{char_id}/equip-from-scan/{scan_id}")
async def equip_from_scan(
    char_id: int,
    scan_id: int,
    payload: EquipSlotPayload | None = None,
) -> dict[str, Any]:
    char = char_store.get_character(char_id)
    if char is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")

    scan = store.get_scan(scan_id)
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
    build_score = scorer.compute_item_build_score(parsed_item, char)

    summary = {
        "name": scan["name"],
        "rarity": scan["rarity"],
        "item_class": scan["item_class"],
        "item_level": scan.get("item_level"),
        "total_dps": parsed_item.total_dps,
        "phys_dps": parsed_item.phys_dps,
        "aps": parsed_item.attacks_per_second,
        "armour": parsed_item.armour,
        "evasion": parsed_item.evasion,
        "energy_shield": parsed_item.energy_shield,
        "spirit": parsed_item.spirit,
        "build_score": build_score,
    }
    updated = char_store.pin_equipped_slot(char_id, target_slot, summary)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await hub.broadcast({"type": "character_updated", "payload": updated})
    return updated


@app.delete("/api/characters/{char_id}/equip/{slot}")
async def unequip_slot(char_id: int, slot: str) -> dict[str, Any]:
    updated = char_store.unpin_equipped_slot(char_id, slot)
    if updated is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден.")
    await hub.broadcast({"type": "character_updated", "payload": updated})
    return updated


@app.get("/api/scans")
def get_scans(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    return {"items": store.list_scans(limit=limit)}


@app.post("/api/scans/evaluate")
async def evaluate_manual(payload: ScanPayload) -> dict[str, Any]:
    if not is_poe2_item_text(payload.raw_text):
        raise HTTPException(
            status_code=400,
            detail="Текст не похож на предмет PoE 2 (нужны строки Item Class:, Rarity: и разделители --------).",
        )
    saved = process_raw_item(payload.raw_text)
    await hub.broadcast({"type": "scan", "payload": saved})
    return saved


@app.delete("/api/scans")
async def clear_scans() -> dict[str, Any]:
    deleted = store.clear_scans()
    await hub.broadcast({"type": "clear"})
    return {"deleted": deleted}


@app.post("/api/sync-neon")
async def sync_neon() -> dict[str, Any]:
    try:
        stats = await asyncio.to_thread(store.sync_from_neon)
        scorer.reload_config()
        await hub.broadcast({"type": "market_synced", "payload": stats})
        return stats
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка синхронизации Neon: {exc}") from exc


@app.post("/api/reload-config")
def reload_config() -> dict[str, Any]:
    return scorer.reload_config()


@app.get("/api/market")
def get_market(
    group: str = Query(default="exchange", pattern="^(exchange|item)$"),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=150, ge=1, le=500),
) -> dict[str, Any]:
    return {
        "meta": store.get_market_meta(),
        "items": store.list_market(item_group=group, category=category, search=search, limit=limit),
    }


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(ws)