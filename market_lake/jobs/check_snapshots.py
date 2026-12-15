from __future__ import annotations

import pandas as pd

from market_lake.db import engine


def main() -> None:
    print("=== Последние 15 запусков сборщика (snapshot_runs) ===")
    runs = pd.read_sql("SELECT * FROM snapshot_runs ORDER BY 1 DESC LIMIT 15", engine)
    if runs.empty:
        print("  (таблица snapshot_runs пуста)")
    else:
        print(runs.to_string(index=False))

    print("\n=== Почасовая запись тиков в Neon (последние 24 часа) ===")
    hourly = pd.read_sql(
        """
        SELECT
            date_trunc('hour', captured_at) AS hour_utc,
            COUNT(*) AS exchange_ticks
        FROM exchange_ticks
        WHERE captured_at >= NOW() - INTERVAL '48 hours'
        GROUP BY 1
        ORDER BY 1 DESC
        LIMIT 24
        """,
        engine,
    )
    if hourly.empty:
        print("  (за последние 48 часов тиков нет)")
    else:
        print(hourly.to_string(index=False))

    print("\n=== Состояние ETag-кэша (collector_state) ===")
    state = pd.read_sql("SELECT * FROM collector_state ORDER BY 1 LIMIT 25", engine)
    if state.empty:
        print("  (таблица collector_state пуста)")
    else:
        print(state.to_string(index=False))


if __name__ == "__main__":
    main()