from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from companion.paths import COMPANION_DB_PATH as DEFAULT_DB_PATH

VALID_EQUIP_SLOTS: tuple[str, ...] = (
    "weapon_1",
    "weapon_2",
    "weapon_3",
    "weapon_4",
    "helmet",
    "body_armour",
    "gloves",
    "boots",
    "amulet",
    "ring_1",
    "ring_2",
    "belt",
    "life_flask",
    "mana_flask",
    "charm_1",
    "charm_2",
    "charm_3",
)

CHAR_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS characters (
    char_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    class_name TEXT NOT NULL DEFAULT 'Shadow',
    archetype TEXT NOT NULL DEFAULT 'shadow_blade_of_night_assassin',
    level INTEGER NOT NULL DEFAULT 30,
    campaign_stage TEXT NOT NULL DEFAULT 'act_3',
    last_zone TEXT,
    equipped_json TEXT NOT NULL DEFAULT '{}',
    res_offsets_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""

CLASS_DEFAULT_ARCHETYPE: dict[str, str] = {
    "shadow": "shadow_blade_of_night_assassin",
    "assassin": "shadow_blade_of_night_assassin",
    "infiltrator": "shadow_blade_of_night_assassin",
    "duelist": "duelist_master_at_arms_2h",
    "master at arms": "duelist_master_at_arms_2h",
    "knight": "duelist_master_at_arms_2h",
    "monk": "monk_chayula_quarterstaff",
    "acolyte of chayula": "monk_chayula_quarterstaff",
    "invoker": "monk_chayula_quarterstaff",
}


class CharacterStore:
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
            conn.executescript(CHAR_SCHEMA_SQL)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(characters)").fetchall()}
            if "res_offsets_json" not in cols:
                conn.execute("ALTER TABLE characters ADD COLUMN res_offsets_json TEXT NOT NULL DEFAULT '{}'")
            cnt = conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0]
            if cnt == 0:
                now_iso = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    """
                    INSERT INTO characters (
                        name, class_name, archetype, level, campaign_stage,
                        last_zone, equipped_json, is_active, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '{}', 1, ?)
                    """,
                    (
                        "Shadow Main",
                        "Shadow",
                        "shadow_blade_of_night_assassin",
                        30,
                        "act_3",
                        "Act 3 (Manual)",
                        now_iso,
                    ),
                )

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_active"] = bool(d["is_active"])
        equipped = json.loads(d.pop("equipped_json") or "{}")
        if "weapon" in equipped and "weapon_1" not in equipped:
            equipped["weapon_1"] = equipped.pop("weapon")
        d["equipped"] = equipped
        d["res_offsets"] = json.loads(d.pop("res_offsets_json", None) or "{}")
        return d

    def update_res_offsets(self, char_id: int, offsets: dict[str, int]) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        clean = {
            k: int(offsets.get(k) or 0)
            for k in ("fire_res", "cold_res", "lightning_res", "chaos_res")
        }
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE characters SET res_offsets_json = ?, updated_at = ? WHERE char_id = ?",
                (json.dumps(clean, ensure_ascii=False), now_iso, char_id),
            )
            if (cur.rowcount or 0) == 0:
                return None
        return self.get_character(char_id)

    def get_character(self, char_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list_characters(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM characters ORDER BY is_active DESC, updated_at DESC"
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_active_character(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE is_active = 1 LIMIT 1"
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM characters ORDER BY char_id ASC LIMIT 1"
                ).fetchone()
        return self._row_to_dict(row)

    def upsert_character(
        self,
        name: str,
        class_name: str,
        archetype: str,
        level: int,
        campaign_stage: str,
        activate: bool = True,
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_name = name.strip()
        with self._connect() as conn:
            if activate:
                conn.execute("UPDATE characters SET is_active = 0")
            conn.execute(
                """
                INSERT INTO characters (
                    name, class_name, archetype, level, campaign_stage, is_active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    class_name = excluded.class_name,
                    archetype = excluded.archetype,
                    level = excluded.level,
                    campaign_stage = excluded.campaign_stage,
                    is_active = CASE WHEN excluded.is_active = 1 THEN 1 ELSE characters.is_active END,
                    updated_at = excluded.updated_at
                """,
                (
                    clean_name,
                    class_name.strip(),
                    archetype.strip(),
                    max(1, min(100, int(level))),
                    campaign_stage.strip(),
                    1 if activate else 0,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM characters WHERE name = ?", (clean_name,)
            ).fetchone()
        return self._row_to_dict(row)

    def set_active_character(self, char_id: int) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT char_id FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
            if exists is None:
                return None
            conn.execute("UPDATE characters SET is_active = 0")
            conn.execute(
                "UPDATE characters SET is_active = 1, updated_at = ? WHERE char_id = ?",
                (now_iso, char_id),
            )
            row = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
        return self._row_to_dict(row)

    def update_from_log(
        self,
        char_name: str | None = None,
        class_name: str | None = None,
        level: int | None = None,
        zone: str | None = None,
        stage: str | None = None,
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if char_name:
                clean_name = char_name.strip()
                row = conn.execute(
                    "SELECT * FROM characters WHERE lower(name) = lower(?)",
                    (clean_name,),
                ).fetchone()
                if row is None:
                    # Если в базе только стартовая заглушка "Shadow Main" — переименовываем её в живого персонажа
                    placeholder = conn.execute(
                        "SELECT * FROM characters WHERE name = 'Shadow Main' LIMIT 1"
                    ).fetchone()
                    cls_val = class_name or "Shadow"
                    arch_val = CLASS_DEFAULT_ARCHETYPE.get(
                        cls_val.lower(), "shadow_blade_of_night_assassin"
                    )
                    lvl_val = level or 1
                    stg_val = stage or "act_3"
                    conn.execute("UPDATE characters SET is_active = 0")
                    if placeholder is not None:
                        conn.execute(
                            """
                            UPDATE characters
                            SET name = ?, class_name = ?, archetype = ?, level = ?,
                                campaign_stage = COALESCE(?, campaign_stage),
                                last_zone = COALESCE(?, last_zone),
                                is_active = 1, updated_at = ?
                            WHERE char_id = ?
                            """,
                            (
                                clean_name,
                                cls_val,
                                arch_val,
                                lvl_val,
                                stg_val,
                                zone,
                                now_iso,
                                placeholder["char_id"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO characters (
                                name, class_name, archetype, level, campaign_stage,
                                last_zone, is_active, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                            """,
                            (clean_name, cls_val, arch_val, lvl_val, stg_val, zone, now_iso),
                        )
                    row = conn.execute(
                        "SELECT * FROM characters WHERE name = ?", (clean_name,)
                    ).fetchone()
                    return self._row_to_dict(row)

                conn.execute("UPDATE characters SET is_active = 0")
                conn.execute(
                    """
                    UPDATE characters
                    SET class_name = COALESCE(?, class_name),
                        level = COALESCE(?, level),
                        campaign_stage = COALESCE(?, campaign_stage),
                        last_zone = COALESCE(?, last_zone),
                        is_active = 1,
                        updated_at = ?
                    WHERE char_id = ?
                    """,
                    (class_name, level, stage, zone, now_iso, row["char_id"]),
                )
                updated = conn.execute(
                    "SELECT * FROM characters WHERE char_id = ?", (row["char_id"],)
                ).fetchone()
                return self._row_to_dict(updated)

            # Обновление только зоны/стадии для текущего активного персонажа
            active = conn.execute(
                "SELECT * FROM characters WHERE is_active = 1 LIMIT 1"
            ).fetchone()
            if active is None:
                return self.get_active_character()

            conn.execute(
                """
                UPDATE characters
                SET last_zone = COALESCE(?, last_zone),
                    campaign_stage = COALESCE(?, campaign_stage),
                    updated_at = ?
                WHERE char_id = ?
                """,
                (zone, stage, now_iso, active["char_id"]),
            )
            updated = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (active["char_id"],)
            ).fetchone()
            return self._row_to_dict(updated)

    def pin_equipped_slot(
        self,
        char_id: int,
        slot: str,
        item_summary: dict[str, Any],
    ) -> dict[str, Any] | None:
        if slot not in VALID_EQUIP_SLOTS:
            raise ValueError(f"Неизвестный слот экипировки: {slot}")
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
            if row is None:
                return None
            equipped = json.loads(row["equipped_json"] or "{}")
            if slot == "weapon_1" and "weapon" in equipped:
                equipped.pop("weapon", None)
            equipped[slot] = item_summary
            conn.execute(
                "UPDATE characters SET equipped_json = ?, updated_at = ? WHERE char_id = ?",
                (json.dumps(equipped, ensure_ascii=False), now_iso, char_id),
            )
            updated = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
        return self._row_to_dict(updated)

    def unpin_equipped_slot(self, char_id: int, slot: str) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
            if row is None:
                return None
            equipped = json.loads(row["equipped_json"] or "{}")
            equipped.pop(slot, None)
            if slot == "weapon_1":
                equipped.pop("weapon", None)
            conn.execute(
                "UPDATE characters SET equipped_json = ?, updated_at = ? WHERE char_id = ?",
                (json.dumps(equipped, ensure_ascii=False), now_iso, char_id),
            )
            updated = conn.execute(
                "SELECT * FROM characters WHERE char_id = ?", (char_id,)
            ).fetchone()
        return self._row_to_dict(updated)