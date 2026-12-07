#!/usr/bin/env python3
"""Canonical Manager for the 30 Standard Table PF1e Builds (`builds/standard_30/`).

Stores 30 iconic, normal-table Level 12 Paizo 1PP character builds representing the
healthy middle optimization band (`20-point-buy`, `<= 108,000 gp` WBL, single-class
common PF1e paths, zero degenerate loops), verified live through Z3 (`67` axioms),
Lean 4 `v1.3.0`, AMF no-gear checks, and the 3-regime value function.

Usage:
  PYTHONPATH=. .venv/bin/python pf1_sys/standard_builds_30.py --merge-shards --render
  PYTHONPATH=. .venv/bin/python pf1_sys/standard_builds_30.py --verify-all --render
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any, Dict, List

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.build_inventory import evaluate_entry_value, validate_entry_schema, verify_entry
from pf1_sys.z3_legality_prover import PF1Catalog

STD_DIR = REPO_ROOT / "builds" / "standard_30"
SHARDS_DIR = STD_DIR / "shards"
ENTRIES_DIR = STD_DIR / "entries"
REGISTRY_PATH = STD_DIR / "registry.json"
INDEX_PATH = STD_DIR / "INDEX.md"


def merge_shards() -> List[Dict[str, Any]]:
    ENTRIES_DIR.mkdir(parents=True, exist_ok=True)
    merged: List[Dict[str, Any]] = []
    for sp in sorted(SHARDS_DIR.glob("shard_*.json")):
        rows = json.loads(sp.read_text(encoding="utf-8"))
        for entry in rows:
            validate_entry_schema(entry)
            bid = str(entry["build_id"])
            out_p = ENTRIES_DIR / f"{bid}.json"
            out_p.write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")
            merged.append(entry)
    merged.sort(key=lambda e: str(e["build_id"]))
    return merged


def load_standard_30() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in sorted(ENTRIES_DIR.glob("*.json")):
        out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def render_standard_30(entries: List[Dict[str, Any]]) -> None:
    entries_sorted = sorted(entries, key=lambda e: str(e["build_id"]))
    normals = [float(e["value_evaluation"]["normal_day_power_index"]) for e in entries_sorted]
    shorts = [float(e["value_evaluation"]["short_day_power_index"]) for e in entries_sorted]
    crawls = [float(e["value_evaluation"]["grueling_crawl_power_index"]) for e in entries_sorted]

    role_counts: Dict[str, int] = {}
    for e in entries_sorted:
        rl = str((e.get("progression_curve") or {}).get("tactical_role", "frontliner"))
        role_counts[rl] = role_counts.get(rl, 0) + 1

    registry = {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "build_count": len(entries_sorted),
        "ruleset": "paizo_1pp",
        "benchmark_level": 12,
        "middle_bound_summary": {
            "normal_day_min": round(min(normals), 2),
            "normal_day_median": round(sorted(normals)[len(normals) // 2], 2),
            "normal_day_mean": round(sum(normals) / len(normals), 2),
            "normal_day_max": round(max(normals), 2),
            "short_day_mean": round(sum(shorts) / len(shorts), 2),
            "grueling_crawl_mean": round(sum(crawls) / len(crawls), 2),
            "role_distribution": role_counts,
            "all_proven_legal_z3": all(e["verification"]["z3_status"] == "PROVEN_LEGAL" for e in entries_sorted),
            "all_lean_verified": all(bool(e["verification"]["lean_kernel_verified"]) for e in entries_sorted),
            "all_amf_legal": all(bool(e["verification"]["amf_no_gear_legal"]) for e in entries_sorted),
            "all_healthy_band": all(e["value_evaluation"]["balance_band"] == "HEALTHY_TABLE_VIABLE" for e in entries_sorted),
        },
        "builds": [
            {
                "build_id": e["build_id"],
                "name": e["name"],
                "role": e["role"],
                "tactical_role": (e.get("progression_curve") or {}).get("tactical_role", ""),
                "race": e["race"],
                "class_levels": e["class_levels"],
                "point_buy": e["verification"]["point_buy_verified"],
                "wbl_spent_gp": e["verification"]["total_cost_gp"],
                "normal_day_power_index": e["value_evaluation"]["normal_day_power_index"],
                "short_day_power_index": e["value_evaluation"]["short_day_power_index"],
                "grueling_crawl_power_index": e["value_evaluation"]["grueling_crawl_power_index"],
                "balance_band": e["value_evaluation"]["balance_band"],
                "endurance_archetype": e["value_evaluation"]["endurance_archetype"],
                "axis_scores": e["value_evaluation"]["axis_scores"],
                "online_level": (e.get("progression_curve") or {}).get("online_level"),
                "early_vs_late_tradeoff": (e.get("progression_curve") or {}).get("early_vs_late_tradeoff", ""),
                "cap_before_20": (e.get("progression_curve") or {}).get("cap_before_20", ""),
                "z3_status": e["verification"]["z3_status"],
                "lean_kernel_verified": e["verification"]["lean_kernel_verified"],
                "amf_no_gear_legal": e["verification"]["amf_no_gear_legal"],
                "entry_path": f"builds/standard_30/entries/{e['build_id']}.json",
            }
            for e in entries_sorted
        ],
    }
    REGISTRY_PATH.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# PF1e 30 Standard Table Builds (Middle-Bound Yardstick)",
        "",
        "All 30 builds represent common, single-class Level 12 Paizo 1PP character paths optimized to a normal table standard (`20-point-buy`, `<= 108,000 gp` WBL, no dip soup, no WBL crafting doubling, no consumable loops). Every entry is live-verified against Z3 (`67` axioms), Lean 4 `v1.3.0`, AMF no-gear rules, and the 3-regime value function.",
        "",
        f"- **Count:** `{len(entries_sorted)}` builds (`HEALTHY_TABLE_VIABLE`: `{sum(1 for e in entries_sorted if e['value_evaluation']['balance_band'] == 'HEALTHY_TABLE_VIABLE')}/{len(entries_sorted)}`)",
        f"- **Normal Day Power Index:** min `{registry['middle_bound_summary']['normal_day_min']}`, median `{registry['middle_bound_summary']['normal_day_median']}`, mean `{registry['middle_bound_summary']['normal_day_mean']}`, max `{registry['middle_bound_summary']['normal_day_max']}`",
        f"- **Role Coverage:** `{role_counts}`",
        "",
        "| # | Build | Role | WBL (gp) | Short / Norm / Crawl | Endurance | Online | Cap Before 20 | Z3 / Lean / AMF |",
        "|---:|---|---|---:|---|---|---:|---|---|",
    ]
    for i, e in enumerate(entries_sorted, 1):
        ve = e["value_evaluation"]
        ver = e["verification"]
        pc = e.get("progression_curve") or {}
        t_role = pc.get("tactical_role", "-")
        on_l = f"L{pc['online_level']}" if pc.get("online_level") else "-"
        cap_s = str(pc.get("cap_before_20", "-")).replace("|", "/")
        if len(cap_s) > 72:
            cap_s = cap_s[:69] + "..."
        lines.append(
            f"| {i} | [{e['name']}](entries/{e['build_id']}.json) | `{t_role}` | `{ver['total_cost_gp']:,}` | "
            f"`{ve['short_day_power_index']:.1f} / {ve['normal_day_power_index']:.1f} / {ve['grueling_crawl_power_index']:.1f}` | "
            f"`{ve['endurance_archetype']}` | `{on_l}` | {cap_s} | "
            f"`{ver['z3_status']} / {ver['lean_kernel_verified']} / {ver['amf_no_gear_legal']}` |"
        )
    lines.extend([
        "",
        "> `original_book_verified: false` across all entries because printed Paizo sourcebooks are not on disk.",
    ])
    INDEX_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="Manage & verify the 30 Standard PF1e Table Builds")
    ap.add_argument("--merge-shards", action="store_true", help="Merge shard_1..5.json into builds/standard_30/entries/")
    ap.add_argument("--verify-all", action="store_true", help="Re-run Z3 + Lean + AMF + value verification on all 30 entries")
    ap.add_argument("--no-lean", action="store_true", help="Skip Lean 4 during --verify-all")
    ap.add_argument("--render", action="store_true", help="Render registry.json and INDEX.md")
    args = ap.parse_args()

    entries = merge_shards() if args.merge_shards else load_standard_30()
    if len(entries) != 30:
        raise SystemExit(f"Expected 30 standard builds, found {len(entries)}")

    if args.verify_all:
        cat = PF1Catalog()
        for e in entries:
            ver = verify_entry(e, cat, check_lean=(not args.no_lean))
            ve = e["value_evaluation"]
            ok = (
                ver["z3_status"] == "PROVEN_LEGAL"
                and (args.no_lean or bool(ver["lean_kernel_verified"]))
                and bool(ver["amf_no_gear_legal"])
                and ver["point_buy_verified"] == 20
                and ver["total_cost_gp"] <= 108000
                and bool(ver["single_item_half_wbl_ok"])
                and ve["balance_band"] == "HEALTHY_TABLE_VIABLE"
            )
            tag = "PASS" if ok else "FAIL"
            print(
                f"[{tag}] {e['build_id']:36s} | Norm={ve['normal_day_power_index']:5.1f} "
                f"({ve['balance_band']}) | WBL={ver['total_cost_gp']:7,d} | "
                f"Z3={ver['z3_status']} Lean={ver['lean_kernel_verified']} AMF={ver['amf_no_gear_legal']}"
            )
            if not ok:
                raise SystemExit(f"Verification failed on {e['build_id']}: {ver}")
            (ENTRIES_DIR / f"{e['build_id']}.json").write_text(json.dumps(e, indent=2) + "\n", encoding="utf-8")

    if args.render or args.merge_shards:
        render_standard_30(entries)
        print(f"Rendered {len(entries)} standard builds -> {REGISTRY_PATH} and {INDEX_PATH}")


if __name__ == "__main__":
    main()
