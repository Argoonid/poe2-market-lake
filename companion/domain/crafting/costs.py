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


class InventoryPort(Protocol):
    def get_stock_map(self) -> dict[str, int]: ...
    def get_rate_overrides(self) -> dict[str, Any]: ...


class CostResolver:
    """Живые цены материалов с мгновенным пересчётом от live-override Divine/Chaos и остатками сундука."""

    def __init__(
        self,
        market_lookup: MarketLookupPort,
        inventory: InventoryPort | None = None,
    ) -> None:
        self.market = market_lookup
        self.inventory = inventory

    def get_effective_rates(self) -> dict[str, Any]:
        cached_div_hit = self.market.lookup_market_exact("Divine Orb")
        cached_chaos_hit = self.market.lookup_market_exact("Chaos Orb")
        cached_div = float(cached_div_hit["price_ex"]) if cached_div_hit and cached_div_hit.get("price_ex") else 150.0
        cached_chaos = float(cached_chaos_hit["price_ex"]) if cached_chaos_hit and cached_chaos_hit.get("price_ex") else 6.0

        overrides = self.inventory.get_rate_overrides() if self.inventory else {}
        live_div = float(overrides["divine"]["price_ex"]) if "divine" in overrides else cached_div
        live_chaos = float(overrides["chaos"]["price_ex"]) if "chaos" in overrides else cached_chaos
        scale = (live_div / cached_div) if cached_div > 0 else 1.0

        return {
            "cached_div_ex": round(cached_div, 2),
            "cached_chaos_ex": round(cached_chaos, 2),
            "live_div_ex": round(live_div, 2),
            "live_chaos_ex": round(live_chaos, 2),
            "scale_factor": round(scale, 4),
            "has_override": bool(overrides),
        }

    def resolve_key(self, material_key: str) -> dict[str, Any]:
        spec = get_material_mechanic(material_key)
        if spec is None:
            return self.resolve_name(material_key)

        stock_map = self.inventory.get_stock_map() if self.inventory else {}
        in_stock = stock_map.get(material_key)
        if in_stock is None:
            for nm in spec.names:
                if nm.lower() in stock_map:
                    in_stock = stock_map[nm.lower()]
                    break

        rates = self.get_effective_rates()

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
                    rates=rates,
                    in_stock=in_stock,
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
            "in_stock": in_stock,
            "illiquid": True,
            "found": False,
        }

    def resolve_name(self, exact_name: str) -> dict[str, Any]:
        stock_map = self.inventory.get_stock_map() if self.inventory else {}
        in_stock = stock_map.get(exact_name.lower())
        rates = self.get_effective_rates()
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
                rates=rates,
                in_stock=in_stock,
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
            "in_stock": in_stock,
            "illiquid": True,
            "found": False,
        }

    def price_bundle(self, items: list[tuple[str, int]]) -> dict[str, Any]:
        total_ex = 0.0
        total_gold = 0
        missing: list[str] = []
        illiquid: list[str] = []
        shortages: list[str] = []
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
            stock = info.get("in_stock")
            if stock is not None and stock < qty:
                shortages.append(f"{info['name']} (есть {stock}, нужно {qty})")
            total_gold += int(info["est_gold"]) * qty
            breakdown.append({**info, "qty": qty})

        return {
            "total_ex": round(total_ex, 2),
            "total_gold": total_gold,
            "missing": missing,
            "illiquid": illiquid,
            "shortages": shortages,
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
        rates: dict[str, Any],
        in_stock: int | None,
    ) -> dict[str, Any]:
        vol = hit.get("vol_div")
        raw_ex = float(hit["price_ex"]) if hit.get("price_ex") is not None else None
        raw_div = float(hit["price_div"]) if hit.get("price_div") is not None else None

        eff_ex = raw_ex
        eff_div = raw_div
        if key == "exalted":
            eff_ex = 1.0
            eff_div = round(1.0 / rates["live_div_ex"], 4)
        elif key == "divine":
            eff_ex = rates["live_div_ex"]
            eff_div = 1.0
        elif key == "chaos":
            eff_ex = rates["live_chaos_ex"]
            eff_div = round(eff_ex / rates["live_div_ex"], 4)
        elif rates["has_override"] and raw_ex is not None:
            eff_ex = round(raw_ex * rates["scale_factor"], 2)
            eff_div = round(eff_ex / rates["live_div_ex"], 4)

        return {
            "key": key,
            "name": hit["name"],
            "category": hit["category"],
            "icon_url": hit.get("icon_url"),
            "tier": tier,
            "repeatability": repeatability.value,
            "reset_material_key": reset_key,
            "rule_hint": rule_hint,
            "price_ex": round(eff_ex, 2) if eff_ex is not None else None,
            "price_div": round(eff_div, 4) if eff_div is not None else None,
            "vol_div": round(float(vol), 1) if vol is not None else None,
            "est_gold": est_gold,
            "in_stock": in_stock,
            "illiquid": (vol is not None and float(vol) < 5.0),
            "found": True,
        }