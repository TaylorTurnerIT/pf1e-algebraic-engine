#!/usr/bin/env python3
"""Tests for the Empirical Bench-Pressing Audit & Role-Aware Builder Rubric."""
from __future__ import annotations

import json
import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.benchpressing_audit import (
    OUT_JSON,
    OUT_MD,
    ROLE_METRIC_MATRIX,
    evaluate_character_benchpressing,
    run_full_benchpressing_audit,
)


def test_empirical_audit_covers_cr_1_to_20_and_provenance() -> None:
    report = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    assert report["original_book_verified"] is False
    assert len(report["cr_1_to_20_audit"]) == 20
    assert len(report["seven_empirical_flaws_in_classical_benchpressing"]) == 7
    cr12 = report["cr_1_to_20_audit"]["12"]
    assert cr12["sample_size"] >= 100
    assert cr12["bestiary_medians"]["fort"] > cr12["bestiary_medians"]["ref"]
    assert OUT_MD.exists() and OUT_MD.stat().st_size > 2000


def test_role_exemptions_prevent_false_wizard_sword_flags() -> None:
    report = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    cr12 = report["cr_1_to_20_audit"]["12"]
    wiz = evaluate_character_benchpressing(
        name="Wizard 12",
        level=12,
        role="controller",
        stats={
            "attack_bonus": 6,  # terrible sword to-hit — MUST be exempt!
            "edv": 3.0,         # terrible sword damage — MUST be exempt!
            "spell_dc": 26,
            "ac": 20,
            "touch_ac": 16,
            "fort": 11,
            "ref": 10,
            "will": 13,
            "hp": 92,
            "initiative": 7,
        },
        cr_bench=cr12,
        miss_chance_pct=50.0,
    )
    assert "attack_bonus" in wiz["exempt_metrics"]
    assert "edv" in wiz["exempt_metrics"]
    assert "attack_bonus" not in wiz["grades"]
    assert "edv" not in wiz["grades"]
    assert wiz["grades"]["ac"]["grade"] in ("ORANGE", "GREEN")
    assert wiz["defense_balance_score"] == 100.0
    assert not wiz["defense_imbalance_warnings"]


def test_glass_fortress_defense_imbalance_linter_fires() -> None:
    report = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    gf = report["glass_fortress_demo"]
    assert "ac" in gf["over_invested_defenses"]
    assert "fort" in gf["over_invested_defenses"]
    assert "will" in gf["weak_defenses"]
    assert gf["defense_balance_score"] < 30.0
    will_warns = [w for w in gf["defense_imbalance_warnings"] if w["abandoned_defense"] == "will"]
    assert len(will_warns) == 1
    assert will_warns[0]["severity"] == "CRITICAL_DEFENSE_IMBALANCE"
    assert "NOT RECOMMENDED" in will_warns[0]["recommendation"]


def test_standard_30_plus_illusionist_calibration() -> None:
    report = run_full_benchpressing_audit()
    std = report["standard_30_plus_illusionist_evals"]
    assert std["count"] == 31
    assert std["mean_defense_balance_score"] >= 85.0
    assert 3 <= std["builds_with_defense_imbalance_warnings"] <= 10
    assert set(ROLE_METRIC_MATRIX.keys()) == {
        "frontliner", "tank", "ranged", "flanker", "gish", "support", "controller"
    }


def test_tank_standalone_primary_red_defense_flagged() -> None:
    """#5.18: Tank with RED PRIMARY defense (AC or HP) and no BLUE defense must appear in standalone_red_core_defenses."""
    report = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    cr12 = report["cr_1_to_20_audit"]["12"]
    fragile_tank = evaluate_character_benchpressing(
        name="Fragile Tank 12 (RED AC, no BLUE)",
        level=12,
        role="tank",
        stats={
            "attack_bonus": 20,
            "edv": 50.0,
            "ac": 18,        # RED (PRIMARY for tank)
            "touch_ac": 12,
            "fort": 13,      # GREEN (not BLUE)
            "ref": 10,       # ORANGE
            "will": 11,      # ORANGE
            "hp": 110,       # GREEN
            "initiative": 2,
        },
        cr_bench=cr12,
    )
    assert fragile_tank["grades"]["ac"]["relevance"] == "PRIMARY"
    assert fragile_tank["grades"]["ac"]["grade"] == "RED"
    assert not fragile_tank["over_invested_defenses"]
    assert "ac" in fragile_tank["standalone_red_core_defenses"]


if __name__ == "__main__":
    for name, fn in [
        ("test_empirical_audit_covers_cr_1_to_20_and_provenance", test_empirical_audit_covers_cr_1_to_20_and_provenance),
        ("test_role_exemptions_prevent_false_wizard_sword_flags", test_role_exemptions_prevent_false_wizard_sword_flags),
        ("test_glass_fortress_defense_imbalance_linter_fires", test_glass_fortress_defense_imbalance_linter_fires),
        ("test_standard_30_plus_illusionist_calibration", test_standard_30_plus_illusionist_calibration),
        ("test_tank_standalone_primary_red_defense_flagged", test_tank_standalone_primary_red_defense_flagged),
    ]:
        fn()
        print(f"PASS: {name}")
    print("\nALL BENCH-PRESSING AUDIT TESTS: 5/5 PASS")
