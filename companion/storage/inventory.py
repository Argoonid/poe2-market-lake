from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from companion.domain.crafting.mechanics import MATERIAL_SPECS
from companion.paths import COMPANION_DB_PATH as DEFAULT_DB_PATH

RE_STACK_SIZE = re.compile(r"^Stack Size:\s*([\d,\u00a0\s]+)(?:/([\d,\u00a0\s]+))?", re.IGNORECASE)

INVENTORY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stash_inventory (
    item_name_lower TEXT PRIMARY KEY,
    item_name TEXT NOT NULL,
    material_key TEXT,
    qty INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_overrides (
    currency_key TEXT PRIMARY KEY,
    price_ex REAL NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# Построение обратного индекса: имя валюты (lower) -> material_key
_NAME_TO_MAT_KEY: dict[str, str] = {}
for _k, _spec in MATERIAL_SPECS.items():
    for _nm in _spec.names:
        _NAME_TO_MAT_KEY[_nm.lower()] = _k


def parse_stack_size(raw_text: str) -> tuple[int | None, int | None]:
    """Извлекает Stack Size: 16/20 из сырого буфера PoE 2 без модификации парсера экипировки."""
    for line in raw_text.splitlines():
        m = RE_STACK_SIZE.match(line.strip())
        if m:
            cur = int(re.sub(r"[^\d]", "", m.group(1)))
            mx = int(re.sub(r"[^\d]", "", m.group(2))) if m.group(2) else None
            return cur, mx
    return None, None


def resolve_material_key_by_name(item_name: str) -> str | None:
    return _NAME_TO_MAT_KEY.get(item_name.strip().lower())


class InventoryStore:
    """Хранит локальные остатки крафт-валюты (из Ctrl+C стеков или ручного ввода) и live-курсы Div/Chaos."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(INVENTORY_SCHEMA_SQL)

    def upsert_stock(
        self,
        item_name: str,
        qty: int,
        material_key: str | None = None,
    ) -> dict[str, Any]:
        clean_name = item_name.strip()
        low = clean_name.lower()
        m_key = material_key or resolve_material_key_by_name(clean_name)
        now = datetime.now(timezone.utc).isoformat()
        safe_qty = max(0, int(qty))

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO stash_inventory (item_name_lower, item_name, material_key, qty, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(item_name_lower) DO UPDATE SET
                    item_name = excluded.item_name,
                    material_key = COALESCE(excluded.material_key, stash_inventory.material_key),
                    qty = excluded.qty,
                    updated_at = excluded.updated_at
                """,
                (low, clean_name, m_key, safe_qty, now),
            )
        return {"item_name": clean_name, "material_key": m_key, "qty": safe_qty, "updated_at": now}

    def upsert_stock_by_key(self, material_key: str, qty: int) -> dict[str, Any]:
        spec = MATERIAL_SPECS.get(material_key)
        name = spec.names[0] if spec else material_key
        return self.upsert_stock(name, qty, material_key=material_key)

    def bulk_upsert_by_key(self, items: dict[str, int]) -> list[dict[str, Any]]:
        return [self.upsert_stock_by_key(k, v) for k, v in items.items()]

    def list_stock(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT item_name, material_key, qty, updated_at FROM stash_inventory ORDER BY qty DESC, item_name ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_stock_map(self) -> dict[str, int]:
        """Возвращает словарь {material_key_or_name_lower: qty}."""
        out: dict[str, int] = {}
        for row in self.list_stock():
            qty = int(row["qty"])
            out[row["item_name"].lower()] = qty
            if row.get("material_key"):
                out[str(row["material_key"])] = qty
        return out

    def set_rate_overrides(
        self,
        divine_ex: float | None = None,
        chaos_ex: float | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            for key, val in (("divine", divine_ex), ("chaos", chaos_ex)):
                if val is None:
                    continue
                if val <= 0:
                    conn.execute("DELETE FROM market_overrides WHERE currency_key = ?", (key,))
                else:
                    conn.execute(
                        """
                        INSERT INTO market_overrides (currency_key, price_ex, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(currency_key) DO UPDATE SET
                            price_ex = excluded.price_ex,
                            updated_at = excluded.updated_at
                        """,
                        (key, round(float(val), 4), now),
                    )
        return self.get_rate_overrides()

    def clear_rate_overrides(self) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute("DELETE FROM market_overrides")
        return {}

    def get_rate_overrides(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT currency_key, price_ex, updated_at FROM market_overrides"
            ).fetchall()
        return {
            r["currency_key"]: {"price_ex": float(r["price_ex"]), "updated_at": r["updated_at"]}
            for r in rows
        }