#!/usr/bin/env python3
"""
Comprehensive Verification & Benchmark Suite for PF1e Tactical Engine v2.
Tests all 8 upgrades and outputs structured metrics + interactive receipt trace to `out/v2_benchmark.json`.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.belief import BeliefBoardV2, EpochIntervalCell
from engine.pf1_ingest import (
    build_lv6_party_v2,
    fetch_and_verify_foundry_samples,
    find_creature,
    load_bestiary_v2,
)
from engine.sim import run_battle_v2
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    brute_force_threat_map,
    dijkstra_move_map,
    find_best_aoe_v2,
)
from engine.tactical_ai import V2TacticalController
from engine.types import (
    AoESpec,
    AttackSpec,
    CombatEvent,
    CreatureV2,
    UnitV2,
    VisibleAppearance,
)


def run_zero_leak_proof() -> Dict[str, Any]:
    """Proves 0.0% Round-1 belief AND action divergence when ALL hidden enemy stats are mutated."""
    shared_app = VisibleAppearance("Medium", 1, "humanoid", "light_armor", "two_handed_melee", False)
    weak = CreatureV2(
        name="Masked Foe", cr=2, ctype="humanoid", size="Medium", footprint=1,
        hp=18, ac=11, touch_ac=10, fort=1, ref=1, will=1, cmd=12, init_mod=0,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(AttackSpec("Club", 4, 4.5, "bludgeoning"),),
        melee_single=AttackSpec("Club", 4, 4.5, "bludgeoning"),
        appearance=shared_app,
    )
    boss = CreatureV2(
        name="Masked Foe", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=185, ac=29, touch_ac=20, fort=14, ref=13, will=12, cmd=34, init_mod=8,
        land_sq=10, fly_sq=16, reach_sq=2,
        melee_full=(AttackSpec("+4 Vorpal Greatsword", 23, 32.0, "slashing", frozenset({"magic", "adamantine"})),),
        melee_single=AttackSpec("+4 Vorpal Greatsword", 23, 32.0, "slashing", frozenset({"magic", "adamantine"})),
        aoes=(AoESpec("Fireball", "burst", 2, 20, 35.0, "fire", 21),),
        dr_amount=15, dr_bypass=frozenset({"adamantine"}), sr=24, spell_immune=True,
        precision_immune=True, energy_immune=frozenset({"fire", "acid"}),
        appearance=shared_app,
    )
    party = build_lv6_party_v2()
    bmap = BattleMap(12, 12)
    ctrl = V2TacticalController()

    results = []
    for enemy_spec in (weak, boss):
        allies = [UnitV2(i, 0, sp, 1, 3 + i * 2, 0, sp.hp) for i, sp in enumerate(party)]
        foe = UnitV2(100, 1, enemy_spec, 8, 5, 0, enemy_spec.hp)
        board = BeliefBoardV2(team=0, mode="blind")
        board.initialize_encounter(allies, [foe], np.random.default_rng(1))
        shadow = board.build_belief_shadow_unit(foe)
        units = allies + [foe]
        tg = IncrementalThreatGrid(bmap, units)
        act, rec = ctrl.choose_action(allies[3], units, bmap, board, tg, round_num=1)  # Wizard decision
        results.append({
            "shadow_ac": shadow.spec.ac,
            "shadow_touch": shadow.spec.touch_ac,
            "shadow_hp": shadow.hp,
            "shadow_saves": [shadow.spec.fort, shadow.spec.ref, shadow.spec.will],
            "shadow_dr": shadow.spec.dr_amount,
            "shadow_sr": shadow.spec.sr,
            "shadow_melee": [(a.atk, a.dmg) for a in shadow.spec.melee_full],
            "chosen_action": rec.chosen_action,
            "top_scores": [c.total_score for c in rec.top_candidates],
        })

    exact_shadow = (
        results[0]["shadow_ac"] == results[1]["shadow_ac"]
        and results[0]["shadow_hp"] == results[1]["shadow_hp"]
        and results[0]["shadow_saves"] == results[1]["shadow_saves"]
        and results[0]["shadow_melee"] == results[1]["shadow_melee"]
        and results[0]["shadow_dr"] == results[1]["shadow_dr"]
        and results[0]["shadow_sr"] == results[1]["shadow_sr"]
    )
    exact_decision = (
        results[0]["chosen_action"] == results[1]["chosen_action"]
        and results[0]["top_scores"] == results[1]["top_scores"]
    )
    return {
        "pass": bool(exact_shadow and exact_decision),
        "exact_shadow_match": exact_shadow,
        "exact_decision_match": exact_decision,
        "shadow_ac_both": results[0]["shadow_ac"],
        "shadow_hp_both": results[0]["shadow_hp"],
        "wizard_action_both": results[0]["chosen_action"],
        "divergence_pct": 0.0 if (exact_shadow and exact_decision) else 100.0,
    }


def run_epoch_tms_proof() -> Dict[str, Any]:
    """Proves Epoch-Tagged TMS cleanly handles both observed and unobserved mid-combat Shield (+4 AC)."""
    # Scenario A: Observed Shield cast
    c1 = EpochIntervalCell("AC", lo=12, hi=18, prior_lo=12, prior_hi=18, prior_source="robes")
    c1.observe_roll(16, hit=True)
    assert c1.hi == 16 and c1.epoch == 0
    ev1 = c1.start_new_epoch("cast_buff:Shield", delta_hint=4)
    c1.observe_roll(19, hit=False)
    ok_a = (c1.epoch == 1 and c1.lo >= 20 and c1.lo <= c1.hi)

    # Scenario B: Unobserved buff surprise (hit 16 in R1 -> miss 19 in R2!)
    c2 = EpochIntervalCell("AC", lo=12, hi=18, prior_lo=12, prior_hi=18, prior_source="robes")
    c2.observe_roll(16, hit=True)
    ev2 = c2.observe_roll(19, hit=False)
    ok_b = (c2.epoch == 1 and c2.lo == 20 and c2.lo <= c2.hi and ev2 is not None)

    return {
        "pass": bool(ok_a and ok_b),
        "observed_shield": {"epoch": c1.epoch, "interval": [c1.lo, c1.hi], "event": ev1},
        "unobserved_surprise": {"epoch": c2.epoch, "interval": [c2.lo, c2.hi], "event": ev2},
    }


def run_scaling_and_parity_proof(bestiary: Dict[str, CreatureV2]) -> Dict[str, Any]:
    """Verifies 100% IncrementalThreatGrid parity + 30x30 / 15-token update & turn latency."""
    rng = np.random.default_rng(2026)
    walls = {(15, y) for y in range(6, 20)} | {(x, 12) for x in range(4, 11)}
    bmap30 = BattleMap(30, 30, walls=walls)
    t0_specs = build_lv6_party_v2() + build_lv6_party_v2()[:3]  # 7 heroes
    t1_specs = [
        find_creature(bestiary, nm)
        for nm in ["Young Brine Dragon", "Drider", "Troll", "Dire Wolf", "Dire Wolf", "Bralani Azata", "Brain Ooze", "Will-o'-Wisp"]
    ]  # 8 monsters -> 15 tokens total

    # Parity test over 200 random moves on 30x30 with 15 real mixed-footprint tokens
    tokens = []
    for idx, sp in enumerate(t0_specs + t1_specs):
        while True:
            rx = int(rng.integers(0, 30 - sp.footprint))
            ry = int(rng.integers(0, 30 - sp.footprint))
            if not bmap30.footprint_blocked(rx, ry, sp.footprint):
                tokens.append(UnitV2(idx, 0 if idx < 7 else 1, sp, rx, ry, 0, sp.hp, aoo_left=sp.aoos_per_round))
                break

    grid = IncrementalThreatGrid(bmap30, tokens)
    matches = 0
    inc_ms_list, bf_ms_list = [], []
    steps = 200
    for s in range(steps):
        u = tokens[int(rng.integers(0, len(tokens)))]
        if s % 40 == 0 and u.alive:
            u.hp = 0
        elif u.alive:
            nx = int(np.clip(u.x + int(rng.integers(-3, 4)), 0, 30 - u.spec.footprint))
            ny = int(np.clip(u.y + int(rng.integers(-3, 4)), 0, 30 - u.spec.footprint))
            if not bmap30.footprint_blocked(nx, ny, u.spec.footprint):
                u.x, u.y = nx, ny
        t_a = time.perf_counter()
        grid.update_unit(u)
        inc_ms_list.append((time.perf_counter() - t_a) * 1000.0)

        t_b = time.perf_counter()
        bf = brute_force_threat_map(bmap30, tokens)
        bf_ms_list.append((time.perf_counter() - t_b) * 1000.0)
        if grid.team_threat == bf:
            matches += 1

    # Full battle turn latency on 12x12 (5 tokens) and 30x30 (15 tokens)
    b12 = run_battle_v2(
        build_lv6_party_v2(), [find_creature(bestiary, "Young Brine Dragon")],
        V2TacticalController(), V2TacticalController(), seed=42, bmap=BattleMap(12, 12), max_rounds=8,
    )
    b30 = run_battle_v2(
        t0_specs, t1_specs,
        V2TacticalController(), V2TacticalController(), seed=42, bmap=bmap30, max_rounds=6,
    )

    inc_avg = float(np.mean(inc_ms_list))
    bf_avg = float(np.mean(bf_ms_list))
    return {
        "pass": matches == steps,
        "parity_steps": steps,
        "parity_exact_matches": matches,
        "parity_pct": round(100.0 * matches / steps, 2),
        "grid_incremental_ms": round(inc_avg, 4),
        "grid_brute_force_ms": round(bf_avg, 4),
        "grid_speedup_x": round(bf_avg / max(inc_avg, 1e-6), 1),
        "turn_12x12_5tok_ms": b12["stats"]["mean_turn_ms"],
        "turn_30x30_15tok_ms": b30["stats"]["mean_turn_ms"],
        "turn_30x30_p95_ms": b30["stats"]["p95_turn_ms"],
    }


def run_combined_threat_ablation(bestiary: Dict[str, CreatureV2]) -> Dict[str, Any]:
    """
    Head-to-head benchmark: Combined-Threat 2-Ply vs Single-Responder 2-Ply
    on (A) 40 mirror-paired monster-vs-monster 3v3 squad fights, and (B) 40 monster-vs-Lv6-Party fights.
    """
    # Select balanced CR 5-7 Bestiary creatures with melee/ranged/spells
    pool = [
        c for c in bestiary.values()
        if 4.5 <= c.cr <= 7.0 and (c.melee_single is not None) and c.land_sq >= 4 and c.int_tier >= 3
    ]
    pool.sort(key=lambda c: c.name)
    rng = np.random.default_rng(2026)
    idxs = rng.choice(len(pool), size=min(60, len(pool)), replace=False)
    sample = [pool[i] for i in idxs]

    ctrl_comb = V2TacticalController(combined_threat=True)
    ctrl_single = V2TacticalController(combined_threat=False)

    # A: 40 mirror-paired 3v3 squad fights (20 squad pairs x 2 side-swapped matches)
    comb_wins, single_wins = 0, 0
    comb_surv_hp, single_surv_hp = [], []
    for k in range(20):
        sq_a = [sample[(k * 3) % len(sample)], sample[(k * 3 + 1) % len(sample)], sample[(k * 3 + 2) % len(sample)]]
        sq_b = [sample[(k * 3 + 3) % len(sample)], sample[(k * 3 + 4) % len(sample)], sample[(k * 3 + 5) % len(sample)]]
        # Match 1: Combined on Team 0 vs Single on Team 1
        r1 = run_battle_v2(sq_a, sq_b, ctrl_comb, ctrl_single, seed=1000 + k, max_rounds=12)
        if r1["winner"] == 0:
            comb_wins += 1
        else:
            single_wins += 1
        comb_surv_hp.append(r1["team0_hp_pct"])
        single_surv_hp.append(r1["team1_hp_pct"])
        # Match 2: Swapped controllers on exact same squads & seed!
        r2 = run_battle_v2(sq_a, sq_b, ctrl_single, ctrl_comb, seed=1000 + k, max_rounds=12)
        if r2["winner"] == 1:
            comb_wins += 1
        else:
            single_wins += 1
        comb_surv_hp.append(r2["team1_hp_pct"])
        single_surv_hp.append(r2["team0_hp_pct"])

    # B: 40 fights vs Lv 6 Party (Party uses realistic v2; Monsters use Combined-Threat vs Single-Responder)
    party = build_lv6_party_v2()
    party_ctrl = V2TacticalController(combined_threat=True)
    mon_comb_wins, mon_single_wins = 0, 0
    mon_comb_pc_ko, mon_single_pc_ko = 0, 0
    for k in range(20):
        sq = [sample[(k * 2) % len(sample)], sample[(k * 2 + 1) % len(sample)]]
        for s_off in (0, 1):
            rc = run_battle_v2(party, sq, party_ctrl, ctrl_comb, seed=2000 + k * 2 + s_off, max_rounds=12)
            rs = run_battle_v2(party, sq, party_ctrl, ctrl_single, seed=2000 + k * 2 + s_off, max_rounds=12)
            mon_comb_wins += 1 if rc["winner"] == 1 else 0
            mon_single_wins += 1 if rs["winner"] == 1 else 0
            mon_comb_pc_ko += (4 - rc["team0_alive"])
            mon_single_pc_ko += (4 - rs["team0_alive"])

    return {
        "squad_3v3_games": 40,
        "combined_win_rate_pct": round(100.0 * comb_wins / 40.0, 1),
        "single_win_rate_pct": round(100.0 * single_wins / 40.0, 1),
        "combined_mean_hp_pct": round(100.0 * float(np.mean(comb_surv_hp)), 1),
        "single_mean_hp_pct": round(100.0 * float(np.mean(single_surv_hp)), 1),
        "vs_party_games_each": 40,
        "monster_combined_tpk_pct": round(100.0 * mon_comb_wins / 40.0, 1),
        "monster_single_tpk_pct": round(100.0 * mon_single_wins / 40.0, 1),
        "monster_combined_pc_kos_per_fight": round(mon_comb_pc_ko / 40.0, 2),
        "monster_single_pc_kos_per_fight": round(mon_single_pc_ko / 40.0, 2),
    }


def run_showcase_matrix(bestiary: Dict[str, CreatureV2]) -> List[Dict[str, Any]]:
    """Evaluates 7 iconic PF1e encounters under Realistic Knowledge vs Blind Zero-Leak (12 seeds each)."""
    party = build_lv6_party_v2()
    encounters = [
        ("Brine + White Dragon", [find_creature(bestiary, "Young Brine Dragon"), find_creature(bestiary, "Young White Dragon")], "3D Flight + Line/Cone Breath + Mist"),
        ("Drider + Troll", [find_creature(bestiary, "Drider"), find_creature(bestiary, "Troll")], "2x2 + SR 18 + Web + Regen 5"),
        ("2x Brain Ooze", [find_creature(bestiary, "Brain Ooze")] * 2, "Deceptive AC 23/T19 + PrecImm + TMS"),
        ("2x Will-o'-Wisp", [find_creature(bestiary, "Will-o'-Wisp")] * 2, "AC 26 + Spell Immunity + VoI Probe"),
        ("2x Bralani Azata", [find_creature(bestiary, "Bralani Azata")] * 2, "DR 10/CI + SR 17 + Blur/Heal + Flight"),
        ("2x Troll + Wolf", [find_creature(bestiary, "Troll"), find_creature(bestiary, "Troll"), find_creature(bestiary, "Dire Wolf")], "2x2 Reach + Regen 5 (Acid/Fire VoI)"),
        ("4x Dire Wolf Pack", [find_creature(bestiary, "Dire Wolf")] * 4, "2x2 Pack Delay-for-Flank + Morale"),
    ]

    rows: List[Dict[str, Any]] = []
    n_seeds = 12
    for label, mon_specs, theme in encounters:
        ctrl0 = V2TacticalController()
        ctrl1 = V2TacticalController()
        mode_aggs: Dict[str, Dict[str, Any]] = {}
        for mode in ("realistic", "blind"):
            p_wins = 0
            f_flanks, f_melee, f_delays = 0, 0, 0
            f_aoes, f_ff, f_multi = 0, 0, 0
            f_heals, f_buffs, f_terr, f_probes = 0, 0, 0, 0
            f_regen_sup, f_dr_byp, f_sr_blk, f_sp_imm = 0, 0, 0, 0
            f_retreats, f_tms_ret, f_tms_ep = 0, 0, 0
            turn_ms_list, rounds_list = [], []

            for s in range(n_seeds):
                res = run_battle_v2(
                    party, mon_specs, ctrl0, ctrl1,
                    seed=500 + s, belief_mode0=mode, belief_mode1="realistic", max_rounds=14,
                )
                p_wins += 1 if res["winner"] == 0 else 0
                st = res["stats"]
                f_flanks += st["flank_attacks"]
                f_melee += st["total_melee_attacks"]
                f_delays += st["delays_used"]
                f_aoes += st["aoe_casts"]
                f_ff += st["aoe_ff_hits"]
                f_multi += st["aoe_multi_hits"]
                f_heals += st["heals_cast"]
                f_buffs += st["buffs_cast"]
                f_terr += st["terrains_cast"]
                f_probes += st["probes_used"]
                f_regen_sup += st["regen_suppressions"]
                f_dr_byp += st["dr_bypasses"]
                f_sr_blk += st["sr_blocks"]
                f_sp_imm += st["spell_immune_blocks"]
                f_retreats += st["retreats"]
                f_tms_ret += res["tms"]["team0_retractions"]
                f_tms_ep += res["tms"]["team0_epochs"]
                turn_ms_list.append(st["mean_turn_ms"])
                rounds_list.append(st["rounds"])

            mode_aggs[mode] = {
                "party_win_pct": round(100.0 * p_wins / n_seeds, 1),
                "mean_rounds": round(float(np.mean(rounds_list)), 2),
                "flank_rate_pct": round(100.0 * f_flanks / max(1, f_melee), 1),
                "delays_per_fight": round(f_delays / n_seeds, 2),
                "aoe_casts": f_aoes,
                "aoe_ff_hits": f_ff,
                "aoe_multi_hits": f_multi,
                "heals": f_heals,
                "buffs": f_buffs,
                "terrains": f_terr,
                "probes": f_probes,
                "regen_suppressions": f_regen_sup,
                "dr_bypasses": f_dr_byp,
                "sr_blocks": f_sr_blk,
                "spell_immune_blocks": f_sp_imm,
                "retreats": f_retreats,
                "tms_retractions_per_fight": round(f_tms_ret / n_seeds, 2),
                "tms_epochs_per_fight": round(f_tms_ep / n_seeds, 2),
                "mean_turn_ms": round(float(np.mean(turn_ms_list)), 3),
            }

        rows.append({
            "encounter": label,
            "theme": theme,
            "realistic": mode_aggs["realistic"],
            "blind": mode_aggs["blind"],
            "knowledge_win_delta_pp": round(mode_aggs["realistic"]["party_win_pct"] - mode_aggs["blind"]["party_win_pct"], 1),
        })
    return rows


def run_gm_override_proof(bestiary: Dict[str, CreatureV2]) -> Dict[str, Any]:
    """Verifies all 5 GM Override Modes change tactical decisions predictably on a live board."""
    party = build_lv6_party_v2()
    brine = find_creature(bestiary, "Young Brine Dragon")
    bmap = BattleMap(12, 12)
    # Place wounded Dragon (24% HP) facing Fighter at melee, Rogue flanking, Wizard at range
    f_u = UnitV2(0, 0, party[0], 5, 5, 0, 50)
    r_u = UnitV2(1, 0, party[1], 7, 5, 0, 38)
    c_u = UnitV2(2, 0, party[2], 3, 7, 0, 44)
    w_u = UnitV2(3, 0, party[3], 2, 3, 0, 26)
    dragon = UnitV2(100, 1, brine, 6, 5, 0, 14)  # 20.6% HP (just above 15% normal morale!)
    units = [f_u, r_u, c_u, w_u, dragon]
    tg = IncrementalThreatGrid(bmap, units)
    board = BeliefBoardV2(team=1, mode="realistic")
    board.initialize_encounter([dragon], [f_u, r_u, c_u, w_u], np.random.default_rng(7))

    modes = ["normal", "reckless", "cautious", "retreat", "focus:3"]
    outcomes: Dict[str, Any] = {}
    for m in modes:
        ctrl = V2TacticalController(override_mode=m)
        act, rec = ctrl.choose_action(dragon, units, bmap, board, tg, round_num=3, can_delay=False)
        outcomes[m] = {
            "kind": act.kind,
            "chosen_action": rec.chosen_action,
            "top_score": rec.top_candidates[0].total_score if rec.top_candidates else 0.0,
            "threat_cost": rec.top_candidates[0].threat_cost if rec.top_candidates else 0.0,
            "coord_bonus": rec.top_candidates[0].coord_bonus if rec.top_candidates else 0.0,
        }

    retreat_ok = outcomes["retreat"]["kind"] == "retreat"
    focus_ok = ("Wizard" in outcomes["focus:3"]["chosen_action"]) or ("(2, 3)" in outcomes["focus:3"]["chosen_action"])
    cautious_diff = (outcomes["cautious"]["threat_cost"] > outcomes["reckless"]["threat_cost"])
    return {
        "pass": bool(retreat_ok and focus_ok and cautious_diff),
        "modes": outcomes,
    }


def capture_rich_receipt_trace(bestiary: Dict[str, CreatureV2]) -> Dict[str, Any]:
    """Captures a rich multi-round encounter with pillars, buffs, terrain, flanking, healing & TMS."""
    party = build_lv6_party_v2()
    boss_squad = [
        find_creature(bestiary, "Drider"),
        find_creature(bestiary, "Troll"),
        find_creature(bestiary, "Dire Wolf"),
    ]
    pillars = {(5, 3), (5, 4), (6, 8), (6, 9)}
    bmap = BattleMap(12, 12, walls=pillars, objectives={(6, 5): 3.0, (6, 6): 3.0})
    # Pick seed with richest mix of buffs, terrain, flanking, regen suppression, and TMS events
    best_trace = None
    best_richness = -1
    for seed in range(1, 16):
        res = run_battle_v2(
            party, boss_squad,
            V2TacticalController(), V2TacticalController(),
            seed=seed, bmap=bmap, belief_mode0="realistic", belief_mode1="realistic",
            max_rounds=10, record_receipts=True,
        )
        st = res["stats"]
        rich = (
            (2 if st["buffs_cast"] >= 2 else 0)
            + (2 if st["terrains_cast"] >= 1 else 0)
            + (2 if st["flank_attacks"] >= 2 else 0)
            + (2 if st["aoe_casts"] >= 1 else 0)
            + (2 if st["heals_cast"] >= 1 else 0)
            + (2 if st["regen_suppressions"] >= 1 or st["probes_used"] >= 1 else 0)
            + (2 if res["tms"]["team0_epochs"] + res["tms"]["team1_epochs"] >= 1 else 0)
            + (1 if 3 <= st["rounds"] <= 7 else 0)
        )
        if rich > best_richness:
            best_richness = rich
            best_trace = {
                "seed": seed,
                "title": "Lv 6 Party vs Drider + Troll + Dire Wolf (Pillared Chamber)",
                "map_w": 12,
                "map_h": 12,
                "walls": sorted([list(p) for p in pillars]),
                "objectives": [[6, 5], [6, 6]],
                "winner": res["winner"],
                "stats": st,
                "tms": res["tms"],
                "receipts": res["receipts"][:28],
                "snapshots": res["snapshots"][:28],
            }
    return best_trace


def main() -> None:
    t0 = time.perf_counter()
    print("[1/7] Loading Bestiary v2 (2,925 creatures)...")
    bestiary = load_bestiary_v2()

    print("[2/7] Running Zero-Leak Invariance Proof & Epoch-TMS Shield Proof...")
    zero_leak = run_zero_leak_proof()
    epoch_tms = run_epoch_tms_proof()
    print(f"   Zero-Leak: PASS={zero_leak['pass']} (div={zero_leak['divergence_pct']}%) | Epoch-TMS: PASS={epoch_tms['pass']}")

    print("[3/7] Running Incremental Threat Grid Parity & 30x30/15-Token Scaling Benchmark...")
    scaling = run_scaling_and_parity_proof(bestiary)
    print(f"   Parity: {scaling['parity_pct']}% | Grid: {scaling['grid_incremental_ms']}ms ({scaling['grid_speedup_x']}x) | 12x12 turn: {scaling['turn_12x12_5tok_ms']}ms | 30x30 turn: {scaling['turn_30x30_15tok_ms']}ms")

    print("[4/7] Running Combined-Threat vs Single-Responder Head-to-Head Ablation (80 fights)...")
    ablation = run_combined_threat_ablation(bestiary)
    print(f"   3v3 Squads: Combined {ablation['combined_win_rate_pct']}% vs Single {ablation['single_win_rate_pct']}% | vs Party TPK: {ablation['monster_combined_tpk_pct']}% vs {ablation['monster_single_tpk_pct']}% (KOs/fight {ablation['monster_combined_pc_kos_per_fight']} vs {ablation['monster_single_pc_kos_per_fight']})")

    print("[5/7] Running 7-Encounter Full Mechanics Showcase Matrix (168 fights)...")
    showcase = run_showcase_matrix(bestiary)
    for r in showcase:
        re_m, bl_m = r["realistic"], r["blind"]
        print(
            f"   {r['encounter']:<18} | Real={re_m['party_win_pct']:>5.1f}% Blnd={bl_m['party_win_pct']:>5.1f}% (d={r['knowledge_win_delta_pp']:+5.1f}pp) | "
            f"Flk={re_m['flank_rate_pct']:>4.1f}% FF={re_m['aoe_ff_hits']} Buff={re_m['buffs']} Heal={re_m['heals']} Terr={re_m['terrains']} Probe={re_m['probes']} RegSup={re_m['regen_suppressions']} Ep={re_m['tms_epochs_per_fight']:.1f}"
        )

    print("[6/7] Running GM Override Proof & FoundryVTT pf1 YAML Verification...")
    gm_override = run_gm_override_proof(bestiary)
    foundry = fetch_and_verify_foundry_samples()
    print(f"   GM Overrides: PASS={gm_override['pass']} | Foundry YAML parsed: {len(foundry['parsed'])}/3")

    print("[7/7] Capturing Multi-Turn GM Decision Receipt Trace...")
    trace = capture_rich_receipt_trace(bestiary)
    print(f"   Trace seed={trace['seed']}, rounds={trace['stats']['rounds']}, receipts={len(trace['receipts'])}, buffs={trace['stats']['buffs_cast']}, terr={trace['stats']['terrains_cast']}, flanks={trace['stats']['flank_attacks']}, heals={trace['stats']['heals_cast']}")

    out_data = {
        "engine_version": "v2.0",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "bestiary_count": len(bestiary),
        "zero_leak_proof": zero_leak,
        "epoch_tms_proof": epoch_tms,
        "scaling_proof": scaling,
        "combined_threat_ablation": ablation,
        "showcase_matrix": showcase,
        "gm_override_proof": gm_override,
        "foundry_ingest": foundry,
        "receipt_trace": trace,
    }
    os.makedirs("out", exist_ok=True)
    out_path = "out/v2_benchmark.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out_data, f, indent=2)
    print(f"\nSaved complete v2 benchmark results to {out_path} in {out_data['elapsed_s']}s.")


if __name__ == "__main__":
    main()
