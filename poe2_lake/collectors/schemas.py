from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def normalize_icon_url(raw_url: str | None) -> str | None:
    if not raw_url:
        return None
    url = raw_url.strip()
    if url.startswith(("http://", "https://")):
        return url
    if url.startswith("/gen/"):
        return f"https://web.poecdn.com{url}"
    if url.startswith("/"):
        return f"https://poe.ninja{url}"
    return url


class LeagueEntryRaw(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    name: str


class ExchangeItemMetaRaw(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str
    name: str
    image: str | None = None
    icon: str | None = None
    category: str | None = None
    details_id: str | None = Field(default=None, alias="detailsId")


class ExchangeCoreRaw(BaseModel):
    model_config = ConfigDict(extra="ignore")

    primary: str = "exalted"
    secondary: str | None = None
    rates: dict[str, Decimal] = Field(default_factory=dict)
    items: list[ExchangeItemMetaRaw] = Field(default_factory=list)

    @field_validator("rates", mode="before")
    @classmethod
    def coerce_rates(cls, raw: Any) -> dict[str, Decimal]:
        if not isinstance(raw, dict):
            return {}
        parsed: dict[str, Decimal] = {}
        for k, v in raw.items():
            dec = _to_decimal(v)
            if dec is not None:
                parsed[str(k)] = dec
        return parsed


class ExchangeLineRaw(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str
    primary_value: Decimal | None = Field(default=None, alias="primaryValue")
    volume_primary_value: Decimal | None = Field(default=None, alias="volumePrimaryValue")
    max_volume_currency: str | None = Field(default=None, alias="maxVolumeCurrency")
    max_volume_rate: Decimal | None = Field(default=None, alias="maxVolumeRate")

    @field_validator("primary_value", "volume_primary_value", "max_volume_rate", mode="before")
    @classmethod
    def coerce_numeric(cls, v: Any) -> Decimal | None:
        return _to_decimal(v)


class ExchangeOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    core: ExchangeCoreRaw = Field(default_factory=ExchangeCoreRaw)
    lines: list[ExchangeLineRaw] = Field(default_factory=list)
    items: list[ExchangeItemMetaRaw] = Field(default_factory=list)


class ItemOverviewLineRaw(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: int | str | None = None
    name: str
    details_id: str | None = Field(default=None, alias="detailsId")
    base_type: str | None = Field(default=None, alias="baseType")
    variant: str | None = None
    category: str | None = None
    item_type: str | None = Field(default=None, alias="itemType")
    item_class: int | None = Field(default=None, alias="itemClass")
    corrupted: bool = False
    icon: str | None = None
    image: str | None = None
    primary_value: Decimal | None = Field(default=None, alias="primaryValue")
    listing_count: int | None = Field(default=None, alias="listingCount")
    radius: str | None = None
    implicit_modifiers: list[dict[str, Any]] | None = Field(default=None, alias="implicitModifiers")
    explicit_modifiers: list[dict[str, Any]] | None = Field(default=None, alias="explicitModifiers")
    mutated_modifiers: list[dict[str, Any]] | None = Field(default=None, alias="mutatedModifiers")
    property_modifiers: list[dict[str, Any]] | None = Field(default=None, alias="propertyModifiers")

    @field_validator("primary_value", mode="before")
    @classmethod
    def coerce_price(cls, v: Any) -> Decimal | None:
        return _to_decimal(v)


class ItemOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    core: ExchangeCoreRaw | None = None
    lines: list[ItemOverviewLineRaw] = Field(default_factory=list)


class CatalogItemRecord(BaseModel):
    source: str = "poe_ninja"
    item_group: str
    external_id: str
    details_id: str | None = None
    name: str
    category: str
    base_type: str | None = None
    variant: str | None = None
    corrupted: bool = False
    icon_url: str | None = None
    attributes_json: dict[str, Any] = Field(default_factory=dict)


class ExchangeTickRecord(BaseModel):
    external_id: str
    primary_value: Decimal
    primary_currency: str
    divine_value: Decimal | None = None
    volume_primary_value: Decimal | None = None
    max_volume_currency: str | None = None
    max_volume_rate: Decimal | None = None


class ItemTickRecord(BaseModel):
    external_id: str
    primary_value: Decimal
    primary_currency: str
    divine_value: Decimal | None = None
    listing_count: int | None = None