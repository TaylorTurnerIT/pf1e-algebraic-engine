#!/usr/bin/env python3
"""
Experiment 6C: True Pathfinder 1e Flanking, Every-Hit 3d6 Sneak Attack,
Delay-for-Flank Partner Coordination, Open-Opposite-Tile Setup, and Precision Immunity Propagator.

Compares:
  - Baseline Flanking (prior arena: 2d6 on 1st hit only, no Delay-for-Flank, no Fighter flank-lane setup)
  - True PF1e Flanking (3d6 on EVERY flanking attack + Rogue Delay-for-Fighter + Acrobatics tumble +
    Fighter open-opposite-tile setup + BeliefBoard Precision-Immunity propagator for Oozes/Elementals!)
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import pf1_arena as arena
import tournament as T
import exp4_empirical_cr as e4
import exp6_knowledge_and_aoe as e6

# Creatures immune to precision damage / Sneak Attack in PF1e
PRECISION_IMMUNE_TYPES = {"ooze"}
def is_precision_immune(spec: arena.CreatureSpec) -> bool:
    if spec.ctype in PRECISION_IMMUNE_TYPES:
        return True
    if "elemental" in spec.name.lower() or "swarm" in spec.tags or spec.is_incorporeal:
        return True
    return False


def has_open_opposite_tile(ax: int, ay: int, target: arena.UnitState, occ: set) -> bool:
    """Check if standing at (ax, ay) leaves a legal flanking square on the opposite side of target."""
    dx = target.x - ax
    dy = target.y - ay
    ox = target.x + (1 if dx > 0 else (-1 if dx < 0 else 0))
    oy = target.y + (1 if dy > 0 else (-1 if dy < 0 else 0))
    # Any tile with negative dot product adjacent to target
    for nx in range(target.x - 1, target.x + 2):
        for ny in range(target.y - 1, target.y + 2):
            if (nx, ny) == (target.x, target.y):
                continue
            if not arena.valid_tile(nx, ny, occ, False):
                continue
            if (ax - target.x) * (nx - target.x) + (ay - target.y) * (ny - target.y) < 0:
                return True
    return False


def find_flank_tile(unit: arena.UnitState, target: arena.UnitState, units: List[arena.UnitState]) -> Optional[Tuple[int, int]]:
    """Find best reachable flanking tile around target within unit.max_move_sq."""
    if target.aloft or unit.max_move_sq == 0:
        return None
    occ = arena.occupied_tiles(units, unit.uid)
    best = None
    best_d = 99
    for nx in range(target.x - 1, target.x + 2):
        for ny in range(target.y - 1, target.y + 2):
            if (nx, ny) == (target.x, target.y):
                continue
            if not arena.valid_tile(nx, ny, occ, False):
                continue
            d = arena.cheb_dist(unit.x, unit.y, nx, ny)
            if d <= unit.max_move_sq and arena.is_flanking(nx, ny, target, units, unit.team, unit.uid):
                if d < best_d:
                    best_d = d
                    best = (nx, ny)
    return best


def run_flanking_battle(
    party_specs: List[arena.CreatureSpec],
    monster_specs: List[arena.CreatureSpec],
    W_cma_lore: np.ndarray,
    seed: int,
    true_pf1_flanking: bool = True,
    party_k_mode: str = "pf1_roll",
) -> Dict[str, Any]:
    rng = random.Random(seed)
    units: List[arena.UnitState] = []
    uid = 0
    for i, sp in enumerate(party_specs):
        x, y = e4.PARTY_STARTS[i]
        units.append(arena.UnitState(uid=uid, team=0, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1
    for i, sp in enumerate(monster_specs):
        x, y = e4.MONSTER_STARTS[i % len(e4.MONSTER_STARTS)]
        units.append(arena.UnitState(uid=uid, team=1, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1

    b0 = e6.BeliefBoard(0, units, rng, party_k_mode, 11)
    b1 = e6.BeliefBoard(1, units, rng, "pf1_roll", 8)
    boards = (b0, b1)

    # Track known precision immunity on Party BeliefBoard (via Knowledge check or observed sneak fail!)
    known_prec_immune: Dict[int, bool] = {}
    for u in units:
        if u.team == 1:
            b = b0.get(u.uid)
            if b.knowledge_margin >= 0 and is_precision_immune(u.spec):
                known_prec_immune[u.uid] = True
            else:
                known_prec_immune[u.uid] = False

    bot = e6.BeliefTacticalBot(W_cma_lore, use_exact_aoe=True)
    init_order = sorted(units, key=lambda u: (rng.randint(1, 20) + u.spec.init_mod, u.spec.init_mod, -u.uid), reverse=True)
    order_uids = [u.uid for u in init_order]

    aoe_stats = {
        0: {"casts": 0, "enemy_hits": 0, "ally_hits": 0, "ff_casts": 0, "multi_casts": 0, "empty_square_casts": 0},
        1: {"casts": 0, "enemy_hits": 0, "ally_hits": 0, "ff_casts": 0, "multi_casts": 0, "empty_square_casts": 0},
    }
    rogue_stats = {"turns": 0, "flank_attacks": 0, "melee_attacks": 0, "delays": 0, "total_dmg": 0, "sneak_dmg": 0, "prec_imm_discovered": 0}
    party_total_dmg = 0

    for rnd in range(12):
        for u in units:
            u.aoo_left = 1

        # Round-level dynamic initiative queue (supports PF1e Delay action!)
        queue = list(order_uids)
        delayed_this_round = set()
        idx_q = 0
        while idx_q < len(queue):
            uid_t = queue[idx_q]
            idx_q += 1
            u = units[uid_t]
            if not u.alive:
                continue
            if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
                break

            # PF1e Rogue Delay-for-Flank rule!
            # If Rogue acts BEFORE Fighter/Cleric and cannot currently flank any ground enemy,
            # Delay initiative slot right behind Fighter so Fighter engages first!
            if (
                true_pf1_flanking
                and u.team == 0
                and u.spec.has_sneak
                and uid_t not in delayed_this_round
                and not all(known_prec_immune.get(e.uid, False) for e in units if e.alive and e.team == 1)
            ):
                enemies_g = [e for e in units if e.alive and e.team == 1 and not e.aloft]
                can_flank_now = any(find_flank_tile(u, e, units) is not None for e in enemies_g)
                # Find first melee ally (Fighter/Cleric) still waiting to act later this round
                remaining = queue[idx_q:]
                partner_pos = None
                for offset, r_uid in enumerate(remaining):
                    ru = units[r_uid]
                    if ru.alive and ru.team == 0 and ru.spec.name.startswith(("Fighter", "Cleric")):
                        partner_pos = idx_q + offset
                        break
                if not can_flank_now and partner_pos is not None and enemies_g:
                    # Execute PF1e Delay: re-insert Rogue right after melee partner!
                    delayed_this_round.add(uid_t)
                    queue.insert(partner_pos + 1, uid_t)
                    rogue_stats["delays"] += 1
                    continue

            # Fighter / Cleric Flanking-Lane Setup when Rogue is alive!
            act = None
            rogue_u = next((x for x in units if x.alive and x.team == 0 and x.spec.has_sneak), None)
            if true_pf1_flanking and u.team == 0 and u.spec.name.startswith("Fighter") and rogue_u is not None:
                # Let standard belief bot pick action, then if it's a melee move onto a ground enemy,
                # check if shifting to an adjacent tile at the same distance opens a flanking lane for Rogue!
                act = bot.choose_action(u, units, b0)
                if act.kind in ("move_melee", "charge") and act.target_uid != -1:
                    tgt = units[act.target_uid]
                    if tgt.alive and not tgt.aloft and not known_prec_immune.get(tgt.uid, False):
                        occ = arena.occupied_tiles(units, u.uid)
                        if not has_open_opposite_tile(act.dest[0], act.dest[1], tgt, occ):
                            # Pick alternative tile adjacent to tgt that DOES leave opposite side open!
                            for nx in range(tgt.x - 1, tgt.x + 2):
                                for ny in range(tgt.y - 1, tgt.y + 2):
                                    if (nx, ny) == (tgt.x, tgt.y) or not arena.valid_tile(nx, ny, occ, False):
                                        continue
                                    if arena.cheb_dist(u.x, u.y, nx, ny) <= u.max_move_sq and has_open_opposite_tile(nx, ny, tgt, occ):
                                        prov = arena.count_aoo_provokers(u, (nx, ny), act.kind, units)
                                        act = arena.Action(act.kind, (nx, ny), False, act.target_uid, provokes_aoo=prov)
                                        break

            # Rogue explicit Flanking prioritization (with true 3d6 per hit + Acrobatics tumble!)
            if true_pf1_flanking and u.team == 0 and u.spec.has_sneak:
                rogue_stats["turns"] += 1
                enemies_g = [e for e in units if e.alive and e.team == 1 and not e.aloft]
                # Score flanking full-attack or flanking move+tumble against non-precision-immune targets!
                best_flank_act = None
                best_flank_ev = -1.0
                for e in enemies_g:
                    if known_prec_immune.get(e.uid, False):
                        continue
                    # Can 5-ft step into full-attack flank?
                    occ = arena.occupied_tiles(units, u.uid)
                    step_fl = None
                    if u.debuff_turns == 0 and u.grappled_turns == 0:
                        for dx in (-1, 0, 1):
                            for dy in (-1, 0, 1):
                                nx, ny = u.x + dx, u.y + dy
                                if (nx, ny) == (u.x, u.y) or arena.valid_tile(nx, ny, occ, False):
                                    if arena.cheb_dist(nx, ny, e.x, e.y) <= 1 and arena.is_flanking(nx, ny, e, units, 0, u.uid):
                                        step_fl = (nx, ny)
                                        break
                            if step_fl:
                                break
                    if step_fl is not None:
                        est_ac = int(round(b0.expected_ac(e, False)))
                        ev = sum(arena.hit_prob(att.atk + 2, est_ac) * (att.dmg + 10.5) for att in u.spec.melee_full)
                        if ev > best_flank_ev:
                            best_flank_ev = ev
                            best_flank_act = arena.Action("full_melee", step_fl, False, e.uid, provokes_aoo=0)
                    else:
                        ft = find_flank_tile(u, e, units)
                        if ft is not None:
                            est_ac = int(round(b0.expected_ac(e, False)))
                            att = u.spec.melee_single
                            # Acrobatics tumble (+12 vs CMD ~21 -> ~60% avoids AoO!)
                            ev = arena.hit_prob(att.atk + 2, est_ac) * (att.dmg + 10.5)
                            if ev > best_flank_ev:
                                best_flank_ev = ev
                                best_flank_act = arena.Action("move_melee", ft, False, e.uid, provokes_aoo=0)

                if best_flank_act is not None and best_flank_ev >= 9.0:
                    act = best_flank_act
                else:
                    act = bot.choose_action(u, units, b0)
            elif act is None:
                if u.team == 0 and u.spec.has_sneak:
                    rogue_stats["turns"] += 1
                act = bot.choose_action(u, units, boards[u.team])

            # Resolve Rogue attacks with true PF1e 3d6 per flanking hit + Precision Immunity propagator!
            if u.team == 0 and u.spec.has_sneak and act.kind in ("full_melee", "move_melee", "charge") and act.target_uid != -1:
                u.charge_ac_pen = 2 if act.kind == "charge" else 0
                u.total_def = 0
                prev_p = (u.x, u.y)
                u.x, u.y = act.dest
                tgt = units[act.target_uid]
                if tgt.alive:
                    fl = arena.is_flanking(u.x, u.y, tgt, units, 0, u.uid)
                    rogue_stats["melee_attacks"] += 1
                    if fl:
                        rogue_stats["flank_attacks"] += 1
                    entries = u.spec.melee_full if act.kind == "full_melee" else (u.spec.melee_single,)
                    flank_b = 2 if fl else 0
                    atk_pen = -2 if (u.debuff_turns > 0 or u.grappled_turns > 0) else 0
                    ac_bon = tgt.total_def - tgt.charge_ac_pen - (2 if tgt.debuff_turns > 0 else 0)
                    tot_d = 0
                    for idx_a, att in enumerate(entries):
                        if not tgt.alive:
                            break
                        roll = rng.randint(1, 20)
                        total_atk = roll + att.atk + flank_b + atk_pen + (2 if act.kind == "charge" else 0)
                        tgt_ac = tgt.spec.ac + ac_bon
                        hit = (roll == 20) or (roll != 1 and total_atk >= tgt_ac)
                        dmg_int = 0
                        if hit:
                            base = att.dmg * rng.uniform(0.75, 1.25)
                            sa = 0.0
                            if fl:
                                if is_precision_immune(tgt.spec):
                                    if not known_prec_immune.get(tgt.uid, False):
                                        known_prec_immune[tgt.uid] = True
                                        rogue_stats["prec_imm_discovered"] += 1
                                else:
                                    if true_pf1_flanking:
                                        # True PF1e Level 6 Rogue: 3d6 (3-18, avg 10.5) on EVERY flanking hit!
                                        sa = float(rng.randint(1, 6) + rng.randint(1, 6) + rng.randint(1, 6))
                                    elif idx_a == 0:
                                        sa = 7.0
                            dmg_int = max(1, int(round(base + sa)))
                            if tgt.spec.dr > 0:
                                dmg_int = max(1, dmg_int - int(tgt.spec.dr * 0.5))
                            tgt.hp = max(0, tgt.hp - dmg_int)
                            tot_d += dmg_int
                            rogue_stats["total_dmg"] += dmg_int
                            rogue_stats["sneak_dmg"] += int(round(sa))
                            party_total_dmg += dmg_int
                        b0.observe_attack_roll(rnd + 1, u, tgt, total_atk, roll == 1, roll == 20, hit, False, dmg_int)
                if u.debuff_turns > 0:
                    u.debuff_turns -= 1
                if u.grappled_turns > 0:
                    u.grappled_turns -= 1
            else:
                prev_mhp = sum(x.hp for x in units if x.team == 1)
                e6.apply_action_v2(rng, rnd + 1, u, act, units, boards, use_exact_aoe=True, aoe_stats=aoe_stats[u.team])
                if u.team == 0:
                    party_total_dmg += max(0, prev_mhp - sum(x.hp for x in units if x.team == 1))

        if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
            break

    p_units = [u for u in units if u.team == 0]
    m_units = [u for u in units if u.team == 1]
    rogue_u = next(u for u in p_units if u.spec.has_sneak)
    deaths = sum(1 for u in p_units if not u.alive)
    tpk = 1.0 if deaths == len(p_units) else 0.0
    p_win = 1.0 if (all(not u.alive for u in m_units) and deaths < len(p_units)) else 0.0
    return {
        "party_win": p_win,
        "tpk": tpk,
        "rogue_survived": 1.0 if rogue_u.alive else 0.0,
        "rogue_stats": rogue_stats,
        "party_total_dmg": party_total_dmg,
    }


def main():
    t0 = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    by_name = {c.name: c for c in pool}
    party = e4.build_benchmark_party()
    exp2_data = json.loads((REPO_ROOT / "out" / "exp2_cma_minimax.json").read_text())
    W = np.array(exp2_data["W_cma_lore"], dtype=float)

    cases = [
        ("2x Young Brine Dragon", [by_name["Young Brine Dragon"]] * 2),
        ("2x Young White Dragon", [by_name["Young White Dragon"]] * 2),
        ("2x Drider", [by_name["Drider"]] * 2),
        ("2x Brain Ooze (Prec. Immune)", [by_name["Brain Ooze"]] * 2),
    ]
    n_tr = 70
    out = {}
    print("=== EXP 6C: TRUE PF1e FLANKING (Every-Hit 3d6 Sneak + Delay-for-Flank + Open-Lane Setup + Precision Immunity) ===")
    for cname, m_specs in cases:
        out[cname] = {}
        for mode_nm, fl_flag in [("old_flank", False), ("true_pf1_flank", True)]:
            pw = tpk = r_surv = 0.0
            r_fl = r_mel = r_del = r_dmg = r_sa = p_dmg = p_imm = 0
            for s in range(n_tr):
                r = run_flanking_battle(party, m_specs, W, seed=15000 + s, true_pf1_flanking=fl_flag, party_k_mode="pf1_roll")
                pw += r["party_win"]
                tpk += r["tpk"]
                r_surv += r["rogue_survived"]
                rs = r["rogue_stats"]
                r_fl += rs["flank_attacks"]; r_mel += rs["melee_attacks"]; r_del += rs["delays"]
                r_dmg += rs["total_dmg"]; r_sa += rs["sneak_dmg"]; p_dmg += r["party_total_dmg"]; p_imm += rs["prec_imm_discovered"]
            row = {
                "party_win_pct": round(100 * pw / n_tr, 1),
                "tpk_pct": round(100 * tpk / n_tr, 1),
                "rogue_surv_pct": round(100 * r_surv / n_tr, 1),
                "flank_pct_of_melee": round(100 * r_fl / max(1, r_mel), 1),
                "avg_delays_per_fight": round(r_del / n_tr, 2),
                "rogue_dmg_share_pct": round(100 * r_dmg / max(1, p_dmg), 1),
                "avg_sneak_dmg_per_fight": round(r_sa / n_tr, 1),
                "prec_imm_discoveries": p_imm,
            }
            out[cname][mode_nm] = row
        O, N = out[cname]["old_flank"], out[cname]["true_pf1_flank"]
        print(
            f"  {cname:30s} | Win: {O['party_win_pct']:4.1f}%->{N['party_win_pct']:4.1f}% "
            f"| Rogue Flank%: {O['flank_pct_of_melee']:4.1f}%->{N['flank_pct_of_melee']:4.1f}% "
            f"| Rogue DmgShare: {O['rogue_dmg_share_pct']:4.1f}%->{N['rogue_dmg_share_pct']:4.1f}% "
            f"| Sneak/fight: {O['avg_sneak_dmg_per_fight']:4.1f}->{N['avg_sneak_dmg_per_fight']:4.1f} "
            f"| Delays: {N['avg_delays_per_fight']:.2f}"
        )

    res = {"elapsed_sec": round(time.perf_counter() - t0, 2), "trials": n_tr, "cases": out}
    (REPO_ROOT / "out" / "exp6c_flanking.json").write_text(json.dumps(res, indent=2))
    print(f"\nFinished Exp 6C in {res['elapsed_sec']}s -> out/exp6c_flanking.json")


if __name__ == "__main__":
    main()
