window.PoeIcons = (() => {
  const PATHS = {
    dagger: '<path d="M18 3l3 3-9.5 9.5 1.5 1.5-2 2-2.5-2.5L5 20l-1-1 3.5-3.5L5 13l2-2 1.5 1.5L18 3z"/>',
    sword: '<path d="M19 3l2 2-11 11 2 2-1.5 1.5-2.5-2.5L5 20l-1-1 3-3-2.5-2.5L6 12l2 2L19 3z"/>',
    bow: '<path d="M5 19C5 11 11 5 19 5M5 19l14-14M15 5h4v4"/>',
    wand: '<path d="M4 20L16 8M15 4v3M19 8h-3M18 5l-1 1M11 6l1 1"/>',
    shield: '<path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6l7-3z"/>',
    helmet: '<path d="M6 14v-2a6 6 0 1112 0v2l2 3h-5l-1-2h-4l-1 2H4l2-3z"/>',
    body: '<path d="M8 4l4 2 4-2 3 3-2 4v9H7v-9L5 7l3-3z"/>',
    gloves: '<path d="M7 12V6a1 1 0 112 0v4h1V5a1 1 0 112 0v5h1V6a1 1 0 112 0v5h1V8a1 1 0 112 0v7a5 5 0 01-5 5h-2a4 4 0 01-4-4v-4z"/>',
    boots: '<path d="M7 4h5v8l5 2v4H6V4h1z"/>',
    amulet: '<circle cx="12" cy="14" r="4"/><path d="M8 4l4 6 4-6"/>',
    ring: '<circle cx="12" cy="13" r="6"/><path d="M10 6l2-2 2 2"/>',
    belt: '<rect x="3" y="9" width="18" height="6" rx="2"/><rect x="10" y="8" width="4" height="8" rx="1"/>',
    flask: '<path d="M10 3h4v3l4 6a5 5 0 01-4 8h-4a5 5 0 01-4-8l4-6V3z"/>',
    charm: '<path d="M12 3l6 4v7l-6 7-6-7V7l6-4z"/>',
    orb: '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.5"/>',
  };

  function resolveKey(itemClass, slotHint) {
    const c = String(itemClass || "").toLowerCase();
    const s = String(slotHint || "").toLowerCase();
    if (c.includes("dagger") || c.includes("claw")) return "dagger";
    if (c.includes("bow") || c.includes("quiver")) return "bow";
    if (c.includes("wand") || c.includes("sceptre") || c.includes("stave")) return "wand";
    if (c.includes("sword") || c.includes("axe") || c.includes("mace") || c.includes("spear") || c.includes("flail")) return "sword";
    if (c.includes("shield") || c.includes("buckler") || c.includes("foci")) return "shield";
    if (c.includes("helmet") || s === "helmet") return "helmet";
    if (c.includes("body") || s === "body_armour") return "body";
    if (c.includes("glove") || s === "gloves") return "gloves";
    if (c.includes("boot") || s === "boots") return "boots";
    if (c.includes("amulet") || s === "amulet") return "amulet";
    if (c.includes("ring") || s.startsWith("ring")) return "ring";
    if (c.includes("belt") || s === "belt") return "belt";
    if (c.includes("flask") || s.includes("flask")) return "flask";
    if (c.includes("charm") || s.startsWith("charm")) return "charm";
    if (s.startsWith("weapon")) return "dagger";
    return "orb";
  }

  function svg(itemClass, slotHint, cls = "slot-svg") {
    const key = resolveKey(itemClass, slotHint);
    return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${PATHS[key]}</svg>`;
  }

  function itemVisual(itemClass, iconUrl, slotHint, imgCls = "slot-img", svgCls = "slot-svg") {
    if (iconUrl) {
      return `<img class="${imgCls}" src="${iconUrl}" alt="" loading="lazy" />`;
    }
    return svg(itemClass, slotHint, svgCls);
  }

  return { svg, itemVisual };
})();