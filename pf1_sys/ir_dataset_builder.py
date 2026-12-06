#!/usr/bin/env python3
"""
PF1e Rules-IR v1.0 Deterministic Verifier & Reusable Dataset Assembler
(`pf1_sys/ir_dataset_builder.py`).

Assembles all zero-token Foundry direct ports + verified Codex Luna / Hydrogen shards
into the standalone reusable dataset at `dataset/pf1_ir_v1/`:
  - `schema.json`
  - `classes.jsonl`
  - `items_standalone.jsonl`
  - `items_dependent.jsonl`        (ONLY items whose `depends_on` class features exist in `classes.jsonl`!)
  - `items_deferred_queue.jsonl`   (Remaining class-dependent items waiting on future holistic classes)
  - `feats.jsonl`
  - `spells.jsonl`
  - `rules_digest.json`
  - `manifest.json`
  - `README.md`
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from pf1_sys.ir_schema import slugify, verify_ir_record, write_schema_file
from pf1_sys.rules_reference import build_core_rules_digest

DATASET_DIR = Path("dataset/pf1_ir_v1")
SHARD_DIR = DATASET_DIR / "shards"


def _load_shard(name: str) -> List[Dict[str, Any]]:
    p = SHARD_DIR / name
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    return raw if isinstance(raw, list) else []


def _normalize_slot(slot: str, name: str) -> str:
    s = (slot or "").strip().lower()
    valid = {"belt", "body", "chest", "eyes", "feet", "hands", "head", "headband", "neck", "ring", "shoulders", "wrists", "slotless", "weapon", "armor", "shield"}
    if s in valid:
        return s
    if s == "rings":
        return "ring"
    nl = name.lower()
    for kw, sl in (
        ("gloves", "hands"), ("gauntlet", "hands"), ("fist", "hands"), ("boots", "feet"),
        ("cloak", "shoulders"), ("mantle", "shoulders"), ("pauldrons", "shoulders"), ("sash", "chest"),
        ("shirt", "chest"), ("vest", "chest"), ("belt", "belt"), ("cord", "belt"), ("headband", "headband"),
        ("phylactery", "headband"), ("helm", "head"), ("hat", "head"), ("mask", "head"), ("goggles", "eyes"),
        ("eyes", "eyes"), ("amulet", "neck"), ("periapt", "neck"), ("scarab", "neck"), ("torc", "neck"),
        ("ring", "ring"), ("bracers", "wrists"), ("robe", "body"), ("mail", "armor"), ("rapier", "weapon"),
    ):
        if kw in nl:
            return sl
    return "slotless"


def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def assemble_dataset() -> Dict[str, Any]:
    write_schema_file(DATASET_DIR)
    rules_digest = build_core_rules_digest()
    (DATASET_DIR / "rules_digest.json").write_text(json.dumps(rules_digest, indent=2), encoding="utf-8")

    report: Dict[str, Any] = {
        "verified": {},
        "rejected": [],
        "warnings_count": 0,
    }

    # 1. Wave 1: Holistic Classes FIRST (defines canonical `class_feature:*` registry!)
    raw_classes = _load_shard("classes_martial.json") + _load_shard("classes_caster_hybrid.json")
    verified_classes: List[Dict[str, Any]] = []
    known_features: Set[str] = set()
    known_hooks: Set[str] = set()
    seen_cls: Set[str] = set()

    for c in raw_classes:
        ok, errs, warns = verify_ir_record(c)
        report["warnings_count"] += len(warns)
        if not ok:
            report["rejected"].append({"entity": c.get("name", "?"), "type": "class", "errors": errs})
            continue
        cid = c["id"]
        if cid in seen_cls:
            continue
        seen_cls.add(cid)
        verified_classes.append(c)
        for f in c.get("features", []):
            known_features.add(f["id"])
        for h in c.get("interaction_hooks", []):
            known_hooks.add(str(h))

    # 2. Items: Foundry Direct + Luna Standalone + Luna Dependent (strict topological dependency gate!)
    raw_items = (
        _load_shard("foundry_direct_items.json")
        + _load_shard("items_standalone_luna.json")
        + _load_shard("items_dependent_luna.json")
    )
    items_standalone: List[Dict[str, Any]] = []
    items_dependent: List[Dict[str, Any]] = []
    deferred_from_shards: List[Dict[str, Any]] = []
    seen_items: Set[str] = set()

    for it in raw_items:
        key = it.get("name", "").strip().lower()
        if not key or key in seen_items:
            continue
        it["slot"] = _normalize_slot(it.get("slot", ""), it.get("name", ""))
        ok, errs, warns = verify_ir_record(it, known_class_features=known_features)
        report["warnings_count"] += len(warns)
        if not ok:
            # If the ONLY failure is an unresolved dependency on an uncompiled class, defer cleanly!
            if errs and all("unresolved dependency" in e for e in errs):
                seen_items.add(key)
                deferred_from_shards.append({
                    "name": it["name"],
                    "slot": it.get("slot", ""),
                    "price_gp": it.get("price_gp", 0),
                    "depends_on": it.get("depends_on", []),
                    "status": "deferred_awaiting_class_ir",
                    "source_origin": it.get("source_origin", "codex_luna"),
                })
                continue
            report["rejected"].append({"entity": it.get("name", "?"), "type": "item", "errors": errs})
            continue

        seen_items.add(key)
        if it["dependency_status"] == "class_feature_dependent" and it.get("depends_on"):
            items_dependent.append(it)
        else:
            items_standalone.append(it)

    # Also append all remaining uncompiled class-dependent items from partition audit into deferred queue!
    part_path = Path("out/item_dependency_partition.json")
    if part_path.exists():
        part = json.loads(part_path.read_text(encoding="utf-8"))
        for drec in part.get("deferred_class_feature", []):
            k = drec["name"].strip().lower()
            if k in seen_items:
                continue
            seen_items.add(k)
            unmet = [dep for dep in drec.get("depends_on", []) if dep not in known_features]
            deferred_from_shards.append({
                "name": drec["name"],
                "slot": drec.get("slot", ""),
                "price_gp": drec.get("price", 0),
                "depends_on": drec.get("depends_on", []),
                "unmet_dependencies": unmet,
                "status": "ready_for_wave3_compile" if not unmet else "deferred_awaiting_class_ir",
                "source_origin": "foundry_dependency_scan",
            })

    # 3. Feats & Spells
    raw_feats = _load_shard("feats_pilot_luna.json")
    verified_feats: List[Dict[str, Any]] = []
    seen_f: Set[str] = set()
    for ft in raw_feats:
        k = ft.get("name", "").strip().lower()
        if not k or k in seen_f:
            continue
        ok, errs, warns = verify_ir_record(ft, known_class_features=known_features)
        report["warnings_count"] += len(warns)
        if not ok:
            report["rejected"].append({"entity": ft.get("name", "?"), "type": "feat", "errors": errs})
            continue
        seen_f.add(k)
        verified_feats.append(ft)

    raw_spells = _load_shard("spells_pilot_luna.json")
    verified_spells: List[Dict[str, Any]] = []
    seen_sp: Set[str] = set()
    for sp in raw_spells:
        k = sp.get("name", "").strip().lower()
        if not k or k in seen_sp:
            continue
        ok, errs, warns = verify_ir_record(sp, known_class_features=known_features)
        report["warnings_count"] += len(warns)
        if not ok:
            report["rejected"].append({"entity": sp.get("name", "?"), "type": "spell", "errors": errs})
            continue
        seen_sp.add(k)
        verified_spells.append(sp)

    # Write clean reusable JSONL files!
    _write_jsonl(DATASET_DIR / "classes.jsonl", verified_classes)
    _write_jsonl(DATASET_DIR / "items_standalone.jsonl", items_standalone)
    _write_jsonl(DATASET_DIR / "items_dependent.jsonl", items_dependent)
    _write_jsonl(DATASET_DIR / "items_deferred_queue.jsonl", deferred_from_shards)
    _write_jsonl(DATASET_DIR / "feats.jsonl", verified_feats)
    _write_jsonl(DATASET_DIR / "spells.jsonl", verified_spells)

    by_origin: Dict[str, int] = {}
    for r in verified_classes + items_standalone + items_dependent + verified_feats + verified_spells:
        org = r.get("source_origin", "codex_luna" if r.get("entity_type") == "class" else "unknown")
        by_origin[org] = by_origin.get(org, 0) + 1

    manifest = {
        "dataset": "pf1e-rules-ir",
        "version": "1.0.0-pilot",
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "classes_holistic": len(verified_classes),
            "canonical_class_features": len(known_features),
            "interaction_hooks": len(known_hooks),
            "items_standalone_verified": len(items_standalone),
            "items_dependent_unblocked": len(items_dependent),
            "items_deferred_queue": len(deferred_from_shards),
            "feats_verified": len(verified_feats),
            "spells_verified": len(verified_spells),
            "total_active_ir_records": len(verified_classes) + len(items_standalone) + len(items_dependent) + len(verified_feats) + len(verified_spells),
            "rejected_records": len(report["rejected"]),
            "warnings": report["warnings_count"],
        },
        "source_origins": by_origin,
        "canonical_class_features": sorted(known_features),
        "rejected_details": report["rejected"],
    }
    (DATASET_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    readme = f"""# PF1e Rules-IR v1.0 Dataset (Pilot)

Standalone, schema-validated, dependency-ordered Pathfinder 1st Edition rules dataset.
Zero FoundryVTT runtime dependency. Every record passes `pf1_sys/ir_schema.py` algebraic verification against official Paizo PRD (`PSRD-Data`) bonus types and safe AST formulas.

## Files

- `schema.json` — Canonical JSON schema, official PF1e bonus types, targets, and activations.
- `classes.jsonl` — {len(verified_classes)} holistic class IR graphs ({len(known_features)} canonical `class_feature:*` definitions, {len(known_hooks)} interaction hooks).
- `items_standalone.jsonl` — {len(items_standalone)} verified standalone magic/wondrous items (zero-token Foundry direct ports + Codex Luna compiled prose).
- `items_dependent.jsonl` — {len(items_dependent)} verified class-feature-dependent items unblocked by compiled `classes.jsonl`.
- `items_deferred_queue.jsonl` — {len(deferred_from_shards)} explicitly deferred items awaiting parent class IR compilation.
- `feats.jsonl` — {len(verified_feats)} verified prose-compiled feats with prerequisites, triggers, and combat effects.
- `spells.jsonl` — {len(verified_spells)} verified multi-stage/utility combat spells (`Dispel Magic`, `Stoneskin`, `Dimension Door`, `Black Tentacles`, etc.).
- `manifest.json` — Build provenance, counts, and verifier audit log.
"""
    (DATASET_DIR / "README.md").write_text(readme, encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = assemble_dataset()
    print("DATASET MANIFEST:", json.dumps(m["counts"], indent=2))
    print("Source origins:", m["source_origins"])
    if m["rejected_details"]:
        print("Rejected sample:", m["rejected_details"][:5])
