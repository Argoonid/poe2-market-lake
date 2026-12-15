from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from companion.paths import CATALOG_DB_PATH

CLASS_NORMALIZE_MAP: dict[str, str] = {
    "dagger": "daggers", "daggers": "daggers",
    "claw": "claws", "claws": "claws",
    "one hand sword": "one hand swords", "one hand swords": "one hand swords",
    "two hand sword": "two hand swords", "two hand swords": "two hand swords",
    "one hand axe": "one hand axes", "one hand axes": "one hand axes",
    "two hand axe": "two hand axes", "two hand axes": "two hand axes",
    "one hand mace": "one hand maces", "one hand maces": "one hand maces",
    "two hand mace": "two hand maces", "two hand maces": "two hand maces",
    "bow": "bows", "bows": "bows",
    "crossbow": "crossbows", "crossbows": "crossbows",
    "quarterstaff": "quarterstaves", "quarterstaves": "quarterstaves",
    "staff": "staves", "staves": "staves",
    "wand": "wands", "wands": "wands",
    "sceptre": "sceptres", "sceptres": "sceptres",
    "spear": "spears", "spears": "spears",
    "flail": "flails", "flails": "flails",
    "trap": "traps", "traps": "traps",
    "shield": "shields", "shields": "shields",
    "buckler": "bucklers", "bucklers": "bucklers",
    "focus": "foci", "foci": "foci",
    "quiver": "quivers", "quivers": "quivers",
    "helmet": "helmets", "helmets": "helmets",
    "body armour": "body armours", "body armours": "body armours",
    "glove": "gloves", "gloves": "gloves",
    "boot": "boots", "boots": "boots",
    "amulet": "amulets", "amulets": "amulets",
    "ring": "rings", "rings": "rings",
    "belt": "belts", "belts": "belts",
}

ACTIVE_ITEM_CLASSES: set[str] = set(CLASS_NORMALIZE_MAP.values())
META_REFORGE_CLASSES: set[str] = {
    "daggers", "two hand swords", "two hand axes", "quarterstaves", "bows",
    "wands", "sceptres", "boots", "body armours", "amulets", "rings", "belts", "gloves",
}

FALLBACK_BREAKPOINTS: dict[str, dict[str, Any]] = {
    "daggers": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 12, "suffix_pool": 14},
    "two hand swords": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 12, "suffix_pool": 13},
    "quarterstaves": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 13, "suffix_pool": 14},
    "bows": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 12, "suffix_pool": 13},
    "boots": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 10, "suffix_pool": 12},
    "body armours": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 11, "suffix_pool": 13},
    "gloves": {"t1_ilvl": 81, "good_ilvl": 75, "prefix_pool": 12, "suffix_pool": 13},
    "helmets": {"t1_ilvl": 81, "good_ilvl": 75, "prefix_pool": 11, "suffix_pool": 13},
    "amulets": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 14, "suffix_pool": 15},
    "rings": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 14, "suffix_pool": 15},
    "belts": {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 9, "suffix_pool": 12},
}

# (needle в stat_id, канонический ключ семейства, человекочитаемое имя)
STAT_FAMILY_RULES: list[tuple[str, str, str]] = [
    ("movement_velocity", "movement_speed", "Movement Speed"),
    ("maximum_life", "max_life", "Maximum Life"),
    ("maximum_mana", "max_mana", "Maximum Mana"),
    ("energy_shield_%", "pct_es", "% Energy Shield"),
    ("maximum_energy_shield", "flat_es", "Flat Energy Shield"),
    ("evasion_rating_%", "pct_evasion", "% Evasion"),
    ("base_evasion_rating", "flat_evasion", "Flat Evasion"),
    ("physical_damage_reduction_rating_%", "pct_armour", "% Armour"),
    ("base_physical_damage_reduction", "flat_armour", "Flat Armour"),
    ("resist_all_elements", "all_ele_res", "All Elemental Res"),
    ("fire_damage_resistance", "fire_res", "Fire Resistance"),
    ("cold_damage_resistance", "cold_res", "Cold Resistance"),
    ("lightning_damage_resistance", "light_res", "Lightning Resistance"),
    ("chaos_damage_resistance", "chaos_res", "Chaos Resistance"),
    ("local_physical_damage_%", "pct_phys", "% Physical Damage"),
    ("local_minimum_added_physical", "flat_phys", "Flat Physical"),
    ("local_minimum_added_fire", "flat_fire", "Flat Fire"),
    ("local_minimum_added_cold", "flat_cold", "Flat Cold"),
    ("local_minimum_added_lightning", "flat_lightning", "Flat Lightning"),
    ("local_minimum_added_chaos", "flat_chaos", "Flat Chaos"),
    ("attack_speed", "attack_speed", "Attack Speed"),
    ("cast_speed", "cast_speed", "Cast Speed"),
    ("accuracy_rating", "accuracy", "Accuracy"),
    ("critical_strike_chance", "crit_chance", "Crit Chance"),
    ("critical_strike_multiplier", "crit_damage", "Crit Damage"),
    ("skill_level", "skill_levels", "+Skill Levels"),
    ("spirit", "spirit", "Spirit"),
    ("item_found_rarity", "item_rarity", "Item Rarity"),
    ("additional_all_attributes", "all_attrs", "All Attributes"),
    ("additional_strength", "strength", "Strength"),
    ("additional_dexterity", "dexterity", "Dexterity"),
    ("additional_intelligence", "intelligence", "Intelligence"),
    ("life_regeneration", "life_regen", "Life Regen"),
    ("stun_threshold", "stun_threshold", "Stun Threshold"),
]

CATALOG_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS catalog_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repoe_base_items (
    base_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_lower TEXT NOT NULL,
    item_class TEXT NOT NULL,
    item_class_lower TEXT NOT NULL,
    drop_level INTEGER NOT NULL DEFAULT 1,
    tags_json TEXT NOT NULL DEFAULT '[]',
    properties_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS ix_repoe_base_name ON repoe_base_items(name_lower);
CREATE INDEX IF NOT EXISTS ix_repoe_base_class ON repoe_base_items(item_class_lower, is_active);

CREATE TABLE IF NOT EXISTS repoe_mods (
    mod_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mod_group TEXT NOT NULL,
    generation_type TEXT NOT NULL,
    domain TEXT NOT NULL,
    required_level INTEGER NOT NULL DEFAULT 1,
    spawn_weights_json TEXT NOT NULL DEFAULT '[]',
    stats_json TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS ix_repoe_mods_gen_lvl ON repoe_mods(generation_type, required_level, is_active);
"""


def normalize_item_class(raw: str) -> str:
    low = raw.strip().lower()
    return CLASS_NORMALIZE_MAP.get(low, low)


def canonicalize_mod_family(mod_group: str, stats_json: str) -> tuple[str, str]:
    """
    Схлопывает отдельные тиры RePoE (IncreasedLife1..11, Accuracy1..5) в единое семейство модов.
    Гибриды (2+ разных стата) выделяются в отдельное семейство (напр. '% Evasion + Maximum Mana (Hybrid)').
    """
    try:
        stats = json.loads(stats_json or "[]")
    except ValueError:
        stats = []

    matched_keys: list[str] = []
    matched_labels: list[str] = []
    for s in stats:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").lower()
        for needle, fam_key, fam_label in STAT_FAMILY_RULES:
            if needle in sid:
                if fam_key not in matched_keys:
                    matched_keys.append(fam_key)
                    matched_labels.append(fam_label)
                break

    if len(matched_keys) == 1:
        return matched_keys[0], matched_labels[0]
    if len(matched_keys) >= 2:
        paired = sorted(zip(matched_keys, matched_labels), key=lambda x: x[0])
        h_key = "hyb_" + "_".join(k for k, _ in paired[:2])
        h_lbl = " + ".join(lbl for _, lbl in paired[:2]) + " (Hybrid)"
        return h_key, h_lbl

    # Fallback: срезаем хвостовые номера тиров из mod_group
    stripped = re.sub(r"[_\s]*\d+$", "", mod_group).strip() or mod_group
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", stripped).replace("_", " ").strip()
    return f"grp_{stripped.lower()}", spaced[:42]


class CraftCatalog:
    """Доступ к локальному дампу RePoE PoE 2 с канонической дедупликацией семейств модов."""

    def __init__(self, db_path: Path = CATALOG_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(CATALOG_SCHEMA_SQL)
            rows = conn.execute(
                "SELECT base_id, item_class_lower, is_active FROM repoe_base_items"
            ).fetchall()
            fixes: list[tuple[int, str, str]] = []
            for r in rows:
                norm = normalize_item_class(r["item_class_lower"])
                desired = 1 if norm in ACTIVE_ITEM_CLASSES else 0
                if int(r["is_active"]) != desired or r["item_class_lower"] != norm:
                    fixes.append((desired, norm, r["base_id"]))
            if fixes:
                conn.executemany(
                    "UPDATE repoe_base_items SET is_active = ?, item_class_lower = ? WHERE base_id = ?",
                    fixes,
                )

    def get_status(self) -> dict[str, Any]:
        with self._connect() as conn:
            meta = {
                r["key"]: r["value"]
                for r in conn.execute("SELECT key, value FROM catalog_meta").fetchall()
            }
            base_total = conn.execute("SELECT COUNT(*) FROM repoe_base_items").fetchone()[0]
            base_active = conn.execute("SELECT COUNT(*) FROM repoe_base_items WHERE is_active = 1").fetchone()[0]
            mods_total = conn.execute("SELECT COUNT(*) FROM repoe_mods").fetchone()[0]
            mods_active = conn.execute("SELECT COUNT(*) FROM repoe_mods WHERE is_active = 1").fetchone()[0]

        has_repoe = base_active > 0 and mods_active > 0
        return {
            "mode": "RePoE Live" if has_repoe else "Built-in 1.0 Core",
            "has_repoe": has_repoe,
            "bases_active": int(base_active),
            "bases_total": int(base_total),
            "mods_active": int(mods_active),
            "mods_total": int(mods_total),
            "imported_at": meta.get("imported_at"),
            "source_url": meta.get("source_url"),
        }

    def is_class_active(self, item_class: str) -> bool:
        return normalize_item_class(item_class) in ACTIVE_ITEM_CLASSES

    def is_reforge_eligible_class(self, item_class: str) -> bool:
        return normalize_item_class(item_class) in META_REFORGE_CLASSES

    def get_base_info(self, base_type: str | None, item_class: str) -> dict[str, Any]:
        cls_norm = normalize_item_class(item_class)
        fb = FALLBACK_BREAKPOINTS.get(
            cls_norm, {"t1_ilvl": 82, "good_ilvl": 75, "prefix_pool": 12, "suffix_pool": 13}
        )
        base_row: dict[str, Any] | None = None
        if base_type:
            clean_base = base_type.strip().lower()
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM repoe_base_items WHERE name_lower = ? LIMIT 1",
                    (clean_base,),
                ).fetchone()
                if row is None:
                    candidates = conn.execute(
                        "SELECT * FROM repoe_base_items WHERE item_class_lower = ? ORDER BY length(name_lower) DESC",
                        (cls_norm,),
                    ).fetchall()
                    for cand in candidates:
                        cname = cand["name_lower"]
                        if cname and cname in clean_base:
                            row = cand
                            break
                if row is not None:
                    base_row = dict(row)

        if base_row:
            return {
                "source": "repoe",
                "name": base_row["name"],
                "item_class": base_row["item_class"],
                "drop_level": int(base_row["drop_level"]),
                "tags": json.loads(base_row["tags_json"] or "[]"),
                "t1_ilvl": fb["t1_ilvl"],
                "good_ilvl": fb["good_ilvl"],
                "prefix_pool": fb["prefix_pool"],
                "suffix_pool": fb["suffix_pool"],
            }

        return {
            "source": "builtin_1_0",
            "name": base_type or item_class,
            "item_class": item_class,
            "drop_level": 1,
            "tags": [],
            "t1_ilvl": fb["t1_ilvl"],
            "good_ilvl": fb["good_ilvl"],
            "prefix_pool": fb["prefix_pool"],
            "suffix_pool": fb["suffix_pool"],
        }

    def list_target_families(
        self,
        item_class: str,
        base_type: str | None,
        ilvl: int,
    ) -> list[dict[str, Any]]:
        """Возвращает дедуплицированные семейства префиксов/суффиксов из RePoE для базы и ilvl."""
        base = self.get_base_info(base_type, item_class)
        tags = set(base.get("tags") or [])
        if not tags or base["source"] != "repoe":
            return []

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT mod_group, generation_type, required_level, spawn_weights_json, stats_json
                FROM repoe_mods
                WHERE generation_type IN ('prefix', 'suffix')
                  AND required_level <= ?
                  AND is_active = 1
                """,
                (max(1, ilvl),),
            ).fetchall()

        families: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            sw = json.loads(r["spawn_weights_json"] or "[]")
            matched_w = 0
            for entry in sw:
                tag = entry.get("tag")
                w = int(entry.get("weight") or 0)
                if tag in tags or tag == "default":
                    matched_w = w
                    break
            if matched_w <= 0:
                continue

            fam_key, fam_label = canonicalize_mod_family(r["mod_group"], r["stats_json"])
            key = (r["generation_type"], fam_key)
            if key not in families:
                families[key] = {
                    "family_key": fam_key,
                    "group": fam_key,  # совместимость со старым полем UI
                    "slot": r["generation_type"],
                    "label": fam_label,
                    "weight": 0,
                    "tiers_available": 0,
                    "max_req_lvl": 0,
                }
            fam = families[key]
            fam["weight"] += matched_w
            fam["tiers_available"] += 1
            fam["max_req_lvl"] = max(fam["max_req_lvl"], int(r["required_level"]))

        result = list(families.values())
        result.sort(key=lambda x: (x["slot"], x["label"].endswith("(Hybrid)"), -x["tiers_available"], x["label"]))
        return result

    def estimate_hit_probability(
        self,
        item_class: str,
        base_type: str | None,
        ilvl: int,
        slot_kind: str,
        target_hits_in_pool: int = 2,
        occupied_in_slot: int = 0,
        target_families: list[str] | None = None,
    ) -> tuple[float, str]:
        families = self.list_target_families(item_class, base_type, ilvl)
        if families:
            slot_fams = (
                [f for f in families if f["slot"] == slot_kind]
                if slot_kind in {"prefix", "suffix"}
                else families
            )
            if target_families:
                wanted = set(target_families)
                hit_w = sum(f["weight"] for f in slot_fams if f["family_key"] in wanted)
                total_w = sum(f["weight"] for f in slot_fams)
                if total_w > 0 and hit_w > 0:
                    discount = max(0.55, 1.0 - (occupied_in_slot * 0.08))
                    prob = min(0.90, max(0.02, hit_w / (total_w * discount)))
                    return round(prob, 4), "repoe_targets"

            if len(slot_fams) >= 4:
                remaining = max(3, len(slot_fams) - occupied_in_slot)
                prob = min(0.75, max(0.05, target_hits_in_pool / remaining))
                return round(prob, 4), "repoe_pool"

        base = self.get_base_info(base_type, item_class)
        pool_size = int(base["prefix_pool"] if slot_kind == "prefix" else base["suffix_pool"])
        remaining = max(3, pool_size - occupied_in_slot)
        prob = min(0.75, max(0.05, target_hits_in_pool / remaining))
        return round(prob, 4), "pool_est"