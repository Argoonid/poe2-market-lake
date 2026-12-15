from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class Repeatability(str, Enum):
    ONE_SHOT = "one_shot"                # Строго 1 раз на предмет; N попыток = N разных баз
    RESETTABLE_SLOT = "resettable_slot"  # 1 слот на вещь; повтор только через дорогой сброс (Omen of Light)
    REPEATABLE_SPAM = "repeatable_spam"  # Повторяемый спам по незалоченным модам на 1 предмете


@dataclass(frozen=True, slots=True)
class MaterialSpec:
    key: str
    names: tuple[str, ...]
    tier: str
    repeatability: Repeatability
    est_gold: int
    reset_material_key: str | None = None
    rule_hint: str = ""


MATERIAL_SPECS: dict[str, MaterialSpec] = {
    # Базовые орбы
    "transmute": MaterialSpec("transmute", ("Orb of Transmutation",), "campaign", Repeatability.ONE_SHOT, 50, rule_hint="Normal -> Magic (1 раз, отката нет)."),
    "augment": MaterialSpec("augment", ("Orb of Augmentation",), "campaign", Repeatability.ONE_SHOT, 50, rule_hint="Добавляет 2-й мод на Magic-базу (1 раз)."),
    "alchemy": MaterialSpec("alchemy", ("Orb of Alchemy",), "campaign", Repeatability.ONE_SHOT, 120, rule_hint="Normal/Magic -> 4-модная Rare (1 раз)."),
    "regal": MaterialSpec("regal", ("Regal Orb",), "campaign", Repeatability.ONE_SHOT, 250, rule_hint="Magic -> Rare (+1 мод, 1 раз)."),
    "exalted": MaterialSpec("exalted", ("Exalted Orb",), "liquid", Repeatability.REPEATABLE_SPAM, 400, rule_hint="Добавляет мод в открытый слот (пока есть места до 6/6)."),
    "greater_exalted": MaterialSpec("greater_exalted", ("Greater Exalted Orb",), "endgame", Repeatability.REPEATABLE_SPAM, 1200, rule_hint="Exalt с повышенным мин. уровнем мода."),
    "chaos": MaterialSpec("chaos", ("Chaos Orb",), "liquid", Repeatability.REPEATABLE_SPAM, 600, rule_hint="Меняет 1 случайный не-Fractured мод — полноценный спам на 1 вещи."),
    "greater_chaos": MaterialSpec("greater_chaos", ("Greater Chaos Orb",), "endgame", Repeatability.REPEATABLE_SPAM, 1500, rule_hint="Меняет 1 не-Fractured мод с повышенным мин. уровнем."),
    "divine": MaterialSpec("divine", ("Divine Orb",), "endgame", Repeatability.REPEATABLE_SPAM, 4000, rule_hint="Перекручивает только числовые роллы внутри текущих тиров."),
    "vaal": MaterialSpec("vaal", ("Vaal Orb",), "corrupt", Repeatability.ONE_SHOT, 500, rule_hint="Финальное необратимое осквернение (1 раз, после него крафт закрыт)."),
    "fracturing_orb": MaterialSpec("fracturing_orb", ("Fracturing Orb",), "endgame", Repeatability.ONE_SHOT, 3500, rule_hint="1 раз на вещь (нужно ровно 4 fracturable-мода ради шанса 25%). При промахе нужна новая база."),
    # Upgrading Forgemarks (до ilvl 35, +1 тир на станке Варрика)
    "crimson_copper": MaterialSpec("crimson_copper", ("Crimson Copper", "Crimson Copper Forgemark"), "campaign", Repeatability.ONE_SHOT, 600, rule_hint="Кап ilvl 35: сохраняет выбранный мод и апает тир на +1 (1 Reforge на вещь)."),
    "crimson_leather": MaterialSpec("crimson_leather", ("Crimson Leather", "Crimson Leather Forgemark"), "campaign", Repeatability.ONE_SHOT, 600, rule_hint="Кап ilvl 35: сохраняет выбранный мод брони и апает тир на +1."),
    "crimson_silver": MaterialSpec("crimson_silver", ("Crimson Silver", "Crimson Silver Forgemark"), "campaign", Repeatability.ONE_SHOT, 600, rule_hint="Кап ilvl 35: сохраняет выбранный мод бижутерии и апает тир на +1."),
    # Basic Fracturing Forgemarks (кап ilvl 64)
    "crimson_iron": MaterialSpec("crimson_iron", ("Crimson Iron",), "campaign", Repeatability.ONE_SHOT, 800, rule_hint="ONE-SHOT (ilvl <= 64): пометь 1–3 мусорных мода и сделай 1 Reforge у Варрика. Повторно на ту же вещь нельзя."),
    "scarlet_hide": MaterialSpec("scarlet_hide", ("Scarlet Hide",), "campaign", Repeatability.ONE_SHOT, 800, rule_hint="ONE-SHOT (ilvl <= 64): пометь 1–3 мусорных мода брони и сделай 1 Reforge у Варрика."),
    "vermilion_gold": MaterialSpec("vermilion_gold", ("Vermilion Gold",), "campaign", Repeatability.ONE_SHOT, 900, rule_hint="ONE-SHOT (ilvl <= 64): пометь 1–3 мусорных мода бижи и сделай 1 Reforge у Варрика."),
    # Greater Fracturing Forgemarks (эндгейм 65+, мин. ур. мода 35+)
    "sanguine_iron": MaterialSpec("sanguine_iron", ("Sanguine Iron",), "mid", Repeatability.ONE_SHOT, 2500, rule_hint="ONE-SHOT (эндгейм 65+, ур. мода 35+): один Reforge у Варрика, повторно нельзя."),
    "incurable_hide": MaterialSpec("incurable_hide", ("Incurable Hide",), "mid", Repeatability.ONE_SHOT, 2000, rule_hint="ONE-SHOT (эндгейм 65+, ур. мода 35+): один Reforge брони у Варрика."),
    "auric_gold": MaterialSpec("auric_gold", ("Auric Gold",), "mid", Repeatability.ONE_SHOT, 2500, rule_hint="ONE-SHOT (эндгейм 65+, ур. мода 35+): один Reforge бижи у Варрика."),
    # Perfect Fracturing Forgemarks (эндгейм 65+, мин. ур. мода 50+)
    "sovereign_iron": MaterialSpec("sovereign_iron", ("Sovereign Iron",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (эндгейм, ур. мода 50+): топовый Reforge оружия."),
    "undying_hide": MaterialSpec("undying_hide", ("Undying Hide",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (эндгейм, ур. мода 50+): топовый Reforge брони."),
    "eternal_gold": MaterialSpec("eternal_gold", ("Eternal Gold",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (эндгейм, ур. мода 50+): топовый Reforge бижи."),
    # Bloodvials (65+, макс 1 Bloodmark на вещь)
    "bloodvial_komaki": MaterialSpec("bloodvial_komaki", ("Bloodvial of Komaki",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (макс. 1 Bloodmark): заменяет суффикс оружия."),
    "bloodvial_eldra": MaterialSpec("bloodvial_eldra", ("Bloodvial of Eldra",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (макс. 1 Bloodmark): заменяет суффикс брони."),
    "bloodvial_rithva": MaterialSpec("bloodvial_rithva", ("Bloodvial of Rithva",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (макс. 1 Bloodmark): заменяет суффикс бижи."),
    "bloodvial_sevira": MaterialSpec("bloodvial_sevira", ("Bloodvial of Sevira",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="ONE-SHOT (макс. 1 Bloodmark): заменяет суффикс пояса/амулета."),
    # Abyss / Desecration кости (1 Desecrated-мод на вещь; сброс только через Omen of Light)
    "gnawed_jawbone": MaterialSpec("gnawed_jawbone", ("Gnawed Jawbone",), "campaign", Repeatability.RESETTABLE_SLOT, 400, reset_material_key="omen_light", rule_hint="1 Desecrated-мод (выбор 1 из 3 в Well of Souls, ilvl <= 64). В кампании фактически одноразовый."),
    "gnawed_rib": MaterialSpec("gnawed_rib", ("Gnawed Rib",), "campaign", Repeatability.RESETTABLE_SLOT, 400, reset_material_key="omen_light", rule_hint="1 Desecrated-мод брони (1 из 3, ilvl <= 64)."),
    "gnawed_collarbone": MaterialSpec("gnawed_collarbone", ("Gnawed Collarbone",), "campaign", Repeatability.RESETTABLE_SLOT, 400, reset_material_key="omen_light", rule_hint="1 Desecrated-мод бижи (1 из 3, ilvl <= 64)."),
    "preserved_jawbone": MaterialSpec("preserved_jawbone", ("Preserved Jawbone",), "mid", Repeatability.RESETTABLE_SLOT, 900, reset_material_key="omen_light", rule_hint="1 Desecrated-мод оружия (1 из 3). Повтор возможен только после Omen of Light."),
    "preserved_rib": MaterialSpec("preserved_rib", ("Preserved Rib",), "mid", Repeatability.RESETTABLE_SLOT, 900, reset_material_key="omen_light", rule_hint="1 Desecrated-мод брони (1 из 3). Повтор только после Omen of Light."),
    "preserved_collarbone": MaterialSpec("preserved_collarbone", ("Preserved Collarbone",), "mid", Repeatability.RESETTABLE_SLOT, 1100, reset_material_key="omen_light", rule_hint="1 Desecrated-мод бижи (1 из 3). Повтор только после Omen of Light."),
    "ancient_jawbone": MaterialSpec("ancient_jawbone", ("Ancient Jawbone",), "endgame", Repeatability.RESETTABLE_SLOT, 3000, reset_material_key="omen_light", rule_hint="Топ Desecrated оружия (мин. ур. ~40). Повтор только через Omen of Light."),
    "ancient_rib": MaterialSpec("ancient_rib", ("Ancient Rib",), "endgame", Repeatability.RESETTABLE_SLOT, 3000, reset_material_key="omen_light", rule_hint="Топ Desecrated брони. Повтор только через Omen of Light."),
    "ancient_collarbone": MaterialSpec("ancient_collarbone", ("Ancient Collarbone",), "endgame", Repeatability.RESETTABLE_SLOT, 3000, reset_material_key="omen_light", rule_hint="Топ Desecrated бижи. Повтор только через Omen of Light."),
    # Omens & Essences
    "omen_greater_exalt": MaterialSpec("omen_greater_exalt", ("Omen of Greater Exaltation",), "mid", Repeatability.REPEATABLE_SPAM, 1200, rule_hint="Удваивает Exalt (+2 мода при 2+ открытых слотах)."),
    "omen_sinistral_necro": MaterialSpec("omen_sinistral_necro", ("Omen of Sinistral Necromancy",), "mid", Repeatability.ONE_SHOT, 1800, rule_hint="Направляет Desecration строго в префикс."),
    "omen_dextral_necro": MaterialSpec("omen_dextral_necro", ("Omen of Dextral Necromancy",), "mid", Repeatability.ONE_SHOT, 1800, rule_hint="Направляет Desecration строго в суффикс."),
    "omen_abyssal_echoes": MaterialSpec("omen_abyssal_echoes", ("Omen of Abyssal Echoes",), "endgame", Repeatability.ONE_SHOT, 3500, rule_hint="Даёт 1 реролл выбора из 3 в Well of Souls."),
    "omen_whittling": MaterialSpec("omen_whittling", ("Omen of Whittling",), "endgame", Repeatability.REPEATABLE_SPAM, 5000, rule_hint="С Chaos: перекручивает мод с наименьшим ilvl — повторяемо на топовых базах."),
    "omen_light": MaterialSpec("omen_light", ("Omen of Light",), "endgame", Repeatability.REPEATABLE_SPAM, 5500, rule_hint="Чисто удаляет Desecrated-мод для повторного броска кости."),
    "greater_essence_haste": MaterialSpec("greater_essence_haste", ("Greater Essence of Haste",), "mid", Repeatability.ONE_SHOT, 1000, rule_hint="ONE-SHOT: переводит Magic -> Rare с гарантированным целевым модом."),
    "perfect_essence_battle": MaterialSpec("perfect_essence_battle", ("Perfect Essence of Battle",), "endgame", Repeatability.RESETTABLE_SLOT, 2500, rule_hint="Удаляет 1 случайный мод на Rare и ставит целевой (макс. 1 Essence-мод)."),
}

PLAYBOOKS: dict[str, dict[str, Any]] = {
    "forgemark_sub64": {
        "title": "1.0 Бюджетный мульти-Forgemark (ilvl <= 64) -> Варрик -> Gnawed Bone",
        "ilvl_hint": "36–64",
        "slot_focus": "any",
        "default_material_by_family": {"weapon": "crimson_iron", "armour": "scarlet_hide", "jewelry": "vermilion_gold"},
    },
    "forgemark_bloodvial_endgame": {
        "title": "1.0 Эндгейм Forgemark (Greater/Perfect) + Bloodvial (ilvl 65+)",
        "ilvl_hint": "65+",
        "slot_focus": "any",
        "default_material_by_family": {"weapon": "sanguine_iron", "armour": "incurable_hide", "jewelry": "auric_gold"},
    },
    "clean_base_essence": {
        "title": "Чистая база (ilvl 75–82+) -> Greater Essence -> Exalt/Omen -> Bone",
        "ilvl_hint": "75–82+",
        "slot_focus": "prefix",
        "default_material_by_family": {"weapon": "greater_essence_haste", "armour": "greater_essence_haste", "jewelry": "greater_essence_haste"},
    },
    "fractured_chaos_spam": {
        "title": "Спам по готовому Fractured -> Chaos / Greater Chaos -> Bone",
        "ilvl_hint": "65–82+",
        "slot_focus": "any",
        "default_material_by_family": {"weapon": "chaos", "armour": "chaos", "jewelry": "chaos"},
    },
    "fracture_4mod_gamble": {
        "title": "4-мод Fracture (25%) -> Слив или Спам",
        "ilvl_hint": "65–82+",
        "slot_focus": "any",
        "default_material_by_family": {"weapon": "fracturing_orb", "armour": "fracturing_orb", "jewelry": "fracturing_orb"},
    },
}


def get_material_mechanic(material_key: str) -> MaterialSpec | None:
    return MATERIAL_SPECS.get(material_key)