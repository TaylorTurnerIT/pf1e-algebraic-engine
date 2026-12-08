#!/usr/bin/env python3
"""Verification tests for PF1e Level 1-20 Career Curves & Tier Inversion Engine."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.career_curves import (
    CAREER_WBL_CAPS,
    MILESTONE_LEVELS,
    OUT_JSON_PATH,
    OUT_MD_PATH,
    TRAJECTORY_DEFINITIONS,
    load_career_cr_tiers,
    run_career_curve_analysis,
)
from pf1_sys.z3_legality_prover import PF1Catalog


def test_outputs_schema_and_provenance() -> None:
    assert OUT_JSON_PATH.exists(), f"Missing {OUT_JSON_PATH}"
    assert OUT_MD_PATH.exists(), f"Missing {OUT_MD_PATH}"

    data = json.loads(OUT_JSON_PATH.read_text(encoding="utf-8"))
    md = OUT_MD_PATH.read_text(encoding="utf-8")

    assert data.get("original_book_verified") is False
    assert "original_book_verified: false" in md
    assert tuple(data["milestone_levels"]) == MILESTONE_LEVELS
    assert {int(k): v for k, v in data["wbl_caps_gp"].items()} == CAREER_WBL_CAPS

    required_top = (
        "schema_version",
        "original_book_verified",
        "milestone_levels",
        "wbl_caps_gp",
        "verification_summary",
        "cr_tier_benchmarks",
        "martial_vs_caster_crossover",
        "trajectories",
        "tier_inversion_matrix",
    )
    for k in required_top:
        assert k in data, f"Missing top-level key {k}"

    # Verify empirical CR-tier ladder monotonicity from L1 -> L20
    tiers = data["cr_tier_benchmarks"]
    hps = [tiers[str(lv)]["median_hp"] for lv in MILESTONE_LEVELS]
    acs = [tiers[str(lv)]["mean_ac"] for lv in MILESTONE_LEVELS]
    srs = [tiers[str(lv)]["sr_prevalence"] for lv in MILESTONE_LEVELS]
    drs = [tiers[str(lv)]["dr_prevalence"] for lv in MILESTONE_LEVELS]
    dcs = [tiers[str(lv)]["paizo_table_1_1_save_dc"] for lv in MILESTONE_LEVELS]
    assert hps == sorted(hps) and hps[-1] > 20 * hps[0]
    assert acs == sorted(acs) and acs[-1] - acs[0] >= 20.0
    assert srs == sorted(srs) and srs[-1] > 0.70
    assert drs == sorted(drs) and drs[-1] > 0.75
    assert dcs == [12, 15, 18, 21, 24, 27]
    print("PASS: test_outputs_schema_and_provenance")


def test_trajectories_non_trivial_scaling_and_role_coverage() -> None:
    data = json.loads(OUT_JSON_PATH.read_text(encoding="utf-8"))
    trajs = data["trajectories"]
    assert len(trajs) == 12, f"Expected 12 trajectories, got {len(trajs)}"

    roles_seen = {t["tactical_role"] for t in trajs}
    assert roles_seen == {"frontliner", "tank", "ranged", "flanker", "support", "controller"}

    groups_seen = {t["archetype_group"] for t in trajs}
    assert groups_seen == {"pure_martial", "full_caster", "hybrid_6th_caster"}

    for tr in trajs:
        cps = tr["checkpoints"]
        assert [c["level"] for c in cps] == list(MILESTONE_LEVELS)

        hps = [c["hp"] for c in cps]
        babs = [c["bab"] for c in cps]
        feat_counts = [c["feats_count"] for c in cps]
        wbls = [c["wbl_spent_gp"] for c in cps]

        # Non-trivial career progression across L1 -> L20
        assert hps == sorted(hps) and hps[-1] > hps[0] * 6.0, f"HP failed scaling on {tr['trajectory_id']}"
        assert babs == sorted(babs) and babs[-1] >= babs[0] + 9, f"BAB failed scaling on {tr['trajectory_id']}"
        assert feat_counts == sorted(feat_counts) and feat_counts[-1] > feat_counts[0]
        assert wbls == sorted(wbls) and wbls[-1] > wbls[0] * 100

        for c in cps:
            lv = c["level"]
            assert 0 < c["wbl_spent_gp"] <= CAREER_WBL_CAPS[lv], (
                f"{tr['trajectory_id']} L{lv} spent {c['wbl_spent_gp']} > {CAREER_WBL_CAPS[lv]}"
            )
            assert c["z3_verification"]["status"] == "PROVEN_LEGAL", (
                f"{tr['trajectory_id']} L{lv} Z3 failed: {c['z3_verification']}"
            )
            # 3-regime conservation: Short Day >= Normal Day - 0.5 and Normal Day >= Grueling Crawl - 0.5
            assert c["short_day_power_index"] + 0.5 >= c["normal_day_power_index"]
            assert c["normal_day_power_index"] + 0.5 >= c["grueling_crawl_power_index"]
            if lv == 12:
                assert c["l12_vf_parity_delta"] == 0.0, (
                    f"{tr['trajectory_id']} L12 parity drift: {c['l12_vf_parity_delta']}"
                )

    vs = data["verification_summary"]
    assert vs["total_z3_checkpoints"] == 72
    assert vs["z3_proven_legal_count"] == 72
    assert vs["all_z3_proven_legal"] is True
    assert vs["total_amf_checkpoints"] == 48
    assert vs["amf_legal_count"] == 48
    assert vs["all_amf_legal"] is True
    print("PASS: test_trajectories_non_trivial_scaling_and_role_coverage (12x6 = 72 checkpoints)")


def test_live_z3_multi_tier_verification() -> None:
    """Re-run live Z3 legality checks across L1, L5, L12, and L20 on diverse trajectories."""
    tiers = load_career_cr_tiers()
    cat = PF1Catalog()
    spot_ids = (
        "traj_01_fighter_greatsword_2h",
        "traj_02_fighter_reach_trip",
        "traj_07_wizard_conjurer",
        "traj_08_gnome_illusionist",
        "traj_09_druid_cave_ooze",
        "traj_12_alchemist_valet_potion_master",
    )
    by_id = {m.trajectory_id: m for m in TRAJECTORY_DEFINITIONS}
    checked = 0
    for tid in spot_ids:
        meta = by_id[tid]
        for lv in (1, 5, 12, 20):
            cp = meta.builder(lv, tiers[lv], cat)
            assert cp["z3_verification"]["status"] == "PROVEN_LEGAL", f"Live Z3 failed: {tid} L{lv}"
            assert cp["z3_verification"]["amf_no_gear_legal"] is True, f"Live AMF failed: {tid} L{lv}"
            checked += 1
    assert checked == 24
    print(f"PASS: test_live_z3_multi_tier_verification ({checked}/{checked} live Z3 + AMF PROVEN_LEGAL)")


def test_martial_caster_crossover_and_soft_caps() -> None:
    data = json.loads(OUT_JSON_PATH.read_text(encoding="utf-8"))
    cross = data["martial_vs_caster_crossover"]
    full_x = cross["crossovers"]["full_caster_vs_pure_martial"]
    arc_x = cross["crossovers"]["arcane_caster_vs_pure_martial"]

    # Pure martials lead at L1 across all regimes; full casters overtake and lead decisively at L20
    for rk in ("short_day", "normal_day", "grueling_crawl"):
        assert full_x[rk]["l1_gap_caster_minus_martial"] < -5.0
        assert full_x[rk]["l20_gap_caster_minus_martial"] > 5.0
        assert full_x[rk]["crossover_level"] is not None
        assert 10.0 <= full_x[rk]["crossover_level"] <= 19.0

        assert arc_x[rk]["l1_gap_caster_minus_martial"] < -12.0
        assert arc_x[rk]["l20_gap_caster_minus_martial"] > 2.0
        assert arc_x[rk]["crossover_level"] is not None
        assert 12.0 <= arc_x[rk]["crossover_level"] <= 19.5

    # Pacing law: longer adventuring days delay full-caster crossover
    assert full_x["short_day"]["crossover_level"] < full_x["normal_day"]["crossover_level"]
    assert full_x["normal_day"]["crossover_level"] < full_x["grueling_crawl"]["crossover_level"]

    # Soft caps and online levels
    by_id = {t["trajectory_id"]: t for t in data["trajectories"]}
    assert by_id["traj_01_fighter_greatsword_2h"]["online_level"] == 1
    assert by_id["traj_07_wizard_conjurer"]["online_level"] == 5
    assert by_id["traj_07_wizard_conjurer"]["early_game_drag"]["early_vs_l12_delta"] < -10.0
    assert by_id["traj_07_wizard_conjurer"]["soft_cap_detection"]["soft_cap_kind"] == "NONE"

    # Reach Trip Fighter must hit HARD_MECHANICAL_CAP with steep Trip lockdown drop
    trip = by_id["traj_02_fighter_reach_trip"]
    assert trip["soft_cap_detection"]["soft_cap_kind"] == "HARD_MECHANICAL_CAP"
    trip_l8 = next(c for c in trip["checkpoints"] if c["level"] == 8)["control_lockdown_rate"]
    trip_l20 = next(c for c in trip["checkpoints"] if c["level"] == 20)["control_lockdown_rate"]
    assert trip_l20 < trip_l8 * 0.45

    # Cave Ooze Druid melee cap mitigated by 9th-level casting -> climbs to L20 apex
    ooze = by_id["traj_09_druid_cave_ooze"]
    assert ooze["soft_cap_detection"]["soft_cap_kind"] == "MELEE_CAP_MITIGATED_BY_9TH_SPELLS"
    assert ooze["late_game_trajectory"]["peak_level"] == 20

    # Alchemist contrast: Valet Potion Master beats Paced Bomber at L12 via crafting leverage,
    # then tapers at L20 while 9th-level casters pull ahead
    alch = cross["alchemist_bomber_vs_valet_contrast"]
    assert alch["12"]["delta_valet_minus_bomber"] >= 8.0
    assert alch["12"]["valet_wealth_multiplier"] >= 1.75
    assert alch["20"]["valet_master_normal_pi"] < alch["12"]["valet_master_normal_pi"]
    print(
        "PASS: test_martial_caster_crossover_and_soft_caps "
        f"(Full Caster crossover: Short L{full_x['short_day']['crossover_level']} < "
        f"Normal L{full_x['normal_day']['crossover_level']} < Crawl L{full_x['grueling_crawl']['crossover_level']})"
    )


def test_tier_inversion_matrix_20_entries() -> None:
    data = json.loads(OUT_JSON_PATH.read_text(encoding="utf-8"))
    mat = data["tier_inversion_matrix"]
    entries = mat["entries"]
    assert mat["entry_count"] == 20 and len(entries) == 20
    assert mat["category_counts"]["spell"] >= 8
    assert mat["category_counts"]["feat"] >= 5
    assert mat["category_counts"]["item"] >= 5

    by_id = {e["id"]: e for e in entries}
    # Steep downward inversions
    for key in ("spell_sleep", "spell_color_spray", "feat_toughness", "item_wand_clw", "spell_silent_image"):
        e = by_id[key]
        assert e["inversion_pattern"] == "DOWNWARD_INVERSION", f"{key} pattern={e['inversion_pattern']}"
        assert e["net_active_shift"] <= -40.0, f"{key} shift={e['net_active_shift']}"

    assert by_id["spell_color_spray"]["tiers_by_level"]["1"] == "S"
    assert by_id["spell_color_spray"]["tiers_by_level"]["5"] == "F"
    assert by_id["spell_sleep"]["tiers_by_level"]["1"] == "S"
    assert by_id["spell_sleep"]["tiers_by_level"]["5"] == "F"
    assert by_id["feat_toughness"]["tiers_by_level"]["1"] == "S"
    assert by_id["feat_toughness"]["tiers_by_level"]["20"] == "D"
    assert by_id["item_wand_clw"]["tiers_by_level"]["5"] == "S"
    assert by_id["item_wand_clw"]["tiers_by_level"]["20"] == "D"

    # Steep upward inversions
    for key in ("feat_solid_shadows", "spell_alchemical_allocation", "spell_shadow_conjuration", "feat_rapid_shot", "item_headband_plus6", "spell_true_seeing"):
        e = by_id[key]
        assert e["inversion_pattern"] == "UPWARD_INVERSION", f"{key} pattern={e['inversion_pattern']}"
        assert e["net_active_shift"] >= 15.0, f"{key} shift={e['net_active_shift']}"
        assert e["tiers_by_level"]["20"] == "S"

    # Stable S-tier staples & mid-tier peaks
    for key in ("spell_haste", "spell_wall_of_stone", "spell_mind_blank", "feat_power_attack"):
        assert by_id[key]["inversion_pattern"] == "STABLE_APEX"
    for key in ("item_lesser_extend_rod", "item_boots_of_speed"):
        assert by_id[key]["inversion_pattern"] == "PEAK_MID_INVERSION"

    print("PASS: test_tier_inversion_matrix_20_entries (20/20 iconic spells, feats, items verified)")


def test_deterministic_recomputation_matches_artifact() -> None:
    """Verify live recomputation matches saved JSON artifact with zero drift."""
    fresh = run_career_curve_analysis(write_outputs=False)
    saved = json.loads(OUT_JSON_PATH.read_text(encoding="utf-8"))
    assert fresh["verification_summary"] == saved["verification_summary"]
    assert fresh["martial_vs_caster_crossover"] == saved["martial_vs_caster_crossover"]
    assert fresh["tier_inversion_matrix"] == saved["tier_inversion_matrix"]
    print("PASS: test_deterministic_recomputation_matches_artifact")


if __name__ == "__main__":
    test_outputs_schema_and_provenance()
    test_trajectories_non_trivial_scaling_and_role_coverage()
    test_live_z3_multi_tier_verification()
    test_martial_caster_crossover_and_soft_caps()
    test_tier_inversion_matrix_20_entries()
    test_deterministic_recomputation_matches_artifact()
    print("\nALL CAREER CURVES 1-TO-20 TESTS: 6/6 PASS")
