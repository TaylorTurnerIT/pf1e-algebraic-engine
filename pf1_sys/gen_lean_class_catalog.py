#!/usr/bin/env python3
"""Deterministic generator for `formal/PF1e/GeneratedClassFeatures.lean`.

Embeds all 54 official PF1e classes and 480 canonical `class_feature:*` definitions
from `dataset/pf1_ir_v1/classes.jsonl` directly into Lean 4 so `BuildCertificate`
derives class features, BAB rates, prestige status, and max levels inside the trusted
kernel without trusting caller-supplied `grantedFeatures` strings (closes
`LEAN-CERTIFICATE-FEATURE-SPOOF`).
"""
from __future__ import annotations

import json
from pathlib import Path

CLASSES_JSONL = Path("dataset/pf1_ir_v1/classes.jsonl")
OUT_LEAN = Path("formal/PF1e/GeneratedClassFeatures.lean")


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _bab_ctor(rate: str) -> str:
    r = (rate or "med").strip().lower()
    if r in ("high", "full", "1", "1.0"):
        return ".full"
    if r in ("low", "half", "0.5"):
        return ".low"
    return ".med"


def main() -> None:
    rows = [
        json.loads(line)
        for line in CLASSES_JSONL.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    lines = [
        "/-!",
        "# Auto-Generated PF1e Class Feature & Metadata Catalog (54 Official Classes, 480 Features)",
        "",
        "Generated deterministically from `dataset/pf1_ir_v1/classes.jsonl` by",
        "`pf1_sys/gen_lean_class_catalog.py`. Used inside `PF1e.CharacterLegality` to derive",
        "class features, BAB progression, prestige status, and max levels inside the trusted",
        "Lean 4 kernel (closes `LEAN-CERTIFICATE-FEATURE-SPOOF`).",
        "-/",
        "",
        "namespace PF1e",
        "",
        "inductive BabRate where",
        "  | full | med | low",
        "  deriving Repr, DecidableEq",
        "",
        "structure ClassCatalogEntry where",
        "  classId : String",
        "  babRate : BabRate",
        "  isPrestige : Bool",
        "  maxLevel : Nat",
        "  features : List (String × Nat)",
        "  deriving Repr, DecidableEq",
        "",
        "def lookupClassCatalog (cid : String) : Option ClassCatalogEntry :=",
        "  match cid with",
    ]

    feat_total = 0
    for r in rows:
        cid = r["id"]
        bab = _bab_ctor(r.get("bab_rate", "med"))
        is_p = "true" if r.get("is_prestige", False) else "false"
        max_l = int(r.get("max_level", 10 if r.get("is_prestige", False) else 20) or 20)
        feats = []
        for f in r.get("features", []):
            fid = f.get("id", "")
            ml = int(f.get("min_level", 1) or 1)
            if fid:
                feats.append(f'("{_esc(fid)}", {ml})')
                feat_total += 1
        feat_str = "[" + ", ".join(feats) + "]"
        lines.append(
            f'  | "{_esc(cid)}" => some {{ classId := "{_esc(cid)}", babRate := {bab}, '
            f'isPrestige := {is_p}, maxLevel := {max_l}, features := {feat_str} }}'
        )

    lines.extend([
        "  | _ => none",
        "",
        "def catalogFeaturesForClass (cid : String) (lvls : Nat) : List String :=",
        "  match lookupClassCatalog cid with",
        "  | none => []",
        "  | some entry =>",
        "      entry.features.filterMap fun (fid, minLvl) =>",
        "        if minLvl ≤ lvls then some fid else none",
        "",
        "end PF1e",
        "",
    ])

    OUT_LEAN.write_text("\n".join(lines), encoding="utf-8")
    print(f"Generated {OUT_LEAN} ({len(rows)} classes, {feat_total} canonical features)")


if __name__ == "__main__":
    main()
