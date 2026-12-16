from __future__ import annotations

import re
from typing import Any

from companion.domain.crafting.catalog import normalize_item_class
from companion.ingest.item_parser import ParsedItem

VALUABLE_MOD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Movement Speed", re.compile(r"increased movement speed", re.I)),
    ("+Skill Levels", re.compile(r"to level of all .* skills", re.I)),
    ("% Spirit", re.compile(r"increased spirit\b", re.I)),
    ("Spirit", re.compile(r"to spirit\b", re.I)),
    ("Presence / Allies", re.compile(r"allies in your presence", re.I)),
    ("Deflection", re.compile(r"deflect", re.I)),
    ("Maximum Life", re.compile(r"to maximum life\b", re.I)),
    ("Maximum Mana", re.compile(r"to maximum mana\b", re.I)),
    ("Elemental Res", re.compile(r"to (?:fire|cold|lightning|all elemental) resistance", re.I)),
    ("Chaos Res", re.compile(r"to chaos resistance", re.I)),
    ("% Physical", re.compile(r"increased physical damage", re.I)),
    ("Flat Damage", re.compile(r"adds \d+.* damage", re.I)),
    ("Attack/Cast Speed", re.compile(r"increased (?:attack|cast) speed", re.I)),
    ("Critical", re.compile(r"critical (?:hit chance|damage bonus)", re.I)),
    ("Defences", re.compile(r"(?:increased|to maximum) (?:energy shield|evasion rating|armour)", re.I)),
    ("Attributes", re.compile(r"to (?:strength|dexterity|intelligence|all attributes)", re.I)),
    ("Item Rarity", re.compile(r"increased rarity of items found", re.I)),
)

FILLER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"stun threshold", re.I),
    re.compile(r"light radius", re.I),
    re.compile(r"life regeneration", re.I),
    re.compile(r"reduced attribute requirements", re.I),
    re.compile(r"reduced (?:chill|freeze|shock|ignite) duration", re.I),
    re.compile(r"thorns", re.I),
    re.compile(r"mana on kill", re.I),
)

_ARMOUR_SLOTS = {"helmets", "body armours", "gloves", "boots", "shields", "bucklers", "foci"}


def detect_defence_archetype(item: ParsedItem) -> str:
    """Определяет профиль защиты брони (pure_es / pure_ev / ev_es / armour / other)."""
    cls_norm = normalize_item_class(item.item_class)
    if cls_norm not in _ARMOUR_SLOTS:
        return "other"
    if cls_norm == "foci":
        return "pure_es"
    ar = int(getattr(item, "armour", 0) or 0)
    ev = int(getattr(item, "evasion", 0) or 0)
    es = int(getattr(item, "energy_shield", 0) or 0)
    if es > 0 and ar == 0 and ev == 0:
        return "pure_es"
    if ev > 0 and ar == 0 and es == 0:
        return "pure_ev"
    if ev > 0 and es > 0 and ar == 0:
        return "ev_es"
    if ar > 0:
        return "armour"
    return "other"


def _ilvl_cap_tag(ilvl: int) -> str:
    if ilvl >= 81:
        return "T1_CAP (81+)"
    if ilvl >= 71:
        return "T2_SETTLING (71–80)"
    if ilvl >= 65:
        return "EARLY_MAPS (65–70)"
    return "CAMPAIGN (<65)"


def audit_item_mods(item: ParsedItem) -> dict[str, Any]:
    """
    Базо-зависимый аудит модов 1.0:
      - На Sceptres плоский базовый Spirit игнорируется; якоря — % Spirit, +Minion Skills, Presence.
      - На чистых ES / EV базах ilvl 65+ Maximum Life помечается как REPLACE (кирпич),
        Mana на ES и Deflection на EV-теле — как KEEP.
      - На шлемах 1.0 Critical Hit Chance получает приоритет джекпота.
    """
    ilvl = int(item.item_level or 1)
    cls_norm = normalize_item_class(item.item_class)
    def_arch = detect_defence_archetype(item)
    keep_tier_cap = 4 if ilvl <= 64 else 3

    audited: list[dict[str, Any]] = []
    keep_cnt = 0
    upgrade_cnt = 0
    replace_cnt = 0

    explicit_mods = [
        m for m in item.mods
        if m.kind in {"explicit", "fractured", "desecrated"} and not m.is_hybrid_part
    ]

    for m in explicit_mods:
        val_label = None
        for lbl, rx in VALUABLE_MOD_PATTERNS:
            if rx.search(m.text):
                val_label = lbl
                break
        is_filler = any(rx.search(m.text) for rx in FILLER_PATTERNS)

        # Спец-правила по слоту и базе (PoE 2 1.0)
        custom_note: str | None = None
        force_replace = False

        if cls_norm == "sceptres" and val_label == "Spirit":
            # На скипетрах базовый Spirit встроен по дефолту — сам по себе не является крафт-якорем
            val_label = None
            custom_note = "На скипетрах Spirit базовый — не считать крафт-якорем (ищи % Spirit / +Minion / Presence)."

        if ilvl >= 65 and val_label == "Maximum Life" and def_arch in {"pure_es", "pure_ev"}:
            force_replace = True
            custom_note = f"На эндгейм-{def_arch.upper()} базе Life снижает цену — кандидат на замену (Forgemark / Whittling)."

        if val_label == "Maximum Mana" and def_arch not in {"pure_es", "ev_es"} and cls_norm not in {"rings", "amulets", "wands", "staves"}:
            force_replace = True
            custom_note = "Mana слабо ценится на не-ES броне."

        if val_label == "Deflection" and not (cls_norm == "body armours" and def_arch in {"pure_ev", "ev_es"}):
            val_label = None

        if m.kind == "fractured":
            action = "LOCKED"
            note = custom_note or "Зафиксирован навсегда (Fractured)."
            if val_label and not force_replace and (m.tier is None or m.tier <= keep_tier_cap + 1):
                keep_cnt += 1
        elif force_replace or is_filler or not val_label:
            action = "REPLACE"
            note = custom_note or "Мусор/филлер — кандидат на замену (Forgemark / Chaos / Annul)."
            replace_cnt += 1
        elif m.tier is None or m.tier <= keep_tier_cap:
            action = "KEEP"
            if cls_norm == "helmets" and val_label == "Critical":
                note = "Джекпот-суффикс шлема в 1.0 (крит на дереве порезан) — сохранять."
            elif cls_norm == "body armours" and val_label == "Spirit":
                note = "Джекпот-префикс тела (Spirit) — сохранять."
            elif cls_norm == "body armours" and val_label == "Deflection":
                note = "Джекпот-суффикс EV-тела (Deflection) — сохранять."
            elif def_arch in {"pure_es", "ev_es"} and val_label == "Maximum Mana":
                note = "Востребовано Mana-stacker ES-билдами — сохранять."
            else:
                tier_txt = f", T{m.tier}" if m.tier is not None else ""
                note = f"Сильный якорь ({val_label}{tier_txt}) — сохранять."
            keep_cnt += 1
        else:
            action = "UPGRADE"
            note = (
                f"Полезный стат ({val_label}), но низкий тир T{m.tier} — "
                + ("можно апнуть Copper/Leather/Silver (<=35)." if ilvl <= 35 else "можно заменить при пуше.")
            )
            upgrade_cnt += 1

        audited.append(
            {
                "text": m.text,
                "kind": m.kind,
                "slot": m.slot,
                "tier": m.tier,
                "label": val_label or "Филлер",
                "action": action,
                "note": note,
            }
        )

    p_cnt = item.prefix_count if item.prefix_count is not None else sum(1 for m in explicit_mods if m.slot == "prefix")
    s_cnt = item.suffix_count if item.suffix_count is not None else sum(1 for m in explicit_mods if m.slot == "suffix")
    max_per_side = 1 if item.rarity == "Magic" else 3
    open_p = max(0, max_per_side - p_cnt)
    open_s = max(0, max_per_side - s_cnt)
    has_des = any(m.kind == "desecrated" for m in item.mods)

    # Приём 3S+2P или 3P+2S: дешёвая кость Бездны гарантированно бьёт в свободную сторону без Омена
    guaranteed_bone_side = None
    if item.rarity == "Rare" and not has_des:
        if open_p == 1 and open_s == 0:
            guaranteed_bone_side = "prefix"
        elif open_s == 1 and open_p == 0:
            guaranteed_bone_side = "suffix"

    return {
        "rarity": item.rarity,
        "ilvl": ilvl,
        "ilvl_cap_tag": _ilvl_cap_tag(ilvl),
        "defence_archetype": def_arch,
        "mods": audited,
        "keep_count": keep_cnt,
        "upgrade_count": upgrade_cnt,
        "replace_count": replace_cnt,
        "prefixes": p_cnt,
        "suffixes": s_cnt,
        "open_prefixes": open_p,
        "open_suffixes": open_s,
        "open_total": open_p + open_s if item.rarity == "Rare" else max(0, 2 - len(explicit_mods)),
        "has_fractured": item.fractured,
        "has_desecrated": has_des,
        "is_corrupted": item.corrupted,
        "fracturable_count": sum(1 for m in explicit_mods if m.kind in {"explicit", "fractured"}),
        "guaranteed_bone_side": guaranteed_bone_side,
    }