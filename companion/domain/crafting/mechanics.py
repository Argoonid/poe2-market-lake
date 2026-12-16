from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class Repeatability(str, Enum):
    ONE_SHOT = "one_shot"
    RESETTABLE_SLOT = "resettable_slot"
    REPEATABLE_SPAM = "repeatable_spam"


@dataclass(frozen=True, slots=True)
class MaterialSpec:
    key: str
    names: tuple[str, ...]
    tier: str
    repeatability: Repeatability
    est_gold: int
    reset_material_key: str | None = None
    rule_hint: str = ""
    market_stance: str = "neutral"  # hold | flip_only | neutral


MATERIAL_SPECS: dict[str, MaterialSpec] = {
    # Базовые орбы (точные комиссии Currency Exchange 1.0 за 1 запрошенную единицу)
    "transmute": MaterialSpec("transmute", ("Orb of Transmutation",), "campaign", Repeatability.ONE_SHOT, 50, rule_hint="Normal -> Magic (1 мод, отката нет)."),
    "augment": MaterialSpec("augment", ("Orb of Augmentation",), "campaign", Repeatability.ONE_SHOT, 200, rule_hint="Magic (1 мод) -> Magic (2 мода)."),
    "alchemy": MaterialSpec("alchemy", ("Orb of Alchemy",), "campaign", Repeatability.ONE_SHOT, 200, rule_hint="Normal / Magic -> 4-модная Rare (сбрасывает старые моды синьки!)."),
    "regal": MaterialSpec("regal", ("Regal Orb",), "campaign", Repeatability.ONE_SHOT, 120, rule_hint="Строго Magic -> Rare (+1 мод). На Rare не работает."),
    "exalted": MaterialSpec("exalted", ("Exalted Orb",), "liquid", Repeatability.REPEATABLE_SPAM, 120, rule_hint="Rare с открытым слотом (< 6 модов). В 65+ уступает Greater Exalt."),
    "greater_exalted": MaterialSpec("greater_exalted", ("Greater Exalted Orb",), "endgame", Repeatability.REPEATABLE_SPAM, 500, rule_hint="Rare с открытым слотом (мин. ур. мода 35+): режет пул мусора вдвое."),
    "chaos": MaterialSpec("chaos", ("Chaos Orb",), "liquid", Repeatability.REPEATABLE_SPAM, 160, rule_hint="Rare: меняет 1 случайный не-Fractured мод — повторяемый спам."),
    "greater_chaos": MaterialSpec("greater_chaos", ("Greater Chaos Orb",), "endgame", Repeatability.REPEATABLE_SPAM, 600, rule_hint="Rare: меняет 1 не-Fractured мод с повышенным мин. уровнем."),
    "annulment": MaterialSpec("annulment", ("Orb of Annulment",), "endgame", Repeatability.REPEATABLE_SPAM, 1000, rule_hint="Удаляет 1 случайный не-Fractured мод (Magic/Rare)."),
    "divine": MaterialSpec("divine", ("Divine Orb",), "endgame", Repeatability.REPEATABLE_SPAM, 800, rule_hint="Перекручивает числа внутри тиров; выгоден как валюта продажи пачками (800g).", market_stance="hold"),
    "artificer": MaterialSpec("artificer", ("Artificer's Orb",), "campaign", Repeatability.ONE_SHOT, 1000, rule_hint="Пробивает сокет под руны (делать заранее до финального крафта)."),
    "vaal": MaterialSpec("vaal", ("Vaal Orb",), "corrupt", Repeatability.ONE_SHOT, 160, rule_hint="Необратимое осквернение. Запрещено на надетом слоте; режет цену 65+ шлемов на ~50%."),
    "fracturing_orb": MaterialSpec("fracturing_orb", ("Fracturing Orb",), "endgame", Repeatability.ONE_SHOT, 1000, rule_hint="Rare без Fractured и >=4 модов (трюк 1-из-3: 3 мода + нераскрытый Desecrated).", market_stance="flip_only"),
    # Upgrading Forgemarks (кап ilvl 35, +1 тир и делает мод Fractured!)
    "crimson_copper": MaterialSpec("crimson_copper", ("Crimson Copper", "Crimson Copper Forgemark"), "campaign", Repeatability.ONE_SHOT, 600, rule_hint="Оружие <=35 ilvl: +1 тир выбранного мода и делает его Fractured (1×)."),
    "crimson_leather": MaterialSpec("crimson_leather", ("Crimson Leather", "Crimson Leather Forgemark"), "campaign", Repeatability.ONE_SHOT, 600, rule_hint="Броня/пояс <=35 ilvl: +1 тир выбранного мода и делает его Fractured (1×)."),
    "crimson_silver": MaterialSpec("crimson_silver", ("Crimson Silver", "Crimson Silver Forgemark"), "campaign", Repeatability.ONE_SHOT, 600, rule_hint="Бижутерия <=35 ilvl: +1 тир выбранного мода и делает его Fractured (1×)."),
    # Basic Fracturing Forgemarks (кап ilvl 64)
    "crimson_iron": MaterialSpec("crimson_iron", ("Crimson Iron",), "campaign", Repeatability.ONE_SHOT, 800, rule_hint="Оружие Rare <=64 без Fractured: 1–3 мусорных мода -> Fractured у Варрика (1×)."),
    "scarlet_hide": MaterialSpec("scarlet_hide", ("Scarlet Hide",), "campaign", Repeatability.ONE_SHOT, 800, rule_hint="Броня Rare <=64 без Fractured: 1–3 мусорных мода -> Fractured у Варрика (1×)."),
    "vermilion_gold": MaterialSpec("vermilion_gold", ("Vermilion Gold",), "campaign", Repeatability.ONE_SHOT, 900, rule_hint="Бижа Rare <=64 без Fractured: 1–3 мусорных мода -> Fractured у Варрика (1×)."),
    # Greater Fracturing Forgemarks (эндгейм 35+, без капа 64)
    "sanguine_iron": MaterialSpec("sanguine_iron", ("Sanguine Iron",), "mid", Repeatability.ONE_SHOT, 2500, rule_hint="Оружие Rare без Fractured (мин. ур. мода 35+): 1 Reforge у Варрика."),
    "incurable_hide": MaterialSpec("incurable_hide", ("Incurable Hide",), "mid", Repeatability.ONE_SHOT, 2000, rule_hint="Броня Rare без Fractured (мин. ур. мода 35+): 1 Reforge у Варрика."),
    "auric_gold": MaterialSpec("auric_gold", ("Auric Gold",), "mid", Repeatability.ONE_SHOT, 2500, rule_hint="Бижа Rare без Fractured (мин. ур. мода 35+): 1 Reforge у Варрика."),
    # Perfect Fracturing Forgemarks (эндгейм 50+)
    "sovereign_iron": MaterialSpec("sovereign_iron", ("Sovereign Iron",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Оружие Rare без Fractured (мин. ур. мода 50+): топовый Reforge."),
    "undying_hide": MaterialSpec("undying_hide", ("Undying Hide",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Броня Rare без Fractured (мин. ур. мода 50+): топовый Reforge."),
    "eternal_gold": MaterialSpec("eternal_gold", ("Eternal Gold",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Бижа Rare без Fractured (мин. ур. мода 50+): топовый Reforge."),
    # Bloodvials (65+, замена суффикса на Bloodmark, макс. 1)
    "bloodvial_komaki": MaterialSpec("bloodvial_komaki", ("Bloodvial of Komaki",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Оружие 65+ (есть суффикс): заменяет суффикс на Bloodmark (макс. 1)."),
    "bloodvial_eldra": MaterialSpec("bloodvial_eldra", ("Bloodvial of Eldra",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Броня 65+ (НЕ пояса!): заменяет суффикс на Bloodmark (макс. 1)."),
    "bloodvial_rithva": MaterialSpec("bloodvial_rithva", ("Bloodvial of Rithva",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Амулет/кольцо 65+: заменяет суффикс на Bloodmark (макс. 1)."),
    "bloodvial_sevira": MaterialSpec("bloodvial_sevira", ("Bloodvial of Sevira",), "endgame", Repeatability.ONE_SHOT, 4500, rule_hint="Амулет/пояс 65+: заменяет суффикс на Bloodmark (макс. 1)."),
    # Abyss / Desecration кости (макс. 1 Desecrated-мод; сброс только через Omen of Light)
    "gnawed_jawbone": MaterialSpec("gnawed_jawbone", ("Gnawed Jawbone",), "campaign", Repeatability.RESETTABLE_SLOT, 400, reset_material_key="omen_light", rule_hint="Оружие Rare <=64: 1 Desecrated-мод (выбор 1 из 3 в Well of Souls)."),
    "gnawed_rib": MaterialSpec("gnawed_rib", ("Gnawed Rib",), "campaign", Repeatability.RESETTABLE_SLOT, 400, reset_material_key="omen_light", rule_hint="Броня Rare <=64: 1 Desecrated-мод (1 из 3 в Well of Souls)."),
    "gnawed_collarbone": MaterialSpec("gnawed_collarbone", ("Gnawed Collarbone",), "campaign", Repeatability.RESETTABLE_SLOT, 400, reset_material_key="omen_light", rule_hint="Бижа Rare <=64: 1 Desecrated-мод (1 из 3 в Well of Souls)."),
    "preserved_jawbone": MaterialSpec("preserved_jawbone", ("Preserved Jawbone",), "mid", Repeatability.RESETTABLE_SLOT, 900, reset_material_key="omen_light", rule_hint="Оружие Rare: 1 Desecrated-мод (1 из 3). Сброс через Omen of Light.", market_stance="flip_only"),
    "preserved_rib": MaterialSpec("preserved_rib", ("Preserved Rib",), "mid", Repeatability.RESETTABLE_SLOT, 900, reset_material_key="omen_light", rule_hint="Броня Rare: 1 Desecrated-мод (1 из 3). Сброс через Omen of Light.", market_stance="flip_only"),
    "preserved_collarbone": MaterialSpec("preserved_collarbone", ("Preserved Collarbone",), "mid", Repeatability.RESETTABLE_SLOT, 1100, reset_material_key="omen_light", rule_hint="Бижа Rare: 1 Desecrated-мод (1 из 3). Сброс через Omen of Light.", market_stance="flip_only"),
    "ancient_jawbone": MaterialSpec("ancient_jawbone", ("Ancient Jawbone",), "endgame", Repeatability.RESETTABLE_SLOT, 3000, reset_material_key="omen_light", rule_hint="Оружие Rare 65+: топ Desecrated-мод (мин. ур. ~40)."),
    "ancient_rib": MaterialSpec("ancient_rib", ("Ancient Rib",), "endgame", Repeatability.RESETTABLE_SLOT, 3000, reset_material_key="omen_light", rule_hint="Броня Rare 65+: топ Desecrated-мод (мин. ур. ~40)."),
    "ancient_collarbone": MaterialSpec("ancient_collarbone", ("Ancient Collarbone",), "endgame", Repeatability.RESETTABLE_SLOT, 3000, reset_material_key="omen_light", rule_hint="Бижа Rare 65+: топ Desecrated-мод (мин. ур. ~40)."),
    # Omens & Essences
    "omen_greater_exalt": MaterialSpec("omen_greater_exalt", ("Omen of Greater Exaltation",), "mid", Repeatability.REPEATABLE_SPAM, 1200, rule_hint="С Exalted при 2+ открытых слотах: добавляет +2 мода за клик."),
    "omen_sinistral_necro": MaterialSpec("omen_sinistral_necro", ("Omen of Sinistral Necromancy",), "mid", Repeatability.ONE_SHOT, 1800, rule_hint="Направляет кость Desecration строго в префикс."),
    "omen_dextral_necro": MaterialSpec("omen_dextral_necro", ("Omen of Dextral Necromancy",), "mid", Repeatability.ONE_SHOT, 1800, rule_hint="Направляет кость Desecration строго в суффикс."),
    "omen_abyssal_echoes": MaterialSpec("omen_abyssal_echoes", ("Omen of Abyssal Echoes",), "endgame", Repeatability.ONE_SHOT, 3500, rule_hint="Даёт 1 реролл 3 вариантов в Well of Souls."),
    "omen_whittling": MaterialSpec("omen_whittling", ("Omen of Whittling",), "endgame", Repeatability.REPEATABLE_SPAM, 5000, rule_hint="С Chaos: гарантированно перекручивает мод с наименьшим ilvl."),
    "omen_light": MaterialSpec("omen_light", ("Omen of Light",), "endgame", Repeatability.REPEATABLE_SPAM, 1000, rule_hint="Чисто удаляет Desecrated-мод (исторически дорожает по ходу лиги).", market_stance="hold"),
    "greater_essence_haste": MaterialSpec("greater_essence_haste", ("Greater Essence of Haste",), "mid", Repeatability.ONE_SHOT, 1000, rule_hint="Строго Magic -> Rare с гарантированным целевым модом."),
    "perfect_essence_battle": MaterialSpec("perfect_essence_battle", ("Perfect Essence of Battle",), "endgame", Repeatability.RESETTABLE_SLOT, 2500, rule_hint="Строго Rare: удаляет 1 случайный мод и ставит целевой (макс. 1 Essence-мод)."),
}

STRATEGIES: dict[str, dict[str, str]] = {
    "own_stock": {
        "title": "Из запасов / Эконом",
        "desc": "Приоритет шагов, которые покрываются твоими текущими стеками валюты и минимальным риском.",
    },
    "safe_okup": {
        "title": "Быстрый окуп",
        "desc": "Минимум шагов и затрат, ранний выход (1.3–1.6×) без дорогого спама.",
    },
    "balanced_ev": {
        "title": "Оптимальный EV",
        "desc": "Лучший баланс Forward EV, шанса попадания и Pivot-выхода на нецелевом T1–T2.",
    },
    "max_win": {
        "title": "Макс-выхлоп / Риск",
        "desc": "Открывает эндгейм-ветки (Greater/Perfect Forgemarks, Fracturing, Bloodvials, Omens).",
    },
}

LEGACY_STRATEGY_MAP: dict[str, str] = {
    "controlled_gamble": "balanced_ev",
    "profit_ev": "safe_okup",
    "self_craft": "own_stock",
}

PLAYBOOKS: dict[str, dict[str, Any]] = {
    "forgemark_sub64": {
        "title": "1.0 Бюджетный мульти-Forgemark (<= 64) -> Варрик -> Gnawed Bone",
        "ilvl_hint": "36–64",
        "slot_focus": "any",
        "default_material_by_family": {"weapon": "crimson_iron", "armour": "scarlet_hide", "jewelry": "vermilion_gold"},
    },
    "forgemark_bloodvial_endgame": {
        "title": "1.0 Эндгейм Forgemark (Greater/Perfect) + Bloodvial (65+)",
        "ilvl_hint": "65+",
        "slot_focus": "any",
        "default_material_by_family": {"weapon": "sanguine_iron", "armour": "incurable_hide", "jewelry": "auric_gold"},
    },
    "clean_base_essence": {
        "title": "Чистая база (Normal/Magic) -> Essence / Regal -> Bone",
        "ilvl_hint": "1–82+",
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


def normalize_strategy(raw: str | None) -> str:
    if not raw:
        return "balanced_ev"
    low = raw.strip().lower()
    if low in STRATEGIES:
        return low
    return LEGACY_STRATEGY_MAP.get(low, "balanced_ev")


def get_material_mechanic(material_key: str) -> MaterialSpec | None:
    return MATERIAL_SPECS.get(material_key)