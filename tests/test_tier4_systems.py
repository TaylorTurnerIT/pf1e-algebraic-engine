#!/usr/bin/env python3
"""Comprehensive regression and unit tests for Tier 4 PF1e Systems & Artemis Integration:
- Group 1: Extracted Tier 4 Shards (`mythic_adventures_catalog.json`,
  `occult_and_kineticist_catalog.json`, `class_pools_and_firearms_catalog.json`).
- Group 2: Occult Psychic Magic & Kineticist Burn Algebra Runtime Engine.
- Group 3: Mythic Tiers 1-10, Firearms, Class Resource Pools & Rage Cycling Runtime Engine.
- Group 4: Z3 SMT Tier 4 Legality Verification (`Legal_16`, `Legal_17`, `Trap_69`..`Trap_78`).
- Group 5: Tier 4 Empirical Bestiary Benchmark (`out/pf1_tier4_mechanics_report.json`).
- Group 6: Artemis Tabletop API Coverage Diff & 164 Delta Spells (`out/pf1_artemis_vs_foundry_coverage_diff.json`).
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, List, Tuple

from engine.mythic_and_pools import (
    FirearmSpec,
    MythicProfile,
    can_rage_cycle,
    compute_resource_pool,
    expected_surge_roll,
    gunslinger_grit_max,
    hard_to_kill_death_hp,
    magus_arcane_pool_max,
    monk_ki_max,
    mythic_power_max,
    resolve_firearm_attack,
    resolve_mythic_turn,
    surge_die_sides,
    surge_hit_lift,
    swashbuckler_panache_max,
)
from engine.occult_kineticist import (
    OCCULT_OVERRIDE_ENGINE,
    KineticistState,
    PsychicCastContext,
    composite_specialization_reduction,
    daily_burn_cap,
    elemental_overflow,
    gather_power_reduction,
    infusion_specialization,
    max_burn_per_round,
    resolve_arcane_cast,
    resolve_kinetic_blast,
    resolve_psychic_cast,
)
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    MythicClaim,
    OccultClaim,
    PF1Catalog,
    PoolAndFirearmClaim,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARDS = ROOT / "dataset" / "pf1_ir_v1" / "shards"
TIER4_REPORT_PATH = ROOT / "out" / "pf1_tier4_mechanics_report.json"
ARTEMIS_DIFF_PATH = ROOT / "out" / "pf1_artemis_vs_foundry_coverage_diff.json"
ARTEMIS_DELTA_PATH = SHARDS / "artemis_delta_spells.json"


def test_tier4_extracted_shards() -> None:
    # 1. Mythic Adventures Catalog
    ma_data = json.loads((SHARDS / "mythic_adventures_catalog.json").read_text(encoding="utf-8"))
    assert ma_data["original_book_verified"] is False
    assert len(ma_data["mythic_paths"]) == 6
    assert len(ma_data["mythic_feats"]) == 162
    assert len(ma_data["mythic_spells"]) == 276
    assert len(ma_data["mythic_abilities"]) == 511
    assert ma_data["summary"]["total_mythic_paths"] == 6
    assert ma_data["summary"]["total_mythic_feats"] == 162
    assert ma_data["summary"]["total_mythic_spell_entries"] == 276
    assert ma_data["summary"]["total_abilities"] == 511

    prog = ma_data["mythic_progression"]
    assert prog["original_book_verified"] is False
    assert prog["mythic_power_pool_formula"] == "3 + 2 * tier"
    tiers = prog["tiers"]
    assert len(tiers) == 10
    for row in tiers:
        t = int(row["tier"])
        assert row["mythic_power_pool"] == 3 + 2 * t

    # 2. Occult & Kineticist Catalog
    oc_data = json.loads((SHARDS / "occult_and_kineticist_catalog.json").read_text(encoding="utf-8"))
    assert oc_data["original_book_verified"] is False
    assert len(oc_data["occult_classes"]) == 6
    assert len(oc_data["occult_rituals"]) == 81
    assert oc_data["summary"]["total_occult_classes"] == 6
    assert oc_data["summary"]["total_occult_rituals"] == 81

    psychic_rules = oc_data["psychic_magic_rules"]
    assert psychic_rules["original_book_verified"] is False
    assert psychic_rules["thought_component_concentration_penalty"] == 10
    assert psychic_rules["emotion_component_blocked_by_fear_or_emotion"] is True
    assert psychic_rules["ignores_arcane_spell_failure"] is True
    assert psychic_rules["ignores_silence_verbal"] is True

    burn_rules = oc_data["kineticist_burn_rules"]
    assert burn_rules["original_book_verified"] is False
    assert burn_rules["daily_burn_cap_formula"] == "3 + max(0, con_mod)"
    assert burn_rules["nonlethal_unhealable_until_full_rest"] is True
    assert len(burn_rules["max_burn_per_round_by_level"]) == 20
    assert len(burn_rules["infusion_specialization_by_level"]) == 20
    assert burn_rules["gather_power_reduction"] == {
        "move": 1,
        "full_round": 2,
        "full_round_plus_move": 3,
    }

    # 3. Class Resource Pools & Firearms Catalog
    cp_data = json.loads((SHARDS / "class_pools_and_firearms_catalog.json").read_text(encoding="utf-8"))
    assert cp_data["original_book_verified"] is False
    assert len(cp_data["firearms"]) == 35
    assert len(cp_data["class_resource_pools"]) == 7
    assert cp_data["summary"]["total_firearms"] == 35
    assert cp_data["summary"]["total_class_resource_pools"] == 7

    fr_rules = cp_data["firearms_rules"]
    assert fr_rules["original_book_verified"] is False
    assert fr_rules["early_touch_ac_increments"] == 1
    assert fr_rules["advanced_touch_ac_increments"] == 5
    assert fr_rules["broken_misfire_increase"] == 4
    assert fr_rules["broken_misfire_explodes"] is True


def test_occult_and_kineticist_runtime() -> None:
    # 1. Psychic Magic: Emotion block under shaken (and Emotion Immunity override)
    shaken_res = resolve_psychic_cast(
        PsychicCastContext(spell_level=3, caster_level=7, casting_stat_mod=5, active_conditions=("shaken",))
    )
    assert shaken_res.can_cast is False
    assert shaken_res.blocked_reason is not None and "shaken" in shaken_res.blocked_reason
    assert shaken_res.overall_cast_success_prob == 0.0

    immune_res = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3,
            caster_level=7,
            casting_stat_mod=5,
            active_conditions=("shaken",),
            has_emotion_immunity=True,
        )
    )
    assert immune_res.can_cast is True

    # 2. Uncentered Thought +10 DC penalty vs centered=True
    uncentered = resolve_psychic_cast(
        PsychicCastContext(spell_level=3, caster_level=7, casting_stat_mod=5, cast_defensively=True, centered=False)
    )
    centered = resolve_psychic_cast(
        PsychicCastContext(spell_level=3, caster_level=7, casting_stat_mod=5, cast_defensively=True, centered=True)
    )
    assert uncentered.thought_dc_penalty == 10
    assert uncentered.concentration_dc == (15 + 2 * 3) + 10
    assert uncentered.move_action_consumed is False
    assert centered.thought_dc_penalty == 0
    assert centered.concentration_dc == (15 + 2 * 3)
    assert centered.move_action_consumed is True
    assert centered.concentration_pass_prob > uncentered.concentration_pass_prob

    # 3. Psychic ignores Silence and 35% ASF while Arcane is blocked / penalized
    silenced_ctx = PsychicCastContext(spell_level=3, caster_level=7, casting_stat_mod=5, in_silence=True)
    psy_sil = resolve_psychic_cast(silenced_ctx)
    arc_sil = resolve_arcane_cast(silenced_ctx)
    assert psy_sil.can_cast is True and psy_sil.ignores_silence is True
    assert arc_sil.can_cast is False and arc_sil.blocked_reason == "silence_blocks_verbal_component"

    asf_ctx = PsychicCastContext(spell_level=3, caster_level=7, casting_stat_mod=5, armor_asf_pct=35.0)
    psy_asf = resolve_psychic_cast(asf_ctx)
    arc_asf = resolve_arcane_cast(asf_ctx)
    assert psy_asf.ignores_asf is True and psy_asf.effective_asf_pct == 0.0
    assert psy_asf.overall_cast_success_prob == 1.0
    assert arc_asf.ignores_asf is False and arc_asf.effective_asf_pct == 35.0
    assert abs(arc_asf.overall_cast_success_prob - 0.65) < 1e-6

    # 4. Kineticist round burn cap (1..7) and daily cap (max(0, 3 + con_mod) per OA p. 11)
    expected_round_caps = {
        1: 1, 5: 1, 6: 2, 8: 2, 9: 3, 11: 3, 12: 4, 14: 4, 15: 5, 17: 5, 18: 6, 19: 6, 20: 7,
    }
    for lvl, cap in expected_round_caps.items():
        assert max_burn_per_round(lvl) == cap

    assert daily_burn_cap(-4) == 0
    assert daily_burn_cap(-2) == 1
    assert daily_burn_cap(0) == 3
    assert daily_burn_cap(5) == 8

    # Burn nonlethal unhealable override
    burn_heal_res = OCCULT_OVERRIDE_ENGINE.resolve("burn_nonlethal_healable", {"is_kineticist_burn": True})
    assert burn_heal_res.value is False

    # Exceeding round cap blocks blast; exceeding daily cap blocks blast
    over_round = resolve_kinetic_blast(
        KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=3)  # 3 - 1 (InfSpec) = 2 > cap 1
    )
    assert over_round.can_use_blast is False
    assert over_round.blocked_reason is not None and "exceeds_max_burn_per_round" in over_round.blocked_reason

    over_daily = resolve_kinetic_blast(
        KineticistState(level=10, con_mod=4, dex_mod=3, current_burn=6, raw_metakinesis_burn=2)  # 6 + 2 = 8 > cap 7
    )
    assert over_daily.can_use_blast is False
    assert over_daily.blocked_reason is not None and "exceeds_daily_burn_cap" in over_daily.blocked_reason

    # 5. RAW Infusion Specialization (infusion burn ONLY) vs Gather Power (total blast burn)
    # Level 10: Infusion Spec = 2. Suppose raw_infusion_burn = 1, raw_metakinesis_burn = 2, composite = 2.
    # Infusion Spec reduces infusion burn from 1 -> 0 (does NOT spill over 1 surplus point onto metakinesis/composite!).
    # Total before GP = 0 + 2 + 2 = 4; with move GP (-1) => net_burn = 3 (<= round cap 3).
    raw_split = resolve_kinetic_blast(
        KineticistState(
            level=10,
            con_mod=5,
            dex_mod=4,
            current_burn=2,
            is_composite=True,
            raw_infusion_burn=1,
            raw_metakinesis_burn=2,
            gather_mode="move",
        )
    )
    assert raw_split.can_use_blast is True
    assert infusion_specialization(10) == 2
    assert raw_split.infusion_specialization_reduction == 2
    assert raw_split.infusion_burn_after_spec == 0
    assert gather_power_reduction("move") == 1
    assert gather_power_reduction("full_round") == 2
    assert gather_power_reduction("full_plus_move") == 3
    assert raw_split.net_burn == 3
    assert raw_split.total_burn_after == 5
    # Unhealable nonlethal = level * total_burn_after = 10 * 5 = 50
    assert raw_split.unhealable_nonlethal_damage == 50

    # Composite Specialization at L16+ reduces composite cost by 1
    assert composite_specialization_reduction(15, True) == 0
    assert composite_specialization_reduction(16, True) == 1

    # 6. Elemental Overflow scaling (OA p. 12: [2, 2] at L6+, [4, 2, 2] at L11+, [6, 4, 2] at L16+, 5%*burn fort)
    ov_l2 = elemental_overflow(2, 3)
    assert ov_l2["active"] is False and ov_l2["fortification_chance_pct"] == 0 and ov_l2["stat_bonuses_sorted"] == ()
    ov_l5 = elemental_overflow(5, 3)
    assert ov_l5["attack_bonus"] == 1 and ov_l5["damage_bonus"] == 2 and ov_l5["stat_bonuses_sorted"] == ()
    assert ov_l5["fortification_chance_pct"] == 15
    ov_l6 = elemental_overflow(6, 3)
    assert ov_l6["attack_bonus"] == 2 and ov_l6["damage_bonus"] == 4 and ov_l6["stat_bonuses_sorted"] == (2, 2)
    assert ov_l6["fortification_chance_pct"] == 15
    ov_l11 = elemental_overflow(11, 5)
    assert ov_l11["attack_bonus"] == 3 and ov_l11["damage_bonus"] == 6 and ov_l11["stat_bonuses_sorted"] == (4, 2, 2)
    assert ov_l11["fortification_chance_pct"] == 25
    ov_l16 = elemental_overflow(16, 7)
    assert ov_l16["attack_bonus"] == 5 and ov_l16["damage_bonus"] == 10 and ov_l16["stat_bonuses_sorted"] == (6, 4, 2)
    assert ov_l16["fortification_chance_pct"] == 35
    assert elemental_overflow(20, 25)["fortification_chance_pct"] == 100

    # 7. Wave 10A: Logical Spell vs Intuitive Spell, cowering/confused/rage/harmless emotion rules (OA pp. 128, 144)
    # Logical Spell removes EMOTION components (frightened/cowering psychic CAN cast), NOT Thought +10 DC!
    cower_blocked = resolve_psychic_cast(
        PsychicCastContext(spell_level=3, caster_level=7, casting_stat_mod=5, active_conditions=("cowering",))
    )
    assert cower_blocked.can_cast is False and "cowering" in (cower_blocked.blocked_reason or "")
    logical_frightened = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3, caster_level=7, casting_stat_mod=5,
            active_conditions=("frightened",), cast_defensively=True,
            centered=False, has_logical_spell=True,
        )
    )
    assert logical_frightened.can_cast is True
    assert logical_frightened.thought_dc_penalty == 10
    assert logical_frightened.concentration_dc == (15 + 2 * 3) + 10

    # Intuitive Spell removes THOUGHT components (waives +10 DC), NOT Emotion fear blocks!
    intuitive_uncentered = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3, caster_level=7, casting_stat_mod=5,
            cast_defensively=True, centered=False, has_intuitive_spell=True,
        )
    )
    assert intuitive_uncentered.can_cast is True
    assert intuitive_uncentered.thought_dc_penalty == 0
    assert intuitive_uncentered.concentration_dc == (15 + 2 * 3)
    intuitive_frightened = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3, caster_level=7, casting_stat_mod=5,
            active_conditions=("frightened",), has_intuitive_spell=True,
        )
    )
    assert intuitive_frightened.can_cast is False

    # Confused, non-spell rage, and harmless emotion tags do NOT block Psychic emotion components
    non_blocking = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3, caster_level=7, casting_stat_mod=5,
            active_conditions=("confused", "rage", "emotion_negative:harmless"),
        )
    )
    assert non_blocking.can_cast is True
    harmless_flag = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3, caster_level=7, casting_stat_mod=5,
            active_conditions=("emotion_negative",), emotion_effect_harmless=True,
        )
    )
    assert harmless_flag.can_cast is True
    harmless_list = resolve_psychic_cast(
        PsychicCastContext(
            spell_level=3, caster_level=7, casting_stat_mod=5,
            active_conditions=("crushing_despair",), harmless_conditions=("crushing_despair",),
        )
    )
    assert harmless_list.can_cast is True

    # 8. Wave 10A: Kineticist Internal Buffer <= 1 per wild talent (even at L11/L16) & immune_nonlethal (OA p. 11)
    buf_l11_two = resolve_kinetic_blast(
        KineticistState(level=11, con_mod=5, dex_mod=4, raw_metakinesis_burn=2, internal_buffer_spent=2)
    )
    assert buf_l11_two.can_use_blast is False
    assert "internal_buffer_exceeds_per_talent_limit" in (buf_l11_two.blocked_reason or "")
    buf_l16_two = resolve_kinetic_blast(
        KineticistState(level=16, con_mod=5, dex_mod=4, raw_metakinesis_burn=2, internal_buffer_spent=2)
    )
    assert buf_l16_two.can_use_blast is False
    assert "internal_buffer_exceeds_per_talent_limit" in (buf_l16_two.blocked_reason or "")
    buf_l11_one = resolve_kinetic_blast(
        KineticistState(level=11, con_mod=5, dex_mod=4, raw_metakinesis_burn=2, internal_buffer_spent=1)
    )
    assert buf_l11_one.can_use_blast is True and buf_l11_one.net_burn == 1
    assert buf_l11_one.overflow_fortification_chance_pct == 5

    imm_burn = resolve_kinetic_blast(
        KineticistState(level=8, con_mod=4, dex_mod=3, raw_metakinesis_burn=1, immune_nonlethal=True)
    )
    assert imm_burn.can_use_blast is False and imm_burn.blocked_reason == "immune_nonlethal_cannot_accept_burn"
    imm_zero = resolve_kinetic_blast(
        KineticistState(level=8, con_mod=4, dex_mod=3, raw_metakinesis_burn=0, immune_nonlethal=True)
    )
    assert imm_zero.can_use_blast is True and imm_zero.net_burn == 0


def test_mythic_firearms_and_pools_runtime() -> None:
    # 1. Mythic power 3 + 2*tier and surge die 6/8/10/12
    expected_surge = {1: 6, 2: 6, 3: 6, 4: 8, 5: 8, 6: 8, 7: 10, 8: 10, 9: 10, 10: 12}
    for t in range(1, 11):
        assert mythic_power_max(t) == 3 + 2 * t
        assert surge_die_sides(t) == expected_surge[t]
        assert expected_surge_roll(t) == (expected_surge[t] + 1) / 2.0

    # Reactive surge lift increases hit probability strictly
    sl = surge_hit_lift(needed_d20=13, tier=5)
    assert sl["surge_die_sides"] == 8
    assert sl["surged_hit_prob"] > sl["base_hit_prob"]

    # 2. Amazing Initiative requires tier >= 2 and forbids spellcasting
    t1_ai = resolve_mythic_turn(MythicProfile(tier=1, con_score=16), use_amazing_initiative=True, extra_action_type="attack")
    assert t1_ai.extra_action_legal is False
    assert t1_ai.amazing_initiative_available is False
    assert t1_ai.extra_action_blocked_reason == "amazing_initiative_requires_tier_2_got_1"

    t2_spell = resolve_mythic_turn(MythicProfile(tier=2, con_score=16), use_amazing_initiative=True, extra_action_type="spell")
    assert t2_spell.amazing_initiative_available is True
    assert t2_spell.extra_action_legal is False
    assert t2_spell.extra_action_blocked_reason == "amazing_initiative_forbids_casting_spells"
    assert t2_spell.mythic_power_spent == 0

    t2_atk = resolve_mythic_turn(MythicProfile(tier=2, con_score=16), use_amazing_initiative=True, extra_action_type="attack")
    assert t2_atk.extra_action_legal is True
    assert t2_atk.amazing_initiative_used is True
    assert t2_atk.mythic_power_spent == 1
    assert t2_atk.mythic_power_after == mythic_power_max(2) - 1

    # 3. Hard to Kill: -2 * Con vs -Con
    assert hard_to_kill_death_hp(18, is_mythic=True) == -36
    assert hard_to_kill_death_hp(18, is_mythic=False) == -18
    assert t2_atk.death_hp_threshold == -32
    assert t2_atk.non_mythic_death_hp_threshold == -16

    # 4. Early firearm Touch AC <= 1 increment vs Advanced <= 5 increments
    early_pistol = FirearmSpec(name="Pistol", firearm_type="early", range_increment_ft=20, base_misfire=1)
    adv_revolver = FirearmSpec(name="Revolver", firearm_type="advanced", range_increment_ft=20, base_misfire=1)

    early_20 = resolve_firearm_attack(early_pistol, attack_bonus=12, target_full_ac=25, target_touch_ac=12, distance_ft=20)
    early_40 = resolve_firearm_attack(early_pistol, attack_bonus=12, target_full_ac=25, target_touch_ac=12, distance_ft=40)
    assert early_20.targets_touch_ac is True and early_20.effective_ac == 12 and early_20.range_penalty == 0
    assert early_40.targets_touch_ac is False and early_40.effective_ac == 25 and early_40.range_penalty == -2

    adv_100 = resolve_firearm_attack(adv_revolver, attack_bonus=12, target_full_ac=25, target_touch_ac=12, distance_ft=100)
    adv_120 = resolve_firearm_attack(adv_revolver, attack_bonus=12, target_full_ac=25, target_touch_ac=12, distance_ft=120)
    assert adv_100.targets_touch_ac is True and adv_100.effective_ac == 12 and adv_100.range_penalty == -8
    assert adv_120.targets_touch_ac is False and adv_120.effective_ac == 25 and adv_120.range_penalty == -10

    # 5. Broken firearm +4 misfire and explosion on misfire
    broken_pistol = FirearmSpec(name="Pistol", firearm_type="early", range_increment_ft=20, base_misfire=1, is_broken=True)
    broken_res = resolve_firearm_attack(
        broken_pistol, attack_bonus=12, target_full_ac=25, target_touch_ac=12, distance_ft=20, d20_roll=5
    )
    assert broken_res.effective_misfire_max == 5
    assert abs(broken_res.misfire_prob - 0.25) < 1e-6
    assert broken_res.explosion_if_misfire is True
    assert abs(broken_res.explosion_prob - 0.25) < 1e-6
    assert broken_res.roll_outcome is not None
    assert broken_res.roll_outcome["misfired"] is True
    assert broken_res.roll_outcome["explosion_triggered"] is True
    assert broken_res.roll_outcome["weapon_destroyed"] is True

    # 6. Class Resource Pool formulas: Grit, Panache, Ki, Arcane Pool
    assert gunslinger_grit_max(3) == 3 and gunslinger_grit_max(0) == 1
    assert swashbuckler_panache_max(4) == 4 and swashbuckler_panache_max(-1) == 1
    assert monk_ki_max(8, 3) == 7
    assert magus_arcane_pool_max(8, 4) == 8 and magus_arcane_pool_max(1, -2) == 1

    pool_monk = compute_resource_pool("monk", level=8, ability_mod=3)
    assert pool_monk.pool_name == "Ki Pool" and pool_monk.max_points == 7

    # 7. Rage Cycling requires fatigue immunity when fatigued
    no_imm = can_rage_cycle(rounds_raged=3, has_fatigue_immunity=False)
    assert no_imm["can_reenter_immediately"] is False
    assert no_imm["fatigue_rounds_remaining"] == 6

    with_imm = can_rage_cycle(rounds_raged=3, has_fatigue_immunity=True, immunity_source="tireless_rage")
    assert with_imm["can_reenter_immediately"] is True
    assert with_imm["fatigue_rounds_remaining"] == 0


def test_z3_tier4_axioms() -> None:
    cat = PF1Catalog()

    legal_16 = BuildSpec(
        name="Legal_16_Kineticist10_MythicT3_Valid",
        level=10,
        class_levels={"class:kineticist": 10},
        base_abilities={"str": 10, "dex": 16, "con": 20, "int": 10, "wis": 12, "cha": 10},
        occult_claim=OccultClaim(
            is_kineticist=True,
            kineticist_level=10,
            con_mod=5,
            burn_this_round=3,
            total_burn_today=5,
            claimed_nonlethal_burn=50,
        ),
        mythic_claim=MythicClaim(
            mythic_tier=3,
            mythic_power_spent=7,
            claimed_surge_die_sides=6,
            amazing_initiative_used=True,
            amazing_initiative_casts_spell=False,
            takes_mythic_feat=True,
        ),
    )
    res_16 = verify_build_z3(legal_16, cat, check_lean=False)
    assert res_16["status"] == "PROVEN_LEGAL", f"Legal_16 failed: {res_16.get('unsat_core')}"

    legal_17 = BuildSpec(
        name="Legal_17_Gunslinger8_EarlyPistol_And_RageCycleImmune",
        level=8,
        class_levels={"class:gunslinger": 8},
        base_abilities={"str": 12, "dex": 18, "con": 14, "int": 10, "wis": 16, "cha": 10},
        pool_and_firearm_claim=PoolAndFirearmClaim(
            firearm_type="early",
            distance_ft=20,
            range_increment_ft=20,
            claims_touch_ac=True,
            claimed_grit_max=3,
            rage_cycles_immediately=True,
            has_fatigue_immunity=True,
        ),
    )
    res_17 = verify_build_z3(legal_17, cat, check_lean=False)
    assert res_17["status"] == "PROVEN_LEGAL", f"Legal_17 failed: {res_17.get('unsat_core')}"

    tier4_traps: List[Tuple[str, str, BuildSpec]] = [
        (
            "Trap_69_OCCULT01_Psychic_EmotionSpell_While_Shaken",
            "A_OCCULT_01",
            BuildSpec(
                "T69", 5, {"class:psychic": 5},
                occult_claim=OccultClaim(is_psychic_caster=True, casts_emotion_spell=True, has_fear_or_emotion_effect=True),
            ),
        ),
        (
            "Trap_70_OCCULT01_Psychic_Uncentered_ThoughtSpell_ZeroPenalty",
            "A_OCCULT_01",
            BuildSpec(
                "T70", 5, {"class:psychic": 5},
                occult_claim=OccultClaim(is_psychic_caster=True, casts_thought_spell=True, thought_centered=False, claimed_thought_dc_penalty=0),
            ),
        ),
        (
            "Trap_71_OCCULT01_Kineticist5_RoundBurn_ExceedsCap",
            "A_OCCULT_01",
            BuildSpec(
                "T71", 5, {"class:kineticist": 5},
                base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 12, "cha": 10},
                occult_claim=OccultClaim(is_kineticist=True, kineticist_level=5, con_mod=4, burn_this_round=2, total_burn_today=2, claimed_nonlethal_burn=10),
            ),
        ),
        (
            "Trap_72_OCCULT01_Kineticist10_DailyBurn_And_NonlethalUnderreport",
            "A_OCCULT_01",
            BuildSpec(
                "T72", 10, {"class:kineticist": 10},
                base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 12, "cha": 10},
                occult_claim=OccultClaim(is_kineticist=True, kineticist_level=10, con_mod=4, burn_this_round=2, total_burn_today=9, claimed_nonlethal_burn=20),
            ),
        ),
        (
            "Trap_73_MYTHIC01_AmazingInitiative_CastsSpell",
            "A_MYTHIC_01",
            BuildSpec(
                "T73", 10, {"class:wizard": 10},
                mythic_claim=MythicClaim(mythic_tier=3, mythic_power_spent=5, claimed_surge_die_sides=6, amazing_initiative_used=True, amazing_initiative_casts_spell=True),
            ),
        ),
        (
            "Trap_74_MYTHIC01_Tier2_PowerOverflow_And_WrongSurgeDie",
            "A_MYTHIC_01",
            BuildSpec(
                "T74", 10, {"class:fighter": 10},
                mythic_claim=MythicClaim(mythic_tier=2, mythic_power_spent=10, claimed_surge_die_sides=10),
            ),
        ),
        (
            "Trap_75_MYTHIC01_NonMythic_Tier0_TakesMythicFeat",
            "A_MYTHIC_01",
            BuildSpec(
                "T75", 10, {"class:fighter": 10},
                mythic_claim=MythicClaim(mythic_tier=0, takes_mythic_feat=True),
            ),
        ),
        (
            "Trap_76_POOL01_EarlyFirearm_TouchAC_SecondIncrement",
            "A_POOL_01",
            BuildSpec(
                "T76", 5, {"class:gunslinger": 5},
                base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 16, "cha": 10},
                pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", distance_ft=40, range_increment_ft=20, claims_touch_ac=True),
            ),
        ),
        (
            "Trap_77_POOL01_BrokenFirearm_Misfire_ClaimsSurvived",
            "A_POOL_01",
            BuildSpec(
                "T77", 5, {"class:gunslinger": 5},
                pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", is_broken=True, misfired_while_broken=True, claims_weapon_survived=True),
            ),
        ),
        (
            "Trap_78_POOL01_Barbarian_RageCycling_NoFatigueImmunity",
            "A_POOL_01",
            BuildSpec(
                "T78", 8, {"class:barbarian": 8},
                pool_and_firearm_claim=PoolAndFirearmClaim(rage_cycles_immediately=True, has_fatigue_immunity=False),
            ),
        ),
    ]

    for label, expected_axiom, spec in tier4_traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected PROVEN_ILLEGAL_UNSAT, got {res['status']}"
        core_axioms = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert expected_axiom in core_axioms, f"{label}: expected {expected_axiom} in {sorted(core_axioms)}"


def test_tier4_empirical_benchmark() -> None:
    report = json.loads(TIER4_REPORT_PATH.read_text(encoding="utf-8"))
    assert report["original_book_verified"] is False

    ac_gap = report["bestiary_empirical_ac_gap"]
    assert ac_gap["total_files_scanned"] == 1750
    assert ac_gap["total_parsed"] == 1750
    assert ac_gap["unparsed_count"] == 0

    bands: List[Dict[str, Any]] = ac_gap["cr_bands"]
    assert sum(int(b["statblock_count"]) for b in bands) == 1750
    by_band = {b["cr_band"]: b for b in bands}

    ordered_bands = ["CR 1-4", "CR 5-8", "CR 9-12", "CR 13-16", "CR 17+"]
    gaps = [by_band[name]["ac_touch_gap"]["mean"] for name in ordered_bands]
    for i in range(len(gaps) - 1):
        assert gaps[i] < gaps[i + 1], f"AC-Touch gap not strictly increasing: {list(zip(ordered_bands, gaps))}"

    assert by_band["CR 17+"]["sr_prevalence"] > 0.70

    firearm_bands = {
        b["cr_band"]: b for b in report["firearms_and_resource_pools_benchmark"]["cr_band_firearm_performance"]
    }
    cr17_lift = firearm_bands["CR 17+"]["full_attack_routine"]["early_20ft_routine_lift_ratio"]
    assert cr17_lift > 2.5, f"Expected CR 17+ Early Pistol DPR lift > 2.5x, got {cr17_lift}"


def test_artemis_api_diff_and_delta_spells() -> None:
    diff = json.loads(ARTEMIS_DIFF_PATH.read_text(encoding="utf-8"))
    assert diff["original_book_verified"] is False

    schemas = diff["artemis_schemas"]
    assert schemas["spells"]["record_count"] == 3040
    assert schemas["bestiary"]["record_count"] == 3658
    assert schemas["items"]["record_count"] == 7104

    spells_cov = diff["spells_coverage"]
    assert spells_cov["counts"]["artemis_api_spells"] == 3040
    assert spells_cov["vs_spells_catalog_jsonl"]["only_in_artemis_count"] == 164

    delta_spells = json.loads(ARTEMIS_DELTA_PATH.read_text(encoding="utf-8"))
    assert isinstance(delta_spells, list) and len(delta_spells) == 164
    for sp in delta_spells:
        assert sp["original_book_verified"] is False
        assert sp["source_origin"] == "artemis_tabletop_api"

    bestiary_cov = diff["bestiary_coverage"]
    assert bestiary_cov["counts"]["artemis_api_bestiary"] == 3658
    nested_stats = bestiary_cov["artemis_structured_combat_fields"]["nested_stats_fields"]
    for field in ("ac", "ac_touch", "hp", "fort", "ref", "will"):
        assert nested_stats[field]["count"] == 3658, f"Bestiary {field} count != 3658"
        assert nested_stats[field]["pct"] == 100.0, f"Bestiary {field} pct != 100.0"

    assert diff["items_coverage"]["counts"]["artemis_api_items"] == 7104

    # Also verify exported artemis_delta_spells.jsonl in dataset/pf1_ir_v1/
    exported_jsonl = ROOT / "dataset" / "pf1_ir_v1" / "artemis_delta_spells.jsonl"
    assert exported_jsonl.exists(), "artemis_delta_spells.jsonl missing from dataset/pf1_ir_v1/"
    exported_rows = [json.loads(line) for line in exported_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(exported_rows) == 164


if __name__ == "__main__":
    tests = [
        ("test_tier4_extracted_shards", test_tier4_extracted_shards),
        ("test_occult_and_kineticist_runtime", test_occult_and_kineticist_runtime),
        ("test_mythic_firearms_and_pools_runtime", test_mythic_firearms_and_pools_runtime),
        ("test_z3_tier4_axioms", test_z3_tier4_axioms),
        ("test_tier4_empirical_benchmark", test_tier4_empirical_benchmark),
        ("test_artemis_api_diff_and_delta_spells", test_artemis_api_diff_and_delta_spells),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL TIER 4 + ARTEMIS SYSTEM TESTS: {len(tests)}/{len(tests)} PASS")
