#!/usr/bin/env python3
"""Comprehensive regression and unit tests for PF1e Creative Magic, Figments,
Concentration & Information Asymmetry Runtime (`engine/illusion_runtime.py`).

Covers:
  1. Gnome Illusionist build JSON loader & canonical illusion spell catalog.
  2. Zero-leak disbelief (no free Will save on sight, explicit interaction action
     costs, physical proof auto-disbelief, communicated proof +4, Persistent rod).
  3. Multi-round concentration, `Effortless Trickery` swift concentration,
     `Extended Illusions` autopilot juggling, and damage concentration checks.
  4. Sensory bypasses & counters (`True Seeing` + `Mind Blank` override,
     `See Invisibility`, `Blindsight`, `Tremorsense` vs flight, `Scent` vs
     `Silent Image` / `Major Image`).
  5. `Conceal Spell` opposed Bluff/Sense Motive + Sleight of Hand/Perception,
     `BeliefBoardV2` cast-tell suppression, and AoO/counterspell prevention.
  6. `Threatening Illusion` flanking & `Shadow Gambit` heads-I-win damage snap.
  7. `Fleeting Spell` swift dismissal (one-way ambush wall + fake bridge pit trap).
  8. Defensive glamers (`Mirror Image`, `Displacement`, `Invisibility Field`) under
     `True Seeing` with and without `Mind Blank`.
  9. Pre-combat scouting (`Gloves of Reconnaissance` + Stealth vs Perception).
 10. Wave-2 `IllusionSimAdapter` lifecycle hooks.
 11. Determinism and empirical invariants on `out/pf1_illusion_combat_benchmark.json`.
"""
from __future__ import annotations

import json
import pathlib
import sys
from typing import Any, Dict

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.belief import BeliefBoardV2
from engine.illusion_runtime import (
    DEFAULT_BENCHMARK_OUT_PATH,
    DEFAULT_GNOME_BUILD_PATH,
    ILLUSION_OVERRIDE_ENGINE,
    ILLUSION_SPELL_CATALOG,
    IllusionBoard,
    IllusionSimAdapter,
    SensoryProfile,
    SUPPORTED_MODES,
    build_gnome_illusionist_unit,
    load_gnome_illusionist_profile,
    observer_key,
    run_illusion_benchmark,
    run_illusion_encounter,
)
from engine.spatial import BattleMap, dijkstra_move_map, has_los
from engine.types import AttackSpec, CreatureV2, UnitV2, VisibleAppearance


def _make_unit(
    uid: int,
    team: int,
    x: int,
    y: int,
    *,
    name: str = "Combatant",
    hp: int = 80,
    ac: int = 20,
    touch_ac: int = 14,
    will: int = 6,
    ref: int = 4,
    z: int = 0,
    fly_sq: int = 0,
    land_sq: int = 6,
    feats: tuple = (),
    wards: frozenset = frozenset(),
    armor_visual: str = "light_armor",
    weapon_visual: str = "shield_melee",
    energy_resist: tuple = (),
) -> UnitV2:
    atk = AttackSpec("Longsword", 14, 12.0, "slashing", frozenset({"magic"}))
    spec = CreatureV2(
        name=name,
        cr=10.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=hp,
        ac=ac,
        touch_ac=touch_ac,
        fort=8,
        ref=ref,
        will=will,
        cmd=22,
        init_mod=2,
        land_sq=land_sq,
        fly_sq=fly_sq,
        reach_sq=1,
        melee_full=(atk,),
        melee_single=atk,
        ranged_single=AttackSpec("Longbow", 14, 10.0, "piercing"),
        ranged_range_sq=16,
        energy_resist=energy_resist,
        appearance=VisibleAppearance("Medium", 1, "humanoid", armor_visual, weapon_visual, fly_sq > 0),
        feats=feats,
        initial_wards=wards,
        hit_dice=10,
    )
    return UnitV2(uid=uid, team=team, spec=spec, x=x, y=y, z=z, hp=hp)


def test_gnome_build_loader_and_spell_catalog() -> None:
    prof = load_gnome_illusionist_profile(DEFAULT_GNOME_BUILD_PATH)
    assert prof.original_book_verified is False
    assert prof.wizard_level == 12
    assert prof.int_mod == 7
    assert prof.illusion_dc(1) == 20   # 10 + 1 + 7 Int + 1 SF + 1 Gnome Magic
    assert prof.illusion_dc(3) == 22
    assert prof.effective_slot_level("Silent Image", threatening=True) == 1  # Magical Lineage (-1)
    assert prof.effective_slot_level("Major Image", threatening=True) == 4
    assert prof.extended_illusions_rounds == 6
    assert prof.bluff_mod == 26
    assert prof.sleight_of_hand_mod == 17
    assert prof.stealth_mod == 18
    assert prof.perception_mod == 19
    assert prof.has_effortless_trickery is True
    assert prof.has_threatening_illusion is True
    assert prof.has_shadow_gambit is True
    assert prof.has_conceal_spell is True
    assert prof.has_solid_shadows is True
    assert prof.has_fleeting_spell is True
    assert prof.has_gloves_of_reconnaissance is True
    assert prof.gloves_rounds_left == 10

    expected_spells = {
        "silent image",
        "minor image",
        "major image",
        "illusory wall",
        "hallucinatory terrain",
        "invisibility field",
        "greater invisibility",
        "mirror image",
        "displacement",
    }
    assert expected_spells.issubset(set(ILLUSION_SPELL_CATALOG.keys()))
    for tmpl in ILLUSION_SPELL_CATALOG.values():
        assert tmpl.original_book_verified is False


def test_zero_leak_no_free_save_on_sight_and_interaction_cost() -> None:
    bmap = BattleMap(width=12, height=10)
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    ally = _make_unit(1, 0, 2, 5, name="Ally")
    enemy1 = _make_unit(10, 1, 9, 5, name="Enemy Archer", will=4)
    enemy2 = _make_unit(11, 1, 9, 6, name="Enemy Ally", will=8)

    board = IllusionBoard()
    wall_cells = {(5, y) for y in range(2, 9)}
    wall = board.add_illusion(
        wiz,
        "Silent Image",
        cells=wall_cells,
        dc=prof.illusion_dc(1),
        kind="wall",
        extended_illusions_rounds=6,
        briefed_allies=[ally],
    )

    # Zero-leak CRB p. 212: enemies get NO free Will save on placement or sight!
    assert observer_key(wiz) in wall.disbelieved_by
    assert observer_key(ally) in wall.disbelieved_by
    assert observer_key(enemy1) not in wall.disbelieved_by
    assert observer_key(enemy1) not in wall.interacted_by

    # LOS is blocked for unbelieving enemy1, clear for caster and briefed ally
    assert board.has_los_with_illusions(bmap, enemy1, ally) is False
    assert board.has_los_with_illusions(bmap, ally, enemy1) is True
    assert board.has_los_with_illusions(bmap, wiz, enemy1) is True
    # Sight check STILL did not grant a free save
    assert observer_key(enemy1) not in wall.disbelieved_by
    assert observer_key(enemy1) not in wall.interacted_by

    # Zero-leak BattleMap projection forces enemy1 to route around wall (cannot enter wall cells)
    proj = board.effective_battle_map_for_observer(bmap, enemy1)
    dmap_enemy = dijkstra_move_map(enemy1, [enemy1], proj, max_cost=6)
    assert (5, 5) not in dmap_enemy
    dmap_real = dijkstra_move_map(enemy1, [enemy1], bmap, max_cost=6)
    assert (5, 5) in dmap_real

    # Explicit study interaction requires and consumes move action on TurnActionBudget
    enemy1.action_budget.start_turn()
    enemy1.action_budget.spend_move()
    enemy1.action_budget.spend_standard()
    no_act = board.interact_with_illusion(enemy1, wall.effect_id, "study", np.random.default_rng(1))
    assert no_act.action_succeeded is False
    assert no_act.rolled is False
    assert no_act.reason == "no_move_action_remaining"

    # With a fresh turn, study spends move action and rolls Will save (will=-5 vs DC 20 fails on non-20)
    enemy_low_will = _make_unit(13, 1, 9, 4, name="Low-Will Brute", will=-5)
    enemy_low_will.action_budget.start_turn()
    study_res = board.interact_with_illusion(enemy_low_will, wall.effect_id, "study", np.random.default_rng(1))
    assert study_res.action_succeeded is True
    assert study_res.action_spent == "move"
    assert study_res.rolled is True
    assert study_res.disbelieved is False
    assert enemy_low_will.action_budget.move_left == 0
    assert enemy_low_will.action_budget.standard_left == 1

    # Non-disbeliever cannot communicate proof
    assert board.communicate_proof(wall.effect_id, enemy_low_will, [enemy2], np.random.default_rng(3)) == {}

    # Physical proof (walking straight through illusory stone wall) spends a move action and auto-disbelieves without rolling!
    enemy1.action_budget.start_turn()
    proof_res = board.interact_with_illusion(enemy1, wall.effect_id, "move_through", np.random.default_rng(2))
    assert proof_res.disbelieved is True
    assert proof_res.auto_proof is True
    assert proof_res.rolled is False
    assert observer_key(enemy1) in wall.disbelieved_by
    assert board.has_los_with_illusions(bmap, enemy1, ally) is True

    # Communicated proof from disbelieving ally grants +4 Will save bonus!
    comm = board.communicate_proof(wall.effect_id, enemy1, [enemy2], np.random.default_rng(9))
    k2 = observer_key(enemy2)
    assert k2 in wall.communicated_proof_by
    assert k2 in comm
    assert comm[k2].proof_bonus == 4
    assert comm[k2].rolled is True

    # Persistent Metamagic Rod forces 2 d20 Will rolls
    p_wall = board.add_illusion(wiz, "Silent Image", cells={(6, 5)}, dc=20, kind="wall", persistent_rod=True)
    enemy3 = _make_unit(12, 1, 8, 5, name="Enemy3", will=8)
    enemy3.action_budget.start_turn()
    pres = board.interact_with_illusion(enemy3, p_wall.effect_id, "attack", np.random.default_rng(11))
    assert pres.action_spent == "standard"
    assert enemy3.action_budget.standard_left == 0
    assert len(pres.d20_rolls) == 2


def test_concentration_effortless_trickery_and_extended_illusions_juggling() -> None:
    board = IllusionBoard()

    # 1. Caster WITHOUT Effortless Trickery spends STANDARD action to concentrate
    plain_wiz = _make_unit(1, 0, 1, 1, name="Plain Wizard", feats=())
    plain_wiz.action_budget.start_turn()
    e_plain = board.add_illusion(plain_wiz, "Silent Image", cells={(4, 4)}, dc=18, extended_illusions_rounds=0)
    board.advance_caster_turn(plain_wiz.uid)
    plain_wiz.action_budget.start_turn()
    c_std = board.maintain_concentration(plain_wiz, e_plain.effect_id, has_effortless_trickery=False, round_num=2)
    assert c_std.maintained is True
    assert c_std.action_used == "standard"
    assert plain_wiz.action_budget.standard_left == 0
    assert plain_wiz.action_budget.swift_left == 1

    # Failing to maintain without Extended Illusions expires the figment on next turn
    board.advance_caster_turn(plain_wiz.uid)
    plain_wiz.action_budget.start_turn()
    tick_expire = board.advance_caster_turn(plain_wiz.uid)
    assert e_plain.effect_id in tick_expire["expired"]
    assert e_plain.active is False

    # 2. Gnome Illusionist WITH Effortless Trickery + Extended Illusions (+6 autopilot rounds):
    #    Dual-illusion juggling + standard action free to cast a 3rd spell!
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    wiz.action_budget.start_turn()
    wall = board.add_illusion(
        wiz,
        "Silent Image",
        cells={(5, 4), (5, 5)},
        dc=prof.illusion_dc(1),
        kind="wall",
        extended_illusions_rounds=prof.extended_illusions_rounds,
        round_num=1,
    )
    assert wall.is_concentrating is True
    assert wall.extended_rounds_max == 6

    # Turn 2: cast Threatening Silent Image -> Wall automatically shifts to Extended Illusions autopilot (+6 rds)!
    board.advance_caster_turn(wiz.uid)
    wiz.action_budget.start_turn()
    assert wiz.action_budget.spend_standard() is True
    flanker = board.add_illusion(
        wiz,
        "Silent Image",
        cells={(7, 5)},
        dc=prof.illusion_dc(1),
        kind="fake_creature",
        threatening_illusion=True,
        extended_illusions_rounds=prof.extended_illusions_rounds,
        round_num=2,
    )
    assert wall.active is True
    assert wall.is_on_autopilot() is True
    assert wall.extended_rounds_remaining == 6
    assert flanker.is_concentrating is True

    # Turn 3: autopilot ticks wall (6 -> 5), Effortless Trickery spends SWIFT to maintain & pilot flanker,
    #         leaving STANDARD action free to cast Spell #3!
    tick3 = board.advance_caster_turn(wiz.uid)
    assert wall.effect_id in tick3["autopilot_ticked"]
    assert wall.extended_rounds_remaining == 5
    wiz.action_budget.start_turn()
    c_swift = board.maintain_concentration(
        wiz, flanker.effect_id, has_effortless_trickery=True, move_cells={(8, 6)}, round_num=3
    )
    assert c_swift.maintained is True
    assert c_swift.action_used == "swift"
    assert flanker.cells == frozenset({(8, 6)})
    assert wiz.action_budget.swift_left == 0
    assert wiz.action_budget.standard_left == 1  # Free to cast a fresh spell!

    # Cannot use swift concentration twice in the same round
    c_dup = board.maintain_concentration(wiz, flanker.effect_id, has_effortless_trickery=True, round_num=3)
    assert c_dup.maintained is False

    # High damage fails concentration check -> drops flanker cleanly into Extended Illusions autopilot!
    dmg_res = board.check_concentration_on_damage(wiz, damage_taken=60, rng=np.random.default_rng(1), caster_level=12, casting_stat_mod=7)
    assert dmg_res is not None
    assert dmg_res.maintained is False
    assert dmg_res.shifted_to_autopilot is True
    assert flanker.is_on_autopilot() is True
    assert flanker.extended_rounds_remaining == 6

    # Tick remaining 5 rounds on wall until exact expiration
    for _ in range(5):
        board.advance_caster_turn(wiz.uid)
    assert wall.active is False


def test_sensory_bypasses_true_seeing_mind_blank_blindsight_tremorsense_scent() -> None:
    board = IllusionBoard()
    wiz_no_mb, prof = build_gnome_illusionist_unit(uid=0, team=0, x=2, y=5, mind_blank_active=False)
    wiz_mb, _ = build_gnome_illusionist_unit(uid=1, team=0, x=2, y=6, mind_blank_active=True)

    silent_fig = board.add_illusion(wiz_no_mb, "Silent Image", cells={(5, 5)}, dc=20, kind="fake_creature", z=0, extended_illusions_rounds=6)
    major_fig = board.add_illusion(wiz_no_mb, "Major Image", cells={(5, 6)}, dc=22, kind="fake_creature", z=0, extended_illusions_rounds=6)
    hover_fig = board.add_illusion(wiz_no_mb, "Silent Image", cells={(5, 7)}, dc=20, kind="fake_creature", z=2, extended_illusions_rounds=6)
    invis_no_mb = board.add_illusion(wiz_no_mb, "Invisibility Field", cells={(2, 5)}, dc=23, target_uid=wiz_no_mb.uid)
    invis_mb = board.add_illusion(wiz_mb, "Invisibility Field", cells={(2, 6)}, dc=23, target_uid=wiz_mb.uid)
    disp_no_mb = board.add_illusion(wiz_no_mb, "Displacement", cells={(2, 5)}, dc=22, target_uid=wiz_no_mb.uid)
    disp_mb = board.add_illusion(wiz_mb, "Displacement", cells={(2, 6)}, dc=22, target_uid=wiz_mb.uid)

    obs_near = _make_unit(10, 1, 6, 5, name="Near Observer", z=0)
    obs_far = _make_unit(11, 1, 35, 5, name="Far Observer", z=0)

    # 1. True Seeing (120 ft = 24 sq) vs Mind Blank
    ts = SensoryProfile(true_seeing=True, true_seeing_range_sq=24)
    assert board.evaluate_senses(obs_near, silent_fig, ts).bypassed is True
    assert board.evaluate_senses(obs_far, silent_fig, ts).bypassed is False  # Beyond 120 ft!
    assert board.evaluate_senses(obs_near, invis_no_mb, ts, target_unit=wiz_no_mb, caster_unit=wiz_no_mb).bypassed is True
    assert board.evaluate_senses(obs_near, disp_no_mb, ts, target_unit=wiz_no_mb, caster_unit=wiz_no_mb).bypassed is True

    # Mind Blank FOILS True Seeing on warded creature's Invisibility Field & Displacement!
    res_mb_invis = board.evaluate_senses(obs_near, invis_mb, ts, target_unit=wiz_mb, caster_unit=wiz_mb)
    assert res_mb_invis.bypassed is False
    assert res_mb_invis.foiled_by_mind_blank is True
    res_mb_disp = board.evaluate_senses(obs_near, disp_mb, ts, target_unit=wiz_mb, caster_unit=wiz_mb)
    assert res_mb_disp.bypassed is False
    assert res_mb_disp.foiled_by_mind_blank is True

    # 2. See Invisibility: beats Invisibility (without Mind Blank), NOT Displacement or figments!
    si = SensoryProfile(see_invisibility=True)
    assert board.evaluate_senses(obs_near, invis_no_mb, si, target_unit=wiz_no_mb, caster_unit=wiz_no_mb).bypassed is True
    assert board.evaluate_senses(obs_near, invis_mb, si, target_unit=wiz_mb, caster_unit=wiz_mb).bypassed is False
    assert board.evaluate_senses(obs_near, disp_no_mb, si, target_unit=wiz_no_mb, caster_unit=wiz_no_mb).bypassed is False
    assert board.evaluate_senses(obs_near, silent_fig, si).bypassed is False

    # 3. Blindsight: beats visual illusions AND is NOT foiled by Mind Blank (non-magical sense!)
    bs = SensoryProfile(blindsight_sq=6)
    assert board.evaluate_senses(obs_near, silent_fig, bs).bypassed is True
    assert board.evaluate_senses(obs_near, major_fig, bs).bypassed is True
    assert board.evaluate_senses(obs_near, invis_mb, bs, target_unit=wiz_mb, caster_unit=wiz_mb).bypassed is True
    assert board.evaluate_senses(obs_far, silent_fig, bs).bypassed is False  # Out of Blindsight range

    # 4. Tremorsense: provides sensory evidence on grounded fake_creature (z=0) WITHOUT auto-disbelieving visual figment,
    #    defeated by hovering/airborne (z>0), pinpoints grounded invis!
    trem = SensoryProfile(tremorsense_sq=6)
    res_trem_sil = board.evaluate_senses(obs_near, silent_fig, trem)
    assert res_trem_sil.bypassed is False
    assert res_trem_sil.provides_evidence is True
    assert res_trem_sil.sense_triggered == "tremorsense"
    res_trem_hov = board.evaluate_senses(obs_near, hover_fig, trem)
    assert res_trem_hov.bypassed is False and res_trem_hov.provides_evidence is False
    res_trem_inv = board.evaluate_senses(obs_near, invis_no_mb, trem, target_unit=wiz_no_mb)
    assert res_trem_inv.bypassed is False
    assert res_trem_inv.pinpointed_only is True

    # 5. Scent: provides sensory evidence on Silent Image (no smell) WITHOUT auto-disbelieving visual figment;
    #    DEFEATED by Major Image (olfactory + thermal, CRB p. 308)!
    scent = SensoryProfile(scent=True, scent_range_sq=6)
    res_scent_sil = board.evaluate_senses(obs_near, silent_fig, scent)
    assert res_scent_sil.bypassed is False
    assert res_scent_sil.provides_evidence is True
    assert res_scent_sil.sense_triggered == "scent"
    res_scent_maj = board.evaluate_senses(obs_near, major_fig, scent)
    assert res_scent_maj.bypassed is False
    assert res_scent_maj.provides_evidence is False
    assert res_scent_maj.sense_triggered == "scent_foiled"


def test_conceal_spell_opposed_checks_belief_suppression_and_aoo_counterspell() -> None:
    board = IllusionBoard()
    # Give caster non-robe appearance so BeliefBoard starts with inferred_caster=False!
    caster = _make_unit(0, 0, 2, 5, name="Stealth Illusionist", armor_visual="light_armor", weapon_visual="shield_melee")
    enemy_low = _make_unit(10, 1, 6, 5, name="Duped Mage")
    enemy_sharp = _make_unit(11, 1, 6, 6, name="Eagle-Eyed Inquisitor")

    enemy_belief = BeliefBoardV2(team=1, mode="blind")
    enemy_belief.initialize_encounter([enemy_low, enemy_sharp], [caster], rng=np.random.default_rng(5))
    assert enemy_belief.beliefs[caster.uid].inferred_caster is False

    # Case A: +26 Bluff / +17 Sleight vs low Sense Motive (+0) / Perception (+0) -> fully concealed!
    senses_low = {10: SensoryProfile(perception_mod=0, sense_motive_mod=0, spellcraft_mod=15)}
    cres_ok = board.resolve_conceal_spell(
        caster,
        "Silent Image",
        1,
        [enemy_low],
        senses_low,
        np.random.default_rng(42),
        caster_bluff_mod=26,
        caster_sleight_mod=17,
        enemy_belief_board=enemy_belief,
        round_num=1,
        has_silent_rod=True,
    )
    assert cres_ok.fully_concealed is True
    assert cres_ok.belief_event_suppressed is True
    assert observer_key(enemy_low) in cres_ok.concealed_from
    assert observer_key(enemy_low) in cres_ok.spellcraft_suppressed_for
    assert observer_key(enemy_low) in cres_ok.aoo_prevented_for
    assert observer_key(enemy_low) in cres_ok.counterspell_prevented_for
    # Zero leak into enemy BeliefBoardV2!
    assert enemy_belief.beliefs[caster.uid].inferred_caster is False

    # Case B: Caster behind opaque illusory wall -> observer cannot see hands (can_see_caster == False)
    bmap = BattleMap(12, 12)
    board.add_illusion(caster, "Silent Image", cells={(4, y) for y in range(2, 9)}, dc=20, kind="wall")
    senses_wall = {11: SensoryProfile(perception_mod=40, sense_motive_mod=0)}  # Huge Perception, low Sense Motive
    cres_wall = board.resolve_conceal_spell(
        caster,
        "Major Image",
        3,
        [enemy_sharp],
        senses_wall,
        np.random.default_rng(7),
        caster_bluff_mod=26,
        caster_sleight_mod=0,
        enemy_belief_board=enemy_belief,
        bmap=bmap,
        round_num=2,
    )
    assert cres_wall.observer_checks[observer_key(enemy_sharp)]["can_see_caster"] is False
    assert cres_wall.fully_concealed is True

    # Case C: Spotted by super-observant enemy in open sight -> updates BeliefBoardV2!
    senses_spot = {11: SensoryProfile(perception_mod=35, sense_motive_mod=35)}
    cres_spot = board.resolve_conceal_spell(
        caster,
        "Major Image",
        3,
        [enemy_sharp],
        senses_spot,
        np.random.default_rng(8),
        caster_bluff_mod=5,
        caster_sleight_mod=5,
        enemy_belief_board=enemy_belief,
        round_num=3,
    )
    assert cres_spot.fully_concealed is False
    assert cres_spot.belief_event_suppressed is False
    assert observer_key(enemy_sharp) in cres_spot.spotted_by
    assert enemy_belief.beliefs[caster.uid].inferred_caster is True


def test_threatening_illusion_flanking_and_shadow_gambit_heads_i_win() -> None:
    bmap = BattleMap(12, 12)
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    rogue = _make_unit(2, 0, 5, 5, name="Rogue")
    enemy = _make_unit(10, 1, 6, 5, name="Ogre", hp=90, will=4)
    units = [wiz, rogue, enemy]

    board = IllusionBoard()
    # Alone: not flanking
    assert board.is_flanking_with_illusions(rogue, enemy, units, bmap) == (False, None)

    # Place Threatening Major Image (L3) on opposite side (7, 5)
    fig = board.add_illusion(
        wiz,
        "Major Image",
        cells={(7, 5)},
        dc=prof.illusion_dc(3),
        kind="fake_creature",
        threatening_illusion=True,
        briefed_allies=[rogue],
    )
    is_flank, src_id = board.is_flanking_with_illusions(rogue, enemy, units, bmap)
    assert is_flank is True
    assert src_id == fig.effect_id

    # Enemy ignores figment -> caster snaps Shadow Gambit for 3d6 real fire damage (Will half)!
    boards = {0: BeliefBoardV2(0, mode="blind"), 1: BeliefBoardV2(1, mode="blind")}
    boards[0].initialize_encounter([wiz, rogue], [enemy], rng=np.random.default_rng(1))
    boards[1].initialize_encounter([enemy], [wiz, rogue], rng=np.random.default_rng(1))

    wiz.action_budget.start_turn()
    hp_before = enemy.hp
    sg = board.trigger_shadow_gambit(
        wiz, fig.effect_id, enemy, np.random.default_rng(12), damage_type="fire", round_num=2, boards=boards
    )
    assert sg.succeeded is True
    assert sg.figment_ended is True
    assert fig.active is False
    assert sg.spell_level == 3
    assert 3 <= sg.raw_damage <= 18
    assert sg.final_damage > 0
    assert enemy.hp == hp_before - sg.final_damage
    assert wiz.action_budget.standard_left == 0

    # Once figment ended, flanking stops
    assert board.is_flanking_with_illusions(rogue, enemy, units, bmap) == (False, None)

    # Inner Sea Magic p. 12: Shadow Gambit against a disbelieved figment still deals HALF damage (not 0)!
    fig2 = board.add_illusion(wiz, "Silent Image", cells={(7, 5)}, dc=20, kind="fake_creature", threatening_illusion=True)
    fig2.disbelieved_by.add(observer_key(enemy))
    assert board.is_flanking_with_illusions(rogue, enemy, units, bmap) == (False, None)
    wiz.action_budget.start_turn()
    hp_before_half = enemy.hp
    sg_half = board.trigger_shadow_gambit(
        wiz, fig2.effect_id, enemy, np.random.default_rng(4), damage_type="fire", delivery="ref"
    )
    assert sg_half.succeeded is True
    assert sg_half.disbelieved_half is True
    assert sg_half.reason == "shadow_gambit_disbelieved_half"
    assert sg_half.save_type == "ref"
    assert sg_half.final_damage <= sg_half.raw_damage // 2
    assert enemy.hp == hp_before_half - sg_half.final_damage


def test_fleeting_spell_swift_dismissal_wall_ambush_and_fake_bridge_pit() -> None:
    bmap = BattleMap(12, 12)
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    ally = _make_unit(1, 0, 2, 5, name="Archer Ally")
    enemy = _make_unit(10, 1, 8, 5, name="Enemy", hp=70, ref=1)
    flyer = _make_unit(11, 1, 6, 5, name="Flying Gargoyle", hp=70, fly_sq=12)

    board = IllusionBoard()

    # 1. Non-fleeting dismissal costs STANDARD action
    norm_wall = board.add_illusion(wiz, "Silent Image", cells={(5, 4), (5, 5), (5, 6)}, dc=20, kind="wall", fleeting=False)
    wiz.action_budget.start_turn()
    res_norm = board.dismiss_illusion(wiz, norm_wall.effect_id)
    assert res_norm.dismissed is True
    assert res_norm.action_used == "standard"
    assert wiz.action_budget.standard_left == 0
    assert wiz.action_budget.swift_left == 1

    # 2. Fleeting wall dismissal costs SWIFT action -> standard action stays free & LOS opens immediately!
    fl_wall = board.add_illusion(wiz, "Silent Image", cells={(5, 4), (5, 5), (5, 6)}, dc=20, kind="wall", fleeting=True)
    assert board.has_los_with_illusions(bmap, enemy, ally) is False
    wiz.action_budget.start_turn()
    res_fl = board.dismiss_illusion(wiz, fl_wall.effect_id)
    assert res_fl.dismissed is True
    assert res_fl.action_used == "swift"
    assert wiz.action_budget.swift_left == 0
    assert wiz.action_budget.standard_left == 1
    assert board.has_los_with_illusions(bmap, enemy, ally) is True

    # 3. Fleeting fake bridge over 20-ft real pit drops grounded enemy (prone + 2d6 dmg) while flyer hovers!
    enemy.x, enemy.y = 6, 4
    pit_cells = {(6, 4), (6, 5)}
    bridge = board.add_illusion(
        wiz,
        "Silent Image",
        cells=pit_cells,
        dc=20,
        kind="bridge_over_pit",
        fleeting=True,
        real_pit_cells=pit_cells,
        pit_depth_ft=20,
    )
    wiz.action_budget.start_turn()
    hp_before = enemy.hp
    res_pit = board.dismiss_illusion(wiz, bridge.effect_id, units=[enemy, flyer], rng=np.random.default_rng(1))
    assert res_pit.dismissed is True
    assert res_pit.action_used == "swift"
    victims_by_uid = {v["uid"]: v for v in res_pit.pit_victims}
    assert victims_by_uid[enemy.uid]["fell"] is True
    assert 2 <= victims_by_uid[enemy.uid]["damage"] <= 12
    assert enemy.hp == hp_before - victims_by_uid[enemy.uid]["damage"]
    assert enemy.prone is True
    assert victims_by_uid[flyer.uid]["fell"] is False
    assert victims_by_uid[flyer.uid]["damage"] == 0


def test_defensive_glamers_mirror_image_displacement_and_mind_blank_attack_filter() -> None:
    board = IllusionBoard()
    attacker = _make_unit(10, 1, 3, 5, name="True-Seeing Boss")
    wiz_no_mb, _ = build_gnome_illusionist_unit(uid=0, team=0, x=2, y=5, mind_blank_active=False)
    wiz_mb, _ = build_gnome_illusionist_unit(uid=1, team=0, x=2, y=6, mind_blank_active=True)

    mi_no = board.add_illusion(wiz_no_mb, "Mirror Image", cells={(2, 5)}, dc=21, target_uid=wiz_no_mb.uid, mirror_images_override=4)
    board.add_illusion(wiz_no_mb, "Displacement", cells={(2, 5)}, dc=22, target_uid=wiz_no_mb.uid)
    mi_mb = board.add_illusion(wiz_mb, "Mirror Image", cells={(2, 6)}, dc=21, target_uid=wiz_mb.uid, mirror_images_override=4)
    board.add_illusion(wiz_mb, "Displacement", cells={(2, 6)}, dc=22, target_uid=wiz_mb.uid)

    ts = SensoryProfile(true_seeing=True, true_seeing_range_sq=24)

    # Without Mind Blank: True Seeing pierces BOTH Displacement and Mirror Image on every attack!
    for i in range(20):
        res = board.resolve_defensive_glamer_on_attack(
            attacker, wiz_no_mb, attack_roll=25, target_ac=20, raw_damage=30.0, rng=np.random.default_rng(100 + i), attacker_senses=ts
        )
        assert res["hit_real_target"] is True
        assert res["true_seeing_pierced"] is True
        assert res["damage_prevented"] == 0.0
    assert mi_no.mirror_images_remaining == 4  # Never even rolled against images because True Seeing saw through them!

    # With Mind Blank: True Seeing is FOILED -> Displacement (50%) + Mirror Image prevent ~55%+ of hits!
    rng_mb = np.random.default_rng(2026)
    blocked_cnt = 0
    for _ in range(60):
        res = board.resolve_defensive_glamer_on_attack(
            attacker, wiz_mb, attack_roll=25, target_ac=20, raw_damage=30.0, rng=rng_mb, attacker_senses=ts
        )
        assert res["mind_blank_foiled_true_seeing"] is True
        assert res["true_seeing_pierced"] is False
        if res["blocked_by"] in ("concealment", "mirror_image"):
            blocked_cnt += 1
            assert res["damage_prevented"] == 30.0
    assert blocked_cnt >= 25
    assert mi_mb.mirror_images_remaining < 4  # At least some images popped!


def test_precombat_scouting_gloves_of_reconnaissance_and_surprise_round() -> None:
    board = IllusionBoard()
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    _, prof_no_gloves = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    enemies = [_make_unit(10, 1, 9, 5, name="Guard1"), _make_unit(11, 1, 9, 6, name="Guard2")]
    enemy_senses = {10: SensoryProfile(perception_mod=6), 11: SensoryProfile(perception_mod=6)}

    assert prof.gloves_rounds_left == 10
    sres = board.resolve_precombat_scouting(
        [wiz], enemies, enemy_senses, prof, np.random.default_rng(7), use_gloves=True
    )
    sres_off = board.resolve_precombat_scouting(
        [wiz], enemies, enemy_senses, prof_no_gloves, np.random.default_rng(7), use_gloves=False
    )
    # UE p. 252: Gloves of Reconnaissance map enemy positions without adding Stealth bonus or enemy Perception penalty
    assert sres.used_gloves is True
    assert sres.gloves_rounds_remaining == 9
    assert sres.enemy_positions_mapped is True
    assert sres.pre_staged_allowed is True
    assert sres.party_stealth_roll == sres_off.party_stealth_roll
    assert sres.max_enemy_perception_roll == sres_off.max_enemy_perception_roll
    assert sres.surprise_round_granted is True


def test_wave2_illusion_sim_adapter_hooks() -> None:
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    rogue = _make_unit(1, 0, 5, 5, name="Rogue")
    enemy = _make_unit(10, 1, 6, 5, name="Guard", armor_visual="light_armor", weapon_visual="shield_melee")
    bmap = BattleMap(12, 12)

    adapter = IllusionSimAdapter()
    adapter.register_caster_profile(wiz.uid, prof)
    adapter.register_unit_senses(enemy.uid, SensoryProfile(perception_mod=2, sense_motive_mod=2))

    # Threatening figment checked via adapter
    fig = adapter.board.add_illusion(wiz, "Silent Image", cells={(7, 5)}, dc=20, kind="fake_creature", threatening_illusion=True, briefed_allies=[rogue])
    assert adapter.check_flanking(rogue, enemy, [wiz, rogue, enemy], bmap) == (True, fig.effect_id)

    # Zero-leak map via adapter
    wall = adapter.board.add_illusion(wiz, "Silent Image", cells={(4, 5)}, dc=20, kind="wall", briefed_allies=[rogue])
    obs_map = adapter.get_observer_map(bmap, enemy, [wiz, rogue, enemy])
    assert obs_map.blocks_los_tile(4, 5) is True
    assert wall.active is True

    # Conceal Spell via adapter
    eb = BeliefBoardV2(team=1, mode="blind")
    eb.initialize_encounter([enemy], [wiz], rng=np.random.default_rng(1))
    cres = adapter.on_spell_cast(wiz, "Silent Image", 1, [enemy], np.random.default_rng(10), enemy_belief_board=eb)
    assert cres is not None
    assert cres.fully_concealed is True
    assert adapter.on_turn_start(wiz)["expired"] == []


def test_empirical_benchmark_and_output_json_invariants() -> None:
    # 1. Exact determinism check on run_illusion_encounter
    r1 = run_illusion_encounter("full_gnome_illusionist_tactician", seed=2026)
    r2 = run_illusion_encounter("full_gnome_illusionist_tactician", seed=2026)
    assert r1 == r2
    assert r1["original_book_verified"] is False

    # 2. Load (or regenerate) benchmark JSON and verify every empirical invariant
    if not DEFAULT_BENCHMARK_OUT_PATH.exists():
        run_illusion_benchmark(n_trials=40, base_seed=2026, write_output=True)
    data: Dict[str, Any] = json.loads(DEFAULT_BENCHMARK_OUT_PATH.read_text(encoding="utf-8"))

    assert data["original_book_verified"] is False
    assert data["caster_profile"]["original_book_verified"] is False
    modes = data["modes"]
    assert set(modes.keys()) == set(SUPPORTED_MODES)
    for m in modes.values():
        assert m["original_book_verified"] is False
        assert m["n_trials"] == 40

    # Tactical ambush comparisons: all 3 creative modes outperform naive blaster baseline!
    naive = modes["naive_blaster_baseline"]
    wall_m = modes["figment_wall_effortless_fleeting"]
    threat_m = modes["threatening_gambit_conceal"]
    full_m = modes["full_gnome_illusionist_tactician"]

    assert wall_m["win_rate"] > naive["win_rate"]
    assert threat_m["win_rate"] > naive["win_rate"]
    assert full_m["win_rate"] > naive["win_rate"]
    assert full_m["avg_party_hp_remaining_pct"] > naive["avg_party_hp_remaining_pct"]

    # Mechanic firing invariants
    assert wall_m["avg_enemy_actions_wasted_total"] > 0.0
    assert wall_m["avg_ally_damage_prevented_los_concealment"] > 0.0
    assert wall_m["avg_effortless_trickery_swift_maintains"] > 0.0
    assert wall_m["avg_extended_illusions_autopilot_rounds"] > 0.0
    assert wall_m["avg_fleeting_swift_dismissals"] > 0.0

    assert threat_m["avg_flank_bonus_attacks_granted"] > 0.0
    assert threat_m["avg_shadow_gambit_snaps"] > 0.0
    assert threat_m["avg_shadow_gambit_damage"] > 0.0
    assert threat_m["conceal_spell_success_rate"] > 0.40
    assert threat_m["conceal_spell_per_observer_rate"] > 0.60
    assert threat_m["avg_aoos_or_counterspells_prevented"] > 0.0

    # High-Will Solid Shadows vs Base Shadow vs Naive Blaster + Scent vs Major Image
    hw_naive = modes["high_will_naive_blaster"]
    hw_base = modes["high_will_base_shadow"]
    hw_solid = modes["high_will_solid_shadows"]
    assert hw_solid["win_rate"] > hw_base["win_rate"]
    assert hw_solid["win_rate"] > hw_naive["win_rate"]
    assert hw_solid["avg_shadow_magic_damage"] > hw_base["avg_shadow_magic_damage"]
    assert hw_solid["avg_shadow_magic_reality_mult"] > hw_base["avg_shadow_magic_reality_mult"]
    assert hw_base["avg_scent_bypassed_silent_image"] > 0.0
    assert hw_solid["avg_scent_bypassed_silent_image"] == 0.0
    assert hw_solid["avg_major_image_foiled_scent"] > 0.0

    # True Seeing Boss WITH vs WITHOUT Mind Blank + Solid Shadows Pivot
    ts_delta = data["comparative_deltas"]["true_seeing_vs_mind_blank_delta"]
    assert ts_delta["win_rate_delta"] > 0.0
    assert ts_delta["caster_survival_delta"] > 0.50
    assert ts_delta["caster_damage_reduction"] > 50.0
    assert ts_delta["avg_true_seeing_pierced_without_mind_blank"] > 0.0
    assert ts_delta["avg_true_seeing_foiled_by_mind_blank"] > 0.0
    assert modes["true_seeing_boss_mind_blank_shadow_pivot"]["avg_shadow_magic_reality_mult"] >= 0.39


def test_wave6_illusion_raw_hardening() -> None:
    """Wave 6 (#4.8) RAW regression traps & positive boundaries for engine/illusion_runtime.py."""
    from dataclasses import replace as dc_replace

    bmap = BattleMap(12, 12)
    wiz, prof = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    rogue = _make_unit(2, 0, 5, 5, name="Rogue")
    enemy1 = _make_unit(10, 1, 6, 5, name="Enemy1", hp=90, will=20, ref=2)
    enemy2 = _make_unit(11, 1, 6, 7, name="Enemy2", hp=90, will=2, ref=2)
    units = [wiz, rogue, enemy1, enemy2]

    board = IllusionBoard()

    # 1. Magical Lineage allows Threatening Silent Image at slot_level=1; without reducer it stays disabled
    wiz_ml = UnitV2(
        uid=wiz.uid, team=wiz.team,
        spec=dc_replace(wiz.spec, tags=wiz.spec.tags | frozenset({"magical_lineage_silent_image"})),
        x=wiz.x, y=wiz.y, hp=wiz.hp,
    )
    ml_fig = board.add_illusion(
        wiz_ml, "Silent Image", cells={(7, 5), (7, 7)}, dc=20, kind="fake_creature",
        threatening_illusion=True, threatening_square=(7, 5), slot_level=1,
    )
    assert ml_fig.threatening_illusion is True
    assert ml_fig.slot_level == 1
    assert ml_fig.threatening_square == (7, 5)

    # 2. Threatening Illusion: single 5-ft square + single target + initial Will save when first threatened
    # enemy1 has Will +20 vs DC 20 -> high chance to disbelieve on first threat; use forced high Will (+25)
    high_will_e = _make_unit(12, 1, 6, 5, name="HighWill", hp=90, will=25)
    is_f_hw, _ = board.is_flanking_with_illusions(rogue, high_will_e, [wiz_ml, rogue, high_will_e], bmap, rng=np.random.default_rng(7))
    assert is_f_hw is False
    assert observer_key(high_will_e) in ml_fig.threatened_save_rolled_by
    assert observer_key(high_will_e) in ml_fig.disbelieved_by

    # Multi-cell figment only threatens its single designated threatening_square=(7,5), NOT (7,7)!
    rogue2 = _make_unit(3, 0, 5, 7, name="Rogue2")
    assert board.is_flanking_with_illusions(rogue2, enemy2, [wiz_ml, rogue2, enemy2], bmap, rng=np.random.default_rng(1)) == (False, None)
    # Single-target lock: once flanking low_will_1 at (6,5), cannot simultaneously flank low_will_2
    low_w1 = _make_unit(13, 1, 6, 5, name="LowW1", hp=90, will=-5)
    low_w2 = _make_unit(14, 1, 6, 4, name="LowW2", hp=90, will=-5)
    rogue3 = _make_unit(4, 0, 5, 4, name="Rogue3")
    fl_ok, fid = board.is_flanking_with_illusions(rogue, low_w1, [wiz_ml, rogue, low_w1, low_w2], bmap, rng=np.random.default_rng(1))
    assert fl_ok is True and fid == ml_fig.effect_id and ml_fig.threatening_target_uid == low_w1.uid
    fl_second, _ = board.is_flanking_with_illusions(rogue3, low_w2, [wiz_ml, rogue3, low_w1, low_w2], bmap, rng=np.random.default_rng(2))
    assert fl_second is False

    # 3. Conceal Spell: casting time increases standard -> full_round, DC = 15 + ranks + Cha vs max(Perc, SM, Spellcraft) + SL
    wiz.action_budget.start_turn()
    obs_sc = _make_unit(15, 1, 5, 5, name="SpellcraftInq")
    cres_sc = board.resolve_conceal_spell(
        wiz, "Major Image", 3, [obs_sc],
        {15: SensoryProfile(perception_mod=0, sense_motive_mod=0, spellcraft_mod=25)},
        np.random.default_rng(5),
        caster_bluff_ranks=5,
        caster_cha_mod=2,  # DC = 15 + 5 + 2 = 22
        base_casting_time="standard",
        spend_action=True,
    )
    assert cres_sc.effective_casting_time == "full_round"
    assert cres_sc.casting_time_increased is True
    assert cres_sc.conceal_dc == 22
    assert wiz.action_budget.standard_left == 0 and wiz.action_budget.move_left == 0
    # Spellcraft +25 + SL 3 = +28 easily beats DC 22 -> spotted!
    assert cres_sc.fully_concealed is False
    assert cres_sc.observer_checks[observer_key(obs_sc)]["observer_best_mod"] == 25
    assert cres_sc.observer_checks[observer_key(obs_sc)]["spell_level_bonus"] == 3

    # 4. Shadow Gambit: melee touch, SR, vulnerability (+50% floor), temp HP
    vuln_enemy = UnitV2(
        uid=16, team=1,
        spec=dc_replace(enemy2.spec, name="IceTroll", hp=90, ref=-10, sr=0, energy_vulnerable=frozenset({"fire"})),
        x=6, y=5, hp=90, temp_hp=5,
    )
    fig_v = board.add_illusion(wiz, "Major Image", cells={(7, 5)}, dc=25, kind="fake_creature")
    wiz.action_budget.start_turn()
    sg_v = board.trigger_shadow_gambit(
        wiz, fig_v.effect_id, vuln_enemy, np.random.default_rng(3), damage_type="fire", delivery="fort"
    )
    assert sg_v.succeeded is True and sg_v.save_type == "fort"
    assert vuln_enemy.temp_hp == 0  # Temp HP absorbed first!

    sr_enemy = UnitV2(uid=17, team=1, spec=dc_replace(enemy2.spec, name="GolemSR", sr=45), x=6, y=5, hp=90)
    fig_sr = board.add_illusion(wiz, "Major Image", cells={(7, 5)}, dc=25, kind="fake_creature")
    wiz.action_budget.start_turn()
    sg_sr = board.trigger_shadow_gambit(wiz, fig_sr.effect_id, sr_enemy, np.random.default_rng(2), caster_level=12)
    assert sg_sr.succeeded is False and sg_sr.sr_blocked is True and sg_sr.final_damage == 0

    # 5. Solid-wall bmap LoE/LoS blocks Blindsight, True Seeing, and See Invisibility!
    wall_map = BattleMap(12, 12, walls={(4, wy) for wy in range(0, 12)})
    wiz_inv = _make_unit(18, 0, 2, 5, name="HiddenWiz")
    obs_behind_wall = _make_unit(19, 1, 6, 5, name="ObserverBehindWall")
    inv_e = board.add_illusion(wiz_inv, "Greater Invisibility", cells={(2, 5)}, dc=20, target_uid=wiz_inv.uid)
    assert board.evaluate_senses(obs_behind_wall, inv_e, SensoryProfile(blindsight_sq=12), target_unit=wiz_inv, bmap=wall_map).bypassed is False
    assert board.evaluate_senses(obs_behind_wall, inv_e, SensoryProfile(true_seeing=True), target_unit=wiz_inv, bmap=wall_map).bypassed is False
    assert board.evaluate_senses(obs_behind_wall, inv_e, SensoryProfile(see_invisibility=True), target_unit=wiz_inv, bmap=wall_map).bypassed is False

    # 6. dismissible=False (Illusory Wall / Hallucinatory Terrain) cannot be dismissed without Fleeting Spell
    iwall = board.add_illusion(wiz, "Illusory Wall", cells={(3, 3)}, dc=22, fleeting=False)
    wiz.action_budget.start_turn()
    d_no = board.dismiss_illusion(wiz, iwall.effect_id)
    assert d_no.dismissed is False and d_no.reason == "spell_not_dismissible" and iwall.active is True
    iwall_fl = board.add_illusion(wiz, "Illusory Wall", cells={(3, 4)}, dc=22, fleeting=True)
    wiz.action_budget.start_turn()
    d_yes = board.dismiss_illusion(wiz, iwall_fl.effect_id)
    assert d_yes.dismissed is True and d_yes.action_used == "swift" and iwall_fl.active is False

    # 7. Mirror Image AC = 10 + size_mod + dex_mod (not inflated touch_ac) + near-miss pop within 5 of target_ac
    mi_tgt = UnitV2(
        uid=20, team=0,
        spec=dc_replace(wiz.spec, size="Small", dex_val=14, ac=24, touch_ac=20),  # Image AC = 10 + 1 + 2 = 13 (NOT 20!)
        x=2, y=5, hp=80,
    )
    mi_eff = board.add_illusion(mi_tgt, "Mirror Image", cells={(2, 5)}, dc=20, target_uid=mi_tgt.uid, mirror_images_override=4)
    # Attack roll 14 beats image AC 13 (even though < touch_ac 20) -> pops when pick > 0
    popped_any = False
    for seed_i in range(20):
        mi_eff.mirror_images_remaining = 4
        mi_eff.active = True
        r_mi = board.resolve_defensive_glamer_on_attack(
            enemy2, mi_tgt, attack_roll=14, target_ac=24, raw_damage=15.0, rng=np.random.default_rng(seed_i)
        )
        if r_mi["blocked_by"] == "mirror_image":
            assert r_mi["mirror_image_ac"] == 13
            assert r_mi["mirror_image_popped"] is True
            popped_any = True
            break
    assert popped_any is True

    # Near-miss pop when pick > 0 misses image_ac (e.g. image_ac=22, target_ac=22, attack_roll=19 -> within 5!)
    mi_high_dex = UnitV2(
        uid=21, team=0,
        spec=dc_replace(wiz.spec, size="Small", dex_val=32, ac=22, touch_ac=22),  # Image AC = 10 + 1 + 11 = 22
        x=2, y=5, hp=80,
    )
    mi_eff2 = board.add_illusion(mi_high_dex, "Mirror Image", cells={(2, 5)}, dc=20, target_uid=mi_high_dex.uid, mirror_images_override=4)
    near_popped = False
    for seed_i in range(20):
        mi_eff2.mirror_images_remaining = 4
        mi_eff2.active = True
        r_nm = board.resolve_defensive_glamer_on_attack(
            enemy2, mi_high_dex, attack_roll=19, target_ac=22, raw_damage=15.0, rng=np.random.default_rng(seed_i)
        )
        if r_nm["blocked_by"] == "mirror_image":
            assert r_nm["mirror_image_popped"] is True  # Missed image AC 22 by 3 (<= 5) -> popped!
            near_popped = True
            break
    assert near_popped is True

    # 8. SensoryProfile.is_mindless bypasses mind-affecting phantasm/pattern, but NOT figments
    from engine.illusion_runtime import IllusoryEffect
    phant = IllusoryEffect(
        effect_id="ill_phant_1", spell_name="Phantasmal Killer", subschool="phantasm",
        spell_level=4, slot_level=4, caster_uid=wiz.uid, caster_team=0, dc=24, cells=frozenset({(6, 5)}),
    )
    s_mindless = SensoryProfile(is_mindless=True)
    assert board.evaluate_senses(enemy2, phant, s_mindless).bypassed is True
    assert board.evaluate_senses(enemy2, fig_v, s_mindless).bypassed is False


def test_wave10a_illusion_runtime_raw_hardening() -> None:
    """Wave 10A (#39.8, #39.11) RAW regression suite for engine/illusion_runtime.py."""
    bmap = BattleMap(12, 12)
    wiz, _ = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    ally = _make_unit(1, 0, 2, 5, name="Ally")
    enemy = _make_unit(10, 1, 8, 5, name="Enemy", will=6)

    # 1. Minor Image (+2) and Major Image (+3) base post-concentration linger rounds + exact advance_caster_turn timing
    board = IllusionBoard()
    minor = board.add_illusion(wiz, "Minor Image", cells={(5, 5)}, dc=20, extended_illusions_rounds=0)
    assert minor.extended_rounds_max == 2
    # Turn 1 cast -> start of Turn 2 resets maintained flag; caster does NOT concentrate during Turn 2 (linger rd 1)
    t2 = board.advance_caster_turn(wiz.uid)
    assert minor.active is True and minor.is_concentrating is True and t2["expired"] == []
    # Start of Turn 3: concentration lapsed on Turn 2 -> consumes rd 1 immediately, leaving 1 rd remaining for Turn 3 (linger rd 2)
    t3 = board.advance_caster_turn(wiz.uid)
    assert minor.effect_id in t3["dropped_to_autopilot"]
    assert minor.active is True and minor.extended_rounds_remaining == 1
    # Start of Turn 4: expires after exact 2 linger rounds (NOT 3!)
    t4 = board.advance_caster_turn(wiz.uid)
    assert minor.effect_id in t4["expired"] and minor.active is False

    # Major Image (+3 base) + Extended Illusions (+6) = 9 total linger rounds; Silent Image + 1-rd Extended expires after exact 1 rd
    major = board.add_illusion(wiz, "Major Image", cells={(5, 6)}, dc=22, extended_illusions_rounds=6)
    assert major.extended_rounds_max == 9
    wiz2 = _make_unit(2, 0, 1, 6, name="Wiz1")
    si_ext1 = board.add_illusion(wiz2, "Silent Image", cells={(5, 7)}, dc=16, extended_illusions_rounds=1)
    assert si_ext1.extended_rounds_max == 1
    board.advance_caster_turn(wiz2.uid)  # Turn 2 start (no concentration during Turn 2 = linger rd 1 of 1)
    t3_si = board.advance_caster_turn(wiz2.uid)  # Turn 3 start -> must expire immediately!
    assert si_ext1.effect_id in t3_si["expired"] and si_ext1.active is False

    # 2. _sync_unit_glamer_state cleans up ActiveBuff and target.hidden = False on dismiss AND expiry
    wiz_g = _make_unit(3, 0, 2, 5, name="GlamerWiz")
    inv = board.add_illusion(wiz_g, "Greater Invisibility", cells={(2, 5)}, dc=20, fixed_rounds_override=2)
    assert wiz_g.hidden is True
    assert any(b.name == "Greater Invisibility" for b in wiz_g.active_buffs)
    # Dismiss cleans up buff and clears hidden
    wiz_g.action_budget.start_turn()
    d_inv = board.dismiss_illusion(wiz_g, inv.effect_id)
    assert d_inv.dismissed is True
    assert wiz_g.hidden is False
    assert not any(b.name == "Greater Invisibility" for b in wiz_g.active_buffs)

    # Expiry also cleans up buff and clears hidden
    inv2 = board.add_illusion(wiz_g, "Greater Invisibility", cells={(2, 5)}, dc=20, fixed_rounds_override=1)
    assert wiz_g.hidden is True and any(b.name == "Greater Invisibility" for b in wiz_g.active_buffs)
    board.advance_caster_turn(wiz_g.uid)
    assert inv2.active is False and wiz_g.hidden is False
    assert not any(b.name == "Greater Invisibility" for b in wiz_g.active_buffs)

    # 3. Illusory Wall (CRB p. 299) stays opaque to non-caster disbelievers (and briefed allies), transparent to caster & True Seeing
    board_iw = IllusionBoard()
    wall_cells = {(5, y) for y in range(0, 12)}
    iwall = board_iw.add_illusion(wiz, "Illusory Wall", cells=wall_cells, dc=22, briefed_allies=[ally])
    # Enemy disbelieves via move_through proof
    enemy.action_budget.start_turn()
    p_iw = board_iw.interact_with_illusion(enemy, iwall.effect_id, "move_through", np.random.default_rng(1))
    assert p_iw.disbelieved is True and observer_key(enemy) in iwall.disbelieved_by
    # Caster sees through; non-caster disbelievers (enemy & briefed ally) CANNOT see through!
    assert board_iw.has_los_with_illusions(bmap, wiz, enemy) is True
    assert board_iw.has_los_with_illusions(bmap, enemy, wiz) is False
    assert board_iw.has_los_with_illusions(bmap, ally, enemy) is False
    assert board_iw.blocking_wall_between(bmap, enemy, wiz) is iwall
    # Non-caster disbeliever CAN still move through the wall (blocks_move=False)
    proj_e = board_iw.effective_battle_map_for_observer(bmap, enemy)
    assert proj_e.blocks_los_tile(5, 5) is True
    assert proj_e.is_blocked(5, 5) is False
    # True Seeing / Blindsight pierces Illusory Wall
    assert board_iw.has_los_with_illusions(bmap, enemy, wiz, SensoryProfile(true_seeing=True)) is True
    assert board_iw.has_los_with_illusions(bmap, enemy, wiz, SensoryProfile(blindsight_sq=12)) is True

    # 4. check_concentration_on_damage: continuous damage = 10 + floor(damage / 2) + SL vs injury = 10 + damage + SL (CRB p. 206)
    board_c = IllusionBoard()
    wiz_c = _make_unit(4, 0, 1, 5, name="ConcWiz")
    board_c.add_illusion(wiz_c, "Major Image", cells={(4, 5)}, dc=22)  # SL = 3
    res_cont = board_c.check_concentration_on_damage(
        wiz_c, damage_taken=15, rng=np.random.default_rng(2), caster_level=12, casting_stat_mod=7, continuous_damage=True
    )
    assert res_cont is not None and res_cont.concentration_dc == 10 + (15 // 2) + 3  # 20
    # Re-create if failed, test instantaneous injury
    board_c2 = IllusionBoard()
    board_c2.add_illusion(wiz_c, "Major Image", cells={(4, 5)}, dc=22)
    res_inj = board_c2.check_concentration_on_damage(
        wiz_c, damage_taken=15, rng=np.random.default_rng(2), caster_level=12, casting_stat_mod=7, continuous_damage=False
    )
    assert res_inj is not None and res_inj.concentration_dc == 10 + 15 + 3  # 28

    # 5. Tremorsense & Scent do NOT auto-disbelieve visual fake_creature figments
    board_s = IllusionBoard()
    fig_s = board_s.add_illusion(wiz, "Silent Image", cells={(6, 5)}, dc=20, kind="fake_creature", z=0)
    obs_s = _make_unit(12, 1, 7, 5, name="Beast", z=0)
    assert board_s.is_disbelieved_or_bypassed(obs_s, fig_s, SensoryProfile(tremorsense_sq=6)) is False
    assert board_s.is_disbelieved_or_bypassed(obs_s, fig_s, SensoryProfile(scent=True, scent_range_sq=6)) is False

    # 6. Mirror Image bypassed when attacker cannot see target (blinded, attacker_cannot_see, or target invisible) (CRB p. 314)
    board_m = IllusionBoard()
    tgt_m = _make_unit(5, 0, 2, 5, name="MirroredWiz", ac=20)
    mi_e = board_m.add_illusion(tgt_m, "Mirror Image", cells={(2, 5)}, dc=20, target_uid=tgt_m.uid, mirror_images_override=4)
    blind_atk = _make_unit(13, 1, 3, 5, name="BlindOgre")
    blind_atk.conditions.apply("blinded", turns=5, is_magical=False)
    for i in range(15):
        rm = board_m.resolve_defensive_glamer_on_attack(
            blind_atk, tgt_m, attack_roll=25, target_ac=20, raw_damage=20.0, rng=np.random.default_rng(50 + i)
        )
        assert rm["hit_real_target"] is True and rm["mirror_image_bypassed"] is True and rm["mirror_image_popped"] is False
    assert mi_e.mirror_images_remaining == 4

    # Explicit attacker_cannot_see=True also bypasses Mirror Image
    sighted_atk = _make_unit(14, 1, 3, 5, name="DarkAtk")
    rm_dark = board_m.resolve_defensive_glamer_on_attack(
        sighted_atk, tgt_m, attack_roll=25, target_ac=20, raw_damage=20.0, rng=np.random.default_rng(1), attacker_cannot_see=True
    )
    assert rm_dark["hit_real_target"] is True and rm_dark["mirror_image_bypassed"] is True

    # Target with Invisibility + Mirror Image: attacker who beats 50% invis miss chance bypasses Mirror Image (cannot see images!)
    board_m.add_illusion(tgt_m, "Greater Invisibility", cells={(2, 5)}, dc=20, target_uid=tgt_m.uid)
    saw_real_hit = False
    for i in range(30):
        rm_inv = board_m.resolve_defensive_glamer_on_attack(
            sighted_atk, tgt_m, attack_roll=25, target_ac=20, raw_damage=20.0, rng=np.random.default_rng(200 + i)
        )
        assert rm_inv["blocked_by"] != "mirror_image"
        assert rm_inv["mirror_image_bypassed"] is True
        if rm_inv["hit_real_target"]:
            saw_real_hit = True
    assert saw_real_hit is True and mi_e.mirror_images_remaining == 4

    # Attacker with See Invisibility CAN see invisible target -> Mirror Image DOES apply!
    saw_mi_block = False
    for i in range(30):
        mi_e.mirror_images_remaining = 4
        mi_e.active = True
        rm_si = board_m.resolve_defensive_glamer_on_attack(
            sighted_atk, tgt_m, attack_roll=25, target_ac=20, raw_damage=20.0,
            rng=np.random.default_rng(300 + i), attacker_senses=SensoryProfile(see_invisibility=True),
        )
        if rm_si["blocked_by"] == "mirror_image":
            assert rm_si["mirror_image_bypassed"] is False
            saw_mi_block = True
            break
    assert saw_mi_block is True


def run_all() -> None:
    tests = [
        test_gnome_build_loader_and_spell_catalog,
        test_zero_leak_no_free_save_on_sight_and_interaction_cost,
        test_concentration_effortless_trickery_and_extended_illusions_juggling,
        test_sensory_bypasses_true_seeing_mind_blank_blindsight_tremorsense_scent,
        test_conceal_spell_opposed_checks_belief_suppression_and_aoo_counterspell,
        test_threatening_illusion_flanking_and_shadow_gambit_heads_i_win,
        test_fleeting_spell_swift_dismissal_wall_ambush_and_fake_bridge_pit,
        test_defensive_glamers_mirror_image_displacement_and_mind_blank_attack_filter,
        test_precombat_scouting_gloves_of_reconnaissance_and_surprise_round,
        test_wave2_illusion_sim_adapter_hooks,
        test_empirical_benchmark_and_output_json_invariants,
        test_wave6_illusion_raw_hardening,
        test_wave10a_illusion_runtime_raw_hardening,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} ILLUSION & BELIEF RUNTIME TESTS PASSED.")


if __name__ == "__main__":
    run_all()
