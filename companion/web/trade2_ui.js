window.PoeTrade2 = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safeHref = (u) => (typeof u === "string" && u.startsWith("https://www.pathofexile.com/") ? u : "#");
  const cleanModText = (m) => {
    const raw = typeof m === "string" ? m : String(m?.description || m?.text || "");
    return raw.replace(/\[(?:[^|\]]+\|)?([^\]]+)\]/g, "$1").trim();
  };

  // Кэш последнего API-пробива по ключу предмета/проекта, чтобы таблица не пропадала при перерисовке Craft Lab
  const stateByTarget = new Map();

  function getTargetState(key) {
    if (!stateByTarget.has(key)) {
      stateByTarget.set(key, {
        statusOption: "securable",
        presetKey: null,
        bundle: null,
        result: null,
        loading: false,
        syncingStats: false,
      });
    }
    return stateByTarget.get(key);
  }

  async function loadPresets(opts, st) {
    const endpoint = opts.projectId
      ? `/api/crafting/trade2/presets/project/${opts.projectId}`
      : `/api/crafting/trade2/presets/scan/${opts.scanId}`;
    const res = await fetch(`${endpoint}?status_option=${encodeURIComponent(st.statusOption)}`);
    if (!res.ok) throw new Error("Не удалось собрать зацепы trade2");
    st.bundle = await res.json();
    const keys = Object.keys(st.bundle.presets || {});
    if (!st.presetKey || !keys.includes(st.presetKey)) {
      st.presetKey = st.bundle.recommended_preset || keys[0] || "core_85";
    }
  }

  async function runPricecheck(opts, st, forceRefresh = false) {
    st.loading = true;
    render(opts, st);
    try {
      const res = await fetch("/api/crafting/trade2/pricecheck", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scan_id: opts.projectId ? null : opts.scanId,
          project_id: opts.projectId || null,
          preset_key: st.presetKey || "core_85",
          status_option: st.statusOption,
          allow_relax: true,
          force_refresh: forceRefresh,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        st.result = { error: err.detail || `Ошибка HTTP ${res.status}` };
      } else {
        st.result = await res.json();
        if (st.result.presets) st.bundle = { ...(st.bundle || {}), presets: st.result.presets };
      }
    } catch (e) {
      st.result = { error: `Сетевая ошибка: ${e.message}` };
    } finally {
      st.loading = false;
      render(opts, st);
    }
  }

  async function syncStats(opts, st) {
    st.syncingStats = true;
    render(opts, st);
    try {
      const res = await fetch("/api/crafting/trade2/sync-stats", { method: "POST" });
      if (res.ok) {
        await loadPresets(opts, st);
      }
    } finally {
      st.syncingStats = false;
      render(opts, st);
    }
  }

  function buildLiquidityBadge(s) {
    if (!s?.liquidity_tag || s.median_age_hours == null) return "";
    const hrs = Number(s.median_age_hours);
    if (s.liquidity_tag === "LIVE") {
      return `<span class="badge b-KEEP" title="Медианный возраст лотов: ${hrs} ч — лоты реально разбирают">ЖИВОЙ (${hrs}ч)</span>`;
    }
    if (s.liquidity_tag === "ACTIVE") {
      return `<span class="badge b-CRAFT_BASE" title="Медианный возраст: ${hrs} ч">СВЕЖИЙ (${hrs}ч)</span>`;
    }
    if (s.liquidity_tag === "SLOW") {
      return `<span class="badge b-PRICECHECK" title="Медианный возраст: ${hrs} ч — продажи идут медленно">ВЯЛЫЙ (${Math.round(hrs)}ч)</span>`;
    }
    if (s.liquidity_tag === "STALE") {
      return `<span class="badge b-REPLACE" title="Медианный возраст: ${hrs} ч — лоты лежат днями">ПОЛКА (${Math.max(1, Math.round(hrs / 24))}д)</span>`;
    }
    return "";
  }

  function renderResultHtml(opts, st) {
    const r = st.result;
    if (!r) return "";

    if (r.error) {
      return `<div class="t2-err">${esc(r.error)}</div>`;
    }

    const s = r.summary;
    const flags = [];
    if (r.auto_relaxed) flags.push(`<span class="badge b-PRICECHECK">Авто-ослаблено → Широкий</span>`);
    if (r.from_cache) flags.push(`<span class="badge b-NEUTRAL">Кэш 5м</span>`);
    if (r.total > 50) flags.push(`<span class="badge b-NEUTRAL" title="Показаны 10 самых дешёвых лотов — это нижняя граница рынка">Нижний пол (10/${r.total})</span>`);
    const liqBadge = buildLiquidityBadge(s);
    if (liqBadge) flags.push(liqBadge);
    if (s?.floor_clamped) flags.push(`<span class="badge b-PRICECHECK">Пол 1 Ex</span>`);
    else if (s?.corrupted_discount_applied) flags.push(`<span class="badge b-CORRUPTED_FINAL">-${s.corrupted_discount_pct || 15}% Corrupted</span>`);

    const stalePresetNote = r.active_preset && st.presetKey && r.active_preset !== st.presetKey && !r.auto_relaxed
      ? `<div class="muted" style="font-size:10.5px; margin-bottom:4px;">Ниже показан пробив для «${esc(st.bundle?.presets?.[r.active_preset]?.title || r.active_preset)}» — нажми «Пробить медиану (API)» для выбранного фильтра.</div>`
      : "";

    if (!s || r.total === 0) {
      return `
        <div class="t2-summary">
          ${stalePresetNote}
          <div><strong>0 лотов</strong> по текущему фильтру (${esc(r.status_option)}). ${flags.join(" ")}</div>
          <div class="muted" style="font-size:11px; margin-top:3px;">Переключи на «Широкий (Count)» или смени статус на Online / Buyout.</div>
        </div>
      `;
    }

    const applyBtns = typeof opts.onApplyTargetPrice === "function"
      ? `
        <div class="controls" style="gap:5px; margin-top:6px;">
          <button class="primary t2-apply-btn" data-price="${s.recommended_ex}" style="padding:3px 8px; font-size:11px;">→ В Цель: ${s.recommended_ex} Ex</button>
          <button class="t2-apply-btn" data-price="${s.fast_sell_ex}" style="padding:3px 8px; font-size:11px;">Быстрая продажа (p25): ${s.fast_sell_ex} Ex</button>
          <a href="${safeHref(r.direct_url)}" target="_blank" rel="noopener noreferrer" style="margin-left:auto; font-size:11px;">Открыть выдачу (${r.total}) ↗</a>
        </div>
      `
      : `
        <div style="margin-top:4px; font-size:11px;">
          <a href="${safeHref(r.direct_url)}" target="_blank" rel="noopener noreferrer">Открыть эту выдачу на trade2 (${r.total} лотов) ↗</a>
        </div>
      `;

    const rows = (r.listings || []).slice(0, opts.compact ? 4 : 6).map((item) => {
      const priceTxt = item.price_ex != null ? `<strong>${item.price_ex} Ex</strong>` : `${esc(item.amount)} ${esc(item.currency)}`;
      const nativeTxt = item.currency && item.currency !== "exalted" ? ` <span class="muted">(${esc(item.amount)} ${esc(item.currency)})</span>` : "";
      const modsTxt = (item.mods || [])
        .map(cleanModText)
        .filter(Boolean)
        .slice(0, 2)
        .join(" · ");
      return `
        <tr>
          <td style="white-space:nowrap;">${priceTxt}${nativeTxt}</td>
          <td>${esc(item.name)}${item.ilvl ? ` <span class="muted">i${item.ilvl}</span>` : ""}${item.corrupted ? ` <span style="color:#f87171;">[C]</span>` : ""}</td>
          <td class="muted" style="font-size:10.5px;">${esc(modsTxt || "—")}</td>
        </tr>
      `;
    }).join("");

    return `
      <div class="t2-summary">
        ${stalePresetNote}
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;">
          <div>
            Ориентир: <strong style="color:#facc15; font-size:13px;">${s.recommended_ex} Ex</strong>
            <span class="muted" style="font-size:11px;"> · медиана ${s.median_ex} · p25 ${s.p25_ex} · мин ${s.min_ex} (выборка ${s.sample_size}/${r.total})</span>
          </div>
          <div class="controls" style="gap:4px;">${flags.join("")}</div>
        </div>
        ${applyBtns}
      </div>
      ${rows ? `
        <table class="t2-table">
          <thead><tr><th>Цена</th><th>Конкурент</th><th>Моды</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      ` : ""}
    `;
  }

  function render(opts, st) {
    const el = document.getElementById(opts.containerId);
    if (!el) return;
    if (!st.bundle) {
      el.innerHTML = `<div class="muted" style="font-size:11.5px;">Готовлю зацепы trade2...</div>`;
      return;
    }

    const presets = st.bundle.presets || {};
    const orderedKeys = ["core_85", "broad_count", "as_base"].filter((k) => presets[k]);
    const activePreset = presets[st.presetKey] || presets[orderedKeys[0]];
    const chipsHtml = (activePreset?.chips || []).map((c) => `<span class="t2-chip">${esc(c)}</span>`).join("");

    const presetControls = orderedKeys.map((k) => {
      const pr = presets[k];
      const isAct = k === st.presetKey;
      return `
        <div class="t2-preset-pill ${isAct ? "active" : ""}">
          <button class="t2-pick-preset" data-key="${esc(k)}" title="${esc(pr.description)}">${esc(pr.title)}</button>
          <a class="t2-open-ext" href="${safeHref(pr.url)}" target="_blank" rel="noopener noreferrer" title="Открыть готовый поиск на pathofexile.com/trade2 в браузере (0 запросов к API)">↗</a>
        </div>
      `;
    }).join("");

    el.innerHTML = `
      <div class="t2-head">
        <div>
          <strong>Конкуренты (trade2)</strong>
          <span class="muted" style="font-size:10.5px;">· ${esc(st.bundle.league || "")}</span>
        </div>
        <div class="controls" style="gap:5px;">
          <select class="t2-status-sel" style="padding:2px 6px; font-size:11px;">
            <option value="securable" ${st.statusOption === "securable" ? "selected" : ""}>Instant Buyout</option>
            <option value="available" ${st.statusOption === "available" ? "selected" : ""}>Buyout + Online</option>
            <option value="online" ${st.statusOption === "online" ? "selected" : ""}>Online</option>
          </select>
          <button class="primary t2-run-btn" style="padding:3px 8px; font-size:11px;" ${st.loading ? "disabled" : ""}>
            ${st.loading ? "Пробиваю..." : "Пробить медиану (API)"}
          </button>
          <button class="t2-sync-btn" style="padding:3px 6px; font-size:10.5px;" title="Обновить словарь stat ID с GGG (кэш 48ч)" ${st.syncingStats ? "disabled" : ""}>
            ${st.syncingStats ? "..." : "ID↻"}
          </button>
        </div>
      </div>

      <div class="t2-presets">${presetControls}</div>
      ${chipsHtml ? `<div class="t2-chips">${chipsHtml}</div>` : ""}
      ${renderResultHtml(opts, st)}
    `;

    el.querySelector(".t2-status-sel").onchange = async (e) => {
      st.statusOption = e.target.value;
      st.result = null;
      await loadPresets(opts, st);
      render(opts, st);
    };

    el.querySelector(".t2-run-btn").onclick = () => runPricecheck(opts, st, false);
    el.querySelector(".t2-sync-btn").onclick = () => syncStats(opts, st);

    el.querySelectorAll(".t2-pick-preset").forEach((btn) => {
      btn.onclick = () => {
        st.presetKey = btn.dataset.key;
        render(opts, st);
      };
    });

    el.querySelectorAll(".t2-apply-btn").forEach((btn) => {
      btn.onclick = () => {
        const val = Number(btn.dataset.price);
        if (val > 0 && typeof opts.onApplyTargetPrice === "function") {
          opts.onApplyTargetPrice(val);
        }
      };
    });
  }

  async function mount(opts) {
    if (!opts?.containerId || (!opts.scanId && !opts.projectId)) return;
    const key = opts.projectId ? `p:${opts.projectId}` : `s:${opts.scanId}`;
    const st = getTargetState(key);
    render(opts, st);
    try {
      await loadPresets(opts, st);
      render(opts, st);
    } catch (e) {
      const el = document.getElementById(opts.containerId);
      if (el) el.innerHTML = `<div class="muted" style="font-size:11px;">trade2: ${esc(e.message)}</div>`;
    }
  }

  return { mount };
})();