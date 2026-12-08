#!/usr/bin/env python3
"""Comprehensive regression tests for `pf1_sys/gm_encounter_tuner.py` and showcase outputs.

Run with:
  PYTHONPATH=. .venv/bin/python tests/test_gm_encounter_tuner.py
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pf1_sys.gm_encounter_tuner import (
    REPO_ROOT,
    CampaignPriorsCatalog,
    GMTargetZone,
    audit_party_against_ap,
    bestiary_cr_band_for_level,
    compile_verified_build_json_to_creatures,
    compute_zone_distance,
    discover_verified_build_files,
    evaluate_encounter_day,
    load_table_party,
    tune_encounter_day,
)
from pf1_sys.roguelike.encounter_director import EncounterDirector
from pf1_sys.rules_compiler import PF1SystemIndex


def _assert_no_original_book_verified_true(obj: Any, path: str = "root") -> None:
    if isinstance(obj, dict):
        if "original_book_verified" in obj:
            assert obj["original_book_verified"] is False, (
                f"Expected original_book_verified=False at {path}, got {obj['original_book_verified']!r}"
            )
        for k, v in obj.items():
            _assert_no_original_book_verified_true(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _assert_no_original_book_verified_true(item, f"{path}[{i}]")


def test_all_23_ap_priors_and_bestiary_priors_load() -> None:
    cat = CampaignPriorsCatalog()
    ap_keys = cat.list_ap_keys()
    assert len(ap_keys) == 23, f"Expected 23 AP/campaign priors (22 official + emerald_spire), got {len(ap_keys)}"

    # Verify alias normalization for official APs and human display names
    expected_aliases = {
        "rise_of_the_runelords": "rise_of_runelords",
        "Rise of the Runelords": "rise_of_runelords",
        "wrath_of_the_righteous": "wrath_righteous",
        "skull_and_shackles": "skull_shackles",
        "Skull & Shackles": "skull_shackles",
        "tyrants_grasp": "tyrants_grasp",
        "Tyrant's Grasp": "tyrants_grasp",
        "strange_aeons": "strange_aeons",
        "kingmaker": "kingmaker",
        "iron_gods": "iron_gods",
        "emerald_spire": "emerald_spire",
        "Emerald Spire Megadungeon": "emerald_spire",
    }
    for alias, canon in expected_aliases.items():
        got = cat.resolve_ap_key(alias)
        assert got == canon, f"Alias {alias!r} resolved to {got!r}, expected {canon!r}"

    # Verify all 23 APs return valid CR-banded offense & trigger profiles
    for k in ap_keys:
        prof = cat.get_ap_offense_profile(k, target_apl=10.0)
        assert prof["ap_key"] == k
        assert prof["attack_bonus_mean"] > 5.0
        assert prof["fort_dc_mean"] >= 12.0
        assert prof["ref_dc_mean"] >= 12.0
        assert prof["will_dc_mean"] >= 12.0
        assert len(prof["biome_tags"]) >= 1
        assert prof["original_book_verified"] is False

    # Verify 3,658 Bestiary priors loaded
    assert int(cat.bestiary_priors["schema_inspection"]["total_records"]) == 3658
    assert bestiary_cr_band_for_level(12.0) == "CR 9-12"
    assert bestiary_cr_band_for_level(14.0) == "CR 13-16"
    band_9_12 = cat.get_bestiary_band(12.0)
    assert band_9_12["count"] > 400
    print("PASS: test_all_23_ap_priors_and_bestiary_priors_load")


def test_flexible_party_loader_and_all_verified_builds() -> None:
    sys_index = PF1SystemIndex.load_or_build()
    bmap = discover_verified_build_files()
    unique_fps = sorted(set(bmap.values()))
    assert len(unique_fps) >= 40, f"Expected >= 40 verified builds across standard_30/entries/custom, got {len(unique_fps)}"

    for fp in unique_fps:
        sp, comp, info = compile_verified_build_json_to_creatures(fp)
        assert sp.hp >= 30, f"{fp.stem} parsed invalid HP {sp.hp}"
        assert sp.ac >= 12 and sp.touch_ac >= 10, f"{fp.stem} parsed invalid AC {sp.ac}/{sp.touch_ac}"
        assert info.original_book_verified is False

    # Spot-check key builds for high-fidelity conversion
    cleric_sp, _, _ = compile_verified_build_json_to_creatures(bmap["std_25_cleric_reach_buffer"])
    assert cleric_sp.melee_single is not None and cleric_sp.melee_single.atk >= 14, (
        f"Expected Reach Cleric +14 Longspear attack, got {cleric_sp.melee_single}"
    )
    assert cleric_sp.reach_sq == 2 and len(cleric_sp.heals) >= 2 and len(cleric_sp.buffs) >= 2

    ill_sp, _, ill_info = compile_verified_build_json_to_creatures(bmap["custom_01_gnome_illusionist_tactician"])
    assert ill_sp.size == "Small" and len(ill_sp.controls) >= 3 and len(ill_sp.terrains) >= 1 and ill_info.is_caster

    ooze_sp, ooze_comp, ooze_info = compile_verified_build_json_to_creatures(bmap["druid12_cave_ooze_shaper"])
    assert ooze_sp.ctype == "ooze" and ooze_sp.ac == 30 and ooze_sp.touch_ac == 22
    assert ooze_comp is not None and ooze_comp.dependent_kind == "animal_companion" and ooze_info.has_companion

    # Preset loading
    p_preset = load_table_party("role_balanced_4", level=10, sys_index=sys_index)
    assert p_preset.party_size == 4 and p_preset.effective_apl == 10.0 and p_preset.role_balance_score == 1.0

    # Mixed 3-PC and 8-PC loading (verified build IDs + custom spec tokens)
    p_3 = load_table_party(
        "std_01_fighter_greatsword_2h,std_25_cleric_reach_buffer,standard:Wizard:controller",
        level=12,
        sys_index=sys_index,
    )
    assert p_3.party_size == 3 and p_3.effective_apl == 11.0  # CRB p. 397 APL-1

    p_8 = load_table_party("balanced_8", level=10, sys_index=sys_index)
    assert p_8.party_size == 8 and p_8.effective_apl == 12.0  # CRB p. 397 APL+2

    # Enforce 3-8 PC bounds
    try:
        load_table_party("std_01_fighter_greatsword_2h,std_25_cleric_reach_buffer", level=12, sys_index=sys_index)
        raise AssertionError("Expected ValueError for <3 PCs")
    except ValueError:
        pass
    print("PASS: test_flexible_party_loader_and_all_verified_builds")


def test_ap_threat_vector_auditor_weak_link_flags() -> None:
    sys_index = PF1SystemIndex.load_or_build()
    cat = CampaignPriorsCatalog()

    # Party with intentional Will/Ref/Touch/SR weak links
    party = load_table_party(
        [
            "undertuned:Barbarian",  # Low Will & low AC/Touch AC
            "std_01_fighter_greatsword_2h",  # Low Ref/Will
            "std_26_cleric_caster_channeler",  # Low Ref/Touch
            "std_19_wizard_conjurer_controller",  # Low Fort
        ],
        level=12,
        sys_index=sys_index,
    )

    audit_sa = audit_party_against_ap(party, "strange_aeons", catalog=cat)
    assert audit_sa["ap_key"] == "strange_aeons"
    assert audit_sa["original_book_verified"] is False
    vectors_sa = {f["vector"] for f in audit_sa["weak_link_flags"]}
    assert "will_save" in vectors_sa, f"Expected will_save weak-link flag in Strange Aeons, got {vectors_sa}"
    assert "touch_ac" in vectors_sa, f"Expected touch_ac weak-link flag in Strange Aeons, got {vectors_sa}"
    # Verify undertuned Barbarian specifically gets flagged on Will saves in Strange Aeons
    barb_will_flags = [
        f for f in audit_sa["weak_link_flags"]
        if "barbarian" in f["member"].lower() and f["vector"] == "will_save"
    ]
    assert len(barb_will_flags) >= 1 and barb_will_flags[0]["fail_rate"] >= 0.50, (
        f"Expected Barbarian Will save flag >=50% fail in Strange Aeons, got {barb_will_flags}"
    )

    # Wrath of the Righteous has 57.3% SR prevalence -> check SR bypass flag fires for caster
    audit_wotr = audit_party_against_ap(party, "wrath_of_the_righteous", catalog=cat)
    assert audit_wotr["ap_threat_audit"] if "ap_threat_audit" in audit_wotr else True
    assert audit_wotr["ap_offense_benchmarks"]["sr_prevalence"] > 0.50
    vectors_wotr = {f["vector"] for f in audit_wotr["weak_link_flags"]}
    assert "sr_bypass" in vectors_wotr, f"Expected sr_bypass flag in Wrath of the Righteous, got {vectors_wotr}"
    print("PASS: test_ap_threat_vector_auditor_weak_link_flags")


def test_live_multi_encounter_evaluation_and_spotlight() -> None:
    sys_index = PF1SystemIndex.load_or_build()
    director = EncounterDirector(sys_index=sys_index)
    cat = CampaignPriorsCatalog()

    party = load_table_party(
        [
            "std_01_fighter_greatsword_2h",
            "std_25_cleric_reach_buffer",
            "std_10_urogue_twf_finesse",
            "custom_01_gnome_illusionist_tactician",
        ],
        level=12,
        sys_index=sys_index,
    )
    ev = evaluate_encounter_day(
        party,
        "skull_and_shackles",
        n_trials=2,
        seed=202633,
        catalog=cat,
        director=director,
        sys_index=sys_index,
    )
    assert ev["original_book_verified"] is False
    assert 0.0 <= ev["win_rate"] <= 1.0
    assert 0.0 <= ev["tpk_rate"] <= 1.0
    assert abs((ev["win_rate"] + ev["tpk_rate"]) - 1.0) < 1e-6
    assert 0.0 <= ev["cakewalk_rate"] <= 1.0
    assert 0.0 <= ev["mean_hp_attrition_pct"] <= 1.0
    assert ev["mean_rounds"] >= 1.0
    assert len(ev["per_encounter_slots"]) == 4
    assert len(ev["member_spotlight"]) == 4
    total_share = sum(m["spotlight_share"] for m in ev["member_spotlight"])
    assert abs(total_share - 1.0) < 0.01, f"Spotlight shares should sum to ~1.0, got {total_share}"
    # Verify Illusionist earned real control/buff actions via DecisionReceipts
    ill_spot = ev["member_spotlight"][3]
    assert ill_spot["control_support_actions"] > 0, f"Expected Gnome Illusionist control/buff actions > 0, got {ill_spot}"
    print("PASS: test_live_multi_encounter_evaluation_and_spotlight")


def test_automated_minimal_gm_rebalancer_directions() -> None:
    sys_index = PF1SystemIndex.load_or_build()
    director = EncounterDirector(sys_index=sys_index)
    cat = CampaignPriorsCatalog()
    target = GMTargetZone()

    # 1. Escalation path: Mixed Spotlight with Cave Ooze Druid Carry vs Strange Aeons
    carry_party = load_table_party(
        [
            "std_04_barbarian_invulnerable_rager",
            "std_10_urogue_twf_finesse",
            "std_26_cleric_caster_channeler",
            "druid12_cave_ooze_shaper",
        ],
        level=12,
        sys_index=sys_index,
    )
    rep_esc = tune_encounter_day(
        carry_party,
        "strange_aeons",
        target_zone=target,
        n_trials=4,
        seed=202622,
        catalog=cat,
        director=director,
        sys_index=sys_index,
    )
    assert rep_esc["after"]["zone_distance"] <= rep_esc["before"]["zone_distance"]
    _assert_no_original_book_verified_true(rep_esc)

    # 2. Dial-back path: Undertuned 4-PC party vs Tyrant's Grasp (high TPK risk at baseline)
    weak_party = load_table_party("undertuned_4", level=10, sys_index=sys_index)
    rep_dial = tune_encounter_day(
        weak_party,
        "tyrants_grasp",
        target_zone=target,
        n_trials=4,
        seed=202699,
        catalog=cat,
        director=director,
        sys_index=sys_index,
    )
    assert rep_dial["diagnosis"] == "TOO_LETHAL_TPK_RISK", f"Expected TOO_LETHAL_TPK_RISK for undertuned_4, got {rep_dial['diagnosis']}"
    assert rep_dial["after"]["tweak"]["direction"] == "dial_back"
    assert rep_dial["after"]["zone_distance"] <= rep_dial["before"]["zone_distance"]
    assert rep_dial["after"]["metrics"]["win_rate"] >= rep_dial["before"]["metrics"]["win_rate"]
    _assert_no_original_book_verified_true(rep_dial)
    print("PASS: test_automated_minimal_gm_rebalancer_directions")


def test_showcase_outputs_integrity_and_provenance() -> None:
    json_path = REPO_ROOT / "out" / "pf1_gm_encounter_tuner_showcase.json"
    md_path = REPO_ROOT / "out" / "pf1_gm_encounter_tuner_showcase.md"
    assert json_path.is_file(), f"Missing showcase JSON: {json_path}"
    assert md_path.is_file(), f"Missing showcase Markdown: {md_path}"

    data = json.loads(json_path.read_text(encoding="utf-8"))
    _assert_no_original_book_verified_true(data)
    assert data["original_book_verified"] is False
    assert data["ap_corpora_available"] == 23
    assert data["bestiary_priors_total_records"] == 3658
    assert len(data["scenarios"]) == 4

    expected_aps = {"rise_of_runelords", "strange_aeons", "skull_shackles", "tyrants_grasp"}
    found_aps = set()
    target = GMTargetZone(**data["target_zone"])

    for sc in data["scenarios"]:
        rep = sc["report"]
        found_aps.add(rep["ap_key"])
        assert rep["after"]["zone_distance"] <= rep["before"]["zone_distance"], (
            f"Scenario {sc['scenario_id']} worsened zone distance!"
        )
        assert rep["after"]["in_target_zone"] is True, (
            f"Scenario {sc['scenario_id']} did not land in target zone: {rep['after']['violations']}"
        )
        recomp_dist, _ = compute_zone_distance(rep["after"]["metrics"], target)
        assert recomp_dist == 0.0

    assert found_aps == expected_aps, f"Expected APs {expected_aps}, got {found_aps}"
    md_text = md_path.read_text(encoding="utf-8")
    assert "original_book_verified: false" in md_text
    assert "Rise of the Runelords" in md_text
    assert "Strange Aeons" in md_text
    assert "Skull & Shackles" in md_text
    assert "Tyrant's Grasp" in md_text
    print("PASS: test_showcase_outputs_integrity_and_provenance")


def main() -> int:
    test_all_23_ap_priors_and_bestiary_priors_load()
    test_flexible_party_loader_and_all_verified_builds()
    test_ap_threat_vector_auditor_weak_link_flags()
    test_live_multi_encounter_evaluation_and_spotlight()
    test_automated_minimal_gm_rebalancer_directions()
    test_showcase_outputs_integrity_and_provenance()
    print("ALL GM ENCOUNTER TUNER TESTS PASSED (6/6)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
