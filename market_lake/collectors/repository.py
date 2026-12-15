from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from market_lake.collectors.schemas import (
    CatalogItemRecord,
    ExchangeTickRecord,
    ItemTickRecord,
)
from market_lake.models import (
    CatalogItem,
    CollectorState,
    ExchangeTick,
    ItemMarketTick,
    League,
    SnapshotRun,
)


def get_league_by_slug(session: Session, slug: str) -> League:
    league = session.scalar(select(League).where(League.slug == slug))
    if league is None:
        raise ValueError(
            f"Лига '{slug}' не найдена в БД. Сначала выполни: python -m scripts.init_db"
        )
    return league


def get_collector_state(session: Session, state_key: str) -> CollectorState | None:
    return session.get(CollectorState, state_key)


def upsert_collector_state(
    session: Session,
    state_key: str,
    etag: str | None,
    last_modified: str | None,
    meta_json: dict[str, Any] | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    payload_meta = meta_json if meta_json is not None else {}
    stmt = (
        pg_insert(CollectorState)
        .values(
            state_key=state_key,
            etag=etag,
            last_modified=last_modified,
            last_success_at=now,
            meta_json=payload_meta,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[CollectorState.state_key],
            set_={
                "etag": etag,
                "last_modified": last_modified,
                "last_success_at": now,
                "meta_json": payload_meta if meta_json is not None else CollectorState.meta_json,
                "updated_at": now,
            },
        )
    )
    session.execute(stmt)


def start_snapshot_run(
    session: Session,
    source: str,
    league_id: int,
    endpoint_type: str,
) -> int:
    run = SnapshotRun(
        source=source,
        league_id=league_id,
        endpoint_type=endpoint_type,
        status="running",
    )
    session.add(run)
    session.flush()
    return run.run_id


def finish_snapshot_run(
    session: Session,
    run_id: int,
    status: str,
    http_status: int | None,
    items_fetched: int,
    rows_written: int,
    error_message: str | None = None,
) -> None:
    run = session.get(SnapshotRun, run_id)
    if run is None:
        return
    run.finished_at = datetime.now(timezone.utc)
    run.status = status
    run.http_status = http_status
    run.items_fetched = items_fetched
    run.rows_written = rows_written
    run.error_message = error_message


def upsert_catalog_items(
    session: Session,
    records: list[CatalogItemRecord],
) -> dict[str, int]:
    """Идемпотентный батч-upsert в catalog_items. Возвращает {external_id: item_uid}."""
    if not records:
        return {}

    dedup: dict[tuple[str, str, str], CatalogItemRecord] = {}
    for rec in records:
        dedup[(rec.source, rec.item_group, rec.external_id)] = rec

    rows = [
        {
            "source": r.source,
            "item_group": r.item_group,
            "external_id": r.external_id,
            "details_id": r.details_id,
            "name": r.name,
            "category": r.category,
            "base_type": r.base_type,
            "variant": r.variant,
            "corrupted": r.corrupted,
            "icon_url": r.icon_url,
            "attributes_json": r.attributes_json,
        }
        for r in dedup.values()
    ]

    stmt = pg_insert(CatalogItem).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_catalog_items_src_grp_ext",
        set_={
            "details_id": stmt.excluded.details_id,
            "name": stmt.excluded.name,
            "category": stmt.excluded.category,
            "base_type": stmt.excluded.base_type,
            "variant": stmt.excluded.variant,
            "corrupted": stmt.excluded.corrupted,
            "icon_url": stmt.excluded.icon_url,
            "attributes_json": stmt.excluded.attributes_json,
            "updated_at": func.now(),
        },
    ).returning(CatalogItem.external_id, CatalogItem.item_uid)

    result = session.execute(stmt).all()
    return {ext_id: uid for ext_id, uid in result}


def upsert_exchange_ticks(
    session: Session,
    run_id: int,
    league_id: int,
    captured_at: datetime,
    ticks: list[ExchangeTickRecord],
    uid_map: dict[str, int],
) -> int:
    dedup_rows: dict[int, dict[str, Any]] = {}
    for t in ticks:
        item_uid = uid_map.get(t.external_id)
        if item_uid is None:
            continue
        dedup_rows[item_uid] = {
            "run_id": run_id,
            "league_id": league_id,
            "item_uid": item_uid,
            "captured_at": captured_at,
            "primary_value": t.primary_value,
            "primary_currency": t.primary_currency,
            "divine_value": t.divine_value,
            "volume_primary_value": t.volume_primary_value,
            "max_volume_currency": t.max_volume_currency,
            "max_volume_rate": t.max_volume_rate,
        }

    if not dedup_rows:
        return 0

    stmt = pg_insert(ExchangeTick).values(list(dedup_rows.values()))
    stmt = stmt.on_conflict_do_update(
        constraint="uq_exchange_ticks_run_item",
        set_={
            "primary_value": stmt.excluded.primary_value,
            "primary_currency": stmt.excluded.primary_currency,
            "divine_value": stmt.excluded.divine_value,
            "volume_primary_value": stmt.excluded.volume_primary_value,
            "max_volume_currency": stmt.excluded.max_volume_currency,
            "max_volume_rate": stmt.excluded.max_volume_rate,
        },
    )
    session.execute(stmt)
    return len(dedup_rows)


def upsert_item_market_ticks(
    session: Session,
    run_id: int,
    league_id: int,
    captured_at: datetime,
    ticks: list[ItemTickRecord],
    uid_map: dict[str, int],
) -> int:
    dedup_rows: dict[int, dict[str, Any]] = {}
    for t in ticks:
        item_uid = uid_map.get(t.external_id)
        if item_uid is None:
            continue
        dedup_rows[item_uid] = {
            "run_id": run_id,
            "league_id": league_id,
            "item_uid": item_uid,
            "captured_at": captured_at,
            "primary_value": t.primary_value,
            "primary_currency": t.primary_currency,
            "divine_value": t.divine_value,
            "listing_count": t.listing_count,
        }

    if not dedup_rows:
        return 0

    stmt = pg_insert(ItemMarketTick).values(list(dedup_rows.values()))
    stmt = stmt.on_conflict_do_update(
        constraint="uq_item_ticks_run_item",
        set_={
            "primary_value": stmt.excluded.primary_value,
            "primary_currency": stmt.excluded.primary_currency,
            "divine_value": stmt.excluded.divine_value,
            "listing_count": stmt.excluded.listing_count,
        },
    )
    session.execute(stmt)
    return len(dedup_rows)