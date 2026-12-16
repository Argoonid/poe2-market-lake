from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from companion.domain.crafting.catalog import normalize_item_class
from companion.domain.crafting.mechanics import normalize_strategy
from companion.paths import COMPANION_DB_PATH as DEFAULT_DB_PATH

PROJECTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS craft_projects (
    project_id INTEGER PRIMARY KEY AUTOINCREMENT,
    char_id INTEGER,
    name TEXT NOT NULL,
    base_type TEXT,
    item_class TEXT NOT NULL,
    item_level INTEGER NOT NULL DEFAULT 1,
    mode TEXT NOT NULL DEFAULT 'balanced_ev',
    playbook_key TEXT NOT NULL DEFAULT 'forgemark_sub64',
    budget_limit_ex REAL NOT NULL DEFAULT 30.0,
    base_cost_ex REAL NOT NULL DEFAULT 0.0,
    target_sell_ex REAL,
    residual_miss_ex REAL NOT NULL DEFAULT 0.0,
    target_groups_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    is_locked INTEGER NOT NULL DEFAULT 0,
    final_sale_ex REAL,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS craft_project_steps (
    step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES craft_projects(project_id) ON DELETE CASCADE,
    step_num INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    action_label TEXT NOT NULL,
    material_key TEXT,
    cost_ex REAL NOT NULL DEFAULT 0.0,
    cost_gold INTEGER NOT NULL DEFAULT 0,
    mod_diff_json TEXT NOT NULL DEFAULT '{}',
    parsed_json TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_craft_steps_proj ON craft_project_steps(project_id, step_num);
"""


def compute_mod_diff(
    prev_parsed: dict[str, Any] | None,
    new_parsed: dict[str, Any],
) -> dict[str, list[str]]:
    if not prev_parsed:
        return {"added": [], "removed": []}
    old_mods = [str(m.get("text") or "") for m in prev_parsed.get("mods", [])]
    new_mods = [str(m.get("text") or "") for m in new_parsed.get("mods", [])]
    old_set = set(old_mods)
    new_set = set(new_mods)
    return {
        "added": [m for m in new_mods if m not in old_set],
        "removed": [m for m in old_mods if m not in new_set],
    }


def can_attach_scan_to_locked(project: dict[str, Any], scan: dict[str, Any]) -> tuple[bool, str]:
    """
    Проверяет, относится ли обновлённый скан к залоченному проекту.
    Имя и редкость (Normal -> Magic -> Rare) могут свободно меняться при крафте;
    якорем служат item_class и item_level (+ отличие content_hash).
    """
    if str(scan.get("content_hash") or "") == str(project.get("latest_hash") or ""):
        return False, "Состояние предмета не изменилось."
    p_cls = normalize_item_class(str(project.get("item_class") or ""))
    s_cls = normalize_item_class(str(scan.get("item_class") or ""))
    if p_cls != s_cls:
        return False, f"Другой класс предмета ({scan.get('item_class')} != {project.get('item_class')})."
    p_ilvl = int(project.get("item_level") or 0)
    s_ilvl = int(scan.get("item_level") or 0)
    if p_ilvl > 0 and s_ilvl > 0 and p_ilvl != s_ilvl:
        return False, f"Другой ilvl ({s_ilvl} != {p_ilvl})."
    return True, "OK"


class CraftProjectsStore:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(PROJECTS_SCHEMA_SQL)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(craft_projects)").fetchall()}
            if "is_locked" not in cols:
                conn.execute("ALTER TABLE craft_projects ADD COLUMN is_locked INTEGER NOT NULL DEFAULT 0")

    def create_project(
        self,
        scan: dict[str, Any],
        char_id: int | None,
        mode: str = "balanced_ev",
        playbook_key: str = "forgemark_sub64",
        budget_limit_ex: float = 30.0,
        base_cost_ex: float = 0.0,
        target_sell_ex: float | None = None,
        residual_miss_ex: float = 0.0,
        target_groups: list[str] | None = None,
        notes: str | None = None,
        lock_on_create: bool = True,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        parsed = scan["parsed"]
        norm_mode = normalize_strategy(mode)
        with self._connect() as conn:
            if lock_on_create:
                conn.execute("UPDATE craft_projects SET is_locked = 0")
            cur = conn.execute(
                """
                INSERT INTO craft_projects (
                    char_id, name, base_type, item_class, item_level, mode, playbook_key,
                    budget_limit_ex, base_cost_ex, target_sell_ex, residual_miss_ex,
                    target_groups_json, status, is_locked, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    char_id,
                    scan["name"],
                    scan.get("base_type"),
                    scan["item_class"],
                    int(scan.get("item_level") or 1),
                    norm_mode,
                    playbook_key,
                    float(budget_limit_ex),
                    float(base_cost_ex),
                    float(target_sell_ex) if target_sell_ex is not None else None,
                    float(residual_miss_ex),
                    json.dumps(target_groups or [], ensure_ascii=False),
                    1 if lock_on_create else 0,
                    notes,
                    now,
                    now,
                ),
            )
            project_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO craft_project_steps (
                    project_id, step_num, content_hash, action_label, material_key,
                    cost_ex, cost_gold, mod_diff_json, parsed_json, notes, created_at
                ) VALUES (?, 0, ?, 'Исходная база', NULL, 0.0, 0, '{}', ?, ?, ?)
                """,
                (
                    project_id,
                    scan["content_hash"],
                    json.dumps(parsed, ensure_ascii=False),
                    "Стартовое состояние предмета",
                    now,
                ),
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def set_project_lock(self, project_id: int, locked: bool) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT project_id FROM craft_projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                return None
            if locked:
                conn.execute("UPDATE craft_projects SET is_locked = 0")
                conn.execute(
                    "UPDATE craft_projects SET is_locked = 1, updated_at = ? WHERE project_id = ?",
                    (now, project_id),
                )
            else:
                conn.execute(
                    "UPDATE craft_projects SET is_locked = 0, updated_at = ? WHERE project_id = ?",
                    (now, project_id),
                )
        return self.get_project(project_id)

    def get_locked_project(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT project_id FROM craft_projects WHERE is_locked = 1 AND status = 'active' LIMIT 1"
            ).fetchone()
        return self.get_project(int(row["project_id"])) if row is not None else None

    def update_project_settings(
        self,
        project_id: int,
        mode: str | None = None,
        playbook_key: str | None = None,
        budget_limit_ex: float | None = None,
        base_cost_ex: float | None = None,
        target_sell_ex: float | None = None,
        residual_miss_ex: float | None = None,
        target_groups: list[str] | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        norm_mode = normalize_strategy(mode) if mode is not None else None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM craft_projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                return None

            conn.execute(
                """
                UPDATE craft_projects
                SET mode = COALESCE(?, mode),
                    playbook_key = COALESCE(?, playbook_key),
                    budget_limit_ex = COALESCE(?, budget_limit_ex),
                    base_cost_ex = COALESCE(?, base_cost_ex),
                    target_sell_ex = ?,
                    residual_miss_ex = COALESCE(?, residual_miss_ex),
                    target_groups_json = COALESCE(?, target_groups_json),
                    notes = COALESCE(?, notes),
                    updated_at = ?
                WHERE project_id = ?
                """,
                (
                    norm_mode,
                    playbook_key,
                    budget_limit_ex,
                    base_cost_ex,
                    target_sell_ex if target_sell_ex is not None else row["target_sell_ex"],
                    residual_miss_ex,
                    json.dumps(target_groups, ensure_ascii=False) if target_groups is not None else None,
                    notes,
                    now,
                    project_id,
                ),
            )
        return self.get_project(project_id)

    def add_step(
        self,
        project_id: int,
        scan: dict[str, Any],
        action_label: str,
        material_key: str | None,
        cost_ex: float,
        cost_gold: int,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        new_parsed = scan["parsed"]
        with self._connect() as conn:
            proj = conn.execute(
                "SELECT * FROM craft_projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if proj is None:
                return None

            last = conn.execute(
                "SELECT step_num, parsed_json FROM craft_project_steps "
                "WHERE project_id = ? ORDER BY step_num DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            next_num = int(last["step_num"]) + 1 if last is not None else 0
            prev_parsed = json.loads(last["parsed_json"]) if last is not None else None
            diff = compute_mod_diff(prev_parsed, new_parsed)

            conn.execute(
                """
                INSERT INTO craft_project_steps (
                    project_id, step_num, content_hash, action_label, material_key,
                    cost_ex, cost_gold, mod_diff_json, parsed_json, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    next_num,
                    scan["content_hash"],
                    action_label.strip() or f"Шаг {next_num}",
                    material_key,
                    float(cost_ex),
                    int(cost_gold),
                    json.dumps(diff, ensure_ascii=False),
                    json.dumps(new_parsed, ensure_ascii=False),
                    notes,
                    now,
                ),
            )
            conn.execute(
                "UPDATE craft_projects SET name = ?, base_type = COALESCE(?, base_type), updated_at = ? WHERE project_id = ?",
                (scan["name"], scan.get("base_type"), now, project_id),
            )
        return self.get_project(project_id)

    def delete_step(self, project_id: int, step_id: int) -> dict[str, Any] | None:
        """Удаляет ошибочный шаг (кроме Шага 0) и пересчитывает номера, дифф модов и текущее имя."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            target = conn.execute(
                "SELECT step_id, step_num FROM craft_project_steps WHERE project_id = ? AND step_id = ?",
                (project_id, step_id),
            ).fetchone()
            if target is None:
                return None
            if int(target["step_num"]) == 0:
                raise ValueError("Нельзя удалить исходный Шаг 0 — удали весь проект целиком.")

            conn.execute("DELETE FROM craft_project_steps WHERE step_id = ?", (step_id,))
            remaining = conn.execute(
                "SELECT step_id, parsed_json FROM craft_project_steps WHERE project_id = ? ORDER BY step_num ASC, step_id ASC",
                (project_id,),
            ).fetchall()

            prev_parsed: dict[str, Any] | None = None
            last_name = None
            for idx, r in enumerate(remaining):
                cur_parsed = json.loads(r["parsed_json"])
                diff = compute_mod_diff(prev_parsed, cur_parsed) if idx > 0 else {}
                conn.execute(
                    "UPDATE craft_project_steps SET step_num = ?, mod_diff_json = ? WHERE step_id = ?",
                    (idx, json.dumps(diff, ensure_ascii=False), r["step_id"]),
                )
                prev_parsed = cur_parsed
                last_name = cur_parsed.get("name")

            if last_name:
                conn.execute(
                    "UPDATE craft_projects SET name = ?, updated_at = ? WHERE project_id = ?",
                    (str(last_name), now, project_id),
                )
        return self.get_project(project_id)

    def close_project(
        self,
        project_id: int,
        status: str,
        final_sale_ex: float | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in {"sold", "equipped", "bricked", "active"}:
            raise ValueError(f"Недопустимый статус проекта: {status}")
        now = datetime.now(timezone.utc).isoformat()
        unlock = 0 if status != "active" else None
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT project_id FROM craft_projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if exists is None:
                return None
            conn.execute(
                """
                UPDATE craft_projects
                SET status = ?,
                    is_locked = COALESCE(?, is_locked),
                    final_sale_ex = ?,
                    notes = COALESCE(?, notes),
                    updated_at = ?
                WHERE project_id = ?
                """,
                (status, unlock, final_sale_ex, notes, now, project_id),
            )
        return self.get_project(project_id)

    def delete_project(self, project_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM craft_projects WHERE project_id = ?", (project_id,))
            return (cur.rowcount or 0) > 0

    def get_project(self, project_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM craft_projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if row is None:
                return None
            steps = conn.execute(
                "SELECT * FROM craft_project_steps WHERE project_id = ? ORDER BY step_num ASC",
                (project_id,),
            ).fetchall()
        return self._hydrate(row, steps)

    def list_projects(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM craft_projects WHERE status = ? ORDER BY is_locked DESC, updated_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM craft_projects ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, is_locked DESC, updated_at DESC"
                ).fetchall()

            out: list[dict[str, Any]] = []
            for row in rows:
                steps = conn.execute(
                    "SELECT * FROM craft_project_steps WHERE project_id = ? ORDER BY step_num ASC",
                    (row["project_id"],),
                ).fetchall()
                out.append(self._hydrate(row, steps))
        return out

    def find_matching_active_project(self, scan: dict[str, Any]) -> dict[str, Any] | None:
        for proj in self.list_projects(status="active"):
            ok, _ = can_attach_scan_to_locked(proj, scan)
            if ok:
                return proj
        return None

    @staticmethod
    def _hydrate(row: sqlite3.Row, step_rows: list[sqlite3.Row]) -> dict[str, Any]:
        d = dict(row)
        d["mode"] = normalize_strategy(d.get("mode"))
        d["is_locked"] = bool(d.get("is_locked"))
        d["target_groups"] = json.loads(d.pop("target_groups_json") or "[]")
        steps: list[dict[str, Any]] = []
        spent_steps_ex = 0.0
        total_gold = 0
        for s in step_rows:
            sd = dict(s)
            sd["mod_diff"] = json.loads(sd.pop("mod_diff_json") or "{}")
            sd["parsed"] = json.loads(sd.pop("parsed_json") or "{}")
            spent_steps_ex += float(sd["cost_ex"] or 0.0)
            total_gold += int(sd["cost_gold"] or 0)
            steps.append(sd)

        sunk_cost_ex = round(float(d["base_cost_ex"] or 0.0) + spent_steps_ex, 2)
        remaining_budget_ex = round(max(0.0, float(d["budget_limit_ex"] or 0.0) - sunk_cost_ex), 2)
        real_pnl_ex = (
            round(float(d["final_sale_ex"]) - sunk_cost_ex, 2)
            if d.get("final_sale_ex") is not None
            else None
        )
        real_roi_pct = (
            round((real_pnl_ex / sunk_cost_ex) * 100.0, 1)
            if real_pnl_ex is not None and sunk_cost_ex > 0
            else None
        )

        d["steps"] = steps
        d["steps_count"] = max(0, len(steps) - 1)
        d["latest_step"] = steps[-1] if steps else None
        d["latest_hash"] = steps[-1]["content_hash"] if steps else ""
        d["spent_steps_ex"] = round(spent_steps_ex, 2)
        d["sunk_cost_ex"] = sunk_cost_ex
        d["remaining_budget_ex"] = remaining_budget_ex
        d["total_gold"] = total_gold
        d["real_pnl_ex"] = real_pnl_ex
        d["real_roi_pct"] = real_roi_pct
        return d