from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from poe2_lake.db import engine, get_session
from poe2_lake.models import Base, CraftRecipe, League, MetaProfile, PatchEvent

OPS_LOG_PATH = Path(__file__).resolve().parent.parent / "config" / "ops_log.yaml"


def _parse_utc(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _sync_ops_log(session: Session, payload: dict[str, Any]) -> None:
    league_cfg = payload["league"]
    league_stmt = (
        pg_insert(League)
        .values(
            slug=league_cfg["slug"],
            name=league_cfg["name"],
            poe_ninja_name=league_cfg["poe_ninja_name"],
            poe2scout_name=league_cfg.get("poe2scout_name"),
            started_at=_parse_utc(league_cfg.get("started_at")),
            is_active=True,
        )
        .on_conflict_do_update(
            index_elements=[League.slug],
            set_={
                "name": league_cfg["name"],
                "poe_ninja_name": league_cfg["poe_ninja_name"],
                "poe2scout_name": league_cfg.get("poe2scout_name"),
                "started_at": _parse_utc(league_cfg.get("started_at")),
                "is_active": True,
            },
        )
        .returning(League.league_id)
    )
    league_id = session.execute(league_stmt).scalar_one()

    for ev in payload.get("patch_events", []):
        stmt = (
            pg_insert(PatchEvent)
            .values(
                event_key=ev["event_key"],
                league_id=league_id,
                occurred_at=_parse_utc(ev["occurred_at"]),
                patch_version=str(ev["patch_version"]),
                title=ev["title"],
                affected_tags=ev.get("affected_tags", []),
                notes=ev.get("notes"),
            )
            .on_conflict_do_update(
                index_elements=[PatchEvent.event_key],
                set_={
                    "occurred_at": _parse_utc(ev["occurred_at"]),
                    "patch_version": str(ev["patch_version"]),
                    "title": ev["title"],
                    "affected_tags": ev.get("affected_tags", []),
                    "notes": ev.get("notes"),
                },
            )
        )
        session.execute(stmt)

    for prof in payload.get("meta_profiles", []):
        stmt = (
            pg_insert(MetaProfile)
            .values(
                league_id=league_id,
                patch_version=str(prof["patch_version"]),
                archetype=prof["archetype"],
                class_name=prof["class_name"],
                demand_weight=Decimal(str(prof.get("demand_weight", "1.0"))),
                stat_weights_json=prof.get("stat_weights", {}),
                is_active=bool(prof.get("is_active", True)),
            )
            .on_conflict_do_update(
                constraint="uq_meta_profiles_league_patch_arch",
                set_={
                    "class_name": prof["class_name"],
                    "demand_weight": Decimal(str(prof.get("demand_weight", "1.0"))),
                    "stat_weights_json": prof.get("stat_weights", {}),
                    "is_active": bool(prof.get("is_active", True)),
                    "updated_at": func.now(),
                },
            )
        )
        session.execute(stmt)

    for rec in payload.get("craft_recipes", []):
        stmt = (
            pg_insert(CraftRecipe)
            .values(
                recipe_key=rec["recipe_key"],
                league_id=league_id,
                name=rec["name"],
                mechanic_tag=rec["mechanic_tag"],
                target_category=rec["target_category"],
                ilvl_min=int(rec.get("ilvl_min", 1)),
                ilvl_max=rec.get("ilvl_max"),
                inputs_json=rec.get("inputs", []),
                expected_gold_cost=int(rec.get("expected_gold_cost", 0)),
                success_probability=Decimal(str(rec.get("success_probability", "1.0"))),
                target_output_spec=rec.get("target_output_spec", {}),
                notes=rec.get("notes"),
                is_active=bool(rec.get("is_active", True)),
            )
            .on_conflict_do_update(
                index_elements=[CraftRecipe.recipe_key],
                set_={
                    "name": rec["name"],
                    "mechanic_tag": rec["mechanic_tag"],
                    "target_category": rec["target_category"],
                    "ilvl_min": int(rec.get("ilvl_min", 1)),
                    "ilvl_max": rec.get("ilvl_max"),
                    "inputs_json": rec.get("inputs", []),
                    "expected_gold_cost": int(rec.get("expected_gold_cost", 0)),
                    "success_probability": Decimal(str(rec.get("success_probability", "1.0"))),
                    "target_output_spec": rec.get("target_output_spec", {}),
                    "notes": rec.get("notes"),
                    "is_active": bool(rec.get("is_active", True)),
                    "updated_at": func.now(),
                },
            )
        )
        session.execute(stmt)


def main() -> None:
    print("1/3 Создаю таблицы и индексы в Neon PostgreSQL...")
    Base.metadata.create_all(bind=engine)

    print(f"2/3 Синхронизирую операционный конфиг: {OPS_LOG_PATH.name}...")
    payload = yaml.safe_load(OPS_LOG_PATH.read_text(encoding="utf-8"))
    with get_session() as session:
        _sync_ops_log(session, payload)

    print("3/3 Проверяю состояние схемы...")
    with get_session() as session:
        tables = session.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' ORDER BY tablename"
            )
        ).scalars().all()
        counts = {
            "leagues": session.scalar(select(func.count()).select_from(League)),
            "patch_events": session.scalar(select(func.count()).select_from(PatchEvent)),
            "meta_profiles": session.scalar(select(func.count()).select_from(MetaProfile)),
            "craft_recipes": session.scalar(select(func.count()).select_from(CraftRecipe)),
        }

    print(f"\nГотово. Таблиц в public: {len(tables)}")
    for tbl in tables:
        print(f"  - {tbl}")
    print("\nСинхронизированные стартовые записи:")
    for key, val in counts.items():
        print(f"  - {key}: {val}")


if __name__ == "__main__":
    main()