#!/usr/bin/env python3
"""Comprehensive regression and unit tests for Tier 2 Cross-Class Systems:
- Tier 2.1: Generalized `DependentLink` (Eidolon KO banishment vs Companion persistence,
  Life Link HP transfer, Share Spells, Pack Flanking + Outflank + Precise Strike,
  Synthesist fused temp HP + Dismissal, Animate Dead 4*CL HD pool, fail-loud Celestial/Fiendish
  templates with HD breakpoints, and legal unoccupied-tile summon placement validation).
- Tier 2.2: All 9 PF1e Combat Maneuvers (Grapple/Escape, Trip, Bull Rush, Disarm, Sunder,
  Dirty Trick, Steal, Reposition, Feint) + Universal Monster Rules (Grab, Constrict,
  Swallow Whole + cut-free, Trample, Engulf, Gaze).
- Tier 2.3: Live spatial `run_battle_v2` integration & exact 4-Player Shapley conservation.
"""
from __future__ import annotations

import numpy as np

from engine.dependents import (
    DependentLink,
    UnsupportedTemplateError,
    apply_summon_template_strict,
    apply_synthesist_dismissal,
    can_share_self_spell,
    check_animate_dead_pool,
    handle_life_link_damage,
    handle_owner_ko_dependents,
    resolve_teamwork_flank_bonus,
    validate_summon_placement,
)
from engine.maneuvers import (
    maneuver_margin_steps,
    resolve_combat_maneuver,
    resolve_umr_engulf,
    resolve_umr_gaze,
    resolve_umr_grab_and_constrict,
    resolve_umr_swallow_whole,
    resolve_umr_trample,
)
from engine.sim import _apply_damage_and_emit, run_battle_v2
from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController
from engine.types import AttackSpec, CreatureV2, UnitV2
from pf1_sys.party_spatial_bench import compute_exact_shapley4


def _make_unit(uid: int, team: int, name: str, x: int, y: int, hp: int = 80, **kw) -> UnitV2:
    sp = CreatureV2(
        name=name, cr=kw.pop("cr", 8.0), ctype=kw.pop("ctype", "humanoid"),
        size=kw.pop("size", "Medium"), footprint=kw.pop("footprint", 1),
        hp=hp, ac=kw.pop("ac", 20), touch_ac=kw.pop("touch_ac", 12),
        fort=kw.pop("fort", 8), ref=kw.pop("ref", 8), will=kw.pop("will", 8),
        cmd=kw.pop("cmd", 20), init_mod=kw.pop("init_mod", 4),
        land_sq=kw.pop("land_sq", 6), fly_sq=kw.pop("fly_sq", 0),
        reach_sq=kw.pop("reach_sq", 1),
        melee_single=kw.pop("melee_single", AttackSpec("Strike", atk=15, dmg=14.0)),
        **kw,
    )
    return UnitV2(uid=uid, team=team, spec=sp, x=x, y=y, hp=hp)


def test_tier2_1_dependent_link_and_templates() -> None:
    bm = BattleMap(10, 10)
    # 1. Life Link transfers lethal Eidolon overflow to Summoner; Summoner KO banishes Eidolon ONLY, NOT Big Cat!
    summoner = _make_unit(1, 0, "Summoner", 2, 2, hp=40)
    eidolon = _make_unit(2, 0, "Eidolon", 3, 2, hp=10, is_eidolon=True)
    eidolon.dependent_link = DependentLink(kind="eidolon", owner_uid=1, banish_on_owner_ko=True, life_link_active=True, share_spells=True)
    cat = _make_unit(3, 0, "Big Cat", 2, 3, hp=50)
    cat.dependent_link = DependentLink(kind="animal_companion", owner_uid=1, banish_on_owner_ko=False, share_spells=True, shared_teamwork_feats=frozenset({"pack_flanking", "outflank", "precise_strike"}))
    enemy = _make_unit(10, 1, "Ogre", 3, 3, hp=100)
    units = [summoner, eidolon, cat, enemy]
    stats: dict = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}

    # Lethal 20 dmg to 10 HP Eidolon: Life Link transfers 11 dmg to Summoner (40 -> 29), Eidolon stays at 1 HP!
    rem = handle_life_link_damage(eidolon, 20, units, stats)
    assert rem == 9 and summoner.hp == 29 and stats["life_link_hp_transferred"] == 11

    # Dropping Summoner to 0 HP banishes Eidolon immediately, while Big Cat persists alive!
    summoner.hp = 0
    banished = handle_owner_ko_dependents(summoner, units, None, stats)
    assert banished == [2] and not eidolon.alive and cat.alive

    # 2. Share Spells requires linked dependent & touch range
    summoner.hp = 40
    assert can_share_self_spell(summoner, cat, bm) is True
    cat.x, cat.y = 8, 8  # Out of touch range
    assert can_share_self_spell(summoner, cat, bm) is False
    assert can_share_self_spell(summoner, enemy, bm) is False

    # 3. Pack Flanking + Outflank + Precise Strike requires adjacency & both threatening target
    cat.x, cat.y = 2, 3
    summoner_hunter = _make_unit(1, 0, "Hunter", 2, 2, hp=80, feats=("Pack Flanking", "Outflank", "Precise Strike"))
    atk_b, has_outflank, prec_d = resolve_teamwork_flank_bonus(summoner_hunter, enemy, [summoner_hunter, cat, enemy], bm, standard_flanking=False)
    assert atk_b == 4 and has_outflank is True and prec_d == 3.5
    # Separated Hunter & Cat -> no Pack Flanking!
    cat.x, cat.y = 9, 9
    atk_b2, _, _ = resolve_teamwork_flank_bonus(summoner_hunter, enemy, [summoner_hunter, cat, enemy], bm, standard_flanking=False)
    assert atk_b2 == 0

    # 4. Synthesist temp HP pool absorbs first + Dismissal strips temp HP on failed Will
    syn = _make_unit(5, 0, "Synthesist", 1, 1, hp=74, synthesist_temp_hp=50)
    _apply_damage_and_emit(enemy, syn, 30.0, "slashing", frozenset(), 0.0, 1, {}, np.random.default_rng(1), stats, units=[syn, enemy])
    assert syn.temp_hp == 20 and syn.hp == 74
    assert apply_synthesist_dismissal(syn, will_roll=12, dc=20, stats=stats) is True
    assert syn.temp_hp == 0 and stats["synthesist_dismissals"] == 1

    # 5. Animate Dead 4*CL HD pool cap (CRB p. 241)
    u_sk = _make_unit(6, 0, "Skeleton", 0, 0, hp=20)
    u_sk.dependent_link = DependentLink(kind="undead", owner_uid=1, hd_control_cost=12)
    assert check_animate_dead_pool(caster_level=5, controlled_units=[u_sk], new_hd=8, desecrate_active=False)[0] is True
    assert check_animate_dead_pool(caster_level=5, controlled_units=[u_sk], new_hd=9, desecrate_active=False)[0] is False  # 12+9 > 20!
    assert check_animate_dead_pool(caster_level=5, controlled_units=[], new_hd=12, desecrate_active=False)[0] is False    # > 2*CL single cast!
    assert check_animate_dead_pool(caster_level=5, controlled_units=[], new_hd=12, desecrate_active=True)[0] is True      # <= 4*CL in Desecrate!

    # 6. Fail-loud Celestial / Fiendish HD breakpoints (Bestiary 1 pp. 294-295)
    wolf = CreatureV2(name="Wolf", cr=4.0, ctype="animal", size="Medium", footprint=1, hp=40, ac=16, touch_ac=12, fort=6, ref=6, will=2, cmd=18, init_mod=3, land_sq=10, fly_sq=0, reach_sq=1)
    c4 = apply_summon_template_strict(wolf, "Celestial", actual_hd=4)
    c8 = apply_summon_template_strict(wolf, "Celestial", actual_hd=8)
    f12 = apply_summon_template_strict(wolf, "Fiendish", actual_hd=12)
    assert c4.dr_amount == 0 and dict(c4.energy_resist)["acid"] == 5
    assert c8.dr_amount == 5 and dict(c8.energy_resist)["acid"] == 10 and c8.sr == 9
    assert f12.dr_amount == 10 and dict(f12.energy_resist)["fire"] == 15 and f12.is_evil is True
    raised = False
    try:
        apply_summon_template_strict(wolf, "Half-Dragon-Quantum-Homebrew")
    except UnsupportedTemplateError:
        raised = True
    assert raised is True

    # 7. Occupied-tile summon placement validation (EG-04)
    tiny_bm = BattleMap(2, 2)
    blockers = [_make_unit(20 + i, 1, f"B{i}", i % 2, i // 2) for i in range(4)]
    assert validate_summon_placement(tiny_bm, blockers, blockers[0], (0, 0), footprint=1, count=1, range_sq=2) == []


def test_tier2_2_combat_maneuvers_and_umrs() -> None:
    bm = BattleMap(10, 10)
    rng = np.random.default_rng(7)
    atk = _make_unit(1, 0, "Maneuver Master", 2, 2, hp=90, melee_single=AttackSpec("Punch", atk=35, dmg=14.0), feats=("Improved Trip", "Improved Bull Rush"))
    tgt = _make_unit(2, 1, "Bandit", 3, 2, hp=80, cmd=15)

    # Margin scaling exact
    assert maneuver_margin_steps(-2) == 0 and maneuver_margin_steps(0) == 1 and maneuver_margin_steps(5) == 2 and maneuver_margin_steps(11) == 3

    # Grapple + Freedom of Movement Tier 0 override + Escape Grapple
    tgt.active_wards.add("freedom_of_movement")
    g_blocked = resolve_combat_maneuver(atk, tgt, "grapple", rng)
    assert g_blocked.success is False and g_blocked.detail == "blocked_by_freedom_of_movement"
    tgt.active_wards.clear()
    g_ok = resolve_combat_maneuver(atk, tgt, "grapple", rng)
    assert g_ok.success is True and tgt.grappled_turns >= 2
    tgt.active_wards.add("freedom_of_movement")
    esc = resolve_combat_maneuver(tgt, atk, "escape_grapple", rng)
    assert esc.success is True and tgt.grappled_turns == 0

    # Trip (no AoO with Improved Trip; immune while flying!)
    tr_ok = resolve_combat_maneuver(atk, tgt, "trip", rng)
    assert tr_ok.success is True and tr_ok.provoked_aoo is False and tgt.prone is True
    tgt.z = 3
    assert resolve_combat_maneuver(atk, tgt, "trip", rng).success is False
    tgt.z = 0

    # Bull Rush pushes target across open BattleMap squares!
    br = resolve_combat_maneuver(atk, tgt, "bull_rush", rng, bmap=bm, units=[atk, tgt])
    assert br.success is True and br.pushed_squares >= 2 and tgt.x > 3

    # Disarm, Sunder, Dirty Trick, Steal, Reposition, Feint
    assert resolve_combat_maneuver(atk, tgt, "disarm", rng).success is True
    su = resolve_combat_maneuver(atk, tgt, "sunder", rng, sunder_dmg=20.0, item_hardness=5, item_hp=12)
    assert su.success is True and su.damage_dealt == 15 and su.detail == "sunder_destroyed"
    dt = resolve_combat_maneuver(atk, tgt, "dirty_trick", rng, dirty_trick_condition="blinded")
    assert dt.success is True and dt.duration_rounds >= 2 and "blinded" in tgt.conditions.active_set()
    assert resolve_combat_maneuver(atk, tgt, "steal", rng).success is True
    assert resolve_combat_maneuver(atk, tgt, "reposition", rng, bmap=bm, units=[atk, tgt]).success is True
    assert resolve_combat_maneuver(atk, tgt, "feint", rng, bluff_mod=35).success is True

    # Universal Monster Rules: Grab + Constrict, Swallow Whole, Trample, Engulf, Gaze
    # Target must be smaller than attacker for Swallow Whole / Trample / Engulf (Bestiary 1 pp. 300-305)
    tgt2 = _make_unit(3, 1, "Victim", 4, 4, hp=100, cmd=12, ref=2, fort=2, size="Small")
    g_out, c_dmg = resolve_umr_grab_and_constrict(atk, tgt2, rng, constrict_dmg=15.0)
    assert g_out.success is True and c_dmg == 15 and tgt2.hp == 85
    sw = resolve_umr_swallow_whole(atk, tgt2, rng, swallow_dmg=18.0)
    assert sw["swallowed"] is True and sw["damage"] == 18 and sw["cut_free_hp"] == 9
    trm = resolve_umr_trample(atk, [tgt2], rng, trample_dmg=20.0, dc=30)
    assert trm[0]["damage"] == 20
    eng = resolve_umr_engulf(atk, [tgt2], rng, dc=30, engulf_dmg=10.0)
    assert eng[0]["engulfed"] is True
    # Blindfolded avoids Gaze completely with 50% concealment!
    gz_b = resolve_umr_gaze(atk, tgt2, rng, dc=30, blindfolded=True)
    assert gz_b["affected"] is False and gz_b["concealment_penalty"] == 0.50


def test_tier2_3_shapley4_conservation_and_spatial_sim() -> None:
    # Exact 4-Player Shapley conservation (mirrors Lean `shapley4_efficiency`)
    v_map = {m: round(0.05 * bin(m).count("1") + (0.25 if m == 15 else 0.0), 4) for m in range(16)}
    v_map[0] = 0.0
    phis, syn = compute_exact_shapley4(v_map)
    assert abs(sum(phis) - v_map[15]) < 1e-3 and syn > 0.0

    # Live spatial smoke test with DependentLink Summoner + Eidolon inside `run_battle_v2`
    from pf1_sys.party_spatial_bench import _slot_apg_summoner10, _slot_fighter10
    res = run_battle_v2(
        _slot_apg_summoner10(),
        _slot_fighter10(),
        V2TacticalController(),
        V2TacticalController(),
        seed=42,
        bmap=BattleMap(10, 10),
        max_rounds=8,
    )
    assert res["winner"] in (0, 1) and res["stats"]["rounds"] >= 1


if __name__ == "__main__":
    test_tier2_1_dependent_link_and_templates()
    print("PASS: test_tier2_1_dependent_link_and_templates")
    test_tier2_2_combat_maneuvers_and_umrs()
    print("PASS: test_tier2_2_combat_maneuvers_and_umrs")
    test_tier2_3_shapley4_conservation_and_spatial_sim()
    print("PASS: test_tier2_3_shapley4_conservation_and_spatial_sim")
    print("\nALL TIER 2 CROSS-CLASS SYSTEM TESTS: PASS")
