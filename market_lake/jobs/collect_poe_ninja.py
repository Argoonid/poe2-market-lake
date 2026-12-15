from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from market_lake.collectors.poe_ninja import (
    EXCHANGE_TYPES,
    ITEM_TYPES,
    FetchResult,
    PoeNinjaClient,
)
from market_lake.collectors.repository import (
    finish_snapshot_run,
    get_collector_state,
    get_league_by_slug,
    start_snapshot_run,
    upsert_catalog_items,
    upsert_collector_state,
    upsert_exchange_ticks,
    upsert_item_market_ticks,
)
from market_lake.collectors.schemas import (
    CatalogItemRecord,
    ExchangeItemMetaRaw,
    ExchangeOverviewResponse,
    ExchangeTickRecord,
    ItemOverviewResponse,
    ItemTickRecord,
    normalize_icon_url,
)
from market_lake.config import get_settings
from market_lake.db import get_session

SOURCE_NAME = "poe_ninja"


@dataclass(slots=True)
class CurrencyContext:
    primary_currency: str = "exalted"
    divine_in_primary: Decimal | None = None


@dataclass(slots=True)
class EndpointOutcome:
    endpoint: str
    status: str
    http_status: int | None
    fetched: int
    written: int
    note: str = ""


def _compute_divine_value(
    primary_value: Decimal,
    primary_currency: str,
    divine_in_primary: Decimal | None,
    rates: dict[str, Decimal] | None = None,
) -> Decimal | None:
    if primary_currency.lower() == "divine":
        return primary_value
    if divine_in_primary and divine_in_primary > 0:
        return (primary_value / divine_in_primary).quantize(Decimal("0.000001"))
    if rates and (div_rate := rates.get("divine")) and div_rate > 0:
        return (primary_value * div_rate).quantize(Decimal("0.000001"))
    return None


def _normalize_exchange(
    category: str,
    raw_payload: dict[str, Any],
    currency_ctx: CurrencyContext,
) -> tuple[list[CatalogItemRecord], list[ExchangeTickRecord], dict[str, Any]]:
    parsed = ExchangeOverviewResponse.model_validate(raw_payload)
    primary_currency = (parsed.core.primary or currency_ctx.primary_currency).lower()

    meta_by_id: dict[str, ExchangeItemMetaRaw] = {}
    for meta in (*parsed.core.items, *parsed.items):
        meta_by_id[meta.id] = meta

    divine_in_primary = currency_ctx.divine_in_primary
    if primary_currency == "divine":
        divine_in_primary = Decimal("1")
    elif category == "Currency":
        for line in parsed.lines:
            if line.id.lower() == "divine" and line.primary_value and line.primary_value > 0:
                divine_in_primary = line.primary_value
                break

    catalog_records: list[CatalogItemRecord] = []
    tick_records: list[ExchangeTickRecord] = []

    for line in parsed.lines:
        if line.primary_value is None or line.primary_value <= 0:
            continue

        meta = meta_by_id.get(line.id)
        item_name = meta.name if meta else line.id
        icon_url = normalize_icon_url((meta.image or meta.icon) if meta else None)

        catalog_records.append(
            CatalogItemRecord(
                source=SOURCE_NAME,
                item_group="exchange",
                external_id=line.id,
                details_id=meta.details_id if meta else line.id,
                name=item_name,
                category=(meta.category if meta and meta.category else category),
                icon_url=icon_url,
                attributes_json={"overview_type": category},
            )
        )
        tick_records.append(
            ExchangeTickRecord(
                external_id=line.id,
                primary_value=line.primary_value,
                primary_currency=primary_currency,
                divine_value=_compute_divine_value(
                    line.primary_value,
                    primary_currency,
                    divine_in_primary,
                    parsed.core.rates,
                ),
                volume_primary_value=line.volume_primary_value,
                max_volume_currency=line.max_volume_currency,
                max_volume_rate=line.max_volume_rate,
            )
        )

    state_meta = {
        "primary_currency": primary_currency,
        "secondary_currency": parsed.core.secondary,
        "divine_in_primary": str(divine_in_primary) if divine_in_primary is not None else None,
        "rates": {k: str(v) for k, v in parsed.core.rates.items()},
    }
    return catalog_records, tick_records, state_meta


def _normalize_items(
    category: str,
    raw_payload: dict[str, Any],
    currency_ctx: CurrencyContext,
) -> tuple[list[CatalogItemRecord], list[ItemTickRecord], dict[str, Any]]:
    parsed = ItemOverviewResponse.model_validate(raw_payload)
    primary_currency = (
        parsed.core.primary.lower()
        if parsed.core and parsed.core.primary
        else currency_ctx.primary_currency
    )
    rates = parsed.core.rates if parsed.core else None

    catalog_records: list[CatalogItemRecord] = []
    tick_records: list[ItemTickRecord] = []

    for line in parsed.lines:
        if line.primary_value is None or line.primary_value <= 0:
            continue

        ext_id = (
            line.details_id
            or f"{category}:{line.name}:{line.base_type or ''}:{line.variant or ''}:{int(line.corrupted)}"
        )
        attrs: dict[str, Any] = {"overview_type": category}
        if line.item_type:
            attrs["item_type"] = line.item_type
        if line.item_class is not None:
            attrs["item_class"] = line.item_class
        if line.radius:
            attrs["radius"] = line.radius
        if line.implicit_modifiers:
            attrs["implicit_modifiers"] = line.implicit_modifiers
        if line.explicit_modifiers:
            attrs["explicit_modifiers"] = line.explicit_modifiers

        catalog_records.append(
            CatalogItemRecord(
                source=SOURCE_NAME,
                item_group="item",
                external_id=ext_id,
                details_id=line.details_id,
                name=line.name,
                category=line.category or category,
                base_type=line.base_type,
                variant=line.variant,
                corrupted=line.corrupted,
                icon_url=normalize_icon_url(line.icon or line.image),
                attributes_json=attrs,
            )
        )
        tick_records.append(
            ItemTickRecord(
                external_id=ext_id,
                primary_value=line.primary_value,
                primary_currency=primary_currency,
                divine_value=_compute_divine_value(
                    line.primary_value,
                    primary_currency,
                    currency_ctx.divine_in_primary,
                    rates,
                ),
                listing_count=line.listing_count,
            )
        )

    return catalog_records, tick_records, {"primary_currency": primary_currency}


def _persist_endpoint_result(
    league_id: int,
    league_slug: str,
    group: str,
    category: str,
    fetch_res: FetchResult,
    currency_ctx: CurrencyContext,
) -> tuple[EndpointOutcome, CurrencyContext]:
    endpoint_type = f"{group}:{category}"
    state_key = f"{SOURCE_NAME}:{league_slug}:{endpoint_type}"
    captured_at = datetime.now(timezone.utc)

    with get_session() as session:
        run_id = start_snapshot_run(session, SOURCE_NAME, league_id, endpoint_type)

        if fetch_res.not_modified:
            finish_snapshot_run(session, run_id, "not_modified", 304, 0, 0)
            prev_state = get_collector_state(session, state_key)
            if group == "exchange" and category == "Currency" and prev_state and prev_state.meta_json:
                meta = prev_state.meta_json
                div_str = meta.get("divine_in_primary")
                currency_ctx = CurrencyContext(
                    primary_currency=str(meta.get("primary_currency", currency_ctx.primary_currency)),
                    divine_in_primary=Decimal(div_str) if div_str else currency_ctx.divine_in_primary,
                )
            return EndpointOutcome(endpoint_type, "not_modified", 304, 0, 0, "ETag hit"), currency_ctx

        if fetch_res.error or not isinstance(fetch_res.payload, dict):
            err = fetch_res.error or "Unexpected payload type"
            finish_snapshot_run(session, run_id, "error", fetch_res.status_code, 0, 0, err)
            return EndpointOutcome(endpoint_type, "error", fetch_res.status_code, 0, 0, err), currency_ctx

        try:
            if group == "exchange":
                cat_items, ticks, state_meta = _normalize_exchange(category, fetch_res.payload, currency_ctx)
                fetched_count = len(ticks)
                if fetched_count == 0:
                    finish_snapshot_run(
                        session, run_id, "empty_warning", fetch_res.status_code, 0, 0, "HTTP 200 with 0 valid lines"
                    )
                    return (
                        EndpointOutcome(endpoint_type, "empty_warning", 200, 0, 0, "0 rows on HTTP 200"),
                        currency_ctx,
                    )
                uid_map = upsert_catalog_items(session, cat_items)
                written = upsert_exchange_ticks(session, run_id, league_id, captured_at, ticks, uid_map)
                if category == "Currency":
                    div_str = state_meta.get("divine_in_primary")
                    currency_ctx = CurrencyContext(
                        primary_currency=str(state_meta["primary_currency"]),
                        divine_in_primary=Decimal(div_str) if div_str else None,
                    )
            else:
                cat_items, ticks, state_meta = _normalize_items(category, fetch_res.payload, currency_ctx)
                fetched_count = len(ticks)
                if fetched_count == 0:
                    finish_snapshot_run(
                        session, run_id, "empty_warning", fetch_res.status_code, 0, 0, "HTTP 200 with 0 valid lines"
                    )
                    return (
                        EndpointOutcome(endpoint_type, "empty_warning", 200, 0, 0, "0 rows on HTTP 200"),
                        currency_ctx,
                    )
                uid_map = upsert_catalog_items(session, cat_items)
                written = upsert_item_market_ticks(session, run_id, league_id, captured_at, ticks, uid_map)

            upsert_collector_state(
                session,
                state_key=state_key,
                etag=fetch_res.etag,
                last_modified=fetch_res.last_modified,
                meta_json=state_meta,
            )
            finish_snapshot_run(session, run_id, "ok", fetch_res.status_code, fetched_count, written)
            return EndpointOutcome(endpoint_type, "ok", 200, fetched_count, written), currency_ctx

        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            finish_snapshot_run(session, run_id, "error", fetch_res.status_code, 0, 0, err)
            return EndpointOutcome(endpoint_type, "error", fetch_res.status_code, 0, 0, err), currency_ctx


def _load_cached_headers(league_slug: str, endpoint_type: str, force: bool) -> tuple[str | None, str | None]:
    if force:
        return None, None
    state_key = f"{SOURCE_NAME}:{league_slug}:{endpoint_type}"
    with get_session() as session:
        state = get_collector_state(session, state_key)
        if state is None:
            return None, None
        return state.etag, state.last_modified


async def run_collection(args: argparse.Namespace) -> int:
    settings = get_settings()
    league_slug = args.league_slug or settings.default_league_slug

    with get_session() as session:
        league = get_league_by_slug(session, league_slug)
        league_id = league.league_id
        configured_ninja_name = league.poe_ninja_name

    selected_filter = (
        {c.strip() for c in args.categories.split(",") if c.strip()} if args.categories else None
    )
    exchange_cats = [] if args.only_items else [
        c for c in EXCHANGE_TYPES if selected_filter is None or c in selected_filter
    ]
    item_cats = [] if args.only_exchange else [
        c for c in ITEM_TYPES if selected_filter is None or c in selected_filter
    ]

    outcomes: list[EndpointOutcome] = []
    currency_ctx = CurrencyContext()

    async with PoeNinjaClient(
        user_agent=settings.poe_ninja_user_agent,
        timeout_sec=settings.http_timeout_sec,
    ) as client:
        live_leagues = await client.fetch_leagues()
        resolved_league: str | None = None
        for entry in live_leagues:
            if configured_ninja_name.lower() in {entry.id.lower(), entry.name.lower()}:
                resolved_league = entry.id
                break

        if resolved_league is None:
            available = ", ".join(f"{e.id} ({e.name})" for e in live_leagues)
            raise RuntimeError(
                f"Лига '{configured_ninja_name}' не найдена в poe.ninja. Доступны: {available}"
            )

        print(f"Лига poe.ninja подтверждена: '{resolved_league}' (slug: {league_slug})")

        # 1. Currency всегда идёт первым, чтобы зафиксировать primary_currency и курс Divine
        if "Currency" in exchange_cats:
            etag, lm = _load_cached_headers(league_slug, "exchange:Currency", args.force)
            res = await client.fetch_exchange_overview(resolved_league, "Currency", etag=etag, last_modified=lm)
            outcome, currency_ctx = _persist_endpoint_result(
                league_id, league_slug, "exchange", "Currency", res, currency_ctx
            )
            outcomes.append(outcome)
            exchange_cats = [c for c in exchange_cats if c != "Currency"]
        else:
            # Подтягиваем последний известный курс из кэша Currency, если запущен --only-items
            with get_session() as session:
                st = get_collector_state(session, f"{SOURCE_NAME}:{league_slug}:exchange:Currency")
                if st and st.meta_json:
                    div_str = st.meta_json.get("divine_in_primary")
                    currency_ctx = CurrencyContext(
                        primary_currency=str(st.meta_json.get("primary_currency", "exalted")),
                        divine_in_primary=Decimal(div_str) if div_str else None,
                    )

        # 2. Остальные категории exchange + items под общим семафором клиента
        async def _fetch_one(group: str, cat: str) -> tuple[str, str, FetchResult]:
            etag, lm = _load_cached_headers(league_slug, f"{group}:{cat}", args.force)
            if group == "exchange":
                res = await client.fetch_exchange_overview(resolved_league, cat, etag=etag, last_modified=lm)
            else:
                res = await client.fetch_item_overview(resolved_league, cat, etag=etag, last_modified=lm)
            return group, cat, res

        tasks = [
            *(_fetch_one("exchange", c) for c in exchange_cats),
            *(_fetch_one("item", c) for c in item_cats),
        ]
        results = await asyncio.gather(*tasks)

        for group, cat, res in results:
            outcome, currency_ctx = _persist_endpoint_result(
                league_id, league_slug, group, cat, res, currency_ctx
            )
            outcomes.append(outcome)

    print("\nИтоги прогона poe.ninja:")
    print(f"Базовая валюта: {currency_ctx.primary_currency} | 1 Divine = {currency_ctx.divine_in_primary}")
    print("-" * 78)
    for o in outcomes:
        note_str = f" | {o.note}" if o.note else ""
        print(f"{o.endpoint:<28} {o.status:<14} HTTP={str(o.http_status):<4} rows={o.written:<5}{note_str}")
    print("-" * 78)

    total_written = sum(o.written for o in outcomes)
    errors = [o for o in outcomes if o.status == "error"]
    warnings = [o for o in outcomes if o.status == "empty_warning"]
    print(f"Всего записано тиков: {total_written} | Ошибок: {len(errors)} | Empty warnings: {len(warnings)}")
    return 1 if len(errors) == len(outcomes) and outcomes else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Белый коллектор рынка PoE 2 (poe.ninja -> Neon).")
    parser.add_argument("--league-slug", type=str, default=None, help="Slug лиги из таблицы leagues.")
    parser.add_argument("--only-exchange", action="store_true", help="Собирать только Currency Exchange.")
    parser.add_argument("--only-items", action="store_true", help="Собирать только уники и таблички.")
    parser.add_argument("--force", action="store_true", help="Игнорировать кэш ETag и перечитать всё.")
    parser.add_argument(
        "--categories",
        type=str,
        default=None,
        help="Список категорий через запятую (например: Currency,Essences,Ritual,Forgemarks).",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(run_collection(args)))


if __name__ == "__main__":
    main()