#!/usr/bin/env python3
"""
Wave 3 Scale-Up Prep (`pf1_sys/prep_wave3_scale.py`):
Exports the unified 26-class canonical feature & hook registry from all 6 Wave 1
holistic class shards, then partitions ALL remaining unblocked class-feature-dependent
wondrous items from `out/item_dependency_partition.json` into 3 balanced Codex Luna shards.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Set

from pf1_sys.foundry_direct_porter import _normalize_slot_quick
from pf1_sys.ir_pilot_prep import _clean_desc
from pf1_sys.ir_schema import verify_ir_record

SHARD_DIR = Path("dataset/pf1_ir_v1/shards")
SCALE_DIR = Path("out/scale_batches")

CLASS_SHARDS = [
    "classes_martial.json",
    "classes_caster_hybrid.json",
    "classes_divine_nature.json",
    "classes_arcane_spont.json",
    "classes_martial_extra.json",
    "classes_hybrid_occult.json",
]


def build_wave3_scale_batches() -> Dict[str, Any]:
    SCALE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Load & verify ALL 26 holistic classes
    known_features: Set[str] = set()
    by_class: Dict[str, Dict[str, Any]] = {}
    class_count = 0
    for fn in CLASS_SHARDS:
        p = SHARD_DIR / fn
        if not p.exists():
            raise FileNotFoundError(f"Missing Wave 1 class shard: {p}")
        rows = json.loads(p.read_text(encoding="utf-8"))
        for c in rows:
            ok, errs, _ = verify_ir_record(c)
            if not ok:
                raise ValueError(f"Invalid ClassIR {c.get('name')}: {errs}")
            class_count += 1
            fids = [f["id"] for f in c.get("features", [])]
            known_features.update(fids)
            by_class[c["name"]] = {
                "class_id": c["id"],
                "feature_ids": fids,
                "interaction_hooks": c.get("interaction_hooks", []),
            }

    reg_obj = {
        "total_classes": class_count,
        "total_canonical_features": len(known_features),
        "known_features": sorted(known_features),
        "classes": by_class,
    }
    reg_path = SCALE_DIR / "wave1_full26_feature_registry.json"
    reg_path.write_text(json.dumps(reg_obj, indent=2), encoding="utf-8")

    # 2. Gather already-compiled items (Wave 2 pilot + Wave 3 pilot + direct items)
    already: Set[str] = set()
    for fn in (
        "foundry_direct_items.json",
        "items_dependent_luna.json",
        "items_standalone_luna.json",
        "items_standalone_scale_1.json",
        "items_standalone_scale_2.json",
    ):
        p = SHARD_DIR / fn
        if p.exists():
            for r in json.loads(p.read_text(encoding="utf-8")):
                already.add(r["name"].strip().lower())

    part = json.loads(Path("out/item_dependency_partition.json").read_text(encoding="utf-8"))
    unblocked: List[Dict[str, Any]] = []
    still_blocked: List[Dict[str, Any]] = []

    for x in part.get("deferred_class_feature", []):
        k = x["name"].strip().lower()
        if k in already:
            continue
        deps = x.get("depends_on", [])
        missing = [d for d in deps if d not in known_features]
        if missing:
            still_blocked.append({"name": x["name"], "missing": missing})
            continue
        unblocked.append({
            "name": x["name"],
            "slot": _normalize_slot_quick(x["slot"], x["name"]),
            "price_gp": x["price"],
            "source": x["source"],
            "uses_per": x.get("uses_per", ""),
            "detected_depends_on": deps,
            "foundry_prose": _clean_desc(Path(x["path"]), 950),
        })

    # Sort deterministically by class feature + name, then split into 3 balanced shards
    unblocked.sort(key=lambda r: (r["detected_depends_on"][0] if r["detected_depends_on"] else "", r["name"]))
    n = len(unblocked)
    c1 = (n + 2) // 3
    c2 = (2 * n + 2) // 3
    chunks = [unblocked[:c1], unblocked[c1:c2], unblocked[c2:]]

    for idx, ch in enumerate(chunks, start=1):
        out_p = SCALE_DIR / f"wave3_scale_dep_{idx}.json"
        out_p.write_text(
            json.dumps(
                {
                    "shard_index": idx,
                    "available_class_features": sorted(known_features),
                    "class_hooks": {k: v["interaction_hooks"] for k, v in by_class.items()},
                    "items": ch,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    summary = {
        "total_classes": class_count,
        "total_canonical_features": len(known_features),
        "newly_unblocked_items": n,
        "shard_sizes": [len(c) for c in chunks],
        "still_blocked_count": len(still_blocked),
        "still_blocked_sample": still_blocked[:10],
    }
    print("WAVE 3 SCALE PREP:", json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    build_wave3_scale_batches()
