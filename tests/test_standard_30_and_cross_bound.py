#!/usr/bin/env python3
"""Verification tests for the 30 Standard Table Builds and Cross-Bound Power Analysis."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.build_inventory import validate_entry_schema, verify_entry
from pf1_sys.standard_builds_30 import ENTRIES_DIR, INDEX_PATH, REGISTRY_PATH, load_standard_30
from pf1_sys.z3_legality_prover import PF1Catalog

VALID_TAXONOMY = frozenset({
    "universally_great",
    "floor_raising_mid_hero",
    "ceiling_breaking_upper_enabler",
    "situational_chassis_specific",
    "pacing_regime_trap",
    "universally_bad_or_trap",
})


def test_standard_30_registry_and_invariants() -> None:
    entries = load_standard_30()
    assert len(entries) == 30, f"Expected 30 standard builds, found {len(entries)}"
    assert REGISTRY_PATH.exists() and INDEX_PATH.exists()

    reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    assert reg["original_book_verified"] is False
    assert reg["build_count"] == 30
    assert len(reg["builds"]) == 30

    # Ensure primary 10-build inventory remains untouched
    main_reg = json.loads((REPO_ROOT / "builds" / "registry.json").read_text(encoding="utf-8"))
    assert main_reg["build_count"] == 10 and len(main_reg["builds"]) == 10

    roles_seen = set()
    for e in entries:
        validate_entry_schema(e)
        assert e["original_book_verified"] is False
        assert e["level"] == 12
        assert e.get("ruleset", "paizo_1pp") == "paizo_1pp"
        ver = e["verification"]
        ve = e["value_evaluation"]
        assert ver["z3_status"] == "PROVEN_LEGAL", f"{e['build_id']} not PROVEN_LEGAL"
        assert ver["lean_kernel_verified"] is True, f"{e['build_id']} not Lean verified"
        assert ver["amf_no_gear_legal"] is True, f"{e['build_id']} failed AMF check"
        assert ver["point_buy_verified"] == 20, f"{e['build_id']} point buy != 20"
        assert ver["total_cost_gp"] <= 108000, f"{e['build_id']} over WBL"
        assert ver["single_item_half_wbl_ok"] is True, f"{e['build_id']} over half-WBL single item"
        assert ve["balance_band"] == "HEALTHY_TABLE_VIABLE", f"{e['build_id']} band={ve['balance_band']}"
        pc = e.get("progression_curve") or {}
        assert pc.get("tactical_role") in ("tank", "frontliner", "flanker", "ranged", "support", "controller")
        assert isinstance(pc.get("online_level"), int) and 1 <= pc["online_level"] <= 12
        assert bool(pc.get("early_vs_late_tradeoff")) and bool(pc.get("cap_before_20"))
        roles_seen.add(pc["tactical_role"])

    assert roles_seen == {"tank", "frontliner", "flanker", "ranged", "support", "controller"}
    print("PASS: test_standard_30_registry_and_invariants")


def test_standard_30_live_z3_spot_check() -> None:
    """Re-verify 1 representative build from each of the 5 shards live through Z3 + value function."""
    cat = PF1Catalog()
    spot_ids = (
        "std_01_fighter_greatsword_2h",
        "std_08_ranger_pure_archer",
        "std_15_alchemist_standard_bomber",
        "std_19_wizard_conjurer_controller",
        "std_27_druid_wildshape_companion",
    )
    for bid in spot_ids:
        entry = json.loads((ENTRIES_DIR / f"{bid}.json").read_text(encoding="utf-8"))
        ver = verify_entry(entry, cat, check_lean=False)
        assert ver["z3_status"] == "PROVEN_LEGAL", f"Live Z3 failed on {bid}: {ver}"
        assert ver["amf_no_gear_legal"] is True, f"Live AMF failed on {bid}"
        assert entry["value_evaluation"]["balance_band"] == "HEALTHY_TABLE_VIABLE"
    print("PASS: test_standard_30_live_z3_spot_check")


def test_cross_bound_analysis_reports() -> None:
    cb_dir = REPO_ROOT / "out" / "cross_bound"
    specs = (
        ("items_analysis.json", "items", 20),
        ("feats_analysis.json", "feats", 25),
        ("abilities_analysis.json", "entries", 25),
    )
    total_entries = 0
    for fname, list_key, min_count in specs:
        p = cb_dir / fname
        assert p.exists(), f"Missing {p}"
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data.get("original_book_verified") is False
        rows = data[list_key]
        assert len(rows) >= min_count, f"{fname} has only {len(rows)} rows (< {min_count})"
        cats_seen = set()
        for r in rows:
            assert r.get("name")
            assert r.get("category") in VALID_TAXONOMY, f"Invalid category in {fname}: {r.get('category')}"
            cats_seen.add(r["category"])
        assert cats_seen == VALID_TAXONOMY, f"{fname} missing taxonomy categories: {VALID_TAXONOMY - cats_seen}"
        total_entries += len(rows)

    assert total_entries >= 120, f"Expected >= 120 cross-bound entries, got {total_entries}"
    md_path = REPO_ROOT / "out" / "pf1_cross_bound_power_analysis.md"
    assert md_path.exists() and "original_book_verified: false" in md_path.read_text(encoding="utf-8")
    print(f"PASS: test_cross_bound_analysis_reports ({total_entries} entries across all 6 tiers)")


if __name__ == "__main__":
    test_standard_30_registry_and_invariants()
    test_standard_30_live_z3_spot_check()
    test_cross_bound_analysis_reports()
    print("\nALL STANDARD-30 & CROSS-BOUND ANALYSIS TESTS: 3/3 PASS")
