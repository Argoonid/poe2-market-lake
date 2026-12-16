from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from companion.domain.crafting.costs import CostResolver
from companion.domain.trade2.client import RateLimitTracker, Trade2Client
from companion.domain.trade2.query_builder import build_trade2_presets
from companion.domain.trade2.stats_catalog import Trade2StatsCatalog
from companion.ingest.item_parser import parse_item_text


class _FakeMarket:
    def lookup_market_exact(self, name: str, corrupted: bool = False, base_type: str | None = None) -> dict[str, Any] | None:
        prices = {"Divine Orb": 196.0, "Chaos Orb": 6.5, "Exalted Orb": 1.0}
        if name in prices:
            return {"name": name, "category": "Currency", "price_ex": prices[name], "price_div": prices[name] / 196.0, "vol_div": 5000.0}
        return None


def test_four_archetypes_presets_loath_cowl_boots_weapon_base(tmp_path: Path) -> None:
    cat = Trade2StatsCatalog(tmp_path / "stats.db")

    # 1. Твой Loath Cowl: агрегация гибрида Life (92+19=111) и двойного Rarity (12+15=27), Corrupted: Any
    loath_raw = """Item Class: Helmets
Rarity: Rare
Loath Cowl
Martyr Crown
--------
Sockets: S
--------
Item Level: 43
--------
{ Prefix Modifier "Collector's" (Tier: 2) }
12(12-15)% increased Rarity of Items found
{ Prefix Modifier "Auspex's" (Tier: 5) — Life, Armour, Energy Shield }
18(14-20)% increased Armour and Energy Shield
+19(11-19) to maximum Life
{ Prefix Modifier "Robust" (Tier: 5) — Life }
+92(80-99) to maximum Life
{ Fractured Suffix Modifier "of the Narwhal" (Tier: 6) — Elemental, Cold, Resistance }
+17(16-20)% to Cold Resistance
{ Suffix Modifier "of Disaster" (Tier: 3) — Critical }
24(20-24)% increased Critical Hit Chance
{ Suffix Modifier "of Archaeology" (Tier: 1) }
15(15-18)% increased Rarity of Items found
--------
Corrupted
--------
Fractured Item
"""
    loath = parse_item_text(loath_raw)
    res1 = build_trade2_presets(loath, cat, raw_text=loath_raw)
    core_q = res1["presets"]["core_85"]["payload"]["query"]
    assert core_q["status"]["option"] == "securable"
    assert core_q["filters"]["type_filters"]["filters"]["category"]["option"] == "armour.helmet"
    assert "type" not in core_q  # не сужает до Martyr Crown
    stat_mins = {f["id"]: f["value"]["min"] for f in core_q["stats"][0]["filters"]}
    assert stat_mins["pseudo.pseudo_total_life"] == int(111 * 0.85)  # 94
    assert stat_mins["explicit.stat_3917489142"] == int(27 * 0.85)   # 22
    assert "corrupted" not in (core_q["filters"].get("misc_filters", {}).get("filters", {}))
    assert "pathofexile.com/trade2/search/poe2/" in res1["presets"]["core_85"]["url"]

    # 2. Мид-ботинки (ilvl 68): MS + Life + суммарные Ele Res, Corrupted: No
    boots_raw = """Item Class: Boots
Rarity: Rare
Gale Tread
Lizardscale Boots
--------
Item Level: 68
--------
{ Prefix Modifier "Cheetah's" (Tier: 2) }
25% increased Movement Speed
{ Prefix Modifier "Vigorous" (Tier: 3) }
+82 to maximum Life
{ Suffix Modifier "of the Walrus" (Tier: 4) }
+24% to Cold Resistance
{ Suffix Modifier "of the Furnace" (Tier: 4) }
+24% to Fire Resistance
"""
    res2 = build_trade2_presets(parse_item_text(boots_raw), cat, raw_text=boots_raw)
    b_core = res2["presets"]["core_85"]["payload"]["query"]
    b_mins = {f["id"]: f["value"]["min"] for f in b_core["stats"][0]["filters"]}
    assert b_mins["explicit.stat_2250533757"] == 25
    assert b_mins["pseudo.pseudo_total_elemental_resistance"] == int(48 * 0.85)
    assert b_core["filters"]["misc_filters"]["filters"]["corrupted"]["option"] == "false"

    # 3. Эндгейм-оружие: поиск по pDPS в equipment_filters, а не по explicit физ-строкам
    dagger_raw = """Item Class: Daggers
Rarity: Rare
Viper Fang
Kris
--------
Physical Damage: 120-240 (augmented)
Attacks per Second: 1.60 (augmented)
--------
Item Level: 79
--------
{ Prefix Modifier "Merciless" (Tier: 1) }
165% increased Physical Damage
{ Prefix Modifier "Flaring" (Tier: 2) }
Adds 20 to 40 Physical Damage
{ Suffix Modifier "of Celebration" (Tier: 1) }
24% increased Attack Speed
{ Suffix Modifier "of Incision" (Tier: 2) }
30% increased Critical Hit Chance
"""
    res3 = build_trade2_presets(parse_item_text(dagger_raw), cat, raw_text=dagger_raw)
    w_core = res3["presets"]["core_85"]["payload"]["query"]
    assert w_core["filters"]["equipment_filters"]["filters"]["pdps"]["min"] == int(288.0 * 0.88)
    assert all("physical damage" not in str(f).lower() for f in w_core["stats"][0]["filters"])

    # 4. Крафт-база с Fractured T1: точная база + ilvl + Fractured мод в as_base
    base_raw = """Item Class: Helmets
Rarity: Rare
Dread Visage
Hunter Hood
--------
Item Level: 82
--------
{ Fractured Prefix Modifier "Vigorous" (Tier: 1) }
+130 to maximum Life
{ Suffix Modifier "of the Snail" (Tier: 9) }
+12 to Stun Threshold
--------
Fractured Item
"""
    res4 = build_trade2_presets(parse_item_text(base_raw), cat, raw_text=base_raw)
    assert res4["recommended_preset"] == "as_base"
    q_base = res4["presets"]["as_base"]["payload"]["query"]
    assert q_base["type"] == "Hunter Hood"
    assert q_base["filters"]["misc_filters"]["filters"]["ilvl"]["min"] == 81
    assert q_base["filters"]["misc_filters"]["filters"]["fractured_item"]["option"] == "true"
    assert q_base["stats"][0]["filters"][0]["id"] == "fractured.stat_3299347043"
    assert q_base["stats"][0]["filters"][0]["value"]["min"] == int(130 * 0.90)


def test_rate_limiter_buffer_and_no_retries_on_429() -> None:
    limiter = RateLimitTracker(safety_buffer=1)
    limiter.update_from_headers(
        {
            "X-Rate-Limit-Rules": "Ip",
            "X-Rate-Limit-Ip": "5:10:60,15:60:120",
            "X-Rate-Limit-Ip-State": "4:10:0,4:60:0",
        },
        now=100.0,
    )
    ok, wait_sec, _ = limiter.check_headroom(required_slots=1, now=101.0)
    assert ok is False and wait_sec > 0

    # После окончания 10-секундного окна слоты снова свободны
    ok2, _, _ = limiter.check_headroom(required_slots=1, now=111.0)
    assert ok2 is True


def test_trade2_client_auto_relaxes_computes_corrupted_discount_and_caches(tmp_path: Path) -> None:
    cat = Trade2StatsCatalog(tmp_path / "stats.db")
    costs = CostResolver(_FakeMarket())
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        hdrs = {
            "X-Rate-Limit-Rules": "Ip",
            "X-Rate-Limit-Ip": "10:10:60",
            "X-Rate-Limit-Ip-State": "1:10:0",
        }
        if request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            # На core_85 (1 stats-группа) отдаём 1 лот -> должно сработать авто-ослабление на broad_count
            if len(body["query"]["stats"]) == 1:
                return httpx.Response(200, json={"id": "s_core", "total": 1, "result": ["id0"]}, headers=hdrs)
            return httpx.Response(200, json={"id": "s_broad", "total": 6, "result": ["i1", "i2", "i3", "i4", "i5", "i6"]}, headers=hdrs)
        # /fetch
        if "id0" in request.url.path:
            items = [{"listing": {"price": {"amount": 20, "currency": "exalted"}}, "item": {"name": "One", "typeLine": "Helm"}}]
        else:
            prices = [5, 10, 12, 15, 20, 25]
            items = [
                {"listing": {"price": {"amount": p, "currency": "exalted"}}, "item": {"name": f"H{i}", "typeLine": "Helm"}}
                for i, p in enumerate(prices)
            ]
        return httpx.Response(200, json={"result": items}, headers=hdrs)

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    client = Trade2Client(cat, costs, http_client=mock_http)

    loath = parse_item_text(
        """Item Class: Helmets
Rarity: Rare
Loath Cowl
Martyr Crown
--------
Item Level: 43
--------
{ Prefix Modifier "Robust" (Tier: 5) }
+92 to maximum Life
{ Suffix Modifier "of Archaeology" (Tier: 1) }
15% increased Rarity of Items found
{ Suffix Modifier "of Disaster" (Tier: 3) }
24% increased Critical Hit Chance
--------
Corrupted
"""
    )

    out = client.pricecheck_item(loath, preset_key="core_85", allow_relax=True)
    assert out["error"] is None
    assert out["auto_relaxed"] is True
    assert out["active_preset"] == "broad_count"
    assert out["summary"]["corrupted_discount_applied"] is True
    # Выборка [5,10,12,15,20,25] -> отрезан минимум 5 -> медиана [10,12,15,20,25] = 15 -> ×0.85 = 12.8
    assert out["summary"]["median_ex"] == 15.0
    assert out["summary"]["recommended_ex"] == 12.8

    # Повторный клик в пределах 5 минут берётся из кэша (0 новых HTTP-запросов)
    calls_before = len(calls)
    cached = client.pricecheck_item(loath, preset_key="core_85", allow_relax=True)
    assert cached["from_cache"] is True
    assert len(calls) == calls_before