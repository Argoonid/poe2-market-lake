from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class League(Base):
    """Справочник лиг для безболезненного переключения между сезонами."""

    __tablename__ = "leagues"

    league_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    poe_ninja_name: Mapped[str] = mapped_column(String(120), nullable=False)
    poe2scout_name: Mapped[str | None] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SnapshotRun(Base):
    """Телеметрия каждого прогона сборщика и детектор тихих поломок (200 OK с нулём строк)."""

    __tablename__ = "snapshot_runs"
    __table_args__ = (
        Index("ix_snapshot_runs_source_started", "source", "started_at"),
    )

    run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    league_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("leagues.league_id", ondelete="RESTRICT"), nullable=False
    )
    endpoint_type: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'running'"))
    http_status: Mapped[int | None] = mapped_column(Integer)
    items_fetched: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_written: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error_message: Mapped[str | None] = mapped_column(Text)


class CollectorState(Base):
    """Кэш-курсоры (ETag / Last-Modified) для бережной работы с лимитами источников."""

    __tablename__ = "collector_state"

    state_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    etag: Mapped[str | None] = mapped_column(String(255))
    last_modified: Mapped[str | None] = mapped_column(String(128))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CatalogItem(Base):
    """Единый dim-справочник валют, расходников, крафт-материалов и уников."""

    __tablename__ = "catalog_items"
    __table_args__ = (
        UniqueConstraint("source", "item_group", "external_id", name="uq_catalog_items_src_grp_ext"),
        Index("ix_catalog_items_category_name", "category", "name"),
    )

    item_uid: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    item_group: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(160), nullable=False)
    details_id: Mapped[str | None] = mapped_column(String(160))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    base_type: Mapped[str | None] = mapped_column(String(160))
    variant: Mapped[str | None] = mapped_column(String(120))
    corrupted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    icon_url: Mapped[str | None] = mapped_column(Text)
    attributes_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ExchangeTick(Base):
    """Fact-таблица: часовые срезы Currency Exchange (валюта, эссенции, омены, Forgemarks)."""

    __tablename__ = "exchange_ticks"
    __table_args__ = (
        UniqueConstraint("run_id", "item_uid", name="uq_exchange_ticks_run_item"),
        Index("ix_exchange_ticks_league_item_ts", "league_id", "item_uid", "captured_at"),
        Index("ix_exchange_ticks_captured_brin", "captured_at", postgresql_using="brin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("snapshot_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    league_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("leagues.league_id", ondelete="RESTRICT"), nullable=False
    )
    item_uid: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("catalog_items.item_uid", ondelete="RESTRICT"), nullable=False
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    primary_value: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    primary_currency: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'exalted'")
    )
    divine_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    volume_primary_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    max_volume_currency: Mapped[str | None] = mapped_column(String(32))
    max_volume_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    est_gold_fee: Mapped[int | None] = mapped_column(Integer)


class ItemMarketTick(Base):
    """Fact-таблица: срезы рынка уников, джевелов и табличек с учётом числа листингов."""

    __tablename__ = "item_market_ticks"
    __table_args__ = (
        UniqueConstraint("run_id", "item_uid", name="uq_item_ticks_run_item"),
        Index("ix_item_ticks_league_item_ts", "league_id", "item_uid", "captured_at"),
        Index("ix_item_ticks_captured_brin", "captured_at", postgresql_using="brin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("snapshot_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    league_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("leagues.league_id", ondelete="RESTRICT"), nullable=False
    )
    item_uid: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("catalog_items.item_uid", ondelete="RESTRICT"), nullable=False
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    primary_value: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    primary_currency: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'exalted'")
    )
    divine_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    listing_count: Mapped[int | None] = mapped_column(Integer)
    est_gold_fee: Mapped[int | None] = mapped_column(Integer)


class PatchEvent(Base):
    """Операционный журнал патчей и хотфиксов для event-study анализа сдвигов цен."""

    __tablename__ = "patch_events"
    __table_args__ = (
        Index("ix_patch_events_league_occurred", "league_id", "occurred_at"),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    league_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("leagues.league_id", ondelete="RESTRICT"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    patch_version: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    affected_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    notes: Mapped[str | None] = mapped_column(Text)


class MetaProfile(Base):
    """Редактируемые профили меты и веса аффиксов по архетипам (синхронизируются из YAML)."""

    __tablename__ = "meta_profiles"
    __table_args__ = (
        UniqueConstraint(
            "league_id", "patch_version", "archetype", name="uq_meta_profiles_league_patch_arch"
        ),
    )

    profile_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    league_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("leagues.league_id", ondelete="RESTRICT"), nullable=False
    )
    patch_version: Mapped[str] = mapped_column(String(32), nullable=False)
    archetype: Mapped[str] = mapped_column(String(80), nullable=False)
    class_name: Mapped[str] = mapped_column(String(64), nullable=False)
    demand_weight: Mapped[Decimal] = mapped_column(
        Numeric(8, 4), nullable=False, server_default=text("1.0000")
    )
    stat_weights_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CraftRecipe(Base):
    """Заготовка под крафт-арбитраж: Forgemarks (ilvl <= 64), Bloodvials (65+), Omens/Essences."""

    __tablename__ = "craft_recipes"
    __table_args__ = (
        Index("ix_craft_recipes_league_active", "league_id", "is_active"),
    )

    recipe_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recipe_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    league_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("leagues.league_id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    mechanic_tag: Mapped[str] = mapped_column(String(64), nullable=False)
    target_category: Mapped[str] = mapped_column(String(64), nullable=False)
    ilvl_min: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    ilvl_max: Mapped[int | None] = mapped_column(Integer)
    inputs_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    expected_gold_cost: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    success_probability: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("1.0000")
    )
    target_output_spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )