from __future__ import annotations

import csv
import io
from typing import Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from companion.api.deps import get_container
from companion.container import CompanionContainer
from companion.domain.crafting.guidebook import compute_ev_metrics
from companion.domain.crafting.mechanics import PLAYBOOKS
from companion.paths import OPS_LOG_PATH

router = APIRouter(prefix="/api/crafting", tags=["crafting"])


class BudgetPayload(BaseModel):
    budget_ex: float = Field(..., ge=1.0, le=100000.0)


class ProjectCreatePayload(BaseModel):
    scan_id: int
    mode: str = Field(default="controlled_gamble", pattern="^(profit_ev|self_craft|controlled_gamble)$")
    playbook_key: str = Field(default="forgemark_sub64")
    budget_limit_ex: float = Field(default=30.0, ge=1.0, le=100000.0)
    base_cost_ex: float = Field(default=0.0, ge=0.0, le=100000.0)
    target_sell_ex: float | None = Field(default=None, ge=0.0, le=500000.0)
    residual_miss_ex: float = Field(default=0.0, ge=0.0, le=500000.0)
    target_groups: list[str] = Field(default_factory=list)
    notes: str | None = None


class ProjectUpdatePayload(BaseModel):
    mode: str | None = Field(default=None, pattern="^(profit_ev|self_craft|controlled_gamble)$")
    playbook_key: str | None = None
    budget_limit_ex: float | None = Field(default=None, ge=1.0, le=100000.0)
    base_cost_ex: float | None = Field(default=None, ge=0.0, le=100000.0)
    target_sell_ex: float | None = Field(default=None, ge=0.0, le=500000.0)
    residual_miss_ex: float | None = Field(default=None, ge=0.0, le=500000.0)
    target_groups: list[str] | None = None
    notes: str | None = None


class ProjectStepPayload(BaseModel):
    scan_id: int
    action_label: str = Field(default="Прокид", min_length=1, max_length=120)
    material_key: str | None = None
    qty: int = Field(default=1, ge=1, le=500)
    custom_cost_ex: float | None = Field(default=None, ge=0.0)
    custom_cost_gold: int | None = Field(default=None, ge=0)
    notes: str | None = None


class ProjectClosePayload(BaseModel):
    status: str = Field(..., pattern="^(sold|equipped|bricked|active)$")
    final_sale_ex: float | None = Field(default=None, ge=0.0)
    notes: str | None = None


class ProjectSimPayload(BaseModel):
    step_material_key: str | None = None
    custom_step_cost_ex: float | None = Field(default=None, ge=0.0)
    custom_p_hit_pct: float | None = Field(default=None, ge=1.0, le=100.0)


@router.get("/overview")
def get_crafting_overview(c: CompanionContainer = Depends(get_container)) -> dict[str, Any]:
    return {
        "budget_ex": c.budget_ex,
        "catalog": c.craft_catalog.get_status(),
        "playbooks": PLAYBOOKS,
        "materials": c.cost_resolver.list_key_materials(),
        "recipes": _price_ops_recipes(c),
    }


@router.post("/budget")
def update_budget(
    payload: BudgetPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"budget_ex": c.set_budget_ex(payload.budget_ex)}


@router.get("/projects")
def list_projects(
    status: str | None = Query(default=None),
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    projects = c.projects_store.list_projects(status=status)
    closed = [p for p in projects if p["status"] in {"sold", "equipped", "bricked"}]
    journal_summary = {
        "closed_count": len(closed),
        "total_sunk_ex": round(sum(p["sunk_cost_ex"] for p in closed), 2),
        "total_return_ex": round(sum(float(p["final_sale_ex"] or 0.0) for p in closed), 2),
        "total_pnl_ex": round(
            sum(float(p["real_pnl_ex"] or 0.0) for p in closed if p["real_pnl_ex"] is not None), 2
        ),
    }
    return {"projects": projects, "journal_summary": journal_summary}


@router.post("/projects")
async def create_project(
    payload: ProjectCreatePayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    scan = c.store.get_scan(payload.scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Скан не найден.")
    active_char = c.char_store.get_active_character()
    ilvl = int(scan.get("item_level") or 1)
    pb_key = payload.playbook_key
    if pb_key not in PLAYBOOKS:
        pb_key = "forgemark_sub64" if ilvl <= 64 else "forgemark_bloodvial_endgame"

    proj = c.projects_store.create_project(
        scan=scan,
        char_id=active_char["char_id"] if active_char else None,
        mode=payload.mode,
        playbook_key=pb_key,
        budget_limit_ex=payload.budget_limit_ex,
        base_cost_ex=payload.base_cost_ex,
        target_sell_ex=payload.target_sell_ex,
        residual_miss_ex=payload.residual_miss_ex,
        target_groups=payload.target_groups,
        notes=payload.notes,
    )
    await c.hub.broadcast({"type": "projects_updated"})
    return proj


@router.get("/projects/export")
def export_projects_csv(c: CompanionContainer = Depends(get_container)) -> Response:
    projects = c.projects_store.list_projects()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "project_id", "name", "base_type", "item_class", "item_level",
        "mode", "playbook_key", "status", "budget_limit_ex", "base_cost_ex",
        "steps_count", "sunk_cost_ex", "total_gold", "target_sell_ex",
        "final_sale_ex", "real_pnl_ex", "real_roi_pct", "created_at", "updated_at",
    ])
    for p in projects:
        writer.writerow([
            p["project_id"], p["name"], p.get("base_type") or "", p["item_class"], p["item_level"],
            p["mode"], p["playbook_key"], p["status"], p["budget_limit_ex"], p["base_cost_ex"],
            p["steps_count"], p["sunk_cost_ex"], p["total_gold"], p.get("target_sell_ex") or "",
            p.get("final_sale_ex") if p.get("final_sale_ex") is not None else "",
            p.get("real_pnl_ex") if p.get("real_pnl_ex") is not None else "",
            p.get("real_roi_pct") if p.get("real_roi_pct") is not None else "",
            p["created_at"], p["updated_at"],
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="poe2_craft_journal.csv"'},
    )


@router.get("/projects/{project_id}")
def get_project_detail(
    project_id: int,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    proj = c.projects_store.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Проект не найден.")
    targets = c.craft_catalog.list_target_families(
        proj["item_class"], proj.get("base_type"), int(proj["item_level"])
    )
    gb = c.guidebook.build_guidebook(proj)
    return {"project": proj, "available_targets": targets, "guidebook": gb}


@router.patch("/projects/{project_id}")
async def update_project(
    project_id: int,
    payload: ProjectUpdatePayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    updated = c.projects_store.update_project_settings(
        project_id=project_id,
        mode=payload.mode,
        playbook_key=payload.playbook_key,
        budget_limit_ex=payload.budget_limit_ex,
        base_cost_ex=payload.base_cost_ex,
        target_sell_ex=payload.target_sell_ex,
        residual_miss_ex=payload.residual_miss_ex,
        target_groups=payload.target_groups,
        notes=payload.notes,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Проект не найден.")
    await c.hub.broadcast({"type": "projects_updated"})
    return {"project": updated, "guidebook": c.guidebook.build_guidebook(updated)}


@router.post("/projects/{project_id}/simulate")
def simulate_project_endpoint(
    project_id: int,
    payload: ProjectSimPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    proj = c.projects_store.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Проект не найден.")
    gb = c.guidebook.build_guidebook(
        proj,
        step_material_key=payload.step_material_key,
        custom_step_cost_ex=payload.custom_step_cost_ex,
        custom_p_hit_pct=payload.custom_p_hit_pct,
    )
    return {"project": proj, "guidebook": gb}


@router.post("/projects/{project_id}/steps")
async def add_project_step(
    project_id: int,
    payload: ProjectStepPayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    scan = c.store.get_scan(payload.scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Скан не найден.")

    cost_ex = payload.custom_cost_ex
    cost_gold = payload.custom_cost_gold
    action_label = payload.action_label

    if payload.material_key:
        mat = c.cost_resolver.resolve_key(payload.material_key)
        if cost_ex is None:
            cost_ex = round(float(mat["price_ex"] or 0.0) * payload.qty, 2)
        if cost_gold is None:
            cost_gold = int(mat.get("est_gold") or 0) * payload.qty
        if action_label == "Прокид":
            action_label = f"{payload.qty}× {mat['name']}"

    updated = c.projects_store.add_step(
        project_id=project_id,
        scan=scan,
        action_label=action_label,
        material_key=payload.material_key,
        cost_ex=float(cost_ex or 0.0),
        cost_gold=int(cost_gold or 0),
        notes=payload.notes,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Проект не найден.")
    await c.hub.broadcast({"type": "projects_updated"})
    return {"project": updated, "guidebook": c.guidebook.build_guidebook(updated)}


@router.post("/projects/{project_id}/close")
async def close_project(
    project_id: int,
    payload: ProjectClosePayload,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    updated = c.projects_store.close_project(
        project_id=project_id,
        status=payload.status,
        final_sale_ex=payload.final_sale_ex,
        notes=payload.notes,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Проект не найден.")
    await c.hub.broadcast({"type": "projects_updated"})
    return {"project": updated}


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: int,
    c: CompanionContainer = Depends(get_container),
) -> dict[str, Any]:
    ok = c.projects_store.delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Проект не найден.")
    await c.hub.broadcast({"type": "projects_updated"})
    return {"deleted": project_id}


def _price_ops_recipes(c: CompanionContainer) -> list[dict[str, Any]]:
    payload = yaml.safe_load(OPS_LOG_PATH.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for rec in payload.get("craft_recipes", []):
        if not rec.get("is_active", True):
            continue
        inputs = [(str(i["item_name"]), int(i.get("qty", 1))) for i in rec.get("inputs", [])]
        priced = c.cost_resolver.price_bundle(inputs)
        p_hit = float(rec.get("success_probability", 1.0))
        gold = int(rec.get("expected_gold_cost", priced["total_gold"]))
        metrics = compute_ev_metrics(
            step_cost_ex=priced["total_ex"],
            step_gold=gold,
            p_hit=p_hit,
        )
        out.append(
            {
                "recipe_key": rec["recipe_key"],
                "name": rec["name"],
                "mechanic_tag": rec.get("mechanic_tag"),
                "target_category": rec.get("target_category"),
                "ilvl_range": f"{rec.get('ilvl_min', 1)}–{rec.get('ilvl_max') or '82+'}",
                "inputs": priced["breakdown"],
                "missing_prices": priced["missing"],
                "metrics": metrics,
                "notes": rec.get("notes"),
            }
        )
    return out