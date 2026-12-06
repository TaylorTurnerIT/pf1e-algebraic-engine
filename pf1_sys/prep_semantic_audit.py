#!/usr/bin/env python3
"""
Semantic PRD Cross-Check Sample Builder (`pf1_sys/prep_semantic_audit.py`).

Draws a deterministic 30-record stratified sample across ALL 5 compiled IR layers
(classes, standalone wondrous items, class-feature-dependent items, feats, spells)
and pairs each compiled IR record with its verbatim Paizo PRD (`PSRD-Data`) &
Foundry source text for independent Codex Luna semantic review.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from pf1_sys.ir_pilot_prep import _clean_desc
from pf1_sys.rules_reference import get_holistic_class_dossier, query_psrd_section

SHARD_DIR = Path("dataset/pf1_ir_v1/shards")
OUT_PATH = Path("out/scale_batches/semantic_audit_sample_30.json")


def _load(name: str) -> List[Dict[str, Any]]:
    p = SHARD_DIR / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _item_path_map() -> Dict[str, Path]:
    part = json.loads(Path("out/item_dependency_partition.json").read_text(encoding="utf-8"))
    out: Dict[str, Path] = {}
    for bucket in ("foundry_direct_changes", "foundry_unported_automation", "consumable_or_mount", "standalone_prose", "deferred_class_feature"):
        for r in part.get(bucket, []):
            out[r["name"].strip().lower()] = Path(r["path"])
    return out


def build_semantic_audit_sample() -> Path:
    samples: List[Dict[str, Any]] = []
    item_paths = _item_path_map()

    # 1. 6 Holistic Classes (spread across martial, caster, hybrid, divine, arcane, occult)
    cls_targets = ["Fighter", "Cleric", "Magus", "Druid", "Bard", "Monk"]
    all_cls: Dict[str, Dict[str, Any]] = {}
    for fn in (
        "classes_martial.json", "classes_caster_hybrid.json",
        "classes_divine_nature.json", "classes_arcane_spont.json",
        "classes_martial_extra.json", "classes_hybrid_occult.json",
    ):
        for c in _load(fn):
            all_cls[c["name"]] = c
    for cname in cls_targets:
        if cname in all_cls:
            dos = get_holistic_class_dossier(cname)
            samples.append({
                "audit_id": f"class:{cname.lower()}",
                "category": "holistic_class",
                "shard": "classes",
                "compiled_ir": all_cls[cname],
                "verbatim_psrd_text": dos["psrd_text"][:4500],
            })

    # 2. 8 Standalone Wondrous Items (pilot + scale 1 + high-fi scale 2, favoring items with bonuses/actions)
    stand_all = (
        [("items_standalone_luna.json", r) for r in _load("items_standalone_luna.json")]
        + [("items_standalone_scale_1.json", r) for r in _load("items_standalone_scale_1.json")]
    )
    for fn_p in sorted(SHARD_DIR.glob("items_s2_p*.json")):
        stand_all.extend([(fn_p.name, r) for r in _load(fn_p.name)])
    stand_pick = [x for x in stand_all if x[1].get("bonuses") or x[1].get("granted_actions")]
    step = max(1, len(stand_pick) // 8)
    for shard_fn, rec in stand_pick[::step][:8]:
        fp = item_paths.get(rec["name"].strip().lower())
        psrd = query_psrd_section(rec["name"], sec_types=("item",), max_chars=900)
        samples.append({
            "audit_id": rec["id"],
            "category": "standalone_item",
            "shard": shard_fn,
            "compiled_ir": rec,
            "verbatim_psrd_text": psrd["text"][:900] if psrd else "",
            "foundry_source_prose": _clean_desc(fp, 1500) if fp and fp.exists() else "",
        })

    # 3. 6 Class-Feature-Dependent Items (pilot + high-fi scale)
    dep_all = [("items_dependent_luna.json", r) for r in _load("items_dependent_luna.json")]
    for pat in ("items_dep_hi_*.json", "items_dep_p*.json"):
        for fn_p in sorted(SHARD_DIR.glob(pat)):
            dep_all.extend([(fn_p.name, r) for r in _load(fn_p.name)])
    dep_pick = [x for x in dep_all if x[1].get("dependency_status") == "class_feature_dependent"]
    step_d = max(1, len(dep_pick) // 6)
    for shard_fn, rec in dep_pick[::step_d][:6]:
        fp = item_paths.get(rec["name"].strip().lower())
        psrd = query_psrd_section(rec["name"], sec_types=("item",), max_chars=900)
        samples.append({
            "audit_id": rec["id"],
            "category": "dependent_item",
            "shard": shard_fn,
            "compiled_ir": rec,
            "verbatim_psrd_text": psrd["text"][:900] if psrd else "",
            "foundry_source_prose": _clean_desc(fp, 950) if fp and fp.exists() else "",
        })

    # 4. 5 Iconic Feats (pilot + scale)
    feat_all = (
        [("feats_pilot_luna.json", r) for r in _load("feats_pilot_luna.json")]
        + [("feats_scale_luna.json", r) for r in _load("feats_scale_luna.json")]
    )
    step_f = max(1, len(feat_all) // 5)
    for shard_fn, rec in feat_all[::step_f][:5]:
        psrd = query_psrd_section(rec["name"], sec_types=("feat",), max_chars=900)
        samples.append({
            "audit_id": rec["id"],
            "category": "feat",
            "shard": shard_fn,
            "compiled_ir": rec,
            "verbatim_psrd_text": psrd["text"][:900] if psrd else "",
        })

    # 5. 5 Iconic Spells (pilot + scale)
    sp_all = (
        [("spells_pilot_luna.json", r) for r in _load("spells_pilot_luna.json")]
        + [("spells_scale_luna.json", r) for r in _load("spells_scale_luna.json")]
    )
    step_s = max(1, len(sp_all) // 5)
    for shard_fn, rec in sp_all[::step_s][:5]:
        psrd = query_psrd_section(rec["name"], sec_types=("spell",), max_chars=950)
        samples.append({
            "audit_id": rec["id"],
            "category": "spell",
            "shard": shard_fn,
            "compiled_ir": rec,
            "verbatim_psrd_text": psrd["text"][:950] if psrd else "",
        })

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps({"total_samples": len(samples), "samples": samples}, indent=2), encoding="utf-8")
    print(f"Wrote {len(samples)} stratified PRD semantic audit samples to {OUT_PATH}")
    return OUT_PATH


if __name__ == "__main__":
    build_semantic_audit_sample()
