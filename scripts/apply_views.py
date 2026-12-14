from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from poe2_lake.db import engine

VIEWS_SQL_PATH = Path(__file__).resolve().parent.parent / "poe2_lake" / "sql" / "views.sql"


def main() -> None:
    sql_script = VIEWS_SQL_PATH.read_text(encoding="utf-8")
    with engine.begin() as conn:
        conn.exec_driver_sql(sql_script)
        views = conn.execute(
            text(
                "SELECT table_name FROM information_schema.views "
                "WHERE table_schema = 'public' ORDER BY table_name"
            )
        ).scalars().all()

        print(f"Применены SQL-витрины ({len(views)}):")
        for view_name in views:
            row_count = conn.execute(text(f'SELECT COUNT(*) FROM "{view_name}"')).scalar_one()
            print(f"  - {view_name:<28} rows={row_count}")


if __name__ == "__main__":
    main()