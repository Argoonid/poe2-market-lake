window.PoeDoll = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const SLOT_TITLES = {
    weapon_1: "W1", weapon_2: "W2", weapon_3: "S1", weapon_4: "S2",
    helmet: "Шлем", body_armour: "Броня", gloves: "Перчатки", boots: "Ботинки",
    amulet: "Амулет", ring_1: "Кольцо 1", ring_2: "Кольцо 2", belt: "Пояс",
    life_flask: "HP Фласка", mana_flask: "MP Фласка",
    charm_1: "Чарм 1", charm_2: "Чарм 2", charm_3: "Чарм 3",
  };

  function renderSockets(entry) {
    const total = Number(entry?.sockets || 0);
    if (total <= 0) return "";
    const filled = Number(entry?.sockets_filled || 0);
    let dots = "";
    for (let i = 0; i < total; i++) {
      dots += `<span class="sock ${i < filled ? "filled" : "empty"}" title="${i < filled ? "Руна вставлена" : "Пустой сокет!"}"></span>`;
    }
    return `<div class="sockets-row">${dots}</div>`;
  }

  function renderSlot(slot, extraCls, equipped, staleSet, targetSlot) {
    const entry = equipped[slot];
    const isTarget = slot === targetSlot ? "slot-target" : "";
    const isStale = staleSet.has(slot) ? "slot-stale" : "";

    if (!entry) {
      return `
        <div class="slot ${extraCls} ${isTarget}" data-slot="${slot}" title="${esc(SLOT_TITLES[slot])} (пусто)">
          ${window.PoeIcons.svg("", slot, "slot-svg")}
          <span class="slot-label">${esc(SLOT_TITLES[slot])}</span>
        </div>
      `;
    }

    const metric = entry.total_dps
      ? `${entry.total_dps} DPS`
      : (entry.build_score ? `sc ${entry.build_score}` : (entry.item_level ? `ilvl ${entry.item_level}` : ""));

    const tip = [
      `${SLOT_TITLES[slot]}: ${entry.name}`,
      `${entry.rarity || ""} ${entry.item_class || ""} ${entry.item_level ? "ilvl " + entry.item_level : ""}`,
      entry.sockets ? `Сокеты: ${entry.sockets_filled || 0}/${entry.sockets}` : "",
    ].filter(Boolean).join("\n");

    return `
      <div class="slot ${extraCls} r-${esc(entry.rarity || "Normal")} ${isTarget} ${isStale}" data-slot="${slot}" title="${esc(tip)}">
        ${renderSockets(entry)}
        <button class="slot-unpin" data-unpin="${slot}" title="Снять слот">×</button>
        ${window.PoeIcons.itemVisual(entry.item_class, entry.icon_url, slot, "slot-img", "slot-svg")}
        <div class="slot-name">${esc(entry.name)}</div>
        ${metric ? `<div class="slot-metric">${esc(metric)}</div>` : ""}
      </div>
    `;
  }

  function renderHealthBar(container, health) {
    if (!health) {
      container.innerHTML = "";
      return;
    }
    const net = health.net || {};
    const raw = health.raw || {};
    const pen = health.res_penalty ?? 0;

    const resCls = (val) => (val >= 75 ? "res-ok" : val >= 40 ? "res-warn" : "res-bad");
    const chaosCls = (val) => (val >= 40 ? "res-ok" : val >= 0 ? "res-warn" : "res-bad");

    const pills = [
      `<span class="res-pill ${resCls(net.fire_res)}" title="Сырой: ${raw.fire_res}% | Штраф ${health.stage}: ${pen}%">Fire <strong>${net.fire_res}%</strong></span>`,
      `<span class="res-pill ${resCls(net.cold_res)}" title="Сырой: ${raw.cold_res}% | Штраф ${health.stage}: ${pen}%">Cold <strong>${net.cold_res}%</strong></span>`,
      `<span class="res-pill ${resCls(net.lightning_res)}" title="Сырой: ${raw.lightning_res}% | Штраф ${health.stage}: ${pen}%">Light <strong>${net.lightning_res}%</strong></span>`,
      `<span class="res-pill ${chaosCls(net.chaos_res)}">Chaos <strong>${net.chaos_res}%</strong></span>`,
      `<span class="res-pill">Spirit <strong>+${net.spirit}</strong></span>`,
      `<span class="res-pill">Life (гир) <strong>+${net.life}</strong></span>`,
      `<span class="res-pill">MS <strong>+${net.movement_speed}%</strong></span>`,
    ];

    if (health.empty_sockets > 0) {
      pills.push(`<span class="res-pill res-warn">Пустых сокетов: <strong>${health.empty_sockets}</strong></span>`);
    }
    if ((health.stale_slots || []).length > 0) {
      pills.push(`<span class="res-pill res-warn">Устарело слотов: <strong>${health.stale_slots.length}</strong></span>`);
    }

    container.innerHTML = `
      <span class="muted" style="font-size:11.5px;">Build Health (Set ${health.weapon_set}, штраф ${pen}%):</span>
      ${pills.join("")}
    `;
  }

  function renderDoll(container, character, health, weaponSet, targetSlot, onUnpin) {
    const equipped = character?.equipped || {};
    const staleSet = new Set(health?.stale_slots || []);
    const wLeft = weaponSet === 1 ? "weapon_1" : "weapon_3";
    const wRight = weaponSet === 1 ? "weapon_2" : "weapon_4";

    container.innerHTML = `
      <div class="doll-grid">
        ${renderSlot(wLeft, "s-w-left", equipped, staleSet, targetSlot)}
        ${renderSlot("helmet", "s-helm", equipped, staleSet, targetSlot)}
        ${renderSlot(wRight, "s-w-right", equipped, staleSet, targetSlot)}
        ${renderSlot("body_armour", "s-body", equipped, staleSet, targetSlot)}
        ${renderSlot("amulet", "s-amulet", equipped, staleSet, targetSlot)}
        ${renderSlot("ring_1", "s-ring1", equipped, staleSet, targetSlot)}
        ${renderSlot("ring_2", "s-ring2", equipped, staleSet, targetSlot)}
        ${renderSlot("gloves", "s-gloves", equipped, staleSet, targetSlot)}
        ${renderSlot("belt", "s-belt", equipped, staleSet, targetSlot)}
        ${renderSlot("boots", "s-boots", equipped, staleSet, targetSlot)}
        ${renderSlot("life_flask", "s-lflask", equipped, staleSet, targetSlot)}
        <div class="s-charms">
          ${renderSlot("charm_1", "", equipped, staleSet, targetSlot)}
          ${renderSlot("charm_2", "", equipped, staleSet, targetSlot)}
          ${renderSlot("charm_3", "", equipped, staleSet, targetSlot)}
        </div>
        ${renderSlot("mana_flask", "s-mflask", equipped, staleSet, targetSlot)}
      </div>
    `;

    container.querySelectorAll("[data-unpin]").forEach((btn) => {
      btn.onclick = (ev) => {
        ev.stopPropagation();
        onUnpin(btn.dataset.unpin);
      };
    });
  }

  return { renderDoll, renderHealthBar };
})();