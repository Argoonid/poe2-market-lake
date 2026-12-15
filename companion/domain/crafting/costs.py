from __future__ import annotations

from typing import Any, Protocol

from companion.domain.crafting.mechanics import (
    MATERIAL_SPECS,
    Repeatability,
    get_material_mechanic,
)


class MarketLookupPort(Protocol):
    def lookup_market_exact(
        self,
        name: str,
        corrupted: bool = False,
        base_type: str | None = None,
    ) -> dict[str, Any] | None: ...


class CostResolver:
    """Подтягивает живые цены и механику повторяемости строго из локального кэша рынка."""

    def __init__(self, market_lookup: MarketLookupPort) -> None:
        self.market = market_lookup

    def resolve_key(self, material_key: str) -> dict[str, Any]:
        spec = get_material_mechanic(material_key)
        if spec is None:
            return self.resolve_name(material_key)

        for candidate in spec.names:
            hit = self.market.lookup_market_exact(candidate)
            if hit is not None:
                return self._format_hit(
                    key=material_key,
                    hit=hit,
                    tier=spec.tier,
                    est_gold=spec.est_gold,
                    repeatability=spec.repeatability,
                    reset_key=spec.reset_material_key,
                    rule_hint=spec.rule_hint,
                )

        return {
            "key": material_key,
            "name": spec.names[0],
            "category": "Unknown",
            "tier": spec.tier,
            "repeatability": spec.repeatability.value,
            "reset_material_key": spec.reset_material_key,
            "rule_hint": spec.rule_hint,
            "price_ex": None,
            "price_div": None,
            "vol_div": None,
            "est_gold": spec.est_gold,
            "illiquid": True,
            "found": False,
        }

    def resolve_name(self, exact_name: str) -> dict[str, Any]:
        hit = self.market.lookup_market_exact(exact_name)
        if hit is not None:
            return self._format_hit(
                key=exact_name,
                hit=hit,
                tier="custom",
                est_gold=1000,
                repeatability=Repeatability.ONE_SHOT,
                reset_key=None,
                rule_hint="",
            )
        return {
            "key": exact_name,
            "name": exact_name,
            "category": "Unknown",
            "tier": "custom",
            "repeatability": Repeatability.ONE_SHOT.value,
            "reset_material_key": None,
            "rule_hint": "",
            "price_ex": None,
            "price_div": None,
            "vol_div": None,
            "est_gold": 1000,
            "illiquid": True,
            "found": False,
        }

    def price_bundle(self, items: list[tuple[str, int]]) -> dict[str, Any]:
        total_ex = 0.0
        total_gold = 0
        missing: list[str] = []
        illiquid: list[str] = []
        breakdown: list[dict[str, Any]] = []

        for key, qty in items:
            info = self.resolve_key(key)
            unit_ex = info["price_ex"]
            if unit_ex is None:
                missing.append(info["name"])
            else:
                total_ex += float(unit_ex) * qty
            if info["illiquid"] and info["found"]:
                illiquid.append(info["name"])
            total_gold += int(info["est_gold"]) * qty
            breakdown.append({**info, "qty": qty})

        return {
            "total_ex": round(total_ex, 2),
            "total_gold": total_gold,
            "missing": missing,
            "illiquid": illiquid,
            "breakdown": breakdown,
        }

    def list_key_materials(self) -> list[dict[str, Any]]:
        rows = [self.resolve_key(k) for k in MATERIAL_SPECS]
        rows.sort(key=lambda r: (not r["found"], -(r["vol_div"] or 0.0), r["name"]))
        return rows

    @staticmethod
    def _format_hit(
        key: str,
        hit: dict[str, Any],
        tier: str,
        est_gold: int,
        repeatability: Repeatability,
        reset_key: str | None,
        rule_hint: str,
    ) -> dict[str, Any]:
        vol = hit.get("vol_div")
        return {
            "key": key,
            "name": hit["name"],
            "category": hit["category"],
            "icon_url": hit.get("icon_url"),
            "tier": tier,
            "repeatability": repeatability.value,
            "reset_material_key": reset_key,
            "rule_hint": rule_hint,
            "price_ex": round(float(hit["price_ex"]), 2) if hit.get("price_ex") is not None else None,
            "price_div": round(float(hit["price_div"]), 4) if hit.get("price_div") is not None else None,
            "vol_div": round(float(vol), 1) if vol is not None else None,
            "est_gold": est_gold,
            "illiquid": (vol is not None and float(vol) < 5.0),
            "found": True,
        }