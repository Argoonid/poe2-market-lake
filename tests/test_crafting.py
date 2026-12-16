from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from companion.domain.crafting.catalog import CraftCatalog
from companion.domain.crafting.costs import CostResolver
from companion.domain.crafting.guidebook import CraftGuidebook
from companion.domain.crafting.mechanics import Repeatability
from companion.ingest.item_parser import parse_item_text


class FakeMarketLookup:
    def __init__(self, prices: dict[str, float]) -> None:
        self._prices = {k.lower(): v for k, v in prices.items()}

    def lookup_market_exact(
        self, name: str, corrupted: bool = False, base_type: str | None = None
    ) -> dict[str, Any] | None:
        val = self._prices.get(name.lower())
        if val is None:
            return None
        return {
            "name": name,
            "category": "Test",
            "price_ex": val,
            "price_div": round(val / 150.0, 4),
            "vol_div": 200.0,
        }


def _build_temp_catalog(tmp_path: Path) -> CraftCatalog:
    db_path = tmp_path / "test_catalog.db"
    cat = CraftCatalog(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO repoe_base_items (base_id, name, name_lower, item_class, item_class_lower, drop_level, tags_json, is_active)
            VALUES ('h1', 'Hunter Hood', 'hunter hood', 'Helmet', 'helmets', 30, '["helmet", "dex_armour"]', 1)
            """
        )
        # Симулируем 5 отдельных тиров Maximum Life и 3 тира Flat Evasion (как в сыром RePoE)
        mods = [
            (f"life_{i}", f"Life T{i}", f"IncreasedLife{i}", "prefix", "item", i * 5,
             json.dumps([{"tag": "helmet", "weight": 1000}]),
             json.dumps([{"id": "base_maximum_life"}]), 1)
            for i in range(1, 6)
        ] + [
            (f"ev_{i}", f"Ev T{i}", f"BaseEvasion{i}", "prefix", "item", i * 5,
             json.dumps([{"tag": "helmet", "weight": 1000}]),
             json.dumps([{"id": "local_base_evasion_rating"}]), 1)
            for i in range(1, 4)
        ] + [
            ("hyb_1", "Hyb T1", "EvMana1", "prefix", "item", 10,
             json.dumps([{"tag": "helmet", "weight": 800}]),
             json.dumps([{"id": "local_evasion_rating_%"}, {"id": "base_maximum_mana"}]), 1),
            ("res_f1", "Fire T1", "FireRes1", "suffix", "item", 10,
             json.dumps([{"tag": "helmet", "weight": 1000}]),
             json.dumps([{"id": "base_fire_damage_resistance_%"}]), 1),
            ("res_c1", "Cold T1", "ColdRes1", "suffix", "item", 10,
             json.dumps([{"tag": "helmet", "weight": 1000}]),
             json.dumps([{"id": "base_cold_damage_resistance_%"}]), 1),
        ]
        conn.executemany(
            """
            INSERT INTO repoe_mods (mod_id, name, mod_group, generation_type, domain, required_level, spawn_weights_json, stats_json, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            mods,
        )
    return cat


def test_repoe_target_families_deduplicated(tmp_path: Path) -> None:
    cat = _build_temp_catalog(tmp_path)
    fams = cat.list_target_families("Helmets", "Hunter Hood", ilvl=43)
    labels = [f["label"] for f in fams]

    # 5 тиров Life и 3 тира Evasion должны схлопнуться строго в 1 чип на семейство
    assert labels.count("Maximum Life") == 1
    assert labels.count("Flat Evasion") == 1
    assert any("(Hybrid)" in lbl for lbl in labels)

    life_fam = next(f for f in fams if f["label"] == "Maximum Life")
    assert life_fam["tiers_available"] == 5
    assert life_fam["weight"] == 5000


def test_one_shot_scarlet_hide_is_per_base_not_same_item_spam(tmp_path: Path) -> None:
    cat = _build_temp_catalog(tmp_path)
    market = FakeMarketLookup({"Scarlet Hide": 1.0, "Omen of Whittling": 275.0, "Omen of Light": 925.0})
    gb = CraftGuidebook(cat, CostResolver(market))

    proj = {
        "name": "Sorrow Halo",
        "base_type": "Hunter Hood",
        "item_class": "Helmets",
        "item_level": 43,
        "mode": "controlled_gamble",
        "playbook_key": "forgemark_sub64",
        "budget_limit_ex": 30.0,
        "base_cost_ex": 4.0,
        "sunk_cost_ex": 0.0,
        "target_sell_ex": 40.0,
        "residual_miss_ex": 0.0,
        "target_groups": ["max_life"],
        "latest_step": None,
    }
    res = gb.build_guidebook(proj, step_material_key="scarlet_hide")

    assert res["repeatability"] == Repeatability.ONE_SHOT.value
    assert res["attempt_scope"] == "PER_BASE"
    assert res["unit_attempt_cost_ex"] == 5.0  # 4 Ex база + 1 Ex Scarlet Hide
    assert res["max_rolls_in_budget"] == 6     # 30 / 5 = 6 баз, а не 30 кликов по 1 шлему
    assert res["ladder"][0]["unit_label"] == "База #1"

    tiers = {t["tier"]: t for t in res["goal_tiers"]}
    assert set(tiers.keys()) == {"OKUP", "BIG_WIN", "MAX_WIN"}
    assert tiers["OKUP"]["locked"] is False
    assert tiers["MAX_WIN"]["locked"] is True  # ilvl 43 < 65 -> Макс Вин заблокирован


def test_chaos_spam_on_fractured_is_same_item(tmp_path: Path) -> None:
    cat = _build_temp_catalog(tmp_path)
    market = FakeMarketLookup({"Chaos Orb": 6.0, "Omen of Whittling": 275.0, "Omen of Light": 925.0})
    gb = CraftGuidebook(cat, CostResolver(market))

    proj = {
        "name": "Endgame Helm",
        "base_type": "Hunter Hood",
        "item_class": "Helmets",
        "item_level": 82,
        "mode": "controlled_gamble",
        "playbook_key": "fractured_chaos_spam",
        "budget_limit_ex": 60.0,
        "base_cost_ex": 20.0,
        "sunk_cost_ex": 20.0,
        "target_sell_ex": 120.0,
        "residual_miss_ex": 15.0,
        "target_groups": ["max_life"],
        "latest_step": None,
    }
    res = gb.build_guidebook(proj, step_material_key="chaos")
    assert res["repeatability"] == Repeatability.REPEATABLE_SPAM.value
    assert res["attempt_scope"] == "SAME_ITEM"
    assert res["unit_attempt_cost_ex"] == 6.0  # база уже куплена, платим только за Chaos
    assert res["ladder"][0]["unit_label"] == "Прокид #1"


def test_parser_handles_hybrid_and_requires() -> None:
    raw = """Item Class: Helmets
Rarity: Rare
Sorrow Halo
Hunter Hood
--------
Item Level: 43
--------
Requires: Level 38, 40 Dex
--------
{ Prefix Modifier "Blurred" (Tier: 5) — Defences, Evasion, Mana }
20(14-20)% increased Evasion Rating
+10(9-16) to maximum Mana
{ Suffix Modifier "of the Walrus" (Tier: 6) — Elemental, Cold, Resistance }
+19(16-20)% to Cold Resistance
"""
    item = parse_item_text(raw)
    assert item.prefix_count == 1
    assert item.suffix_count == 1
    assert not any("Requires" in m.text for m in item.mods)
    hybrids = [m for m in item.mods if m.is_hybrid_part]
    assert len(hybrids) == 1
    assert "maximum Mana" in hybrids[0].text
    assert hybrids[0].slot == "prefix"


def test_magic_item_base_lookup_strips_affixes(tmp_path: Path) -> None:
    cat = _build_temp_catalog(tmp_path)
    info = cat.get_base_info("Stallion's Hunter Hood of the Fox", "Helmets")
    assert info["source"] == "repoe"
    assert info["name"] == "Hunter Hood"
    fams = cat.list_target_families("Helmets", "Stallion's Hunter Hood of the Fox", ilvl=44)
    assert any(f["label"] == "Maximum Life" for f in fams)


def test_legality_blocks_regal_on_rare_and_enforces_1_0_rules() -> None:
    from companion.domain.crafting.legality import evaluate_legality, infer_spent_material

    magic_raw = """Item Class: Boots
Rarity: Magic
Stallion's Lizardscale Boots
--------
Item Level: 44
--------
{ Prefix Modifier "Stallion's" (Tier: 4) }
20% increased Movement Speed
"""
    rare_raw = """Item Class: Boots
Rarity: Rare
Pain Stride
Lizardscale Boots
--------
Item Level: 44
--------
{ Prefix Modifier "Stallion's" (Tier: 4) }
20% increased Movement Speed
{ Prefix Modifier "Vigorous" (Tier: 8) }
+30 to maximum Life
{ Suffix Modifier "of the Walrus" (Tier: 5) }
+22% to Cold Resistance
{ Suffix Modifier "of the Whale" (Tier: 7) }
+55 to Stun Threshold
"""
    magic_item = parse_item_text(magic_raw)
    rare_item = parse_item_text(rare_raw)

    assert evaluate_legality(magic_item, "regal")[0] is True
    assert evaluate_legality(magic_item, "augment")[0] is True
    assert evaluate_legality(magic_item, "scarlet_hide")[0] is False

    assert evaluate_legality(rare_item, "regal")[0] is False
    assert evaluate_legality(rare_item, "transmute")[0] is False
    assert evaluate_legality(rare_item, "scarlet_hide")[0] is True
    assert evaluate_legality(rare_item, "gnawed_rib")[0] is True
    assert evaluate_legality(rare_item, "bloodvial_eldra")[0] is False  # ilvl 44 < 65
    assert evaluate_legality(rare_item, "vaal", is_equipped=True)[0] is False

    inferred_key, _ = infer_spent_material(magic_item, rare_item)
    assert inferred_key == "alchemy" or inferred_key == "regal"


def test_inventory_live_rate_override_and_project_lock_rollback(tmp_path: Path) -> None:
    from companion.storage.craft_projects import CraftProjectsStore, can_attach_scan_to_locked
    from companion.storage.inventory import InventoryStore, parse_stack_size

    inv = InventoryStore(tmp_path / "inv.db")
    qty, mx = parse_stack_size("Item Class: Stackable Currency\nRarity: Currency\nExalted Orb\n--------\nStack Size: 16/20\n")
    assert qty == 16 and mx == 20

    inv.upsert_stock("Exalted Orb", 16)
    inv.set_rate_overrides(divine_ex=196.0, chaos_ex=6.6)
    market = FakeMarketLookup({"Divine Orb": 157.0, "Chaos Orb": 6.0, "Omen of Light": 900.0, "Exalted Orb": 1.0})
    resolver = CostResolver(market, inventory=inv)

    assert resolver.resolve_key("divine")["price_ex"] == 196.0
    assert resolver.resolve_key("chaos")["price_ex"] == 6.6
    assert resolver.resolve_key("exalted")["in_stock"] == 16
    assert resolver.resolve_key("omen_light")["price_ex"] > 1100.0  # пересчитан пропорционально live Div

    pstore = CraftProjectsStore(tmp_path / "proj.db")
    s0 = {
        "content_hash": "h0",
        "name": "Stallion's Lizardscale Boots",
        "base_type": "Lizardscale Boots",
        "item_class": "Boots",
        "item_level": 44,
        "parsed": {"name": "Stallion's Lizardscale Boots", "mods": [{"text": "20% increased Movement Speed"}]},
    }
    s1 = {
        "content_hash": "h1",
        "name": "Pain Stride",
        "base_type": "Lizardscale Boots",
        "item_class": "Boots",
        "item_level": 44,
        "parsed": {"name": "Pain Stride", "mods": [{"text": "20% increased Movement Speed"}, {"text": "+22% to Cold Resistance"}]},
    }
    proj = pstore.create_project(s0, char_id=1, mode="own_stock", lock_on_create=True)
    assert proj["is_locked"] is True

    # Даже после смены имени Magic -> Rare залоченный проект принимает скан
    ok, _ = can_attach_scan_to_locked(proj, s1)
    assert ok is True

    after_step = pstore.add_step(proj["project_id"], s1, "Авто: Regal Orb", "regal", 0.5, 250)
    assert after_step is not None and after_step["steps_count"] == 1
    assert after_step["name"] == "Pain Stride"

    # Откат шага при миссклике восстанавливает имя и затраты
    rolled = pstore.delete_step(proj["project_id"], after_step["latest_step"]["step_id"])
    assert rolled is not None and rolled["steps_count"] == 0
    assert rolled["sunk_cost_ex"] == 0.0
    assert rolled["name"] == "Stallion's Lizardscale Boots"