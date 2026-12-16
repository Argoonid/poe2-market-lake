(() => {
  let scans = [];
  let selectedScanId = null;
  let activeChar = null;
  let buildHealth = null;
  let charList = [];
  let archetypes = [];
  let weaponSet = 1;

  const SLOT_LABELS = {
    weapon_1: "Set I — Осн.", weapon_2: "Set I — Втор.",
    weapon_3: "Set II — Осн.", weapon_4: "Set II — Втор.",
    helmet: "Шлем", body_armour: "Броня", gloves: "Перчатки", boots: "Ботинки",
    amulet: "Амулет", ring_1: "Кольцо 1", ring_2: "Кольцо 2", belt: "Пояс",
    life_flask: "HP Фласка", mana_flask: "MP Фласка",
    charm_1: "Чарм 1", charm_2: "Чарм 2", charm_3: "Чарм 3",
  };

  const DIFF_LABELS = {
    total_dps: ["DPS", ""], build_score: ["Score", ""], life: ["Life", ""],
    spirit: ["Spirit", ""], movement_speed: ["MS", "%"],
    fire_res: ["Fire", "%"], cold_res: ["Cold", "%"], lightning_res: ["Light", "%"], chaos_res: ["Chaos", "%"],
    evasion: ["EV", ""], energy_shield: ["ES", ""], armour: ["AR", ""],
  };

  const WEAPON_CLASSES = new Set([
    "daggers", "claws", "one hand swords", "two hand swords", "one hand axes",
    "two hand axes", "one hand maces", "two hand maces", "bows", "crossbows",
    "quarterstaves", "staves", "wands", "sceptres", "spears", "flails", "traps",
  ]);
  const OFFHAND_CLASSES = new Set(["shields", "bucklers", "foci", "quivers"]);
  const ARMOUR_MAP = {
    "helmets": ["helmet"], "body armours": ["body_armour"], "gloves": ["gloves"],
    "boots": ["boots"], "amulets": ["amulet"], "rings": ["ring_1", "ring_2"], "belts": ["belt"],
    "life flasks": ["life_flask"], "mana flasks": ["mana_flask"], "charms": ["charm_1", "charm_2", "charm_3"],
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const badge = (tag) => `<span class="badge b-${esc(tag)}">${esc(tag)}</span>`;

  function getCompatibleSlots(itemClass) {
    const low = String(itemClass || "").trim().toLowerCase();
    if (WEAPON_CLASSES.has(low)) return ["weapon_1", "weapon_2", "weapon_3", "weapon_4"];
    if (OFFHAND_CLASSES.has(low)) return ["weapon_2", "weapon_4"];
    return ARMOUR_MAP[low] || [];
  }

  function currentTargetSlot() {
    const cur = scans.find((x) => x.scan_id === selectedScanId);
    return cur?.comparison?.target_slot || null;
  }

  function refreshDollView() {
    window.PoeDoll.renderHealthBar($("healthBar"), buildHealth);
    window.PoeDoll.renderDoll(
      $("dollContainer"),
      activeChar,
      buildHealth,
      weaponSet,
      currentTargetSlot(),
      async (slot) => {
        if (!activeChar) return;
        await fetch(`/api/characters/${activeChar.char_id}/equip/${slot}`, { method: "DELETE" });
        await loadCharacters();
      }
    );
    $("btnSet1").classList.toggle("seg-active", weaponSet === 1);
    $("btnSet2").classList.toggle("seg-active", weaponSet === 2);
    syncCalibrationUi();
  }

  function syncCalibrationUi() {
    const net = buildHealth?.net || {};
    const off = buildHealth?.res_offsets || {};
    if ($("calFire") && $("calResBox")?.classList.contains("hidden")) {
      $("calFire").value = net.fire_res ?? 0;
      $("calCold").value = net.cold_res ?? 0;
      $("calLight").value = net.lightning_res ?? 0;
      $("calChaos").value = net.chaos_res ?? 0;
    }
    const btn = $("btnToggleCalRes");
    if (btn) {
      btn.classList.toggle("lock-on", Boolean(buildHealth?.calibrated));
      btn.textContent = buildHealth?.calibrated ? "Калибровка (C) ✓" : "Калибровка (C)";
    }
    if ($("calOffsetHint")) {
      const fmt = (v) => (v >= 0 ? `+${v}` : `${v}`);
      $("calOffsetHint").textContent = buildHealth?.calibrated
        ? `База (квесты+дерево): F ${fmt(off.fire_res || 0)}% · C ${fmt(off.cold_res || 0)}% · L ${fmt(off.lightning_res || 0)}% · Ch ${fmt(off.chaos_res || 0)}%`
        : "Не откалибровано (сначала закрепи актуальный шмот на кукле)";
    }
  }

  function renderCharacterBar(logPath) {
    $("charSelect").innerHTML = charList.map((c) =>
      `<option value="${c.char_id}" ${activeChar && c.char_id === activeChar.char_id ? "selected" : ""}>${esc(c.name)} (${esc(c.class_name)} · lvl ${c.level})</option>`
    ).join("");

    $("cfArchetype").innerHTML = archetypes.map((a) =>
      `<option value="${esc(a.archetype)}">${esc(a.archetype)} (${esc(a.class_name)})</option>`
    ).join("");

    if (activeChar) {
      const zoneTxt = activeChar.last_zone ? ` · Зона: ${esc(activeChar.last_zone)}` : "";
      $("charMeta").innerHTML = `Билд: <strong>${esc(activeChar.archetype)}</strong> · Стадия: <strong>${esc(activeChar.campaign_stage)}</strong>${zoneTxt}`;
      $("cfName").value = activeChar.name;
      $("cfClass").value = activeChar.class_name;
      $("cfArchetype").value = activeChar.archetype;
      $("cfLevel").value = activeChar.level;
      $("cfStage").value = activeChar.campaign_stage;
    }
    if (logPath !== undefined) {
      $("logStatus").textContent = logPath ? "Client.txt: LIVE" : "Client.txt: ручной режим";
    }
    refreshDollView();
  }

  async function loadCharacters() {
    const res = await fetch(`/api/characters?weapon_set=${weaponSet}`);
    const data = await res.json();
    activeChar = data.active;
    buildHealth = data.build_health;
    charList = data.characters || [];
    archetypes = data.archetypes || [];
    renderCharacterBar(data.client_log_path);
    const cur = scans.find((x) => x.scan_id === selectedScanId);
    if (cur) renderDetail(cur);
  }

  function getFilteredScans() {
    const filt = $("verdictFilter").value;
    return scans.filter((s) => {
      if (filt === "ALL") return true;
      if (filt === "VALUABLE") return ["HIGH_VALUE", "KEEP_HIGH", "CRAFT_BASE", "SELF_USE", "QUICK_FLIP", "MARKET_HIGH", "MARKET_MID", "PRICECHECK"].includes(s.verdict);
      if (filt === "TRASH") return ["SALVAGE", "DISENCHANT", "VENDOR"].includes(s.verdict);
      return s.verdict === filt;
    });
  }

  function formatScansSliceMarkdown(items) {
    const heroLine = activeChar
      ? `Герой: ${activeChar.name} (${activeChar.class_name} lvl ${activeChar.level}, ${activeChar.campaign_stage})`
      : "Герой: не выбран";
    const lines = [`# Срез предметов PoE 2 (${items.length} шт.)`, heroLine, ""];
    items.forEach((s, idx) => {
      const p = s.parsed || {};
      const parts = [
        `${idx + 1}. **${s.name}**`,
        s.base_type && s.base_type !== s.name ? `(${s.base_type})` : "",
        `— ${s.rarity} ${s.item_class}, ilvl ${s.item_level || "?"}`,
        p.total_dps ? `| DPS ${Number(p.total_dps).toFixed(1)}` : "",
        p.sockets ? `| Soc ${p.sockets}` : "",
        p.quality ? `| Q${p.quality}%` : "",
        p.corrupted ? "| CORRUPTED" : "",
        p.fractured ? "| FRACTURED" : "",
      ].filter(Boolean);
      lines.push(parts.join(" "));
      const priceNote = s.est_price_ex != null ? ` | est ${Number(s.est_price_ex).toFixed(1)} Ex` : "";
      lines.push(`   - Вердикт: \`${s.verdict}\` (score ${s.score}${priceNote}) — ${s.summary || ""}`);
      const mods = (p.mods || []).map((m) => {
        const tag = [m.kind === "implicit" ? "IMP" : (m.slot ? m.slot[0].toUpperCase() : ""), m.tier ? `T${m.tier}` : "", m.kind === "fractured" ? "FRAC" : ""].filter(Boolean).join(" ");
        return tag ? `[${tag}] ${m.text}` : m.text;
      });
      if (mods.length) lines.push(`   - Моды: ${mods.join(" ; ")}`);
      if ((s.reasons || []).length) lines.push(`   - Причины: ${s.reasons.slice(0, 3).join(" | ")}`);
    });
    return lines.join("\n");
  }

  function renderScans() {
    const filtered = getFilteredScans();

    $("scansBody").innerHTML = filtered.map((s) => {
      const valCol = s.est_price_ex != null ? `${s.est_price_ex.toFixed(1)} Ex` : `${s.score}`;
      const cls = s.scan_id === selectedScanId ? "selected" : "";
      const cntBadge = (s.scan_count || 1) > 1 ? ` <span class="muted">×${s.scan_count}</span>` : "";
      const iconHtml = window.PoeIcons.itemVisual(s.item_class, s.icon_url, "", "mini-icon", "mini-icon");
      return `
        <tr class="${cls}" data-id="${s.scan_id}">
          <td>${badge(s.verdict)}</td>
          <td>
            <div class="item-cell">
              ${iconHtml}
              <div>
                <strong>${esc(s.name)}</strong>${cntBadge}
                <div class="muted" style="font-size:11px">${esc(s.base_type || s.rarity)} · ${esc(s.item_class)} ${s.item_level ? "ilvl " + s.item_level : ""}</div>
              </div>
            </div>
          </td>
          <td class="num"><strong>${esc(valCol)}</strong></td>
          <td class="muted">${esc(s.summary)}</td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="4" class="muted">Пока нет прокликаных предметов.</td></tr>`;

    document.querySelectorAll("#scansBody tr[data-id]").forEach((tr) => {
      tr.onclick = () => {
        selectedScanId = Number(tr.dataset.id);
        renderScans();
        renderDetail(scans.find((x) => x.scan_id === selectedScanId));
        refreshDollView();
      };
    });
  }

  function renderDiffHtml(comp) {
    if (!comp || !comp.target_slot) return "";
    const deltas = comp.deltas || {};
    const chips = Object.entries(deltas).map(([k, val]) => {
      const [label, unit] = DIFF_LABELS[k] || [k, ""];
      const sign = val > 0 ? "+" : "";
      const cls = val > 0 ? "diff-pos" : "diff-neg";
      return `<span class="diff-chip ${cls}">${esc(label)} ${sign}${val}${unit}</span>`;
    }).join("");
    const warns = (comp.warnings || []).map((w) => `<div class="diff-warn">! ${esc(w)}</div>`).join("");

    return `
      <div class="diff-box">
        <div class="muted" style="font-size:11.5px;">
          Stat-Diff против <strong>${esc(SLOT_LABELS[comp.target_slot] || comp.target_slot)}</strong> («${esc(comp.target_name)}»):
        </div>
        <div class="diff-chips">${chips || '<span class="muted">Статы идентичны</span>'}</div>
        ${warns}
      </div>
    `;
  }

  function renderDetail(item) {
    if (!item) return;
    const p = item.parsed || {};
    const stats = [];
    if (p.total_dps) stats.push(`DPS: ${p.total_dps} (pDPS ${p.phys_dps || 0})`);
    if (p.attacks_per_second) stats.push(`APS: ${p.attacks_per_second}`);
    if (p.spirit) stats.push(`Spirit: ${p.spirit}`);
    if (p.sockets) stats.push(`Сокеты: ${p.sockets_filled || 0}/${p.sockets}`);
    if (p.quality) stats.push(`Q: +${p.quality}%`);
    if (item.craft_flag) stats.push(`Craft: ${item.craft_flag}`);

    const compatSlots = getCompatibleSlots(item.item_class);
    let pinHtml = "";
    if (compatSlots.length && activeChar) {
      const eq = activeChar.equipped || {};
      const preferred = item.comparison?.target_slot || compatSlots.find((s) => !eq[s]) || compatSlots[0];
      const opts = compatSlots.map((s) => {
        const occ = eq[s] ? ` (${eq[s].name})` : " (свободен)";
        return `<option value="${s}" ${s === preferred ? "selected" : ""}>${esc(SLOT_LABELS[s] + occ)}</option>`;
      }).join("");
      pinHtml = `
        <div class="pin-row">
          <select id="pinSlotSelect">${opts}</select>
          <button id="btnPinSlot" class="violet">Надеть в слот</button>
        </div>
      `;
    }

    const modsHtml = (p.mods || []).map((m) => {
      const prefix = [
        m.slot !== "unknown" ? m.slot.toUpperCase() : m.kind.toUpperCase(),
        m.tier ? "T" + m.tier : "",
        m.is_hybrid_part ? "HYB" : "",
      ].filter(Boolean).join(" ");
      return `<li><span class="muted">[${esc(prefix)}]</span> ${esc(m.text)}</li>`;
    }).join("");

    $("detailPanel").innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
        <div class="item-cell">
          ${window.PoeIcons.itemVisual(item.item_class, item.icon_url, "", "slot-img", "mini-icon")}
          <h3 style="margin:0;">${esc(item.name)}</h3>
        </div>
        ${badge(item.verdict)}
      </div>
      <div class="muted" style="margin-top:4px;">
        ${esc(item.rarity)} · ${esc(item.item_class)} ${item.item_level ? "· ilvl " + item.item_level : ""} · Score: ${item.score}
      </div>
      ${stats.length ? `<div style="margin-top:6px; color:#64dfdf; font-size:12px;">${esc(stats.join(" | "))}</div>` : ""}
      ${renderDiffHtml(item.comparison)}
      ${window.PoeCraftLab.renderMiniPlan(item, async (it) => {
        switchTab("craft");
        await window.PoeCraftLab.createProjectFromScan(it);
      })}
      ${pinHtml}
      <ul class="reasons">${(item.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      <div class="muted" style="font-size:11.5px; margin-top:8px;">Моды (${(p.mods || []).length}):</div>
      <ul class="mods-list">${modsHtml || '<li class="muted">Модов нет</li>'}</ul>
    `;

    const btn = $("btnPinSlot");
    if (btn) {
      btn.onclick = async () => {
        const slot = $("pinSlotSelect").value;
        const res = await fetch(`/api/characters/${activeChar.char_id}/equip-from-scan/${item.scan_id}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ slot }),
        });
        if (res.ok) await loadCharacters();
        else alert((await res.json()).detail || "Не удалось закрепить");
      };
    }
  }

  async function loadScans() {
    const res = await fetch("/api/scans");
    const data = await res.json();
    scans = data.items || [];
    if (scans.length && !selectedScanId) {
      selectedScanId = scans[0].scan_id;
      renderDetail(scans[0]);
    }
    renderScans();
    refreshDollView();
  }

  async function loadMarket() {
    const group = $("marketGroup").value;
    const cat = $("marketCat").value;
    const q = $("marketSearch").value;
    const params = new URLSearchParams({ group, limit: "150" });
    if (cat && cat !== "ALL") params.set("category", cat);
    if (q.trim()) params.set("search", q.trim());

    const res = await fetch(`/api/market?${params}`);
    const data = await res.json();
    const meta = data.meta;

    $("syncStatus").textContent = meta.synced_at
      ? `Кэш: ${meta.exchange_cnt} exchange + ${meta.item_cnt} items (${meta.synced_at.slice(11, 16)} UTC)`
      : "Кэш пуст";

    const validCats = (meta.categories || []).filter((c) => c.item_group === group);
    const prevCat = $("marketCat").value;
    $("marketCat").innerHTML = `<option value="ALL">Все категории</option>` + validCats.map((c) =>
      `<option value="${esc(c.category)}">${esc(c.category)} (${c.cnt})</option>`
    ).join("");
    if ([...$("marketCat").options].some((o) => o.value === prevCat)) $("marketCat").value = prevCat;

    $("marketBody").innerHTML = (data.items || []).map((r) => {
      const liq = group === "exchange" ? (r.vol_div != null ? `${r.vol_div.toFixed(1)} Div` : "-") : (r.listing_count ?? "-");
      const chg = r.chg_24h_pct != null ? `${r.chg_24h_pct > 0 ? "+" : ""}${r.chg_24h_pct.toFixed(1)}%` : "-";
      const iconHtml = window.PoeIcons.itemVisual(r.category, r.icon_url, "", "mini-icon", "mini-icon");
      return `
        <tr>
          <td class="muted">${esc(r.category)}</td>
          <td><div class="item-cell">${iconHtml}<strong>${esc(r.name)}</strong> ${r.corrupted ? '<span class="muted">(corrupted)</span>' : ""}</div></td>
          <td class="num">${r.price_ex != null ? r.price_ex.toFixed(2) : "-"}</td>
          <td class="num muted">${r.price_div != null ? r.price_div.toFixed(4) : "-"}</td>
          <td class="num">${esc(liq)}</td>
          <td class="num">${esc(chg)}</td>
          <td>${badge(r.signal_tag || "NEUTRAL")}</td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="7" class="muted">Нет данных — нажми «Синхронизировать кэш Neon».</td></tr>`;
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => $("wsDot").classList.add("live");
    ws.onclose = () => { $("wsDot").classList.remove("live"); setTimeout(connectWs, 2000); };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "scan") {
        scans = scans.filter((x) => x.scan_id !== msg.payload.scan_id && x.content_hash !== msg.payload.content_hash);
        scans.unshift(msg.payload);
        selectedScanId = msg.payload.scan_id;
        renderScans();
        renderDetail(msg.payload);
        refreshDollView();
      } else if (msg.type === "clear") {
        scans = []; selectedScanId = null; renderScans(); refreshDollView();
        $("detailPanel").innerHTML = '<div class="muted">Сессия очищена.</div>';
      } else if (msg.type === "market_synced") {
        loadMarket();
      } else if (msg.type === "character_updated") {
        loadCharacters();
      } else if (msg.type === "projects_updated") {
        window.PoeCraftLab.loadAll();
      } else if (msg.type === "inventory_updated") {
        window.PoeCraftLab.onInventoryUpdated(msg.payload);
      } else if (msg.type === "craft_step_auto_logged") {
        window.PoeCraftLab.showAutoStepToast(msg.payload);
      } else if (msg.type === "craft_step_candidate") {
        window.PoeCraftLab.showStepCandidate(msg.payload);
      }
    };
  }

  function switchTab(target) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === target));
    $("tab-stash").classList.toggle("hidden", target !== "stash");
    $("tab-craft").classList.toggle("hidden", target !== "craft");
    $("tab-market").classList.toggle("hidden", target !== "market");
    if (target === "market") loadMarket();
    if (target === "craft") window.PoeCraftLab.loadAll();
  }

  document.querySelectorAll(".tab").forEach((el) => {
    el.onclick = () => switchTab(el.dataset.tab);
  });

  const savedBudget = localStorage.getItem("poe2_budget_ex");
  if (savedBudget) $("budgetInput").value = savedBudget;
  async function syncBudgetToServer() {
    const val = Math.max(1, Number($("budgetInput").value || 30));
    localStorage.setItem("poe2_budget_ex", String(val));
    await fetch("/api/crafting/budget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ budget_ex: val }),
    });
  }
  $("budgetInput").onchange = syncBudgetToServer;
  window.PoeCraftLab.setScansProvider(() => scans);
  window.PoeCraftLab.initControls();

  $("btnSet1").onclick = () => { weaponSet = 1; loadCharacters(); };
  $("btnSet2").onclick = () => { weaponSet = 2; loadCharacters(); };
  $("charSelect").onchange = async () => {
    await fetch(`/api/characters/${$("charSelect").value}/activate`, { method: "POST" });
    await loadCharacters();
  };
  $("btnEditChar").onclick = () => $("charFormBox").classList.toggle("hidden");
  $("btnSaveChar").onclick = async () => {
    const res = await fetch("/api/characters", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("cfName").value, class_name: $("cfClass").value,
        archetype: $("cfArchetype").value, level: Number($("cfLevel").value),
        campaign_stage: $("cfStage").value, activate: true,
      }),
    });
    if (res.ok) { $("charFormBox").classList.add("hidden"); await loadCharacters(); }
  };

  $("verdictFilter").onchange = renderScans;
  $("marketGroup").onchange = () => { $("marketCat").value = "ALL"; loadMarket(); };
  $("marketCat").onchange = loadMarket;
  $("marketSearch").oninput = loadMarket;
  $("btnTogglePaste").onclick = () => $("manualBox").classList.toggle("hidden");
  $("btnManualEval").onclick = async () => {
    const res = await fetch("/api/scans/evaluate", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ raw_text: $("manualInput").value }),
    });
    if (res.ok) $("manualInput").value = "";
    else alert((await res.json()).detail || "Ошибка парсинга");
  };
  $("btnToggleCalRes").onclick = () => {
    $("calResBox").classList.toggle("hidden");
    const net = buildHealth?.net || {};
    $("calFire").value = net.fire_res ?? 0;
    $("calCold").value = net.cold_res ?? 0;
    $("calLight").value = net.lightning_res ?? 0;
    $("calChaos").value = net.chaos_res ?? 0;
  };
  $("btnSaveCalRes").onclick = async () => {
    if (!activeChar) return;
    const res = await fetch(`/api/characters/${activeChar.char_id}/calibrate-res`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        fire_res: Number($("calFire").value || 0),
        cold_res: Number($("calCold").value || 0),
        lightning_res: Number($("calLight").value || 0),
        chaos_res: Number($("calChaos").value || 0),
        weapon_set: weaponSet,
      }),
    });
    if (res.ok) { $("calResBox").classList.add("hidden"); await loadCharacters(); }
  };
  $("btnResetCalRes").onclick = async () => {
    if (!activeChar) return;
    const res = await fetch(`/api/characters/${activeChar.char_id}/calibrate-res?weapon_set=${weaponSet}`, { method: "DELETE" });
    if (res.ok) await loadCharacters();
  };
  $("btnCopySlice").onclick = async () => {
    const slice = getFilteredScans().slice(0, 20);
    if (!slice.length) return alert("Список сканов пуст.");
    const md = formatScansSliceMarkdown(slice);
    try {
      await navigator.clipboard.writeText(md);
      const btn = $("btnCopySlice");
      const orig = btn.textContent;
      btn.textContent = `Скопировано (${slice.length})`;
      setTimeout(() => { btn.textContent = orig; }, 1600);
    } catch {
      prompt("Скопируй срез вручную:", md);
    }
  };
  $("btnClearScans").onclick = async () => { await fetch("/api/scans", { method: "DELETE" }); };
  $("btnReloadCfg").onclick = async () => {
    const res = await fetch("/api/reload-config", { method: "POST" });
    const info = await res.json();
    await loadCharacters();
    alert(`ops_log.yaml перечитан. Профилей: ${info.profiles_loaded}, весов: ${info.loaded_weights}`);
  };
  $("btnSyncNeon").onclick = async () => {
    $("btnSyncNeon").disabled = true; $("btnSyncNeon").textContent = "Синхронизация...";
    try {
      const res = await fetch("/api/sync-neon", { method: "POST" });
      if (!res.ok) throw new Error((await res.json()).detail || "Sync failed");
      await loadMarket();
    } catch (e) { alert(e.message); }
    finally { $("btnSyncNeon").disabled = false; $("btnSyncNeon").textContent = "Синхронизировать кэш Neon"; }
  };

  syncBudgetToServer();
  loadCharacters().then(() => loadScans());
  loadMarket();
  connectWs();
})();