from __future__ import annotations

from companion.domain.crafting.catalog import normalize_item_class
from companion.domain.crafting.mechanics import MATERIAL_SPECS
from companion.ingest.item_parser import ParsedItem

WEAPON_CLASSES = {
    "daggers", "claws", "one hand swords", "two hand swords", "one hand axes",
    "two hand axes", "one hand maces", "two hand maces", "bows", "crossbows",
    "quarterstaves", "staves", "wands", "sceptres", "spears", "flails", "traps", "quivers",
}
ARMOUR_CLASSES = {"helmets", "body armours", "gloves", "boots", "belts", "shields", "bucklers", "foci"}
JEWELRY_CLASSES = {"amulets", "rings"}


def slot_family(item_class: str) -> str:
    norm = normalize_item_class(item_class)
    if norm in WEAPON_CLASSES:
        return "weapon"
    if norm in JEWELRY_CLASSES:
        return "jewelry"
    if norm in ARMOUR_CLASSES:
        return "armour"
    return "other"


def _item_counts(item: ParsedItem) -> dict[str, int | bool]:
    explicit_all = [
        m for m in item.mods
        if m.kind in {"explicit", "fractured", "desecrated"} and not m.is_hybrid_part
    ]
    fracturable = [
        m for m in explicit_all if m.kind in {"explicit", "fractured"}
    ]
    non_fractured = [
        m for m in explicit_all if m.kind != "fractured"
    ]
    has_desecrated = any(m.kind == "desecrated" for m in item.mods)
    p_cnt = item.prefix_count if item.prefix_count is not None else sum(1 for m in explicit_all if m.slot == "prefix")
    s_cnt = item.suffix_count if item.suffix_count is not None else sum(1 for m in explicit_all if m.slot == "suffix")
    total_affixes = max(len(explicit_all), p_cnt + s_cnt)
    return {
        "total": total_affixes,
        "prefixes": p_cnt,
        "suffixes": s_cnt,
        "open_total": max(0, 6 - total_affixes),
        "fracturable": len(fracturable),
        "non_fractured": len(non_fractured),
        "has_desecrated": has_desecrated,
    }


def evaluate_legality(
    item: ParsedItem,
    material_key: str,
    is_equipped: bool = False,
) -> tuple[bool, str]:
    """Жёсткая проверка правил PoE 2 1.0: возвращает (разрешено, причина)."""
    if material_key not in MATERIAL_SPECS:
        return False, "Неизвестный крафт-материал."

    if item.corrupted:
        return False, "Предмет Corrupted — обычный крафт закрыт."

    rarity = item.rarity
    if rarity not in {"Normal", "Magic", "Rare"}:
        return False, f"Редкость {rarity} не поддерживается обычным крафтом."

    ilvl = int(item.item_level or 1)
    cls_norm = normalize_item_class(item.item_class)
    fam = slot_family(item.item_class)
    cnt = _item_counts(item)

    if material_key == "artificer":
        return (True, "OK") if cls_norm not in {"amulets", "rings", "belts", "quivers"} else (False, "На бижутерию и пояса сокеты Artificer не пробиваются.")

    # --- NORMAL ---
    if rarity == "Normal":
        if material_key in {"transmute", "alchemy"}:
            return True, "OK"
        return False, "На Normal (белый) предмет работают только Transmute и Alchemy."

    # --- MAGIC ---
    if rarity == "Magic":
        if material_key == "augment":
            return (True, "OK") if int(cnt["total"]) < 2 else (False, "На Magic уже 2/2 мода — Augment недоступен.")
        if material_key in {"regal", "alchemy", "greater_essence_haste", "annulment"}:
            if material_key == "annulment" and int(cnt["non_fractured"]) == 0:
                return False, "Нет удаляемых модов."
            return True, "OK"
        return False, "Для Magic-предмета доступны только Augment (<2 модов), Regal, Alchemy, Essence (Lesser–Greater) и Annulment."

    # --- RARE ---
    if material_key in {"transmute", "augment", "regal", "alchemy", "greater_essence_haste"}:
        return False, f"{MATERIAL_SPECS[material_key].names[0]} не работает на Rare (жёлтых) предметах."

    if material_key in {"exalted", "greater_exalted"}:
        return (True, "OK") if int(cnt["open_total"]) >= 1 else (False, "Слоты 6/6 заполнены — нет места под Exalted.")

    if material_key == "omen_greater_exalt":
        return (True, "OK") if int(cnt["open_total"]) >= 2 else (False, "Для Omen of Greater Exaltation нужно минимум 2 открытых слота.")

    if material_key in {"chaos", "greater_chaos", "annulment", "omen_whittling"}:
        return (True, "OK") if int(cnt["non_fractured"]) >= 1 else (False, "Все моды Fractured — менять нечего.")

    if material_key == "divine":
        return (True, "OK") if int(cnt["total"]) >= 1 else (False, "Нет модов для переролла значений.")

    if material_key == "perfect_essence_battle":
        return (True, "OK") if int(cnt["non_fractured"]) >= 1 else (False, "Нет незалоченного мода для замены Essence.")

    if material_key == "fracturing_orb":
        if item.fractured:
            return False, "Предмет уже Fractured."
        if int(cnt["fracturable"]) < 4:
            return False, f"Fracturing Orb требует >= 4 fracturable-модов (сейчас {cnt['fracturable']})."
        return True, "OK"

    if material_key == "vaal":
        if is_equipped:
            return False, "VAAL_LOCK: предмет надет на кукле — осквернение заблокировано."
        return True, "OK"

    # Upgrading Forgemarks (<= 35, не Fractured)
    if material_key in {"crimson_copper", "crimson_leather", "crimson_silver"}:
        if item.fractured:
            return False, "Upgrading Forgemark не работает на уже Fractured предмете."
        if ilvl > 35:
            return False, f"Кап Upgrading Forgemark — ilvl 35 (у предмета ilvl {ilvl})."
        req_fam = {"crimson_copper": "weapon", "crimson_leather": "armour", "crimson_silver": "jewelry"}[material_key]
        return (True, "OK") if fam == req_fam else (False, f"Нужен слот {req_fam}, а не {fam}.")

    # Basic Fracturing Forgemarks (<= 64, не Fractured)
    if material_key in {"crimson_iron", "scarlet_hide", "vermilion_gold"}:
        if item.fractured:
            return False, "Предмет уже Fractured — повторный Reforge у Варрика закрыт."
        if ilvl > 64:
            return False, f"Basic Forgemark ограничен ilvl 64 (у предмета ilvl {ilvl})."
        req_fam = {"crimson_iron": "weapon", "scarlet_hide": "armour", "vermilion_gold": "jewelry"}[material_key]
        return (True, "OK") if fam == req_fam else (False, f"Нужен слот {req_fam}, а не {fam}.")

    # Greater / Perfect Fracturing Forgemarks (35+ / 50+, не Fractured)
    if material_key in {"sanguine_iron", "incurable_hide", "auric_gold", "sovereign_iron", "undying_hide", "eternal_gold"}:
        if item.fractured:
            return False, "Предмет уже Fractured — повторный Reforge закрыт."
        min_ilvl = 50 if material_key in {"sovereign_iron", "undying_hide", "eternal_gold"} else 35
        if ilvl < min_ilvl:
            return False, f"Слишком низкий ilvl ({ilvl} < {min_ilvl})."
        req_fam = (
            "weapon" if "iron" in material_key
            else ("armour" if "hide" in material_key else "jewelry")
        )
        return (True, "OK") if fam == req_fam else (False, f"Нужен слот {req_fam}, а не {fam}.")

    # Bloodvials (65+, не Fractured, нужен суффикс, Eldra НЕ работает на поясах!)
    if material_key.startswith("bloodvial_"):
        if item.fractured:
            return False, "Bloodvial нельзя применять к уже Fractured-вещи на станке Варрика."
        if ilvl < 65:
            return False, f"Bloodvials — эндгейм-инструмент от ilvl 65+ (сейчас {ilvl})."
        if int(cnt["suffixes"]) < 1:
            return False, "Нужен хотя бы 1 суффикс для замены на Bloodmark."
        if material_key == "bloodvial_komaki":
            return (True, "OK") if fam == "weapon" else (False, "Komaki работает только на оружии.")
        if material_key == "bloodvial_eldra":
            return (True, "OK") if (fam == "armour" and cls_norm != "belts") else (False, "Eldra работает на броне (кроме поясов).")
        if material_key == "bloodvial_rithva":
            return (True, "OK") if cls_norm in {"amulets", "rings"} else (False, "Rithva работает только на амулетах и кольцах.")
        if material_key == "bloodvial_sevira":
            return (True, "OK") if cls_norm in {"amulets", "belts"} else (False, "Sevira работает только на амулетах и поясах.")

    # Bones (Desecration — макс. 1)
    if any(material_key.startswith(p) for p in ("gnawed_", "preserved_", "ancient_")):
        if bool(cnt["has_desecrated"]):
            return False, "На предмете уже есть Desecrated-мод (макс. 1; сброс только через Omen of Light)."
        req_fam = "weapon" if "jawbone" in material_key else ("armour" if "rib" in material_key else "jewelry")
        if fam != req_fam:
            return False, f"Кость для слота {req_fam}, а предмет — {fam}."
        if material_key.startswith("gnawed_") and ilvl > 64:
            return False, f"Gnawed Bone ограничен ilvl 64 (у предмета {ilvl})."
        if material_key.startswith("ancient_") and ilvl < 65:
            return False, f"Ancient Bone бессмыслен до эндгейма (ilvl {ilvl} < 65)."
        return True, "OK"

    # Abyss / Ritual Omens
    if material_key == "omen_light":
        return (True, "OK") if bool(cnt["has_desecrated"]) else (False, "Omen of Light работает только при наличии Desecrated-мода.")
    if material_key in {"omen_sinistral_necro", "omen_dextral_necro", "omen_abyssal_echoes"}:
        return (True, "OK") if not bool(cnt["has_desecrated"]) else (False, "Desecrated-мод уже стоит на предмете.")

    return False, "Неподдерживаемая комбинация состояния и материала."


def list_legal_material_keys(item: ParsedItem, is_equipped: bool = False) -> list[str]:
    return [
        k for k in MATERIAL_SPECS
        if evaluate_legality(item, k, is_equipped=is_equipped)[0]
    ]


def infer_spent_material(
    prev_item: ParsedItem | None,
    new_item: ParsedItem,
) -> tuple[str | None, str]:
    """Автоматически угадывает потраченную сферу по изменению состояния предмета для Project Lock."""
    if prev_item is None:
        return None, "Исходная база"

    fam = slot_family(new_item.item_class)
    ilvl = int(new_item.item_level or 1)

    if not prev_item.corrupted and new_item.corrupted:
        return "vaal", "Авто: Vaal Orb"

    if new_item.sockets > prev_item.sockets and prev_item.rarity == new_item.rarity:
        return "artificer", "Авто: Artificer's Orb"

    old_mods = [m.text for m in prev_item.mods if m.kind in {"explicit", "fractured", "desecrated"}]
    new_mods = [m.text for m in new_item.mods if m.kind in {"explicit", "fractured", "desecrated"}]
    added = [m for m in new_mods if m not in set(old_mods)]
    removed = [m for m in old_mods if m not in set(new_mods)]

    if prev_item.rarity == "Normal" and new_item.rarity == "Magic":
        return "transmute", "Авто: Orb of Transmutation"
    if prev_item.rarity == "Normal" and new_item.rarity == "Rare":
        return "alchemy", "Авто: Orb of Alchemy"
    if prev_item.rarity == "Magic" and new_item.rarity == "Magic":
        if len(added) >= 1 and not removed:
            return "augment", "Авто: Orb of Augmentation"
        if len(removed) >= 1 and not added:
            return "annulment", "Авто: Orb of Annulment"
    if prev_item.rarity == "Magic" and new_item.rarity == "Rare":
        if len(added) <= 1:
            return "regal", "Авто: Regal Orb"
        return "alchemy", "Авто: Alchemy / Essence"

    prev_des = any(m.kind == "desecrated" for m in prev_item.mods)
    new_des = any(m.kind == "desecrated" for m in new_item.mods)
    if not prev_des and new_des:
        tier = "gnawed" if ilvl <= 64 else "preserved"
        bone = f"{tier}_{'jawbone' if fam == 'weapon' else ('rib' if fam == 'armour' else 'collarbone')}"
        return bone, f"Авто: {MATERIAL_SPECS[bone].names[0]}"
    if prev_des and not new_des:
        return "omen_light", "Авто: Omen of Light"

    if not prev_item.fractured and new_item.fractured:
        if not removed and not added:
            return "fracturing_orb", "Авто: Fracturing Orb"
        if ilvl <= 35:
            k = {"weapon": "crimson_copper", "armour": "crimson_leather", "jewelry": "crimson_silver"}.get(fam)
            return k, "Авто: Upgrading Forgemark"
        if ilvl <= 64:
            k = {"weapon": "crimson_iron", "armour": "scarlet_hide", "jewelry": "vermilion_gold"}.get(fam)
            return k, "Авто: Basic Forgemark"
        k = {"weapon": "sanguine_iron", "armour": "incurable_hide", "jewelry": "auric_gold"}.get(fam)
        return k, "Авто: Greater Forgemark"

    if prev_item.rarity == "Rare" and new_item.rarity == "Rare":
        if len(added) == 1 and len(removed) == 0:
            return "exalted", "Авто: Exalted Orb"
        if len(added) == 2 and len(removed) == 0:
            return "omen_greater_exalt", "Авто: Greater Exaltation"
        if len(added) == 0 and len(removed) == 1:
            return "annulment", "Авто: Orb of Annulment"
        if len(added) >= 1 and len(removed) >= 1:
            return "chaos", "Авто: Chaos Orb"
        if old_mods != new_mods:
            return "divine", "Авто: Divine Orb"

    return None, "Авто: Шаг (проверь сферу)"