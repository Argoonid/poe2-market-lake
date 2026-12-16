from __future__ import annotations

import math
from typing import Any

from companion.domain.crafting.catalog import CraftCatalog, normalize_item_class
from companion.domain.crafting.costs import CostResolver
from companion.domain.crafting.legality import (
    evaluate_legality,
    list_legal_material_keys,
    slot_family,
)
from companion.domain.crafting.mechanics import (
    PLAYBOOKS,
    STRATEGIES,
    Repeatability,
    normalize_strategy,
)
from companion.domain.crafting.mod_audit import audit_item_mods
from companion.ingest.item_parser import ParsedItem


def _is_item_equipped(item: ParsedItem, active_char: dict[str, Any] | None) -> bool:
    if not active_char:
        return False
    equipped: dict[str, Any] = active_char.get("equipped") or {}
    for entry in equipped.values():
        if not isinstance(entry, dict):
            continue
        if entry.get("content_hash") and entry["content_hash"] == item.content_hash:
            return True
        if (
            entry.get("name") == item.name
            and normalize_item_class(str(entry.get("item_class", ""))) == normalize_item_class(item.item_class)
            and entry.get("item_level") == item.item_level
        ):
            return True
    return False


def compute_ev_metrics(
    step_cost_ex: float,
    step_gold: int,
    p_hit: float,
    base_cost_ex: float = 0.0,
    target_sell_ex: float | None = None,
    residual_miss_ex: float = 0.0,
) -> dict[str, Any]:
    p = max(0.01, min(1.0, float(p_hit)))
    expected_attempts = round(1.0 / p, 2)
    total_commit_ex = round(base_cost_ex + step_cost_ex, 2)
    break_even_ex = round(max(0.0, (total_commit_ex - (1.0 - p) * residual_miss_ex) / p), 2)

    out: dict[str, Any] = {
        "p_hit_pct": round(p * 100.0, 1),
        "expected_attempts": expected_attempts,
        "step_cost_ex": round(step_cost_ex, 2),
        "step_gold": int(step_gold),
        "base_cost_ex": round(base_cost_ex, 2),
        "break_even_ex": break_even_ex,
        "target_sell_ex": round(target_sell_ex, 2) if target_sell_ex is not None else None,
        "ev_ex": None,
        "roi_pct": None,
        "profit_per_1k_gold": None,
        "recommendation": "NEED_TARGET_PRICE",
    }

    if target_sell_ex is not None and target_sell_ex > 0:
        ev = (p * target_sell_ex) + ((1.0 - p) * residual_miss_ex) - total_commit_ex
        roi = (ev / total_commit_ex) * 100.0 if total_commit_ex > 0 else 0.0
        p1k = (ev / (step_gold / 1000.0)) if step_gold > 0 else None
        out["ev_ex"] = round(ev, 2)
        out["roi_pct"] = round(roi, 1)
        out["profit_per_1k_gold"] = round(p1k, 2) if p1k is not None else None
        if ev > 0 and roi >= 15.0:
            out["recommendation"] = "GO_POSITIVE_EV"
        elif ev > 0:
            out["recommendation"] = "MARGINAL_EV"
        else:
            out["recommendation"] = "STOP_NEGATIVE_EV"
    return out


class CraftGuidebook:
    """Динамический крафт-движок 1.0: жёсткая легальность, аудит модов, 4 стратегии и развилки исходов."""

    def __init__(self, catalog: CraftCatalog, costs: CostResolver) -> None:
        self.catalog = catalog
        self.costs = costs

    def build_guidebook(
        self,
        project: dict[str, Any],
        active_char: dict[str, Any] | None = None,
        step_material_key: str | None = None,
        custom_step_cost_ex: float | None = None,
        custom_p_hit_pct: float | None = None,
    ) -> dict[str, Any]:
        latest_step = project.get("latest_step")
        parsed = ParsedItem.model_validate(latest_step["parsed"]) if latest_step else None
        ilvl = int(project.get("item_level") or (parsed.item_level if parsed else 1) or 1)
        item_class = str(project["item_class"])
        base_type = project.get("base_type")
        fam = slot_family(item_class)
        strategy = normalize_strategy(project.get("mode"))
        pb_key = str(project.get("playbook_key") or "forgemark_sub64")
        playbook = PLAYBOOKS.get(pb_key, PLAYBOOKS["forgemark_sub64"])

        is_equipped = _is_item_equipped(parsed, active_char) if parsed else False
        mod_audit = audit_item_mods(parsed) if parsed else None
        legal_keys = list_legal_material_keys(parsed, is_equipped=is_equipped) if parsed else list(self.costs.list_key_materials())
        legal_materials = [self.costs.resolve_key(k) for k in legal_keys if isinstance(k, str)]
        legal_materials.sort(key=lambda m: (not (m.get("in_stock") or 0), m["price_ex"] is None, m["price_ex"] or 999999.0))

        # Выбираем дерево легальных ходов под текущую стратегию и аудит модов
        sunk_cost = float(project.get("sunk_cost_ex") or 0.0)
        base_cost = float(project.get("base_cost_ex") or 0.0)
        budget_limit = float(project.get("budget_limit_ex") or 30.0)
        remaining_budget = max(0.0, round(budget_limit - sunk_cost, 2))
        target_sell = project.get("target_sell_ex")
        residual_miss = float(project.get("residual_miss_ex") or 0.0)
        target_families: list[str] = list(project.get("target_groups") or [])

        decision_nodes = self._build_decision_nodes(
            parsed=parsed,
            mod_audit=mod_audit,
            legal_keys=set(legal_keys) if parsed else set(),
            strategy=strategy,
            ilvl=ilvl,
            fam=fam,
            item_class=item_class,
            base_type=base_type,
            target_families=target_families,
            remaining_budget=remaining_budget,
            base_cost=base_cost,
            target_sell=target_sell,
            residual_miss=residual_miss,
        )

        # Активный материал для симуляции партии/лесенки: только легальный!
        mat_key = self._pick_active_material(
            requested=step_material_key,
            parsed=parsed,
            is_equipped=is_equipped,
            decision_nodes=decision_nodes,
            legal_keys=legal_keys if parsed else [],
            playbook=playbook,
            fam=fam,
        )
        mat_info = self.costs.resolve_key(mat_key)
        repeatability = Repeatability(mat_info.get("repeatability") or Repeatability.ONE_SHOT.value)

        step_cost_ex = (
            float(custom_step_cost_ex)
            if custom_step_cost_ex is not None
            else float(mat_info["price_ex"] or 1.0)
        )
        step_gold = int(mat_info.get("est_gold") or 500)

        p_hit, p_src = self._estimate_material_hit_prob(
            mat_key=mat_key,
            custom_p_hit_pct=custom_p_hit_pct,
            item_class=item_class,
            base_type=base_type,
            ilvl=ilvl,
            parsed=parsed,
            playbook=playbook,
            target_families=target_families,
        )

        # Повторяемость: спам на 1 вещи vs серия отдельных баз
        reset_info: dict[str, Any] | None = None
        if repeatability == Repeatability.REPEATABLE_SPAM:
            attempt_scope = "SAME_ITEM"
            unit_attempt_cost = step_cost_ex
            scope_warning = f"СПАМ: {mat_info['name']} крутит незалоченные моды на этой вещи ({unit_attempt_cost:.2f} Ex / клик)."
        elif repeatability == Repeatability.RESETTABLE_SLOT:
            attempt_scope = "SINGLE_SLOT_WITH_RESET"
            unit_attempt_cost = step_cost_ex + base_cost
            reset_key = mat_info.get("reset_material_key") or "omen_light"
            reset_mat = self.costs.resolve_key(reset_key)
            reset_price = float(reset_mat["price_ex"] or 0.0)
            reset_info = {
                "reset_material": reset_mat["name"],
                "reset_cost_ex": reset_price,
                "cheaper_to_buy_new_base": (reset_price > base_cost) if reset_price > 0 else True,
            }
            scope_warning = (
                f"1 СЛОТ: {mat_info['name']} (сброс только через {reset_mat['name']} ~{reset_price:.0f} Ex). "
                f"Таблица ниже = партия баз по {unit_attempt_cost:.2f} Ex."
            )
        else:
            attempt_scope = "PER_BASE"
            unit_attempt_cost = step_cost_ex + base_cost
            scope_warning = f"1× на предмет: {mat_info['name']}. При промахе нужна новая база ({unit_attempt_cost:.2f} Ex / база)."

        max_attempts = int(math.floor(remaining_budget / unit_attempt_cost)) if unit_attempt_cost > 0 else 0
        ladder_cap = min(max(max_attempts, 1), 8 if attempt_scope == "SAME_ITEM" else 6) if unit_attempt_cost > 0 else 0

        ladder: list[dict[str, Any]] = []
        forward_positive_until = 0
        for k in range(1, ladder_cap + 1):
            cum_hit = 1.0 - (1.0 - p_hit) ** k
            exp_rolls = cum_hit / p_hit if p_hit > 0 else float(k)
            worst_cost_k = round(k * unit_attempt_cost, 2)
            exp_forward_cost = round(exp_rolls * unit_attempt_cost, 2)
            within_rem = worst_cost_k <= remaining_budget + 1e-6

            fwd_ev = None
            tot_ev = None
            if target_sell is not None and float(target_sell) > 0:
                t_val = float(target_sell)
                miss_value = residual_miss * (1 if attempt_scope == "SAME_ITEM" else exp_rolls)
                fwd_ev = round(cum_hit * t_val + (1.0 - cum_hit) * miss_value - exp_forward_cost, 2)
                tot_ev = round(fwd_ev - sunk_cost, 2)
                if fwd_ev > 0:
                    forward_positive_until = k

            ladder.append(
                {
                    "attempt": k,
                    "unit_label": f"Прокид #{k}" if attempt_scope == "SAME_ITEM" else f"База #{k}",
                    "cum_hit_pct": round(cum_hit * 100.0, 1),
                    "worst_cost_ex": worst_cost_k,
                    "exp_forward_cost_ex": exp_forward_cost,
                    "forward_ev_ex": fwd_ev,
                    "total_ev_ex": tot_ev,
                    "within_remaining_budget": within_rem,
                }
            )

        forward_break_even = round(max(0.0, (unit_attempt_cost - (1.0 - p_hit) * residual_miss) / p_hit), 2)
        cum_prob_in_budget = round((1.0 - (1.0 - p_hit) ** max_attempts) * 100.0, 1) if max_attempts > 0 else 0.0

        mode_verdict, mode_note = self._build_strategy_verdict(
            strategy=strategy,
            attempt_scope=attempt_scope,
            max_attempts=max_attempts,
            remaining_budget=remaining_budget,
            unit_cost=unit_attempt_cost,
            sunk_cost=sunk_cost,
            p_hit=p_hit,
            cum_prob=cum_prob_in_budget,
            target_sell=target_sell,
            forward_break_even=forward_break_even,
            forward_positive_until=forward_positive_until,
            mat_info=mat_info,
        )

        goal_tiers = self._build_goal_tiers(
            ilvl=ilvl,
            strategy=strategy,
            sunk_cost=sunk_cost,
            unit_cost=unit_attempt_cost,
            budget_limit=budget_limit,
            remaining_budget=remaining_budget,
            forward_break_even=forward_break_even,
            target_sell=target_sell,
            residual_miss=residual_miss,
        )

        # Совместимый step_plan из первых 3 узлов дерева
        step_plan = [
            {
                "stage": n["title"],
                "action": n["action"],
                "if_hit": n["outcomes"]["hit"],
                "if_miss": n["outcomes"]["miss"],
            }
            for n in decision_nodes[:3]
        ]

        return {
            "playbook": {"key": pb_key, **playbook},
            "strategy": strategy,
            "strategy_meta": STRATEGIES[strategy],
            "mode": strategy,
            "material": mat_info,
            "legal_materials": legal_materials,
            "mod_audit": mod_audit,
            "decision_nodes": decision_nodes,
            "repeatability": repeatability.value,
            "attempt_scope": attempt_scope,
            "scope_warning": scope_warning,
            "reset_info": reset_info,
            "mode_verdict": mode_verdict,
            "mode_note": mode_note,
            "p_hit_pct": round(p_hit * 100.0, 1),
            "p_source": p_src,
            "step_cost_ex": round(step_cost_ex, 2),
            "unit_attempt_cost_ex": round(unit_attempt_cost, 2),
            "step_gold": step_gold,
            "sunk_cost_ex": round(sunk_cost, 2),
            "remaining_budget_ex": remaining_budget,
            "max_rolls_in_budget": max_attempts,
            "cum_prob_in_budget_pct": cum_prob_in_budget,
            "forward_break_even_ex": forward_break_even,
            "effective_rates": self.costs.get_effective_rates(),
            "step_plan": step_plan,
            "goal_tiers": goal_tiers,
            "ladder": ladder,
        }

    def _build_decision_nodes(
        self,
        parsed: ParsedItem | None,
        mod_audit: dict[str, Any] | None,
        legal_keys: set[str],
        strategy: str,
        ilvl: int,
        fam: str,
        item_class: str,
        base_type: str | None,
        target_families: list[str],
        remaining_budget: float,
        base_cost: float,
        target_sell: float | None,
        residual_miss: float,
    ) -> list[dict[str, Any]]:
        if parsed is None or mod_audit is None:
            return []
        if parsed.corrupted:
            return [
                {
                    "id": "corrupted_stop",
                    "material_key": None,
                    "title": "Финал (Corrupted)",
                    "action": "Крафт необратимо закрыт — оцени вещь на продажу или слот куклы.",
                    "repeatability": Repeatability.ONE_SHOT.value,
                    "cost_ex": 0.0,
                    "in_stock": None,
                    "shortage": 0,
                    "within_budget": True,
                    "p_hit_pct": 100.0,
                    "forward_ev_ex": None,
                    "priority": 100,
                    "outcomes": {"hit": "Продать / надеть.", "pivot": "—", "miss": "Вендор / Disenchant."},
                }
            ]

        keep_mods = [m["label"] for m in mod_audit["mods"] if m["action"] in {"KEEP", "LOCKED"}]
        replace_mods = [m["text"] for m in mod_audit["mods"] if m["action"] == "REPLACE"]
        upgrade_mods = [m["text"] for m in mod_audit["mods"] if m["action"] == "UPGRADE"]

        candidates: list[tuple[str, str, str, dict[str, str], int]] = []

        # --- NORMAL ---
        if parsed.rarity == "Normal":
            if "transmute" in legal_keys:
                candidates.append((
                    "transmute",
                    "1. Перевести в Magic (Transmute)",
                    "Накинь Orb of Transmutation — дешёвая проверка 1-го мода без сжигания Rare-валюты.",
                    {"hit": "Поймал нужный стат -> Augment / Regal / Essence.", "pivot": "—", "miss": "Взять новую белую базу."},
                    95,
                ))
            if "alchemy" in legal_keys:
                candidates.append((
                    "alchemy",
                    "2. Быстрый Rare (Alchemy)",
                    "Сразу 4 мода за 1 клик (имеет смысл на базах среднего уровня или при дефиците времени).",
                    {"hit": "2+ сильных тира -> добив открытого слота.", "pivot": "Продать за пару Ex.", "miss": "3-к-1 (если ilvl 75+) или Disenchant."},
                    70,
                ))

        # --- MAGIC ---
        elif parsed.rarity == "Magic":
            if "augment" in legal_keys:
                candidates.append((
                    "augment",
                    "1. Добрать 2-й мод (Augment)",
                    "Свободен 2-й слот Magic — докинь дешёвый Orb of Augmentation до перевода в Rare.",
                    {"hit": "2 полезных стата -> перевод в Rare (Regal / Greater Essence).", "pivot": "—", "miss": "Если 1-й стат топовый, всё равно можно переводить; иначе слив."},
                    98,
                ))
            if "regal" in legal_keys:
                candidates.append((
                    "regal",
                    "2. Бюджетный Rare (Regal Orb)",
                    f"Сохраняет сильные моды ({', '.join(keep_mods[:2]) or 'текущие'}) и добавляет 3-й мод.",
                    {"hit": "3 рабочих стата -> открытый слот добить Bone / Exalt.", "pivot": "Быстрая продажа (Quick-Flip).", "miss": "При ilvl <= 64 -> Basic Forgemark по мусору или слив."},
                    88 if strategy in {"own_stock", "safe_okup"} else 76,
                ))
            if "greater_essence_haste" in legal_keys and ilvl >= 65:
                candidates.append((
                    "greater_essence_haste",
                    "3. Гарантированный мод (Greater Essence)",
                    "Переводит Magic -> Rare с гарантированным целевым модом вместо случайного Regal.",
                    {"hit": "2+ сильных мода -> Exalt / Preserved Bone.", "pivot": "Продать полуфабрикатом.", "miss": "3-к-1 Reforge (75+)."},
                    92 if strategy in {"balanced_ev", "max_win"} else 65,
                ))

        # --- RARE ---
        elif parsed.rarity == "Rare":
            # 1. Upgrading Forgemark (<= 35)
            up_fm = {"weapon": "crimson_copper", "armour": "crimson_leather", "jewelry": "crimson_silver"}.get(fam)
            if up_fm and up_fm in legal_keys and (upgrade_mods or keep_mods):
                target_txt = upgrade_mods[0] if upgrade_mods else keep_mods[0]
                candidates.append((
                    up_fm,
                    "Апнуть тир +1 и залочить (Upgrading Forgemark)",
                    f"До ilvl 35 сжигай на Варрике по «{target_txt}» -> станет +1 тир и Fractured.",
                    {"hit": "Сильный Fractured-якорь -> добив открытых слотов.", "pivot": "Носить всю кампанию.", "miss": "Шанс 100%, промаха нет."},
                    94,
                ))

            # 2. Basic Forgemark (<= 64, есть мусорные моды)
            basic_fm = {"weapon": "crimson_iron", "armour": "scarlet_hide", "jewelry": "vermilion_gold"}.get(fam)
            if basic_fm and basic_fm in legal_keys and replace_mods:
                candidates.append((
                    basic_fm,
                    f"Снести мусор у Варрика ({len(replace_mods)} шт., Basic Forgemark)",
                    f"Сними вещь. Пометь мусор ({'; '.join(replace_mods[:2])}) и сделай 1 Reforge -> Fractured.",
                    {"hit": "Сильный Fractured -> фундамент готов, докрутка Chaos/Bone.", "pivot": "Продать за пару Ex.", "miss": "Повторный Reforge закрыт -> СТОП, база в слив."},
                    90 if mod_audit["keep_count"] >= 1 else 60,
                ))

            # 3. Greater Forgemark (эндгейм 65+, есть мусор)
            greater_fm = {"weapon": "sanguine_iron", "armour": "incurable_hide", "jewelry": "auric_gold"}.get(fam)
            if greater_fm and greater_fm in legal_keys and ilvl >= 65 and replace_mods:
                candidates.append((
                    greater_fm,
                    "Эндгейм Reforge у Варрика (Greater Forgemark, ур. 35+)",
                    f"Замени мусор ({replace_mods[0]}) в Fractured (можно пачкой с другими марками).",
                    {"hit": "Топ Fractured -> переход в БИГ ВИН / спам Chaos.", "pivot": "Продать полуфабрикатом.", "miss": "База закрыта от Reforge -> Stop-Loss."},
                    88 if strategy in {"balanced_ev", "max_win"} else 52,
                ))

            # 4. Bone (Well of Souls, выбор 1 из 3 — работает пока нет Desecrated)
            bone_tier = "gnawed" if ilvl <= 64 else ("ancient" if (strategy == "max_win" and ilvl >= 75) else "preserved")
            bone_key = f"{bone_tier}_{'jawbone' if fam == 'weapon' else ('rib' if fam == 'armour' else 'collarbone')}"
            if bone_key in legal_keys:
                open_txt = f"открыто {mod_audit['open_prefixes']}P/{mod_audit['open_suffixes']}S" if mod_audit["open_total"] > 0 else "6/6 (снесёт 1 случайный мод!)"
                g_side = mod_audit.get("guaranteed_bone_side")
                side_hint = (
                    f" Сторона закрыта — гарантированно бьёт в {'ПРЕФИКС' if g_side == 'prefix' else 'СУФФИКС'} без Омена!"
                    if g_side
                    else ""
                )
                candidates.append((
                    bone_key,
                    f"Добить через Well of Souls (1 из 3 · {bone_tier.title()} Bone)",
                    f"Слоты: {open_txt}.{side_hint} Выбор 1 из 3 даёт лучший шанс добора финишного стата.",
                    {"hit": "Фиксируй ОКУП (продажа или слот куклы).", "pivot": "Чужой T1–T2 -> продай как есть.", "miss": "Без сброса Omen of Light — выходи в ОКУП/слив."},
                    93 if mod_audit["open_total"] > 0 else 58,
                ))

            # 5. Exalted / Greater Exaltation (только при открытых слотах)
            if "exalted" in legal_keys and (ilvl >= 65 or strategy == "own_stock"):
                candidates.append((
                    "exalted",
                    f"Докинуть Exalted в открытый слот ({mod_audit['open_prefixes']}P/{mod_audit['open_suffixes']}S)",
                    "Добавляет 1 мод без риска сломать текущие якоря.",
                    {"hit": "Полезный стат -> ОКУП / следующий слот.", "pivot": "Продажа как есть.", "miss": "Слот занят филлером -> стоп или Forgemark/Chaos."},
                    84 if strategy == "own_stock" else 74,
                ))
            if "omen_greater_exalt" in legal_keys and ilvl >= 65:
                candidates.append((
                    "omen_greater_exalt",
                    "Двойной Exalt (+2 мода через Omen of Greater Exaltation)",
                    "Открыто 2+ слота — экономит орбы при быстром доборе эндгейм-базы.",
                    {"hit": "1–2 сильных мода -> БИГ ВИН.", "pivot": "Продажа полуфабрикатом.", "miss": "Стоп или Whittling."},
                    78 if strategy in {"balanced_ev", "max_win"} else 45,
                ))

            # 6. Chaos / Greater Chaos (лучше всего на уже Fractured базе!)
            if "chaos" in legal_keys and (parsed.fractured or ilvl >= 65 or strategy == "own_stock"):
                c_prio = 95 if parsed.fractured else (72 if strategy == "own_stock" else 62)
                candidates.append((
                    "chaos",
                    "Перекрутить не-Fractured слот (Chaos Orb · СПАМ)",
                    "Снимает 1 случайный незалоченный мод и ставит новый — безопасно крутить поверх Fractured.",
                    {"hit": "Поймал 2–3-й сильный тир -> стоп и добив костью.", "pivot": "Сильный офф-билд стат -> Pivot.", "miss": "Повторяй строго до лимита бюджета."},
                    c_prio,
                ))

            # 7. Fracturing Orb (строго >= 4 fracturable модов и не Fractured)
            if "fracturing_orb" in legal_keys and ilvl >= 65 and mod_audit["keep_count"] >= 1:
                candidates.append((
                    "fracturing_orb",
                    f"Зафиксировать якорь (Fracturing Orb · 1 из {mod_audit['fracturable_count']})",
                    f"Оптимально бить ровно на 4 модах (25%). Цель: зафиксировать {keep_mods[0] if keep_mods else 'топ-мод'}.",
                    {"hit": "Якорь Fractured -> открывается безопасный Chaos-спам в МАКС ВИН.", "pivot": "—", "miss": "Промах по мусору -> немедленный Stop-Loss."},
                    86 if strategy == "max_win" else 48,
                ))

            # 8. Эндгейм-хирургия (Bloodvials / Whittling / Omen of Light / Vaal)
            if strategy == "max_win" and ilvl >= 65:
                bv_key = next((k for k in legal_keys if k.startswith("bloodvial_")), None)
                if bv_key:
                    candidates.append((
                        bv_key,
                        "Заменить суффикс на Bloodmark (Bloodvial)",
                        "Эндгейм-усиление (макс. 1 Bloodmark). Применять только на многодивайновой базе.",
                        {"hit": "Финальный слот под МАКС ВИН.", "pivot": "—", "miss": "Необратимо, продажа по факту."},
                        82,
                    ))
                if "omen_light" in legal_keys:
                    candidates.append((
                        "omen_light",
                        "Стереть неудачный Desecrated (Omen of Light)",
                        "Чистый сброс Desecrated-мода под новый заход в Well of Souls.",
                        {"hit": "Свободный слот -> новый бросок Ancient/Preserved Bone.", "pivot": "—", "miss": "Дорогой сброс — следи за бюджетом."},
                        80,
                    ))
                if "omen_whittling" in legal_keys:
                    candidates.append((
                        "omen_whittling",
                        "Точечный перекрут слабейшего мода (Omen of Whittling + Chaos)",
                        "Гарантированно бьёт по моду с минимальным ilvl, не трогая высокие тиры.",
                        {"hit": "Подъём в МАКС ВИН.", "pivot": "—", "miss": "Повтор до лимита банка."},
                        79,
                    ))
            if "vaal" in legal_keys and mod_audit["open_total"] == 0 and mod_audit["keep_count"] >= 3:
                helm_warn = (
                    " ВНИМАНИЕ: в Corrupted-шлем 65+ нельзя вставить Raven Touch Shard (~-50% цены)!"
                    if normalize_item_class(item_class) == "helmets" and ilvl >= 65
                    else ""
                )
                candidates.append((
                    "vaal",
                    "Финальный Vaal Orb (доп. сокет / энчант)",
                    f"Только для готового дубликата на продажу — необратимый риск кирпича.{helm_warn}",
                    {"hit": "+Сокет или топ-энчант -> x2–x3 к цене.", "pivot": "Без изменений -> продажа по рынку.", "miss": "Кирпич -> списание."},
                    75 if strategy == "max_win" else 35,
                ))

        nodes: list[dict[str, Any]] = []
        for mat_key, title, action, outcomes, base_prio in candidates:
            info = self.costs.resolve_key(mat_key)
            cost_ex = float(info["price_ex"] or 0.0)
            in_stock = info.get("in_stock")
            shortage = max(0, 1 - in_stock) if in_stock is not None else 0
            p_hit, p_src = self._estimate_material_hit_prob(
                mat_key=mat_key,
                custom_p_hit_pct=None,
                item_class=item_class,
                base_type=base_type,
                ilvl=ilvl,
                parsed=parsed,
                playbook=PLAYBOOKS["forgemark_sub64"],
                target_families=target_families,
            )
            rep = str(info.get("repeatability") or Repeatability.ONE_SHOT.value)
            unit_cost = cost_ex if rep == Repeatability.REPEATABLE_SPAM.value else (cost_ex + base_cost)
            fwd_ev = None
            if target_sell is not None and float(target_sell) > 0:
                fwd_ev = round(p_hit * float(target_sell) + (1.0 - p_hit) * residual_miss - unit_cost, 2)

            # Корректировка приоритета под выбранную стратегию
            prio = base_prio
            if strategy == "own_stock":
                if in_stock is not None and in_stock >= 1:
                    prio += 40
                elif in_stock == 0:
                    prio -= 35
                if cost_ex > remaining_budget:
                    prio -= 40
            elif strategy == "safe_okup":
                if cost_ex > max(remaining_budget * 0.5, 5.0):
                    prio -= 30
                if rep == Repeatability.ONE_SHOT.value and cost_ex <= 5.0:
                    prio += 12
            elif strategy == "balanced_ev":
                if fwd_ev is not None and fwd_ev > 0:
                    prio += 20
            elif strategy == "max_win":
                if info["tier"] == "endgame":
                    prio += 20

            nodes.append(
                {
                    "id": f"node_{mat_key}",
                    "material_key": mat_key,
                    "material_name": info["name"],
                    "title": title,
                    "action": action,
                    "repeatability": rep,
                    "cost_ex": round(cost_ex, 2),
                    "in_stock": in_stock,
                    "shortage": shortage,
                    "within_budget": cost_ex <= remaining_budget + 1e-6,
                    "p_hit_pct": round(p_hit * 100.0, 1),
                    "p_source": p_src,
                    "forward_ev_ex": fwd_ev,
                    "priority": prio,
                    "outcomes": outcomes,
                }
            )

        nodes.sort(key=lambda n: (-n["priority"], not n["within_budget"], n["cost_ex"]))
        return nodes

    def _pick_active_material(
        self,
        requested: str | None,
        parsed: ParsedItem | None,
        is_equipped: bool,
        decision_nodes: list[dict[str, Any]],
        legal_keys: list[str],
        playbook: dict[str, Any],
        fam: str,
    ) -> str:
        if requested and (parsed is None or evaluate_legality(parsed, requested, is_equipped=is_equipped)[0]):
            return requested
        for node in decision_nodes:
            if node.get("material_key"):
                return str(node["material_key"])
        pb_mat = playbook["default_material_by_family"].get(fam, "chaos")
        if parsed is None or evaluate_legality(parsed, pb_mat, is_equipped=is_equipped)[0]:
            return pb_mat
        if legal_keys:
            return legal_keys[0]
        return "chaos"

    def _estimate_material_hit_prob(
        self,
        mat_key: str,
        custom_p_hit_pct: float | None,
        item_class: str,
        base_type: str | None,
        ilvl: int,
        parsed: ParsedItem | None,
        playbook: dict[str, Any],
        target_families: list[str],
    ) -> tuple[float, str]:
        if custom_p_hit_pct is not None:
            return max(0.01, min(1.0, float(custom_p_hit_pct) / 100.0)), "manual"
        if mat_key in {"crimson_copper", "crimson_leather", "crimson_silver", "omen_light", "artificer"}:
            return 1.0, "guaranteed"
        if mat_key == "fracturing_orb":
            cnt = sum(1 for m in (parsed.mods if parsed else []) if m.kind in {"explicit", "fractured"} and not m.is_hybrid_part)
            return round(1.0 / max(4, cnt), 4), "guaranteed"
        slot_focus = playbook.get("slot_focus", "any")
        occ = (parsed.prefix_count or 0) if (parsed and slot_focus == "prefix") else 1
        p_base, p_src = self.catalog.estimate_hit_probability(
            item_class=item_class,
            base_type=base_type,
            ilvl=ilvl,
            slot_kind=slot_focus,
            target_hits_in_pool=max(1, len(target_families)) if target_families else 2,
            occupied_in_slot=occ,
            target_families=target_families or None,
        )
        if any(mat_key.startswith(p) for p in ("gnawed_", "preserved_", "ancient_")):
            return round(min(0.92, 1.0 - (1.0 - p_base) ** 3), 4), p_src
        return p_base, p_src

    def _build_goal_tiers(
        self,
        ilvl: int,
        strategy: str,
        sunk_cost: float,
        unit_cost: float,
        budget_limit: float,
        remaining_budget: float,
        forward_break_even: float,
        target_sell: float | None,
        residual_miss: float,
    ) -> list[dict[str, Any]]:
        anchor_cost = max(sunk_cost + unit_cost, unit_cost, 1.0)
        okup_mult = 1.25 if strategy in {"own_stock", "safe_okup"} else 1.4
        okup_price = round(max(anchor_cost * okup_mult, forward_break_even), 1)
        big_win_price = round(max(okup_price * 2.0, float(target_sell or 0.0), anchor_cost * 3.0), 1)
        max_win_price = round(max(big_win_price * 2.2, anchor_cost * 6.0), 1)

        whittling = self.costs.resolve_key("omen_whittling")
        endgame_surgery_ex = float(whittling["price_ex"] or 280.0)
        max_win_locked = (ilvl < 65) or (budget_limit < endgame_surgery_ex and strategy != "max_win")

        return [
            {
                "tier": "OKUP",
                "title": "ОКУП",
                "target_price_ex": okup_price,
                "extra_budget_ex": round(min(remaining_budget, unit_cost * 2), 1),
                "locked": False,
                "condition": "2–3 рабочих мода + добив костью",
                "plan": f"Безопасный выход от ~{okup_price} Ex или апгрейд на себя.",
            },
            {
                "tier": "BIG_WIN",
                "title": "БИГ ВИН",
                "target_price_ex": big_win_price,
                "extra_budget_ex": round(remaining_budget, 1),
                "locked": remaining_budget < unit_cost,
                "lock_reason": "Остаток < 1 шага" if remaining_budget < unit_cost else None,
                "condition": "Fractured + 3–4 тира T1–T3",
                "plan": f"Пуш в остаток {remaining_budget} Ex. Чужой топ -> Pivot ~{residual_miss} Ex.",
            },
            {
                "tier": "MAX_WIN",
                "title": "МАКС ВИН",
                "target_price_ex": max_win_price,
                "extra_budget_ex": round(endgame_surgery_ex, 1),
                "locked": max_win_locked,
                "lock_reason": f"Нужен ilvl 65+ (и банк ≥{endgame_surgery_ex:.0f} Ex)" if max_win_locked else None,
                "condition": "ilvl 75–82+ · 4–5× T1–T2",
                "plan": f"Whittling (~{whittling['price_ex'] or '?'} Ex) / Omen of Light + Vaal (дубликат).",
            },
        ]

    @staticmethod
    def _build_strategy_verdict(
        strategy: str,
        attempt_scope: str,
        max_attempts: int,
        remaining_budget: float,
        unit_cost: float,
        sunk_cost: float,
        p_hit: float,
        cum_prob: float,
        target_sell: float | None,
        forward_break_even: float,
        forward_positive_until: int,
        mat_info: dict[str, Any],
    ) -> tuple[str, str]:
        noun = "прокидов" if attempt_scope == "SAME_ITEM" else "баз"
        if max_attempts <= 0:
            return "BUDGET_EXHAUSTED", f"Остаток ({remaining_budget} Ex) меньше 1 попытки ({unit_cost:.2f} Ex). Фиксируй выход."
        if strategy == "own_stock":
            st = mat_info.get("in_stock")
            if st is not None and st >= 1:
                return "SELF_CRAFT_OK", f"В запасе {st}× {mat_info['name']} — можно делать шаг без докупки на рынке."
            return "SELF_CRAFT_CAUTION", f"Нет в локальном запасе (скопируй стек Ctrl+C в сундуке или докупи за {unit_cost:.2f} Ex)."
        if strategy == "safe_okup":
            if target_sell is None:
                return "NEED_TARGET_PRICE", f"Задай цель продажи > {forward_break_even} Ex для контроля окупаемости."
            if forward_positive_until > 0:
                return "GO_POSITIVE_EV", f"Forward EV в плюсе до {forward_positive_until} {noun} (Sunk {sunk_cost} Ex не мешает)."
            return "STOP_NEGATIVE_EV", f"Forward EV отрицательный (нужна продажа > {forward_break_even} Ex)."
        if strategy == "max_win":
            return "GAMBLE_ACTIVE", f"Режим Макс-выхлопа: до {max_attempts} {noun} в остатке {remaining_budget} Ex (кум. шанс {cum_prob}%)."
        verdict = "GAMBLE_ACTIVE" if cum_prob >= 35.0 else "GAMBLE_HIGH_RISK"
        return verdict, f"Оптимальный баланс: {max_attempts} {noun} в остатке {remaining_budget} Ex (кум. шанс {cum_prob}%)."

    # Быстрый легальный план для карточки проклика сундука (scorer.py)
    def build_plan(
        self,
        item: ParsedItem,
        active_char: dict[str, Any] | None = None,
        budget_ex: float = 30.0,
        strong_mod_count: int = 0,
        high_tier_hits: int = 0,
        has_anchor_mod: bool = False,
        base_cost_ex: float = 0.0,
        target_sell_ex: float | None = None,
    ) -> dict[str, Any]:
        ilvl = item.item_level or 0
        fam = slot_family(item.item_class)
        cls_norm = normalize_item_class(item.item_class)
        is_active_cls = self.catalog.is_class_active(item.item_class)
        base_info = self.catalog.get_base_info(item.base_type, item.item_class)
        is_equipped = _is_item_equipped(item, active_char)
        mod_audit = audit_item_mods(item)

        char_stage = str((active_char or {}).get("campaign_stage") or "")
        guardrails: list[str] = []
        if is_equipped:
            guardrails.append("VAAL_LOCK: предмет надет на кукле — осквернение заблокировано.")
        if 0 < ilvl < 65:
            if char_stage in {"act_4", "act_5", "act_6", "campaign_late"}:
                guardrails.append(f"ACT 4+ (ilvl {ilvl} < 65): вместо Forgemark/Exalt чаще выгоднее купить готовое за 1–3 Ex или кинуть 1 Essence + сокеты/20% qual.")
            else:
                guardrails.append(f"CAMPAIGN_DISCIPLINE (ilvl {ilvl} < 65): без слива Exalted/Chaos/Divine и дорогих Omens.")
        if mod_audit.get("guaranteed_bone_side"):
            g_lbl = "ПРЕФИКС" if mod_audit["guaranteed_bone_side"] == "prefix" else "СУФФИКС"
            guardrails.append(f"3+2 слоты: кость Бездны гарантированно раскроется в {g_lbl} без Омена.")

        if not is_active_cls or item.rarity in {"Currency", "Gem", "Unique"}:
            return {
                "state": "NOT_CRAFTABLE_SCOPE",
                "is_craft_base": False,
                "is_reforge_3to1": False,
                "ilvl_tier": self._ilvl_bracket(ilvl, base_info),
                "guardrails": guardrails,
                "branches": [],
                "stop_reason": "Категория вне активного крафт-скоупа.",
            }
        if item.corrupted:
            return {
                "state": "CORRUPTED_FINAL",
                "is_craft_base": False,
                "is_reforge_3to1": False,
                "ilvl_tier": self._ilvl_bracket(ilvl, base_info),
                "guardrails": guardrails,
                "branches": [],
                "stop_reason": "Предмет Corrupted — обычный крафт закрыт.",
            }

        legal_set = set(list_legal_material_keys(item, is_equipped=is_equipped))
        branches: list[dict[str, Any]] = []
        state = "CAPPED_STOP"
        is_craft_base = False
        is_reforge_3to1 = False
        stop_reason: str | None = None

        if item.rarity in {"Normal", "Magic"}:
            if ilvl >= base_info["good_ilvl"]:
                state = "CLEAN_ENDGAME_BASE"
                is_craft_base = True
                branches.append(self._make_branch("sell_raw_base", f"Продать чистой {item.rarity}-базой (ilvl {ilvl})", "budget", [], 1.0, "guaranteed", "Чистые базы 75–82+ ликвидно продаются.", budget_ex, base_cost_ex, target_sell_ex))
                if item.rarity == "Magic" and "greater_essence_haste" in legal_set:
                    p_hit, p_src = self.catalog.estimate_hit_probability(item.item_class, item.base_type, ilvl, "prefix", 2, 0)
                    branches.append(self._make_branch("essence_start", "Greater Essence (Magic -> Rare)", "mid", [("greater_essence_haste", 1)], p_hit, p_src, "Гарантирует целевой мод при переводе в Rare.", budget_ex, base_cost_ex, target_sell_ex))
            elif ilvl >= 20 and (strong_mod_count >= 1 or has_anchor_mod):
                state = "CAMPAIGN_MAGIC_STARTER"
                is_craft_base = True
                mats = [("augment", 1), ("regal", 1)] if "augment" in legal_set else ([("regal", 1)] if "regal" in legal_set else [("transmute", 1)])
                branches.append(self._make_branch("campaign_starter", "Кампанийный апгрейд (без Exalted)", "campaign", mats, 0.30, "pool_est", "Только дешёвые кампанийные сферы.", budget_ex, base_cost_ex, target_sell_ex))
            else:
                stop_reason = f"Низкий ilvl ({ilvl}) без якорного тира (T1–T4)."

        elif item.rarity == "Rare":
            boots_no_ms = cls_norm == "boots" and not any("movement speed" in m.text.lower() for m in item.mods)
            if ilvl < 65:
                # В кампании не тащим случайные 2-модные рарки (<65) в CRAFT_BASE — только якорь или 3+ сильных стата
                qualifies = (has_anchor_mod and strong_mod_count >= 1) or (strong_mod_count >= 3)
            else:
                qualifies = (strong_mod_count >= 2) or (has_anchor_mod and strong_mod_count >= 1)
            if boots_no_ms and not (mod_audit["open_prefixes"] > 0 and strong_mod_count >= 2):
                qualifies = False

            if qualifies or item.fractured:
                nodes = self._build_decision_nodes(
                    parsed=item,
                    mod_audit=mod_audit,
                    legal_keys=legal_set,
                    strategy="safe_okup" if ilvl < 65 else "balanced_ev",
                    ilvl=ilvl,
                    fam=fam,
                    item_class=item.item_class,
                    base_type=item.base_type,
                    target_families=[],
                    remaining_budget=budget_ex,
                    base_cost=base_cost_ex,
                    target_sell=target_sell_ex,
                    residual_miss=0.0,
                )
                for n in nodes[:3]:
                    if not n.get("material_key"):
                        continue
                    mk = str(n["material_key"])
                    branches.append(
                        self._make_branch(
                            branch_id=n["id"],
                            title=n["title"],
                            tier="campaign" if ilvl <= 64 else "mid",
                            materials=[(mk, 1)],
                            p_hit=n["p_hit_pct"] / 100.0,
                            p_src=n["p_source"],
                            notes=n["action"],
                            budget_ex=budget_ex,
                            base_cost_ex=base_cost_ex,
                            target_sell_ex=target_sell_ex,
                        )
                    )
                if branches:
                    is_craft_base = True
                    state = "FRACTURED_SURGERY" if item.fractured else ("FORGEMARK_SUB64" if ilvl <= 64 else "ENDGAME_CRAFT")

            if not branches and ilvl >= base_info["good_ilvl"] and self.catalog.is_reforge_eligible_class(item.item_class):
                state = "REFORGE_3TO1_BASE"
                is_reforge_3to1 = True
                stop_reason = f"База ilvl {ilvl} (>= {base_info['good_ilvl']}): копи 3 шт. на 3-к-1 Reforge (Акт 3)."

        if not branches and not stop_reason:
            stop_reason = "STOP-CRAFT: нет якорных тиров (T1–T4) — затраты выше ценности."

        branches.sort(key=lambda b: (not b["within_budget"], b["metrics"]["step_cost_ex"]))
        return {
            "state": state,
            "is_craft_base": is_craft_base,
            "is_reforge_3to1": is_reforge_3to1,
            "is_equipped_locked": is_equipped,
            "ilvl_tier": self._ilvl_bracket(ilvl, base_info),
            "budget_ex": round(float(budget_ex), 1),
            "guardrails": guardrails,
            "branches": branches,
            "stop_reason": stop_reason,
        }

    def _make_branch(
        self,
        branch_id: str,
        title: str,
        tier: str,
        materials: list[tuple[str, int]],
        p_hit: float,
        p_src: str,
        notes: str,
        budget_ex: float,
        base_cost_ex: float,
        target_sell_ex: float | None,
    ) -> dict[str, Any]:
        priced = self.costs.price_bundle(materials)
        metrics = compute_ev_metrics(
            step_cost_ex=priced["total_ex"],
            step_gold=priced["total_gold"],
            p_hit=p_hit,
            base_cost_ex=base_cost_ex,
            target_sell_ex=target_sell_ex,
        )
        rep = priced["breakdown"][0]["repeatability"] if priced["breakdown"] else Repeatability.ONE_SHOT.value
        return {
            "id": branch_id,
            "title": title,
            "tier": tier,
            "repeatability": rep,
            "within_budget": priced["total_ex"] <= budget_ex,
            "prob_source": p_src,
            "notes": notes,
            "materials": priced["breakdown"],
            "missing_prices": priced["missing"],
            "illiquid_materials": priced["illiquid"],
            "shortages": priced["shortages"],
            "metrics": metrics,
        }

    @staticmethod
    def _ilvl_bracket(ilvl: int, base_info: dict[str, Any]) -> str:
        if ilvl <= 0:
            return "unknown"
        if ilvl <= 35:
            return "early_campaign (<=35)"
        if ilvl <= 64:
            return "mid_campaign (<=64)"
        if ilvl < base_info["good_ilvl"]:
            return f"early_maps (65-{base_info['good_ilvl'] - 1})"
        if ilvl < base_info["t1_ilvl"]:
            return f"high_base ({base_info['good_ilvl']}-{base_info['t1_ilvl'] - 1})"
        return f"t1_cap ({ilvl}+)"