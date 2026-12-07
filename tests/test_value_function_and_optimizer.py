#!/usr/bin/env python3
"""Value Function, 3-Regime Conservation, & Multi-Goal Pareto Regression Suite
(`tests/test_value_function_and_optimizer.py`):
- Group 1: `test_empirical_cr_benchmarks_and_treasure`
  Verifies `load_cr_benchmark` for CR 1, 5, 8, 12, 15, 20 and exact
  per-PC encounter treasure scaling from level 1 to 20.
- Group 2: `test_three_regime_conservation_and_burnout`
  Evaluates 5 inventory builds + `CALIB_ONE_SHOT_POTION_BURNER` across Short Day,
  Normal Day, and Grueling Crawl regimes, verifying bomb conservation, all-day
  stability, and consumable gold-bleed detection.
- Group 3: `test_value_function_five_balance_bands`
  Verifies `out/pf1_build_value_calibration.json` (12 builds, all 5 balance bands
  and all 4 endurance archetypes populated, and strict Power Index ordering).
- Group 4: `test_master_craftsman_z3_and_lean_rules`
  Runs live `verify_build_z3(..., check_lean=True)` on Human Alchemist 12 with
  `Master Craftsman` -> `Craft Wondrous Item` (legal), reversed order (`A_FEAT_01`),
  and missing `Master Craftsman` (`A_FEAT_04`).
- Group 5: `test_multi_goal_pareto_and_ability_attribution`
  Verifies `out/pf1_multi_goal_crafting_potion_pareto.json` for both `paizo_1pp`
  and `elephant_in_the_room_2021` at Level 12 (864 searched, exact Pareto
  non-dominance, 100% Z3+Lean frontier, ability attribution) and Level 8.
- Group 6: `test_build_inventory_9_builds_and_regimes`
  Verifies `builds/registry.json` (9 builds, all Z3+Lean verified, 3-regime value
  profiles, and `builds/sheets/<id>.md` stress-profile sections).
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, List, Set, Tuple

from pf1_sys.adventuring_day_regimes import (
    ENCOUNTER_TREASURE_MEDIUM_PARTY_GP,
    per_pc_encounter_treasure_gp,
)
from pf1_sys.build_value_function import (
    BuildValueReport,
    _synthetic_calibration_anchors,
    evaluate_build_value,
    load_cr_benchmark,
    profile_from_inventory_entry,
)
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    PF1Catalog,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILDS_DIR = ROOT / "builds"
ENTRIES_DIR = BUILDS_DIR / "entries"
SHEETS_DIR = BUILDS_DIR / "sheets"
OUT_DIR = ROOT / "out"


def _assert_unsat_with_axiom(res: Dict[str, Any], expected_axiom: str, label: str) -> None:
    core: Set[str] = {c["axiom_id"] for c in res.get("unsat_core", [])}
    assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
    assert expected_axiom in core, f"{label}: expected {expected_axiom} in {sorted(core)}"


def _pareto_dominates(
    a: Tuple[float, float, float, float],
    b: Tuple[float, float, float, float],
) -> bool:
    ge_all = all(x >= y - 1e-9 for x, y in zip(a, b))
    gt_one = any(x > y + 1e-9 for x, y in zip(a, b))
    return ge_all and gt_one


def test_empirical_cr_benchmarks_and_treasure() -> None:
    levels = (1, 5, 8, 12, 15, 20)
    benchmarks = {lvl: load_cr_benchmark(lvl) for lvl in levels}

    for lvl in levels:
        bm = benchmarks[lvl]
        assert bm.level == lvl
        assert bm.creature_count > 0, f"CR {lvl} should have creatures"
        assert bm.used_fallback_window is False, f"CR {lvl} unexpectedly used fallback window"
        assert bm.mean_hp > 0.0
        assert bm.mean_ac > 10.0

    for lo, hi in zip(levels, levels[1:]):
        assert benchmarks[lo].mean_hp < benchmarks[hi].mean_hp
        assert benchmarks[lo].mean_ac < benchmarks[hi].mean_ac
        assert benchmarks[lo].estimated_cr_save_dc < benchmarks[hi].estimated_cr_save_dc
        assert benchmarks[lo].estimated_cr_enemy_atk < benchmarks[hi].estimated_cr_enemy_atk

    bm12 = benchmarks[12]
    assert bm12.creature_count == 150, f"Expected CR 12 n=150, got {bm12.creature_count}"
    assert bm12.mean_hp > 140.0, f"Expected CR 12 mean_hp > 140, got {bm12.mean_hp}"
    assert bm12.mean_ac > 24.0, f"Expected CR 12 mean_ac > 24, got {bm12.mean_ac}"
    assert bm12.mean_touch_ac < 16.0, f"Expected CR 12 mean_touch_ac < 16, got {bm12.mean_touch_ac}"
    assert bm12.estimated_cr_save_dc == 21, f"Expected CR 12 save DC 21, got {bm12.estimated_cr_save_dc}"
    assert bm12.estimated_cr_enemy_atk == 20, f"Expected CR 12 enemy atk 20, got {bm12.estimated_cr_enemy_atk}"

    assert ENCOUNTER_TREASURE_MEDIUM_PARTY_GP[12] == 9000
    assert per_pc_encounter_treasure_gp(12) == 2250.0
    treasures = [per_pc_encounter_treasure_gp(lvl) for lvl in range(1, 21)]
    for lvl in range(1, 20):
        assert treasures[lvl - 1] < treasures[lvl], f"Treasure not strictly increasing at L{lvl}->{lvl+1}"


def test_three_regime_conservation_and_burnout() -> None:
    target_ids = (
        "alchemist12_fast_bombs_nova",
        "fighter12_spring_heeled_reach_reaper",
        "alchemist12_vivisectionist_potion_master",
        "alchemist12_valet_craft_potion_champion",
        "wizard12_metamagic_fireball_compressor",
        "druid12_cave_ooze_shaper",
    )
    reports: Dict[str, BuildValueReport] = {}
    for bid in target_ids:
        entry_path = ENTRIES_DIR / f"{bid}.json"
        assert entry_path.exists(), f"Missing inventory entry: {entry_path}"
        entry = json.loads(entry_path.read_text(encoding="utf-8"))
        prof = profile_from_inventory_entry(entry)
        reports[bid] = evaluate_build_value(prof)

    anchors = {a.build_id: a for a in _synthetic_calibration_anchors()}
    assert "CALIB_ONE_SHOT_POTION_BURNER" in anchors
    reports["CALIB_ONE_SHOT_POTION_BURNER"] = evaluate_build_value(anchors["CALIB_ONE_SHOT_POTION_BURNER"])

    # 1. Fast Bombs Nova: 15-minute nova collapse + strict bomb conservation
    bombs = reports["alchemist12_fast_bombs_nova"]
    assert bombs.endurance_archetype == "FIFTEEN_MINUTE_NOVA"
    assert bombs.short_day_power_index > bombs.normal_day_power_index > bombs.grueling_crawl_power_index
    assert bombs.regime_volatility >= 15.0
    assert bombs.balance_band == "UNDERPOWERED_TRAP"
    assert bombs.regime_audit is not None
    assert bombs.regime_audit["normal_day"]["balance_band"] == "UNDERPOWERED_TRAP"
    assert bombs.action_sustainability_axis.score < 25.0
    bombs_grueling = bombs.regime_audit["grueling_crawl"]
    assert bombs_grueling["effective_dpr"] < 35.0
    assert bombs_grueling["encounters_dry_of_primary"] >= 6.0

    # 2. Fighter Spring-Heeled Reach Reaper: flat all-day workhorse
    fighter = reports["fighter12_spring_heeled_reach_reaper"]
    assert fighter.endurance_archetype == "ALL_DAY_WORKHORSE"
    assert abs(fighter.regime_volatility) <= 2.0
    assert fighter.regime_audit is not None
    fighter_grueling = fighter.regime_audit["grueling_crawl"]
    assert fighter_grueling["encounters_dry_of_primary"] == 0.0
    assert fighter_grueling["gp_burn_pct_of_loot"] == 0.0

    # 3. Synthetic One-Shot Potion Burner: gold-bleed failure
    burner = reports["CALIB_ONE_SHOT_POTION_BURNER"]
    assert burner.endurance_archetype == "GOLD_BLEED_BURNER"
    assert burner.economy_leverage_axis.score < 25.0
    assert burner.regime_audit is not None
    assert burner.regime_audit["normal_day"]["gp_burn_pct_of_loot"] > 35.0

    # 4. Valet Crafter Champion vs Potion Burner & Non-Valet Vivisectionist
    valet = reports["alchemist12_valet_craft_potion_champion"]
    vivi = reports["alchemist12_vivisectionist_potion_master"]
    assert valet.regime_audit is not None
    assert (
        valet.regime_audit["normal_day"]["gp_burn_pct_of_loot"]
        < burner.regime_audit["normal_day"]["gp_burn_pct_of_loot"]
    )
    assert (
        valet.regime_audit["grueling_crawl"]["gp_burn_pct_of_loot"]
        < burner.regime_audit["grueling_crawl"]["gp_burn_pct_of_loot"]
    )
    assert valet.economy_leverage_axis.score > vivi.economy_leverage_axis.score

    # 5. Wizard Metamagic Fireball Compressor: moderate slot attrition across regimes
    wiz = reports["wizard12_metamagic_fireball_compressor"]
    assert wiz.endurance_archetype == "MODERATE_ATTRITION"
    assert wiz.short_day_power_index > wiz.normal_day_power_index > wiz.grueling_crawl_power_index
    assert wiz.regime_audit is not None
    assert wiz.regime_audit["grueling_crawl"]["encounters_dry_of_primary"] > 0.0

    # 6. Cave Druid 12 Living Ooze: healthy table-viable across all 3 regimes with 0% gold burn
    ooze = reports["druid12_cave_ooze_shaper"]
    assert ooze.balance_band == "HEALTHY_TABLE_VIABLE", f"Expected Cave Druid healthy, got {ooze.balance_band}"
    assert ooze.endurance_archetype in ("ALL_DAY_WORKHORSE", "MODERATE_ATTRITION")
    assert ooze.regime_audit is not None
    assert ooze.regime_audit["grueling_crawl"]["gp_burn_pct_of_loot"] == 0.0
    assert ooze.regime_audit["grueling_crawl"]["encounters_dry_of_primary"] == 0.0
    assert ooze.grueling_crawl_power_index >= 55.0


def test_value_function_five_balance_bands() -> None:
    cal_path = OUT_DIR / "pf1_build_value_calibration.json"
    assert cal_path.exists(), f"Missing calibration JSON: {cal_path}"
    data = json.loads(cal_path.read_text(encoding="utf-8"))

    assert data["original_book_verified"] is False
    assert data["evaluated_count"] == 13
    assert len(data["reports"]) == 13

    expected_bands = (
        "UNDERPOWERED_TRAP",
        "SKEWED_SPECIALIST",
        "HEALTHY_TABLE_VIABLE",
        "HIGH_OP_BORDERLINE",
        "COMICALLY_OP_OUTLIER",
    )
    for band in expected_bands:
        assert data["band_summary"][band] >= 1, f"Band {band} must have >= 1 build"

    expected_archetypes = (
        "ALL_DAY_WORKHORSE",
        "MODERATE_ATTRITION",
        "FIFTEEN_MINUTE_NOVA",
        "GOLD_BLEED_BURNER",
    )
    for arch in expected_archetypes:
        assert data["endurance_summary"][arch] >= 1, f"Archetype {arch} must have >= 1 build"

    by_id = {r["build_id"]: r for r in data["reports"]}
    ordered_ids = (
        "CALIB_TERRIBLE_TRAP_FIGHTER12",
        "l12_11class_franken_save_dip",
        "wizard12_metamagic_fireball_compressor",
        "fighter12_spring_heeled_reach_reaper",
        "alchemist12_valet_craft_potion_champion",
        "CALIB_COMICALLY_OP_SOLO_DELETER",
    )
    scores = [by_id[bid]["overall_power_index"] for bid in ordered_ids]
    for earlier, later, id_a, id_b in zip(scores, scores[1:], ordered_ids, ordered_ids[1:]):
        assert earlier < later, f"Expected {id_a} ({earlier}) < {id_b} ({later})"


def test_master_craftsman_z3_and_lean_rules() -> None:
    cat = PF1Catalog()
    base_ab = {"str": 14, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}

    # 1. Legal Human Alchemist 12: Master Craftsman (L5) -> Craft Wondrous Item (L7) + Craft (alchemy) 12
    legal_spec = BuildSpec(
        name="Human_Alchemist12_MasterCraftsman_CWI_Legal",
        level=12,
        race="Human",
        class_levels={"class:alchemist": 12},
        base_abilities=base_ab,
        feats=[
            "Improved Initiative",
            "Toughness",
            "Power Attack",
            "Master Craftsman",
            "Craft Wondrous Item",
            "Iron Will",
            "Extra Discovery",
        ],
        pinned_feat_levels={
            "Improved Initiative": 1,
            "Toughness": 1,
            "Power Attack": 3,
            "Master Craftsman": 5,
            "Craft Wondrous Item": 7,
            "Iron Will": 9,
            "Extra Discovery": 11,
        },
        skill_ranks={"Craft (alchemy)": 12},
    )
    res_legal = verify_build_z3(legal_spec, cat, check_lean=True)
    assert res_legal["status"] == "PROVEN_LEGAL", f"Expected legal Master Craftsman build, got {res_legal}"
    assert res_legal["lean_kernel_verified"] is True, f"Expected Lean verification, got {res_legal}"

    # 2. Reversed order: Craft Wondrous Item (L5) before Master Craftsman (L7) -> A_FEAT_01
    reversed_spec = BuildSpec(
        name="Human_Alchemist12_CWI_Before_MasterCraftsman_Trap",
        level=12,
        race="Human",
        class_levels={"class:alchemist": 12},
        base_abilities=base_ab,
        feats=[
            "Improved Initiative",
            "Toughness",
            "Power Attack",
            "Craft Wondrous Item",
            "Master Craftsman",
            "Iron Will",
            "Extra Discovery",
        ],
        pinned_feat_levels={
            "Improved Initiative": 1,
            "Toughness": 1,
            "Power Attack": 3,
            "Craft Wondrous Item": 5,
            "Master Craftsman": 7,
            "Iron Will": 9,
            "Extra Discovery": 11,
        },
        skill_ranks={"Craft (alchemy)": 12},
    )
    res_reversed = verify_build_z3(reversed_spec, cat, check_lean=False)
    _assert_unsat_with_axiom(res_reversed, "A_FEAT_01", "CWI before Master Craftsman")

    # 3. Craft Wondrous Item without Master Craftsman on Alchemist 12 -> A_FEAT_04
    no_mc_spec = BuildSpec(
        name="Human_Alchemist12_CWI_Without_MasterCraftsman_Trap",
        level=12,
        race="Human",
        class_levels={"class:alchemist": 12},
        base_abilities=base_ab,
        feats=[
            "Improved Initiative",
            "Toughness",
            "Power Attack",
            "Extra Discovery",
            "Craft Wondrous Item",
            "Iron Will",
            "Weapon Focus",
        ],
        pinned_feat_levels={
            "Improved Initiative": 1,
            "Toughness": 1,
            "Power Attack": 3,
            "Extra Discovery": 5,
            "Craft Wondrous Item": 7,
            "Iron Will": 9,
            "Weapon Focus": 11,
        },
        skill_ranks={"Craft (alchemy)": 12},
    )
    res_no_mc = verify_build_z3(no_mc_spec, cat, check_lean=False)
    _assert_unsat_with_axiom(res_no_mc, "A_FEAT_04", "CWI without Master Craftsman on Alchemist 12")


def test_multi_goal_pareto_and_ability_attribution() -> None:
    pareto_path = OUT_DIR / "pf1_multi_goal_crafting_potion_pareto.json"
    assert pareto_path.exists(), f"Missing Pareto JSON: {pareto_path}"
    data = json.loads(pareto_path.read_text(encoding="utf-8"))

    assert data["original_book_verified"] is False
    assert data["level"] == 12

    required_regime_fields = (
        "short_day_power_index",
        "normal_day_power_index",
        "grueling_crawl_power_index",
        "endurance_archetype",
    )

    for rs in ("paizo_1pp", "elephant_in_the_room_2021"):
        block = data["results_by_ruleset"][rs]
        assert block["total_configurations_searched"] == 864
        assert block["z3_legal_configurations"] >= 400
        frontier: List[Dict[str, Any]] = block["pareto_frontier"]
        assert len(frontier) >= 20
        assert block["pareto_frontier_count"] == len(frontier)
        assert block["all_pareto_z3_verified"] is True
        assert block["all_pareto_z3_and_lean_verified"] is True

        vectors: List[Tuple[float, float, float, float]] = []
        for entry in frontier:
            assert entry["z3_status"] == "PROVEN_LEGAL"
            assert entry["lean_kernel_verified"] is True
            for fld in required_regime_fields:
                assert fld in entry and entry[fld] is not None, f"{rs} {entry['config_id']} missing {fld}"
            vectors.append(
                (
                    float(entry["overall_power_index"]),
                    float(entry["wealth_multiplier"]),
                    float(entry["consumable_share_pct"]),
                    -float(entry["downtime_crafting_days"]),
                )
            )

        # Verify exact Pareto non-dominance for every ordered pair on the frontier
        for i, vec_i in enumerate(vectors):
            for j, vec_j in enumerate(vectors):
                if i == j:
                    continue
                assert not _pareto_dominates(vec_i, vec_j), (
                    f"{rs}: frontier[{i}] ({frontier[i]['config_id']})={vec_i} "
                    f"dominates frontier[{j}] ({frontier[j]['config_id']})={vec_j}"
                )

        attr_by_ability = {row["ability"]: row for row in block["ability_commonality_report"]}
        assert attr_by_ability["craft_wondrous_item"]["frontier_count"] > 0
        assert attr_by_ability["tumor_familiar_valet"]["frontier_count"] > 0
        assert attr_by_ability["alchemical_allocation"]["governance_tier"] == "TWEAK_OR_BAN_CANDIDATE"
        assert attr_by_ability["enhance_extend_potion"]["governance_tier"] == "TWEAK_OR_BAN_CANDIDATE"
        assert attr_by_ability["feral_mutagen_vivisectionist"]["mean_delta_power_index"] > 10.0
        assert attr_by_ability["fast_bombs"]["mean_delta_power_index"] < -10.0

    # Level-8 multi-level comparison for both rulesets with dual-verified champions
    l8_map = data.get("level_8_comparison")
    assert isinstance(l8_map, dict)
    for rs in ("paizo_1pp", "elephant_in_the_room_2021"):
        assert rs in l8_map, f"Missing Level-8 comparison for {rs}"
        l8 = l8_map[rs]
        assert l8["level"] == 8
        assert l8["total_configurations_searched"] == 864
        assert l8["z3_legal_configurations"] >= 400
        assert l8["pareto_frontier_count"] >= 20
        assert l8["all_champions_z3_and_lean_verified"] is True
        present_champs = [c for c in l8["champions"].values() if c is not None]
        assert len(present_champs) >= 2
        for champ in present_champs:
            assert champ["z3_status"] == "PROVEN_LEGAL"
            assert champ["lean_kernel_verified"] is True


def test_build_inventory_10_builds_and_regimes() -> None:
    reg_path = BUILDS_DIR / "registry.json"
    assert reg_path.exists(), f"Missing registry JSON: {reg_path}"
    reg = json.loads(reg_path.read_text(encoding="utf-8"))

    assert reg["build_count"] == 10
    assert reg["original_book_verified"] is False
    assert len(reg["builds"]) == 10

    for b in reg["builds"]:
        bid = b["build_id"]
        ver = b["verification"]
        assert ver["z3_status"] == "PROVEN_LEGAL", f"{bid} Z3 status: {ver['z3_status']}"
        assert ver["lean_kernel_verified"] is True, f"{bid} Lean verified: {ver['lean_kernel_verified']}"

        ve = b["value_evaluation"]
        for key in (
            "short_day_power_index",
            "normal_day_power_index",
            "grueling_crawl_power_index",
            "endurance_archetype",
            "regimes",
        ):
            assert key in ve and ve[key] is not None, f"{bid} value_evaluation missing {key}"
        for reg_name in ("short_day", "normal_day", "grueling_crawl"):
            assert reg_name in ve["regimes"], f"{bid} regimes missing {reg_name}"

        sheet_path = SHEETS_DIR / f"{bid}.md"
        assert b["sheet_path"] == f"builds/sheets/{bid}.md"
        assert sheet_path.exists(), f"Missing sheet file: {sheet_path}"
        sheet_text = sheet_path.read_text(encoding="utf-8")
        assert "### 3-Regime Adventuring Day Stress Profile" in sheet_text, (
            f"{sheet_path} missing 3-Regime Adventuring Day Stress Profile section"
        )


if __name__ == "__main__":
    tests = [
        ("test_empirical_cr_benchmarks_and_treasure", test_empirical_cr_benchmarks_and_treasure),
        ("test_three_regime_conservation_and_burnout", test_three_regime_conservation_and_burnout),
        ("test_value_function_five_balance_bands", test_value_function_five_balance_bands),
        ("test_master_craftsman_z3_and_lean_rules", test_master_craftsman_z3_and_lean_rules),
        ("test_multi_goal_pareto_and_ability_attribution", test_multi_goal_pareto_and_ability_attribution),
        ("test_build_inventory_10_builds_and_regimes", test_build_inventory_10_builds_and_regimes),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL {len(tests)} VALUE/REGIME/PARETO TEST GROUPS: PASS")
