from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text

from companion.paths import COMPANION_DB_PATH as DEFAULT_DB_PATH
from market_lake.config import get_settings
from market_lake.db import engine as neon_engine

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS market_cache (
    cache_key TEXT PRIMARY KEY,
    item_group TEXT NOT NULL,
    name TEXT NOT NULL,
    name_lower TEXT NOT NULL,
    category TEXT NOT NULL,
    base_type TEXT,
    variant TEXT,
    corrupted INTEGER NOT NULL DEFAULT 0,
    icon_url TEXT,
    price_ex REAL,
    price_div REAL,
    vol_div REAL,
    listing_count INTEGER,
    chg_24h_pct REAL,
    z_score_24h REAL,
    signal_tag TEXT,
    last_captured_at TEXT,
    synced_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_market_cache_name_lower ON market_cache(name_lower);
CREATE INDEX IF NOT EXISTS ix_market_cache_group_cat ON market_cache(item_group, category);

CREATE TABLE IF NOT EXISTS stash_scans (
    scan_id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash TEXT NOT NULL,
    scanned_at TEXT NOT NULL,
    item_class TEXT NOT NULL,
    rarity TEXT NOT NULL,
    name TEXT NOT NULL,
    base_type TEXT,
    item_level INTEGER,
    verdict TEXT NOT NULL,
    score REAL NOT NULL,
    est_price_ex REAL,
    est_price_div REAL,
    craft_flag TEXT,
    icon_url TEXT,
    summary TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    comparison_json TEXT NOT NULL DEFAULT '{}',
    craft_plan_json TEXT NOT NULL DEFAULT '{}',
    parsed_json TEXT NOT NULL,
    scan_count INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS ix_stash_scans_scanned_at ON stash_scans(scanned_at DESC);
"""


class LocalStore:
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
            conn.executescript(SCHEMA_SQL)

            m_cols = {r["name"] for r in conn.execute("PRAGMA table_info(market_cache)").fetchall()}
            if "icon_url" not in m_cols:
                conn.execute("ALTER TABLE market_cache ADD COLUMN icon_url TEXT")

            s_cols = {r["name"] for r in conn.execute("PRAGMA table_info(stash_scans)").fetchall()}
            if "scan_count" not in s_cols:
                conn.execute("ALTER TABLE stash_scans ADD COLUMN scan_count INTEGER NOT NULL DEFAULT 1")
            if "icon_url" not in s_cols:
                conn.execute("ALTER TABLE stash_scans ADD COLUMN icon_url TEXT")
            if "comparison_json" not in s_cols:
                conn.execute("ALTER TABLE stash_scans ADD COLUMN comparison_json TEXT NOT NULL DEFAULT '{}'")
            if "craft_plan_json" not in s_cols:
                conn.execute("ALTER TABLE stash_scans ADD COLUMN craft_plan_json TEXT NOT NULL DEFAULT '{}'")

            conn.execute(
                """
                UPDATE stash_scans
                SET scan_count = (
                    SELECT SUM(s2.scan_count) FROM stash_scans s2
                    WHERE s2.content_hash = stash_scans.content_hash
                )
                WHERE scan_id IN (
                    SELECT MAX(scan_id) FROM stash_scans GROUP BY content_hash HAVING COUNT(*) > 1
                )
                """
            )
            conn.execute(
                """
                DELETE FROM stash_scans
                WHERE scan_id NOT IN (
                    SELECT MAX(scan_id) FROM stash_scans GROUP BY content_hash
                )
                """
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_stash_scans_content_hash ON stash_scans(content_hash)"
            )

    def sync_from_neon(self, league_slug: str | None = None) -> dict[str, Any]:
        slug = league_slug or get_settings().default_league_slug
        now_iso = datetime.now(timezone.utc).isoformat()

        exchange_sql = text(
            """
            SELECT
                s.item_uid,
                s.name,
                s.category,
                c.icon_url,
                s.latest_price_ex AS price_ex,
                s.latest_price_div AS price_div,
                s.latest_vol_div AS vol_div,
                s.pct_vs_avg_24h AS chg_24h_pct,
                s.z_score_24h,
                s.signal_tag,
                s.last_captured_at
            FROM v_market_signals_24h s
            JOIN catalog_items c ON c.item_uid = s.item_uid
            WHERE s.league_slug = :slug
            """
        )

        items_sql = text(
            """
            WITH latest_fx AS (
                SELECT exalted_per_divine
                FROM v_exchange_enriched
                WHERE league_slug = :slug
                  AND exalted_per_divine IS NOT NULL
                ORDER BY captured_at DESC
                LIMIT 1
            ),
            latest_items AS (
                SELECT DISTINCT ON (t.item_uid)
                    t.item_uid,
                    c.name,
                    c.category,
                    c.base_type,
                    c.variant,
                    c.corrupted,
                    c.icon_url,
                    t.captured_at,
                    t.primary_value,
                    t.primary_currency,
                    t.divine_value,
                    t.listing_count
                FROM item_market_ticks t
                JOIN catalog_items c ON c.item_uid = t.item_uid
                JOIN leagues l ON l.league_id = t.league_id
                WHERE l.slug = :slug
                ORDER BY t.item_uid, t.captured_at DESC
            )
            SELECT
                i.item_uid,
                i.name,
                i.category,
                i.base_type,
                i.variant,
                i.corrupted,
                i.icon_url,
                i.captured_at AS last_captured_at,
                CASE
                    WHEN i.primary_currency = 'divine' THEN i.primary_value
                    ELSE COALESCE(i.divine_value, i.primary_value / NULLIF(fx.exalted_per_divine, 0))
                END AS price_div,
                CASE
                    WHEN i.primary_currency = 'exalted' THEN i.primary_value
                    ELSE i.primary_value * fx.exalted_per_divine
                END AS price_ex,
                i.listing_count
            FROM latest_items i
            LEFT JOIN latest_fx fx ON TRUE
            """
        )

        with neon_engine.connect() as pg_conn:
            ex_rows = pg_conn.execute(exchange_sql, {"slug": slug}).mappings().all()
            item_rows = pg_conn.execute(items_sql, {"slug": slug}).mappings().all()

        batch: list[tuple[Any, ...]] = []
        for r in ex_rows:
            batch.append(
                (
                    f"exchange:{r['item_uid']}",
                    "exchange",
                    r["name"],
                    r["name"].lower(),
                    r["category"],
                    None,
                    None,
                    0,
                    r["icon_url"],
                    float(r["price_ex"]) if r["price_ex"] is not None else None,
                    float(r["price_div"]) if r["price_div"] is not None else None,
                    float(r["vol_div"]) if r["vol_div"] is not None else None,
                    None,
                    float(r["chg_24h_pct"]) if r["chg_24h_pct"] is not None else None,
                    float(r["z_score_24h"]) if r["z_score_24h"] is not None else None,
                    r["signal_tag"],
                    r["last_captured_at"].isoformat() if r["last_captured_at"] else None,
                    now_iso,
                )
            )

        for r in item_rows:
            batch.append(
                (
                    f"item:{r['item_uid']}",
                    "item",
                    r["name"],
                    r["name"].lower(),
                    r["category"],
                    r["base_type"],
                    r["variant"],
                    1 if r["corrupted"] else 0,
                    r["icon_url"],
                    float(r["price_ex"]) if r["price_ex"] is not None else None,
                    float(r["price_div"]) if r["price_div"] is not None else None,
                    None,
                    int(r["listing_count"]) if r["listing_count"] is not None else None,
                    None,
                    None,
                    "UNIQUE_ITEM",
                    r["last_captured_at"].isoformat() if r["last_captured_at"] else None,
                    now_iso,
                )
            )

        with self._connect() as conn:
            conn.execute("DELETE FROM market_cache")
            conn.executemany(
                """
                INSERT INTO market_cache (
                    cache_key, item_group, name, name_lower, category, base_type, variant,
                    corrupted, icon_url, price_ex, price_div, vol_div, listing_count,
                    chg_24h_pct, z_score_24h, signal_tag, last_captured_at, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )

        return {
            "league_slug": slug,
            "exchange_synced": len(ex_rows),
            "items_synced": len(item_rows),
            "synced_at": now_iso,
        }

    def lookup_market_exact(
        self,
        name: str,
        corrupted: bool = False,
        base_type: str | None = None,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM market_cache WHERE name_lower = ?",
                (name.strip().lower(),),
            ).fetchall()

        if not rows:
            return None
        dicts = [dict(r) for r in rows]
        if len(dicts) == 1:
            return dicts[0]

        def _rank(row: dict[str, Any]) -> tuple[int, int, float]:
            corr_match = 1 if bool(row["corrupted"]) == corrupted else 0
            base_match = 1 if (base_type and row.get("base_type") == base_type) else 0
            liq = float(row.get("vol_div") or row.get("listing_count") or 0)
            return (corr_match, base_match, liq)

        dicts.sort(key=_rank, reverse=True)
        return dicts[0]

    def list_market(
        self,
        item_group: str = "exchange",
        category: str | None = None,
        search: str | None = None,
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        clauses = ["item_group = ?"]
        params: list[Any] = [item_group]
        if category and category != "ALL":
            clauses.append("category = ?")
            params.append(category)
        if search:
            clauses.append("(name_lower LIKE ? OR lower(COALESCE(base_type, '')) LIKE ?)")
            like = f"%{search.strip().lower()}%"
            params.extend([like, like])

        order_col = "COALESCE(vol_div, 0) DESC" if item_group == "exchange" else "COALESCE(price_ex, 0) DESC"
        sql = f"SELECT * FROM market_cache WHERE {' AND '.join(clauses)} ORDER BY {order_col} LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_market_meta(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN item_group = 'exchange' THEN 1 ELSE 0 END) AS exchange_cnt,
                    SUM(CASE WHEN item_group = 'item' THEN 1 ELSE 0 END) AS item_cnt,
                    MAX(synced_at) AS synced_at
                FROM market_cache
                """
            ).fetchone()
            cats = conn.execute(
                "SELECT item_group, category, COUNT(*) AS cnt FROM market_cache GROUP BY item_group, category ORDER BY category"
            ).fetchall()
        return {
            "total": int(row["total"] or 0),
            "exchange_cnt": int(row["exchange_cnt"] or 0),
            "item_cnt": int(row["item_cnt"] or 0),
            "synced_at": row["synced_at"],
            "categories": [dict(c) for c in cats],
        }

    def save_scan(self, result: dict[str, Any]) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        comp_json = json.dumps(result.get("comparison") or {}, ensure_ascii=False)
        craft_json = json.dumps(result.get("craft_plan") or {}, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO stash_scans (
                    content_hash, scanned_at, item_class, rarity, name, base_type,
                    item_level, verdict, score, est_price_ex, est_price_div,
                    craft_flag, icon_url, summary, reasons_json, comparison_json, craft_plan_json, parsed_json, scan_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(content_hash) DO UPDATE SET
                    scanned_at = excluded.scanned_at,
                    verdict = excluded.verdict,
                    score = excluded.score,
                    est_price_ex = excluded.est_price_ex,
                    est_price_div = excluded.est_price_div,
                    craft_flag = excluded.craft_flag,
                    icon_url = excluded.icon_url,
                    summary = excluded.summary,
                    reasons_json = excluded.reasons_json,
                    comparison_json = excluded.comparison_json,
                    craft_plan_json = excluded.craft_plan_json,
                    parsed_json = excluded.parsed_json,
                    scan_count = stash_scans.scan_count + 1
                """,
                (
                    result["content_hash"],
                    now_iso,
                    result["item_class"],
                    result["rarity"],
                    result["name"],
                    result.get("base_type"),
                    result.get("item_level"),
                    result["verdict"],
                    float(result["score"]),
                    result.get("est_price_ex"),
                    result.get("est_price_div"),
                    result.get("craft_flag"),
                    result.get("icon_url"),
                    result["summary"],
                    json.dumps(result["reasons"], ensure_ascii=False),
                    comp_json,
                    craft_json,
                    json.dumps(result["parsed"], ensure_ascii=False),
                ),
            )
            row = conn.execute(
                "SELECT scan_id, scan_count FROM stash_scans WHERE content_hash = ?",
                (result["content_hash"],),
            ).fetchone()

        return {
            **result,
            "scan_id": int(row["scan_id"]),
            "scan_count": int(row["scan_count"]),
            "scanned_at": now_iso,
        }

    @staticmethod
    def _unpack_scan(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["reasons"] = json.loads(d.pop("reasons_json"))
        comp_raw = d.pop("comparison_json", "{}") or "{}"
        comp = json.loads(comp_raw)
        d["comparison"] = comp if comp else None
        craft_raw = d.pop("craft_plan_json", "{}") or "{}"
        craft = json.loads(craft_raw)
        d["craft_plan"] = craft if craft else None
        d["parsed"] = json.loads(d.pop("parsed_json"))
        return d

    def list_scans(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM stash_scans ORDER BY scanned_at DESC, scan_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._unpack_scan(r) for r in rows]

    def get_scan(self, scan_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM stash_scans WHERE scan_id = ?", (scan_id,)
            ).fetchone()
        return self._unpack_scan(row) if row is not None else None

    def clear_scans(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM stash_scans")
            return cur.rowcount or 0