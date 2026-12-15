from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket

from companion.domain.crafting.catalog import CraftCatalog
from companion.domain.crafting.costs import CostResolver
from companion.domain.crafting.guidebook import CraftGuidebook
from companion.domain.scorer import ItemScorer
from companion.ingest.client_log import ClientLogWatcher, find_client_log
from companion.ingest.clipboard import ClipboardWatcher
from companion.ingest.item_parser import parse_item_text
from companion.storage.characters import CharacterStore
from companion.storage.craft_projects import CraftProjectsStore
from companion.storage.market_cache import LocalStore
from market_lake.config import get_settings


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


class CompanionContainer:
    """Единый DI-контейнер локального компаньона (без глобальных синглтонов)."""

    def __init__(self) -> None:
        self.store = LocalStore()
        self.char_store = CharacterStore()
        self.craft_catalog = CraftCatalog()
        self.cost_resolver = CostResolver(self.store)
        self.guidebook = CraftGuidebook(self.craft_catalog, self.cost_resolver)
        self.projects_store = CraftProjectsStore()
        self.scorer = ItemScorer(self.store, craft_planner=self.guidebook)
        self.hub = WebSocketHub()

        self.budget_ex: float = 30.0
        self.client_log_path: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clip_watcher: ClipboardWatcher | None = None
        self._log_watcher: ClientLogWatcher | None = None

    def set_budget_ex(self, val: float) -> float:
        self.budget_ex = max(1.0, min(100000.0, float(val)))
        return self.budget_ex

    def process_raw_item(self, raw_text: str) -> dict[str, Any]:
        parsed = parse_item_text(raw_text)
        active_char = self.char_store.get_active_character()
        scored = self.scorer.evaluate(parsed, active_char=active_char, budget_ex=self.budget_ex)
        return self.store.save_scan(scored)

    def start_watchers(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._clip_watcher = ClipboardWatcher(on_item_text=self._handle_clipboard_item)
        self._clip_watcher.start()

        found_log = find_client_log(get_settings().poe2_client_log)
        if found_log is not None:
            self.client_log_path = str(found_log)
            print(f"[ClientLogWatcher] Подключён лог PoE 2: {found_log}")
            self._log_watcher = ClientLogWatcher(log_path=found_log, on_event=self._handle_log_event)
            self._log_watcher.start()
        else:
            self.client_log_path = None
            print("[ClientLogWatcher] Client.txt не найден автоматически — ручной режим.")

    def stop_watchers(self) -> None:
        if self._clip_watcher is not None:
            self._clip_watcher.stop()
            self._clip_watcher = None
        if self._log_watcher is not None:
            self._log_watcher.stop()
            self._log_watcher = None

    def _emit(self, message: dict[str, Any]) -> None:
        if self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self.hub.broadcast(message), self._loop)

    def _handle_clipboard_item(self, raw_text: str) -> None:
        try:
            saved = self.process_raw_item(raw_text)
            cnt_tag = f" x{saved['scan_count']}" if saved.get("scan_count", 1) > 1 else ""
            print(
                f"[SCAN{cnt_tag}] {saved['verdict']:<12} | score={saved['score']:<5} | "
                f"{saved['name']} ({saved['item_class']}, ilvl={saved['item_level']})"
            )
            self._emit({"type": "scan", "payload": saved})

            candidate = self.projects_store.find_matching_active_project(saved)
            if candidate is not None:
                self._emit(
                    {
                        "type": "craft_step_candidate",
                        "payload": {
                            "project_id": candidate["project_id"],
                            "project_name": candidate["name"],
                            "next_step_num": candidate["steps_count"] + 1,
                            "scan": saved,
                        },
                    }
                )
        except Exception as exc:
            print(f"[SCAN ERROR] {exc}")

    def _handle_log_event(self, ev: dict[str, Any]) -> None:
        try:
            updated = self.char_store.update_from_log(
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
            self._emit({"type": "character_updated", "payload": updated})
        except Exception as exc:
            print(f"[LOG ERROR] {exc}")