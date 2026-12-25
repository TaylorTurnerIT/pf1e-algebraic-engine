#!/usr/bin/env python3
"""Comprehensive regression and unit tests for Tier 0 (RuleOverride) and Tier 1
(Action Economy, Immunity/Suppression/Drain Bus, Structured AttackSpec/Multipliers/Size Ledger,
and Chronological Level 1-20 Z3 + Lean v0.4.0 Legality)."""
from __future__ import annotations

import numpy as np

from engine.conditions import ActiveAffliction, ConditionTracker
from engine.overrides import (
    DEFAULT_OVERRIDE_ENGINE,
    RuleOverrideEngine,
    ScopedRule,
    SpecificityTier,
)
from engine.sim import (
    _apply_damage_and_emit,
    _check_spell_defenses,
    _resolve_single_attack,
    apply_polymorph_to_unit,
    compute_hit_damage,
    is_vital_strike_legal,
    magus_spell_combat_check,
    normalize_attack_routine,
    resolve_additive_multiplier,
)
from engine.spatial import BattleMap, IncrementalThreatGrid
from engine.types import (
    AttackSpec,
    CreatureV2,
    PendingCastSpec,
    PolymorphSpec,
    SizeStackingLedger,
    TurnActionBudget,
    UnitV2,
)
from pf1_sys.z3_legality_prover import BuildSpec, PF1Catalog, verify_build_z3


def test_tier0_rule_override_lattice() -> None:
    # 1. Specific overrides general regardless of registration order
    for rev in (False, True):
        eng = RuleOverrideEngine()
        rules = [
            ScopedRule("G", "charge", SpecificityTier.CORE_GENERAL, lambda c: True, "single"),
            ScopedRule("S", "charge", SpecificityTier.FEAT_OR_SPELL_EXCEPTION, lambda c: bool(c.get("pounce")), "full"),
        ]
        for r in (reversed(rules) if rev else rules):
            eng.register(r)
        r_on = eng.resolve("charge", {"pounce": True})
        assert r_on.status == "RESOLVED" and r_on.value == "full" and r_on.winning_tier == SpecificityTier.FEAT_OR_SPELL_EXCEPTION
        # Out-of-scope specific leaves general intact
        r_off = eng.resolve("charge", {"pounce": False})
        assert r_off.status == "RESOLVED" and r_off.value == "single" and r_off.winning_tier == SpecificityTier.CORE_GENERAL

    # 2. Same-tier conflicting rules MUST flag AMBIGUOUS_GM_RULING (never silent overwrite!)
    amb = RuleOverrideEngine()
    amb.register(ScopedRule("F1", "d", SpecificityTier.FEAT_OR_SPELL_EXCEPTION, lambda c: True, "allow"))
    amb.register(ScopedRule("F2", "d", SpecificityTier.FEAT_OR_SPELL_EXCEPTION, lambda c: True, "deny"))
    r_amb = amb.resolve("d", {})
    assert r_amb.status == "AMBIGUOUS_GM_RULING" and r_amb.value is None
    assert set(r_amb.winning_rule_ids) == {"F1", "F2"}

    # 3. Canonical PF1e default overrides
    assert DEFAULT_OVERRIDE_ENGINE.resolve("summon_casting_time", {}).value == "1_round"
    assert DEFAULT_OVERRIDE_ENGINE.resolve("summon_casting_time", {"is_summoner_sla": True}).value == "standard"
    assert DEFAULT_OVERRIDE_ENGINE.resolve("summon_casting_time", {"has_sacred_summons": True, "alignment_subtype_match": True}).value == "standard"
    assert DEFAULT_OVERRIDE_ENGINE.resolve("summon_casting_time", {"has_sacred_summons": True, "alignment_subtype_match": False}).value == "1_round"
    assert DEFAULT_OVERRIDE_ENGINE.resolve("metamagic_cast_action", {"is_spontaneous": True, "has_metamagic": True}).value == "full_round"
    assert DEFAULT_OVERRIDE_ENGINE.resolve("metamagic_cast_action", {"is_spontaneous": True, "has_metamagic": True, "is_quicken_spell": True}).value == "swift"
    assert DEFAULT_OVERRIDE_ENGINE.resolve("pfe_hedges_melee", {"target_has_pfe": True, "attacker_is_summon": True}).value is True
    assert DEFAULT_OVERRIDE_ENGINE.resolve("pfe_hedges_melee", {"target_has_pfe": True, "attacker_is_summon": True, "attacker_is_eidolon": True}).value is False
    assert DEFAULT_OVERRIDE_ENGINE.resolve("summoner_active_sla_cap_with_eidolon", {"eidolon_active": True}).value == 0
    assert DEFAULT_OVERRIDE_ENGINE.resolve("summoner_active_sla_cap_with_eidolon", {"eidolon_active": True, "is_master_summoner": True}).value == 1
    assert DEFAULT_OVERRIDE_ENGINE.resolve("haste_extra_attack_allowed", {"is_full_attack": True, "has_haste": True, "attack_kind": "natural", "is_primary": False}).value is False


def test_tier1_1_action_economy_and_pending_cast() -> None:
    b = TurnActionBudget()
    b.start_turn()
    assert b.spend_swift() is True
    assert b.spend_swift() is False  # Only 1 swift/round!
    # Off-turn immediate consumes NEXT turn's swift action (CRB p. 188)
    assert b.spend_off_turn_immediate() is True
    b.start_turn()
    assert b.swift_left == 0 and b.spend_swift() is False
    b.start_turn()
    assert b.swift_left == 1 and b.spend_swift() is True

    # Pending 1-round cast accumulates damage for Concentration DC 10 + damage + spell_level
    wiz_spec = CreatureV2(name="Wizard", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=60, ac=18, touch_ac=12, fort=5, ref=6, will=9, cmd=18, init_mod=4, land_sq=6, fly_sq=0, reach_sq=1)
    orc_spec = CreatureV2(name="Orc", cr=5.0, ctype="humanoid", size="Medium", footprint=1, hp=50, ac=16, touch_ac=11, fort=6, ref=3, will=2, cmd=19, init_mod=1, land_sq=6, fly_sq=0, reach_sq=1)
    wiz = UnitV2(uid=1, team=0, spec=wiz_spec, hp=60, x=0, y=0)
    orc = UnitV2(uid=2, team=1, spec=orc_spec, hp=50, x=1, y=0)
    wiz.pending_cast = PendingCastSpec(kind="summon", ability_idx=0, spell_level=5, anchor=(2, 0))
    stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
    dealt = _apply_damage_and_emit(orc, wiz, 18.0, "slashing", frozenset(), 0.0, 1, {}, np.random.default_rng(1), stats)
    assert dealt == 18 and wiz.pending_cast.damage_taken == 18


def test_tier1_2_immunity_suppression_and_drain_bus() -> None:
    ct = ConditionTracker()
    # Freedom of Movement blocks grappled & paralyzed; Antimagic Field suppresses FoM!
    assert ct.apply("paralyzed", turns=2, active_wards={"freedom_of_movement"}, is_magical=False) == "immune_fom"
    assert ct.can_act() is True
    assert ct.apply("paralyzed", turns=2, active_wards={"freedom_of_movement"}, in_antimagic_field=True, is_magical=False) == "paralyzed"
    assert ct.can_act() is False

    # Protection from Evil suppresses magical compulsion
    ct2 = ConditionTracker()
    assert ct2.apply("dazed", turns=3, active_wards={"protection_from_evil"}, is_magical=True, is_compulsion=True) == "suppressed_pfe"

    # Death Ward blocks negative levels; without Death Ward negative levels impose -1/level & kill at HD
    ct3 = ConditionTracker()
    assert ct3.apply_negative_levels(2, active_wards={"death_ward"}) == 0
    assert ct3.apply_negative_levels(3, active_wards=set()) == 3
    assert ct3.combat_penalties()["attack"] == -3 and ct3.negative_level_hp_penalty() == 15
    assert ct3.is_dead_from_negative_levels(hit_dice=3) is True

    # Ability damage & affliction ticking
    ct4 = ConditionTracker()
    ct4.apply_ability_damage("str", 4)
    assert ct4.ability_penalty("str") == -2
    assert ct4.add_affliction(ActiveAffliction(name="Shadow Essence", kind="poison", dc=30, effect_ability="str", ability_dmg=2))
    evs = ct4.tick_afflictions({"fort": 0, "ref": 0, "will": 0}, np.random.default_rng(2))
    assert len(evs) == 1 and evs[0][0] == "Shadow Essence"

    # Swarm weapon immunity + AoE 1.5x + Antimagic Field spell block + PfE summon hedge vs Eidolon bypass
    swarm_spec = CreatureV2(name="Hellwasp Swarm", cr=8.0, ctype="vermin", size="Diminutive", footprint=1, hp=90, ac=20, touch_ac=16, fort=8, ref=12, will=6, cmd=18, init_mod=8, land_sq=1, fly_sq=8, reach_sq=1, is_swarm=True)
    ftr_spec = CreatureV2(name="Fighter", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=100, ac=24, touch_ac=13, fort=10, ref=6, will=6, cmd=24, init_mod=4, land_sq=6, fly_sq=0, reach_sq=1)
    ftr = UnitV2(uid=1, team=0, spec=ftr_spec, hp=100, x=0, y=0)
    swarm = UnitV2(uid=2, team=1, spec=swarm_spec, hp=90, x=1, y=0)
    stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0, "spell_immune_blocks": 0, "sr_blocks": 0, "concealment_misses": 0, "images_popped": 0}
    assert _apply_damage_and_emit(ftr, swarm, 25.0, "slashing", frozenset({"magic"}), 0.0, 1, {}, np.random.default_rng(1), stats, is_aoe=False) == 0
    assert _apply_damage_and_emit(ftr, swarm, 20.0, "fire", frozenset(), 0.0, 1, {}, np.random.default_rng(1), stats, is_aoe=True) == 30

    # Antimagic Field blocks spells & suppresses magical buffs
    ftr.in_antimagic_field = True
    assert _check_spell_defenses(ftr, swarm, True, True, 1, {}, np.random.default_rng(1), stats) is False

    # Protection from Evil hedges regular summon melee, NOT Eidolon!
    bm = BattleMap(8, 8)
    ftr.in_antimagic_field = False
    ftr.active_wards.add("protection_from_evil")
    reg_sum = UnitV2(uid=3, team=1, spec=CreatureV2(name="Fiendish Wolf", cr=2.0, ctype="animal", size="Medium", footprint=1, hp=20, ac=14, touch_ac=12, fort=5, ref=5, will=2, cmd=15, init_mod=2, land_sq=10, fly_sq=0, reach_sq=1, is_evil=True), hp=20, x=1, y=0, is_summon=True)
    eid = UnitV2(uid=4, team=1, spec=CreatureV2(name="Quadruped Eidolon", cr=10.0, ctype="outsider", size="Medium", footprint=1, hp=80, ac=24, touch_ac=13, fort=8, ref=8, will=5, cmd=22, init_mod=4, land_sq=8, fly_sq=0, reach_sq=1, is_eidolon=True), hp=80, x=0, y=1, is_summon=True, is_eidolon=True)
    bite = AttackSpec(name="Bite", atk=40, dmg=15.0, attack_kind="natural", is_primary=True)
    assert _resolve_single_attack(reg_sum, bite, ftr, [ftr, reg_sum], bm, {}, np.random.default_rng(1), 1, stats) == 0
    assert stats.get("pfe_blocks", 0) == 1
    assert _resolve_single_attack(eid, bite, ftr, [ftr, eid], bm, {}, np.random.default_rng(1), 1, stats) > 0


def test_tier1_3_structured_attack_multipliers_and_size_ledger() -> None:
    # 1. Mixed manufactured + natural demotion + occupied limb ban + Haste non-secondary ban
    bar_spec = CreatureV2(
        name="Barbarian", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=100, ac=20, touch_ac=12,
        fort=10, ref=6, will=5, cmd=24, init_mod=4, land_sq=8, fly_sq=0, reach_sq=1,
        occupied_limbs=frozenset({"right_hand"}),
    )
    bar = UnitV2(uid=1, team=0, spec=bar_spec, hp=100, x=0, y=0)
    sword = AttackSpec(name="Longsword", atk=16, dmg=14.0, attack_kind="manufactured", limb_id="right_hand")
    r_claw = AttackSpec(name="Right Claw", atk=16, dmg=10.0, attack_kind="natural", limb_id="right_hand", is_primary=True, str_mod=6)
    bite = AttackSpec(name="Bite", atk=16, dmg=12.0, attack_kind="natural", limb_id="mouth", is_primary=True, str_mod=6)
    norm = normalize_attack_routine(bar, (sword, r_claw, bite), is_full_attack=True)
    # Right claw blocked (occupied limb); Bite demoted to secondary (-5 atk, -3 Str dmg)!
    assert [a.name for a in norm] == ["Longsword", "Bite"]
    assert norm[1].is_primary is False and norm[1].atk == 11 and norm[1].dmg == 9.0

    # Haste NEVER adds a secondary natural attack when routine has only non-sole secondary naturals
    sec_multi = (
        AttackSpec(name="Wing", atk=10, dmg=8.0, attack_kind="natural", limb_id="wings", is_primary=False),
        AttackSpec(name="Tail Slap", atk=10, dmg=8.0, attack_kind="natural", limb_id="tail", is_primary=False),
    )
    from engine.types import ActiveBuff
    bar.active_buffs.append(ActiveBuff(name="Haste", extra_attack=True, turns_left=5))
    assert len(normalize_attack_routine(bar, sec_multi, is_full_attack=True)) == 2
    # Haste DOES add a primary/manufactured attack!
    assert len(normalize_attack_routine(bar, (sword, bite), is_full_attack=True)) == 3

    # Sole natural attack promotes to primary + 1.5x Str bonus (even if marked is_primary=False, Bestiary 1 p. 302)!
    bar_unarmed = UnitV2(uid=2, team=0, spec=CreatureV2(name="Wolf", cr=4.0, ctype="animal", size="Medium", footprint=1, hp=40, ac=16, touch_ac=12, fort=6, ref=6, will=3, cmd=18, init_mod=3, land_sq=10, fly_sq=0, reach_sq=1), hp=40, x=0, y=0)
    sole = normalize_attack_routine(bar_unarmed, (bite,), is_full_attack=True)
    assert sole[0].dmg == 15.0  # 12 + (9 - 6) = 15
    sole_sec = normalize_attack_routine(
        bar_unarmed,
        (AttackSpec(name="Tail Slap", atk=10, dmg=9.0, attack_kind="natural", limb_id="tail", is_primary=False, str_mod=6),),
        is_full_attack=True,
    )
    assert sole_sec[0].is_primary is True and sole_sec[0].atk == 15 and sole_sec[0].dmg == 15.0

    # 2. Additive multipliers & unmultiplied precision/bonus dice
    assert resolve_additive_multiplier([2, 2]) == 3
    assert resolve_additive_multiplier([3, 3]) == 5
    non_prec, prec = compute_hit_damage(10.0, [3, 3], precision_dmg=14.0, bonus_dice_dmg=3.5)
    assert non_prec == 53.5 and prec == 14.0

    # 3. Vital Strike & Magus Spell Combat / Spellstrike
    assert is_vital_strike_legal("standard_attack") is True
    assert is_vital_strike_legal("charge") is False
    assert is_vital_strike_legal("full_melee") is False
    assert is_vital_strike_legal("aoo") is False
    assert magus_spell_combat_check(free_hand=False, weapon_crit_mult=3) == (False, 0, 2)
    assert magus_spell_combat_check(free_hand=True, weapon_crit_mult=3) == (True, -2, 2)

    # 4. SizeStackingLedger (FAQ #v5748eaic9t5u) + Polymorph suppression in apply_polymorph_to_unit
    sl = SizeStackingLedger()
    assert sl.apply_actual_size(1) is True
    assert sl.apply_actual_size(1) is True  # max(1,1) = 1, never 2!
    sl.apply_effective_size(1)
    sl.apply_effective_size(1)              # max(1,1) = 1, never 2!
    assert sl.effective_total_steps() == 2  # 1 actual + 1 effective
    sl.apply_polymorph(1)                   # suppresses non-polymorph actual, keeps effective!
    assert sl.effective_total_steps() == 2
    assert sl.apply_actual_size(2) is False  # Enlarge/Righteous Might blocked while polymorphed!


def test_tier1_4_chronological_z3_and_lean_v04() -> None:
    cat = PF1Catalog()
    # Legal chronological Arcane Trickster (Wiz 1-3, URog 4-6, AT 7-16; Mage Hand at L1)
    ok_build = BuildSpec(
        name="Chrono_OK",
        level=16,
        class_levels={"class:wizard": 3, "class:unchained_rogue": 3, "class:arcane_trickster": 10},
        class_progression=["class:wizard"] * 3 + ["class:unchained_rogue"] * 3 + ["class:arcane_trickster"] * 10,
        spell_acquisition_levels={"Mage Hand": 1},
        alignment="CG",
        skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4},
        base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10},
        spells_cast=[("class:wizard", "Mage Hand"), ("class:wizard", "Fireball")],
    )
    res_ok = verify_build_z3(ok_build, cat, check_lean=True)
    assert res_ok["status"] == "PROVEN_LEGAL" and res_ok["lean_kernel_verified"] is True

    # Illegal late Mage Hand at level 16 (after entering Arcane Trickster at level 7)
    bad_mh = BuildSpec(
        name="Chrono_LateMH",
        level=16,
        class_levels={"class:wizard": 3, "class:unchained_rogue": 3, "class:arcane_trickster": 10},
        class_progression=["class:wizard"] * 3 + ["class:unchained_rogue"] * 3 + ["class:arcane_trickster"] * 10,
        spell_acquisition_levels={"Mage Hand": 16},
        alignment="CG",
        skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4},
        base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10},
        spells_cast=[("class:wizard", "Mage Hand")],
    )
    res_bad = verify_build_z3(bad_mh, cat, check_lean=False)
    assert res_bad["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_CHRONO_01" in {c["axiom_id"] for c in res_bad["unsat_core"]}


if __name__ == "__main__":
    test_tier0_rule_override_lattice()
    print("PASS: test_tier0_rule_override_lattice")
    test_tier1_1_action_economy_and_pending_cast()
    print("PASS: test_tier1_1_action_economy_and_pending_cast")
    test_tier1_2_immunity_suppression_and_drain_bus()
    print("PASS: test_tier1_2_immunity_suppression_and_drain_bus")
    test_tier1_3_structured_attack_multipliers_and_size_ledger()
    print("PASS: test_tier1_3_structured_attack_multipliers_and_size_ledger")
    test_tier1_4_chronological_z3_and_lean_v04()
    print("PASS: test_tier1_4_chronological_z3_and_lean_v04")
    print("\nALL TIER 0 + TIER 1 FOUNDATION TESTS: PASS")
