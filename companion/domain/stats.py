from __future__ import annotations

import re
from typing import Any

from companion.ingest.item_parser import ParsedItem

RE_ROLL_RANGE = re.compile(r"\(\s*[+-]?\d+(?:\.\d+)?\s*[-–]\s*[+-]?\d+(?:\.\d+)?\s*\)")

RE_SINGLE_RES = re.compile(r"(?:^|:\s*)([+-]?\d+)%\s+to\s+(Fire|Cold|Lightning|Chaos)\s+Resistance", re.I)
RE_DUAL_RES = re.compile(
    r"(?:^|:\s*)([+-]?\d+)%\s+to\s+(Fire|Cold|Lightning)\s+and\s+(Fire|Cold|Lightning)\s+Resistances?",
    re.I,
)
RE_ALL_ELE_RES = re.compile(r"(?:^|:\s*)([+-]?\d+)%\s+to\s+all\s+Elemental\s+Resistances?", re.I)
RE_LIFE = re.compile(r"\+?(\d+)\s+to\s+maximum\s+Life", re.I)
RE_SPIRIT_MOD = re.compile(r"\+?(\d+)\s+to\s+Spirit", re.I)
RE_MS = re.compile(r"(\d+)%\s+increased\s+Movement\s+Speed", re.I)

ACT_RES_PENALTY: dict[str, int] = {
    "act_1": 0,
    "act_2": -10,
    "act_3": -20,
    "act_4": -30,
    "act_5": -40,
    "act_6": -50,
    "campaign_late": -50,
    "endgame": -60,
}

ELE_RES_CAP = 75
SET1_SLOTS = {"weapon_1", "weapon_2"}
SET2_SLOTS = {"weapon_3", "weapon_4"}
RES_KEYS = ("fire_res", "cold_res", "lightning_res", "chaos_res")


def extract_item_stats(item: ParsedItem) -> dict[str, float | int]:
    """Извлекает числовые защитные и утилитарные статы предмета (включая имплиситы и руны)."""
    fire_res = 0
    cold_res = 0
    lightning_res = 0
    chaos_res = 0
    life = 0
    spirit_mods = 0
    ms = 0

    for mod in item.mods:
        clean = RE_ROLL_RANGE.sub("", mod.text).strip()
        if m := RE_ALL_ELE_RES.search(clean):
            val = int(m.group(1))
            fire_res += val
            cold_res += val
            lightning_res += val
        elif m := RE_DUAL_RES.search(clean):
            val = int(m.group(1))
            for elem in (m.group(2).lower(), m.group(3).lower()):
                if elem == "fire":
                    fire_res += val
                elif elem == "cold":
                    cold_res += val
                elif elem == "lightning":
                    lightning_res += val
        elif m := RE_SINGLE_RES.search(clean):
            val = int(m.group(1))
            elem = m.group(2).lower()
            if elem == "fire":
                fire_res += val
            elif elem == "cold":
                cold_res += val
            elif elem == "lightning":
                lightning_res += val
            elif elem == "chaos":
                chaos_res += val

        if m := RE_LIFE.search(clean):
            life += int(m.group(1))
        if m := RE_SPIRIT_MOD.search(clean):
            spirit_mods += int(m.group(1))
        if m := RE_MS.search(clean):
            ms += int(m.group(1))

    return {
        "fire_res": fire_res,
        "cold_res": cold_res,
        "lightning_res": lightning_res,
        "chaos_res": chaos_res,
        "life": life,
        "spirit": int(item.spirit or 0) + spirit_mods,
        "movement_speed": ms,
        "armour": int(item.armour or 0),
        "evasion": int(item.evasion or 0),
        "energy_shield": int(item.energy_shield or 0),
        "total_dps": round(float(item.total_dps), 1) if item.total_dps else 0.0,
    }


def _normalize_res_offsets(raw_offsets: dict[str, Any] | None) -> dict[str, int]:
    src = raw_offsets or {}
    return {k: int(src.get(k) or 0) for k in RES_KEYS}


def compute_build_health(
    character: dict[str, Any],
    weapon_set: int = 1,
) -> dict[str, Any]:
    """Агрегирует резисты (шмот + штраф акта + калибровка квестов/дерева), Spirit, Life, MS и сокеты."""
    equipped: dict[str, Any] = character.get("equipped") or {}
    stage = str(character.get("campaign_stage") or "act_3")
    char_level = int(character.get("level") or 30)
    penalty = ACT_RES_PENALTY.get(stage, -20)
    offsets = _normalize_res_offsets(character.get("res_offsets"))
    inactive_weapon_slots = SET2_SLOTS if weapon_set == 1 else SET1_SLOTS

    totals = {
        "fire_res": 0,
        "cold_res": 0,
        "lightning_res": 0,
        "chaos_res": 0,
        "life": 0,
        "spirit": 0,
        "movement_speed": 0,
        "armour": 0,
        "evasion": 0,
        "energy_shield": 0,
    }
    empty_sockets = 0
    stale_slots: list[str] = []
    pinned_count = 0

    for slot, entry in equipped.items():
        if not isinstance(entry, dict) or slot in inactive_weapon_slots:
            continue
        pinned_count += 1
        st = entry.get("stats") or {}
        for k in totals:
            totals[k] += int(st.get(k) or 0)

        sock = int(entry.get("sockets") or 0)
        filled = int(entry.get("sockets_filled") or 0)
        if sock > filled:
            empty_sockets += sock - filled

        ilvl = entry.get("item_level")
        if (
            stage != "endgame"
            and slot not in {"life_flask", "mana_flask", "charm_1", "charm_2", "charm_3"}
            and ilvl is not None
            and (char_level - int(ilvl)) >= 14
        ):
            stale_slots.append(slot)

    return {
        "weapon_set": weapon_set,
        "stage": stage,
        "res_penalty": penalty,
        "cap": ELE_RES_CAP,
        "pinned_count": pinned_count,
        "empty_sockets": empty_sockets,
        "stale_slots": stale_slots,
        "res_offsets": offsets,
        "calibrated": any(v != 0 for v in offsets.values()),
        "raw": totals,
        "net": {
            "fire_res": totals["fire_res"] + penalty + offsets["fire_res"],
            "cold_res": totals["cold_res"] + penalty + offsets["cold_res"],
            "lightning_res": totals["lightning_res"] + penalty + offsets["lightning_res"],
            "chaos_res": totals["chaos_res"] + offsets["chaos_res"],
            "life": totals["life"],
            "spirit": totals["spirit"],
            "movement_speed": totals["movement_speed"],
            "armour": totals["armour"],
            "evasion": totals["evasion"],
            "energy_shield": totals["energy_shield"],
        },
    }


def compute_calibration_offsets(
    character: dict[str, Any],
    in_game_fire: int,
    in_game_cold: int,
    in_game_lightning: int,
    in_game_chaos: int = 0,
    weapon_set: int = 1,
) -> dict[str, int]:
    """
    Вычисляет скрытую базу персонажа (квесты актов + пассивное дерево) из цифр окна (C):
      offset = in_game_uncapped - (gear_raw + act_penalty)
    При дальнейшей смене шмоток или акта дельта считается точно без ручных перебивок.
    """
    base_char = {**character, "res_offsets": {}}
    uncalibrated = compute_build_health(base_char, weapon_set=weapon_set)
    raw = uncalibrated["raw"]
    penalty = int(uncalibrated["res_penalty"])
    return {
        "fire_res": int(in_game_fire) - (int(raw["fire_res"]) + penalty),
        "cold_res": int(in_game_cold) - (int(raw["cold_res"]) + penalty),
        "lightning_res": int(in_game_lightning) - (int(raw["lightning_res"]) + penalty),
        "chaos_res": int(in_game_chaos) - int(raw["chaos_res"]),
    }


def compute_stat_diff(
    new_stats: dict[str, float | int],
    new_build_score: float,
    target_slot: str,
    target_entry: dict[str, Any],
    build_health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Считает точную дельту статов при замене закреплённого слота и ловит пробой капа резистов."""
    old_stats = target_entry.get("stats") or {}
    legacy_slot = not bool(old_stats)

    if legacy_slot and target_entry.get("total_dps"):
        old_stats = {
            "total_dps": float(target_entry.get("total_dps") or 0.0),
            "armour": int(target_entry.get("armour") or 0),
            "evasion": int(target_entry.get("evasion") or 0),
            "energy_shield": int(target_entry.get("energy_shield") or 0),
            "spirit": int(target_entry.get("spirit") or 0),
        }

    keys = (
        "total_dps",
        "life",
        "spirit",
        "movement_speed",
        "fire_res",
        "cold_res",
        "lightning_res",
        "chaos_res",
        "evasion",
        "energy_shield",
        "armour",
    )
    deltas: dict[str, float | int] = {}
    for k in keys:
        nv = new_stats.get(k, 0) or 0
        ov = old_stats.get(k, 0) or 0
        diff = round(float(nv) - float(ov), 1) if k == "total_dps" else int(nv) - int(ov)
        if diff != 0:
            deltas[k] = diff

    old_bs = float(target_entry.get("build_score") or 0.0)
    bs_delta = round(new_build_score - old_bs, 1)
    if bs_delta != 0:
        deltas["build_score"] = bs_delta

    warnings: list[str] = []
    if legacy_slot:
        warnings.append("Слот закреплён старой версией — нажми «Надеть в слот» повторно для полного Stat-Diff.")
    elif build_health:
        net = build_health.get("net") or {}
        for rk, label in (
            ("fire_res", "Fire Res"),
            ("cold_res", "Cold Res"),
            ("lightning_res", "Light Res"),
        ):
            d = int(deltas.get(rk, 0))
            if d < 0:
                cur_net = int(net.get(rk, 0))
                after = cur_net + d
                if cur_net >= ELE_RES_CAP and after < ELE_RES_CAP:
                    warnings.append(f"Замена собьёт кап {label}: {cur_net}% -> {after}%")
                elif after < 35:
                    warnings.append(f"Просадка {label}: станет {after}%")

    return {
        "target_slot": target_slot,
        "target_name": target_entry.get("name"),
        "target_ilvl": target_entry.get("item_level"),
        "deltas": deltas,
        "warnings": warnings,
    }