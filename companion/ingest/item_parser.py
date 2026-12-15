from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, Field

SECTION_SEP = "--------"

RE_ITEM_CLASS = re.compile(r"^Item Class:\s*(.+)$")
RE_RARITY = re.compile(r"^Rarity:\s*(.+)$")
RE_ILVL = re.compile(r"^Item Level:\s*(\d+)$")
RE_QUALITY = re.compile(r"^Quality:\s*\+?(\d+)%")
RE_APS = re.compile(r"^Attacks per Second:\s*([\d.]+)")
RE_CRIT = re.compile(r"^Critical (?:Hit|Strike) Chance:\s*([\d.]+)%")
RE_PHYS_DMG = re.compile(r"^Physical Damage:\s*(\d+)-(\d+)")
RE_ELEM_DMG = re.compile(r"^(?:Elemental|Fire|Cold|Lightning) Damage:\s*(.+)$")
RE_CHAOS_DMG = re.compile(r"^Chaos Damage:\s*(\d+)-(\d+)")
RE_RANGE_PAIR = re.compile(r"(\d+)-(\d+)")
RE_STAT_INT = re.compile(r"^(Armour|Evasion Rating|Energy Shield|Spirit):\s*(\d+)")
RE_SOCKETS = re.compile(r"^Sockets:\s*(.+)$")
RE_ADV_HEADER = re.compile(
    r"^\{\s*(?P<kind>Prefix|Suffix|Implicit|Fractured Prefix|Fractured Suffix|Desecrated Prefix|Desecrated Suffix)\s+Modifier"
    r'(?:\s+"(?P<name>[^"]+)")?'
    r"(?:\s+\(Tier:\s*(?P<tier>\d+)\))?"
    r"(?:\s*[—-]\s*(?P<tags>[^}]+))?\s*\}$"
)


class ParsedMod(BaseModel):
    text: str
    kind: Literal["explicit", "implicit", "rune", "enchant", "fractured", "desecrated"] = "explicit"
    slot: Literal["prefix", "suffix", "unknown"] = "unknown"
    tier: int | None = None
    tags: list[str] = Field(default_factory=list)
    is_hybrid_part: bool = False


class ParsedItem(BaseModel):
    content_hash: str
    raw_text: str
    item_class: str
    rarity: str
    name: str
    base_type: str | None = None
    item_level: int | None = None
    quality: int = 0
    sockets: int = 0
    sockets_filled: int = 0
    attacks_per_second: float | None = None
    crit_chance: float | None = None
    phys_dps: float | None = None
    elem_dps: float | None = None
    total_dps: float | None = None
    armour: int | None = None
    evasion: int | None = None
    energy_shield: int | None = None
    spirit: int | None = None
    corrupted: bool = False
    fractured: bool = False
    unidentified: bool = False
    has_advanced_tiers: bool = False
    prefix_count: int | None = None
    suffix_count: int | None = None
    mods: list[ParsedMod] = Field(default_factory=list)


def is_poe2_item_text(text: str) -> bool:
    if not text or len(text) > 12000:
        return False
    head = text.lstrip()[:300]
    return "Item Class:" in head and "Rarity:" in head and SECTION_SEP in text


def _avg_range(low: str, high: str) -> float:
    return (int(low) + int(high)) / 2.0


def _split_sections(raw_text: str) -> list[list[str]]:
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    sections: list[list[str]] = []
    current: list[str] = []
    for line in normalized.split("\n"):
        stripped = line.strip()
        if stripped == SECTION_SEP:
            if current:
                sections.append(current)
                current = []
        elif stripped:
            current.append(stripped)
    if current:
        sections.append(current)
    return sections


def parse_item_text(raw_text: str) -> ParsedItem:
    cleaned = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    sections = _split_sections(cleaned)
    if not sections:
        raise ValueError("Пустой текст предмета.")

    header = sections[0]
    item_class = "Unknown"
    rarity = "Unknown"
    name_lines: list[str] = []

    for line in header:
        if m := RE_ITEM_CLASS.match(line):
            item_class = m.group(1).strip()
        elif m := RE_RARITY.match(line):
            rarity = m.group(1).strip()
        else:
            name_lines.append(line)

    if len(name_lines) >= 2:
        name = name_lines[0]
        base_type = name_lines[1]
    elif len(name_lines) == 1:
        name = name_lines[0]
        base_type = name_lines[0] if rarity in {"Normal", "Magic"} else None
    else:
        name = item_class
        base_type = None

    item_level: int | None = None
    quality = 0
    sockets = 0
    aps: float | None = None
    crit: float | None = None
    phys_avg = 0.0
    elem_avg = 0.0
    chaos_avg = 0.0
    armour: int | None = None
    evasion: int | None = None
    energy_shield: int | None = None
    spirit: int | None = None
    corrupted = False
    fractured = False
    unidentified = False

    mods: list[ParsedMod] = []
    has_advanced_tiers = False
    prefix_seen = 0
    suffix_seen = 0

    meta_prefixes = (
        "Requirements:",
        "Requires:",
        "Requires ",
        "Stack Size:",
        "Area Level:",
        "Waystone Tier:",
        "Place into ",
        "Right click ",
        "Click to ",
        "Note:",
    )

    for sec in sections[1:]:
        if sec == ["Corrupted"]:
            corrupted = True
            continue
        if sec == ["Fractured Item"]:
            fractured = True
            continue
        if sec == ["Unidentified"]:
            unidentified = True
            continue
        if sec in (["Mirrored"], ["Split"]):
            continue
        if sec[0].startswith(("Requirements:", "Requires:", "Note:", "Place into ", "Right click ")):
            continue

        pending_meta: dict[str, object] | None = None
        is_property_block = False

        for line in sec:
            if line == "Corrupted":
                corrupted = True
                continue
            if line == "Fractured Item":
                fractured = True
                continue
            if line == "Unidentified":
                unidentified = True
                continue
            if line in {"Mirrored", "Split"}:
                continue

            if m := RE_ILVL.match(line):
                item_level = int(m.group(1))
                is_property_block = True
                continue
            if m := RE_QUALITY.match(line):
                quality = int(m.group(1))
                is_property_block = True
                continue
            if m := RE_APS.match(line):
                aps = float(m.group(1))
                is_property_block = True
                continue
            if m := RE_CRIT.match(line):
                crit = float(m.group(1))
                is_property_block = True
                continue
            if m := RE_PHYS_DMG.match(line):
                phys_avg += _avg_range(m.group(1), m.group(2))
                is_property_block = True
                continue
            if m := RE_ELEM_DMG.match(line):
                for lo, hi in RE_RANGE_PAIR.findall(m.group(1)):
                    elem_avg += _avg_range(lo, hi)
                is_property_block = True
                continue
            if m := RE_CHAOS_DMG.match(line):
                chaos_avg += _avg_range(m.group(1), m.group(2))
                is_property_block = True
                continue
            if m := RE_STAT_INT.match(line):
                stat_key, val = m.group(1), int(m.group(2))
                if stat_key == "Armour":
                    armour = val
                elif stat_key == "Evasion Rating":
                    evasion = val
                elif stat_key == "Energy Shield":
                    energy_shield = val
                elif stat_key == "Spirit":
                    spirit = val
                is_property_block = True
                continue
            if m := RE_SOCKETS.match(line):
                sockets = len([tok for tok in re.split(r"[\s-]+", m.group(1).strip()) if tok])
                is_property_block = True
                continue

            if m := RE_ADV_HEADER.match(line):
                has_advanced_tiers = True
                raw_kind = m.group("kind").lower()
                slot: Literal["prefix", "suffix", "unknown"] = "unknown"
                mod_kind: Literal["explicit", "implicit", "rune", "enchant", "fractured", "desecrated"] = "explicit"
                if "prefix" in raw_kind:
                    slot = "prefix"
                    prefix_seen += 1
                elif "suffix" in raw_kind:
                    slot = "suffix"
                    suffix_seen += 1
                if "implicit" in raw_kind:
                    mod_kind = "implicit"
                elif "fractured" in raw_kind:
                    mod_kind = "fractured"
                    fractured = True
                elif "desecrated" in raw_kind:
                    mod_kind = "desecrated"

                raw_tags = m.group("tags") or ""
                tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
                tier_val = int(m.group("tier")) if m.group("tier") else None
                pending_meta = {
                    "kind": mod_kind,
                    "slot": slot,
                    "tier": tier_val,
                    "tags": tags,
                    "used_lines": 0,
                }
                continue

            if line.startswith(meta_prefixes) or line.startswith("(") and line.endswith(")"):
                continue

            if is_property_block and ":" in line:
                continue

            mod_kind = "explicit"
            slot = "unknown"
            tier_val = None
            tags = []
            is_hybrid_part = False

            if line.endswith(("(implicit)", "(rune)", "(enchant)")):
                pending_meta = None
                if line.endswith("(implicit)"):
                    mod_kind = "implicit"
                elif line.endswith("(rune)"):
                    mod_kind = "rune"
                else:
                    mod_kind = "enchant"
            elif pending_meta is not None:
                mod_kind = pending_meta["kind"]  # type: ignore[assignment]
                slot = pending_meta["slot"]  # type: ignore[assignment]
                tier_val = pending_meta["tier"]  # type: ignore[assignment]
                tags = list(pending_meta["tags"])  # type: ignore[arg-type]
                used = int(pending_meta["used_lines"])  # type: ignore[arg-type]
                is_hybrid_part = used > 0
                pending_meta["used_lines"] = used + 1
            elif line.endswith("(fractured)"):
                mod_kind = "fractured"
                fractured = True
            elif line.endswith("(desecrated)"):
                mod_kind = "desecrated"

            # Игнорируем художественный flavor-текст на униках
            if rarity == "Unique" and not any(ch.isdigit() for ch in line) and len(line) > 55 and mod_kind == "explicit":
                continue

            clean_mod_text = re.sub(r"\s*\((?:implicit|rune|enchant|fractured|desecrated)\)$", "", line).strip()
            mods.append(
                ParsedMod(
                    text=clean_mod_text,
                    kind=mod_kind,
                    slot=slot,
                    tier=tier_val,
                    tags=tags,
                    is_hybrid_part=is_hybrid_part,
                )
            )

    phys_dps = round(phys_avg * aps, 1) if aps and phys_avg > 0 else None
    elem_dps = round(elem_avg * aps, 1) if aps and elem_avg > 0 else None
    total_avg = phys_avg + elem_avg + chaos_avg
    total_dps = round(total_avg * aps, 1) if aps and total_avg > 0 else None

    rune_mods_cnt = sum(1 for m in mods if m.kind == "rune")
    sockets_filled = min(sockets, rune_mods_cnt) if sockets > 0 else 0
    content_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]

    return ParsedItem(
        content_hash=content_hash,
        raw_text=cleaned,
        item_class=item_class,
        rarity=rarity,
        name=name,
        base_type=base_type,
        item_level=item_level,
        quality=quality,
        sockets=sockets,
        sockets_filled=sockets_filled,
        attacks_per_second=aps,
        crit_chance=crit,
        phys_dps=phys_dps,
        elem_dps=elem_dps,
        total_dps=total_dps,
        armour=armour,
        evasion=evasion,
        energy_shield=energy_shield,
        spirit=spirit,
        corrupted=corrupted,
        fractured=fractured,
        unidentified=unidentified,
        has_advanced_tiers=has_advanced_tiers,
        prefix_count=prefix_seen if has_advanced_tiers else None,
        suffix_count=suffix_seen if has_advanced_tiers else None,
        mods=mods,
    )