from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from companion.domain.crafting.guidebook import CraftGuidebook
from companion.domain.stats import (
    RE_ROLL_RANGE,
    compute_build_health,
    compute_stat_diff,
    extract_item_stats,
)
from companion.ingest.item_parser import ParsedItem, ParsedMod
from companion.paths import OPS_LOG_PATH
from companion.storage.market_cache import LocalStore

STAT_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("phys_pct", "% Phys Damage", re.compile(r"(\d+)%\s+increased Physical Damage", re.I)),
    ("flat_phys", "Flat Phys", re.compile(r"Adds (\d+) to (\d+) Physical Damage", re.I)),
    ("flat_damage_to_attacks", "Flat Elemental", re.compile(r"Adds (\d+) to (\d+) (?:Fire|Cold|Lightning|Chaos) Damage", re.I)),
    ("attack_speed", "Attack Speed", re.compile(r"(\d+)%\s+increased Attack Speed", re.I)),
    ("cast_speed", "Cast Speed", re.compile(r"(\d+)%\s+increased Cast Speed", re.I)),
    ("spell_damage", "Spell Damage", re.compile(r"(\d+)%\s+increased Spell Damage", re.I)),
    ("crit_chance", "Crit Chance", re.compile(r"(?:\+?[\d.]+%|\d+% increased)\s+Critical (?:Hit|Strike) Chance", re.I)),
    ("crit_damage", "Crit Damage", re.compile(r"\+?(\d+)%\s+to Critical (?:Damage|Strike) Bonus", re.I)),
    ("plus_skill_levels", "+Skill Levels", re.compile(r"\+(\d+)\s+to Level of all .+Skills", re.I)),
    ("spirit", "Spirit", re.compile(r"\+(\d+)\s+to Spirit", re.I)),
    ("movement_speed", "Movement Speed", re.compile(r"(\d+)%\s+increased Movement Speed", re.I)),
    ("life", "Maximum Life", re.compile(r"\+(\d+)\s+to maximum Life", re.I)),
    ("mana", "Maximum Mana", re.compile(r"\+(\d+)\s+to maximum Mana", re.I)),
    ("elemental_resist", "Elemental Resist", re.compile(r"\+(\d+)%\s+to (?:Fire|Cold|Lightning|all Elemental) Resistances?", re.I)),
    ("chaos_resist", "Chaos Resist", re.compile(r"\+(\d+)%\s+to Chaos Resistance", re.I)),
    ("attributes", "Attributes", re.compile(r"\+(\d+)\s+to (?:Strength|Dexterity|Intelligence|all Attributes)", re.I)),
    ("defense_mod", "Defence Mod", re.compile(r"(?:\+\d+\s+to maximum Energy Shield|\d+%\s+increased (?:Armour|Evasion|Energy Shield))", re.I)),
    ("rarity_find", "Item Rarity", re.compile(r"(\d+)%\s+increased Rarity of Items found", re.I)),
]

UNIVERSAL_FALLBACK_WEIGHTS: dict[str, float] = {
    "attributes": 0.45,
    "mana": 0.35,
    "defense_mod": 0.45,
    "spell_damage": 0.50,
    "cast_speed": 0.50,
}

WEAPON_CLASSES_LOW = {
    "daggers", "claws", "one hand swords", "two hand swords", "one hand axes",
    "two hand axes", "one hand maces", "two hand maces", "bows", "crossbows",
    "quarterstaves", "staves", "wands", "sceptres", "spears", "flails", "traps",
}
CASTER_WEAPON_CLASSES_LOW = {"wands", "sceptres", "staves"}
OFFHAND_CLASSES_LOW = {"shields", "bucklers", "foci", "quivers"}

ARMOUR_JEWELRY_SLOT_MAP: dict[str, tuple[str, ...]] = {
    "helmets": ("helmet",),
    "body armours": ("body_armour",),
    "gloves": ("gloves",),
    "boots": ("boots",),
    "amulets": ("amulet",),
    "rings": ("ring_1", "ring_2"),
    "belts": ("belt",),
    "life flasks": ("life_flask",),
    "mana flasks": ("mana_flask",),
    "charms": ("charm_1", "charm_2", "charm_3"),
}

WEAPON_SLOTS: tuple[str, ...] = ("weapon_1", "weapon_2", "weapon_3", "weapon_4")
OFFHAND_SLOTS: tuple[str, ...] = ("weapon_2", "weapon_4")


def get_compatible_slots(item_class: str) -> tuple[str, ...]:
    cls_low = item_class.strip().lower()
    if cls_low in WEAPON_CLASSES_LOW:
        return WEAPON_SLOTS
    if cls_low in OFFHAND_CLASSES_LOW:
        return OFFHAND_SLOTS
    return ARMOUR_JEWELRY_SLOT_MAP.get(cls_low, ())


def suggest_equip_slot(item_class: str, equipped: dict[str, Any]) -> str | None:
    slots = get_compatible_slots(item_class)
    if not slots:
        return None
    for slot in slots:
        if slot not in equipped:
            return slot
    return slots[0]


@dataclass(slots=True)
class ArchetypeProfile:
    archetype: str
    class_name: str
    demand_weight: float
    is_active: bool
    preferred_weapon_classes: list[str] = field(default_factory=list)
    min_aps: float = 1.60
    stat_weights: dict[str, float] = field(default_factory=dict)


class ItemScorer:
    def __init__(
        self,
        store: LocalStore,
        craft_planner: CraftGuidebook | None = None,
        ops_log_path: Path = OPS_LOG_PATH,
    ) -> None:
        self.store = store
        self.craft_planner = craft_planner
        self.ops_log_path = ops_log_path
        self._profiles: dict[str, ArchetypeProfile] = {}
        self._market_weights: dict[str, float] = {}
        self._craft_flags: dict[str, int] = {"forgemark_max_ilvl": 64, "high_base_min_ilvl": 75}
        self.reload_config()

    def reload_config(self) -> dict[str, Any]:
        payload = yaml.safe_load(self.ops_log_path.read_text(encoding="utf-8"))
        profiles: dict[str, ArchetypeProfile] = {}
        market_weights: dict[str, float] = {}

        for raw in payload.get("meta_profiles", []):
            arch = str(raw["archetype"])
            demand = float(raw.get("demand_weight", 1.0))
            is_active = bool(raw.get("is_active", True))
            sw = raw.get("stat_weights", {}) or {}

            pref_weapons: list[str] = []
            min_aps = 1.60
            flat_weights: dict[str, float] = {}

            for key, val in sw.items():
                if key == "preferred_weapon_classes" and isinstance(val, list):
                    pref_weapons = [str(v) for v in val]
                elif key == "craft_flags" and isinstance(val, dict):
                    self._craft_flags["forgemark_max_ilvl"] = int(val.get("forgemark_max_ilvl", 64))
                    self._craft_flags["high_base_min_ilvl"] = int(val.get("high_base_min_ilvl", 75))
                elif isinstance(val, dict):
                    for stat_k, stat_v in val.items():
                        if stat_k == "base_attack_speed_min":
                            min_aps = float(stat_v)
                        elif isinstance(stat_v, (int, float)):
                            flat_weights[stat_k] = float(stat_v)
                            if is_active:
                                weighted = float(stat_v) * demand
                                market_weights[stat_k] = max(market_weights.get(stat_k, 0.0), weighted)

            profiles[arch] = ArchetypeProfile(
                archetype=arch,
                class_name=str(raw.get("class_name", "Unknown")),
                demand_weight=demand,
                is_active=is_active,
                preferred_weapon_classes=pref_weapons,
                min_aps=min_aps,
                stat_weights=flat_weights,
            )

        self._profiles = profiles
        self._market_weights = market_weights
        return {
            "profiles_loaded": len(self._profiles),
            "loaded_weights": len(self._market_weights),
            "craft_flags": self._craft_flags,
        }

    def list_archetypes(self) -> list[dict[str, Any]]:
        return [
            {
                "archetype": p.archetype,
                "class_name": p.class_name,
                "demand_weight": p.demand_weight,
                "preferred_weapon_classes": p.preferred_weapon_classes,
                "is_active": p.is_active,
            }
            for p in self._profiles.values()
        ]

    def compute_item_build_score(
        self,
        item: ParsedItem,
        active_char: dict[str, Any] | None,
    ) -> float:
        profile = self._resolve_char_profile(active_char)
        weights = profile.stat_weights if profile else self._market_weights
        score = 0.0

        for mod in item.mods:
            if mod.kind not in {"explicit", "implicit", "fractured", "desecrated"}:
                continue
            pts, _, _ = self._score_mod(mod, weights, allow_fallback=True)
            if mod.kind == "implicit":
                pts *= 0.65
            score += pts

        if item.spirit and item.spirit > 0:
            if item.item_class.strip().lower() == "sceptres":
                if item.spirit >= 145:
                    score += min(18.0, (item.spirit - 100) * 0.35)
            else:
                score += min(22.0, item.spirit * 0.45)
        if item.evasion and item.energy_shield:
            score += 6.0 * weights.get("evasion_es_hybrid", 0.75)
        if item.attacks_per_second and profile and item.attacks_per_second >= profile.min_aps:
            score += 10.0

        return round(min(score, 100.0), 1)

    def evaluate(
        self,
        item: ParsedItem,
        active_char: dict[str, Any] | None = None,
        budget_ex: float = 30.0,
    ) -> dict[str, Any]:
        market_hit = self.store.lookup_market_exact(
            name=item.name,
            corrupted=item.corrupted,
            base_type=item.base_type,
        )
        if market_hit is not None and (
            item.rarity in {"Currency", "Unique", "Gem"}
            or (item.rarity == "Normal" and market_hit["item_group"] == "exchange")
        ):
            comparison = None
            if item.rarity == "Unique" and active_char:
                build_score = self.compute_item_build_score(item, active_char)
                _, _, comparison = self._evaluate_self_use(
                    item,
                    active_char,
                    self._resolve_char_profile(active_char),
                    int(active_char.get("level") or 30),
                    str(active_char.get("campaign_stage") or "act_3"),
                    build_score,
                )
            return self._build_market_verdict(item, market_hit, comparison)

        return self._evaluate_gear(item, active_char, budget_ex=budget_ex)

    def _build_market_verdict(
        self,
        item: ParsedItem,
        hit: dict[str, Any],
        comparison: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        price_ex = hit.get("price_ex")
        price_div = hit.get("price_div")
        vol_div = hit.get("vol_div")
        listings = hit.get("listing_count")
        sig = hit.get("signal_tag") or "MARKET"
        chg = hit.get("chg_24h_pct")

        reasons = [
            f"Найдено в кэше рынка ({hit['category']}): {price_ex:.2f} Ex / {price_div:.4f} Div"
            if price_ex is not None and price_div is not None
            else f"Найдено в кэше рынка ({hit['category']})"
        ]
        if vol_div is not None:
            chg_txt = f" ({chg:+.1f}%)" if chg is not None else ""
            reasons.append(f"Объём торгов: {vol_div:.1f} Div | Сигнал 24h: {sig}{chg_txt}")
        if listings is not None:
            reasons.append(f"Активных листингов на рынке: {listings}")
        if item.corrupted:
            reasons.append("Предмет Corrupted — проверь имплисит вручную.")

        if price_ex is not None and price_ex >= 20:
            verdict, score = "MARKET_HIGH", min(100.0, 75.0 + min(price_ex / 10.0, 25.0))
        elif price_ex is not None and price_ex >= 3:
            verdict, score = "MARKET_MID", 55.0
        else:
            verdict, score = "MARKET_LOW", 25.0

        summary = (
            f"Рынок: {price_ex:.1f} Ex ({price_div:.3f} Div)"
            if price_ex is not None and price_div is not None
            else "Совпадение в базе рынка"
        )
        return self._pack(
            item, verdict, score, price_ex, price_div, None, summary, reasons,
            icon_url=hit.get("icon_url"), comparison=comparison,
        )

    def _evaluate_gear(
        self,
        item: ParsedItem,
        active_char: dict[str, Any] | None,
        budget_ex: float = 30.0,
    ) -> dict[str, Any]:
        if item.unidentified:
            return self._pack(
                item, "UNIDENTIFIED", 0.0, None, None, None,
                "Нужно опознать (Scroll of Wisdom)",
                ["Предмет не опознан — опознай перед прокликом."],
            )

        reasons: list[str] = []
        market_score = 0.0
        craft_flag: str | None = None
        ilvl = item.item_level or 0
        forgemark_max = self._craft_flags["forgemark_max_ilvl"]
        high_base_min = self._craft_flags["high_base_min_ilvl"]

        char_profile = self._resolve_char_profile(active_char)
        char_level = int(active_char["level"]) if active_char else 30
        char_stage = str(active_char.get("campaign_stage", "act_3")) if active_char else "act_3"
        cls_low = item.item_class.strip().lower()
        is_weapon = cls_low in WEAPON_CLASSES_LOW

        if item.rarity in {"Normal", "Magic"} and ilvl >= high_base_min and not item.corrupted:
            craft_flag = f"HIGH_ILVL_BASE (ilvl {ilvl})"
            market_score += 45.0
            reasons.append(f"Чистая {item.rarity}-база ilvl {ilvl} (>= {high_base_min}) — подходит под крафт.")
            if item.quality >= 15:
                market_score += 15.0
                reasons.append(f"Высокое качество +{item.quality}%.")

        if is_weapon and item.total_dps:
            reasons.append(
                f"Расчётный DPS: {item.total_dps:.1f} (pDPS {item.phys_dps or 0:.1f} / eDPS {item.elem_dps or 0:.1f})."
            )
            if item.total_dps >= 240:
                market_score += 28.0
            elif item.total_dps >= 140:
                market_score += 15.0

        matching_meta_profiles = [
            p for p in self._profiles.values()
            if p.is_active and any(w.lower() == cls_low for w in p.preferred_weapon_classes)
        ]
        if is_weapon and item.attacks_per_second and matching_meta_profiles:
            target_aps = min(p.min_aps for p in matching_meta_profiles)
            if item.attacks_per_second >= target_aps:
                market_score += 16.0
                cls_names = "/".join(sorted({p.class_name for p in matching_meta_profiles}))
                reasons.append(f"Быстрая база ({item.attacks_per_second:.2f} APS >= {target_aps:.2f}) под мету {cls_names}.")

        if item.evasion and item.energy_shield:
            market_score += 8.0 * self._market_weights.get("evasion_es_hybrid", 0.75)
            reasons.append(f"Гибрид EV/ES ({item.evasion} / {item.energy_shield}).")

        if item.spirit and (
            (cls_low != "sceptres" and item.spirit >= 30)
            or (cls_low == "sceptres" and item.spirit >= 145)
        ):
            market_score += 20.0
            reasons.append(f"Высокий Spirit +{item.spirit}.")

        explicit_mods = [m for m in item.mods if m.kind in {"explicit", "fractured", "desecrated"}]
        unique_explicit_cnt = sum(1 for m in explicit_mods if not m.is_hybrid_part)
        high_tier_hits = 0
        strong_mod_count = 0
        matched_labels: list[str] = []

        for mod in explicit_mods:
            m_pts, label, stat_key = self._score_mod(mod, self._market_weights, allow_fallback=False)
            if m_pts > 0:
                market_score += m_pts
                tier_txt = f" [T{mod.tier}]" if mod.tier is not None else ""
                matched_labels.append(f"{label}{tier_txt}")
                if not mod.is_hybrid_part:
                    if mod.tier is not None:
                        if mod.tier <= 3:
                            high_tier_hits += 1
                        if mod.tier <= 4:
                            strong_mod_count += 1
                    elif m_pts >= 14.0:
                        strong_mod_count += 1

        if matched_labels:
            reasons.append("Ценные аффиксы: " + ", ".join(matched_labels[:6]))

        item_stats = extract_item_stats(item)
        eff_spirit_anchor = (
            int(item_stats.get("spirit") or 0)
            if cls_low != "sceptres"
            else (int(item.spirit or 0) - 100 if (item.spirit or 0) >= 145 else 0)
        )
        has_anchor_mod = (
            any("+Skill Levels" in lbl for lbl in matched_labels)
            or eff_spirit_anchor >= 25
            or int(item_stats.get("movement_speed") or 0) >= 25
            or (is_weapon and bool(item.total_dps) and item.total_dps >= 135)
        )

        # Проверка нишевых эндгейм-сапог без MS (stat-stacker / Blink / high-ES)
        niche_no_ms_boots = False
        if cls_low == "boots" and int(item_stats.get("movement_speed") or 0) == 0:
            total_res = (
                int(item_stats.get("fire_res") or 0)
                + int(item_stats.get("cold_res") or 0)
                + int(item_stats.get("lightning_res") or 0)
                + int(item_stats.get("chaos_res") or 0)
            )
            if ilvl >= 65 and high_tier_hits >= 3 and (total_res >= 70 or (item.energy_shield or 0) >= 160):
                niche_no_ms_boots = True
                reasons.append(
                    "Нишевые сапоги без MS, но с 3+ тирами T1–T3 (ES/резисты) — есть спрос у Blink / stat-stacker билдов, проверь trade2."
                )

        open_info = self._analyze_open_slots(item, unique_explicit_cnt)
        if open_info:
            reasons.append(open_info["note"])
        if item.fractured:
            reasons.append("Предмет уже Fractured — проверь, зафиксирован ли ключевой стат.")

        if (
            item.rarity == "Rare"
            and 36 <= ilvl <= forgemark_max
            and not item.corrupted
            and not item.fractured
            and (strong_mod_count >= 2 or (has_anchor_mod and strong_mod_count >= 1))
        ):
            craft_flag = f"BASIC_FORGEMARK (ilvl {ilvl} <= {forgemark_max})"
            market_score += 10.0

        if (
            item.rarity == "Rare"
            and ilvl > forgemark_max
            and not item.corrupted
            and open_info
            and open_info["has_open"]
            and strong_mod_count >= 2
        ):
            craft_flag = f"OPEN_SLOT_ENDGAME (ilvl {ilvl})"
            market_score += 12.0

        build_score = self.compute_item_build_score(item, active_char)
        self_use_hit, self_use_note, comparison = self._evaluate_self_use(
            item=item,
            active_char=active_char,
            char_profile=char_profile,
            char_level=char_level,
            char_stage=char_stage,
            build_score=build_score,
        )
        if self_use_note:
            reasons.insert(0, self_use_note)

        craft_plan = (
            self.craft_planner.build_plan(
                item=item,
                active_char=active_char,
                budget_ex=budget_ex,
                strong_mod_count=strong_mod_count,
                high_tier_hits=high_tier_hits,
                has_anchor_mod=has_anchor_mod,
            )
            if self.craft_planner is not None
            else None
        )

        quick_flip_hit, quick_flip_note = self._detect_quick_flip(
            item=item,
            item_stats=item_stats,
            matched_labels=matched_labels,
            high_tier_hits=high_tier_hits,
            char_level=char_level,
            char_stage=char_stage,
            market_score=market_score,
        )
        if quick_flip_note:
            reasons.append(quick_flip_note)

        if item.rarity == "Rare" and 0 < ilvl < 45:
            market_score *= 0.72

        final_score = round(min(max(market_score, build_score if self_use_hit else 0.0), 100.0), 1)
        is_craft_base = bool(
            craft_plan and craft_plan.get("is_craft_base") and craft_plan.get("branches")
        )
        is_reforge_3to1 = bool(craft_plan and craft_plan.get("is_reforge_3to1"))

        if market_score >= 68:
            verdict = "HIGH_VALUE"
            summary = "Высокий потенциал (эндгейм/топ-роллы) — проверить аналоги на trade2"
        elif self_use_hit and ilvl < 65:
            verdict = "SELF_USE"
            summary = self_use_note or f"Апгрейд на персонажа ({char_profile.class_name if char_profile else 'Main'})"
        elif is_craft_base:
            verdict = "CRAFT_BASE"
            top_branch = craft_plan["branches"][0]["title"] if craft_plan and craft_plan.get("branches") else (craft_flag or "Крафт-база")
            summary = f"Крафт-база: {top_branch}"
        elif self_use_hit:
            verdict = "SELF_USE"
            summary = self_use_note or f"Апгрейд на персонажа ({char_profile.class_name if char_profile else 'Main'})"
        elif quick_flip_hit:
            verdict = "QUICK_FLIP"
            summary = quick_flip_note or "Ликвидный лот на быструю продажу (2–15 Ex)"
        elif niche_no_ms_boots:
            verdict = "PRICECHECK"
            summary = "Нишевые сапоги без MS (T1–T3 ES/Res под Blink / stat-stacker) — проверь trade2"
        elif market_score >= 44:
            verdict = "PRICECHECK"
            summary = "Средний рыночный потенциал — проверить аналоги"
        elif is_reforge_3to1:
            verdict = "REFORGE_3TO1"
            summary = f"3-к-1 на станке Акта 3 (база ilvl {ilvl} — копи 3 шт. вместо вендора)"
        elif (item.sockets > 0 or item.quality > 0) and item.rarity in {"Normal", "Magic", "Rare"}:
            verdict = "SALVAGE"
            parts = []
            if item.sockets > 0:
                parts.append(f"{item.sockets} сокет(а) -> Artificer's Shards")
            if item.quality > 0:
                parts.append(f"Quality +{item.quality}% -> Whetstone/Scrap (стабильные Ex в кампании)")
            summary = "На станок разбора (Salvage): " + ", ".join(parts)
            reasons.append("Выгоднее разобрать на Salvage Bench, чем нести вендору.")
        elif item.rarity == "Rare":
            verdict = "DISENCHANT"
            summary = "Распылить (Disenchant -> Regal Shards) или вендору за золото"
        else:
            verdict = "VENDOR"
            summary = "Мусор — оставить на полу или вендору за золото"

        if not reasons:
            reasons.append("Нет совпадений со статами активных профилей меты.")

        return self._pack(
            item, verdict, final_score, None, None, craft_flag, summary, reasons,
            comparison=comparison, craft_plan=craft_plan,
        )

    def _detect_quick_flip(
        self,
        item: ParsedItem,
        item_stats: dict[str, float | int],
        matched_labels: list[str],
        high_tier_hits: int,
        char_level: int,
        char_stage: str,
        market_score: float,
    ) -> tuple[bool, str | None]:
        ilvl = item.item_level or 0
        cls_low = item.item_class.strip().lower()
        in_endgame = char_stage == "endgame" or char_level >= 65
        ms = int(item_stats.get("movement_speed") or 0)
        spirit = int(item_stats.get("spirit") or 0)
        life = int(item_stats.get("life") or 0)
        total_res = (
            int(item_stats.get("fire_res") or 0)
            + int(item_stats.get("cold_res") or 0)
            + int(item_stats.get("lightning_res") or 0)
            + int(item_stats.get("chaos_res") or 0)
        )

        # Ботинки с MS + выживаемостью — самый стабильный товар в обеих фазах
        if cls_low == "boots":
            min_ms = 30 if in_endgame else 20
            if ms >= min_ms and (life >= 40 or total_res >= 30):
                return True, f"QUICK_FLIP: ботинки {ms}% MS + {life} Life / {total_res}% суммарных резистов."

        # Бижутерия со Spirit, +Skills или высокой суммой резистов
        if cls_low in {"amulets", "rings"}:
            has_skills = any("+Skill Levels" in lbl for lbl in matched_labels)
            min_res = 65 if in_endgame else 40
            if has_skills and (life >= 35 or total_res >= 25 or spirit >= 15):
                return True, "QUICK_FLIP: бижутерия с +Skill Levels + полезный стат — быстрая продажа."
            if spirit >= (30 if in_endgame else 20) and (life >= 35 or total_res >= 25):
                return True, f"QUICK_FLIP: дефицитный +{spirit} Spirit с доп. статами."
            if total_res >= min_res and life >= (55 if in_endgame else 35):
                return True, f"QUICK_FLIP: крепкое кольцо/амулет ({total_res}% Res + {life} Life)."

        # Кампанийное профильное оружие (в Акте 4+ порог выше — рынок 1 Ex перенасыщен)
        if not in_endgame and cls_low in {"daggers", "two hand swords", "bows", "quarterstaves"}:
            act4_plus = char_stage in {"act_4", "act_5", "act_6", "campaign_late"}
            mid_dps_floor = 195 if act4_plus else 155
            if item.total_dps and (
                (20 <= ilvl <= 44 and item.total_dps >= 95)
                or (45 <= ilvl <= 64 and item.total_dps >= mid_dps_floor)
            ):
                return True, f"QUICK_FLIP (кампания): сильная пушка ({item.total_dps:.0f} DPS, ilvl {ilvl}) под продажу."

        # Эндгейм-рабочая середина
        if in_endgame and ilvl >= 65 and high_tier_hits >= 2 and market_score >= 44:
            return True, f"QUICK_FLIP (эндгейм): {high_tier_hits} высоких тира на ilvl {ilvl}."

        return False, None

    def _resolve_char_profile(self, active_char: dict[str, Any] | None) -> ArchetypeProfile | None:
        if not active_char:
            return None
        arch = active_char.get("archetype")
        if arch and arch in self._profiles:
            return self._profiles[arch]
        return next(iter(self._profiles.values()), None)

    def _evaluate_self_use(
        self,
        item: ParsedItem,
        active_char: dict[str, Any] | None,
        char_profile: ArchetypeProfile | None,
        char_level: int,
        char_stage: str,
        build_score: float,
    ) -> tuple[bool, str | None, dict[str, Any] | None]:
        if not active_char or not char_profile:
            return False, None, None

        compat_slots = get_compatible_slots(item.item_class)
        if not compat_slots:
            return False, None, None

        cls_low = item.item_class.strip().lower()
        is_weapon = cls_low in WEAPON_CLASSES_LOW
        is_caster_weapon = cls_low in CASTER_WEAPON_CLASSES_LOW
        char_label = f"{active_char['name']} (lvl {char_level})"
        equipped: dict[str, Any] = active_char.get("equipped") or {}
        new_stats = extract_item_stats(item)
        build_health = compute_build_health(active_char, weapon_set=1)

        pinned_candidates: list[tuple[str, dict[str, Any]]] = []
        for slot in compat_slots:
            entry = equipped.get(slot)
            if not isinstance(entry, dict):
                continue
            if is_weapon or cls_low in OFFHAND_CLASSES_LOW:
                if str(entry.get("item_class", "")).strip().lower() == cls_low:
                    pinned_candidates.append((slot, entry))
            else:
                pinned_candidates.append((slot, entry))

        # 1. Ударное оружие: сравнение по DPS со слабейшим надетым оружием того же класса
        if is_weapon and not is_caster_weapon:
            dps_pinned = [
                (slot, e) for slot, e in pinned_candidates
                if e.get("total_dps") and float(e["total_dps"]) > 0
            ]
            if dps_pinned and item.total_dps:
                weak_slot, weak_wpn = min(dps_pinned, key=lambda pair: float(pair[1]["total_dps"]))
                comp = compute_stat_diff(new_stats, build_score, weak_slot, weak_wpn, build_health)
                base_dps = float(weak_wpn["total_dps"])
                delta_pct = ((item.total_dps - base_dps) / base_dps) * 100.0
                if delta_pct >= 8.0:
                    return (
                        True,
                        f"SELF_USE [{char_label}]: +{delta_pct:.1f}% DPS против {weak_slot} «{weak_wpn['name']}» ({item.total_dps:.1f} vs {base_dps:.1f}).",
                        comp,
                    )
                if delta_pct <= -10.0:
                    return (
                        False,
                        f"Слабее {weak_slot} «{weak_wpn['name']}»: {delta_pct:.1f}% DPS ({item.total_dps:.1f} vs {base_dps:.1f}).",
                        comp,
                    )
                return (
                    False,
                    f"Близко к {weak_slot} «{weak_wpn['name']}» ({delta_pct:+.1f}% DPS) — смотри Stat-Diff.",
                    comp,
                )

            if char_profile.preferred_weapon_classes and not any(
                w.lower() == cls_low for w in char_profile.preferred_weapon_classes
            ):
                return False, None, None
            if char_stage != "endgame" and build_score >= 28.0 and (item.item_level or 0) >= max(1, char_level - 12):
                return (
                    True,
                    f"SELF_USE [{char_label}]: профильное оружие (build score {build_score:.1f}).",
                    None,
                )
            return False, None, None

        # 2. Броня, бижутерия, оффхенды, фласки, чармы, кастерское оружие
        if pinned_candidates:
            weak_slot, weak_eq = min(
                pinned_candidates,
                key=lambda pair: float(pair[1].get("build_score") or 0.0),
            )
            comp = compute_stat_diff(new_stats, build_score, weak_slot, weak_eq, build_health)
            base_score = float(weak_eq.get("build_score") or 0.0)
            delta = build_score - base_score
            if build_score >= 20.0 and delta >= max(6.0, base_score * 0.15):
                return (
                    True,
                    f"SELF_USE [{char_label}]: апгрейд вместо {weak_slot} «{weak_eq['name']}» (score +{delta:.1f}).",
                    comp,
                )
            if delta <= -6.0:
                return (
                    False,
                    f"Слабее {weak_slot} «{weak_eq['name']}» (build score {build_score:.1f} vs {base_score:.1f}).",
                    comp,
                )
            return (
                False,
                f"На уровне {weak_slot} «{weak_eq['name']}» — сверь дельту резистов/HP в Stat-Diff.",
                comp,
            )

        if char_stage != "endgame" and item.rarity == "Rare":
            ilvl = item.item_level or 0
            if ilvl >= max(1, char_level - 14) and build_score >= 34.0:
                return (
                    True,
                    f"SELF_USE [{char_label}]: сильная вещь в незакреплённый слот {compat_slots[0]} (build score {build_score:.1f}).",
                    None,
                )
        return False, None, None

    def _score_mod(
        self,
        mod: ParsedMod,
        weights: dict[str, float],
        allow_fallback: bool = False,
    ) -> tuple[float, str, str | None]:
        clean_text = RE_ROLL_RANGE.sub("", mod.text)
        for stat_key, label, pattern in STAT_PATTERNS:
            m = pattern.search(clean_text)
            if not m:
                continue
            weight = weights.get(stat_key, UNIVERSAL_FALLBACK_WEIGHTS.get(stat_key, 0.0) if allow_fallback else 0.0)
            if weight <= 0:
                return 0.0, "", stat_key
            pts = 12.0 * weight

            if mod.tier is not None:
                if mod.tier == 1:
                    pts *= 1.55
                elif mod.tier == 2:
                    pts *= 1.30
                elif mod.tier == 3:
                    pts *= 1.10
                elif mod.tier >= 7:
                    pts *= 0.55
            else:
                nums = [int(g) for g in m.groups() if g and g.isdigit()]
                if stat_key == "movement_speed" and nums and nums[0] >= 25:
                    pts *= 1.45
                elif stat_key == "life" and nums and nums[0] >= 80:
                    pts *= 1.35
                elif stat_key == "elemental_resist" and nums and nums[0] >= 30:
                    pts *= 1.25
                elif stat_key == "phys_pct" and nums and nums[0] >= 100:
                    pts *= 1.40

            return pts, label, stat_key
        return 0.0, "", None

    def _analyze_open_slots(self, item: ParsedItem, explicit_count: int) -> dict[str, Any] | None:
        if item.rarity != "Rare":
            return None
        if item.has_advanced_tiers and item.prefix_count is not None and item.suffix_count is not None:
            open_p = max(0, 3 - item.prefix_count)
            open_s = max(0, 3 - item.suffix_count)
            return {
                "has_open": (open_p + open_s) > 0,
                "note": f"Слоты (Ctrl+Alt+C): {item.prefix_count}P / {item.suffix_count}S (открыто: {open_p}P, {open_s}S).",
            }
        if explicit_count < 6:
            return {
                "has_open": True,
                "note": f"Явных строк модов: {explicit_count} (жми Ctrl+Alt+C для точных тиров и P/S).",
            }
        return {"has_open": False, "note": "Вероятно 6/6 занятых аффиксов."}

    @staticmethod
    def _pack(
        item: ParsedItem,
        verdict: str,
        score: float,
        est_price_ex: float | None,
        est_price_div: float | None,
        craft_flag: str | None,
        summary: str,
        reasons: list[str],
        icon_url: str | None = None,
        comparison: dict[str, Any] | None = None,
        craft_plan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "content_hash": item.content_hash,
            "item_class": item.item_class,
            "rarity": item.rarity,
            "name": item.name,
            "base_type": item.base_type,
            "item_level": item.item_level,
            "verdict": verdict,
            "score": round(score, 1),
            "est_price_ex": round(est_price_ex, 2) if est_price_ex is not None else None,
            "est_price_div": round(est_price_div, 4) if est_price_div is not None else None,
            "craft_flag": craft_flag,
            "icon_url": icon_url,
            "summary": summary,
            "reasons": reasons,
            "comparison": comparison,
            "craft_plan": craft_plan,
            "parsed": item.model_dump(),
        }