#!/usr/bin/env python3
"""
Experiment 5: Combining Squad-HTN (Bipartite Linear Assignment + HTN) with CMA-Minimax (INT-Gated 2-Ply Adversarial Search).

Tests four clean compositional ablations without retraining CMA weights (reusing W_cma_lore from Exp 2):
  1. HTN-CMA-Fast      : Zero-lookahead Squad-HTN upgraded with W_cma_lore + Tier-2 instinctive logic (~0.11 ms)
  2. HTN-Minimax-Split : Tier 0-2 CMA-Lore/Instinctive, Tier 3 (Tactical) HTN-CMA-Fast, Tier 4 (Genius) 2-ply HTN-Minimax (~0.15 ms)
  3. HTN-Minimax-Soft  : Tier 3-4 Bipartite HTN role assignment + union (HTN + CMA) beam verified by 2-ply Minimax (soft prior, beta_htn=0.10)
  4. HTN-Minimax-Firm  : Tier 3-4 Bipartite HTN role assignment with firmer role commitment (pure HTN beam, beta_htn=0.22)

Evaluates:
  - Validation check on train_matches (no test leakage)
  - Full 10-model Held-Out Mirrored Round-Robin on 133 unseen CR 4-7 Bestiary monsters (40 mirrored pairs = 80 games/pair = 3,600 battles)
  - High-INT vs Low-INT squad breakdown + Exact 10x10 Minimax LP Nash Equilibrium
  - Empirical Level 6 Adventuring Party calibration across all 264 CR 4-7 creatures (3,168 battles) vs Exp 4 baselines
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pf1_arena as arena
import tournament as T
import exp2_cma_minimax as e2
import exp3_squad_htn as e3
from exp1_role_map_elites import RoleMAPElitesBot


# ============================================================================
# 1. Combined Architecture: SquadHTNMinimaxBot
# ============================================================================

class SquadHTNMinimaxBot:
    """
    Composable Squad-HTN + CMA-Minimax controller supporting all 4 ablation modes:
      - mode="fast"  : 1-step Squad-HTN using W_cma_lore + Tier-2 instinctive logic (0 lookahead)
      - mode="split" : Tier 3 uses fast Squad-HTN; Tier 4 (Genius) runs 2-ply HTN-Minimax
      - mode="soft"  : Tier 3 & 4 run 2-ply HTN-Minimax with union (HTN + CMA) beam & soft HTN prior
      - mode="firm"  : Tier 3 & 4 run 2-ply HTN-Minimax with pure HTN-ranked beam & firmer HTN prior
    """

    def __init__(
        self,
        W_cma_lore: np.ndarray,
        mode: str = "soft",
        beta_htn: float = 0.10,
        alpha_cma: float = 0.035,
        name: str = "HTN-Minimax-Soft",
        track_stats: bool = False,
    ):
        self.W = np.array(W_cma_lore, dtype=float)
        self.mode = mode
        self.beta_htn = float(beta_htn)
        self.alpha_cma = float(alpha_cma)
        self.name = name
        self.track_stats = track_stats

        # Reuse exact verified components from Exp 2 & Exp 3
        self.cma_mm = e2.CMAMinimaxBot(self.W, name="CMA-MM-Inner", alpha_s1=alpha_cma)
        self.htn = e3.SquadHTNBot(
            W_matrix=self.W,
            overkill_prevention=True,
            ff_avoidance=True,
            name="HTN-Inner",
            track_stats=False,
        )
        self.override_count = 0
        self.minimax_turns = 0
        self.htn_agree_count = 0
        self.cma_agree_count = 0

    @classmethod
    def from_saved(
        cls,
        mode: str = "soft",
        beta_htn: float = 0.10,
        alpha_cma: float = 0.035,
        name: str = "HTN-Minimax-Soft",
        exp2_path: str | Path = "out/exp2_cma_minimax.json",
    ) -> "SquadHTNMinimaxBot":
        p = Path(exp2_path)
        if not p.exists():
            p = REPO_ROOT / exp2_path
        data = json.loads(p.read_text())
        W = np.array(data["W_cma_lore"], dtype=float)
        return cls(W, mode=mode, beta_htn=beta_htn, alpha_cma=alpha_cma, name=name)

    def _score_cma_action(
        self,
        unit: arena.UnitState,
        act: arena.Action,
        units: List[arena.UnitState],
        enemies_now: List[arena.UnitState],
        dials: np.ndarray,
        best_pf: float,
    ) -> float:
        f = T.action_features(unit, act, units, use_int_fog=True)
        if act.kind == "control" and unit.ctrl_left > 0:
            tgt = next((u for u in enemies_now if u.uid == act.target_uid), None)
            if tgt is not None:
                pf = arena.fail_save_prob(
                    unit.spec.ctrl_dc,
                    e2.perceived_save(unit, tgt, use_int_fog=True),
                )
                rel = 1.0 if (pf >= best_pf - 0.08 and pf >= 0.50) else 0.25
                t_mod = (
                    1.0
                    + 0.15 * (tgt.hp / float(tgt.spec.hp))
                    + (0.10 if (tgt.spec.melee_full and len(tgt.spec.melee_full) >= 2) else 0.0)
                )
                f[4] = (pf ** 1.5) * rel * t_mod * 1.50
        return float(dials @ f)

    def _squad_leaf_eval(
        self,
        s_en: List[arena.UnitState],
        my_team: int,
        me_uid: int,
        responder_uid: int,
        plan: e3.SquadPlan,
        htn_delta: float,
        cma_s1: float,
        coord_bonus: float = 0.0,
        ctrl_uid: int = -1,
        ctrl_pf: float = 0.0,
    ) -> float:
        base_v = e2.tactical_board_eval(
            s_en,
            my_team,
            me_uid,
            responder_uid,
            ctrl_uid=ctrl_uid,
            ctrl_pf=ctrl_pf,
        )
        # Squad Lanchester bonus: extra reward if the squad's highest-priority target is down or critical
        p_u = next((u for u in s_en if u.uid == plan.primary_uid), None)
        lanchester_b = 0.0
        if p_u is not None:
            if not p_u.alive:
                lanchester_b = 0.16
            elif p_u.hp <= 0.25 * p_u.spec.hp:
                lanchester_b = 0.06
        if self.mode == "synergy":
            bounded_htn = max(-1.5, htn_delta)
            return base_v + lanchester_b + coord_bonus + self.beta_htn * bounded_htn + self.alpha_cma * cma_s1
        return base_v + lanchester_b + self.beta_htn * htn_delta + self.alpha_cma * cma_s1

    def _eval_responder_squad(
        self,
        responder: arena.UnitState,
        state: List[arena.UnitState],
        my_team: int,
        me_uid: int,
        top_en: int,
        plan: e3.SquadPlan,
        htn_delta: float,
        cma_s1: float,
        coord_bonus: float = 0.0,
        ctrl_uid: int = -1,
        ctrl_pf: float = 0.0,
    ) -> float:
        e_acts = arena.generate_actions(responder, state)
        e_scored = [(e2.fast_enemy_action_threat(responder, ea, state), ea) for ea in e_acts]
        e_scored.sort(key=lambda x: -x[0])
        worst = 1e9
        for _, ea in e_scored[:top_en]:
            s_en, _ = e2.expected_state_int_aware(responder, ea, state, use_int_fog=True)
            v = self._squad_leaf_eval(
                s_en,
                my_team,
                me_uid,
                responder.uid,
                plan=plan,
                htn_delta=htn_delta,
                cma_s1=cma_s1,
                coord_bonus=coord_bonus,
                ctrl_uid=ctrl_uid,
                ctrl_pf=ctrl_pf,
            )
            if v < worst:
                worst = v
        return worst

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        enemies = [u for u in units if u.alive and u.team != unit.team]
        if not enemies:
            return arena.Action("defend", (unit.x, unit.y), unit.aloft)

        tier = unit.spec.int_tier

        # Tier 0-1 (Mindless / Animal): fast 1-step Lore-Regularized CMA-Utility (faithful, relentless)
        if tier <= 1 or unit.spec.is_mindless:
            return self.cma_mm.base_utility.choose_action(unit, units)

        # Tier 2 (Instinctive INT 3-7): CMA-Minimax's 1-step noisy-perception instinctive policy
        if tier == 2:
            return self.cma_mm._instinctive_action(unit, units)

        allies = [u for u in units if u.alive and u.team == unit.team]
        tactical_allies = [u for u in allies if u.spec.int_tier >= 3]

        # Synergy mode: when only 1 tactical ally is alive, there is no multi-ally bipartite squad to coordinate -> pure CMA-Minimax!
        if self.mode == "synergy" and len(tactical_allies) < 2:
            return self.cma_mm.choose_action(unit, units)

        # Tier 3-4 (Tactical INT 8-13 & Genius INT 14+):
        # Stage 1: Exact Bipartite Squad Commander (Lanchester triage + HTN doctrine + linear_sum_assignment)
        plan = self.htn._build_squad_plan(unit, units)
        role = plan.assignments[unit.uid]

        acts = arena.generate_actions(unit, units)
        dials = self.cma_mm._get_dials(unit.spec)

        has_offensive = any(
            a.kind in ("full_melee", "move_melee", "charge", "ranged", "aoe", "control")
            for a in acts
        )
        primary_e = next(e for e in enemies if e.uid == plan.primary_uid)
        best_weapon_kills_primary = False
        can_full_melee_primary = False
        for a in acts:
            if a.target_uid == plan.primary_uid and a.kind in ("full_melee", "move_melee", "charge", "ranged"):
                if a.kind == "full_melee":
                    can_full_melee_primary = True
                ed, _, _ = e3._action_expected_damage(unit, a, units)
                if ed >= primary_e.hp:
                    best_weapon_kills_primary = True

        min_perc_ctrl_sv = (
            min(e3._perceived_save(unit, e, unit.spec.ctrl_save) for e in enemies)
            if unit.ctrl_left > 0
            else 0.0
        )

        # Score all actions under Squad-HTN (with W_cma_lore dials!)
        htn_scored: List[Tuple[float, arena.Action]] = []
        htn_flags_map: Dict[arena.Action, Dict[str, bool]] = {}
        for a in acts:
            sc, flg = self.htn._score_action_htn(
                unit=unit,
                act=a,
                units=units,
                allies=allies,
                dials=dials,
                plan=plan,
                role=role,
                enemies=enemies,
                has_offensive=has_offensive,
                best_weapon_kills_primary=best_weapon_kills_primary,
                can_full_melee_primary=can_full_melee_primary,
                min_perc_ctrl_sv=min_perc_ctrl_sv,
            )
            htn_scored.append((sc, a))
            htn_flags_map[a] = flg
        htn_scored.sort(key=lambda x: -x[0])

        # Fast mode (0 lookahead) or Split mode on Tactical tier 3
        if self.mode == "fast" or (self.mode == "split" and tier == 3):
            return htn_scored[0][1]

        # Stage 2: Score actions under CMA-Utility as well, then form the candidate beam
        best_pf = 0.0
        if unit.ctrl_left > 0:
            best_pf = max(
                arena.fail_save_prob(unit.spec.ctrl_dc, e2.perceived_save(unit, e, use_int_fog=True))
                for e in enemies
            )
        cma_map: Dict[arena.Action, float] = {}
        htn_map: Dict[arena.Action, float] = {a: sc for sc, a in htn_scored}
        cma_scored: List[Tuple[float, arena.Action]] = []
        for _, a in htn_scored:
            cs = self._score_cma_action(unit, a, units, enemies, dials, best_pf)
            cma_map[a] = cs
            cma_scored.append((cs, a))
        cma_scored.sort(key=lambda x: -x[0])

        top_my, top_en = (4, 3) if tier == 3 else (5, 4)

        if self.mode == "firm":
            candidates_raw = self.cma_mm._select_diverse_top(htn_scored, top_my)
            cand_actions = [a for _, a in candidates_raw]
        elif self.mode == "synergy":
            # CMA-Minimax diverse beam PLUS guaranteed inclusion of top-2 HTN squad plays!
            cma_beam = [a for _, a in self.cma_mm._select_diverse_top(cma_scored, top_my)]
            cand_actions = list(cma_beam)
            for _, ha in htn_scored[:2]:
                if ha not in cand_actions:
                    cand_actions.append(ha)
        else:
            cand_actions = []
            seen = set()
            htn_idx = 0
            cma_idx = 0
            turn_htn = True
            while len(cand_actions) < top_my and (htn_idx < len(htn_scored) or cma_idx < len(cma_scored)):
                if turn_htn and htn_idx < len(htn_scored):
                    a = htn_scored[htn_idx][1]
                    htn_idx += 1
                    if a not in seen:
                        seen.add(a)
                        cand_actions.append(a)
                elif cma_idx < len(cma_scored):
                    a = cma_scored[cma_idx][1]
                    cma_idx += 1
                    if a not in seen:
                        seen.add(a)
                        cand_actions.append(a)
                turn_htn = not turn_htn

        top_htn_sc = htn_scored[0][0]
        top_htn_act = htn_scored[0][1]
        top_cma_act = cma_scored[0][1]

        # Stage 3: 2-Ply Adversarial Verification with Squad-Aware Leaf
        best_a = cand_actions[0]
        best_val = -1e9
        for a1 in cand_actions:
            s_after_me, ctrl_pf = e2.expected_state_int_aware(
                unit, a1, units, use_int_fog=True, force_ctrl_debuff=False
            )
            enemies_next = [u for u in s_after_me if u.alive and u.team != unit.team]
            if not enemies_next:
                best_a = a1
                break

            responder = self.cma_mm._pick_responder(enemies_next, a1.dest)
            ctrl_uid = a1.target_uid if a1.kind == "control" else -1
            eff_pf = ctrl_pf if (ctrl_pf >= best_pf - 0.08 and ctrl_pf >= 0.50) else (ctrl_pf * 0.30)
            htn_delta = htn_map[a1] - top_htn_sc
            cma_s1 = cma_map[a1]

            # Explicit bounded squad coordination bonus for synergy mode
            coord_b = 0.0
            if self.mode == "synergy":
                fl = htn_flags_map[a1]
                if fl["overkill_redirect"]:
                    coord_b += 0.09
                if fl["economy_save"]:
                    coord_b += 0.08
                if fl["flank_taken"] or fl["backline_pin"]:
                    coord_b += 0.07
                if fl["aoe_dodged"]:
                    coord_b -= 0.14
                if fl["ff_avoided"]:
                    coord_b -= 0.16

            if a1.kind == "control" and ctrl_uid == responder.uid and ctrl_pf > 0.0:
                v_pass = self._eval_responder_squad(
                    responder, s_after_me, unit.team, unit.uid, top_en,
                    plan=plan, htn_delta=htn_delta, cma_s1=cma_s1, coord_bonus=coord_b,
                    ctrl_uid=ctrl_uid, ctrl_pf=0.0,
                )
                s_fail = [u.copy() for u in s_after_me]
                r_fail = next(u for u in s_fail if u.uid == responder.uid)
                r_fail.debuff_turns = max(r_fail.debuff_turns, 2)
                v_fail = self._eval_responder_squad(
                    r_fail, s_fail, unit.team, unit.uid, min(2, top_en),
                    plan=plan, htn_delta=htn_delta, cma_s1=cma_s1, coord_bonus=coord_b,
                    ctrl_uid=ctrl_uid, ctrl_pf=1.0,
                )
                val = eff_pf * v_fail + (1.0 - eff_pf) * v_pass
            else:
                val = self._eval_responder_squad(
                    responder, s_after_me, unit.team, unit.uid, top_en,
                    plan=plan, htn_delta=htn_delta, cma_s1=cma_s1, coord_bonus=coord_b,
                    ctrl_uid=ctrl_uid, ctrl_pf=eff_pf,
                )

            if val > best_val:
                best_val = val
                best_a = a1

        if self.track_stats:
            self.minimax_turns += 1
            if best_a == top_htn_act:
                self.htn_agree_count += 1
            else:
                self.override_count += 1
            if best_a == top_cma_act:
                self.cma_agree_count += 1

        return best_a


# ============================================================================
# 2. Benchmark A (Grand Showdown v2) & Benchmark B (Lv 6 Party Stress Test)
# ============================================================================

def eval_pair(bot_a, bot_b, matches, collect_int_split=False):
    wa = 0.0
    hpa = 0.0
    g = 0
    ta = arena.make_telemetry()
    tb = arena.make_telemetry()
    # [hi_w_a, hi_n_a, lo_w_a, lo_n_a, hi_w_b, hi_n_b, lo_w_b, lo_n_b]
    sp = [0.0] * 8
    for sq0, sq1, mseed in matches:
        r1 = arena.run_battle(sq0, sq1, bot_a, bot_b, seed=mseed, track_telemetry=True)
        r2 = arena.run_battle(sq0, sq1, bot_b, bot_a, seed=mseed, track_telemetry=True)
        wa += r1["score0"] + (1.0 - r2["score0"])
        hpa += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
        g += 2
        T.merge_telemetry(ta, r1["tel0"])
        T.merge_telemetry(ta, r2["tel1"])
        T.merge_telemetry(tb, r1["tel1"])
        T.merge_telemetry(tb, r2["tel0"])
        if collect_int_split:
            hi0 = np.mean([c.int_tier for c in sq0]) >= 3.0
            hi1 = np.mean([c.int_tier for c in sq1]) >= 3.0
            # r1: a=sq0, b=sq1; r2: b=sq0, a=sq1
            for is_hi, sc_a in ((hi0, r1["score0"]), (hi1, 1.0 - r2["score0"])):
                if is_hi:
                    sp[0] += sc_a; sp[1] += 1.0
                else:
                    sp[2] += sc_a; sp[3] += 1.0
            for is_hi, sc_b in ((hi1, 1.0 - r1["score0"]), (hi0, r2["score0"])):
                if is_hi:
                    sp[4] += sc_b; sp[5] += 1.0
                else:
                    sp[6] += sc_b; sp[7] += 1.0
    return wa / g, hpa / g, ta, tb, sp


def run_lv6_party_benchmark(bot, pool: List[arena.CreatureSpec], trials: int = 12):
    """Run exact same 4-PC Level 6 Adventuring Party calibration from Exp 4 on all 264 monsters."""
    import exp4_empirical_cr as e4
    party = e4.build_benchmark_party()
    party_bot = T.SquadUtilityBot(T.W_HAND)

    results, meta = e4.evaluate_ai(pool, party, party_bot, bot, n_trials=trials)

    by_cr: Dict[int, List[Dict[str, float]]] = {4: [], 5: [], 6: [], 7: []}
    by_arch: Dict[int, List[Dict[str, float]]] = {k: [] for k in range(6)}
    per_creature = []
    for sp, row in zip(pool, results):
        item = {
            "name": sp.name,
            "cr": sp.cr,
            "dom_arch": sp.dom_arch,
            "int_tier": sp.int_tier,
            "party_hp_lost_pct": row["party_hp_lost_pct"],
            "pc_deaths_avg": row["pc_deaths_avg"],
            "tpk_rate": row["tpk_rate"],
            "lethality": row["lethality_score"],
        }
        per_creature.append(item)
        by_cr[int(round(sp.cr))].append(item)
        by_arch[sp.dom_arch].append(item)

    cr_summary = {}
    for cr in (4, 5, 6, 7):
        lst = by_cr[cr]
        cr_summary[str(cr)] = {
            "n": len(lst),
            "hp_lost": round(float(np.mean([x["party_hp_lost_pct"] for x in lst])), 4),
            "deaths": round(float(np.mean([x["pc_deaths_avg"] for x in lst])), 3),
            "tpk": round(float(np.mean([x["tpk_rate"] for x in lst])), 4),
            "lethality": round(float(np.mean([x["lethality"] for x in lst])), 4),
        }
    arch_summary = {}
    for k in range(6):
        lst = by_arch[k]
        arch_summary[str(k)] = {
            "n": len(lst),
            "tpk": round(float(np.mean([x["tpk_rate"] for x in lst])), 4),
            "lethality": round(float(np.mean([x["lethality"] for x in lst])), 4),
        }

    return {
        "elapsed_sec": meta["elapsed_sec"],
        "total_battles": meta["battles"],
        "pc_mortality": meta["pc_mortality_rates"],
        "overall_lethality": round(float(np.mean([x["lethality"] for x in per_creature])), 4),
        "overall_tpk": round(float(np.mean([x["tpk_rate"] for x in per_creature])), 4),
        "overall_hp_lost": round(float(np.mean([x["party_hp_lost_pct"] for x in per_creature])), 4),
        "overall_deaths": round(float(np.mean([x["pc_deaths_avg"] for x in per_creature])), 3),
        "by_cr": cr_summary,
        "by_arch": arch_summary,
        "per_creature": per_creature,
    }


def main():
    t_start = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    train_pool, test_pool = T.build_stratified_splits(pool, seed=2026)
    train_matches = T.sample_balanced_matches(train_pool, n_matches=36, seed=101)
    test_matches = T.sample_balanced_matches(test_pool, n_matches=44, seed=202)

    exp2_data = json.loads((REPO_ROOT / "out" / "exp2_cma_minimax.json").read_text())
    W_cma_lore = np.array(exp2_data["W_cma_lore"], dtype=float)

    # Prior champions & baselines
    cma_mm = e2.CMAMinimaxBot(W_cma_lore, name="CMA-Minimax")
    squad_htn = e3.SquadHTNBot.from_saved()
    squad_htn.name = "Squad-HTN"
    minimax = T.Minimax2PlyBot(T.W_HAND)
    cma_lore_util = T.ArchetypeUtilityBot(W_cma_lore, "CMA-Lore-Utility")
    role_me = RoleMAPElitesBot.from_saved()
    role_me.name = "Role-MAP-Elites"
    greedy = T.GreedyDPRBot()

    # 1. Train-Split Validation of synergy beta_htn (strictly on train_matches, zero test leakage!)
    print("[1/3] Validating synergy beta_htn on Train split (36 pairs vs CMA-Minimax & Squad-HTN)...")
    train_check = []
    for beta in (0.03, 0.06, 0.10):
        cand = SquadHTNMinimaxBot(W_cma_lore, mode="synergy", beta_htn=beta, alpha_cma=0.055, name=f"Syn-b{beta}")
        w1, hp1, _, _, _ = eval_pair(cand, cma_mm, train_matches)
        w2, hp2, _, _, _ = eval_pair(cand, squad_htn, train_matches)
        avg = 0.5 * (w1 + w2)
        train_check.append({"beta_htn": beta, "vs_cma_mm": round(w1, 4), "vs_squad_htn": round(w2, 4), "avg": round(avg, 4), "hp_avg": round(0.5*(hp1+hp2), 4)})
        print(f"  synergy beta={beta:.2f} -> vs CMA-Minimax {w1*100:5.1f}% ({hp1:+.1%}) | vs Squad-HTN {w2*100:5.1f}% ({hp2:+.1%}) | avg {avg*100:5.1f}%")

    best_beta = max(train_check, key=lambda x: (x["avg"], x["hp_avg"]))["beta_htn"]
    print(f"  -> Selected synergy beta_htn = {best_beta:.2f} from train split.")

    # Build the 4 new compositional models (Synergy vs Naive Firm vs Split vs Zero-Lookahead Fast)
    htn_synergy = SquadHTNMinimaxBot(W_cma_lore, mode="synergy", beta_htn=best_beta, alpha_cma=0.055, name="HTN-Minimax-Synergy", track_stats=True)
    htn_mm_firm = SquadHTNMinimaxBot(W_cma_lore, mode="firm", beta_htn=0.22, alpha_cma=0.025, name="HTN-Minimax-Firm", track_stats=True)
    htn_mm_split = SquadHTNMinimaxBot(W_cma_lore, mode="split", beta_htn=0.14, alpha_cma=0.035, name="HTN-Minimax-Split")
    htn_cma_fast = SquadHTNMinimaxBot(W_cma_lore, mode="fast", name="HTN-CMA-Fast")

    models = [
        htn_synergy, htn_mm_firm, htn_mm_split, htn_cma_fast,
        cma_mm, squad_htn, minimax, cma_lore_util, role_me, greedy
    ]
    names = [m.name for m in models]
    n_m = len(models)

    # 2. Full 10x10 Held-Out Mirrored Round-Robin (45 pairs x 88 games = 3,960 battles!)
    print(f"\n[2/3] Running Held-Out 10x10 Showdown ({n_m*(n_m-1)//2} pairs x {2*len(test_matches)} games = {n_m*(n_m-1)*len(test_matches)} unseen battles)...")
    win_mat = np.full((n_m, n_m), 0.5)
    hp_mat = np.zeros((n_m, n_m))
    tels = [arena.make_telemetry() for _ in range(n_m)]
    turn_times = [0.0] * n_m
    turn_counts = [0] * n_m
    hi_int_wins = [0.0] * n_m
    hi_int_n = [0.0] * n_m
    lo_int_wins = [0.0] * n_m
    lo_int_n = [0.0] * n_m

    class Timed:
        def __init__(self, inner, idx):
            self.inner = inner
            self.idx = idx
        def choose_action(self, u, units):
            ta = time.perf_counter()
            act = self.inner.choose_action(u, units)
            turn_times[self.idx] += (time.perf_counter() - ta) * 1000.0
            turn_counts[self.idx] += 1
            return act

    wrapped = [Timed(m, i) for i, m in enumerate(models)]

    for i in range(n_m):
        for j in range(i + 1, n_m):
            wr, hpd, ti, tj, sp = eval_pair(wrapped[i], wrapped[j], test_matches, collect_int_split=True)
            win_mat[i, j] = wr
            win_mat[j, i] = 1.0 - wr
            hp_mat[i, j] = hpd
            hp_mat[j, i] = -hpd
            T.merge_telemetry(tels[i], ti)
            T.merge_telemetry(tels[j], tj)
            hi_int_wins[i] += sp[0]; hi_int_n[i] += sp[1]
            lo_int_wins[i] += sp[2]; lo_int_n[i] += sp[3]
            hi_int_wins[j] += sp[4]; hi_int_n[j] += sp[5]
            lo_int_wins[j] += sp[6]; lo_int_n[j] += sp[7]

    nash_p, _ = T.solve_minimax_lp(win_mat)

    idx_cma_mm = names.index("CMA-Minimax")
    idx_sq_htn = names.index("Squad-HTN")
    idx_mm = names.index("Minimax-2Ply")

    stats = []
    print("\n=== HELD-OUT 10-MODEL SHOWDOWN STANDINGS (3,960 BATTLES ON 133 UNSEEN MONSTERS) ===")
    print(f"{'Model':18s} | {'Avg Win%':8s} | {'Hi-INT%':7s} | {'vs CMA-MM':9s} | {'vs Sq-HTN':9s} | {'Nash LP%':8s} | {'Lore':5s} | {'ms/t':6s}")
    print("-" * 92)
    for i, nm in enumerate(names):
        avg_wr = float(np.mean([win_mat[i, j] for j in range(n_m) if j != i]))
        avg_hp = float(np.mean([hp_mat[i, j] for j in range(n_m) if j != i]))
        hi_wr = hi_int_wins[i] / max(1.0, hi_int_n[i])
        lo_wr = lo_int_wins[i] / max(1.0, lo_int_n[i])
        lore = T.compute_lore_fidelity(tels[i])
        ms = turn_times[i] / max(1, turn_counts[i])
        st = {
            "name": nm,
            "avg_win_rate": round(avg_wr, 4),
            "avg_hp_diff": round(avg_hp, 4),
            "hi_int_win_rate": round(hi_wr, 4),
            "lo_int_win_rate": round(lo_wr, 4),
            "vs_cma_minimax": round(float(win_mat[i, idx_cma_mm]), 4),
            "vs_squad_htn": round(float(win_mat[i, idx_sq_htn]), 4),
            "vs_minimax": round(float(win_mat[i, idx_mm]), 4),
            "nash_prob": round(float(nash_p[i]), 4),
            "lore": lore,
            "ms_per_turn": round(ms, 4),
        }
        stats.append(st)

    for st in sorted(stats, key=lambda x: -x["avg_win_rate"]):
        print(
            f"{st['name']:18s} | {st['avg_win_rate']*100:7.1f}% | {st['hi_int_win_rate']*100:6.1f}% | "
            f"{st['vs_cma_minimax']*100:8.1f}% | {st['vs_squad_htn']*100:8.1f}% | {st['nash_prob']*100:7.1f}% | "
            f"{st['lore']['total']:5.1f} | {st['ms_per_turn']:5.3f}"
        )

    print("\n=== HTN vs MINIMAX OVERRIDE TELEMETRY ===")
    for bot_obj in (htn_synergy, htn_mm_firm):
        tot = max(1, bot_obj.minimax_turns)
        print(
            f"  {bot_obj.name:19s}: 2-ply turns={tot} | agreed with HTN #1: {bot_obj.htn_agree_count/tot:.1%} "
            f"| Minimax overrode HTN: {bot_obj.override_count/tot:.1%} | agreed with CMA #1: {bot_obj.cma_agree_count/tot:.1%}"
        )

    # Pick top new combined model for Benchmark B (Lv 6 Party Stress Test across ALL 264 CR 4-7 creatures!)
    best_new = max(
        [st for st in stats if st["name"].startswith("HTN-")],
        key=lambda x: x["avg_win_rate"],
    )["name"]
    best_new_bot = next(m for m in models if m.name == best_new)
    print(f"\n[3/3] Running Benchmark B: {best_new} vs Level 6 Adventuring Party across ALL 264 CR 4-7 creatures (3,168 battles)...")
    party_bench = run_lv6_party_benchmark(best_new_bot, pool, trials=12)

    # Compare directly against Exp 4's Greedy, Squad, and Minimax baselines!
    exp4_data = json.loads((REPO_ROOT / "out" / "exp4_empirical_cr.json").read_text())
    g_by_cr = {str(r["printed_cr"]): r for r in exp4_data["by_printed_cr"]["greedy"]}
    m_by_cr = {str(r["printed_cr"]): r for r in exp4_data["by_printed_cr"]["minimax"]}
    print(f"  Done in {party_bench['elapsed_sec']}s! Overall vs Lv 6 Party:")
    for cr in ("4", "5", "6", "7"):
        g_row = g_by_cr[cr]
        m_row = m_by_cr[cr]
        n_row = party_bench["by_cr"][cr]
        print(
            f"    CR {cr}: Greedy TPK={g_row['tpk_rate']*100:4.1f}% (leth={g_row['lethality_score']:.3f}) | "
            f"Minimax-2Ply TPK={m_row['tpk_rate']*100:4.1f}% (leth={m_row['lethality_score']:.3f}) | "
            f"{best_new} TPK={n_row['tpk']*100:4.1f}% (leth={n_row['lethality']:.3f})"
        )

    out = {
        "best_beta_from_train": best_beta,
        "train_check": train_check,
        "total_showdown_games": n_m * (n_m - 1) * len(test_matches),
        "games_per_pair": 2 * len(test_matches),
        "models": names,
        "win_matrix": [[round(float(x), 4) for x in row] for row in win_mat],
        "hp_matrix": [[round(float(x), 4) for x in row] for row in hp_mat],
        "model_stats": stats,
        "override_telemetry": {
            bot_obj.name: {
                "minimax_turns": bot_obj.minimax_turns,
                "htn_agree_rate": round(bot_obj.htn_agree_count / max(1, bot_obj.minimax_turns), 4),
                "override_rate": round(bot_obj.override_count / max(1, bot_obj.minimax_turns), 4),
                "cma_agree_rate": round(bot_obj.cma_agree_count / max(1, bot_obj.minimax_turns), 4),
            }
            for bot_obj in (htn_synergy, htn_mm_firm)
        },
        "lv6_party_champion": best_new,
        "lv6_party_benchmark": party_bench,
        "elapsed_sec": round(time.perf_counter() - t_start, 2),
    }
    (REPO_ROOT / "out" / "exp5_squad_htn_minimax.json").write_text(json.dumps(out, indent=2))
    print(f"\nFinished Experiment 5 in {out['elapsed_sec']}s -> out/exp5_squad_htn_minimax.json")


if __name__ == "__main__":
    main()
