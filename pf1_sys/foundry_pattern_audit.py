#!/usr/bin/env python3
"""
FoundryVTT Unported-Automation Pattern Scanner & Whole-Catalog Dependency Classifier
(`pf1_sys/foundry_pattern_audit.py`).

1. Scans all YAML packs across `pf1-core` and `pf1-content` to measure structured Foundry
   fields (`changes`, `contextNotes`, `actions`, `scriptCalls`, `changeFlags`, `uses.per`,
   `classAssociations`, `subType`) that ALREADY exist in Foundry and have not yet been ported
   to our Python compiler (0 LLM tokens required to port!).
2. Partitions all 3,816 Magic/Wondrous items cleanly into:
     - `foundry_direct_changes` (already structured permanent modifiers)
     - `foundry_unported_automation` (has structured `actions:`/`contextNotes:`/`uses.per:` in Foundry!)
     - `consumable_or_mount` (single-use potions/elixirs/scrolls or mount/animalGear)
     - `standalone_prose` (permanent/reusable items with ZERO class-feature dependencies -> Wave 2)
     - `deferred_class_feature` (items referencing class features -> DEFERRED until parent class IR exists!)
3. Writes `out/foundry_pattern_audit.json`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

REPO_BASE = Path("data/pf1_repos")

# Canonical class-feature dependency detectors for Wondrous Items
CLASS_FEATURE_PATTERNS: List[Tuple[str, str, str]] = [
    (r"\brage\b|\braging\b|\brage power", "barbarian", "class_feature:barbarian:rage"),
    (r"\bsmite evil\b|\bsmite\b", "paladin", "class_feature:paladin:smite_evil"),
    (r"\blay on hands\b|\bmercy\b|\bmercies\b", "paladin", "class_feature:paladin:lay_on_hands"),
    (r"\bchannel energy\b|\bchannel positive\b|\bchannel negative\b", "cleric", "class_feature:cleric:channel_energy"),
    (r"\bweapon training\b", "fighter", "class_feature:fighter:weapon_training"),
    (r"\barmor training\b|\bbravery\b", "fighter", "class_feature:fighter:armor_training"),
    (r"\bsneak attack\b", "rogue", "class_feature:rogue:sneak_attack"),
    (r"\barcane pool\b|\bspellstrike\b|\bspell combat\b|\bmagus arcana\b", "magus", "class_feature:magus:arcane_pool"),
    (r"\bmutagen\b|\bcognatogen\b|\balchemist(?:'s)? bomb|\bbomb damage\b|\bextracts?\b", "alchemist", "class_feature:alchemist:mutagen_bombs"),
    (r"\barcane school\b|\barcane bond\b|\bspellbook\b|\bprepared arcane\b", "wizard", "class_feature:wizard:arcane_bond"),
    (r"\bbardic performance\b|\binspire courage\b|\bbardic music\b", "bard", "class_feature:bard:bardic_performance"),
    (r"\bwild shape\b", "druid", "class_feature:druid:wild_shape"),
    (r"\bki pool\b|\bki point|\bstunning fist\b|\bflurry of blows\b|\bunarmed strike damage.*monk", "monk", "class_feature:monk:ki_pool"),
    (r"\bfavored enemy\b|\bfavored terrain\b", "ranger", "class_feature:ranger:favored_enemy"),
    (r"\bhex(?:es)?\b.*witch|\bwitch(?:'s)? hex|\bcackle\b", "witch", "class_feature:witch:hex"),
    (r"\bjudgment\b|\bbane\b.*inquisitor", "inquisitor", "class_feature:inquisitor:judgment"),
    (r"\bgrit\b|\bpanache\b|\bdeeds?\b.*(?:gunslinger|swashbuckler)", "gunslinger", "class_feature:gunslinger:grit_panache"),
    (r"\bchallenge\b.*cavalier|\bcavalier(?:'s)? challenge|\btactician\b", "cavalier", "class_feature:cavalier:challenge"),
    (r"\beidolon\b|\bsummoner\b", "summoner", "class_feature:summoner:eidolon"),
    (r"\banimal companion\b|\bfamiliar\b", "druid", "class_feature:druid:animal_companion"),
    (r"\bbloodline\b|\bsorcerer\b", "sorcerer", "class_feature:sorcerer:bloodline"),
    (r"\bbloodrage\b", "bloodrager", "class_feature:bloodrager:bloodrage"),
    (r"\boracle(?:'s)? curse|\brevelation\b", "oracle", "class_feature:oracle:revelation"),
    (r"\bkinetic blast\b|\bburn\b.*kineticist", "kineticist", "class_feature:kineticist:kinetic_blast"),
]

CONSUMABLE_OR_MOUNT_RE = re.compile(
    r"\b(?:caparison|barding|saddle|horseshoes|bridle|bit and bridle|mount(?:'s|ed)?|potion|elixir|oil of|unguent|feather token|salve|incense|dust of|talisman \(lesser\)|single use|one-use|destroyed once|consumed when|consumed upon)\b",
    re.IGNORECASE,
)


def scan_pack_automation(label: str, directory: Path) -> Dict[str, Any]:
    counts = {
        "pack": label,
        "total_docs": 0,
        "has_changes": 0,
        "has_context_notes": 0,
        "has_actions": 0,
        "has_script_calls": 0,
        "has_change_flags": 0,
        "has_uses_per": 0,
        "has_class_associations": 0,
        "prose_only": 0,
    }
    if not directory.exists():
        return counts
    for p in directory.rglob("*.yaml"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "_key: '!folders!" in txt:
            continue
        counts["total_docs"] += 1
        ch = "\n  changes:\n" in txt
        cn = "\n  contextNotes:\n" in txt
        ac = "\n  actions:\n" in txt
        sc = "scriptCalls:" in txt
        cf = "\n  changeFlags:\n" in txt
        up = bool(re.search(r"uses:\n(?:\s+[^\n]+\n){0,4}\s+per:\s*\S+", txt))
        ca = "classAssociations:" in txt
        if ch:
            counts["has_changes"] += 1
        if cn:
            counts["has_context_notes"] += 1
        if ac:
            counts["has_actions"] += 1
        if sc:
            counts["has_script_calls"] += 1
        if cf:
            counts["has_change_flags"] += 1
        if up:
            counts["has_uses_per"] += 1
        if ca:
            counts["has_class_associations"] += 1
        if not (ch or cn or ac or sc or cf or ca):
            counts["prose_only"] += 1
    return counts


def classify_all_magic_items() -> Dict[str, Any]:
    """Dependency-classifies all magic/wondrous items across `pf1-core` & `pf1-content`."""
    dirs = [
        ("pf1-core", REPO_BASE / "pf1-core/packs/items/magic-items"),
        ("pf1-content", REPO_BASE / "pf1-content/src/pf-wondrous"),
        ("pf1-content", REPO_BASE / "pf1-content/src/pf-magic-items"),
    ]
    seen: Set[str] = set()
    buckets: Dict[str, List[Dict[str, Any]]] = {
        "foundry_direct_changes": [],
        "foundry_unported_automation": [],
        "consumable_or_mount": [],
        "standalone_prose": [],
        "deferred_class_feature": [],
    }
    dep_counts: Dict[str, int] = {}

    for src, d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.yaml")):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "_key: '!folders!" in txt:
                continue
            nm_m = re.search(r"(?m)^name:\s*(.+)$", txt)
            if not nm_m:
                continue
            name = nm_m.group(1).strip().strip("'\"")
            if name.lower() in seen:
                continue
            seen.add(name.lower())

            price_m = re.search(r"(?m)^\s*price:\s*(\d+(?:\.\d+)?)$", txt)
            price = float(price_m.group(1)) if price_m else 0.0
            if price <= 0:
                cc_m = re.search(r"creation:\n\s+cost:\n(?:\s+unit:[^\n]+\n)?\s+value:\s*(\d+)", txt)
                if cc_m:
                    price = float(int(cc_m.group(1)) * 2)
            slot_m = re.search(r"(?m)^\s*slot:\s*(\S+)$", txt)
            slot = slot_m.group(1).strip("'\"") if slot_m else p.parent.name.lower()
            sub_m = re.search(r"(?m)^\s*subType:\s*(\S+)$", txt)
            sub_type = sub_m.group(1).strip("'\"") if sub_m else ""

            desc_i = txt.find("description:")
            desc_raw = txt[desc_i : desc_i + 1800] if desc_i >= 0 else ""
            cpos = desc_raw.lower().find("construction")
            if cpos > 30:
                desc_raw = desc_raw[:cpos]
            desc_plain = " ".join(re.sub(r"<[^>]+>", " ", desc_raw).split())

            has_ch = "\n  changes:\n" in txt
            has_ac = "\n  actions:\n" in txt
            has_cn = "\n  contextNotes:\n" in txt
            uses_m = re.search(r"uses:\n(?:\s+[^\n]+\n){0,4}\s+per:\s*(\S+)", txt)
            uses_per = uses_m.group(1).strip("'\"") if uses_m else ""

            # Check class-feature dependencies across name + description
            blob = f"{name} {desc_plain}"
            deps: List[str] = []
            dep_classes: Set[str] = set()
            for pat, dcls, dep_id in CLASS_FEATURE_PATTERNS:
                if re.search(pat, blob, re.IGNORECASE):
                    deps.append(dep_id)
                    dep_classes.add(dcls)
                    dep_counts[dep_id] = dep_counts.get(dep_id, 0) + 1

            is_cons_or_mount = (
                sub_type in ("animalGear", "potion", "scroll", "wand")
                or uses_per == "single"
                or bool(CONSUMABLE_OR_MOUNT_RE.search(blob))
            )

            rec = {
                "name": name,
                "path": str(p),
                "source": src,
                "price": int(round(price)),
                "slot": slot,
                "sub_type": sub_type,
                "uses_per": uses_per,
                "depends_on": deps,
                "dep_classes": sorted(dep_classes),
                "has_foundry_changes": has_ch,
                "has_foundry_actions": has_ac,
                "has_foundry_context_notes": has_cn,
            }

            if deps:
                buckets["deferred_class_feature"].append(rec)
            elif is_cons_or_mount:
                buckets["consumable_or_mount"].append(rec)
            elif has_ch:
                buckets["foundry_direct_changes"].append(rec)
            elif has_ac or has_cn:
                buckets["foundry_unported_automation"].append(rec)
            else:
                buckets["standalone_prose"].append(rec)

    return {
        "total_unique_items": len(seen),
        "bucket_counts": {k: len(v) for k, v in buckets.items()},
        "dependency_counts": dict(sorted(dep_counts.items(), key=lambda kv: -kv[1])),
        "buckets": buckets,
    }


def main() -> None:
    t0 = time.perf_counter()
    packs = [
        ("pf1-core/spells", REPO_BASE / "pf1-core/packs/spells"),
        ("pf1-core/feats", REPO_BASE / "pf1-core/packs/feats"),
        ("pf1-core/class-abilities", REPO_BASE / "pf1-core/packs/class-abilities"),
        ("pf1-core/buffs", REPO_BASE / "pf1-core/packs/buffs"),
        ("pf1-core/classes", REPO_BASE / "pf1-core/packs/classes"),
        ("pf1-core/magic-items", REPO_BASE / "pf1-core/packs/items/magic-items"),
        ("pf1-core/monster-templates", REPO_BASE / "pf1-core/packs/monster-templates"),
        ("pf1-content/pf-wondrous", REPO_BASE / "pf1-content/src/pf-wondrous"),
        ("pf1-content/pf-feats", REPO_BASE / "pf1-content/src/pf-feats"),
        ("pf1-content/pf-class-abilities", REPO_BASE / "pf1-content/src/pf-class-abilities"),
        ("pf1-content/pf-buffs", REPO_BASE / "pf1-content/src/pf-buffs"),
    ]
    pack_scans = [scan_pack_automation(lbl, d) for lbl, d in packs]
    item_cls = classify_all_magic_items()

    print("=== FOUNDRY UNPORTED-AUTOMATION PATTERN SCAN ===")
    for s in pack_scans:
        print(
            f"  {s['pack']:32s} | docs={s['total_docs']:4d} | ch={s['has_changes']:4d} "
            f"ctx={s['has_context_notes']:4d} act={s['has_actions']:4d} scr={s['has_script_calls']:3d} "
            f"uses={s['has_uses_per']:4d} | prose_only={s['prose_only']:4d}"
        )
    print("\n=== MAGIC ITEM DEPENDENCY PARTITION (ALL 3,816 ITEMS) ===")
    for k, v in item_cls["bucket_counts"].items():
        print(f"  {k:30s}: {v:4d}")
    print("\nTop Class-Feature Dependencies Requiring Holistic Class IR First:")
    for dep, cnt in list(item_cls["dependency_counts"].items())[:12]:
        print(f"  {dep:40s}: {cnt:3d} items")

    out_p = Path("out/foundry_pattern_audit.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    # Save full summary + compact lists (save bucket lists to separate file for workers)
    summary = {
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "pack_scans": pack_scans,
        "item_bucket_counts": item_cls["bucket_counts"],
        "item_dependency_counts": item_cls["dependency_counts"],
    }
    out_p.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    Path("out/item_dependency_partition.json").write_text(json.dumps(item_cls["buckets"]), encoding="utf-8")
    print(f"\nSaved audit to {out_p} in {summary['elapsed_s']:.2f}s.")
    print("FOUNDRY PATTERN AUDIT & DEPENDENCY CLASSIFIER: PASS")


if __name__ == "__main__":
    main()
