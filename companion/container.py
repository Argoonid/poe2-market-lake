from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket

from companion.domain.crafting.catalog import CraftCatalog
from companion.domain.crafting.costs import CostResolver
from companion.domain.crafting.guidebook import CraftGuidebook
from companion.domain.crafting.legality import infer_spent_material
from companion.domain.scorer import ItemScorer
from companion.domain.trade2 import Trade2Client, Trade2StatsCatalog
from companion.ingest.client_log import ClientLogWatcher, find_client_log
from companion.ingest.clipboard import ClipboardWatcher
from companion.ingest.item_parser import ParsedItem, parse_item_text
from companion.storage.characters import CharacterStore
from companion.storage.craft_projects import CraftProjectsStore, can_attach_scan_to_locked
from companion.storage.inventory import InventoryStore, parse_stack_size, resolve_material_key_by_name
from companion.storage.market_cache import LocalStore
from market_lake.config import get_settings

AUTO_SYNC_INTERVAL_SEC = 1800  # 30 минут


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
    """DI-контейнер компаньона: локальный кэш, запасы валюты, Project Lock и фоновый синк Neon."""

    def __init__(self) -> None:
        self.store = LocalStore()
        self.char_store = CharacterStore()
        self.inventory_store = InventoryStore()
        self.craft_catalog = CraftCatalog()
        self.cost_resolver = CostResolver(self.store, inventory=self.inventory_store)
        self.guidebook = CraftGuidebook(self.craft_catalog, self.cost_resolver)
        self.trade2_stats = Trade2StatsCatalog()
        self.trade2_client = Trade2Client(self.trade2_stats, self.cost_resolver)
        self.projects_store = CraftProjectsStore()
        self.scorer = ItemScorer(self.store, craft_planner=self.guidebook)
        self.hub = WebSocketHub()

        self.budget_ex: float = 30.0
        self.client_log_path: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clip_watcher: ClipboardWatcher | None = None
        self._log_watcher: ClientLogWatcher | None = None
        self._sync_task: asyncio.Task[None] | None = None

    def set_budget_ex(self, val: float) -> float:
        self.budget_ex = max(1.0, min(100000.0, float(val)))
        return self.budget_ex

    def process_raw_item(self, raw_text: str) -> dict[str, Any]:
        parsed = parse_item_text(raw_text)
        active_char = self.char_store.get_active_character()

        # 1. Тихий автозахват стеков крафт-валюты (Ctrl+C по стеку в сундуке)
        stack_qty, _ = parse_stack_size(raw_text)
        mat_key = resolve_material_key_by_name(parsed.name)
        if stack_qty is not None and (parsed.rarity == "Currency" or mat_key is not None):
            stock_entry = self.inventory_store.upsert_stock(parsed.name, stack_qty, material_key=mat_key)
            print(f"[STASH] Запас обновлён: {stock_entry['item_name']} = {stock_entry['qty']} шт.")
            self._emit({"type": "inventory_updated", "payload": stock_entry})

        scored = self.scorer.evaluate(parsed, active_char=active_char, budget_ex=self.budget_ex)
        saved = self.store.save_scan(scored)

        # 2. Автозахват шага в залоченный проект (Project Lock)
        locked = self.projects_store.get_locked_project()
        if locked is not None:
            ok, _ = can_attach_scan_to_locked(locked, saved)
            if ok:
                prev_parsed = (
                    ParsedItem.model_validate(locked["latest_step"]["parsed"])
                    if locked.get("latest_step")
                    else None
                )
                inferred_key, action_label = infer_spent_material(prev_parsed, parsed)
                cost_ex = 0.0
                cost_gold = 0
                if inferred_key:
                    m_info = self.cost_resolver.resolve_key(inferred_key)
                    cost_ex = float(m_info["price_ex"] or 0.0)
                    cost_gold = int(m_info.get("est_gold") or 0)
                updated = self.projects_store.add_step(
                    project_id=int(locked["project_id"]),
                    scan=saved,
                    action_label=action_label,
                    material_key=inferred_key,
                    cost_ex=cost_ex,
                    cost_gold=cost_gold,
                )
                if updated and updated.get("latest_step"):
                    st = updated["latest_step"]
                    print(
                        f"[LOCK-STEP #{st['step_num']}] Проект #{updated['project_id']}: "
                        f"{st['action_label']} ({st['cost_ex']} Ex)"
                    )
                    self._emit({"type": "projects_updated"})
                    self._emit(
                        {
                            "type": "craft_step_auto_logged",
                            "payload": {
                                "project_id": updated["project_id"],
                                "project_name": updated["name"],
                                "step_id": st["step_id"],
                                "step_num": st["step_num"],
                                "action_label": st["action_label"],
                                "cost_ex": st["cost_ex"],
                            },
                        }
                    )
        return saved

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

        self._sync_task = loop.create_task(self._periodic_neon_sync())

    def stop_watchers(self) -> None:
        if self._clip_watcher is not None:
            self._clip_watcher.stop()
            self._clip_watcher = None
        if self._log_watcher is not None:
            self._log_watcher.stop()
            self._log_watcher = None
        if self._sync_task is not None:
            self._sync_task.cancel()
            self._sync_task = None

    async def _periodic_neon_sync(self) -> None:
        while True:
            await asyncio.sleep(AUTO_SYNC_INTERVAL_SEC)
            try:
                stats = await asyncio.to_thread(self.store.sync_from_neon)
                print(
                    f"[AUTO-SYNC] Neon -> SQLite: {stats['exchange_synced']} exchange + {stats['items_synced']} items."
                )
                await self.hub.broadcast({"type": "market_synced", "payload": stats})
            except asyncio.CancelledError:
                break
            except Exception as exc:
                print(f"[AUTO-SYNC WARN] {exc}")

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

            # Если проект НЕ залочен — предлагаем полуавтоматическую привязку
            if self.projects_store.get_locked_project() is None:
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