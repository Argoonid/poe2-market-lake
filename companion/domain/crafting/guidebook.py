from __future__ import annotations

import math
from typing import Any

from companion.domain.crafting.catalog import CraftCatalog, normalize_item_class
from companion.domain.crafting.costs import CostResolver
from companion.domain.crafting.mechanics import PLAYBOOKS, Repeatability
from companion.ingest.item_parser import ParsedItem

WEAPON_SET = {
    "daggers", "claws", "one hand swords", "two hand swords", "one hand axes",
    "two hand axes", "one hand maces", "two hand maces", "bows", "crossbows",
    "quarterstaves", "staves", "wands", "sceptres", "spears", "flails", "traps", "quivers",
}
ARMOUR_SET = {"helmets", "body armours", "gloves", "boots", "belts", "shields", "bucklers", "foci"}
JEWELRY_SET = {"amulets", "rings"}


def _slot_family(item_class: str) -> str:
    norm = normalize_item_class(item_class)
    if norm in WEAPON_SET:
        return "weapon"
    if norm in JEWELRY_SET:
        return "jewelry"
    if norm in ARMOUR_SET:
        return "armour"
    return "other"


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
    """Пошаговый крафт-навигатор 1.0: One-Shot vs Spam, Sunk vs Forward EV и 3 порога (Окуп / Биг Вин / Макс Вин)."""

    def __init__(self, catalog: CraftCatalog, costs: CostResolver) -> None:
        self.catalog = catalog
        self.costs = costs

    def build_guidebook(
        self,
        project: dict[str, Any],
        step_material_key: str | None = None,
        custom_step_cost_ex: float | None = None,
        custom_p_hit_pct: float | None = None,
    ) -> dict[str, Any]:
        latest_step = project.get("latest_step")
        parsed = ParsedItem.model_validate(latest_step["parsed"]) if latest_step else None
        ilvl = int(project.get("item_level") or (parsed.item_level if parsed else 1) or 1)
        item_class = str(project["item_class"])
        base_type = project.get("base_type")
        family = _slot_family(item_class)
        mode = str(project.get("mode") or "controlled_gamble")
        pb_key = str(project.get("playbook_key") or "forgemark_sub64")
        playbook = PLAYBOOKS.get(pb_key, PLAYBOOKS["forgemark_sub64"])

        is_non_rare = parsed is not None and parsed.rarity in {"Normal", "Magic"}
        if step_material_key:
            mat_key = step_material_key
        elif is_non_rare:
            mat_key = "regal" if ilvl < 65 else "greater_essence_haste"
        else:
            mat_key = playbook["default_material_by_family"].get(family, "chaos")
        mat_info = self.costs.resolve_key(mat_key)
        repeatability = Repeatability(mat_info.get("repeatability") or Repeatability.ONE_SHOT.value)

        step_cost_ex = (
            float(custom_step_cost_ex)
            if custom_step_cost_ex is not None
            else float(mat_info["price_ex"] or 2.0)
        )
        step_gold = int(mat_info.get("est_gold") or 1000)

        # Точный шанс попадания по дедуплицированным семействам RePoE
        target_families: list[str] = list(project.get("target_groups") or [])
        if custom_p_hit_pct is not None:
            p_hit = max(0.01, min(1.0, float(custom_p_hit_pct) / 100.0))
            p_src = "manual"
        else:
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
            if mat_key == "fracturing_orb":
                p_hit, p_src = 0.25, "guaranteed"
            elif "bone" in mat_key:
                p_hit = min(0.92, 1.0 - (1.0 - p_base) ** 3)
            else:
                p_hit = p_base

        sunk_cost = float(project.get("sunk_cost_ex") or 0.0)
        base_cost = float(project.get("base_cost_ex") or 0.0)
        budget_limit = float(project.get("budget_limit_ex") or 30.0)
        remaining_budget = max(0.0, round(budget_limit - sunk_cost, 2))
        target_sell = project.get("target_sell_ex")
        residual_miss = float(project.get("residual_miss_ex") or 0.0)

        reset_info: dict[str, Any] | None = None
        if repeatability == Repeatability.REPEATABLE_SPAM:
            attempt_scope = "SAME_ITEM"
            unit_attempt_cost = step_cost_ex
            scope_warning = f"СПАМ: {mat_info['name']} крутит не-Fractured моды на этой же вещи ({unit_attempt_cost:.2f} Ex / клик)."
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
                f"1 СЛОТ: {mat_info['name']} (повтор только после {reset_mat['name']} ~{reset_price:.0f} Ex). "
                f"Таблица = партия баз по {unit_attempt_cost:.2f} Ex."
            )
        else:
            attempt_scope = "PER_BASE"
            unit_attempt_cost = step_cost_ex + base_cost
            scope_warning = (
                f"ONE-SHOT: {mat_info['name']} — 1 раз на предмет. "
                f"При промахе нужна новая база ({unit_attempt_cost:.2f} Ex / база)."
            )

        max_attempts = int(math.floor(remaining_budget / unit_attempt_cost)) if unit_attempt_cost > 0 else 0
        # Для One-Shot без цены базы ограничиваем наглядную партию 6 базами, чтобы не путать со спамом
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

        mode_verdict, mode_note = self._build_mode_verdict(
            mode=mode,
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
        )

        # Пошаговый гайдбук «что жать прямо сейчас»
        step_plan = self._build_step_plan(parsed, ilvl, family, mat_info, pb_key)

        # 3 чёткие двери выхода: ОКУП / БИГ ВИН / МАКС ВИН
        goal_tiers = self._build_goal_tiers(
            ilvl=ilvl,
            family=family,
            sunk_cost=sunk_cost,
            unit_cost=unit_attempt_cost,
            budget_limit=budget_limit,
            remaining_budget=remaining_budget,
            forward_break_even=forward_break_even,
            target_sell=target_sell,
            residual_miss=residual_miss,
            p_hit=p_hit,
        )

        return {
            "playbook": {"key": pb_key, **playbook},
            "material": mat_info,
            "repeatability": repeatability.value,
            "attempt_scope": attempt_scope,
            "scope_warning": scope_warning,
            "reset_info": reset_info,
            "mode": mode,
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
            "step_plan": step_plan,
            "goal_tiers": goal_tiers,
            "ladder": ladder,
        }

    def _build_step_plan(
        self,
        parsed: ParsedItem | None,
        ilvl: int,
        family: str,
        mat_info: dict[str, Any],
        pb_key: str,
    ) -> list[dict[str, Any]]:
        is_fractured = bool(parsed and parsed.fractured)
        is_corrupted = bool(parsed and parsed.corrupted)
        has_desecrated = bool(parsed and any(m.kind == "desecrated" for m in parsed.mods))
        rarity = parsed.rarity if parsed else "Rare"

        if is_corrupted:
            return [
                {
                    "stage": "СТОП",
                    "action": "Предмет Corrupted — любые орбы и станки заблокированы.",
                    "if_hit": "Выставить на trade2 или носить.",
                    "if_miss": "Вендор / Disenchant.",
                }
            ]

        if rarity in {"Normal", "Magic"}:
            t2_act = "Lesser Essence / Regal Orb (без Exalted)" if ilvl < 65 else "Greater Essence (Magic -> Rare)"
            bone = "Gnawed Bone" if ilvl <= 64 else "Preserved Bone"
            return [
                {
                    "stage": "1. База",
                    "action": f"Transmute + Augment до 1 нужного мода (ilvl {ilvl}).",
                    "if_hit": "Иди к шагу 2.",
                    "if_miss": "Слив — отката нет, бери новую базу.",
                },
                {
                    "stage": "2. В Rare",
                    "action": f"Прожми {t2_act}.",
                    "if_hit": "2 сильных мода -> шаг 3.",
                    "if_miss": "В ОКУП или 3-к-1 Reforge.",
                },
                {
                    "stage": "3. Добив",
                    "action": f"Открытый слот -> 1× {bone} (Well of Souls, 1 из 3).",
                    "if_hit": "Фиксируй ОКУП / надевай.",
                    "if_miss": "Продавай как есть, без сброса.",
                },
            ]

        if not is_fractured and pb_key in {"forgemark_sub64", "forgemark_bloodvial_endgame"}:
            fm = "Basic Forgemarks (1–3 Ex)" if ilvl <= 64 else "Greater/Perfect Forgemarks (+ Bloodvial)"
            bone = "Gnawed Bone" if ilvl <= 64 else "Preserved Bone"
            return [
                {
                    "stage": "1. Варрик (1×)",
                    "action": f"Сними вещь. Пометь мусорные моды через {fm} -> 1 Reforge.",
                    "if_hit": "Сильный Fractured -> Ctrl+Alt+C, шаг 2.",
                    "if_miss": "Мусор в Fractured -> СТОП, база мертва.",
                },
                {
                    "stage": "2. Докрутка",
                    "action": "Крути незалоченные слоты Chaos / Greater Chaos до 3-го тира.",
                    "if_hit": "Порог ОКУП или БИГ ВИН.",
                    "if_miss": "Стоп строго по лимиту бюджета.",
                },
                {
                    "stage": "3. Добив",
                    "action": f"Открытый слот -> 1× {bone} (Well of Souls, 1 из 3).",
                    "if_hit": "Готово: продажа или слот куклы.",
                    "if_miss": "Pivot-продажа полуфабрикатом.",
                },
            ]

        return [
            {
                "stage": "1. Спам",
                "action": f"Фундамент Fractured готов -> крути {mat_info['name']} до 2-го сильного тира.",
                "if_hit": "Ctrl+Alt+C -> шаг 2.",
                "if_miss": "Жёсткий стоп по остатку бюджета.",
            },
            {
                "stage": "2. Добив",
                "action": "Exalt / Greater Exalt" if has_desecrated else "1× Bone (Well of Souls) или Omen of Greater Exaltation.",
                "if_hit": "Выход в ОКУП / БИГ ВИН.",
                "if_miss": "Продай, если цена > Sunk Cost.",
            },
        ]

    def _build_goal_tiers(
        self,
        ilvl: int,
        family: str,
        sunk_cost: float,
        unit_cost: float,
        budget_limit: float,
        remaining_budget: float,
        forward_break_even: float,
        target_sell: float | None,
        residual_miss: float,
        p_hit: float,
    ) -> list[dict[str, Any]]:
        anchor_cost = max(sunk_cost + unit_cost, unit_cost, 1.0)
        okup_price = round(max(anchor_cost * 1.35, forward_break_even), 1)
        big_win_price = round(max(okup_price * 2.0, float(target_sell or 0.0), anchor_cost * 3.0), 1)
        max_win_price = round(max(big_win_price * 2.2, anchor_cost * 6.0), 1)

        whittling = self.costs.resolve_key("omen_whittling")
        omen_light = self.costs.resolve_key("omen_light")
        endgame_surgery_ex = float(whittling["price_ex"] or 280.0)
        max_win_locked = (ilvl < 65) or (budget_limit < endgame_surgery_ex)
        lock_reason = (
            f"Закрыто: ilvl {ilvl} < 65 (кампанийная база не окупает эндгейм-хирургию)."
            if ilvl < 65
            else f"Закрыто по бюджету: для Макс Вина нужен банк от ~{endgame_surgery_ex:.0f}+ Ex (Whittling / Omen of Light)."
        )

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
                "lock_reason": "Не хватает остатка на 1 шаг" if remaining_budget < unit_cost else None,
                "condition": "Fractured + 3–4 тира T1–T3",
                "plan": f"Пуш в остаток {remaining_budget} Ex. Чужой топ -> Pivot ~{residual_miss} Ex.",
            },
            {
                "tier": "MAX_WIN",
                "title": "МАКС ВИН",
                "target_price_ex": max_win_price,
                "extra_budget_ex": round(endgame_surgery_ex, 1),
                "locked": max_win_locked,
                "lock_reason": f"Нужен ilvl 65+ и банк ≥{endgame_surgery_ex:.0f} Ex" if max_win_locked else None,
                "condition": "ilvl 75–82+ · 4–5× T1–T2",
                "plan": f"Whittling (~{whittling['price_ex'] or '?'} Ex) / Omen of Light + Vaal (дубликат).",
            },
        ]

    @staticmethod
    def _build_mode_verdict(
        mode: str,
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
    ) -> tuple[str, str]:
        noun = "прокидов" if attempt_scope == "SAME_ITEM" else "баз"
        if max_attempts <= 0:
            return (
                "BUDGET_EXHAUSTED",
                f"Остаток бюджета ({remaining_budget} Ex) меньше 1 попытки ({unit_cost:.2f} Ex). Фиксируй выход.",
            )
        if mode == "profit_ev":
            if target_sell is None:
                return "NEED_TARGET_PRICE", f"Задай цель продажи > {forward_break_even} Ex для расчёта Forward EV."
            if forward_positive_until > 0:
                return (
                    "GO_POSITIVE_EV",
                    f"Forward EV в плюсе до {forward_positive_until} {noun} (Sunk {sunk_cost} Ex уже в прошлом и не мешает).",
                )
            return (
                "STOP_NEGATIVE_EV",
                f"Forward EV отрицательный (нужна продажа > {forward_break_even} Ex). Для осознанного риска переключи в Controlled Gamble.",
            )
        if mode == "self_craft":
            exp_full = round(unit_cost / p_hit, 2)
            if target_sell is not None and exp_full <= float(target_sell) * 1.15:
                return "SELF_CRAFT_OK", f"Средняя цена крафта (~{exp_full} Ex) выгоднее или равна покупке аналога ({target_sell} Ex)."
            return "SELF_CRAFT_CAUTION", f"В среднем уйдёт ~{exp_full} Ex; шанс поймать за остаток ({max_attempts} {noun}): {cum_prob}%."
        verdict = "GAMBLE_ACTIVE" if cum_prob >= 35.0 else "GAMBLE_HIGH_RISK"
        return (
            verdict,
            f"Controlled Gamble: на остаток {remaining_budget} Ex помещается {max_attempts} {noun} (кум. шанс {cum_prob}%). Стоп строго после #{max_attempts}.",
        )

    # Быстрый план для карточки проклика сундука (scorer.py)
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
        family = _slot_family(item.item_class)
        cls_norm = normalize_item_class(item.item_class)
        is_active_cls = self.catalog.is_class_active(item.item_class)
        base_info = self.catalog.get_base_info(item.base_type, item.item_class)
        is_equipped = _is_item_equipped(item, active_char)

        has_desecrated = any(m.kind == "desecrated" for m in item.mods)
        open_p = max(0, 3 - item.prefix_count) if item.prefix_count is not None else None
        open_s = max(0, 3 - item.suffix_count) if item.suffix_count is not None else None
        explicit_cnt = sum(
            1 for m in item.mods
            if m.kind in {"explicit", "fractured", "desecrated"} and not m.is_hybrid_part
        )

        guardrails: list[str] = []
        if is_equipped:
            guardrails.append("VAAL_LOCK: предмет надет на кукле — осквернение (Vaal Orb) заблокировано.")
        if 0 < ilvl < 65:
            guardrails.append(
                f"CAMPAIGN_DISCIPLINE (ilvl {ilvl} < 65): без слива ликвидных Exalted/Chaos/Divine и дорогих Omens. "
                "Допустимы Basic Forgemarks, Gnawed Bones или продажа базой."
            )

        if not is_active_cls or item.rarity in {"Currency", "Gem", "Unique"}:
            return {
                "state": "NOT_CRAFTABLE_SCOPE",
                "is_craft_base": False,
                "is_reforge_3to1": False,
                "ilvl_tier": self._ilvl_bracket(ilvl, base_info),
                "guardrails": guardrails,
                "branches": [],
                "stop_reason": "Категория вне активного крафт-скоупа (Оружие, Броня, Бижутерия, Пояса).",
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

        branches: list[dict[str, Any]] = []
        state = "CAPPED_STOP"
        is_craft_base = False
        is_reforge_3to1 = False
        stop_reason: str | None = None

        if item.rarity in {"Normal", "Magic"}:
            if ilvl >= base_info["good_ilvl"]:
                state = "CLEAN_ENDGAME_BASE"
                is_craft_base = True
                p_hit, p_src = self.catalog.estimate_hit_probability(
                    item.item_class, item.base_type, ilvl, "prefix", target_hits_in_pool=2, occupied_in_slot=0
                )
                branches.append(self._make_branch("sell_raw_base", f"Продать чистой {item.rarity}-базой (ilvl {ilvl})", "budget", [], 1.0, "guaranteed", "В PoE 2 редкость необратима — чистые базы 75–82+ ликвидно продаются.", budget_ex, base_cost_ex, target_sell_ex))
                mats = [("transmute", 1), ("augment", 1), ("greater_essence_haste", 1)] if item.rarity == "Normal" else [("greater_essence_haste", 1)]
                branches.append(self._make_branch("essence_start", "Старт через Greater Essence (One-Shot Magic -> Rare)", "mid", mats, p_hit, p_src, "Гарантирует 1 целевой аффикс; при мусорных допах — стоп.", budget_ex, base_cost_ex, target_sell_ex))
            elif ilvl >= 20 and (strong_mod_count >= 1 or has_anchor_mod):
                state = "CAMPAIGN_MAGIC_STARTER"
                is_craft_base = True
                branches.append(self._make_branch("campaign_augment_regal", "Кампанийный старт: Augment / Lesser Essence (One-Shot)", "campaign", [("augment", 1), ("regal", 1)], 0.30, "pool_est", "Только дешёвые кампанийные сферы на время прохождения.", budget_ex, base_cost_ex, target_sell_ex))
            else:
                stop_reason = f"Низкий ilvl ({ilvl}) без сильного якорного мода (T1–T4) — не база."

        elif item.rarity == "Rare":
            has_open_any = (open_p or 0) + (open_s or 0) > 0 if open_p is not None else explicit_cnt < 6
            has_open_prefix = (open_p > 0) if open_p is not None else (explicit_cnt < 5)
            boots_no_ms = cls_norm == "boots" and not any("movement speed" in m.text.lower() for m in item.mods)

            qualifies_campaign = (strong_mod_count >= 2) or (has_anchor_mod and strong_mod_count >= 1)
            if boots_no_ms and not (has_open_prefix and strong_mod_count >= 2):
                qualifies_campaign = False

            if 10 <= ilvl <= 35 and (has_anchor_mod or strong_mod_count >= 1) and not item.fractured:
                state = "UPGRADE_FORGEMARK_SUB35"
                is_craft_base = qualifies_campaign
                fm_key = {"weapon": "crimson_copper", "armour": "crimson_leather", "jewelry": "crimson_silver"}.get(family)
                if fm_key:
                    branches.append(self._make_branch("upgrade_forgemark", "Upgrading Forgemark у Варрика (+1 тир, One-Shot, кап ilvl 35)", "campaign", [(fm_key, 1)], 1.0, "guaranteed", "Сжигай в кампании — выше ilvl 35 не работает.", budget_ex, base_cost_ex, target_sell_ex))

            if 36 <= ilvl <= 64 and not item.fractured and qualifies_campaign:
                state = "FORGEMARK_SUB64"
                is_craft_base = True
                basic_fm = {"weapon": "crimson_iron", "armour": "scarlet_hide", "jewelry": "vermilion_gold"}.get(family)
                if basic_fm:
                    branches.append(self._make_branch("basic_forgemark_sub64", "Basic Forgemark (One-Shot, ilvl <= 64 -> 1 Reforge у Варрика)", "campaign", [(basic_fm, 1)], 0.33, "pool_est", "Пометь 1–3 мусорных мода дешёвыми марками (~1-3 Ex) и перекуй 1 раз.", budget_ex, base_cost_ex, target_sell_ex))

            if 28 <= ilvl <= 64 and not has_desecrated and qualifies_campaign:
                if state == "CAPPED_STOP":
                    state = "FORGEMARK_SUB64"
                is_craft_base = True
                bone_key = self._bone_key(family, "gnawed")
                if bone_key:
                    slot_k = "prefix" if (boots_no_ms or has_open_prefix) else "suffix"
                    base_p, p_src = self.catalog.estimate_hit_probability(
                        item.item_class, item.base_type, ilvl, slot_k,
                        target_hits_in_pool=1 if boots_no_ms else 2,
                        occupied_in_slot=(item.prefix_count if slot_k == "prefix" else item.suffix_count) or 2,
                    )
                    well_p = min(0.90, 1.0 - (1.0 - base_p) ** 3)
                    branches.append(self._make_branch("gnawed_desecrate", "Gnawed Bone -> Well of Souls (1 слот, выбор 1 из 3, ilvl <= 64)", "campaign", [(bone_key, 1)], well_p, p_src, "Открытый слот — дешёвый финиш без Exalted." if has_open_any else "ВНИМАНИЕ: 6/6 слотов — кость снесёт 1 случайный мод!", budget_ex, base_cost_ex, target_sell_ex))

            if ilvl >= 65:
                qualifies_endgame = (strong_mod_count >= 2) or (high_tier_hits >= 1 and has_anchor_mod)
                if boots_no_ms and not (has_open_prefix and strong_mod_count >= 2):
                    qualifies_endgame = False

                if item.fractured and (high_tier_hits >= 1 or strong_mod_count >= 1):
                    state = "FRACTURED_SURGERY"
                    is_craft_base = True
                    p_hit, p_src = self.catalog.estimate_hit_probability(item.item_class, item.base_type, ilvl, "prefix", 2, 1)
                    branches.append(self._make_branch("chaos_roll_fractured", "Спам по Fractured (5× Chaos Orb — повторяемо на 1 вещи)", "mid", [("chaos", 5)], min(0.88, 1.0 - (1.0 - p_hit) ** 5), p_src, "Незалоченные слоты безопасно крутятся Chaos. Открой в Craft Lab для лесенки.", budget_ex, base_cost_ex, target_sell_ex))

                if qualifies_endgame and not item.fractured:
                    g_fm = {"weapon": "sanguine_iron", "armour": "incurable_hide", "jewelry": "auric_gold"}.get(family)
                    if g_fm:
                        state = "ENDGAME_FORGEMARK"
                        is_craft_base = True
                        branches.append(self._make_branch("greater_forgemark_endgame", "Greater Forgemark (One-Shot 65+, ур. мода 35+)", "mid", [(g_fm, 1)], 0.30, "pool_est", "Один Reforge у Варрика (+ опционально 1 Bloodvial).", budget_ex, base_cost_ex, target_sell_ex))

                if has_open_any and qualifies_endgame and not has_desecrated:
                    if state == "CAPPED_STOP":
                        state = "OPEN_SLOT_FINISHER"
                    is_craft_base = True
                    slot_k = "prefix" if (boots_no_ms or (open_p or 0) > 0) else "suffix"
                    p_single, p_src = self.catalog.estimate_hit_probability(item.item_class, item.base_type, ilvl, slot_k, 1 if boots_no_ms else 2, (item.prefix_count if slot_k == "prefix" else item.suffix_count) or 2)
                    p_bone = self._bone_key(family, "preserved")
                    if p_bone:
                        branches.append(self._make_branch("preserved_desecrate", f"Preserved Bone -> Well of Souls (1 слот, {slot_k})", "mid", [(p_bone, 1)], min(0.90, 1.0 - (1.0 - p_single) ** 3), p_src, "Безопасный добив открытого слота (1 из 3).", budget_ex, base_cost_ex, target_sell_ex))

                non_des = sum(1 for m in item.mods if m.kind in {"explicit", "fractured"} and not m.is_hybrid_part)
                if not item.fractured and non_des == 4 and high_tier_hits >= 1:
                    branches.append(self._make_branch("fracturing_orb_4mod", "Fracturing Orb (One-Shot, ровно 4 мода -> 25%)", "endgame", [("fracturing_orb", 1)], 0.25, "guaranteed", "При промахе база обесценивается — проверь партию в Craft Lab.", budget_ex, base_cost_ex, target_sell_ex))

                if not branches and ilvl >= base_info["good_ilvl"] and self.catalog.is_reforge_eligible_class(item.item_class):
                    state = "REFORGE_3TO1_BASE"
                    is_reforge_3to1 = True
                    stop_reason = f"Статы слабые, но база ilvl {ilvl} (>= {base_info['good_ilvl']}). Сложи 3 шт. в Forgemaster's Bench (Акт 3)."

        if not branches and not stop_reason:
            stop_reason = "STOP-CRAFT: нет сильных якорных тиров (T1–T4) — траты выше ценности вещи."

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
            "metrics": metrics,
        }

    @staticmethod
    def _ilvl_bracket(ilvl: int, base_info: dict[str, Any]) -> str:
        if ilvl <= 0:
            return "unknown"
        if ilvl <= 35:
            return "early_campaign (<=35, Upgrading Forgemarks)"
        if ilvl <= 64:
            return "mid_campaign (<=64, Basic Forgemarks / Gnawed)"
        if ilvl < base_info["good_ilvl"]:
            return f"early_maps (65-{base_info['good_ilvl'] - 1}, Greater Forgemarks / Bloodvials)"
        if ilvl < base_info["t1_ilvl"]:
            return f"high_base ({base_info['good_ilvl']}-{base_info['t1_ilvl'] - 1}, craft / 3-to-1)"
        return f"t1_cap (ilvl {ilvl} >= {base_info['t1_ilvl']})"

    @staticmethod
    def _bone_key(family: str, tier: str) -> str | None:
        suffix = {"weapon": "jawbone", "armour": "rib", "jewelry": "collarbone"}.get(family)
        return f"{tier}_{suffix}" if suffix else None