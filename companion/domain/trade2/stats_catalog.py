from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from companion.paths import COMPANION_DB_PATH as DEFAULT_DB_PATH

TRADE2_STATS_URL = "https://www.pathofexile.com/api/trade2/data/stats"
DEFAULT_UA = "poe2-companion/0.2 (contact: github.com/Argoonid/poe2-market-lake; read-only)"
CACHE_TTL_HOURS = 48

STATS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS trade2_stats_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    entries_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""

# Резервные шаблоны на случай оффлайна / блокировки API до первой синхронизации
BUILTIN_STATS: dict[str, dict[str, str]] = {
    "pseudo": {
        "+# total to maximum life": "pseudo.pseudo_total_life",
        "+#% total elemental resistance": "pseudo.pseudo_total_elemental_resistance",
        "+#% total resistance": "pseudo.pseudo_total_resistance",
        "+#% total to chaos resistance": "pseudo.pseudo_total_chaos_resistance",
        "#% increased rarity of items found": "pseudo.pseudo_increased_rarity",
        "+# to all attributes": "pseudo.pseudo_total_all_attributes",
    },
    "explicit": {
        "+# to maximum life": "explicit.stat_3299347043",
        "#% increased rarity of items found": "explicit.stat_3917489142",
        "#% increased critical hit chance": "explicit.stat_2375316951",
        "#% increased movement speed": "explicit.stat_2250533757",
        "+#% to fire resistance": "explicit.stat_3372524247",
        "+#% to cold resistance": "explicit.stat_4220027924",
        "+#% to lightning resistance": "explicit.stat_1671376347",
        "+#% to chaos resistance": "explicit.stat_2923486259",
        "+#% to all elemental resistances": "explicit.stat_2901986750",
        "+# to spirit": "explicit.stat_3981240776",
        "#% increased attack speed": "explicit.stat_210067635",
        "#% increased cast speed": "explicit.stat_2891184298",
        "+# to level of all spell skills": "explicit.stat_124131830",
        "+# to level of all melee skills": "explicit.stat_9187492",
        "+# to level of all projectile skills": "explicit.stat_3196823591",
        "+# to level of all minion skills": "explicit.stat_2949706590",
    },
    "fractured": {
        "+# to maximum life": "fractured.stat_3299347043",
        "#% increased rarity of items found": "fractured.stat_3917489142",
        "#% increased critical hit chance": "fractured.stat_2375316951",
        "#% increased movement speed": "fractured.stat_2250533757",
        "+#% to fire resistance": "fractured.stat_3372524247",
        "+#% to cold resistance": "fractured.stat_4220027924",
        "+#% to lightning resistance": "fractured.stat_1671376347",
        "+#% to chaos resistance": "fractured.stat_2923486259",
        "+#% to all elemental resistances": "fractured.stat_2901986750",
        "+# to spirit": "fractured.stat_3981240776",
    },
}

RE_ROLL_RANGE = re.compile(r"\(\s*[-+]?\d+(?:\.\d+)?\s*[-–]\s*[-+]?\d+(?:\.\d+)?\s*\)")
RE_NUMBER = re.compile(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?")
RE_WS = re.compile(r"\s+")


def normalize_stat_template(text: str) -> tuple[str, list[float]]:
    """
    Превращает реальный мод PoE 2 в шаблон trade2 и извлекает числовые значения:
    '+92(80-99) to maximum Life' -> ('+# to maximum life', [92.0])
    '12(12-15)% increased Rarity of Items found' -> ('#% increased rarity of items found', [12.0])
    """
    cleaned = RE_ROLL_RANGE.sub("", text).strip()
    values: list[float] = []

    def _repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        try:
            values.append(abs(float(raw)))
        except ValueError:
            pass
        if raw.startswith("+"):
            return "+#"
        if raw.startswith("-"):
            return "-#"
        return "#"

    tpl = RE_NUMBER.sub(_repl, cleaned)
    tpl = RE_WS.sub(" ", tpl).strip().lower()
    return tpl, values


class Trade2StatsCatalog:
    """Кэширует словарь stat ID из /api/trade2/data/stats (TTL 48ч) и сопоставляет моды."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._index: dict[str, dict[str, str]] = {}
        self._source: str = "builtin_fallback"
        self._updated_at: str | None = None
        self._entries_count: int = 0
        self._load_from_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(STATS_SCHEMA_SQL)

    def _load_from_db(self) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, entries_count, updated_at FROM trade2_stats_cache WHERE cache_key = 'stats_v1'"
            ).fetchone()
        if row is not None:
            try:
                self._index = json.loads(row["payload_json"])
                self._entries_count = int(row["entries_count"] or 0)
                self._updated_at = str(row["updated_at"])
                self._source = "live_cache"
                return
            except Exception:
                pass
        self._index = {g: dict(m) for g, m in BUILTIN_STATS.items()}
        self._entries_count = sum(len(m) for m in self._index.values())
        self._source = "builtin_fallback"
        self._updated_at = None

    def is_stale(self) -> bool:
        if self._source != "live_cache" or not self._updated_at:
            return True
        try:
            dt = datetime.fromisoformat(self._updated_at)
            return datetime.now(timezone.utc) - dt > timedelta(hours=CACHE_TTL_HOURS)
        except ValueError:
            return True

    def get_status(self) -> dict[str, Any]:
        return {
            "source": self._source,
            "entries_count": self._entries_count,
            "updated_at": self._updated_at,
            "is_stale": self.is_stale(),
        }

    def sync_from_ggg(self, timeout_sec: float = 12.0) -> dict[str, Any]:
        """Анонимно скачивает публичный справочник /api/trade2/data/stats (1 GET раз в 48ч)."""
        headers = {
            "User-Agent": DEFAULT_UA,
            "Accept": "application/json",
        }
        with httpx.Client(timeout=timeout_sec, headers=headers, follow_redirects=True) as client:
            resp = client.get(TRADE2_STATS_URL)
            resp.raise_for_status()
            data = resp.json()

        parsed_index: dict[str, dict[str, str]] = {"pseudo": {}, "explicit": {}, "fractured": {}, "implicit": {}, "desecrated": {}}
        total = 0
        for group_block in data.get("result", []):
            g_id = str(group_block.get("id") or "").lower()
            if g_id not in parsed_index:
                parsed_index[g_id] = {}
            bucket = parsed_index[g_id]
            for entry in group_block.get("entries", []):
                stat_id = str(entry.get("id") or "")
                raw_text = str(entry.get("text") or "").strip().lower()
                if not stat_id or not raw_text:
                    continue
                norm_text = RE_WS.sub(" ", raw_text)
                if norm_text not in bucket:
                    bucket[norm_text] = stat_id
                    total += 1
                signless = norm_text.replace("+#", "#")
                if signless not in bucket:
                    bucket[signless] = stat_id

        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trade2_stats_cache (cache_key, payload_json, entries_count, updated_at)
                VALUES ('stats_v1', ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    entries_count = excluded.entries_count,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(parsed_index, ensure_ascii=False), total, now),
            )

        self._index = parsed_index
        self._entries_count = total
        self._updated_at = now
        self._source = "live_cache"
        return self.get_status()

    def ensure_fresh_if_needed(self) -> dict[str, Any]:
        if not self.is_stale():
            return self.get_status()
        try:
            return self.sync_from_ggg()
        except Exception:
            return self.get_status()

    def resolve_stat_id(
        self,
        template: str,
        preferred_groups: tuple[str, ...] = ("explicit", "pseudo"),
    ) -> str | None:
        key = RE_WS.sub(" ", template.strip().lower())
        alt = key.replace("+#", "#")
        alt_plus = key.replace("#", "+#", 1) if not key.startswith("+#") and key.startswith("#") else key

        for group in preferred_groups:
            bucket = self._index.get(group) or {}
            for cand in (key, alt, alt_plus):
                if cand in bucket:
                    return bucket[cand]
            # Резервный откат в встроенный словарь, если в кэше иное форматирование
            fallback_bucket = BUILTIN_STATS.get(group) or {}
            for cand in (key, alt, alt_plus):
                if cand in fallback_bucket:
                    return fallback_bucket[cand]
        return None