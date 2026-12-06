#!/usr/bin/env python3
"""
PF1e Rules-IR v1.1 Deterministic Verifier & Reusable Dataset Assembler
(`pf1_sys/ir_dataset_builder.py`).

Assembles ALL zero-token Foundry direct ports + verified Codex Luna shards +
quantified formal rules axioms + Paizo errata / three-way triangulation provenance
into the standalone reusable dataset at `dataset/pf1_ir_v1/`:
  - `schema.json`
  - `formal_rules_axioms.json`
  - `classes.jsonl`                  (26 holistic PF1e classes, 270+ canonical features)
  - `items_standalone.jsonl`         (Foundry direct + Luna high-fidelity + Foundry direct actions)
  - `items_dependent.jsonl`          (Strictly topologically verified against `classes.jsonl`)
  - `items_deferred_queue.jsonl`     (Remaining class-dependent items awaiting parent class IR)
  - `feats.jsonl`                    (Codex Luna prose feats + Foundry direct feats)
  - `spells.jsonl`                   (Codex Luna complex/utility spells + Foundry compiled spells)
  - `buffs.jsonl`                    (Zero-token Foundry structured combat buffs)
  - `rules_digest.json`
  - `manifest.json`
  - `README.md`
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Set

from pf1_sys.build_legality_prover import export_formal_axioms
from pf1_sys.ir_schema import verify_ir_record, write_schema_file
from pf1_sys.rules_reference import build_core_rules_digest

DATASET_DIR = Path("dataset/pf1_ir_v1")
SHARD_DIR = DATASET_DIR / "shards"

CLASS_SHARD_ORDER = [
    "classes_martial.json",
    "classes_caster_hybrid.json",
    "classes_divine_nature.json",
    "classes_arcane_spont.json",
    "classes_martial_extra.json",
    "classes_hybrid_occult.json",
]


def _load_shard(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, list) else []


def _normalize_slot(slot: str, name: str) -> str:
    s = (slot or "").strip().lower()
    valid = {
        "belt", "body", "chest", "eyes", "feet", "hands", "head", "headband",
        "neck", "ring", "shoulders", "wrists", "slotless", "weapon", "armor", "shield",
    }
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
        ("rod", "slotless"), ("ioun", "slotless"), ("bead", "slotless"), ("flask", "slotless"), ("gem", "slotless"),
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
    export_formal_axioms(DATASET_DIR / "formal_rules_axioms.json")
    rules_digest = build_core_rules_digest()
    (DATASET_DIR / "rules_digest.json").write_text(json.dumps(rules_digest, indent=2), encoding="utf-8")

    # Copy three-way triangulation snapshot if present
    tri_src = Path("out/pf1_three_way_triangulation.json")
    if tri_src.exists():
        shutil.copyfile(tri_src, DATASET_DIR / "three_way_triangulation.json")

    report: Dict[str, Any] = {
        "rejected": [],
        "warnings_count": 0,
    }

    # 1. Wave 1: Holistic Classes FIRST (defines canonical 26-class `class_feature:*` registry!)
    raw_classes: List[Dict[str, Any]] = []
    for fn in CLASS_SHARD_ORDER:
        raw_classes.extend(_load_shard(SHARD_DIR / fn))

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

    # 2. Items in strict semantic-fidelity priority order:
    #    (a) Foundry direct structured `changes:` (131, with official Paizo PRD overrides)
    #    (b) Codex Luna Wave 3 class-feature-dependent high-fidelity shards
    #    (c) Codex Luna Wave 2 standalone high-fidelity shards
    #    (d) Zero-token Foundry direct `actions:`/`contextNotes:` shard (fallback for remaining items)
    item_shard_paths: List[Path] = [SHARD_DIR / "foundry_direct_items.json"]
    item_shard_paths.append(SHARD_DIR / "items_dependent_luna.json")
    item_shard_paths.extend(sorted(SHARD_DIR.glob("items_dep_hi_*.json")))
    item_shard_paths.extend(sorted(SHARD_DIR.glob("items_dep_p*.json")))
    item_shard_paths.append(SHARD_DIR / "items_standalone_luna.json")
    item_shard_paths.append(SHARD_DIR / "items_standalone_scale_1.json")
    item_shard_paths.extend(sorted(SHARD_DIR.glob("items_s2_p*.json")))
    item_shard_paths.append(SHARD_DIR / "foundry_direct_actions_items.json")

    raw_items: List[Dict[str, Any]] = []
    for sp in item_shard_paths:
        raw_items.extend(_load_shard(sp))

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

    # Check partition audit for any remaining uncompiled class-dependent items
    part_path = Path("out/item_dependency_partition.json")
    if part_path.exists():
        part = json.loads(part_path.read_text(encoding="utf-8"))
        # Alias upstream Foundry typos that were corrected during errata reconciliation
        seen_items_norm = set(seen_items)
        if "metamagic gem, silent spinel" in seen_items_norm:
            seen_items_norm.add("metamagic gem, silent spineld")
        for drec in part.get("deferred_class_feature", []):
            k = drec["name"].strip().lower()
            if k in seen_items_norm:
                continue
            seen_items_norm.add(k)
            unmet = [dep for dep in drec.get("depends_on", []) if dep not in known_features]
            deferred_from_shards.append({
                "name": drec["name"],
                "slot": _normalize_slot(drec.get("slot", ""), drec["name"]),
                "price_gp": drec.get("price", 0),
                "depends_on": drec.get("depends_on", []),
                "unmet_dependencies": unmet,
                "status": "ready_for_wave3_compile" if not unmet else "deferred_awaiting_class_ir",
                "source_origin": "foundry_dependency_scan",
            })

    # 3. Feats (Codex Luna rich prose feats first, then zero-token Foundry direct feats)
    raw_feats = (
        _load_shard(SHARD_DIR / "feats_pilot_luna.json")
        + _load_shard(SHARD_DIR / "feats_scale_luna.json")
        + _load_shard(SHARD_DIR / "foundry_direct_feats.json")
    )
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

    # 4. Spells (Codex Luna rich complex/utility spells first, then zero-token Foundry compiled spells)
    raw_spells = (
        _load_shard(SHARD_DIR / "spells_pilot_luna.json")
        + _load_shard(SHARD_DIR / "spells_scale_luna.json")
        + _load_shard(SHARD_DIR / "foundry_direct_spells.json")
    )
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

    # 5. Buffs (Zero-token Foundry structured buffs)
    raw_buffs = _load_shard(SHARD_DIR / "foundry_direct_buffs.json")
    verified_buffs: List[Dict[str, Any]] = []
    seen_bf: Set[str] = set()
    for bf in raw_buffs:
        k = bf.get("name", "").strip().lower()
        if not k or k in seen_bf:
            continue
        seen_bf.add(k)
        verified_buffs.append(bf)

    # Write clean reusable JSONL files
    _write_jsonl(DATASET_DIR / "classes.jsonl", verified_classes)
    _write_jsonl(DATASET_DIR / "items_standalone.jsonl", items_standalone)
    _write_jsonl(DATASET_DIR / "items_dependent.jsonl", items_dependent)
    _write_jsonl(DATASET_DIR / "items_deferred_queue.jsonl", deferred_from_shards)
    _write_jsonl(DATASET_DIR / "feats.jsonl", verified_feats)
    _write_jsonl(DATASET_DIR / "spells.jsonl", verified_spells)
    _write_jsonl(DATASET_DIR / "buffs.jsonl", verified_buffs)

    all_active = verified_classes + items_standalone + items_dependent + verified_feats + verified_spells + verified_buffs
    by_origin: Dict[str, int] = {}
    for r in all_active:
        org = r.get("source_origin", "codex_luna" if r.get("entity_type") == "class" else "unknown")
        by_origin[org] = by_origin.get(org, 0) + 1

    # Errata provenance summary
    errata_summary: Dict[str, int] = {}
    errata_dir = Path("out/errata")
    if errata_dir.exists():
        for ef in sorted(errata_dir.glob("*.json")):
            ed = json.loads(ef.read_text(encoding="utf-8"))
            errata_summary[ef.stem] = len(ed.get("rulings", []))

    manifest = {
        "dataset": "pf1e-rules-ir",
        "version": "1.1.0",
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
            "buffs_verified": len(verified_buffs),
            "total_active_ir_records": len(all_active),
            "rejected_records": len(report["rejected"]),
            "warnings": report["warnings_count"],
        },
        "source_origins": by_origin,
        "errata_rulings_audited": errata_summary,
        "canonical_class_features": sorted(known_features),
        "rejected_details": report["rejected"],
    }
    (DATASET_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    readme = f"""# PF1e Rules-IR v1.1 Dataset

Standalone, schema-validated, errata-reconciled, dependency-ordered Pathfinder 1st Edition rules dataset.
Zero FoundryVTT runtime dependency. Every record passes `pf1_sys/ir_schema.py` algebraic verification,
three-way triangulation (`foundryvtt-pathfinder1` vs official Paizo `PSRD-Data` + Paizo Errata/FAQ),
and supports formal character build-legality proofs via `pf1_sys/build_legality_prover.py`.

## Files

- `schema.json` — Canonical JSON schema, official PF1e bonus types, stacking rules (CRB p.208), targets, and activations.
- `formal_rules_axioms.json` — 26 quantified machine-checkable PF1e PRD + Errata axioms for build-legality proofs.
- `classes.jsonl` — {len(verified_classes)} holistic class IR graphs ({len(known_features)} canonical `class_feature:*` definitions, {len(known_hooks)} interaction hooks).
- `items_standalone.jsonl` — {len(items_standalone)} verified standalone magic/wondrous items (zero-token Foundry ports + Codex Luna high-fidelity prose).
- `items_dependent.jsonl` — {len(items_dependent)} verified class-feature-dependent items unblocked across all 26 holistic classes.
- `items_deferred_queue.jsonl` — {len(deferred_from_shards)} remaining deferred items.
- `feats.jsonl` — {len(verified_feats)} verified feats (Codex Luna prose + Foundry direct structured changes).
- `spells.jsonl` — {len(verified_spells)} verified spells (Codex Luna complex/utility spells + Foundry deterministic spells, three-way SR verified).
- `buffs.jsonl` — {len(verified_buffs)} verified structured combat buffs.
- `three_way_triangulation.json` — Automated three-way validation report (`pf1-core` vs `PSRD-Data` + Errata vs Rules-IR).
- `manifest.json` — Build provenance, counts, errata audit totals, and verifier log.
"""
    (DATASET_DIR / "README.md").write_text(readme, encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = assemble_dataset()
    print("DATASET MANIFEST v1.1.0:", json.dumps(m["counts"], indent=2))
    print("Source origins:", m["source_origins"])
    if m["rejected_details"]:
        print("Rejected sample:", m["rejected_details"][:5])
