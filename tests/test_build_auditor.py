#!/usr/bin/env python3
"""Comprehensive tests for PF1e Build Auditor, Multi-Format Importers & Legality-Verified Upgrade Advisor."""
from __future__ import annotations

import copy
import json
import pathlib
import subprocess
import sys
import tempfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.build_auditor import (
    CUSTOM_GNOME_PATH,
    STANDARD_30_DIR,
    audit_build,
    detect_sheet_format,
    import_build_sheet,
    render_audit_markdown,
)
from pf1_sys.z3_legality_prover import PF1Catalog

_CAT = PF1Catalog()


def test_native_repo_audits() -> None:
    """Audit Standard Fighter, Standard Alchemist (Jingasa + Barkskin AoNA), Standard Druid (AoMF), and Gnome Illusionist."""
    # 1. Standard Fighter (Dual Belt 40k + Cloak +3 suboptimality)
    r_f = audit_build(STANDARD_30_DIR / "std_01_fighter_greatsword_2h.json", catalog=_CAT)
    assert r_f["original_book_verified"] is False
    assert r_f["source_format"] == "repo"
    assert r_f["legality"]["z3_legal"] is True
    assert r_f["legality"]["amf_no_gear_legal"] is True
    assert r_f["legality"]["point_buy"] == 20
    assert r_f["legality"]["wbl_ok"] is True and r_f["legality"]["single_item_half_wbl_ok"] is True
    f_codes = {f["code"] for f in r_f["bonus_ledger_and_traps"]["findings"]}
    assert "DUAL_BELT_LOW_CLOAK" in f_codes, f"Expected DUAL_BELT_LOW_CLOAK, got {f_codes}"
    assert "LOW_CLOAK_OF_RESISTANCE" in f_codes
    assert r_f["standard_30_benchmark"]["tactical_role"] == "frontliner"
    assert len(r_f["standard_30_benchmark"]["axis_benchmarks"]) == 6
    assert r_f["verified_upgrades"], "Expected Z3-verified upgrades for Standard Fighter"
    top_f = r_f["verified_upgrades"][0]
    assert top_f["z3_status"] == "PROVEN_LEGAL" and top_f["amf_no_gear_legal"] is True
    assert top_f["gp_delta"] == -8000 and top_f["normal_day_pi_delta"] > 1.0

    # 2. Standard Alchemist (Post-2016 Jingasa + Barkskin-shadowed AoNA + EitR PBS ordering)
    r_a = audit_build(STANDARD_30_DIR / "std_15_alchemist_standard_bomber.json", catalog=_CAT)
    assert r_a["original_book_verified"] is False
    assert r_a["legality"]["z3_legal"] is True
    a_codes = {f["code"] for f in r_a["bonus_ledger_and_traps"]["findings"]}
    assert "JINGASA_ERRATA_2016" in a_codes, f"Expected JINGASA_ERRATA_2016, got {a_codes}"
    assert "AONA_BARKSKIN_OVERLAP" in a_codes, f"Expected AONA_BARKSKIN_OVERLAP, got {a_codes}"
    wasted_sources = {w["source"] for w in r_a["bonus_ledger_and_traps"]["bonus_ledger_wasted"]}
    assert any("Jingasa" in s for s in wasted_sources), f"BonusLedger missed Jingasa overlap: {wasted_sources}"
    assert any("Amulet of Natural Armor" in s for s in wasted_sources), f"BonusLedger missed AoNA overlap: {wasted_sources}"
    assert r_a["verified_upgrades"], "Expected Z3-verified upgrades for Standard Alchemist"
    assert r_a["verified_upgrades"][0]["normal_day_pi_delta"] > 1.0

    # 3. Standard Druid (AoMF +1 base enhancement shadowed by Greater Magic Fang)
    r_d = audit_build(STANDARD_30_DIR / "std_27_druid_wildshape_companion.json", catalog=_CAT)
    assert r_d["original_book_verified"] is False
    assert r_d["legality"]["z3_legal"] is True
    d_codes = {f["code"] for f in r_d["bonus_ledger_and_traps"]["findings"]}
    assert "AOMF_GMF_OVERLAP" in d_codes, f"Expected AOMF_GMF_OVERLAP, got {d_codes}"
    assert "MISSING_BOOTS_OF_SPEED" not in d_codes, "Wild Shape Druid should be exempt from Boots of Speed recommendation"
    assert r_d["bonus_ledger_and_traps"]["boots_of_speed_exception"] is not None
    assert r_d["verified_upgrades"], "Expected Z3-verified AoMF upgrade for Standard Druid"
    assert any(u["gp_delta"] <= -2500 and u["normal_day_pi_delta"] >= 0.0 for u in r_d["verified_upgrades"])

    # 4. Custom Gnome Illusionist Tactician
    r_g = audit_build(CUSTOM_GNOME_PATH, catalog=_CAT)
    assert r_g["original_book_verified"] is False
    assert r_g["legality"]["z3_legal"] is True
    assert r_g["legality"]["amf_no_gear_legal"] is True
    assert r_g["standard_30_benchmark"]["tactical_role"] == "controller"
    assert r_g["bonus_ledger_and_traps"]["finding_count"] == 0
    assert r_g["eitr_comparison"]["raw_eitr_z3_status"] == "PROVEN_LEGAL"
    assert r_g["verified_upgrades"], "Expected Z3-verified upgrades for Gnome Illusionist"
    assert r_g["verified_upgrades"][0]["normal_day_pi_delta"] > 0.5

    # 5. Standard Unchained Rogue (Piranha Strike on 6d6 SA Rogue)
    r_u = audit_build(STANDARD_30_DIR / "std_10_urogue_twf_finesse.json", catalog=_CAT)
    u_codes = {f["code"] for f in r_u["bonus_ledger_and_traps"]["findings"]}
    assert "PIRANHA_STRIKE_HIGH_SA_ROGUE" in u_codes
    assert any(u["upgrade_id"] == "swap_piranha_strike_to_toughness" for u in r_u["verified_upgrades"])

    print("PASS: test_native_repo_audits (Fighter, Alchemist, Druid, Gnome Illusionist, Unchained Rogue)")


def test_foundry_actor_import_and_audit() -> None:
    """Import a synthetic Foundry VTT PF1e Actor JSON (including missing prices/feat levels and WBL traps) and Z3-verify."""
    foundry_actor = {
        "name": "Valeros of Foundry",
        "type": "character",
        "system": {
            "abilities": {
                "str": {"base": 18, "value": 21, "total": 27},
                "dex": {"base": 14, "value": 14, "total": 14},
                "con": {"base": 14, "value": 14, "total": 14},
                "int": {"base": 10, "value": 10, "total": 10},
                "wis": {"base": 12, "value": 12, "total": 12},
                "cha": {"base": 8, "value": 8, "total": 8},
            },
            "details": {
                "alignment": "neutral good",
                "level": {"value": 12},
            },
            "attributes": {
                "hp": {"max": 124, "value": 124},
                "ac": {"normal": {"total": 29}, "touch": {"total": 15}, "flatFooted": {"total": 27}},
                "savingThrows": {"fort": {"total": 12}, "ref": {"total": 8}, "will": {"total": 9}},
                "init": {"total": 8},
            },
            "skills": {
                "per": {"rank": 12},
                "int": {"rank": 12},
                "clm": {"rank": 6},
            },
        },
        "items": [
            {"name": "Human", "type": "race", "system": {}},
            {"name": "Fighter", "type": "class", "system": {"level": 12}},
            {"name": "Power Attack", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Weapon Focus", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Improved Initiative", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Weapon Specialization", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Iron Will", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Toughness", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Greater Weapon Focus", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Improved Critical", "type": "feat", "system": {"subType": "feat"}},
            {"name": "Reactionary", "type": "feat", "system": {"subType": "trait"}},
            {"name": "Indomitable Faith", "type": "feat", "system": {"subType": "trait"}},
            {"name": "Weapon Training (Heavy Blades)", "type": "feat", "system": {"subType": "classFeat"}},
            {"name": "+3 Greatsword", "type": "weapon", "system": {"equipped": True, "enh": 3, "price": 18350}},
            {"name": "+3 Full Plate", "type": "equipment", "system": {"equipped": True, "slot": "armor", "price": 10650, "armor": {"enh": 3}}},
            # Deliberately omit price on Belt +6 and Ring +3 so importer infers canonical costs and flags quadratic WBL cliffs!
            {"name": "Belt of Giant Strength +6", "type": "equipment", "system": {"equipped": True, "slot": "belt"}},
            {"name": "Ring of Protection +3", "type": "equipment", "system": {"equipped": True, "slot": "ring"}},
            {"name": "Cloak of Resistance +2", "type": "equipment", "system": {"equipped": True, "slot": "shoulders", "price": 4000}},
            {"name": "Backup Dagger", "type": "weapon", "system": {"equipped": False, "price": 2}},
        ],
    }

    assert detect_sheet_format(foundry_actor) == "foundry"
    rep = audit_build(foundry_actor, fmt="auto", catalog=_CAT)
    assert rep["original_book_verified"] is False
    assert rep["source_format"] == "foundry"
    assert rep["legality"]["z3_legal"] is True, f"Foundry Z3 failed: {rep['legality']['unsat_details']}"
    assert rep["legality"]["amf_no_gear_legal"] is True
    assert rep["legality"]["computed_bab"] == 12
    assert rep["legality"]["point_buy"] == 20
    assert any("Skipped unequipped Foundry item" in d for d in rep["import_diagnostics"])
    assert any("Inferred canonical cost" in d for d in rep["import_diagnostics"])

    # Should catch Belt +6 cliff, Ring +3 cliff, low Cloak (+2), and missing Boots of Speed!
    codes = {f["code"] for f in rep["bonus_ledger_and_traps"]["findings"]}
    assert "QUADRATIC_WBL_BELT_PLUS6" in codes, f"Missing QUADRATIC_WBL_BELT_PLUS6 in {codes}"
    assert "QUADRATIC_WBL_RING_PLUS3" in codes, f"Missing QUADRATIC_WBL_RING_PLUS3 in {codes}"
    assert "LOW_CLOAK_OF_RESISTANCE" in codes
    assert "MISSING_BOOTS_OF_SPEED" in codes

    # Should propose concrete Z3-verified upgrades with positive PI delta!
    assert rep["verified_upgrades"], "Expected Z3-verified upgrades for Foundry Fighter"
    assert any(u["normal_day_pi_delta"] > 1.0 and u["z3_status"] == "PROVEN_LEGAL" for u in rep["verified_upgrades"])

    # Markdown rendering should include original_book_verified: false
    md = render_audit_markdown(rep)
    assert "original_book_verified: false" in md
    assert "Valeros of Foundry" in md
    print("PASS: test_foundry_actor_import_and_audit")


def test_pathbuilder_import_and_audit() -> None:
    """Import a synthetic Pathbuilder-style JSON export with Barkskin + AoNA overlap & one-shot potions and Z3-verify."""
    pb_sheet = {
        "success": True,
        "build": {
            "name": "Harsk Pathbuilder",
            "race": "Elf",
            "alignment": "CG",
            "class": "Ranger",
            "level": 12,
            "abilities": {
                "str": 14,
                "dex": 24,  # 18 base (with Elf +2) + 2 bumps + 4 Belt = 24
                "con": 12,
                "int": 12,
                "wis": 14,
                "cha": 8,
            },
            "abilities_include_gear": True,
            "feats": [
                ["Point-Blank Shot", "Combat", 1],
                ["Rapid Shot", "Ranger Style", 2],
                ["Precise Shot", "Combat", 3],
                ["Deadly Aim", "Combat", 5],
                ["Manyshot", "Ranger Style", 6],
                ["Clustered Shots", "Combat", 7],
                ["Iron Will", "General", 9],
                ["Weapon Focus", "Ranger Style", 10],
                ["Improved Precise Shot", "Combat", 11],
            ],
            "traits": ["Reactionary", "Indomitable Faith"],
            "skills": {"Perception": 12, "Stealth": 12, "Survival": 12},
            "equipment": [
                ["+3 Adaptive Composite Longbow", 1, 19400],
                ["+3 Mithral Breastplate", 1, 13200],
                ["Belt of Incredible Dexterity +4", 1, 16000],
                ["Cloak of Resistance +3", 1, 9000],
                ["Ring of Protection +2", 1, 8000],
                ["Amulet of Natural Armor +2", 1, 8000],
                ["Potion of Displacement", 6, 750],
                ["Potion of Haste", 6, 750],
                ["Handy Haversack", 1, 2000],
            ],
        },
    }

    assert detect_sheet_format(pb_sheet) == "pathbuilder"
    rep = audit_build(pb_sheet, fmt="auto", catalog=_CAT)
    assert rep["original_book_verified"] is False
    assert rep["source_format"] == "pathbuilder"
    assert rep["legality"]["z3_legal"] is True, f"Pathbuilder Z3 failed: {rep['legality']['unsat_details']}"
    assert rep["legality"]["amf_no_gear_legal"] is True
    assert rep["legality"]["computed_bab"] == 12

    # Catch Barkskin/AoNA overlap + One-shot combat potion gold-bleed trap + Low Cloak + Missing Boots of Speed!
    codes = {f["code"] for f in rep["bonus_ledger_and_traps"]["findings"]}
    assert "AONA_BARKSKIN_OVERLAP" in codes, f"Missing AONA_BARKSKIN_OVERLAP in {codes}"
    assert "ONE_SHOT_POTION_GOLD_BLEED" in codes, f"Missing ONE_SHOT_POTION_GOLD_BLEED in {codes}"
    assert "LOW_CLOAK_OF_RESISTANCE" in codes
    assert "MISSING_BOOTS_OF_SPEED" in codes

    # EitR comparison should catch Deadly Aim AND inverted Point-Blank Shot ordering!
    eitr = rep["eitr_comparison"]
    assert eitr["raw_eitr_z3_status"] == "PROVEN_ILLEGAL_UNSAT"
    assert eitr["migrated_eitr_z3_status"] == "PROVEN_LEGAL"
    assert any(x["feat"] == "Deadly Aim" for x in eitr["removed_tax_feats"])
    assert eitr["pbs_ordering_inverted"] is True
    assert eitr["freed_feat_slots"] >= 1

    # Legality-verified upgrades should produce valid positive / cost-saving prescriptions
    assert rep["verified_upgrades"], "Expected verified upgrades for Pathbuilder Ranger"
    assert any(u["z3_status"] == "PROVEN_LEGAL" and (u["normal_day_pi_delta"] > 0 or u["gp_delta"] < 0) for u in rep["verified_upgrades"])
    print("PASS: test_pathbuilder_import_and_audit")


def test_illegal_sheet_catches_exact_z3_unsat_axioms() -> None:
    """Intentional RAW-illegal sheets must fail with exact Z3 unsat_axioms (alignment, 3 rings, half-WBL, AMF)."""
    # Case 1a: Paladin 6 / Barbarian 6 impossible alignment (A_ALIGN_01)
    bad_align = json.loads((STANDARD_30_DIR / "std_01_fighter_greatsword_2h.json").read_text(encoding="utf-8"))
    bad_align["build_id"] = "test_illegal_paladin_barbarian"
    bad_align["name"] = "Illegal Paladin-Barbarian Alignment Clash"
    bad_align["class_levels"] = {"class:paladin": 6, "class:barbarian": 6}
    bad_align["alignment"] = "LG"
    bad_align["feats_by_level"] = [{"level": 1, "feat": "Power Attack", "purpose": "test"}]
    bad_align["combat_routine"] = None
    bad_align["items"] = [
        {"name": "Cloak of Resistance +3", "slot": "shoulders", "cost_gp": 9000},
    ]
    bad_align["gear_ability_bonuses"] = {}

    rep_a = audit_build(bad_align, catalog=_CAT)
    assert rep_a["legality"]["z3_legal"] is False
    assert rep_a["legality"]["z3_status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_ALIGN_01" in set(rep_a["legality"]["unsat_axioms"]), f"Expected A_ALIGN_01 in {rep_a['legality']['unsat_axioms']}"
    assert rep_a["verified_upgrades"] == [], "Illegal build must not emit unverified upgrades"

    # Case 1b: 3 Rings (A_SLOT_01) + >50% WBL single item (A_WBL_01)
    bad_gear = json.loads((STANDARD_30_DIR / "std_01_fighter_greatsword_2h.json").read_text(encoding="utf-8"))
    bad_gear["build_id"] = "test_illegal_rings_and_half_wbl"
    bad_gear["name"] = "Illegal Three-Ring Over-Half-WBL Fighter"
    bad_gear["items"] = [
        {"name": "Belt of Physical Perfection +4", "slot": "belt", "cost_gp": 64000, "ability_bonuses": {"str": 4, "dex": 4, "con": 4}},
        {"name": "Ring of Protection +2", "slot": "ring", "cost_gp": 8000},
        {"name": "Ring of Sustenance", "slot": "ring", "cost_gp": 2500},
        {"name": "Ring of Feather Falling", "slot": "ring", "cost_gp": 2200},
    ]
    bad_gear["gear_ability_bonuses"] = {"str": 4, "dex": 4, "con": 4}
    bad_gear["single_item_half_wbl_cap"] = True

    rep_g = audit_build(bad_gear, catalog=_CAT)
    leg_g = rep_g["legality"]
    assert leg_g["z3_legal"] is False
    assert leg_g["single_item_half_wbl_ok"] is False
    unsat_g = set(leg_g["unsat_axioms"])
    assert "A_SLOT_01" in unsat_g, f"Expected A_SLOT_01 in {unsat_g}"
    assert "A_WBL_01" in unsat_g, f"Expected A_WBL_01 in {unsat_g}"

    # Case 2: Gear-dependent feat prerequisite (passes with Belt +4, fails AMF no-gear with A_FEAT_04!)
    amf_trap = json.loads((STANDARD_30_DIR / "std_14_inquisitor_archer_bane.json").read_text(encoding="utf-8"))
    amf_trap["build_id"] = "test_amf_manyshot_trap"
    amf_trap["base_abilities"]["dex"] = 14  # With 2 bumps -> 16 (< 17 for Manyshot without Belt +4!)
    amf_trap["level_up_bumps"] = {"level_4": "dex", "level_8": "dex", "level_12": "wis"}
    rep_amf = audit_build(amf_trap, catalog=_CAT)
    assert rep_amf["legality"]["z3_legal"] is True, "Should be legal with Belt of Incredible Dexterity +4"
    assert rep_amf["legality"]["amf_no_gear_legal"] is False, "Must fail AMF no-gear check for Manyshot Dex 17"
    assert "A_FEAT_04" in rep_amf["legality"]["amf_unsat_axioms"], f"Expected A_FEAT_04 in {rep_amf['legality']['amf_unsat_axioms']}"
    print("PASS: test_illegal_sheet_catches_exact_z3_unsat_axioms")


def test_eitr_comparison_flags_all_tax_families() -> None:
    """Verify EitR 2021 comparison flags Power Attack, Deadly Aim, Weapon Finesse, Combat Expertise, Mobility, and PBS ordering."""
    # Power Attack + Combat Expertise + Improved Trip -> Deft Maneuvers, 2 freed slots
    r_trip = audit_build(STANDARD_30_DIR / "std_02_fighter_reach_trip.json", compare_eitr=True, catalog=_CAT)
    ei2 = r_trip["eitr_comparison"]
    assert ei2["raw_eitr_z3_status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_EITR_01" in ei2["raw_eitr_unsat_axioms"]
    assert ei2["migrated_eitr_z3_status"] == "PROVEN_LEGAL"
    rem2 = {x["feat"] for x in ei2["removed_tax_feats"]}
    assert {"Combat Expertise", "Power Attack"}.issubset(rem2)
    assert any(c["from_feat"] == "Improved Trip" and c["to_feat"] == "Deft Maneuvers" for c in ei2["converted_feats"])
    assert ei2["freed_feat_slots"] == 2
    assert len(ei2["verified_fill_suggestions"]) >= 1

    # Weapon Finesse on Magus -> 1 freed slot
    r_mag = audit_build(STANDARD_30_DIR / "std_13_magus_shocking_scimitar.json", compare_eitr=True, catalog=_CAT)
    ei13 = r_mag["eitr_comparison"]
    assert any(x["feat"] == "Weapon Finesse" for x in ei13["removed_tax_feats"])
    assert ei13["freed_feat_slots"] == 1
    assert ei13["migrated_eitr_z3_status"] == "PROVEN_LEGAL"

    # Mobility + Power Attack on Unchained Monk (already owns Dodge!) -> 2 freed slots
    r_monk = audit_build(STANDARD_30_DIR / "std_11_umonk_flying_kick_striker.json", compare_eitr=True, catalog=_CAT)
    ei11 = r_monk["eitr_comparison"]
    rem11 = {x["feat"] for x in ei11["removed_tax_feats"]}
    assert {"Power Attack", "Mobility"}.issubset(rem11)
    assert ei11["freed_feat_slots"] == 2
    assert ei11["migrated_eitr_z3_status"] == "PROVEN_LEGAL"

    # Deadly Aim + Power Attack + inverted Point-Blank Shot ordering on Switch-Hitter Ranger
    r_rng = audit_build(STANDARD_30_DIR / "std_07_ranger_switch_hitter.json", compare_eitr=True, catalog=_CAT)
    ei7 = r_rng["eitr_comparison"]
    rem7 = {x["feat"] for x in ei7["removed_tax_feats"]}
    assert {"Power Attack", "Deadly Aim"}.issubset(rem7)
    assert ei7["pbs_ordering_inverted"] is True
    assert ei7["freed_feat_slots"] == 2 and ei7["optional_freed_slots"] == 1
    assert ei7["migrated_eitr_z3_status"] == "PROVEN_LEGAL"

    # Cavalier companion feat migration under EitR Appendix III
    r_cav = audit_build(STANDARD_30_DIR / "std_06_cavalier_gendarme_charger.json", compare_eitr=True, catalog=_CAT)
    ei6 = r_cav["eitr_comparison"]
    assert ei6["migrated_eitr_z3_status"] == "PROVEN_LEGAL"
    assert ei6["companion_freed_feat_slots"] == 1
    print("PASS: test_eitr_comparison_flags_all_tax_families")


def test_lean_kernel_and_cli_and_report() -> None:
    """Verify optional Lean 4 v1.3.0 certification, single-sheet CLI, and 31-sheet report invariants."""
    # Live Lean 4 check on Gnome Illusionist
    r_lean = audit_build(CUSTOM_GNOME_PATH, check_lean=True, compare_eitr=False, catalog=_CAT)
    assert r_lean["legality"]["z3_legal"] is True
    assert r_lean["legality"]["lean_checked"] is True
    assert r_lean["legality"]["lean_kernel_verified"] is True, f"Lean failed: {r_lean['legality'].get('lean_kernel_message')}"

    # Verify generated 31-sheet report on disk
    report_path = REPO_ROOT / "out" / "pf1_standard_30_audit_report.md"
    assert report_path.exists(), f"Missing {report_path}"
    md_text = report_path.read_text(encoding="utf-8")
    assert "original_book_verified: false" in md_text
    assert "Sheets Audited:** `31`" in md_text
    assert "std_01_fighter_greatsword_2h" in md_text
    assert "std_15_alchemist_standard_bomber" in md_text
    assert "std_27_druid_wildshape_companion" in md_text
    assert "custom_01_gnome_illusionist_tactician" in md_text
    assert "JINGASA_ERRATA_2016" in md_text
    assert "AOMF_GMF_OVERLAP" in md_text

    # Smoke-test CLI single-sheet JSON + Markdown export
    with tempfile.TemporaryDirectory() as td:
        jp = pathlib.Path(td) / "audit.json"
        mp = pathlib.Path(td) / "audit.md"
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "audit_build_cli.py"),
                str(CUSTOM_GNOME_PATH),
                "--json-out", str(jp),
                "--md-out", str(mp),
                "--quiet",
                "--strict-legal",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"CLI failed: {proc.stderr}"
        jdata = json.loads(jp.read_text(encoding="utf-8"))
        assert jdata["original_book_verified"] is False
        assert jdata["legality"]["z3_legal"] is True
        assert "original_book_verified: false" in mp.read_text(encoding="utf-8")
    print("PASS: test_lean_kernel_and_cli_and_report")


if __name__ == "__main__":
    test_native_repo_audits()
    test_foundry_actor_import_and_audit()
    test_pathbuilder_import_and_audit()
    test_illegal_sheet_catches_exact_z3_unsat_axioms()
    test_eitr_comparison_flags_all_tax_families()
    test_lean_kernel_and_cli_and_report()
    print("\nALL BUILD AUDITOR TESTS: 6/6 PASS")
