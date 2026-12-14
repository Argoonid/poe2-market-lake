from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import text

from poe2_lake.db import engine

ARCHIVE_ROOT = Path(__file__).resolve().parent.parent / "archives"

TABLE_CONFIGS: dict[str, dict[str, Any]] = {
    "exchange_ticks": {
        "query": """
            SELECT
                t.id,
                t.run_id,
                t.league_id,
                l.slug AS league_slug,
                t.item_uid,
                c.source,
                c.external_id,
                c.name,
                c.category,
                t.captured_at,
                t.primary_value,
                t.primary_currency,
                t.divine_value,
                t.volume_primary_value,
                t.max_volume_currency,
                t.max_volume_rate,
                t.est_gold_fee
            FROM exchange_ticks t
            JOIN catalog_items c ON c.item_uid = t.item_uid
            JOIN leagues l ON l.league_id = t.league_id
            WHERE t.captured_at < :cutoff
            ORDER BY t.captured_at, t.id
        """,
        "float_cols": ["primary_value", "divine_value", "volume_primary_value", "max_volume_rate"],
    },
    "item_market_ticks": {
        "query": """
            SELECT
                t.id,
                t.run_id,
                t.league_id,
                l.slug AS league_slug,
                t.item_uid,
                c.source,
                c.external_id,
                c.name,
                c.category,
                c.base_type,
                c.variant,
                c.corrupted,
                t.captured_at,
                t.primary_value,
                t.primary_currency,
                t.divine_value,
                t.listing_count,
                t.est_gold_fee
            FROM item_market_ticks t
            JOIN catalog_items c ON c.item_uid = t.item_uid
            JOIN leagues l ON l.league_id = t.league_id
            WHERE t.captured_at < :cutoff
            ORDER BY t.captured_at, t.id
        """,
        "float_cols": ["primary_value", "divine_value"],
    },
}


def _normalize_frame(df: pd.DataFrame, float_cols: list[str]) -> pd.DataFrame:
    df = df.copy()
    df["captured_at"] = pd.to_datetime(df["captured_at"], utc=True)
    for col in float_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    return df


def _merge_and_write_partition(target_path: Path, part_df: pd.DataFrame) -> tuple[int, set[int]]:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists():
        existing_df = pd.read_parquet(target_path)
        combined = pd.concat([existing_df, part_df], ignore_index=True)
    else:
        combined = part_df

    combined = (
        combined.drop_duplicates(subset=["id"], keep="last")
        .sort_values(["captured_at", "id"])
        .reset_index(drop=True)
    )

    tmp_path = target_path.with_suffix(".parquet.tmp")
    combined.to_parquet(
        tmp_path,
        engine="pyarrow",
        compression="zstd",
        compression_level=9,
        index=False,
    )
    os.replace(tmp_path, target_path)

    verified_ids = set(pd.read_parquet(target_path, columns=["id"])["id"].astype(int).tolist())
    return len(combined), verified_ids


def _delete_ids(table_name: str, ids: list[int], batch_size: int = 5000) -> int:
    deleted = 0
    with engine.begin() as conn:
        for i in range(0, len(ids), batch_size):
            chunk = ids[i : i + batch_size]
            res = conn.execute(
                text(f"DELETE FROM {table_name} WHERE id = ANY(:ids)"),
                {"ids": chunk},
            )
            deleted += res.rowcount or 0
    return deleted


def archive_table(
    table_name: str,
    cutoff: datetime,
    prune: bool,
    dry_run: bool,
) -> None:
    cfg = TABLE_CONFIGS[table_name]
    with engine.connect() as conn:
        df = pd.read_sql(text(cfg["query"]), conn, params={"cutoff": cutoff})

    if df.empty:
        print(f"[{table_name}] Нет строк старше {cutoff.isoformat()} — пропуск.")
        return

    df = _normalize_frame(df, cfg["float_cols"])
    df["_date_str"] = df["captured_at"].dt.strftime("%Y-%m-%d")

    print(f"[{table_name}] Найдено строк к архивации: {len(df)} (партиций: {df[['league_slug', '_date_str']].drop_duplicates().shape[0]})")

    if dry_run:
        return

    ids_to_prune: list[int] = []

    for (league_slug, date_str), group_df in df.groupby(["league_slug", "_date_str"], sort=True):
        clean_part = group_df.drop(columns=["_date_str"])
        expected_ids = set(clean_part["id"].astype(int).tolist())
        part_path = ARCHIVE_ROOT / str(league_slug) / table_name / f"date={date_str}.parquet"

        total_rows, verified_ids = _merge_and_write_partition(part_path, clean_part)
        if not expected_ids.issubset(verified_ids):
            missing = len(expected_ids - verified_ids)
            raise RuntimeError(f"Верификация Parquet провалена для {part_path}: потеряно {missing} id")

        size_kb = part_path.stat().st_size / 1024
        print(f"  -> {part_path.relative_to(ARCHIVE_ROOT.parent)} | rows={total_rows} | {size_kb:.1f} KB")
        ids_to_prune.extend(expected_ids)

    if prune and ids_to_prune:
        deleted = _delete_ids(table_name, ids_to_prune)
        print(f"[{table_name}] Удалено из горячего Neon после верификации: {deleted} строк.")
    elif ids_to_prune:
        print(f"[{table_name}] Режим без --prune: строки оставлены в Neon.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Архивация старых тиков Neon в Zstandard Parquet.")
    parser.add_argument(
        "--retention-days",
        type=int,
        default=14,
        help="Сколько дней хранить в горячем Neon (0 = экспортировать всё по текущий момент для теста).",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Удалять выгруженные строки из Neon после успешной проверки Parquet.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Показать объём без записи и удаления.")
    args = parser.parse_args()

    if args.retention_days < 0:
        raise ValueError("--retention-days не может быть отрицательным.")
    if args.retention_days == 0 and args.prune:
        raise ValueError("Защита: нельзя совмещать --retention-days 0 и --prune (это очистит всю БД).")

    cutoff = datetime.now(timezone.utc) - timedelta(days=args.retention_days)
    print(f"Граница архивации (UTC): < {cutoff.strftime('%Y-%m-%d %H:%M:%S')} | prune={args.prune}")

    for table_name in TABLE_CONFIGS:
        archive_table(table_name, cutoff=cutoff, prune=args.prune, dry_run=args.dry_run)


if __name__ == "__main__":
    main()