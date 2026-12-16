from __future__ import annotations

from pathlib import Path

from companion.domain.stats import compute_build_health, compute_calibration_offsets
from companion.storage.characters import CharacterStore


def test_res_calibration_persists_across_act_and_gear_changes(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "chars.db")
    ch = store.upsert_character(
        name="DAUNSTARSHII",
        class_name="Assassin",
        archetype="shadow_blade_of_night_assassin",
        level=51,
        campaign_stage="act_4",
        activate=True,
    )
    ch = store.pin_equipped_slot(
        ch["char_id"],
        "belt",
        {"name": "Midnight Braid", "item_level": 41, "stats": {"fire_res": 12, "cold_res": 12, "lightning_res": 12, "chaos_res": 0}},
    )
    ch = store.pin_equipped_slot(
        ch["char_id"],
        "boots",
        {"name": "Gamblesprint", "item_level": 50, "stats": {"fire_res": 0, "cold_res": 0, "lightning_res": 15, "chaos_res": 0}},
    )
    assert ch is not None

    # Без калибровки в Акте 4 (-30%): Fire = 12-30 = -18, Light = 27-30 = -3
    before = compute_build_health(ch)
    assert before["net"]["fire_res"] == -18
    assert before["net"]["lightning_res"] == -3

    # Вбиваем реальные цифры из окна (C): Fire 28, Cold 32, Light 7, Chaos 0
    offsets = compute_calibration_offsets(ch, in_game_fire=28, in_game_cold=32, in_game_lightning=7, in_game_chaos=0)
    assert offsets["lightning_res"] == 10  # ровно квест Акта 2 (+10%)

    ch = store.update_res_offsets(ch["char_id"], offsets)
    assert ch is not None
    after = compute_build_health(ch)
    assert after["calibrated"] is True
    assert after["net"]["fire_res"] == 28
    assert after["net"]["cold_res"] == 32
    assert after["net"]["lightning_res"] == 7
    assert after["net"]["chaos_res"] == 0

    # При переходе в Акт 5 (-40%) калибровка сохраняется, и стихийные резы ровно проседают на -10%, а Chaos не меняется
    ch["campaign_stage"] = "act_5"
    act5 = compute_build_health(ch)
    assert act5["net"]["fire_res"] == 18
    assert act5["net"]["lightning_res"] == -3
    assert act5["net"]["chaos_res"] == 0


def test_sceptre_default_spirit_is_not_craft_base(tmp_path: Path) -> None:
    from companion.domain.crafting.catalog import CraftCatalog
    from companion.domain.crafting.costs import CostResolver
    from companion.domain.crafting.guidebook import CraftGuidebook
    from companion.domain.scorer import ItemScorer
    from companion.ingest.item_parser import parse_item_text
    from companion.storage.market_cache import LocalStore

    store = LocalStore(tmp_path / "m.db")
    gb = CraftGuidebook(CraftCatalog(tmp_path / "repoe"), CostResolver(store))
    scorer = ItemScorer(store, craft_planner=gb)

    raw_sceptre = """Item Class: Sceptres
Rarity: Magic
Icy Stoic Sceptre of the Hydra
--------
Spirit: 100
--------
Item Level: 51
--------
{ Prefix Modifier "Icy" (Tier: 6) }
Adds 4 to 8 Cold Damage
"""
    item = parse_item_text(raw_sceptre)
    res = scorer.evaluate(
        item,
        active_char={"name": "DAUNSTARSHII", "level": 51, "campaign_stage": "act_4", "archetype": "shadow_blade_of_night_assassin", "equipped": {}},
    )
    assert res["verdict"] != "CRAFT_BASE"