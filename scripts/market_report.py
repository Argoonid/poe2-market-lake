from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import pandas as pd
from sqlalchemy import text

from poe2_lake.config import get_settings
from poe2_lake.db import engine

ARCHIVE_ROOT = Path(__file__).resolve().parent.parent / "archives"


def _print_table(title: str, df: pd.DataFrame) -> None:
    print(f"\n=== {title} ===")
    if df.empty:
        print("  (пока нет данных под фильтр)")
        return
    print(df.to_string(index=False))


def _check_local_parquet_with_duckdb() -> None:
    parquet_files = list(ARCHIVE_ROOT.rglob("*.parquet"))
    if not parquet_files:
        return
    glob_pattern = (ARCHIVE_ROOT / "**" / "*.parquet").as_posix()
    con = duckdb.connect(database=":memory:")
    try:
        summary = con.execute(
            f"""
            SELECT
                COUNT(*) AS archived_rows,
                COUNT(DISTINCT name) AS unique_items,
                MIN(captured_at) AS min_ts,
                MAX(captured_at) AS max_ts
            FROM read_parquet('{glob_pattern}', union_by_name=true)
            """
        ).fetchdf()
        _print_table(f"Локальный Parquet-архив (DuckDB, файлов: {len(parquet_files)})", summary)
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Аналитический отчёт по рынку PoE 2 из Neon SQL-витрин.")
    parser.add_argument("--league-slug", type=str, default=None)
    parser.add_argument("--top", type=int, default=15, help="Сколько строк выводить в топах.")
    args = parser.parse_args()

    league_slug = args.league_slug or get_settings().default_league_slug

    with engine.connect() as conn:
        macro = pd.read_sql(
            text(
                """
                SELECT
                    COUNT(*) AS total_ticks,
                    COUNT(DISTINCT run_id) AS runs_recorded,
                    MIN(captured_at) AS first_tick_utc,
                    MAX(captured_at) AS last_tick_utc,
                    MAX(exalted_per_divine) FILTER (
                        WHERE captured_at = (
                            SELECT MAX(captured_at) FROM v_exchange_enriched WHERE league_slug = :slug
                        )
                    ) AS latest_ex_per_div
                FROM v_exchange_enriched
                WHERE league_slug = :slug
                """
            ),
            conn,
            params={"slug": league_slug},
        )

        top_liquid = pd.read_sql(
            text(
                """
                SELECT
                    name,
                    category,
                    latest_price_ex AS price_ex,
                    latest_price_div AS price_div,
                    latest_vol_div AS vol_div,
                    pct_vs_avg_24h AS chg_24h_pct,
                    samples_24h AS pts,
                    signal_tag
                FROM v_market_signals_24h
                WHERE league_slug = :slug
                ORDER BY latest_vol_div DESC NULLS LAST
                LIMIT :lim
                """
            ),
            conn,
            params={"slug": league_slug, "lim": args.top},
        )

        craft_focus = pd.read_sql(
            text(
                """
                SELECT
                    category,
                    name,
                    latest_price_ex AS price_ex,
                    latest_vol_div AS vol_div,
                    pct_vs_avg_24h AS chg_24h_pct,
                    signal_tag
                FROM v_market_signals_24h
                WHERE league_slug = :slug
                  AND category IN ('Forgemarks', 'Essences', 'Ritual', 'Abyss')
                ORDER BY latest_vol_div DESC NULLS LAST
                LIMIT :lim
                """
            ),
            conn,
            params={"slug": league_slug, "lim": args.top},
        )

        signals = pd.read_sql(
            text(
                """
                SELECT
                    signal_tag,
                    name,
                    category,
                    latest_price_ex AS price_ex,
                    avg_24h_ex,
                    pct_vs_avg_24h AS chg_24h_pct,
                    z_score_24h AS z_24h,
                    latest_vol_div AS vol_div,
                    vol_ratio_24h AS vol_x
                FROM v_market_signals_24h
                WHERE league_slug = :slug
                  AND signal_tag IN ('BUY_DIP', 'FAKE_PUMP', 'BREAKOUT_WITH_VOL')
                ORDER BY ABS(pct_vs_avg_24h) DESC NULLS LAST
                LIMIT :lim
                """
            ),
            conn,
            params={"slug": league_slug, "lim": args.top},
        )

    _print_table(f"Макро-сводка ({league_slug})", macro)
    _print_table(f"Топ-{args.top} по ликвидности (Currency Exchange)", top_liquid)
    _print_table("Фокус крафта: Forgemarks / Essences / Ritual / Abyss", craft_focus)
    _print_table("Активные торговые сигналы (24h)", signals)

    if signals.empty and not top_liquid.empty and int(top_liquid["pts"].max()) < 3:
        print(
            "\nПримечание: в базе меньше 3 часовых срезов (режим WARMING_UP). "
            "Через 3-6 часов работы крона GitHub Actions сигналы BUY_DIP / FAKE_PUMP активируются автоматически."
        )

    _check_local_parquet_with_duckdb()


if __name__ == "__main__":
    main()