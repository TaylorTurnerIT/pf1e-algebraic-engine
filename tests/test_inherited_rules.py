#!/usr/bin/env python3
"""Universal PF1e Inherited-Rules (`X inherits from Y, EXCEPT Z`) Test Suite:
- Group 1: `test_inherited_rules_matrix_and_engine`
  Verifies all 6 resolvers in `engine/inherited_rules.py` and checks
  `dataset/pf1_ir_v1/inherited_rules_matrix.json`.
- Group 2: `test_maneuver_weapon_bonus_runtime`
  Verifies `compute_effective_maneuver_cmb` and `resolve_combat_maneuver` in
  `engine/maneuvers.py` (`trip`/`disarm`/`sunder` vs `bull_rush`/`grapple`/
  `dirty_trick`, `weapon_has_maneuver_quality=True`, and general attack bonuses).
- Group 3: `test_sim_volley_polymorph_and_magic_items`
  Verifies `resolve_live_volley_ray_attack`, `resolve_live_polymorph_ac`,
  `resolve_live_magic_item_use`, and `apply_polymorph_to_unit` in `engine/sim.py`.
- Group 4: `test_z3_a_inherit_01_legal20_and_traps86_95`
  Verifies `Legal_20` (`PROVEN_LEGAL`) and `Trap_86`..`Trap_95` across all 6
  chains (`PROVEN_ILLEGAL_UNSAT` with `A_INHERIT_01` in `unsat_core`), plus
  `out/pf1_z3_lean_proof_report.json` (`20/20` legal, `95/95` traps).
- Group 5: `test_inherited_rules_impact_report`
  Verifies `out/pf1_inherited_rules_impact_report.json` quantitative findings.
- Group 6: `test_tier0_override_alignment`
  Verifies Tier 0 Specific-Overrides-General precedence integration inside
  `engine/inherited_rules.py` (`build_inherited_rules_override_engine`) for all
  6 chains.
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, Set

import numpy as np

from engine.belief import BeliefBoardV2
from engine.inherited_rules import (
    build_inherited_rules_override_engine,
    resolve_extract_rule,
    resolve_magic_item_activation,
    resolve_maneuver_weapon_bonus,
    resolve_polymorph_inheritance,
    resolve_ray_volley_precision,
    resolve_unarmed_strike_rule,
    verify_canonical_assertions,
)
from engine.maneuvers import compute_effective_maneuver_cmb, resolve_combat_maneuver
from engine.overrides import ScopedRule, SpecificityTier
from engine.sim import (
    Tier4CombatConfig,
    apply_polymorph_to_unit,
    attach_tier4_config,
    resolve_live_magic_item_use,
    resolve_live_polymorph_ac,
    resolve_live_volley_ray_attack,
)
from engine.spatial import BattleMap, IncrementalThreatGrid
from engine.types import AttackSpec, CreatureV2, PolymorphSpec, UnitV2
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    EquipmentClaim,
    InheritedRuleClaim,
    PF1Catalog,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
IR_DIR = ROOT / "dataset" / "pf1_ir_v1"
OUT_DIR = ROOT / "out"


def test_inherited_rules_matrix_and_engine() -> None:
    verify_canonical_assertions()

    # 1. Alchemist Extracts vs Spells & Potions
    ex_plain = resolve_extract_rule(has_infusion_discovery=False)
    ex_inf = resolve_extract_rule(has_infusion_discovery=True)
    assert ex_plain.original_book_verified is False
    assert ex_plain.is_spell is False
    assert ex_plain.is_potion is False
    assert ex_plain.provokes_aoo is True
    assert ex_plain.dispellable is True
    assert ex_plain.suppressed_by_amf is True
    assert ex_plain.satisfies_item_creation_cl_prereq is False
    assert ex_plain.qualifies_for_craft_wondrous_item is False
    assert ex_plain.qualifies_for_craft_magic_arms_and_armor is False
    assert ex_plain.qualifies_for_brew_potion_bonus_feat is True
    assert ex_plain.accepts_standard_metamagic is False
    assert ex_plain.counterspellable is False
    assert ex_plain.works_with_alchemical_allocation is False
    assert ex_plain.ally_can_drink is False
    assert ex_inf.ally_can_drink is True

    # 2. Rays & Weapon-Like Spells vs Ranged Weapons & Firearms
    ray3 = resolve_ray_volley_precision(attack_kind="ray", num_rays=3, deals_damage=True)
    bow3 = resolve_ray_volley_precision(attack_kind="ranged_weapon", num_attacks=3, deals_damage=True)
    gun3 = resolve_ray_volley_precision(attack_kind="firearm", num_attacks=3, deals_damage=True)
    assert ray3.is_touch_attack is True
    assert ray3.weapon_focus_ray_applies is True
    assert ray3.point_blank_shot_applies is True
    assert ray3.crit_threat == 20 and ray3.crit_mult == 2
    assert ray3.deadly_aim_legal is False
    assert ray3.firearms_deadly_aim_legal is True
    assert ray3.precision_dice_applications == 1
    assert bow3.deadly_aim_legal is True
    assert bow3.precision_dice_applications == 3
    assert gun3.is_touch_attack is True
    assert gun3.deadly_aim_legal is True
    assert gun3.precision_dice_applications == 3

    # 3. Monk vs Non-Monk Unarmed Strike
    monk_uas = resolve_unarmed_strike_rule(is_monk=True)
    non_monk_raw = resolve_unarmed_strike_rule(is_monk=False, has_improved_unarmed_strike=False)
    non_monk_ius = resolve_unarmed_strike_rule(is_monk=False, has_improved_unarmed_strike=True)
    assert monk_uas.counts_as_manufactured is True
    assert monk_uas.counts_as_natural is True
    assert monk_uas.magic_weapon_legal is True
    assert monk_uas.magic_fang_legal is True
    assert monk_uas.stacks_as_secondary_natural_attack is False
    assert monk_uas.provokes_aoo is False
    assert non_monk_raw.counts_as_natural is False
    assert non_monk_raw.magic_fang_legal is False
    assert non_monk_raw.provokes_aoo is True
    assert non_monk_raw.lethal_without_penalty is False
    assert non_monk_ius.counts_as_natural is False
    assert non_monk_ius.magic_fang_legal is False
    assert non_monk_ius.provokes_aoo is False
    assert non_monk_ius.lethal_without_penalty is True

    # 4. Combat Maneuvers vs Attack Rolls
    for wpn_man in ("trip", "disarm", "sunder"):
        m_res = resolve_maneuver_weapon_bonus(wpn_man)
        assert m_res.general_attack_bonuses_apply is True
        assert m_res.weapon_specific_bonuses_apply is True
    for non_wpn_man in ("bull_rush", "grapple", "dirty_trick", "overrun", "steal", "reposition", "drag"):
        m_res = resolve_maneuver_weapon_bonus(non_wpn_man)
        assert m_res.general_attack_bonuses_apply is True
        assert m_res.weapon_specific_bonuses_apply is False
    assert resolve_maneuver_weapon_bonus("grapple", weapon_has_matching_maneuver_quality=True).weapon_specific_bonuses_apply is True
    assert resolve_maneuver_weapon_bonus("trip", has_weapon_finesse=True).dex_to_cmb_applies is True
    assert resolve_maneuver_weapon_bonus("bull_rush", has_weapon_finesse=True).dex_to_cmb_applies is False
    assert resolve_maneuver_weapon_bonus("bull_rush", has_agile_maneuvers=True).dex_to_cmb_applies is True

    # 5. Scroll vs Wand vs Staff
    scr_low = resolve_magic_item_activation("scroll", spell_level=3, item_cl=5, user_cl=3, user_stat_mod=4)
    scr_ok = resolve_magic_item_activation("scroll", spell_level=3, item_cl=5, user_cl=5, user_stat_mod=4)
    wand = resolve_magic_item_activation("wand", spell_level=1, item_cl=1, user_cl=0, user_stat_mod=4)
    staff = resolve_magic_item_activation("staff", spell_level=3, item_cl=5, user_cl=12, user_stat_mod=5)
    assert scr_low.activation_type == "spell_completion"
    assert scr_low.provokes_aoo is True
    assert scr_low.usable_before_class_gets_slots is False
    assert scr_low.effective_cl == 5 and scr_low.effective_dc == 14
    assert scr_low.requires_cl_check is True
    assert scr_ok.requires_cl_check is False
    assert wand.activation_type == "spell_trigger"
    assert wand.provokes_aoo is False
    assert wand.usable_before_class_gets_slots is True
    assert wand.effective_cl == 1 and wand.effective_dc == 11
    assert wand.requires_cl_check is False
    assert staff.activation_type == "spell_trigger"
    assert staff.provokes_aoo is False
    assert staff.usable_before_class_gets_slots is True
    assert staff.effective_cl == 12 and staff.effective_dc == 18
    assert staff.requires_cl_check is False

    # 6. Polymorph Subschool vs Target Creature
    dragon = resolve_polymorph_inheritance(spell_name="form_of_the_dragon", melds_gear=True)
    alter = resolve_polymorph_inheritance(spell_name="alter_self", melds_gear=False, target_form_type="humanoid")
    assert dragon.inherits_unlisted_ex_su_sp is False
    assert dragon.inherits_spell_listed_abilities_only is True
    assert dragon.melded_armor_ac_active is False
    assert dragon.melded_shield_ac_active is False
    assert dragon.continuous_non_armor_items_active is True
    assert dragon.stacks_with_enlarge_person is False
    assert dragon.stacks_with_other_polymorph is False
    assert alter.melds_gear is False
    assert alter.melded_armor_ac_active is True
    assert alter.melded_shield_ac_active is True
    assert alter.continuous_non_armor_items_active is True
    assert alter.stacks_with_enlarge_person is False
    assert alter.stacks_with_other_polymorph is False

    # Exported matrix artifact
    matrix_path = IR_DIR / "inherited_rules_matrix.json"
    assert matrix_path.exists(), f"Missing {matrix_path}"
    matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
    assert matrix["original_book_verified"] is False
    expected_subsystems = {
        "extracts_vs_spells_and_potions",
        "rays_and_weapon_like_spells_vs_ranged_weapons",
        "monk_vs_non_monk_unarmed_strike",
        "combat_maneuvers_vs_attack_rolls",
        "scroll_vs_wand_vs_staff",
        "polymorph_subschool_vs_target_creature",
    }
    assert set(matrix["subsystems"].keys()) == expected_subsystems


def test_maneuver_weapon_bonus_runtime() -> None:
    # 1. Pure CMB calculation: trip/disarm/sunder accept weapon bonus; bull_rush/grapple/dirty_trick reject
    for eligible_m in ("trip", "disarm", "sunder"):
        info = compute_effective_maneuver_cmb(
            base_cmb=16,
            maneuver_name=eligible_m,
            general_attack_bonus=3,
            weapon_specific_bonus=7,
            weapon_has_maneuver_quality=False,
        )
        assert info["effective_cmb"] == 26
        assert info["weapon_bonus_applied"] == 7
        assert info["weapon_bonus_rejected"] == 0
        assert info["reason"] == "weapon_maneuver_eligible"

    for ineligible_m in ("bull_rush", "grapple", "dirty_trick"):
        rejected_info = compute_effective_maneuver_cmb(
            base_cmb=16,
            maneuver_name=ineligible_m,
            general_attack_bonus=3,
            weapon_specific_bonus=7,
            weapon_has_maneuver_quality=False,
        )
        assert rejected_info["effective_cmb"] == 19
        assert rejected_info["weapon_bonus_applied"] == 0
        assert rejected_info["weapon_bonus_rejected"] == 7
        assert rejected_info["reason"] == f"weapon_bonus_rejected_for_{ineligible_m}"

        # With matching weapon maneuver quality, weapon-specific bonus is accepted
        quality_info = compute_effective_maneuver_cmb(
            base_cmb=16,
            maneuver_name=ineligible_m,
            general_attack_bonus=3,
            weapon_specific_bonus=7,
            weapon_has_maneuver_quality=True,
        )
        assert quality_info["effective_cmb"] == 26
        assert quality_info["weapon_bonus_applied"] == 7
        assert quality_info["weapon_bonus_rejected"] == 0
        assert quality_info["reason"] == "weapon_has_maneuver_quality"

    # 2. Live resolve_combat_maneuver execution
    attacker_spec = CreatureV2(
        name="FighterCMB",
        cr=8.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=90,
        ac=22,
        touch_ac=12,
        fort=8,
        ref=5,
        will=4,
        cmd=24,
        init_mod=2,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec(name="+4 Flail", atk=10, dmg=12.0, dmg_type="bludgeoning"),
    )
    target_spec = CreatureV2(
        name="DefenderCMD24",
        cr=8.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=100,
        ac=22,
        touch_ac=12,
        fort=8,
        ref=5,
        will=4,
        cmd=24,
        init_mod=1,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
    )

    # Pick a seed whose first d20 roll is strictly between 2 and 19 (avoid nat 1 / nat 20)
    mid_seed = next(s for s in range(200) if 5 <= int(np.random.default_rng(s).integers(1, 21)) <= 12)
    fixed_d20 = int(np.random.default_rng(mid_seed).integers(1, 21))

    # Trip accepts weapon_specific_bonus=5 (+ general cmb_bonus=3 -> +8 over atk=10 -> CMB 18)
    atk_u = UnitV2(uid=1, team=0, spec=attacker_spec, x=1, y=1, hp=90)
    tgt_trip = UnitV2(uid=2, team=1, spec=target_spec, x=2, y=1, hp=100)
    out_trip = resolve_combat_maneuver(
        atk_u,
        tgt_trip,
        "trip",
        np.random.default_rng(mid_seed),
        cmb_bonus=3,
        weapon_specific_bonus=5,
    )
    assert out_trip.roll_total == fixed_d20 + 10 + 3 + 5
    assert out_trip.target_dc == 24

    # Bull Rush rejects weapon_specific_bonus=5 unless weapon_has_maneuver_quality=True
    tgt_br = UnitV2(uid=3, team=1, spec=target_spec, x=2, y=1, hp=100)
    out_br_no_q = resolve_combat_maneuver(
        atk_u,
        tgt_br,
        "bull_rush",
        np.random.default_rng(mid_seed),
        cmb_bonus=3,
        weapon_specific_bonus=5,
        weapon_has_maneuver_quality=False,
    )
    assert out_br_no_q.roll_total == fixed_d20 + 10 + 3
    assert out_trip.roll_total - out_br_no_q.roll_total == 5

    out_br_with_q = resolve_combat_maneuver(
        atk_u,
        tgt_br,
        "bull_rush",
        np.random.default_rng(mid_seed),
        cmb_bonus=3,
        weapon_specific_bonus=5,
        weapon_has_maneuver_quality=True,
    )
    assert out_br_with_q.roll_total == fixed_d20 + 10 + 3 + 5

    # Dirty Trick and Grapple also reject weapon_specific_bonus unless maneuver quality is set
    tgt_dt = UnitV2(uid=4, team=1, spec=target_spec, x=2, y=1, hp=100)
    out_dt_no_q = resolve_combat_maneuver(
        atk_u,
        tgt_dt,
        "dirty_trick",
        np.random.default_rng(mid_seed),
        cmb_bonus=3,
        weapon_specific_bonus=5,
    )
    out_dt_with_q = resolve_combat_maneuver(
        atk_u,
        tgt_dt,
        "dirty_trick",
        np.random.default_rng(mid_seed),
        cmb_bonus=3,
        weapon_specific_bonus=5,
        weapon_has_maneuver_quality=True,
    )
    assert out_dt_no_q.roll_total == fixed_d20 + 10 + 3
    assert out_dt_with_q.roll_total == fixed_d20 + 10 + 3 + 5


def test_sim_volley_polymorph_and_magic_items() -> None:
    caster_spec = CreatureV2(
        name="BattleWizard",
        cr=11.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=90,
        ac=29,  # 12 unarmored + 11 armor + 4 shield + 2 deflection
        touch_ac=14,
        fort=7,
        ref=6,
        will=9,
        cmd=20,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec(name="Quarterstaff", atk=8, dmg=5.0, dmg_type="bludgeoning"),
    )
    target_spec = CreatureV2(
        name="Cr11Foe",
        cr=11.0,
        ctype="outsider",
        size="Medium",
        footprint=1,
        hp=140,
        ac=25,
        touch_ac=13,
        fort=10,
        ref=9,
        will=9,
        cmd=28,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
    )

    # 1. resolve_live_volley_ray_attack: Paizo single-precision vs naive 3x precision + Deadly Aim
    raw_ray = resolve_live_volley_ray_attack(
        caster_spec,
        target_spec,
        num_rays=3,
        ray_atk_bonus=10,
        ray_damage_mean=14.0,
        sneak_attack_mean=17.5,
        allow_deadly_aim=False,
        enforce_paizo_single_precision=True,
        target_touch_ac_override=13,
    )
    naive_ray = resolve_live_volley_ray_attack(
        caster_spec,
        target_spec,
        num_rays=3,
        ray_atk_bonus=10,
        ray_damage_mean=14.0,
        sneak_attack_mean=17.5,
        allow_deadly_aim=True,
        enforce_paizo_single_precision=False,
        target_touch_ac_override=13,
    )
    assert raw_ray["deadly_aim_applied"] is False
    assert raw_ray["precision_applications_max"] == 1
    assert naive_ray["deadly_aim_applied"] is True
    assert naive_ray["precision_applications_max"] == 3
    assert naive_ray["precision_dpr"] > raw_ray["precision_dpr"] * 2.0
    assert naive_ray["expected_dpr"] > raw_ray["expected_dpr"]

    # 2. resolve_live_polymorph_ac: melded gear off, continuous deflection/cloak on,
    #    Amulet of Natural Armor (enhancement) stacks with form natural armor (CRB pp. 208, 211),
    #    while racial natural armor uses max() without stacking.
    poly_meld = resolve_live_polymorph_ac(
        base_ac=12,
        melded_armor_bonus=11,
        melded_shield_bonus=4,
        continuous_deflection_bonus=2,
        continuous_natural_bonus=1,
        form_natural_armor=4,
        size_ac_mod=-1,
        melds_gear=True,
    )
    assert poly_meld["active_armor_bonus"] == 0
    assert poly_meld["active_shield_bonus"] == 0
    assert poly_meld["disabled_armor_bonus"] == 11
    assert poly_meld["disabled_shield_bonus"] == 4
    assert poly_meld["active_deflection_bonus"] == 2
    assert poly_meld["active_natural_armor"] == 5
    assert poly_meld["effective_ac"] == 18
    assert poly_meld["naive_ac_if_unmelded"] == 33
    assert poly_meld["ac_delta_from_melding"] == -15

    poly_racial = resolve_live_polymorph_ac(
        base_ac=12,
        racial_natural_armor=2,
        continuous_natural_bonus=1,
        form_natural_armor=4,
        melds_gear=True,
    )
    assert poly_racial["active_natural_armor"] == 5  # max(2 racial, 4 form) + 1 amulet enhancement

    poly_humanoid = resolve_live_polymorph_ac(
        base_ac=12,
        melded_armor_bonus=11,
        melded_shield_bonus=4,
        continuous_deflection_bonus=2,
        continuous_natural_bonus=1,
        form_natural_armor=4,
        size_ac_mod=-1,
        melds_gear=False,
    )
    assert poly_humanoid["active_armor_bonus"] == 11
    assert poly_humanoid["active_shield_bonus"] == 4
    assert poly_humanoid["effective_ac"] == 33

    # 3. resolve_live_magic_item_use: scroll vs wand vs staff
    scr = resolve_live_magic_item_use(
        "scroll", 3, item_cl=5, user_cl=12, user_stat_mod=5, target_save_bonus=9
    )
    scr_no_slots = resolve_live_magic_item_use(
        "scroll", 1, item_cl=1, user_cl=0, user_stat_mod=1, user_has_slots=False, umd_check_succeeded=False
    )
    wand = resolve_live_magic_item_use(
        "wand", 3, item_cl=5, user_cl=12, user_stat_mod=5, user_has_slots=False, target_save_bonus=9
    )
    staff = resolve_live_magic_item_use(
        "staff", 3, item_cl=5, user_cl=12, user_stat_mod=5, target_save_bonus=9
    )
    assert scr["activation"] == "spell_completion" and scr["provokes_aoo"] is True
    assert scr["effective_cl"] == 5 and scr["effective_dc"] == 14
    assert scr_no_slots["usable"] is False
    assert wand["activation"] == "spell_trigger" and wand["provokes_aoo"] is False
    assert wand["usable"] is True
    assert wand["effective_cl"] == 5 and wand["effective_dc"] == 14
    assert staff["activation"] == "spell_trigger" and staff["provokes_aoo"] is False
    assert staff["usable"] is True
    assert staff["effective_cl"] == 12 and staff["effective_dc"] == 18
    assert staff["save_fail_prob"] > wand["save_fail_prob"]

    # 4. apply_polymorph_to_unit with melded gear enforcement vs non-enforced baseline
    bmap = BattleMap(8, 8)
    boards = {0: BeliefBoardV2(team=0), 1: BeliefBoardV2(team=1)}
    stats: Dict[str, Any] = {}
    dragon_form = PolymorphSpec(
        name="Form of the Dragon I",
        form_name="Medium Dragon",
        spell_level=6,
        target_size="Medium",
        str_bonus=4,
        dex_bonus=0,
        con_bonus=2,
        nac_bonus=4,
        fly_sq=12,
        reach_sq=1,
        duration=10,
    )

    melded_u = attach_tier4_config(
        UnitV2(uid=10, team=0, spec=caster_spec, x=2, y=2, hp=90),
        Tier4CombatConfig(
            enforce_inherited_rules=True,
            polymorph_melds_gear=True,
            melded_armor_bonus=11,
            melded_shield_bonus=4,
            continuous_deflection_bonus=2,
            continuous_natural_bonus=0,
        ),
    )
    unmelded_u = attach_tier4_config(
        UnitV2(uid=11, team=0, spec=caster_spec, x=5, y=5, hp=90),
        Tier4CombatConfig(enforce_inherited_rules=True, polymorph_melds_gear=False),
    )
    tgrid = IncrementalThreatGrid(bmap, [melded_u, unmelded_u])

    ok_m = apply_polymorph_to_unit(melded_u, dragon_form, [melded_u, unmelded_u], bmap, boards, tgrid, 1, stats)
    ok_u = apply_polymorph_to_unit(unmelded_u, dragon_form, [melded_u, unmelded_u], bmap, boards, tgrid, 1, stats)
    assert ok_m is True and ok_u is True
    # 12 unarmored + 2 Ring + 4 Dragon natural armor = 18 (armor +11 & shield +4 melded off)
    assert melded_u.spec.ac == 18
    assert unmelded_u.spec.ac == 29 + 4  # naive baseline retains worn armor/shield
    assert stats["polymorphs_cast"] == 2

    # Non-polymorph size spell (Enlarge Person) is suppressed while polymorphed
    enlarge_spec = PolymorphSpec(
        name="Enlarge Person",
        form_name="Enlarged",
        spell_level=1,
        target_size="Large",
        str_bonus=2,
        dex_bonus=-2,
        con_bonus=0,
        nac_bonus=0,
        is_size_only=True,
    )
    assert apply_polymorph_to_unit(melded_u, enlarge_spec, [melded_u, unmelded_u], bmap, boards, tgrid, 2, stats) is False


def test_z3_a_inherit_01_legal20_and_traps86_95() -> None:
    catalog = PF1Catalog()

    legal_20 = BuildSpec(
        name="Legal_20_InheritedRules_MonkMagicFang_PaladinWand_StaffDC_Infusion_Polymorph",
        level=10,
        class_levels={"class:monk": 1, "class:paladin": 2, "class:alchemist": 2, "class:wizard": 5},
        alignment="LG",
        base_abilities={"str": 14, "dex": 14, "con": 12, "int": 16, "wis": 12, "cha": 14},
        inherited_rule_claim=InheritedRuleClaim(
            casts_magic_fang_on_unarmed=True,
            is_monk_unarmed=True,
        ),
        inherited_rule_claims=[
            InheritedRuleClaim(
                item_kind="wand",
                claims_no_aoo=True,
                claims_wielder_cl_dc=False,
                uses_class_list_before_slots=True,
            ),
            InheritedRuleClaim(
                item_kind="staff",
                claims_no_aoo=True,
                claims_wielder_cl_dc=True,
                uses_class_list_before_slots=True,
            ),
            InheritedRuleClaim(
                ally_drinks_extract=True,
                has_infusion_discovery=True,
            ),
            InheritedRuleClaim(
                is_polymorphed_melded_gear=True,
                claims_melded_armor_ac=False,
                claims_continuous_non_armor_item=True,
                stacks_polymorph_with_enlarge_person=False,
            ),
        ],
    )
    res_l20 = verify_build_z3(legal_20, catalog, check_lean=False)
    assert res_l20["status"] == "PROVEN_LEGAL", f"Legal_20 failed: {res_l20.get('unsat_core')}"

    traps_86_95 = [
        (
            "Trap_86_INHERIT01_AlchemistExtract_ItemCreationPrereq",
            BuildSpec(
                "T86",
                5,
                {"class:alchemist": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(uses_extract_for_item_creation_prereq=True),
            ),
        ),
        (
            "Trap_87_INHERIT01_AlchemistExtract_AllyWithoutInfusion",
            BuildSpec(
                "T87",
                5,
                {"class:alchemist": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(ally_drinks_extract=True, has_infusion_discovery=False),
            ),
        ),
        (
            "Trap_88_INHERIT01_AlchemistExtract_AlchemicalAllocation",
            BuildSpec(
                "T88",
                5,
                {"class:alchemist": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(uses_alchemical_allocation_on_extract=True),
            ),
        ),
        (
            "Trap_89_INHERIT01_DeadlyAim_On_RayTouchAttack",
            BuildSpec(
                "T89",
                5,
                {"class:wizard": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
                feats=["Deadly Aim"],
                spells_cast=[("class:wizard", "Scorching Ray")],
                inherited_rule_claim=InheritedRuleClaim(uses_deadly_aim_on_ray=True),
            ),
        ),
        (
            "Trap_90_INHERIT01_ScorchingRay_3x_SneakAttack_Volley",
            BuildSpec(
                "T90",
                12,
                {"class:wizard": 11, "class:rogue": 1},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                spells_cast=[("class:wizard", "Scorching Ray")],
                inherited_rule_claim=InheritedRuleClaim(volley_spell_rays=3, claimed_volley_precision_applications=3),
            ),
        ),
        (
            "Trap_91_INHERIT01_NonMonk_Unarmed_MagicWeapon",
            BuildSpec(
                "T91",
                5,
                {"class:fighter": 5},
                inherited_rule_claim=InheritedRuleClaim(casts_magic_weapon_on_unarmed=True, is_monk_unarmed=False),
            ),
        ),
        (
            "Trap_92_INHERIT01_WeaponEnhancement_On_BullRush",
            BuildSpec(
                "T92",
                8,
                {"class:fighter": 8},
                feats=["Weapon Focus"],
                items=[EquipmentClaim("+4 Greatsword", slot="weapon", cost_gp=32350, base_enhancement=4)],
                inherited_rule_claim=InheritedRuleClaim(
                    maneuver_name="bull_rush",
                    claims_weapon_specific_bonus_on_maneuver=True,
                    weapon_has_maneuver_quality=False,
                ),
            ),
        ),
        (
            "Trap_93_INHERIT01_Scroll_ClaimsNoAoO_Or_WielderDC",
            BuildSpec(
                "T93",
                5,
                {"class:wizard": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(item_kind="scroll", claims_no_aoo=True, claims_wielder_cl_dc=True),
            ),
        ),
        (
            "Trap_94_INHERIT01_Wand_ClaimsWielderDC_LikeStaff",
            BuildSpec(
                "T94",
                5,
                {"class:wizard": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(item_kind="wand", claims_wielder_cl_dc=True),
            ),
        ),
        (
            "Trap_95_INHERIT01_Polymorph_MeldedFullPlate_And_EnlargeStack",
            BuildSpec(
                "T95",
                8,
                {"class:druid": 8},
                alignment="NG",
                base_abilities={"str": 12, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(
                    is_polymorphed_melded_gear=True,
                    claims_melded_armor_ac=True,
                    stacks_polymorph_with_enlarge_person=True,
                ),
            ),
        ),
    ]

    for trap_name, trap_spec in traps_86_95:
        res = verify_build_z3(trap_spec, catalog, check_lean=False)
        core: Set[str] = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{trap_name} was not UNSAT: {res}"
        assert "A_INHERIT_01" in core, f"{trap_name} missing A_INHERIT_01 in core: {core}"

    proof_report = json.loads((OUT_DIR / "pf1_z3_lean_proof_report.json").read_text(encoding="utf-8"))
    assert proof_report["legal_total"] >= 20
    assert proof_report["legal_passed_z3_and_lean"] == proof_report["legal_total"]
    assert proof_report["traps_total"] >= 115
    assert proof_report["traps_caught_with_exact_axiom"] == proof_report["traps_total"]


def test_inherited_rules_impact_report() -> None:
    report = json.loads((OUT_DIR / "pf1_inherited_rules_impact_report.json").read_text(encoding="utf-8"))
    assert report["original_book_verified"] is False
    chains = report["chains"]

    # 1. Scorching Ray naive precision overcount > 2.0x
    c1 = chains["1_volley_precision"]
    assert c1["mean_target_comparison"]["precision_overcount_multiplier"] > 2.0
    assert c1["empirical_cohort_mean"]["precision_overcount_multiplier"] > 2.0

    # 2. Form of the Dragon survival ratio > 2.5x
    c2_forms = chains["2_polymorph_melded_gear"]["forms"]
    dragon_form = next(f for f in c2_forms if "Form of the Dragon" in f["form"])
    assert dragon_form["distortion"]["survival_rounds_overestimate_multiplier"] > 2.5

    # 3. Maneuver CR 9-12 delta > 25 pp for non-weapon-eligible maneuvers
    c3_cr9_12 = chains["3_maneuver_weapon_bonus"]["cr_bands"]["CR 9-12"]["maneuvers"]
    for m_name in ("bull_rush", "grapple", "dirty_trick"):
        entry = next(m for m in c3_cr9_12 if m["maneuver"] == m_name)
        assert entry["success_prob_inflation_pp"] > 25.0

    # 4. Staff vs Wand Fireball damage ratio > 2.2x
    c4_fb = chains["4_scroll_wand_staff"]["sl3_fireball_comparison"]
    assert c4_fb["staff_vs_wand_expected_damage_ratio"] > 2.2

    # 5. Gunslinger Deadly Aim lift > 35%
    c5_gun = chains["5_firearms_vs_rays"]["l10_gunslinger_early_pistol_20ft"]
    assert c5_gun["deadly_aim_dpr_lift_pct"] > 35.0

    # 6. Monk Magic Fang DPR lift > 15
    c6_mf = chains["6_alchemist_and_monk"]["magic_fang_monk_vs_non_monk"]
    assert c6_mf["monk_magic_fang_dpr_lift"] > 15.0


def test_tier0_override_alignment() -> None:
    eng = build_inherited_rules_override_engine()

    # Chain 1: Extract (Subsystem/Errata overrides Spell baseline; Infusion Class Feature overrides Subsystem)
    ex_no_inf = resolve_extract_rule(has_infusion_discovery=False, override_engine=eng)
    ex_inf = resolve_extract_rule(has_infusion_discovery=True, override_engine=eng)
    assert ex_no_inf.tier0_resolutions["is_spell"]["winning_rule_ids"] == ["APG_EXTRACT_DIVERGES_IS_SPELL"]
    assert ex_no_inf.tier0_resolutions["is_spell"]["winning_tier"] == SpecificityTier.SUBSYSTEM_DEFAULT.name
    assert "BASE_EXTRACT_INHERITS_IS_SPELL" in ex_no_inf.tier0_resolutions["is_spell"]["overridden_rule_ids"]
    assert ex_no_inf.tier0_resolutions["satisfies_item_creation_cl_prereq"]["winning_tier"] == (
        SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA.name
    )
    assert ex_inf.tier0_resolutions["ally_can_drink"]["winning_rule_ids"] == [
        "APG_INFUSION_DISCOVERY_ALLOWS_ALLY_DRINK"
    ]
    assert ex_inf.tier0_resolutions["ally_can_drink"]["winning_tier"] == SpecificityTier.CLASS_FEATURE.name
    assert "APG_EXTRACT_DIVERGES_ALLY_CAN_DRINK" in ex_inf.tier0_resolutions["ally_can_drink"]["overridden_rule_ids"]

    # Chain 2: Ray Volley (CRB Deadly Aim touch block overridden by UC Firearms; FAQ single precision)
    ray = resolve_ray_volley_precision("ray", num_rays=3, override_engine=eng)
    gun = resolve_ray_volley_precision("firearm", num_attacks=3, override_engine=eng)
    assert ray.tier0_resolutions["deadly_aim_legal"]["winning_rule_ids"] == ["CRB_DEADLY_AIM_BLOCKS_TOUCH_ATTACKS"]
    assert ray.tier0_resolutions["deadly_aim_legal"]["winning_tier"] == SpecificityTier.FEAT_OR_SPELL_EXCEPTION.name
    assert ray.tier0_resolutions["precision_once_per_volley"]["winning_rule_ids"] == [
        "FAQ_SIMULTANEOUS_VOLLEY_SINGLE_PRECISION"
    ]
    assert gun.tier0_resolutions["deadly_aim_legal"]["winning_rule_ids"] == ["UC_FIREARMS_DEADLY_AIM_OVERRIDE"]
    assert gun.tier0_resolutions["deadly_aim_legal"]["winning_tier"] == SpecificityTier.SPECIFIC_ITEM_OR_TRAIT.name
    assert "CRB_DEADLY_AIM_BLOCKS_TOUCH_ATTACKS" in gun.tier0_resolutions["deadly_aim_legal"]["overridden_rule_ids"]

    # Chain 3: Monk vs Non-Monk Unarmed Strike (Class Feature overrides Core General)
    monk_uas = resolve_unarmed_strike_rule(is_monk=True, override_engine=eng)
    non_monk_ius = resolve_unarmed_strike_rule(is_monk=False, has_improved_unarmed_strike=True, override_engine=eng)
    assert monk_uas.tier0_resolutions["magic_fang_legal"]["winning_rule_ids"] == ["MONK_UNARMED_MAGIC_FANG_LEGAL"]
    assert monk_uas.tier0_resolutions["magic_fang_legal"]["winning_tier"] == SpecificityTier.CLASS_FEATURE.name
    assert "BASE_UNARMED_MAGIC_FANG_LEGAL" in monk_uas.tier0_resolutions["magic_fang_legal"]["overridden_rule_ids"]
    assert non_monk_ius.tier0_resolutions["provokes_aoo"]["winning_rule_ids"] == ["IUS_FEAT_PROVOKES_AOO"]
    assert non_monk_ius.tier0_resolutions["provokes_aoo"]["winning_tier"] == (
        SpecificityTier.FEAT_OR_SPELL_EXCEPTION.name
    )

    # Chain 4: Combat Maneuvers (Trip subsystem, Maneuver Quality item, Finesse vs Agile Maneuvers feats)
    trip_fin = resolve_maneuver_weapon_bonus("trip", has_weapon_finesse=True, override_engine=eng)
    br_q = resolve_maneuver_weapon_bonus("bull_rush", weapon_has_matching_maneuver_quality=True, override_engine=eng)
    assert trip_fin.tier0_resolutions["weapon_specific_bonuses_apply"]["winning_rule_ids"] == [
        "CRB_TRIP_DISARM_SUNDER_WEAPON_BONUSES"
    ]
    assert trip_fin.tier0_resolutions["dex_to_cmb_applies"]["winning_rule_ids"] == [
        "FEAT_WEAPON_FINESSE_WEAPON_MANEUVER_DEX"
    ]
    assert br_q.tier0_resolutions["weapon_specific_bonuses_apply"]["winning_rule_ids"] == [
        "UE_WEAPON_MANEUVER_QUALITY_BONUS"
    ]
    assert br_q.tier0_resolutions["weapon_specific_bonuses_apply"]["winning_tier"] == (
        SpecificityTier.SPECIFIC_ITEM_OR_TRAIT.name
    )

    # Chain 5: Scroll vs Wand vs Staff (Spell Trigger + Staff wielder CL/DC item overrides)
    scroll = resolve_magic_item_activation("scroll", spell_level=3, item_cl=5, user_cl=3, user_stat_mod=4, override_engine=eng)
    staff = resolve_magic_item_activation("staff", spell_level=3, item_cl=5, user_cl=12, user_stat_mod=5, override_engine=eng)
    assert scroll.tier0_resolutions["requires_cl_check_when_underleveled"]["winning_rule_ids"] == [
        "CRB_SCROLL_REQUIRES_CL_CHECK"
    ]
    assert staff.tier0_resolutions["provokes_aoo"]["winning_rule_ids"] == ["CRB_SPELL_TRIGGER_NO_AOO"]
    assert staff.tier0_resolutions["uses_wielder_cl_if_higher"]["winning_rule_ids"] == ["CRB_STAFF_INHERITS_WIELDER_CL"]
    assert staff.tier0_resolutions["uses_wielder_stat_dc_if_higher"]["winning_rule_ids"] == [
        "CRB_STAFF_INHERITS_WIELDER_STAT_DC"
    ]

    # Chain 6: Polymorph (Meld armor exception + Enlarge non-stacking prohibition)
    poly = resolve_polymorph_inheritance("form_of_the_dragon", melds_gear=True, override_engine=eng)
    assert poly.tier0_resolutions["melded_armor_ac_active"]["winning_rule_ids"] == [
        "CRB_POLYMORPH_MELD_MELDED_ARMOR_AC_ACTIVE"
    ]
    assert poly.tier0_resolutions["melded_armor_ac_active"]["winning_tier"] == (
        SpecificityTier.FEAT_OR_SPELL_EXCEPTION.name
    )
    assert poly.tier0_resolutions["stacks_with_enlarge_person"]["winning_rule_ids"] == [
        "CRB_POLYMORPH_STACKS_WITH_ENLARGE_PERSON"
    ]
    assert poly.tier0_resolutions["stacks_with_enlarge_person"]["winning_tier"] == (
        SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA.name
    )

    # Extra Tier 0 errata/prohibition override test via extra_rules
    extra_bull_rush_rule = [
        ScopedRule(
            rule_id="ERRATA_BULL_RUSH_WEAPON_OVERRIDE",
            domain="inherited_rule:maneuver:weapon_specific_bonuses_apply",
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: ctx.get("maneuver") == "bull_rush",
            value=True,
            citation="Custom Tier 0 highest-tier override check",
        )
    ]
    br_gm = resolve_maneuver_weapon_bonus("bull_rush", extra_rules=extra_bull_rush_rule, override_engine=eng)
    assert br_gm.weapon_specific_bonuses_apply is True
    assert br_gm.tier0_resolutions["weapon_specific_bonuses_apply"]["winning_rule_ids"] == [
        "ERRATA_BULL_RUSH_WEAPON_OVERRIDE"
    ]
    assert br_gm.tier0_resolutions["weapon_specific_bonuses_apply"]["winning_tier"] == (
        SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA.name
    )


if __name__ == "__main__":
    tests = [
        ("test_inherited_rules_matrix_and_engine", test_inherited_rules_matrix_and_engine),
        ("test_maneuver_weapon_bonus_runtime", test_maneuver_weapon_bonus_runtime),
        ("test_sim_volley_polymorph_and_magic_items", test_sim_volley_polymorph_and_magic_items),
        ("test_z3_a_inherit_01_legal20_and_traps86_95", test_z3_a_inherit_01_legal20_and_traps86_95),
        ("test_inherited_rules_impact_report", test_inherited_rules_impact_report),
        ("test_tier0_override_alignment", test_tier0_override_alignment),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL INHERITED RULES TESTS: {len(tests)}/{len(tests)} PASS")
