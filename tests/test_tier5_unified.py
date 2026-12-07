#!/usr/bin/env python3
"""Unified Tier 5 / Rules-IR v3.2.0 Test Suite:
- Group 1: `test_rules_ir_v30_manifest_and_exports`
  Verifies `dataset/pf1_ir_v1/manifest.json`, `z3_lean_axioms.json`, and the
  exported Artemis JSONL datasets (`artemis_bestiary_structured.jsonl`,
  `artemis_delta_items.jsonl`, `artemis_delta_spells.jsonl`).
- Group 2: `test_artemis_3658_bestiary_priors`
  Verifies `out/pf1_artemis_3658_bestiary_priors.json`.
- Group 3: `test_artemis_2783_delta_items_summary`
  Verifies `out/pf1_artemis_delta_items_summary.json`.
- Group 4: `test_all22_official_aps_plus_emerald_spire`
  Verifies `out/pf1_all23_ap_campaign_priors_report.json`.
- Group 5: `test_z3_3069_spells_and_80_traps`
  Verifies `PF1Catalog` (>= 3069 spells), `Legal_18`, `Trap_79`, `Trap_80`, and
  `out/pf1_z3_lean_proof_report.json` (`20/20` legal, `95/95` traps).
- Group 6: `test_live_sim_tier4_combat_hooks`
  Exercises live `BattleMap` + `run_battle_v2` + Tier 4 runtime combat hooks:
  Shadow Disbelief, Psychic Emotion block + Center Self, Kineticist Burn +
  Blast, Mythic Reactive Surge + Amazing Initiative (`is_spell=True` rejected) +
  Hard to Kill, Rage Cycling, and Early Firearm Touch AC / Full AC / Broken
  Misfire Explosion.
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, List, Set

import numpy as np

from engine.belief import BeliefBoardV2
from engine.mythic_and_pools import FirearmSpec, MythicProfile, ResourcePoolState
from engine.occult_kineticist import KineticistState
from engine.sim import (
    Tier4CombatConfig,
    _apply_damage_and_emit,
    attach_tier4_config,
    resolve_live_amazing_initiative,
    resolve_live_firearm_attack,
    resolve_live_psychic_cast,
    resolve_live_rage_cycle,
    resolve_live_shadow_cast,
    run_battle_v2,
    try_mythic_reactive_surge,
)
from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController
from engine.types import AoESpec, AttackSpec, CreatureV2, UnitV2
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    MythicClaim,
    OccultClaim,
    PF1Catalog,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
IR_DIR = ROOT / "dataset" / "pf1_ir_v1"
OUT_DIR = ROOT / "out"


def test_rules_ir_v30_manifest_and_exports() -> None:
    manifest = json.loads((IR_DIR / "manifest.json").read_text(encoding="utf-8"))
    axioms_doc = json.loads((IR_DIR / "z3_lean_axioms.json").read_text(encoding="utf-8"))

    assert manifest["version"] >= "3.3.0"
    counts = manifest["counts"]
    assert counts["total_active_ir_records"] >= 20484
    assert counts["rejected_records"] == 0
    assert counts["items_deferred_queue"] == 0

    fv = manifest["formal_verification"]
    assert fv["lean4_theorems"] >= 168
    assert fv["lean4_sorry_axioms"] == 0
    assert fv["z3_tracked_axioms"] >= 50
    assert fv["z3_catalog_spells"] >= 3069

    assert axioms_doc["version"] >= "3.3.0"
    assert axioms_doc["z3_tracked_axioms"] >= 50
    assert len(axioms_doc["axioms"]) == axioms_doc["z3_tracked_axioms"]
    assert axioms_doc["z3_catalog_spells"] >= 3069
    assert axioms_doc["z3_verification_suite"]["legal_builds_passed"].split("/")[0] == axioms_doc["z3_verification_suite"]["legal_builds_passed"].split("/")[1]
    assert axioms_doc["z3_verification_suite"]["trap_builds_caught"].split("/")[0] == axioms_doc["z3_verification_suite"]["trap_builds_caught"].split("/")[1]

    expected_jsonl = [
        ("artemis_bestiary_structured.jsonl", 3658),
        ("artemis_delta_items.jsonl", 2783),
        ("artemis_delta_spells.jsonl", 164),
    ]
    for filename, expected_count in expected_jsonl:
        path = IR_DIR / filename
        assert path.exists(), f"Missing exported dataset file: {path}"
        raw_lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(raw_lines) == expected_count, (
            f"{filename}: expected {expected_count} lines, got {len(raw_lines)}"
        )
        for idx, line in enumerate(raw_lines):
            rec = json.loads(line)
            assert rec.get("original_book_verified") is False, (
                f"{filename} line {idx} missing original_book_verified == False"
            )


def test_artemis_3658_bestiary_priors() -> None:
    report = json.loads((OUT_DIR / "pf1_artemis_3658_bestiary_priors.json").read_text(encoding="utf-8"))
    assert report["original_book_verified"] is False
    assert report["schema_inspection"]["total_records"] == 3658
    assert report["normalized_jsonl"]["record_count"] == 3658
    assert report["overall"]["count"] == 3658

    cr_bands = report["cr_bands"]
    assert cr_bands["CR 21+"]["ac"]["mean"] > 40.0
    assert cr_bands["CR 21+"]["sr_prevalence"] > 0.85

    ordered_bands = ["CR 1-4", "CR 5-8", "CR 9-12", "CR 13-16", "CR 17-20"]
    gaps = [cr_bands[b]["ac_touch_gap"]["mean"] for b in ordered_bands]
    for prev_b, next_b, prev_g, next_g in zip(ordered_bands, ordered_bands[1:], gaps, gaps[1:]):
        assert next_g > prev_g, (
            f"Expected monotonic AC-Touch gap rise: {prev_b}={prev_g} vs {next_b}={next_g}"
        )

    vs_b = report["vs_bestiaries_1_6_1750"]
    assert len(vs_b["overall_shifts"]) > 0
    assert len(vs_b["cr_band_ac_and_sr_shifts"]) > 0
    assert len(vs_b["trigger_prevalence_shifts"]) > 0


def test_artemis_2783_delta_items_summary() -> None:
    summary = json.loads((OUT_DIR / "pf1_artemis_delta_items_summary.json").read_text(encoding="utf-8"))
    assert summary["original_book_verified"] is False

    counts = summary["counts"]
    assert counts["total_artemis_items"] == 7104
    assert counts["total_delta_items_exported"] == 2783
    assert counts["unique_ids_exported"] == 2783

    cats = summary["breakdown_by_item_category"]
    assert cats["Wondrous Items"] >= 500
    assert cats["Rods"] >= 150
    assert cats["Ioun Stones"] >= 140
    assert cats["Melee Weapon Qualities"] >= 160


def test_all22_official_aps_plus_emerald_spire() -> None:
    report = json.loads((OUT_DIR / "pf1_all23_ap_campaign_priors_report.json").read_text(encoding="utf-8"))
    assert report["original_book_verified"] is False
    assert report["statblock_unit"] == "unique_printed_statblocks_per_ap_not_encounter_weighted"

    totals = report["summary_totals"]
    assert totals["official_ap_folders_scanned"] == 22
    assert len(report["adventure_paths"]) == 22
    assert report["readme_listed_megadungeon_emerald_spire"]["statblock_count"] == 48
    assert totals["official_ap_total_statblocks"] >= 2900
    assert totals["official_plus_emerald_spire_statblocks"] >= 2900
    assert totals["total_official_ap_flip_events"] >= 60

    aps = report["adventure_paths"]
    metrics = report["extremes_and_rankings"]["metrics"]

    # Wrath of the Righteous: highest SR (> 0.50) and highest mean Will (> 11.5)
    assert metrics["sr_prevalence"]["highest"]["ap_key"] == "wrath_righteous"
    assert metrics["will_mean"]["highest"]["ap_key"] == "wrath_righteous"
    wrath_def = aps["wrath_righteous"]["combat_defense_summary"]
    assert wrath_def["sr_prevalence"] > 0.50
    assert wrath_def["will_mean"] > 11.5

    # Skull & Shackles: lowest AP mean Will (< 6.0)
    assert metrics["will_mean"]["lowest"]["ap_key"] == "skull_shackles"
    skull_def = aps["skull_shackles"]["combat_defense_summary"]
    assert skull_def["will_mean"] < 6.0

    # Giantslayer: mean Touch AC < 12.0 and AC-Touch gap > 10.5
    giant_def = aps["giantslayer"]["combat_defense_summary"]
    assert giant_def["touch_ac_mean"] < 12.0
    assert giant_def["ac_touch_gap_mean"] > 10.5


def test_z3_3069_spells_and_80_traps() -> None:
    catalog = PF1Catalog()
    assert len(catalog.spells) >= 3069

    # Legal_18: Artemis Delta Spells on Psychic + Cleric
    legal_18 = BuildSpec(
        name="Legal_18_ArtemisDeltaSpell_Psychic_And_Cleric",
        level=5,
        class_levels={"class:cleric": 3, "class:psychic": 2},
        alignment="NG",
        base_abilities={"str": 10, "dex": 12, "con": 14, "int": 16, "wis": 16, "cha": 10},
        spells_cast=[
            ("class:cleric", "Admonishing Ray"),
            ("class:psychic", "Abjuring Step"),
        ],
    )
    res_l18 = verify_build_z3(legal_18, catalog, check_lean=False)
    assert res_l18["status"] == "PROVEN_LEGAL", f"Legal_18 failed: {res_l18.get('unsat_core')}"

    # Trap_79: Artemis Delta Spell on wrong class -> A_SPELL_01
    trap_79 = BuildSpec(
        name="Trap_79_SPELL01_ArtemisDeltaSpell_WrongClass",
        level=7,
        class_levels={"class:wizard": 7},
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
        spells_cast=[("class:wizard", "Armor of Darkness")],
    )
    res_t79 = verify_build_z3(trap_79, catalog, check_lean=False)
    core_t79: Set[str] = {c["axiom_id"] for c in res_t79.get("unsat_core", [])}
    assert res_t79["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_SPELL_01" in core_t79, f"Expected A_SPELL_01 in {core_t79}"

    # Trap_80: Kineticist over daily burn cap + Mythic Tier 11 -> A_MYTHIC_01 in core
    trap_80 = BuildSpec(
        name="Trap_80_OCCULT01_Kineticist20_OverDailyBurnCap_And_MythicTier11",
        level=20,
        class_levels={"class:kineticist": 20},
        base_abilities={"str": 10, "dex": 16, "con": 20, "int": 10, "wis": 12, "cha": 10},
        occult_claim=OccultClaim(
            is_kineticist=True,
            kineticist_level=20,
            con_mod=5,
            burn_this_round=7,
            total_burn_today=8,
            claimed_nonlethal_burn=160,
        ),
        mythic_claim=MythicClaim(mythic_tier=11),
    )
    res_t80 = verify_build_z3(trap_80, catalog, check_lean=False)
    core_t80: Set[str] = {c["axiom_id"] for c in res_t80.get("unsat_core", [])}
    assert res_t80["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_MYTHIC_01" in core_t80, f"Expected A_MYTHIC_01 in {core_t80}"

    # Verify 100% legal + 100% trap catch report from prover suite (>= 20 legal, >= 115 traps)
    proof_report = json.loads((OUT_DIR / "pf1_z3_lean_proof_report.json").read_text(encoding="utf-8"))
    assert proof_report["legal_total"] >= 20
    assert proof_report["legal_passed_z3_and_lean"] == proof_report["legal_total"]
    assert proof_report["traps_total"] >= 115
    assert proof_report["traps_caught_with_exact_axiom"] == proof_report["traps_total"]


def test_live_sim_tier4_combat_hooks() -> None:
    # ------------------------------------------------------------------
    # Part A: Multi-round live BattleMap simulation via run_battle_v2
    # ------------------------------------------------------------------
    shadow_caster = CreatureV2(
        name="ShadowCaster",
        cr=9.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=95,
        ac=20,
        touch_ac=14,
        fort=6,
        ref=7,
        will=9,
        cmd=18,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        int_val=20,
        aoes=(
            AoESpec(
                name="Shadow Evocation",
                shape="burst",
                radius_sq=2,
                range_sq=10,
                dmg=28.0,
                dmg_type="fire",
                dc=19,
                save_type="ref",
                half_on_save=True,
                is_spell=True,
                subject_to_sr=False,
                uses=3,
                spell_level=5,
            ),
        ),
    )

    psychic_shaken = CreatureV2(
        name="PsychicShaken",
        cr=8.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=85,
        ac=19,
        touch_ac=13,
        fort=6,
        ref=6,
        will=9,
        cmd=17,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        int_val=20,
        aoes=(
            AoESpec(
                name="Mind Thrust Blast",
                shape="burst",
                radius_sq=2,
                range_sq=8,
                dmg=30.0,
                dmg_type="force",
                dc=19,
                save_type="will",
                half_on_save=True,
                is_spell=True,
                subject_to_sr=False,
                uses=3,
                spell_level=3,
            ),
        ),
    )

    psychic_centered = CreatureV2(
        name="PsychicCentered",
        cr=8.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=85,
        ac=19,
        touch_ac=13,
        fort=6,
        ref=6,
        will=9,
        cmd=17,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        int_val=20,
        aoes=(
            AoESpec(
                name="Synaptic Pulse",
                shape="burst",
                radius_sq=2,
                range_sq=8,
                dmg=24.0,
                dmg_type="force",
                dc=18,
                save_type="will",
                half_on_save=True,
                is_spell=True,
                subject_to_sr=False,
                uses=3,
                spell_level=3,
            ),
        ),
    )

    kineticist = CreatureV2(
        name="KineticistPyro",
        cr=10.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=120,
        ac=22,
        touch_ac=15,
        fort=10,
        ref=9,
        will=6,
        cmd=20,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        ranged_single=AttackSpec(
            name="Blue Flame Blast", atk=14, dmg=30.0, dmg_type="fire", is_touch=True
        ),
        ranged_range_sq=10,
    )

    mythic_gunslinger = CreatureV2(
        name="MythicGunslinger",
        cr=10.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=130,
        ac=23,
        touch_ac=16,
        fort=9,
        ref=11,
        will=7,
        cmd=23,
        init_mod=6,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec(name="Bayonet", atk=14, dmg=12.0, dmg_type="piercing"),
        ranged_single=AttackSpec(
            name="Pistol +1", atk=16, dmg=14.0, dmg_type="piercing", is_touch=True
        ),
        ranged_range_sq=10,
    )

    iron_brute = CreatureV2(
        name="IronBruteA",
        cr=9.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=180,
        ac=26,
        touch_ac=10,
        fort=12,
        ref=5,
        will=6,
        cmd=25,
        init_mod=1,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec(name="Greataxe", atk=15, dmg=22.0, dmg_type="slashing"),
        melee_full=(
            AttackSpec(name="Greataxe 1", atk=15, dmg=22.0, dmg_type="slashing"),
            AttackSpec(name="Greataxe 2", atk=10, dmg=22.0, dmg_type="slashing"),
        ),
    )

    iron_brute_2 = CreatureV2(
        name="IronBruteB",
        cr=9.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=180,
        ac=26,
        touch_ac=10,
        fort=12,
        ref=5,
        will=6,
        cmd=25,
        init_mod=1,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec(name="Heavy Flail", atk=15, dmg=20.0, dmg_type="bludgeoning"),
    )

    team0_t4 = [
        Tier4CombatConfig(
            shadow_spell_spec={"spell_key": "shadow_evocation", "spell_focus_bonus": 2},
        ),
        Tier4CombatConfig(
            is_psychic_caster=True,
            psychic_center_self=True,
            psychic_has_thought_component=True,
            psychic_has_emotion_component=True,
            initial_conditions=("shaken",),
        ),
        Tier4CombatConfig(
            is_psychic_caster=True,
            psychic_center_self=True,
            psychic_has_thought_component=True,
            psychic_has_emotion_component=True,
        ),
        Tier4CombatConfig(
            kineticist_state=KineticistState(
                level=10,
                con_mod=5,
                dex_mod=4,
                blast_kind="energy",
                is_composite=True,
                raw_infusion_burn=2,
                gather_mode="move",
            ),
        ),
        Tier4CombatConfig(
            mythic_profile=MythicProfile(tier=4, con_score=18, has_hard_to_kill=True),
            firearm_spec=FirearmSpec(
                name="Pistol +1",
                firearm_type="early",
                range_increment_ft=20,
                base_misfire=1,
                enhancement_bonus=1,
                dex_to_damage=4,
            ),
            resource_pool=ResourcePoolState(
                class_name="gunslinger",
                pool_name="Grit",
                level=10,
                ability_mod=3,
                max_points=3,
                current_points=3,
            ),
        ),
    ]

    bmap = BattleMap(8, 8)
    res = run_battle_v2(
        [shadow_caster, psychic_shaken, psychic_centered, kineticist, mythic_gunslinger],
        [iron_brute, iron_brute_2],
        V2TacticalController(),
        V2TacticalController(),
        seed=101,
        bmap=bmap,
        max_rounds=5,
        team0_tier4=team0_t4,
    )
    stats = res["stats"]

    required_telemetry_keys = [
        "shadow_disbelief_rolls",
        "shadow_disbelieved",
        "psychic_emotion_blocks",
        "psychic_center_self_uses",
        "psychic_thought_penalties_applied",
        "kinetic_burn_taken",
        "kinetic_blasts_fired",
        "kineticist_unconscious_events",
        "mythic_surges_used",
        "mythic_surges_converted",
        "amazing_initiative_uses",
        "mythic_hard_to_kill_saves",
        "firearm_touch_shots",
        "firearm_misfires",
        "firearm_explosions",
    ]
    for key in required_telemetry_keys:
        assert key in stats, f"Missing telemetry key {key!r} in res['stats']"

    assert stats["rounds"] >= 2, f"Expected multi-round battle, got {stats['rounds']} rounds"
    assert stats["shadow_disbelief_rolls"] >= 1
    assert stats["psychic_emotion_blocks"] >= 1
    assert stats["psychic_center_self_uses"] >= 1
    assert stats["kinetic_blasts_fired"] >= 1
    assert stats["kinetic_burn_taken"] >= 1
    assert stats["amazing_initiative_uses"] >= 1
    assert stats["firearm_touch_shots"] >= 1

    # ------------------------------------------------------------------
    # Part B: Deterministic BattleMap unit-level verification of all exact
    #         PF1e edge rules & remaining telemetry hooks
    # ------------------------------------------------------------------
    rng = np.random.default_rng(2026)
    boards = {0: BeliefBoardV2(team=0), 1: BeliefBoardV2(team=1)}
    live_map = BattleMap(12, 12)

    # 1. Shadow Disbelief live hook
    sh_unit = attach_tier4_config(
        UnitV2(uid=1, team=0, spec=shadow_caster, x=1, y=5, hp=95),
        Tier4CombatConfig(shadow_spell_spec="shadow_evocation"),
    )
    tgt_unit = UnitV2(uid=2, team=1, spec=iron_brute, x=4, y=5, hp=180)
    sh_out = resolve_live_shadow_cast(
        sh_unit,
        tgt_unit,
        "shadow_evocation",
        base_value=100.0,
        rng=rng,
        round_num=1,
        boards=boards,
        stats=stats,
        dc_override=2,  # Guarantee Will disbelief (except nat 1)
    )
    if not sh_out["is_nat1"]:
        assert sh_out["disbelieved"] is True
        assert abs(sh_out["scaled_value"] - 20.0) < 1e-6  # Shadow Evocation = 20% reality

    # 2. Psychic Emotion block (when shaken) vs Center Self (when not shaken)
    psy_shaken_u = attach_tier4_config(
        UnitV2(uid=3, team=0, spec=psychic_shaken, x=1, y=3, hp=85),
        Tier4CombatConfig(
            is_psychic_caster=True,
            psychic_center_self=True,
            psychic_has_thought_component=True,
            psychic_has_emotion_component=True,
            initial_conditions=("shaken",),
        ),
    )
    psy_shaken_u.action_budget.start_turn()
    blk_res = resolve_live_psychic_cast(psy_shaken_u, spell_level=3, rng=rng, round_num=1, boards=boards, stats=stats)
    assert blk_res.can_cast is False
    assert blk_res.blocked_reason is not None

    psy_clear_u = attach_tier4_config(
        UnitV2(uid=4, team=0, spec=psychic_centered, x=1, y=4, hp=85),
        Tier4CombatConfig(
            is_psychic_caster=True,
            psychic_center_self=True,
            psychic_has_thought_component=True,
            psychic_has_emotion_component=True,
        ),
    )
    psy_clear_u.action_budget.start_turn()
    ok_res = resolve_live_psychic_cast(psy_clear_u, spell_level=3, rng=rng, round_num=1, boards=boards, stats=stats)
    assert ok_res.can_cast is True
    assert ok_res.move_action_consumed is True
    assert ok_res.thought_dc_penalty == 0

    # 3. Mythic Reactive Surge + Amazing Initiative (is_spell=True rejected!) + Hard to Kill
    myth_u = attach_tier4_config(
        UnitV2(uid=5, team=0, spec=mythic_gunslinger, x=2, y=5, hp=10),
        Tier4CombatConfig(
            mythic_profile=MythicProfile(tier=4, con_score=18, has_hard_to_kill=True),
            firearm_spec=FirearmSpec(name="Pistol", firearm_type="early", range_increment_ft=20, base_misfire=1),
        ),
    )
    # Amazing Initiative MUST reject spell actions (is_spell=True)
    ai_spell_dmg = resolve_live_amazing_initiative(
        myth_u,
        tgt_unit,
        [myth_u, tgt_unit],
        live_map,
        boards,
        rng,
        round_num=1,
        stats=stats,
        extra_action_type="attack",
        atk_spec=AttackSpec(name="Scorching Ray", atk=16, dmg=20.0, dmg_type="fire", is_spell=True),
    )
    assert ai_spell_dmg == 0
    assert stats.get("amazing_initiative_spell_blocks", 0) >= 1

    # Reactive Surge converts near-miss (miss by 1) when tier=4 (d8 surge die)
    converted, surge_roll, new_total = try_mythic_reactive_surge(
        myth_u, d20_roll=10, total_before_surge=19, target_dc_or_ac=20, rng=rng, round_num=1, boards=boards, stats=stats
    )
    assert converted is True and surge_roll >= 1 and new_total >= 20
    assert stats["mythic_surges_converted"] >= 1

    # Hard to Kill: HP drops to -24 (between -18 and -36): survives, not dead!
    _apply_damage_and_emit(
        tgt_unit, myth_u, 34.0, "slashing", frozenset(), 0.0, 1, boards, rng, stats, units=[myth_u, tgt_unit]
    )
    assert myth_u.hp == -24
    assert myth_u.death_hp_threshold == -36
    assert myth_u.is_dead is False
    assert stats["mythic_hard_to_kill_saves"] >= 1

    # 4. Early Firearm Touch AC <= 20 ft vs Full AC > 20 ft + Broken Misfire Explosion
    gunner_u = attach_tier4_config(
        UnitV2(uid=6, team=0, spec=mythic_gunslinger, x=0, y=5, hp=130),
        Tier4CombatConfig(
            firearm_spec=FirearmSpec(name="Early Pistol", firearm_type="early", range_increment_ft=20, base_misfire=1),
        ),
    )
    # Target at x=4 -> 20 ft (Touch AC = 10, should hit easily)
    tgt_near = UnitV2(uid=7, team=1, spec=iron_brute, x=4, y=5, hp=180)
    prev_touch = stats["firearm_touch_shots"]
    # Use a fixed RNG whose first d20 is >= 2 (avoid nat 1 misfire)
    resolve_live_firearm_attack(
        gunner_u, tgt_near, [gunner_u, tgt_near], live_map, boards, np.random.default_rng(7), 1, stats
    )
    assert stats["firearm_touch_shots"] == prev_touch + 1

    # Target at x=5 -> 25 ft (> 20 ft first increment -> Full AC = 26, NOT Touch AC!)
    tgt_far = UnitV2(uid=8, team=1, spec=iron_brute, x=5, y=5, hp=180)
    prev_touch_2 = stats["firearm_touch_shots"]
    resolve_live_firearm_attack(
        gunner_u, tgt_far, [gunner_u, tgt_far], live_map, boards, np.random.default_rng(7), 1, stats
    )
    assert stats["firearm_touch_shots"] == prev_touch_2  # Did NOT target Touch AC beyond 20 ft!

    # Broken Early Firearm Misfire Explosion: find a seed whose first rng.integers(1, 21) <= 5
    broken_gunner = attach_tier4_config(
        UnitV2(uid=9, team=0, spec=mythic_gunslinger, x=0, y=6, hp=130),
        Tier4CombatConfig(
            firearm_spec=FirearmSpec(
                name="Broken Pistol", firearm_type="early", range_increment_ft=20, base_misfire=1, is_broken=True
            ),
        ),
    )
    misfire_seed = next(s for s in range(100) if int(np.random.default_rng(s).integers(1, 21)) <= 5)
    resolve_live_firearm_attack(
        broken_gunner, tgt_near, [broken_gunner, tgt_near], live_map, boards, np.random.default_rng(misfire_seed), 1, stats
    )
    assert stats["firearm_misfires"] >= 1
    assert stats["firearm_explosions"] >= 1
    assert broken_gunner.firearm_destroyed is True
    assert broken_gunner.hp < 130

    # 5. Rage Cycling: non-immune fatigued vs immune immediate re-entry
    rage_no_imm = UnitV2(uid=10, team=0, spec=iron_brute, x=2, y=2, hp=180)
    rc_fail = resolve_live_rage_cycle(rage_no_imm, rounds_raged=3, stats=stats)
    assert rc_fail["can_reenter_immediately"] is False
    assert "fatigued" in rage_no_imm.conditions.active_set()

    rage_imm = attach_tier4_config(
        UnitV2(uid=11, team=0, spec=iron_brute, x=2, y=3, hp=180),
        Tier4CombatConfig(rage_cycling_immune=True, rage_cycling_source="tireless_rage"),
    )
    rc_ok = resolve_live_rage_cycle(rage_imm, rounds_raged=3, stats=stats)
    assert rc_ok["can_reenter_immediately"] is True
    assert "fatigued" not in rage_imm.conditions.active_set()


def test_ability_type_lattice_and_amazing_initiative_sla_policy() -> None:
    from engine.ability_types import AbilityKind, resolve_ability_interaction
    from engine.sim import can_counterspell_ability, is_antimagic_suppressed

    matrix = json.loads((IR_DIR / "ability_type_matrix.json").read_text(encoding="utf-8"))
    assert matrix["original_book_verified"] is False
    assert len(matrix["profiles"]) == 7

    # CRB Table: Special Ability Types & Paizo 2015 SLA Prerequisite FAQ
    assert resolve_ability_interaction(AbilityKind.SPELL_LIKE, "counterspellable").allowed is False
    assert resolve_ability_interaction(AbilityKind.SPELL_LIKE, "accepts_standard_metamagic").allowed is False
    assert resolve_ability_interaction(AbilityKind.SPELL_LIKE, "satisfies_named_spell_prereq").allowed is True
    assert resolve_ability_interaction(AbilityKind.SPELL_LIKE, "satisfies_category_spell_prereq").allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_LIKE, "subject_to_sr", specific_overrides=["physical_kinetic_blast"]
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_LIKE, "amazing_initiative", policy="block_spells_and_sla"
    ).allowed is False
    raw_res = resolve_ability_interaction(
        AbilityKind.SPELL_LIKE, "amazing_initiative", policy="raw_spells_only"
    )
    assert raw_res.allowed is True
    assert raw_res.raw_vs_rai_ambiguous is True

    # Live sim.py counterspell and AMF helpers (tested both inside and outside AMF)
    assert can_counterspell_ability("spell_arcane") is True
    assert can_counterspell_ability("sp") is False
    amf_spec = CreatureV2(name="AMFUnit", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=18, touch_ac=12, fort=6, ref=5, will=6, cmd=18, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1)
    amf_unit = attach_tier4_config(UnitV2(uid=99, team=0, spec=amf_spec, x=0, y=0, hp=80), Tier4CombatConfig(in_antimagic_field=True))
    non_amf_unit = UnitV2(uid=98, team=0, spec=amf_spec, x=1, y=0, hp=80)
    assert is_antimagic_suppressed("sp", actor=amf_unit) is True
    assert is_antimagic_suppressed("su", actor=amf_unit) is True
    assert is_antimagic_suppressed("ex", actor=amf_unit) is False
    assert is_antimagic_suppressed("sp", actor=non_amf_unit) is False

    # Verify tightened RAI vs literal RAW Mythic Tier 3 Shapley comparison report
    shap = json.loads((OUT_DIR / "pf1_tier4_spatial_shapley_report.json").read_text(encoding="utf-8"))
    assert shap["original_book_verified"] is False
    assert shap["max_efficiency_error"] < 1e-9
    rai = shap["parties"]["tier4_mythic_t3_4pc"]
    raw_sla = shap["parties"]["tier4_mythic_t3_raw_sla_4pc"]
    assert rai["overall"]["full_party_telemetry_totals"]["amazing_initiative_sla_blocks"] > 0
    assert raw_sla["overall"]["full_party_telemetry_totals"]["amazing_initiative_sla_blocks"] == 0
    assert rai["overall"]["shapley"]["Kineticist_12"]["phi"] < raw_sla["overall"]["shapley"]["Kineticist_12"]["phi"]


if __name__ == "__main__":
    tests = [
        ("test_rules_ir_v30_manifest_and_exports", test_rules_ir_v30_manifest_and_exports),
        ("test_artemis_3658_bestiary_priors", test_artemis_3658_bestiary_priors),
        ("test_artemis_2783_delta_items_summary", test_artemis_2783_delta_items_summary),
        ("test_all22_official_aps_plus_emerald_spire", test_all22_official_aps_plus_emerald_spire),
        ("test_z3_3069_spells_and_80_traps", test_z3_3069_spells_and_80_traps),
        ("test_live_sim_tier4_combat_hooks", test_live_sim_tier4_combat_hooks),
        ("test_ability_type_lattice_and_amazing_initiative_sla_policy", test_ability_type_lattice_and_amazing_initiative_sla_policy),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL TIER 5 UNIFIED TESTS: {len(tests)}/{len(tests)} PASS")
