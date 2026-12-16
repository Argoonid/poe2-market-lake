from __future__ import annotations

import json
import math
import os
import re
from typing import Any
from urllib.parse import quote

from companion.domain.crafting.catalog import normalize_item_class
from companion.domain.crafting.legality import WEAPON_CLASSES
from companion.domain.crafting.mod_audit import FILLER_PATTERNS
from companion.domain.trade2.stats_catalog import Trade2StatsCatalog, normalize_stat_template
from companion.ingest.item_parser import ParsedItem

DEFAULT_TRADE_LEAGUE = os.getenv("POE2_TRADE_LEAGUE", "Conquerors of Wraeclast")
TRADE2_WEB_BASE = "https://www.pathofexile.com/trade2/search/poe2"

CLASS_TO_TRADE_CATEGORY: dict[str, str] = {
    "helmets": "armour.helmet",
    "body armours": "armour.chest",
    "gloves": "armour.gloves",
    "boots": "armour.boots",
    "shields": "armour.shield",
    "bucklers": "armour.buckler",
    "foci": "armour.focus",
    "quivers": "armour.quiver",
    "amulets": "accessory.amulet",
    "rings": "accessory.ring",
    "belts": "accessory.belt",
    "daggers": "weapon.dagger",
    "claws": "weapon.claw",
    "one hand swords": "weapon.onesword",
    "two hand swords": "weapon.twosword",
    "one hand axes": "weapon.oneaxe",
    "two hand axes": "weapon.twoaxe",
    "one hand maces": "weapon.onemace",
    "two hand maces": "weapon.twomace",
    "bows": "weapon.bow",
    "crossbows": "weapon.crossbow",
    "quarterstaves": "weapon.warstaff",
    "staves": "weapon.staff",
    "wands": "weapon.wand",
    "sceptres": "weapon.sceptre",
    "spears": "weapon.spear",
    "flails": "weapon.flail",
}

RE_PHYS_DMG = re.compile(r"Physical Damage:\s*(\d+)\s*[-–]\s*(\d+)", re.I)
RE_ELE_DMG = re.compile(r"Elemental Damage:\s*(.+)", re.I)
RE_DMG_PAIR = re.compile(r"(\d+)\s*[-–]\s*(\d+)")
RE_APS = re.compile(r"Attacks per Second:\s*(\d+(?:\.\d+)?)", re.I)

RE_LIFE = re.compile(r"to maximum life\b", re.I)
RE_ELE_RES = re.compile(r"to (fire|cold|lightning) resistance\b", re.I)
RE_ALL_ELE_RES = re.compile(r"to all elemental resistances?\b", re.I)
RE_CHAOS_RES = re.compile(r"to chaos resistance\b", re.I)
RE_RARITY = re.compile(r"increased rarity of items found", re.I)
RE_MS = re.compile(r"increased movement speed", re.I)
RE_CRIT = re.compile(r"increased critical hit chance", re.I)
RE_SPIRIT = re.compile(r"to spirit\b", re.I)
RE_SKILL_LVL = re.compile(r"to level of all .* skills", re.I)
RE_LOCAL_WEAPON_MOD = re.compile(
    r"(?:increased physical damage|adds \d+.* damage|increased attack speed)",
    re.I,
)


def extract_weapon_dps(item: ParsedItem, raw_text: str | None = None) -> dict[str, float]:
    """Извлекает pDPS / eDPS / totalDPS из полей ParsedItem или сырого текста буфера."""
    pdps = float(getattr(item, "pdps", 0.0) or 0.0)
    edps = float(getattr(item, "edps", 0.0) or 0.0)
    if pdps > 0 or edps > 0:
        return {"pdps": round(pdps, 1), "edps": round(edps, 1), "dps": round(pdps + edps, 1)}

    if not raw_text:
        return {"pdps": 0.0, "edps": 0.0, "dps": 0.0}

    m_aps = RE_APS.search(raw_text)
    if not m_aps:
        return {"pdps": 0.0, "edps": 0.0, "dps": 0.0}
    aps = float(m_aps.group(1))

    m_phys = RE_PHYS_DMG.search(raw_text)
    if m_phys:
        pdps = ((int(m_phys.group(1)) + int(m_phys.group(2))) / 2.0) * aps

    m_ele = RE_ELE_DMG.search(raw_text)
    if m_ele:
        ele_avg = sum((int(a) + int(b)) / 2.0 for a, b in RE_DMG_PAIR.findall(m_ele.group(1)))
        edps = ele_avg * aps

    return {"pdps": round(pdps, 1), "edps": round(edps, 1), "dps": round(pdps + edps, 1)}


def build_trade2_browser_url(payload: dict[str, Any], league: str = DEFAULT_TRADE_LEAGUE) -> str:
    compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return f"{TRADE2_WEB_BASE}/{quote(league, safe='')}?q={quote(compact, safe='')}"


def _extract_canonical_features(
    item: ParsedItem,
    catalog: Trade2StatsCatalog,
    is_weapon_dps_mode: bool,
) -> list[dict[str, Any]]:
    """
    Собирает укрупнённые боевые признаки (суммируя гибрид Life, двойной Rarity и Ele Res)
    и отбрасывает мусорные филлеры (Stun Threshold, Light Radius и т.д.).
    """
    life_total = 0.0
    ele_res_total = 0.0
    chaos_res_total = 0.0
    rarity_total = 0.0
    ms_val = 0.0
    crit_val = 0.0
    spirit_val = 0.0
    extras: list[dict[str, Any]] = []

    for m in item.mods:
        if m.kind not in {"explicit", "fractured", "desecrated"}:
            continue
        if any(rx.search(m.text) for rx in FILLER_PATTERNS):
            continue
        tpl, vals = normalize_stat_template(m.text)
        if not vals:
            continue
        val = sum(vals) / len(vals)

        if RE_LIFE.search(m.text):
            life_total += val
        elif RE_ALL_ELE_RES.search(m.text):
            ele_res_total += val * 3.0
        elif RE_ELE_RES.search(m.text):
            ele_res_total += val
        elif RE_CHAOS_RES.search(m.text):
            chaos_res_total += val
        elif RE_RARITY.search(m.text):
            rarity_total += val
        elif RE_MS.search(m.text):
            ms_val = max(ms_val, val)
        elif RE_CRIT.search(m.text):
            crit_val += val
        elif RE_SPIRIT.search(m.text):
            spirit_val += val
        else:
            if is_weapon_dps_mode and RE_LOCAL_WEAPON_MOD.search(m.text):
                continue
            stat_id = catalog.resolve_stat_id(tpl, preferred_groups=("explicit", "pseudo"))
            if stat_id:
                prio = 96 if RE_SKILL_LVL.search(m.text) else (78 if (m.tier is not None and m.tier <= 3) else 52)
                extras.append(
                    {
                        "key": f"extra_{stat_id}",
                        "label": m.text,
                        "stat_id": stat_id,
                        "value": val,
                        "exact_min": bool(RE_SKILL_LVL.search(m.text)),
                        "priority": prio,
                    }
                )

    features: list[dict[str, Any]] = []

    def _add(key: str, label: str, template: str, groups: tuple[str, ...], val: float, prio: int, exact: bool = False) -> None:
        if val <= 0:
            return
        sid = catalog.resolve_stat_id(template, preferred_groups=groups)
        if not sid:
            return
        features.append(
            {
                "key": key,
                "label": f"{label} ({int(round(val))})",
                "stat_id": sid,
                "value": val,
                "exact_min": exact,
                "priority": prio,
            }
        )

    _add("ms", "Movement Speed", "#% increased movement speed", ("explicit",), ms_val, 100, exact=True)
    _add("spirit", "Spirit", "+# to spirit", ("explicit", "pseudo"), spirit_val, 95, exact=False)
    _add("life", "Total Life", "+# total to maximum life", ("pseudo", "explicit"), life_total, 92, exact=False)
    _add("rarity", "Total Rarity", "#% increased rarity of items found", ("explicit", "pseudo"), rarity_total, 88, exact=False)
    _add("crit", "Crit Chance", "#% increased critical hit chance", ("explicit",), crit_val, 84, exact=False)
    _add("ele_res", "Total Ele Res", "+#% total elemental resistance", ("pseudo",), ele_res_total, 80, exact=False)
    _add("chaos_res", "Chaos Res", "+#% to chaos resistance", ("explicit", "pseudo"), chaos_res_total, 76, exact=False)

    features.extend(extras)
    features.sort(key=lambda f: (-f["priority"], -f["value"]))
    return features


def _floor_threshold(val: float, factor: float, exact: bool = False) -> int:
    if exact:
        return max(1, int(math.floor(val)))
    return max(1, int(math.floor(val * factor)))


def _base_query_skeleton(
    status_option: str,
    category: str | None = None,
    base_type: str | None = None,
    rarity_nonunique: bool = True,
    rarity_option: str | None = None,
) -> dict[str, Any]:
    type_filters: dict[str, Any] = {}
    if category:
        type_filters["category"] = {"option": category}
    eff_rarity = rarity_option if rarity_option is not None else ("nonunique" if rarity_nonunique else None)
    if eff_rarity:
        type_filters["rarity"] = {"option": eff_rarity}

    query: dict[str, Any] = {
        "status": {"option": status_option},
        "stats": [],
        "filters": {},
    }
    if base_type:
        query["type"] = base_type
    if type_filters:
        query["filters"]["type_filters"] = {"filters": type_filters}
    return query


def build_trade2_presets(
    item: ParsedItem,
    catalog: Trade2StatsCatalog,
    raw_text: str | None = None,
    league: str = DEFAULT_TRADE_LEAGUE,
    status_option: str = "securable",
) -> dict[str, Any]:
    """
    Генерирует 3 готовых зацепа для официального trade2:
      1) core_85     — точное ядро ~85% (или pDPS 88% для оружия), категория вместо базы, Instant Buyout.
      2) broad_count — ослабление ~75% + COUNT-группа, если по ядру < 5 лотов.
      3) as_base     — оценка как крафт-базы / Fractured-донора (точная база + ilvl + Fractured мод).
    """
    norm_cls = normalize_item_class(item.item_class)
    category = CLASS_TO_TRADE_CATEGORY.get(norm_cls)
    ilvl = int(item.item_level or 1)
    is_weapon = norm_cls in WEAPON_CLASSES
    dps = extract_weapon_dps(item, raw_text=raw_text) if is_weapon else {"pdps": 0.0, "edps": 0.0, "dps": 0.0}
    use_weapon_dps = is_weapon and (dps["pdps"] >= 50.0 or dps["dps"] >= 70.0)

    # Уники и валюта — прямой поиск по имени
    if item.rarity == "Unique":
        q_uni: dict[str, Any] = {
            "status": {"option": status_option},
            "name": item.name,
            "stats": [{"type": "and", "filters": []}],
        }
        if item.base_type:
            q_uni["type"] = item.base_type
        payload = {"query": q_uni, "sort": {"price": "asc"}}
        preset = {
            "key": "core_85",
            "title": "Уник (Instant Buyout)",
            "description": f"Прямой поиск {item.name} в статусе {status_option}.",
            "chips": [item.name, f"status:{status_option}"],
            "payload": payload,
            "url": build_trade2_browser_url(payload, league=league),
        }
        return {
            "league": league,
            "status_option": status_option,
            "item_summary": {"name": item.name, "category": category, "ilvl": ilvl, "corrupted": item.corrupted, "dps": dps},
            "presets": {"core_85": preset},
            "recommended_preset": "core_85",
        }

    features = _extract_canonical_features(item, catalog=catalog, is_weapon_dps_mode=use_weapon_dps)

    # --- 1. CORE_85 (Ядро 85% или pDPS 88%) ---
    q_core = _base_query_skeleton(status_option=status_option, category=category, base_type=None)
    core_chips: list[str] = [category or item.item_class]
    core_filters: list[dict[str, Any]] = []

    if use_weapon_dps:
        eq_filters: dict[str, Any] = {}
        if dps["pdps"] >= dps["edps"] and dps["pdps"] >= 50.0:
            min_pdps = int(math.floor(dps["pdps"] * 0.88))
            eq_filters["pdps"] = {"min": min_pdps}
            core_chips.append(f"pDPS ≥ {min_pdps}")
        else:
            min_dps = int(math.floor(dps["dps"] * 0.88))
            eq_filters["dps"] = {"min": min_dps}
            core_chips.append(f"DPS ≥ {min_dps}")
        q_core["filters"]["equipment_filters"] = {"filters": eq_filters}
        for f in features[:2]:
            thr = _floor_threshold(f["value"], 0.85, f["exact_min"])
            core_filters.append({"id": f["stat_id"], "value": {"min": thr}})
            core_chips.append(f"{f['label'].split(' (')[0]} ≥ {thr}")
    else:
        for f in features[:3]:
            thr = _floor_threshold(f["value"], 0.85, f["exact_min"])
            core_filters.append({"id": f["stat_id"], "value": {"min": thr}})
            core_chips.append(f"{f['label'].split(' (')[0]} ≥ {thr}")

    if not item.corrupted and ilvl >= 65:
        q_core["filters"].setdefault("misc_filters", {"filters": {}})["filters"]["corrupted"] = {"option": "false"}
        core_chips.append("Corrupted: No")
    elif item.corrupted:
        core_chips.append("Corrupted: Any (-15% дисконт)")

    q_core["stats"] = [{"type": "and", "filters": core_filters}]
    core_payload = {"query": q_core, "sort": {"price": "asc"}}

    # --- 2. BROAD_COUNT (Ослабление 75-80% + COUNT-группа) ---
    q_broad = _base_query_skeleton(status_option=status_option, category=category, base_type=None)
    broad_chips: list[str] = [category or item.item_class]
    and_filters: list[dict[str, Any]] = []
    count_filters: list[dict[str, Any]] = []

    if use_weapon_dps:
        eq_b: dict[str, Any] = {}
        if dps["pdps"] >= dps["edps"] and dps["pdps"] >= 50.0:
            min_pdps = int(math.floor(dps["pdps"] * 0.80))
            eq_b["pdps"] = {"min": min_pdps}
            broad_chips.append(f"pDPS ≥ {min_pdps}")
        else:
            min_dps = int(math.floor(dps["dps"] * 0.80))
            eq_b["dps"] = {"min": min_dps}
            broad_chips.append(f"DPS ≥ {min_dps}")
        q_broad["filters"]["equipment_filters"] = {"filters": eq_b}
        for f in features[:3]:
            thr = _floor_threshold(f["value"], 0.78, f["exact_min"])
            count_filters.append({"id": f["stat_id"], "value": {"min": thr}})
            broad_chips.append(f"COUNT:{f['label'].split(' (')[0]} ≥ {thr}")
    else:
        anchors = features[:2]
        secondary = features[2:5]
        for f in anchors:
            thr = _floor_threshold(f["value"], 0.78, f["exact_min"])
            and_filters.append({"id": f["stat_id"], "value": {"min": thr}})
            broad_chips.append(f"{f['label'].split(' (')[0]} ≥ {thr}")
        for f in secondary:
            thr = _floor_threshold(f["value"], 0.75, f["exact_min"])
            count_filters.append({"id": f["stat_id"], "value": {"min": thr}})
            broad_chips.append(f"COUNT:{f['label'].split(' (')[0]} ≥ {thr}")

    stats_groups: list[dict[str, Any]] = [{"type": "and", "filters": and_filters}]
    if count_filters:
        stats_groups.append({"type": "count", "value": {"min": 1}, "filters": count_filters})
    q_broad["stats"] = stats_groups
    broad_payload = {"query": q_broad, "sort": {"price": "asc"}}

    # --- 3. AS_BASE (Точная база + ilvl + точная редкость Normal/Magic + Fractured мод) ---
    clean_base = (
        item.base_type
        if (item.base_type and item.rarity != "Magic")
        else (item.name if item.rarity == "Normal" else None)
    )
    base_rarity = (
        "normal"
        if item.rarity == "Normal"
        else ("magic" if (item.rarity == "Magic" and not item.fractured) else "nonunique")
    )
    q_base = _base_query_skeleton(
        status_option=status_option,
        category=None if clean_base else category,
        base_type=clean_base,
        rarity_option=base_rarity,
    )
    base_chips: list[str] = [clean_base or category or item.item_class]
    if base_rarity in {"normal", "magic"}:
        base_chips.append(f"Rarity: {base_rarity.title()}")
    misc_base: dict[str, Any] = {
        "ilvl": {"min": max(1, ilvl - 1)},
        "corrupted": {"option": "false"},
    }
    base_chips.append(f"ilvl ≥ {max(1, ilvl - 1)}")
    base_chips.append("Corrupted: No")

    base_stat_filters: list[dict[str, Any]] = []
    if item.fractured:
        misc_base["fractured_item"] = {"option": "true"}
        base_chips.append("Fractured: Yes")
        for m in item.mods:
            if m.kind != "fractured":
                continue
            tpl, vals = normalize_stat_template(m.text)
            if not vals:
                continue
            sid = catalog.resolve_stat_id(tpl, preferred_groups=("fractured", "explicit"))
            if sid:
                thr = _floor_threshold(sum(vals) / len(vals), 0.90, exact=False)
                base_stat_filters.append({"id": sid, "value": {"min": thr}})
                base_chips.append(f"[Frac] ≥ {thr}")
                break

    q_base["filters"]["misc_filters"] = {"filters": misc_base}
    q_base["stats"] = [{"type": "and", "filters": base_stat_filters}]
    base_payload = {"query": q_base, "sort": {"price": "asc"}}

    rec_preset = "as_base" if (item.rarity in {"Normal", "Magic"} or (item.fractured and len(features) <= 1)) else "core_85"

    return {
        "league": league,
        "status_option": status_option,
        "item_summary": {
            "name": item.name,
            "base_type": item.base_type,
            "category": category,
            "ilvl": ilvl,
            "corrupted": item.corrupted,
            "fractured": item.fractured,
            "dps": dps,
        },
        "presets": {
            "core_85": {
                "key": "core_85",
                "title": "Ядро 85% (Buyout)" if not use_weapon_dps else "Ядро pDPS 88%",
                "description": "Главные статы на 85% без привязки к базе — основной ориентир цены.",
                "chips": core_chips,
                "payload": core_payload,
                "url": build_trade2_browser_url(core_payload, league=league),
            },
            "broad_count": {
                "key": "broad_count",
                "title": "Широкий (Count)",
                "description": "Ослабленные пороги + группа COUNT (минимум 1 вторичный стат), если по ядру мало лотов.",
                "chips": broad_chips,
                "payload": broad_payload,
                "url": build_trade2_browser_url(broad_payload, league=league),
            },
            "as_base": {
                "key": "as_base",
                "title": "Как база (ilvl / Frac)",
                "description": "Точная база + ilvl + Fractured-мод (остальные моды игнорируются).",
                "chips": base_chips,
                "payload": base_payload,
                "url": build_trade2_browser_url(base_payload, league=league),
            },
        },
        "recommended_preset": rec_preset,
    }