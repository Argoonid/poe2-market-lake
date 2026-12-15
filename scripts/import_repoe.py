from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from companion.domain.crafting.catalog import ACTIVE_ITEM_CLASSES, CraftCatalog
from companion.paths import CATALOG_DB_PATH

DEFAULT_MIRRORS: tuple[str, ...] = (
    "https://repoe-fork.github.io/poe2",
    "https://raw.githubusercontent.com/repoe-fork/repoe/master/RePoE/data/poe2",
)


async def _fetch_first_ok(
    client: httpx.AsyncClient,
    mirrors: tuple[str, ...],
    filenames: tuple[str, ...],
) -> tuple[str, dict[str, Any]]:
    errors: list[str] = []
    for base in mirrors:
        base_clean = base.rstrip("/")
        for fname in filenames:
            url = f"{base_clean}/{fname}"
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and data:
                        return url, data
                    errors.append(f"{url} -> empty/non-dict JSON")
                else:
                    errors.append(f"{url} -> HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"{url} -> {type(exc).__name__}: {exc}")
    raise RuntimeError("Не удалось загрузить RePoE PoE 2:\n  - " + "\n  - ".join(errors))


def _load_local(source_dir: Path, filenames: tuple[str, ...]) -> tuple[str, dict[str, Any]]:
    for fname in filenames:
        p = source_dir / fname
        if p.is_file():
            return str(p), json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"В папке {source_dir} не найдено ни одного из файлов: {filenames}")


def _persist_catalog(
    db_path: Path,
    base_items: dict[str, Any],
    mods: dict[str, Any],
    source_url: str,
) -> tuple[int, int, int, int]:
    CraftCatalog(db_path)  # гарантирует схему
    now_iso = datetime.now(timezone.utc).isoformat()

    base_rows: list[tuple[Any, ...]] = []
    active_bases = 0
    for base_id, entry in base_items.items():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        item_class = str(entry.get("item_class") or "").strip()
        if not name or not item_class:
            continue
        cls_low = item_class.lower()
        is_act = 1 if cls_low in ACTIVE_ITEM_CLASSES else 0
        if is_act:
            active_bases += 1
        base_rows.append(
            (
                str(base_id),
                name,
                name.lower(),
                item_class,
                cls_low,
                int(entry.get("drop_level") or 1),
                json.dumps(entry.get("tags") or [], ensure_ascii=False),
                json.dumps(entry.get("properties") or {}, ensure_ascii=False),
                is_act,
            )
        )

    mod_rows: list[tuple[Any, ...]] = []
    active_mods = 0
    for mod_id, entry in mods.items():
        if not isinstance(entry, dict):
            continue
        gen = str(entry.get("generation_type") or "").lower()
        domain = str(entry.get("domain") or "").lower()
        if gen not in {"prefix", "suffix"}:
            continue
        is_act = 1 if domain in {"item", "crafted", "desecrated"} else 0
        if is_act:
            active_mods += 1
        mod_rows.append(
            (
                str(mod_id),
                str(entry.get("name") or mod_id),
                str(entry.get("group") or mod_id),
                gen,
                domain,
                int(entry.get("required_level") or 1),
                json.dumps(entry.get("spawn_weights") or [], ensure_ascii=False),
                json.dumps(entry.get("stats") or [], ensure_ascii=False),
                is_act,
            )
        )

    with sqlite3.connect(db_path, timeout=20.0) as conn:
        conn.execute("DELETE FROM repoe_base_items")
        conn.execute("DELETE FROM repoe_mods")
        conn.executemany(
            """
            INSERT INTO repoe_base_items (
                base_id, name, name_lower, item_class, item_class_lower,
                drop_level, tags_json, properties_json, is_active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            base_rows,
        )
        conn.executemany(
            """
            INSERT INTO repoe_mods (
                mod_id, name, mod_group, generation_type, domain,
                required_level, spawn_weights_json, stats_json, is_active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            mod_rows,
        )
        conn.executemany(
            "INSERT OR REPLACE INTO catalog_meta (key, value) VALUES (?, ?)",
            [("imported_at", now_iso), ("source_url", source_url)],
        )

    return active_bases, len(base_rows), active_mods, len(mod_rows)


async def run_import(args: argparse.Namespace) -> None:
    if args.source_dir:
        src_dir = Path(args.source_dir)
        b_src, base_items = _load_local(src_dir, ("base_items.min.json", "base_items.json"))
        _, mods = _load_local(src_dir, ("mods.min.json", "mods.json"))
    else:
        mirrors = (args.base_url,) if args.base_url else DEFAULT_MIRRORS
        headers = {"User-Agent": "poe2-market-lake/0.2 (repoe-importer)"}
        async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(45.0, connect=15.0), follow_redirects=True) as client:
            print("Загружаю base_items из RePoE PoE 2...")
            b_src, base_items = await _fetch_first_ok(client, mirrors, ("base_items.min.json", "base_items.json"))
            print(f"  OK: {b_src} ({len(base_items)} записей)")
            print("Загружаю mods из RePoE PoE 2...")
            m_src, mods = await _fetch_first_ok(client, mirrors, ("mods.min.json", "mods.json"))
            print(f"  OK: {m_src} ({len(mods)} записей)")

    act_b, tot_b, act_m, tot_m = _persist_catalog(CATALOG_DB_PATH, base_items, mods, b_src)
    print(f"\nИмпорт RePoE завершён -> {CATALOG_DB_PATH.name}")
    print(f"  Базы: активных (экипировка) {act_b} / всего {tot_b}")
    print(f"  Моды (prefix/suffix): активных {act_m} / всего {tot_m}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Импорт дампа RePoE PoE 2 в локальный SQLite-каталог.")
    parser.add_argument("--base-url", type=str, default=None, help="Свой URL зеркала RePoE PoE 2.")
    parser.add_argument("--source-dir", type=str, default=None, help="Папка с локальными base_items.json и mods.json.")
    asyncio.run(run_import(parser.parse_args()))


if __name__ == "__main__":
    main()