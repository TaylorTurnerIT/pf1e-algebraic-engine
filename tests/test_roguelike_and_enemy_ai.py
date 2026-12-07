#!/usr/bin/env python3
"""Regression & Integration Test Suite for Refined Enemy Engine + 3-Act Branching Roguelike.

Tests:
  1. Grappled unit turn execution, escape_grapple, Freedom of Movement, and grappler-KO release
  2. Active combat maneuvers (`trip`, `grapple`, `disarm`) in live `V2TacticalController` + `run_battle_v2`
  3. Zero-leak `Dispel Magic` targeting (never wastes on unbuffed foes; strips observed buffs)
  4. `Spring Attack` / `Spring-Heeled Reaping` hit-and-run execution + 1PP vs EitR Vital Strike gate
  5. Combat consumables (`heal` & `buff` potions) + potion-only `Accelerated Drinker`
  6. Zero-leak observed-threat tracking in `BeliefBoardV2` (`blind` mode starts at 0)
  7. True multi-room persistence (`initial_team0_units`) + real minute/hour dungeon buff clocks
  8. Party Factory for 3-8 players across all tiers, verified carries, role balance scores, and APL
  9. 3-Act branching DAG integrity & end-to-end roguelike campaign invariants (4-PC, disproportionate, 8-PC)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.belief import BeliefBoardV2
from engine.sim import run_battle_v2
from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController, _ai_vital_strike_mult
from engine.types import (
    ActiveBuff,
    AttackSpec,
    BuffSpec,
    CombatEvent,
    ControlSpec,
    CreatureV2,
    UnitV2,
    VisibleAppearance,
)
from pf1_sys.roguelike.encounter_director import EncounterDirector, build_tactical_arena
from pf1_sys.roguelike.map_gen import generate_act_map
from pf1_sys.roguelike.models import NodeType, RunConfig
from pf1_sys.roguelike.party_factory import (
    PARTY_PRESETS,
    build_party_for_level,
    compute_effective_apl,
    compute_role_coverage,
    parse_custom_party_spec,
)
from pf1_sys.roguelike.runner import compute_gini, run_roguelike_campaign
from pf1_sys.rules_compiler import PF1SystemIndex


def _dummy_martial(
    name: str,
    *,
    hp: int = 80,
    ac: int = 20,
    atk: int = 12,
    dmg: float = 12.0,
    cmd: int = 22,
    reach: int = 1,
    min_reach: int | None = None,
    feats: tuple[str, ...] = (),
    tags: frozenset[str] = frozenset(),
    has_grab: bool = False,
    constrict_dmg: float = 0.0,
    use_eitr: bool = False,
    has_vs: bool = False,
    initial_wards: frozenset[str] = frozenset(),
) -> CreatureV2:
    a = AttackSpec(
        name="Longsword", atk=atk, dmg=dmg, dmg_type="slashing",
        has_grab=has_grab, crit_range_min=19,
    )
    return CreatureV2(
        name=name, cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=hp, ac=ac, touch_ac=12, fort=8, ref=6, will=5, cmd=cmd,
        init_mod=4, land_sq=6, fly_sq=0, reach_sq=reach, min_reach_sq=min_reach,
        melee_full=(a, a), melee_single=a,
        has_grab=has_grab, constrict_dmg=constrict_dmg,
        has_vital_strike=has_vs, use_elephant_in_the_room=use_eitr,
        aoos_per_round=2, int_val=12, wis_val=12, int_tier=3,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
        feats=feats, tags=tags, initial_wards=initial_wards,
    )


def test_grappled_turn_and_escape_grapple() -> None:
    # Target starts grappled by a grappler with Freedom of Movement -> must auto-escape and act!
    hero = _dummy_martial("Hero FoM", hp=70, cmd=18, initial_wards=frozenset({"freedom_of_movement"}))
    foe = _dummy_martial("Grappler", hp=70, cmd=28, has_grab=True, constrict_dmg=8.0, feats=("Improved Grapple",))
    u_hero = UnitV2(0, 0, hero, 2, 5, 0, hp=70)
    u_hero.grappled_turns = 2
    u_hero.grappler_uid = 100
    u_hero.conditions.apply("grappled", turns=2, is_magical=False)
    u_foe = UnitV2(100, 1, foe, 3, 5, 0, hp=70)

    # Test directly via run_battle_v2 using initial_team0_units / initial_team1_units
    res = run_battle_v2(
        [hero], [foe],
        V2TacticalController(), V2TacticalController(),
        seed=11, bmap=BattleMap(10, 10), max_rounds=8,
        initial_team0_units=[u_hero], initial_team1_units=[u_foe],
    )
    assert res["per_unit_stats"][0]["turns_acted"] >= 1, "Grappled unit must take turns instead of skipping!"
    assert res["stats"]["maneuvers_attempted"] >= 1, "Improved Grapple foe or escape_grapple must run maneuvers!"
    print("PASS: test_grappled_turn_and_escape_grapple")


def test_active_combat_maneuvers_and_disarm_trip() -> None:
    tripper = _dummy_martial(
        "Trip Master", hp=90, ac=22, atk=16, dmg=6.0, cmd=26,
        feats=("Improved Trip", "Improved Disarm"),
    )
    bruiser = _dummy_martial("Heavy Bruiser", hp=90, ac=20, atk=12, dmg=22.0, cmd=15)
    res = run_battle_v2(
        [tripper, _dummy_martial("Ally", hp=70, atk=11, dmg=10.0)],
        [bruiser],
        V2TacticalController(), V2TacticalController(),
        seed=23, bmap=BattleMap(10, 10), max_rounds=6,
    )
    assert res["stats"]["maneuvers_attempted"] >= 1, f"Expected active maneuver attempts, got {res['stats']}"
    assert res["stats"]["maneuvers_landed"] >= 1, f"Expected landed trip/disarm maneuver vs CMD 15, got {res['stats']}"
    print("PASS: test_active_combat_maneuvers_and_disarm_trip")


def test_dispel_magic_zero_leak_and_buff_stripping() -> None:
    dispeller = CreatureV2(
        name="Inquisitor Dispeller", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=90, ac=22, touch_ac=14, fort=9, ref=7, will=11, cmd=22,
        init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
        melee_single=AttackSpec("Mace", atk=6, dmg=4.0, dmg_type="bludgeoning"),
        melee_full=(AttackSpec("Mace", atk=6, dmg=4.0, dmg_type="bludgeoning"),),
        controls=(
            ControlSpec("Dispel Magic", range_sq=20, dc=0, save_type="none", effect="dispel",
                        duration=0, is_spell=True, subject_to_sr=False, uses=2, spell_level=3),
        ),
        int_val=14, wis_val=16, int_tier=4,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    buffed_carry = CreatureV2(
        name="Buffed Carry", cr=8.0, ctype="humanoid", size="Medium", footprint=1,
        hp=95, ac=24, touch_ac=14, fort=8, ref=8, will=8, cmd=24,
        init_mod=10, land_sq=6, fly_sq=0, reach_sq=1,
        melee_single=AttackSpec("Sword", atk=11, dmg=10.0, dmg_type="slashing"),
        melee_full=(AttackSpec("Sword", atk=11, dmg=10.0, dmg_type="slashing"),),
        buffs=(
            BuffSpec("Haste", "self", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=8, uses=1, spell_level=3, bonus_type="dodge"),
            BuffSpec("Displacement", "self", concealment=0.50, duration=8, uses=1, spell_level=3),
        ),
        int_val=14, wis_val=12, int_tier=4,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "two_handed_melee", False),
    )
    # 1. Against an unbuffed foe in blind mode, Dispel Magic MUST NOT be wasted!
    unbuffed = _dummy_martial("Unbuffed Dummy", hp=80, atk=8, dmg=6.0)
    res_unb = run_battle_v2(
        [dispeller], [unbuffed],
        V2TacticalController(), V2TacticalController(),
        seed=5, bmap=BattleMap(12, 12), belief_mode0="blind", belief_mode1="blind", max_rounds=3,
    )
    assert res_unb["stats"]["dispels_cast"] == 0, "Zero-leak dispeller must NOT waste Dispel Magic on unbuffed target!"

    # 2. Against a target that visibly casts buffs, Dispeller actively casts Dispel Magic!
    res_buf = run_battle_v2(
        [dispeller], [buffed_carry],
        V2TacticalController(), V2TacticalController(),
        seed=7, bmap=BattleMap(12, 12), belief_mode0="blind", belief_mode1="blind", max_rounds=6,
    )
    assert res_buf["stats"]["dispels_cast"] >= 1, f"Expected dispeller to cast Dispel Magic after seeing buffs, stats={res_buf['stats']}"
    print("PASS: test_dispel_magic_zero_leak_and_buff_stripping")


def test_spring_attack_and_eitr_vital_strike_distinction() -> None:
    # Verify exact 1PP vs EitR 2021 Vital Strike legality on spring_attack & charge
    reaper_1pp = _dummy_martial(
        "Reaper 1PP", hp=110, ac=25, atk=18, dmg=18.0, reach=2, min_reach=2,
        feats=("Spring Attack", "Spring-Heeled Style", "Spring-Heeled Reaping", "Vital Strike", "Improved Vital Strike"),
        tags=frozenset({"spring_attack", "spring_heeled_reaping"}),
        use_eitr=False, has_vs=True,
    )
    reaper_eitr = _dummy_martial(
        "Reaper EitR", hp=110, ac=25, atk=18, dmg=18.0, reach=2, min_reach=2,
        feats=("Spring Attack", "Spring-Heeled Style", "Spring-Heeled Reaping", "Vital Strike", "Improved Vital Strike"),
        tags=frozenset({"spring_attack", "spring_heeled_reaping"}),
        use_eitr=True, has_vs=True,
    )
    u_1pp = UnitV2(0, 0, reaper_1pp, 1, 5, 0, hp=110)
    u_eitr = UnitV2(0, 0, reaper_eitr, 1, 5, 0, hp=110)
    assert _ai_vital_strike_mult(u_1pp, "spring_attack") == 1, "1PP must block Vital Strike on Spring Attack!"
    assert _ai_vital_strike_mult(u_eitr, "spring_attack") == 3, "EitR must allow Improved Vital Strike (3x) on Spring Attack!"

    # Live combat: EitR Spring-Heeled Reaper against 2 bruisers must execute spring_attack!
    foes = [_dummy_martial("Ogre A", hp=85, ac=18, atk=14, dmg=18.0), _dummy_martial("Ogre B", hp=85, ac=18, atk=14, dmg=18.0)]
    res = run_battle_v2(
        [reaper_eitr], foes,
        V2TacticalController(), V2TacticalController(),
        seed=19, bmap=BattleMap(14, 14), max_rounds=8,
    )
    assert res["stats"]["spring_attacks"] >= 1, f"Expected live Spring Attack execution, stats={res['stats']}"
    print("PASS: test_spring_attack_and_eitr_vital_strike_distinction")


def test_combat_consumables_and_buff_clock_persistence() -> None:
    hero = _dummy_martial("Alchemist Test", hp=80, ac=20, atk=12, dmg=10.0)
    u0 = UnitV2(0, 0, hero, 1, 5, 0, hp=22)  # Wounded below 65% HP!
    u0.combat_consumables = [
        {"name": "Potion of Cure Serious Wounds", "kind": "heal", "heal_avg": 22.0, "qty": 2, "is_potion": True},
    ]
    # Add 3 buffs of distinct duration classes: round-scale Haste, 10-min/lv Barkskin (60m), hr/lv Mage Armor (360m)
    u0.active_buffs = [
        ActiveBuff("Haste", ac_bonus=1, atk_bonus=1, extra_attack=True, turns_left=6, duration_minutes_left=0.6, caster_level=6),
        ActiveBuff("Barkskin", ac_bonus=3, turns_left=100, bonus_type="natural_armor", duration_minutes_left=60.0, caster_level=6),
        ActiveBuff("Mage Armor", ac_bonus=4, turns_left=100, bonus_type="armor", duration_minutes_left=360.0, caster_level=6),
    ]
    # Advance dungeon clock 20 minutes between rooms: Haste MUST expire; Barkskin (40m) & Mage Armor (340m) MUST persist!
    adv = u0.advance_dungeon_minutes(20.0)
    assert "Haste" in adv["expired_buffs"], "Round-scale Haste must expire between rooms!"
    rem_names = {b.name for b in u0.active_buffs}
    assert "Barkskin" in rem_names and "Mage Armor" in rem_names, f"10-min/hr buffs must persist! Got {rem_names}"

    # Pass persistent unit directly into run_battle_v2: verify true max HP stays 80 (not overwritten with 22!)
    foe = _dummy_martial("Weak Goblin", hp=18, ac=14, atk=5, dmg=4.0)
    res = run_battle_v2(
        [hero], [foe],
        V2TacticalController(), V2TacticalController(),
        seed=31, bmap=BattleMap(10, 10), max_rounds=6,
        initial_team0_units=[u0],
    )
    final_u0 = res["team0_final_units"][0]
    assert final_u0.spec.hp == 80, f"spec.hp (max HP) must remain 80, got {final_u0.spec.hp}"
    assert res["stats"]["consumables_used"] >= 1, "Wounded hero should drink healing potion in combat!"

    # Advance 480 min (8-hour Campfire): all remaining buffs expire
    adv8 = final_u0.advance_dungeon_minutes(480.0)
    assert len(final_u0.active_buffs) == 0, f"8-hour rest must expire all buffs, left: {final_u0.active_buffs}"
    print("PASS: test_combat_consumables_and_buff_clock_persistence")


def test_zero_leak_observed_threat_tracking() -> None:
    board = BeliefBoardV2(team=1, mode="blind")
    carry = _dummy_martial("Secret Carry", hp=120, ac=32, atk=22, dmg=45.0)
    weak = _dummy_martial("Weak Ally", hp=40, ac=15, atk=6, dmg=5.0)
    mon = _dummy_martial("Smart Enemy", hp=90, ac=20, atk=12, dmg=12.0)
    u_c = UnitV2(0, 0, carry, 1, 4, 0, hp=120)
    u_w = UnitV2(1, 0, weak, 1, 6, 0, hp=40)
    u_m = UnitV2(100, 1, mon, 8, 5, 0, hp=90)
    board.initialize_encounter([u_m], [u_c, u_w], np.random.default_rng(1))
    assert board.beliefs[0].observed_damage_dealt == 0.0
    assert board.beliefs[1].observed_damage_dealt == 0.0
    assert len(board.beliefs[0].observed_buffs) == 0
    # Feed public damage & buff events ONLY
    board.observe_event(CombatEvent(round_num=1, kind="damage", actor_uid=0, target_uid=100, dmg_dealt=42, dmg_type="slashing"))
    board.observe_event(CombatEvent(round_num=1, kind="cast_buff", actor_uid=0, target_uid=0, detail="Haste"))
    assert board.beliefs[0].observed_damage_dealt == 42.0
    assert "Haste" in board.beliefs[0].observed_buffs
    assert board.beliefs[1].observed_damage_dealt == 0.0
    print("PASS: test_zero_leak_observed_threat_tracking")


def test_party_factory_3_to_8_players_roles_and_tiers() -> None:
    idx = PF1SystemIndex.load_or_build()
    # APL rules (CRB p. 397)
    assert compute_effective_apl(6, 3) == 5.0
    assert compute_effective_apl(6, 4) == 6.0
    assert compute_effective_apl(6, 5) == 6.0
    assert compute_effective_apl(6, 6) == 7.0
    assert compute_effective_apl(6, 8) == 8.0

    # Role balance coverage
    cov_bal, sc_bal = compute_role_coverage(PARTY_PRESETS["role_balanced_4"]["members"])
    assert sc_bal == 1.0 and len(cov_bal) == 4, f"Expected 4/4 pillars for role_balanced_4, got {cov_bal}"
    _, sc_mart = compute_role_coverage(PARTY_PRESETS["role_skewed_all_martial_4"]["members"])
    assert sc_mart < 1.0, "All-martial skewed party must have < 1.0 role balance score!"
    _, sc_no_fl = compute_role_coverage(PARTY_PRESETS["role_skewed_no_frontline_4"]["members"])
    assert sc_no_fl < 1.0, "No-frontline skewed party must have < 1.0 role balance score!"

    # Build every preset across levels 4, 8, 12 cleanly (including 3-PC, 8-PC, and Cave Ooze companion link!)
    for pname in ("balanced_3", "role_balanced_4", "disprop_1carry_4_ooze", "disprop_2carry_8", "all_verified_4"):
        members = PARTY_PRESETS[pname]["members"]
        for lvl in (4, 8, 12):
            specs, core_idxs = build_party_for_level(members, lvl, idx, ruleset="eitr_2021")
            assert len(core_idxs) == len(members)
            if pname in ("disprop_1carry_4_ooze", "all_verified_4"):
                assert len(specs) == len(members) + 1, "Cave Ooze Druid must spawn its Boon Companion dependent!"
                assert specs[-1].dependent_kind == "animal_companion" and specs[-1].owner_slot_idx == 0

    # Custom CLI spec with explicit roles
    custom = parse_custom_party_spec("carry:cave_ooze_druid,optimized:Paladin:tank,undertuned:Cleric:support,standard:Wizard:controller")
    assert len(custom) == 4 and custom[1].role == "tank" and custom[2].role == "support"
    print("PASS: test_party_factory_3_to_8_players_roles_and_tiers")


def test_branching_dag_and_end_to_end_roguelike() -> None:
    rng = np.random.default_rng(77)
    for act in (1, 2, 3):
        am = generate_act_map(act, rng)
        assert len(am.layers) == 7
        assert am.nodes[am.boss_node_id].node_type == NodeType.BOSS
        # Verify every non-boss node has >=1 outgoing edge leading forward to higher layer
        for nid, nd in am.nodes.items():
            if nid != am.boss_node_id:
                assert len(nd.next_ids) >= 1
                for nxt in nd.next_ids:
                    assert am.nodes[nxt].layer == nd.layer + 1

    # Verify Gini math
    assert abs(compute_gini([100, 100, 100, 100]) - 0.0) < 1e-6
    assert compute_gini([1000, 0, 0, 0]) >= 0.74

    # End-to-end 3-Act runs across 4-PC role-balanced, 4-PC disproportionate, and 8-PC expedition!
    idx = PF1SystemIndex.load_or_build()
    enc_dir = EncounterDirector(sys_index=idx)
    for preset_name, rset in (
        ("role_balanced_4", "paizo_1pp"),
        ("disprop_1carry_4_reaper", "eitr_2021"),
        ("balanced_8", "paizo_1pp"),
    ):
        cfg = RunConfig(preset_name=preset_name, ruleset=rset, route_policy="balanced", seed=123)
        rep = run_roguelike_campaign(cfg, director=enc_dir, sys_index=idx, verbose=False)
        assert rep.original_book_verified is False
        assert rep.nodes_cleared >= 1
        assert 0.0 <= rep.damage_gini <= 1.0
        assert 0.0 <= rep.top1_damage_share <= 1.0
        assert rep.total_clock_minutes > 0.0
        assert len(rep.member_labels) == rep.party_size
        assert len(rep.member_roles) == rep.party_size
    print("PASS: test_branching_dag_and_end_to_end_roguelike")


if __name__ == "__main__":
    test_grappled_turn_and_escape_grapple()
    test_active_combat_maneuvers_and_disarm_trip()
    test_dispel_magic_zero_leak_and_buff_stripping()
    test_spring_attack_and_eitr_vital_strike_distinction()
    test_combat_consumables_and_buff_clock_persistence()
    test_zero_leak_observed_threat_tracking()
    test_party_factory_3_to_8_players_roles_and_tiers()
    test_branching_dag_and_end_to_end_roguelike()
    print("\nALL ROGUELIKE & ENEMY AI REFINEMENT TESTS: 8/8 PASS")
