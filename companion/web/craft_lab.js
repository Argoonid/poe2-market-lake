window.PoeCraftLab = (() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const badge = (tag, label) => `<span class="badge b-${esc(tag)}">${esc(label || tag)}</span>`;

  const REP_SHORT = {
    one_shot: "1×",
    resettable_slot: "1 СЛОТ",
    repeatable_spam: "СПАМ",
  };

  const QUICK_STOCK_KEYS = [
    ["transmute", "Transmutation"],
    ["augment", "Augmentation"],
    ["regal", "Regal Orb"],
    ["alchemy", "Alchemy"],
    ["exalted", "Exalted Orb"],
    ["greater_exalted", "Greater Exalt"],
    ["chaos", "Chaos Orb"],
    ["greater_chaos", "Greater Chaos"],
    ["annulment", "Annulment"],
    ["artificer", "Artificer's"],
    ["vaal", "Vaal Orb"],
    ["divine", "Divine Orb"],
    ["crimson_iron", "Crimson Iron"],
    ["scarlet_hide", "Scarlet Hide"],
    ["vermilion_gold", "Vermilion Gold"],
    ["gnawed_jawbone", "Gnawed Jawbone"],
    ["gnawed_rib", "Gnawed Rib"],
    ["gnawed_collarbone", "Gnawed Collarbone"],
  ];

  let overviewData = null;
  let projectsList = [];
  let selectedProjectId = null;
  let currentDetail = null;
  let selectedTargets = new Set();
  let recentScansGetter = () => [];

  function setScansProvider(fn) { recentScansGetter = fn; }

  function compactGuardLabel(text) {
    if (text.startsWith("VAAL_LOCK")) return "VAAL LOCK (надет)";
    if (text.startsWith("CAMPAIGN_DISCIPLINE")) return "Кампания <65 · без Ex/Chaos";
    return text.slice(0, 48);
  }

  function renderMiniPlan(item, onCreateProject) {
    const showTrade2 = Boolean(item?.scan_id) && item.rarity !== "Currency" && item.rarity !== "Gem";
    const plan = item?.craft_plan;
    const showCraft = Boolean(plan && plan.state !== "NOT_CRAFTABLE_SCOPE");
    if (!showCraft && !showTrade2) return "";

    let craftHtml = "";
    if (showCraft) {
      const guards = (plan.guardrails || []).map((g) => `<span class="guard-pill" title="${esc(g)}">${esc(compactGuardLabel(g))}</span>`).join("");
      const branches = plan.branches || [];
      const inBudget = branches.filter((b) => b.within_budget);
      const overBudget = branches.filter((b) => !b.within_budget);

      const renderBranch = (b) => {
        const m = b.metrics || {};
        const costTxt = m.step_cost_ex > 0 ? `${m.step_cost_ex} Ex` : "0 Ex";
        const repTag = b.repeatability ? badge(b.repeatability, REP_SHORT[b.repeatability] || b.repeatability) : "";
        return `
          <div class="craft-branch ${b.within_budget ? "" : "over-budget"}">
            <div style="display:flex; justify-content:space-between; gap:6px; align-items:center; flex-wrap:wrap;">
              <strong>${esc(b.title)}</strong>
              <span class="muted" style="font-size:11px;">${repTag} ${esc(costTxt)} · P≈${m.p_hit_pct}%</span>
            </div>
            <div style="font-size:11px; color:#93c5fd; margin-top:2px;">
              Break-Even: <strong>${m.break_even_ex} Ex</strong> · ~${m.expected_attempts} попыт.
            </div>
          </div>
        `;
      };

      let bodyHtml = "";
      if (!branches.length) {
        bodyHtml = `<div class="muted" style="margin-top:6px; font-size:11.5px;">${esc(plan.stop_reason || "Нет выгодных шагов.")}</div>`;
      } else {
        bodyHtml = inBudget.map(renderBranch).join("") || `<div class="muted" style="margin-top:5px; font-size:11px;">Выше бюджета (${plan.budget_ex} Ex).</div>`;
        if (overBudget.length) {
          bodyHtml += `<details style="margin-top:5px;"><summary class="muted" style="cursor:pointer; font-size:11px;">Выше бюджета (${overBudget.length})</summary>${overBudget.map(renderBranch).join("")}</details>`;
        }
      }

      craftHtml = `
        <div class="craft-box">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <div><strong>Крафт-план</strong> <span class="muted" style="font-size:11px;">· ilvl ${item.item_level || "?"}</span></div>
            <button id="btnAddToCraftLab" class="primary" style="padding:3px 8px; font-size:11px;">+ В Craft Lab</button>
          </div>
          ${guards ? `<div class="guard-pills">${guards}</div>` : ""}
          ${bodyHtml}
        </div>
      `;
    }

    const trade2Html = showTrade2
      ? `<div id="scanTrade2Mount" class="t2-box" style="margin-top:8px;"></div>`
      : "";

    setTimeout(() => {
      const btn = $("btnAddToCraftLab");
      if (btn && onCreateProject) btn.onclick = () => onCreateProject(item);
      if (showTrade2 && window.PoeTrade2) {
        window.PoeTrade2.mount({
          containerId: "scanTrade2Mount",
          scanId: item.scan_id,
          compact: true,
        });
      }
    }, 0);

    return `${craftHtml}${trade2Html}`;
  }

  async function createProjectFromScan(item) {
    const budget = Number($("budgetInput")?.value || 30);
    const ilvl = Number(item.item_level || 1);
    const isFrac = Boolean(item.parsed?.fractured);
    const isNonRare = item.rarity === "Normal" || item.rarity === "Magic";
    const pb = isNonRare
      ? "clean_base_essence"
      : (isFrac ? "fractured_chaos_spam" : (ilvl <= 64 ? "forgemark_sub64" : "forgemark_bloodvial_endgame"));

    const res = await fetch("/api/crafting/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scan_id: item.scan_id,
        mode: "balanced_ev",
        playbook_key: pb,
        budget_limit_ex: budget,
        lock_on_create: true,
      }),
    });
    if (!res.ok) return alert((await res.json()).detail || "Не удалось создать проект");
    const created = await res.json();
    selectedProjectId = created.project_id;
    switchSubtab("workspace");
    await loadAll();
  }

  function switchSubtab(name) {
    document.querySelectorAll(".subtab").forEach((b) => b.classList.toggle("active", b.dataset.subtab === name));
    $("craft-sub-workspace").classList.toggle("hidden", name !== "workspace");
    $("craft-sub-inventory").classList.toggle("hidden", name !== "inventory");
    $("craft-sub-pricer").classList.toggle("hidden", name !== "pricer");
    $("craft-sub-journal").classList.toggle("hidden", name !== "journal");
  }

  async function loadAll() {
    await Promise.all([loadOverview(), loadProjects()]);
  }

  function renderRatesBar(rates) {
    if (!rates) return;
    $("rateDivInput").value = rates.live_div_ex;
    $("rateChaosInput").value = rates.live_chaos_ex;
    $("rateStatusTag").innerHTML = rates.has_override
      ? `<span style="color:#4ade80;">LIVE (×${rates.scale_factor})</span>`
      : `Neon`;
  }

  function renderInventoryTab() {
    const inv = overviewData?.inventory || [];
    const byKey = {};
    inv.forEach((it) => { if (it.material_key) byKey[it.material_key] = it.qty; });

    $("quickStockGrid").innerHTML = QUICK_STOCK_KEYS.map(([key, label]) => `
      <div class="stock-item">
        <span>${esc(label)}</span>
        <input type="number" min="0" step="1" data-stock-key="${esc(key)}" value="${byKey[key] ?? ""}" placeholder="—" />
      </div>
    `).join("");

    $("allInventoryBody").innerHTML = inv.map((it) => `
      <tr>
        <td><strong>${esc(it.item_name)}</strong></td>
        <td class="muted">${esc(it.material_key || "—")}</td>
        <td class="num"><strong>${it.qty}</strong></td>
        <td class="muted">${esc((it.updated_at || "").slice(11, 19))}</td>
      </tr>
    `).join("") || `<tr><td colspan="4" class="muted">Пока пусто — скопируй любой стек валюты (Ctrl+C) в игре или вбей выше.</td></tr>`;
  }

  function renderMaterialsTable() {
    const q = ($("craftMatSearch")?.value || "").trim().toLowerCase();
    const rows = (overviewData?.materials || []).filter((m) => !q || m.name.toLowerCase().includes(q) || m.category.toLowerCase().includes(q));
    $("craftMaterialsBody").innerHTML = rows.map((m) => `
      <tr>
        <td>
          <div class="item-cell">
            ${window.PoeIcons.itemVisual(m.category, m.icon_url, "", "mini-icon", "mini-icon")}
            <div><strong>${esc(m.name)}</strong><div class="muted" style="font-size:10.5px">${esc(m.category)}</div></div>
          </div>
        </td>
        <td>${badge(m.repeatability, REP_SHORT[m.repeatability] || m.repeatability)}</td>
        <td class="num">${m.in_stock != null ? `<strong style="color:${m.in_stock > 0 ? "#4ade80" : "#f87171"}">${m.in_stock}</strong>` : `<span class="muted">—</span>`}</td>
        <td class="num"><strong>${m.price_ex != null ? m.price_ex.toFixed(2) : "-"}</strong></td>
        <td class="num muted">${m.vol_div != null ? m.vol_div.toFixed(0) + " Div" : "-"}</td>
      </tr>
    `).join("");
  }

  async function loadOverview() {
    const res = await fetch("/api/crafting/overview");
    overviewData = await res.json();
    const cat = overviewData.catalog || {};
    $("craftCatalogBadge").innerHTML = `RePoE: <strong>${cat.bases_active}</strong> баз · <strong>${cat.mods_active}</strong> модов`;
    renderRatesBar(overviewData.rates);
    renderInventoryTab();
    renderMaterialsTable();

    $("craftRecipesBody").innerHTML = (overviewData.recipes || []).map((r) => `
      <tr>
        <td><strong>${esc(r.name)}</strong><div class="muted" style="font-size:11px">${esc(r.notes || "")}</div></td>
        <td>${esc(r.ilvl_range)}</td>
        <td class="num">${r.metrics.step_cost_ex} Ex</td>
        <td class="num">${r.metrics.p_hit_pct}%</td>
        <td class="num"><strong>${r.metrics.break_even_ex} Ex</strong></td>
      </tr>
    `).join("");
  }

  async function loadProjects() {
    const res = await fetch("/api/crafting/projects");
    const data = await res.json();
    projectsList = data.projects || [];
    const active = projectsList.filter((p) => p.status === "active");
    const closed = projectsList.filter((p) => p.status !== "active");

    if (!selectedProjectId || !projectsList.some((p) => p.project_id === selectedProjectId)) {
      const locked = active.find((p) => p.is_locked);
      selectedProjectId = locked?.project_id || active[0]?.project_id || projectsList[0]?.project_id || null;
    }

    $("projectSelect").innerHTML = projectsList.length
      ? projectsList.map((p) => `<option value="${p.project_id}" ${p.project_id === selectedProjectId ? "selected" : ""}>${p.is_locked ? "🔒 " : ""}#${p.project_id} ${esc(p.name)} · ilvl ${p.item_level} (${p.sunk_cost_ex}/${p.budget_limit_ex} Ex)</option>`).join("")
      : `<option value="">Нет проектов</option>`;

    const js = data.journal_summary || {};
    $("journalSummary").innerHTML = closed.length
      ? `<span class="res-pill">Завершено: <strong>${js.closed_count}</strong></span>
         <span class="res-pill">Потрачено: <strong>${js.total_sunk_ex} Ex</strong></span>
         <span class="res-pill">Возврат: <strong>${js.total_return_ex} Ex</strong></span>
         <span class="res-pill ${js.total_pnl_ex >= 0 ? "res-ok" : "res-bad"}">PnL: <strong>${js.total_pnl_ex >= 0 ? "+" : ""}${js.total_pnl_ex} Ex</strong></span>`
      : `<span class="muted">Закрывай проекты кнопками SOLD / EQUIPPED / BRICKED.</span>`;

    $("craftJournalBody").innerHTML = closed.map((p) => `
      <tr>
        <td><strong>${esc(p.name)}</strong> <span class="muted">(${esc(p.base_type || p.item_class)} ilvl ${p.item_level})</span></td>
        <td>${badge(p.status)}</td>
        <td class="num">${p.steps_count}</td>
        <td class="num">${p.sunk_cost_ex}</td>
        <td class="num">${p.final_sale_ex != null ? p.final_sale_ex : "-"}</td>
        <td class="num" style="color:${(p.real_pnl_ex || 0) >= 0 ? "#4ade80" : "#f87171"}"><strong>${p.real_pnl_ex != null ? (p.real_pnl_ex >= 0 ? "+" : "") + p.real_pnl_ex + " Ex" : "-"}</strong></td>
      </tr>
    `).join("") || `<tr><td colspan="6" class="muted">Завершённых проектов пока нет.</td></tr>`;

    if (selectedProjectId) await loadProjectDetail(selectedProjectId);
    else {
      updateLockButton(null);
      $("projectWorkspace").innerHTML = `<div class="card muted">Открой предмет на 1-й вкладке и нажми «+ В Craft Lab».</div>`;
    }
  }

  function updateLockButton(proj) {
    const btn = $("btnToggleLock");
    if (!btn) return;
    if (!proj || proj.status !== "active") {
      btn.className = "";
      btn.textContent = "Залочить";
      btn.disabled = true;
      return;
    }
    btn.disabled = false;
    btn.className = proj.is_locked ? "lock-on" : "";
    btn.textContent = proj.is_locked ? "🔒 Залочен (авто-шаги)" : "🔓 Залочить проект";
  }

  async function loadProjectDetail(projectId) {
    const res = await fetch(`/api/crafting/projects/${projectId}`);
    if (!res.ok) return;
    currentDetail = await res.json();
    selectedTargets = new Set(currentDetail.project.target_groups || []);
    updateLockButton(currentDetail.project);
    renderWorkspace();
  }

  function renderWorkspace() {
    if (!currentDetail) return;
    const p = currentDetail.project;
    const gb = currentDetail.guidebook;
    const targets = currentDetail.available_targets || [];
    const strategies = overviewData?.strategies || {};
    const legalMats = gb.legal_materials || [];
    const recentScans = recentScansGetter().slice(0, 15);

    const matOpts = legalMats.length
      ? legalMats.map((m) => {
          const tag = m.repeatability === "repeatable_spam" ? "СПАМ" : "1×";
          const st = m.in_stock != null ? ` · есть ${m.in_stock}` : "";
          return `<option value="${esc(m.key)}" ${gb.material?.key === m.key ? "selected" : ""}>[${tag}] ${esc(m.name)} (${m.price_ex != null ? m.price_ex + " Ex" : "?"}${st})</option>`;
        }).join("")
      : `<option value="">Нет легальных сфер</option>`;

    const scanOpts = recentScans.map((s) => `<option value="${s.scan_id}">#${s.scan_id} ${esc(s.name)} (${esc(s.rarity)} ilvl ${s.item_level || "?"})</option>`).join("");

    // 4 кнопки стратегий
    const stratBar = Object.entries(strategies).map(([k, meta]) => `
      <button class="strat-btn ${gb.strategy === k ? "active" : ""}" data-strat="${esc(k)}" title="${esc(meta.desc)}">${esc(meta.title)}</button>
    `).join("");

    // Аудит текущих модов предмета (KEEP / LOCKED / UPGRADE / REPLACE)
    const audit = gb.mod_audit;
    const auditHtml = audit
      ? `
        <div class="ws-label">
          <span>Текущие моды (${esc(audit.rarity)} · ${audit.prefixes}P/${audit.suffixes}S · открыто ${audit.open_prefixes}P/${audit.open_suffixes}S)</span>
          <span class="muted" style="font-weight:400;">Якоря: ${audit.keep_count} · Апгрейд: ${audit.upgrade_count} · Мусор: ${audit.replace_count}</span>
        </div>
        <div class="audit-list">
          ${(audit.mods || []).map((m) => `
            <div class="audit-row" title="${esc(m.note)}">
              <span class="audit-mod-text">${m.tier ? `<span class="muted">[T${m.tier}]</span> ` : ""}${esc(m.text)}</span>
              ${badge(m.action)}
            </div>
          `).join("") || `<div class="muted" style="font-size:11.5px;">Модов нет (чистая база).</div>`}
        </div>
      `
      : "";

    const targetChips = targets.length
      ? targets.map((t) => {
          const fk = t.family_key || t.group;
          const act = selectedTargets.has(fk) ? "active" : "";
          return `<span class="target-chip ${act}" data-grp="${esc(fk)}">[${t.slot === "prefix" ? "P" : "S"}] ${esc(t.label)} <span class="muted">${t.tiers_available}T</span></span>`;
        }).join("")
      : `<span class="muted">База не найдена в RePoE — оценка по классу.</span>`;

    // Дерево легальных решений (decision_nodes)
    const nodesHtml = (gb.decision_nodes || []).slice(0, 4).map((n) => {
      const stockPill = n.in_stock != null
        ? (n.in_stock >= 1 ? `<span class="badge b-KEEP">В запасе: ${n.in_stock}</span>` : `<span class="badge b-REPLACE">Нет в запасе</span>`)
        : "";
      const evTxt = n.forward_ev_ex != null
        ? `<span style="color:${n.forward_ev_ex >= 0 ? "#4ade80" : "#f87171"}">Fwd EV: <strong>${n.forward_ev_ex >= 0 ? "+" : ""}${n.forward_ev_ex} Ex</strong></span>`
        : "";
      const simBtn = n.material_key
        ? `<button class="btn-sim-node" data-mat="${esc(n.material_key)}" style="padding:2px 7px; font-size:11px;">Расчёт</button>`
        : "";
      return `
        <div class="node-card ${n.within_budget ? "" : "node-over"}">
          <div class="node-head">
            <strong>${esc(n.title)}</strong>
            <div class="controls" style="gap:5px;">
              ${badge(n.repeatability, REP_SHORT[n.repeatability] || n.repeatability)}
              ${stockPill}
              ${simBtn}
            </div>
          </div>
          <div style="margin-top:3px;">${esc(n.action)}</div>
          <div class="node-meta muted">
            <span>Шаг: <strong style="color:#dce3f0;">${n.cost_ex} Ex</strong></span>
            <span>· P≈<strong style="color:#dce3f0;">${n.p_hit_pct}%</strong></span>
            ${evTxt ? `<span>· ${evTxt}</span>` : ""}
          </div>
          <div class="node-outcomes">
            <div class="out-hit"><strong>HIT:</strong> ${esc(n.outcomes?.hit)}</div>
            <div class="out-piv"><strong>PIVOT:</strong> ${esc(n.outcomes?.pivot)}</div>
            <div class="out-miss"><strong>MISS:</strong> ${esc(n.outcomes?.miss)}</div>
          </div>
        </div>
      `;
    }).join("") || `<div class="muted">Нет доступных легальных шагов.</div>`;

    const goalsHtml = (gb.goal_tiers || []).map((g) => `
      <div class="goal-card goal-${esc(g.tier)} ${g.locked ? "goal-locked" : ""}">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>${esc(g.title)}</strong>
          <strong style="color:#facc15;">~${g.target_price_ex} Ex</strong>
        </div>
        <div class="muted">${esc(g.condition)}</div>
        <div>${esc(g.plan)}</div>
        ${g.locked
          ? `<div style="color:#f87171; font-size:10.5px; margin-top:auto;">${esc(g.lock_reason || "Закрыто")}</div>`
          : `<button class="btn-pick-goal" data-price="${g.target_price_ex}" style="margin-top:auto; padding:3px 7px; font-size:11px;">Цель ${g.target_price_ex} Ex</button>`}
      </div>
    `).join("");

    const unitColTitle = gb.attempt_scope === "SAME_ITEM" ? "Прокид" : "База (1×)";
    const ladderRows = (gb.ladder || []).map((r) => `
      <tr style="${r.within_remaining_budget ? "" : "opacity:0.42"}">
        <td><strong>${esc(r.unit_label)}</strong></td>
        <td class="num"><strong>${r.cum_hit_pct}%</strong></td>
        <td class="num">${r.worst_cost_ex} Ex</td>
        <td class="num muted">${r.exp_forward_cost_ex} Ex</td>
        <td class="num" style="color:${(r.forward_ev_ex ?? 0) >= 0 ? "#4ade80" : "#f87171"}">${r.forward_ev_ex != null ? (r.forward_ev_ex >= 0 ? "+" : "") + r.forward_ev_ex + " Ex" : "—"}</td>
      </tr>
    `).join("");

    const stepsHtml = (p.steps || []).slice().reverse().map((st) => {
      const cleanLabel = String(st.action_label || "").replace(/^Шаг\s+\d+:\s*/i, "");
      const add = (st.mod_diff?.added || []).map((m) => `<div style="color:#4ade80;">+ ${esc(m)}</div>`).join("");
      const rem = (st.mod_diff?.removed || []).map((m) => `<div style="color:#f87171;">- ${esc(m)}</div>`).join("");
      const delBtn = st.step_num > 0
        ? `<button class="step-del" data-step-id="${st.step_id}" title="Удалить ошибочный шаг">×</button>`
        : "";
      return `
        <div class="step-row">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span><strong>#${st.step_num}</strong> · ${esc(cleanLabel)}</span>
            <span class="muted">${st.cost_ex} Ex${delBtn}</span>
          </div>
          ${add}${rem}
        </div>
      `;
    }).join("");

    $("projectWorkspace").innerHTML = `
      <div class="ws-grid">
        <div class="ws-section">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px; margin-bottom:10px;">
            <div>
              <strong style="font-size:14px;">${esc(p.name)}</strong>
              <span class="muted">· ${esc(audit?.rarity || "")} · ilvl ${p.item_level}</span>
            </div>
            <div class="controls" style="gap:5px;">
              <span class="res-pill">Sunk: <strong>${p.sunk_cost_ex} Ex</strong></span>
              <span class="res-pill">Остаток: <strong>${p.remaining_budget_ex} Ex</strong></span>
              ${badge(gb.mode_verdict)}
            </div>
          </div>

          <div class="ws-label">Стратегия (меняет шаги и приоритеты)</div>
          <div class="strat-bar">${stratBar}</div>

          <div class="sim-grid-3">
            <div class="sim-field">
              <label>Бюджет (Ex)</label>
              <input id="projBudget" type="number" min="1" step="1" value="${p.budget_limit_ex}" />
            </div>
            <div class="sim-field">
              <label>Цена базы (Ex)</label>
              <input id="projBaseCost" type="number" min="0" step="0.5" value="${p.base_cost_ex}" />
            </div>
            <div class="sim-field">
              <label>Цель продажи (Ex)</label>
              <input id="projTargetSell" type="number" min="0" step="1" value="${p.target_sell_ex ?? ""}" placeholder="Из trade2 или вручную" />
            </div>
          </div>
          <details class="ev-adv-details" ${p.residual_miss_ex > 0 ? "open" : ""}>
            <summary>Доп. параметры EV (возврат при промахе / Pivot: ${p.residual_miss_ex} Ex)</summary>
            <div style="display:flex; align-items:center; gap:8px; margin-top:5px;">
              <label for="projResidual">Остаточная цена при промахе (Ex):</label>
              <input id="projResidual" type="number" min="0" step="1" value="${p.residual_miss_ex}" style="width:84px;" />
            </div>
          </details>

          ${auditHtml}

          <details style="margin-top:10px;">
            <summary class="ws-label" style="cursor:pointer; margin:0;">Целевые моды RePoE (${selectedTargets.size} выбрано из ${targets.length})</summary>
            <div class="target-chips" id="targetChipsBox" style="margin-top:6px;">${targetChips}</div>
          </details>

          <div class="controls" style="margin-top:10px;">
            <button id="btnSaveProjectParams" class="primary">Сохранить и пересчитать</button>
          </div>

          <div class="ws-label">Записать шаг вручную (только легальные сферы)</div>
          <div class="controls">
            <select id="stepScanSelect" style="flex:1; min-width:140px;">${scanOpts}</select>
            <select id="stepMatSelect" style="max-width:190px;" ${legalMats.length ? "" : "disabled"}>${matOpts}</select>
            <input id="stepQty" type="number" min="1" value="1" style="width:46px;" />
            <input id="stepCustomEx" type="number" min="0" step="0.5" placeholder="Ex" style="width:62px;" />
            <button id="btnLogStep" class="violet" ${legalMats.length ? "" : "disabled"}>+ Шаг</button>
          </div>

          <div class="ws-label">История шагов (${p.steps.length}) · <span class="muted" style="font-weight:400;">× = откат миссклика</span></div>
          <div style="max-height:155px; overflow-y:auto;">${stepsHtml}</div>

          <div class="controls" style="margin-top:10px; padding-top:8px; border-top:1px solid var(--border);">
            <span class="muted" style="font-size:11.5px;">Закрыть:</span>
            <input id="closeSaleEx" type="number" min="0" step="1" placeholder="Итог (Ex)" style="width:95px;" />
            <button id="btnCloseSold" class="primary">SOLD</button>
            <button id="btnCloseEquip" class="violet">EQUIPPED</button>
            <button id="btnCloseBrick">BRICKED</button>
          </div>
        </div>

        <div class="ws-section">
          <div class="scope-strip scope-${esc(gb.attempt_scope)}">
            <span>${badge(gb.repeatability, REP_SHORT[gb.repeatability] || gb.repeatability)} ${esc(gb.scope_warning)}</span>
          </div>

          <div style="font-size:12px; margin-bottom:10px;">
            <strong>${esc(gb.mode_note)}</strong>
            <div class="muted" style="font-size:11.5px; margin-top:2px;">
              Попытка (${esc(gb.material?.name)}): <strong>${gb.unit_attempt_cost_ex} Ex</strong> ·
              P≈<strong>${gb.p_hit_pct}%</strong> (${esc(gb.p_source)}) ·
              Break-Even: <strong>${gb.forward_break_even_ex} Ex</strong>
            </div>
          </div>

          <div class="ws-label">Следующие легальные шаги и развилки</div>
          <div>${nodesHtml}</div>

          <div class="ws-label">3 порога выхода</div>
          <div class="goal-grid">${goalsHtml}</div>

          <div class="ws-label">
            <span>${gb.attempt_scope === "SAME_ITEM" ? "Лесенка прокидов (1 вещь)" : "Партия баз (1× на базу)"}</span>
            <div class="controls" style="gap:4px;">
              <select id="simMatOverride" style="padding:2px 6px; font-size:11.5px;" ${legalMats.length ? "" : "disabled"}>${matOpts}</select>
              <button id="btnRecalcMat" style="padding:2px 8px; font-size:11.5px;" ${legalMats.length ? "" : "disabled"}>Тест</button>
            </div>
          </div>
          <table>
            <thead>
              <tr><th>${esc(unitColTitle)}</th><th class="num">Шанс</th><th class="num">Макс.</th><th class="num">Ср. трата</th><th class="num">Fwd EV</th></tr>
            </thead>
            <tbody>${ladderRows || '<tr><td colspan="5" class="muted">Нет данных.</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;

    const patchProject = async (extra = {}) => {
      const tsRaw = $("projTargetSell").value.trim();
      const res = await fetch(`/api/crafting/projects/${p.project_id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: extra.mode || gb.strategy,
          budget_limit_ex: Number($("projBudget").value || 30),
          base_cost_ex: Number($("projBaseCost").value || 0),
          target_sell_ex: extra.target_sell_ex !== undefined ? extra.target_sell_ex : (tsRaw === "" ? null : Number(tsRaw)),
          residual_miss_ex: Number($("projResidual").value || 0),
          target_groups: [...selectedTargets],
        }),
      });
      if (res.ok) await loadProjects();
    };

    const chipsBox = $("targetChipsBox");
    if (chipsBox) {
      chipsBox.querySelectorAll(".target-chip").forEach((el) => {
        el.onclick = () => {
          const grp = el.dataset.grp;
          if (selectedTargets.has(grp)) selectedTargets.delete(grp);
          else selectedTargets.add(grp);
          el.classList.toggle("active", selectedTargets.has(grp));
        };
      });
    }

    $("projectWorkspace").querySelectorAll(".strat-btn").forEach((btn) => {
      btn.onclick = () => patchProject({ mode: btn.dataset.strat });
    });

    $("btnSaveProjectParams").onclick = () => patchProject();

    if (window.PoeTrade2) {
      window.PoeTrade2.mount({
        containerId: "projTrade2Mount",
        projectId: p.project_id,
        onApplyTargetPrice: (priceEx) => patchProject({ target_sell_ex: priceEx }),
      });
    }

    $("projectWorkspace").querySelectorAll(".btn-pick-goal").forEach((btn) => {
      btn.onclick = () => patchProject({ target_sell_ex: Number(btn.dataset.price) });
    });

    const simulateMaterial = async (matKey) => {
      const res = await fetch(`/api/crafting/projects/${p.project_id}/simulate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ step_material_key: matKey }),
      });
      if (res.ok) { currentDetail.guidebook = (await res.json()).guidebook; renderWorkspace(); }
    };

    $("btnRecalcMat").onclick = () => simulateMaterial($("simMatOverride").value);
    $("projectWorkspace").querySelectorAll(".btn-sim-node").forEach((btn) => {
      btn.onclick = () => simulateMaterial(btn.dataset.mat);
    });

    $("projectWorkspace").querySelectorAll(".step-del").forEach((btn) => {
      btn.onclick = async () => {
        const sid = Number(btn.dataset.stepId);
        const res = await fetch(`/api/crafting/projects/${p.project_id}/steps/${sid}`, { method: "DELETE" });
        if (res.ok) await loadProjects();
      };
    });

    $("btnLogStep").onclick = async () => {
      const scanId = Number($("stepScanSelect").value);
      if (!scanId) return alert("Нет скана.");
      const exRaw = $("stepCustomEx").value.trim();
      const res = await fetch(`/api/crafting/projects/${p.project_id}/steps`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scan_id: scanId,
          material_key: $("stepMatSelect").value || null,
          qty: Number($("stepQty").value || 1),
          custom_cost_ex: exRaw === "" ? null : Number(exRaw),
        }),
      });
      if (res.ok) { $("stepCandidateBanner").classList.add("hidden"); await loadProjects(); }
    };

    const doClose = async (status) => {
      const valRaw = $("closeSaleEx").value.trim();
      await fetch(`/api/crafting/projects/${p.project_id}/close`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, final_sale_ex: valRaw === "" ? 0 : Number(valRaw) }),
      });
      await loadProjects();
    };
    $("btnCloseSold").onclick = () => doClose("sold");
    $("btnCloseEquip").onclick = () => doClose("equipped");
    $("btnCloseBrick").onclick = () => doClose("bricked");
  }

  function showAutoStepToast(payload) {
    const box = $("stepCandidateBanner");
    box.classList.remove("hidden");
    box.innerHTML = `
      <div>
        <strong>🔒 Авто-шаг #${payload.step_num} записан в #${payload.project_id} «${esc(payload.project_name)}»</strong>
        <span class="muted"> · ${esc(payload.action_label)} (${payload.cost_ex} Ex)</span>
      </div>
      <div class="controls">
        <button id="btnUndoAutoStep" class="danger">Отменить шаг (Undo)</button>
        <button id="btnDismissToast">Ок</button>
      </div>
    `;
    $("btnDismissToast").onclick = () => box.classList.add("hidden");
    $("btnUndoAutoStep").onclick = async () => {
      const res = await fetch(`/api/crafting/projects/${payload.project_id}/steps/${payload.step_id}`, { method: "DELETE" });
      if (res.ok) { box.classList.add("hidden"); await loadProjects(); }
    };
  }

  function showStepCandidate(payload) {
    const materials = currentDetail?.guidebook?.legal_materials?.length
      ? currentDetail.guidebook.legal_materials
      : (overviewData?.materials || []);
    const opts = materials.slice(0, 25).map((m) => `<option value="${esc(m.key)}">${esc(m.name)} (${m.price_ex != null ? m.price_ex + " Ex" : "?"})</option>`).join("");
    const box = $("stepCandidateBanner");
    box.classList.remove("hidden");
    box.innerHTML = `
      <div><strong>Обновление #${payload.project_id} «${esc(payload.project_name)}»</strong> · записать Шаг ${payload.next_step_num}?</div>
      <div class="controls">
        <select id="candMatSelect">${opts}</select>
        <input id="candCustomEx" type="number" min="0" step="0.5" placeholder="Ex" style="width:76px;" />
        <button id="btnAcceptCand" class="primary">Записать</button>
        <button id="btnDismissCand">×</button>
      </div>
    `;
    $("btnDismissCand").onclick = () => box.classList.add("hidden");
    $("btnAcceptCand").onclick = async () => {
      const exRaw = $("candCustomEx").value.trim();
      const res = await fetch(`/api/crafting/projects/${payload.project_id}/steps`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scan_id: payload.scan.scan_id,
          material_key: $("candMatSelect").value || null,
          custom_cost_ex: exRaw === "" ? null : Number(exRaw),
        }),
      });
      if (res.ok) { box.classList.add("hidden"); selectedProjectId = payload.project_id; await loadProjects(); }
    };
  }

  function onInventoryUpdated() {
    loadAll();
  }

  function initControls() {
    document.querySelectorAll(".subtab").forEach((b) => { b.onclick = () => switchSubtab(b.dataset.subtab); });
    if ($("craftMatSearch")) $("craftMatSearch").oninput = renderMaterialsTable;

    $("projectSelect").onchange = () => {
      selectedProjectId = Number($("projectSelect").value) || null;
      if (selectedProjectId) loadProjectDetail(selectedProjectId);
    };

    $("btnToggleLock").onclick = async () => {
      if (!currentDetail?.project) return;
      const p = currentDetail.project;
      const res = await fetch(`/api/crafting/projects/${p.project_id}/lock`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ locked: !p.is_locked }),
      });
      if (res.ok) await loadProjects();
    };

    $("btnDeleteProject").onclick = async () => {
      if (!selectedProjectId) return;
      await fetch(`/api/crafting/projects/${selectedProjectId}`, { method: "DELETE" });
      selectedProjectId = null;
      await loadProjects();
    };

    $("btnApplyRates").onclick = async () => {
      const divVal = Number($("rateDivInput").value || 0);
      const chVal = Number($("rateChaosInput").value || 0);
      const res = await fetch("/api/crafting/rates", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ divine_ex: divVal > 0 ? divVal : null, chaos_ex: chVal > 0 ? chVal : null }),
      });
      if (res.ok) await loadAll();
    };

    $("btnResetRates").onclick = async () => {
      const res = await fetch("/api/crafting/rates", { method: "DELETE" });
      if (res.ok) await loadAll();
    };

    $("btnSaveQuickStock").onclick = async () => {
      const items = {};
      $("quickStockGrid").querySelectorAll("input[data-stock-key]").forEach((inp) => {
        const raw = inp.value.trim();
        if (raw !== "") items[inp.dataset.stockKey] = Math.max(0, parseInt(raw, 10) || 0);
      });
      const res = await fetch("/api/crafting/inventory", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items }),
      });
      if (res.ok) await loadAll();
    };
  }

  return {
    renderMiniPlan,
    createProjectFromScan,
    loadAll,
    showAutoStepToast,
    showStepCandidate,
    onInventoryUpdated,
    initControls,
    setScansProvider,
  };
})();