#!/usr/bin/env python3
"""
Experiment 4: Empirical CR Calibration Against a Benchmark Level 6 Adventuring Party.

Evaluates all 264 land/flying CR 4-7 Pathfinder 1e Bestiary 1-4 creatures (in standardized
pairs: 2 copies vs a 4-character Level 6 core adventuring party) under three monster AIs:
  1. Greedy-DPR     (naive highest-immediate-damage VTT baseline)
  2. Squad-Utility  (archetype-blended Utility AI with INT-gated squad focus fire)
  3. Minimax-2Ply   (adversarial 2-ply lookahead ceiling, no INT handicap)

Computes per-creature empirical lethality, calibrated Empirical CR & CR discrepancy,
correlations with Appendix 1 stat-residual indices (out/analysis_summary.json),
top TPK traps and pushovers, and Tactical AI lethality multipliers by creature and archetype.
"""
import collections
import json
import math
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).parent))
import pf1_arena as arena
import tournament as tm

N_TRIALS = 12
MAX_ROUNDS = 15
BASE_SEED = 4000

ARCH_NAMES = {
    0: "Control/SLA Specialist",
    1: "Reach/Grapple Bruiser",
    2: "Apex Flying Boss",
    3: "Ranged Skirmisher",
    4: "Agile Low-HP Ambusher",
    5: "Mindless Tank/Hazard",
}

INT_TIER_NAMES = {
    0: "Mindless (INT -)",
    1: "Animal (INT 1-2)",
    2: "Instinctive (INT 3-7)",
    3: "Tactical (INT 8-13)",
    4: "Genius (INT 14+)",
}


def build_benchmark_party() -> List[arena.CreatureSpec]:
    """Build standardized 4-character Level 6 Pathfinder 1e Adventuring Party (20-pt buy / core WBL)."""
    fighter = arena.CreatureSpec(
        name="Fighter 6",
        cr=6.0,
        ctype="humanoid",
        size="Medium",
        hp=62,
        ac=22,
        touch_ac=12,
        fort=8,
        ref=4,
        will=4,
        init_mod=2,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(arena.AttackEntry(12, 14.5), arena.AttackEntry(7, 14.5)),
        melee_single=arena.AttackEntry(12, 14.5),
        ranged_full=(arena.AttackEntry(8, 7.5),),
        ranged_single=arena.AttackEntry(8, 7.5),
        ranged_range_sq=8,
        aoe_dmg=0.0,
        aoe_dc=0,
        aoe_range_sq=0,
        ctrl_dc=0,
        ctrl_save="will",
        ctrl_range_sq=0,
        ctrl_uses=0,
        has_pounce=False,
        has_grab=False,
        has_sneak=False,
        is_incorporeal=False,
        fast_heal=0,
        dr=0,
        int_val=10,
        wis_val=12,
        int_tier=3,
        is_mindless=False,
        dom_arch=1,
        arch_w=(0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
        tags=frozenset(),
    )

    rogue = arena.CreatureSpec(
        name="Rogue 6",
        cr=6.0,
        ctype="humanoid",
        size="Medium",
        hp=45,
        ac=19,
        touch_ac=15,
        fort=4,
        ref=9,
        will=3,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(arena.AttackEntry(10, 7.5), arena.AttackEntry(10, 7.5)),
        melee_single=arena.AttackEntry(10, 7.5),
        ranged_full=(arena.AttackEntry(9, 5.5),),
        ranged_single=arena.AttackEntry(9, 5.5),
        ranged_range_sq=8,
        aoe_dmg=0.0,
        aoe_dc=0,
        aoe_range_sq=0,
        ctrl_dc=0,
        ctrl_save="will",
        ctrl_range_sq=0,
        ctrl_uses=0,
        has_pounce=False,
        has_grab=False,
        has_sneak=True,
        is_incorporeal=False,
        fast_heal=0,
        dr=0,
        int_val=12,
        wis_val=10,
        int_tier=3,
        is_mindless=False,
        dom_arch=4,
        arch_w=(0.0, 0.0, 0.0, 0.0, 1.0, 0.0),
        tags=frozenset({"sneak_stealth"}),
    )

    cleric = arena.CreatureSpec(
        name="Cleric 6",
        cr=6.0,
        ctype="humanoid",
        size="Medium",
        hp=51,
        ac=20,
        touch_ac=11,
        fort=7,
        ref=3,
        will=9,
        init_mod=1,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(arena.AttackEntry(8, 8.5),),
        melee_single=arena.AttackEntry(8, 8.5),
        ranged_full=(),
        ranged_single=None,
        ranged_range_sq=0,
        aoe_dmg=14.0,
        aoe_dc=16,
        aoe_range_sq=6,
        ctrl_dc=17,
        ctrl_save="will",
        ctrl_range_sq=7,
        ctrl_uses=3,
        has_pounce=False,
        has_grab=False,
        has_sneak=False,
        is_incorporeal=False,
        fast_heal=0,
        dr=0,
        int_val=12,
        wis_val=18,
        int_tier=3,
        is_mindless=False,
        dom_arch=0,
        arch_w=(1.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        tags=frozenset({"spellcasting"}),
    )

    wizard = arena.CreatureSpec(
        name="Wizard 6",
        cr=6.0,
        ctype="humanoid",
        size="Medium",
        hp=36,
        ac=15,
        touch_ac=13,
        fort=4,
        ref=5,
        will=7,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(),
        melee_single=None,
        ranged_full=(arena.AttackEntry(6, 14.0, is_touch=True),),
        ranged_single=arena.AttackEntry(6, 14.0, is_touch=True),
        ranged_range_sq=8,
        aoe_dmg=21.0,
        aoe_dc=18,
        aoe_range_sq=8,
        ctrl_dc=18,
        ctrl_save="will",
        ctrl_range_sq=8,
        ctrl_uses=3,
        has_pounce=False,
        has_grab=False,
        has_sneak=False,
        is_incorporeal=False,
        fast_heal=0,
        dr=0,
        int_val=18,
        wis_val=12,
        int_tier=4,
        is_mindless=False,
        dom_arch=0,
        arch_w=(0.5, 0.0, 0.0, 0.5, 0.0, 0.0),
        tags=frozenset({"spellcasting"}),
    )

    return [fighter, rogue, cleric, wizard]


# Non-pillar starting coordinates on the 10x10 arena (pillars at (3,3),(3,6),(6,3),(6,6)):
# Frontline Fighter (2,4), Flank Rogue (2,7), Support Cleric (1,4), Backline Wizard (0,5)
PARTY_STARTS = [(2, 4), (2, 7), (1, 4), (0, 5)]
MONSTER_STARTS = [(8, 3), (8, 6)]


def run_party_encounter(
    party_specs: List[arena.CreatureSpec],
    monster_specs: List[arena.CreatureSpec],
    party_bot: Any,
    monster_bot: Any,
    seed: int,
    max_rounds: int = MAX_ROUNDS,
) -> Dict[str, Any]:
    """Run one 4-PC vs 2-monster tactical battle using pf1_arena mechanics."""
    rng = random.Random(seed)
    units: List[arena.UnitState] = []
    uid = 0
    for i, sp in enumerate(party_specs):
        x, y = PARTY_STARTS[i]
        units.append(arena.UnitState(uid=uid, team=0, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1
    for i, sp in enumerate(monster_specs):
        x, y = MONSTER_STARTS[i % len(MONSTER_STARTS)]
        units.append(arena.UnitState(uid=uid, team=1, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1

    init_order = sorted(
        units,
        key=lambda u: (rng.randint(1, 20) + u.spec.init_mod, u.spec.init_mod, -u.uid),
        reverse=True,
    )
    order_uids = [u.uid for u in init_order]
    monster_actions: Dict[str, int] = collections.Counter()

    rnd = 0
    for rnd in range(max_rounds):
        for u in units:
            u.aoo_left = 1
        for uid_turn in order_uids:
            u = units[uid_turn]
            if not u.alive:
                continue
            if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
                break
            pol = party_bot if u.team == 0 else monster_bot
            act = pol.choose_action(u, units)
            if u.team == 1:
                monster_actions[act.kind] += 1
            arena.apply_action(rng, u, act, units)
        if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
            break

    party_units = [u for u in units if u.team == 0]
    monster_units = [u for u in units if u.team == 1]

    party_max_hp = sum(u.spec.hp for u in party_units)
    party_rem_hp = sum(u.hp for u in party_units)
    hp_lost_pct = 1.0 - (party_rem_hp / float(party_max_hp))
    pc_died_flags = [0 if u.alive else 1 for u in party_units]
    pc_deaths = sum(pc_died_flags)
    tpk = 1.0 if pc_deaths == len(party_units) else 0.0
    monsters_killed = sum(1 for u in monster_units if not u.alive)

    return {
        "party_hp_lost_pct": hp_lost_pct,
        "pc_deaths": pc_deaths,
        "tpk": tpk,
        "monsters_killed": monsters_killed,
        "rounds": rnd + 1,
        "pc_died_flags": pc_died_flags,
        "monster_actions": monster_actions,
    }


def evaluate_ai(
    pool: List[arena.CreatureSpec],
    party: List[arena.CreatureSpec],
    party_bot: Any,
    monster_bot: Any,
    n_trials: int = N_TRIALS,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Evaluate all creatures in pool (2 copies each) against the benchmark party under monster_bot."""
    t0 = time.perf_counter()
    results = []
    total_actions: Dict[str, int] = collections.Counter()
    pc_death_totals = np.zeros(len(party), dtype=float)
    total_battles = len(pool) * n_trials

    for ci, sp in enumerate(pool):
        hp_lost_list = []
        pc_deaths_list = []
        tpk_list = []
        mk_list = []
        rnd_list = []
        for tr in range(n_trials):
            seed = BASE_SEED + ci * 100 + tr
            res = run_party_encounter(party, [sp, sp], party_bot, monster_bot, seed=seed)
            hp_lost_list.append(res["party_hp_lost_pct"])
            pc_deaths_list.append(res["pc_deaths"])
            tpk_list.append(res["tpk"])
            mk_list.append(res["monsters_killed"])
            rnd_list.append(res["rounds"])
            pc_death_totals += np.array(res["pc_died_flags"], dtype=float)
            total_actions.update(res["monster_actions"])

        hp_lost_avg = float(np.mean(hp_lost_list))
        pc_deaths_avg = float(np.mean(pc_deaths_list))
        tpk_rate = float(np.mean(tpk_list))
        lethality = 0.50 * hp_lost_avg + 0.35 * (pc_deaths_avg / 4.0) + 0.15 * tpk_rate
        lethality_std = float(
            np.std(
                [
                    0.50 * h + 0.35 * (d / 4.0) + 0.15 * t
                    for h, d, t in zip(hp_lost_list, pc_deaths_list, tpk_list)
                ],
                ddof=1,
            )
        )
        results.append(
            {
                "name": sp.name,
                "party_hp_lost_pct": round(hp_lost_avg, 4),
                "pc_deaths_avg": round(pc_deaths_avg, 4),
                "tpk_rate": round(tpk_rate, 4),
                "lethality_score": round(lethality, 4),
                "lethality_se": round(lethality_std / math.sqrt(n_trials), 4),
                "monsters_killed_avg": round(float(np.mean(mk_list)), 4),
                "avg_rounds": round(float(np.mean(rnd_list)), 2),
            }
        )

    dt = time.perf_counter() - t0
    act_total = max(1, sum(total_actions.values()))
    meta = {
        "battles": total_battles,
        "elapsed_sec": round(dt, 2),
        "battles_per_sec": round(total_battles / dt, 1),
        "pc_mortality_rates": {
            party[i].name: round(float(pc_death_totals[i] / total_battles), 4)
            for i in range(len(party))
        },
        "action_mix": {
            k: round(v / act_total, 4) for k, v in total_actions.most_common()
        },
    }
    return results, meta


def fit_cr_calibration(crs: np.ndarray, lethalities: np.ndarray) -> Dict[str, Any]:
    """
    Fit both:
      1. Direct OLS regression: printed_CR = a + b * lethality_score
         -> empirical_cr_ols = a + b * lethality_score
      2. Unbiased inverse calibration: lethality_score = alpha + beta * printed_CR
         -> empirical_cr_cal = (lethality_score - alpha) / beta
         (ensures E[empirical_cr_cal | printed_CR = c] = c without CR-edge attenuation bias)
    """
    lr_direct = stats.linregress(lethalities, crs)
    lr_inv = stats.linregress(crs, lethalities)
    rho_sp, p_sp = stats.spearmanr(crs, lethalities)

    emp_ols = lr_direct.intercept + lr_direct.slope * lethalities
    emp_cal = (lethalities - lr_inv.intercept) / lr_inv.slope

    return {
        "direct_ols": {
            "intercept": round(float(lr_direct.intercept), 4),
            "slope": round(float(lr_direct.slope), 4),
            "r": round(float(lr_direct.rvalue), 4),
            "r2": round(float(lr_direct.rvalue ** 2), 4),
            "p_value": float(lr_direct.pvalue),
            "rmse": round(float(np.sqrt(np.mean((emp_ols - crs) ** 2))), 4),
        },
        "inverse_calibration": {
            "leth_intercept": round(float(lr_inv.intercept), 4),
            "leth_slope_per_cr": round(float(lr_inv.slope), 4),
            "cr_intercept": round(float(-lr_inv.intercept / lr_inv.slope), 4),
            "cr_slope": round(float(1.0 / lr_inv.slope), 4),
            "r": round(float(lr_inv.rvalue), 4),
            "r2": round(float(lr_inv.rvalue ** 2), 4),
            "p_value": float(lr_inv.pvalue),
            "spearman_rho": round(float(rho_sp), 4),
            "spearman_p": float(p_sp),
            "rmse": round(float(np.sqrt(np.mean((emp_cal - crs) ** 2))), 4),
        },
        "emp_ols": emp_ols,
        "emp_cal": emp_cal,
    }


def compute_correlations(
    discrepancy: np.ndarray,
    stat_dict: Dict[str, np.ndarray],
) -> Dict[str, Dict[str, float]]:
    out = {}
    for k, arr in stat_dict.items():
        mask = np.isfinite(arr) & np.isfinite(discrepancy)
        if mask.sum() < 5:
            continue
        r, p = stats.pearsonr(discrepancy[mask], arr[mask])
        rho, sp = stats.spearmanr(discrepancy[mask], arr[mask])
        out[k] = {
            "n": int(mask.sum()),
            "pearson_r": round(float(r), 4),
            "pearson_p": float(p),
            "spearman_rho": round(float(rho), 4),
            "spearman_p": float(sp),
        }
    return out


def main():
    t_start = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    summary_raw = json.loads(Path("out/analysis_summary.json").read_text())
    sum_by_name = {c["name"]: c for c in summary_raw["creatures"]}

    party = build_benchmark_party()
    party_bot = tm.SquadUtilityBot(tm.W_HAND)

    ai_configs = [
        ("greedy", "Greedy-DPR", tm.GreedyDPRBot()),
        ("squad", "Squad-Utility", tm.SquadUtilityBot(tm.W_HAND)),
        ("minimax", "Minimax-2Ply", tm.Minimax2PlyBot(tm.W_HAND)),
    ]

    print(
        f"Experiment 4: Calibrating {len(pool)} CR 4-7 Bestiary creatures "
        f"(2 copies vs 4-PC Level 6 party, {N_TRIALS} paired trials x {len(ai_configs)} AIs = "
        f"{len(pool) * N_TRIALS * len(ai_configs)} battles)"
    )

    ai_results: Dict[str, List[Dict[str, Any]]] = {}
    ai_meta: Dict[str, Dict[str, Any]] = {}
    for key, label, bot in ai_configs:
        res_list, meta = evaluate_ai(pool, party, party_bot, bot, n_trials=N_TRIALS)
        ai_results[key] = res_list
        ai_meta[key] = meta
        print(
            f"  [{label:14s}] {meta['battles']} battles in {meta['elapsed_sec']:.2f}s "
            f"({meta['battles_per_sec']:.0f} b/s) | PC mortality: {meta['pc_mortality_rates']}"
        )

    crs = np.array([sp.cr for sp in pool], dtype=float)
    stat_fields = ["total_stat_idx", "off_idx", "def_idx", "hp_ratio", "d_ac", "d_atk", "dpr_log_ratio", "d_will"]
    stat_arrays = {
        f: np.array([sum_by_name[sp.name].get(f, np.nan) for sp in pool], dtype=float)
        for f in stat_fields
    }

    calibrations: Dict[str, Dict[str, Any]] = {}
    correlations_cal: Dict[str, Dict[str, Any]] = {}
    correlations_ols: Dict[str, Dict[str, Any]] = {}
    by_cr_summary: Dict[str, List[Dict[str, Any]]] = {}

    for key, label, _ in ai_configs:
        leths = np.array([r["lethality_score"] for r in ai_results[key]], dtype=float)
        cal = fit_cr_calibration(crs, leths)
        calibrations[key] = {
            "direct_ols": cal["direct_ols"],
            "inverse_calibration": cal["inverse_calibration"],
        }
        disc_cal = cal["emp_cal"] - crs
        disc_ols = cal["emp_ols"] - crs
        correlations_cal[key] = compute_correlations(disc_cal, stat_arrays)
        correlations_ols[key] = compute_correlations(disc_ols, stat_arrays)

        for i, r in enumerate(ai_results[key]):
            r["empirical_cr"] = round(float(cal["emp_cal"][i]), 3)
            r["cr_discrepancy"] = round(float(disc_cal[i]), 3)
            r["empirical_cr_ols"] = round(float(cal["emp_ols"][i]), 3)
            r["cr_discrepancy_ols"] = round(float(disc_ols[i]), 3)

        cr_rows = []
        for cr_val in [4.0, 5.0, 6.0, 7.0]:
            idxs = [i for i, sp in enumerate(pool) if sp.cr == cr_val]
            sub = [ai_results[key][i] for i in idxs]
            cr_rows.append(
                {
                    "printed_cr": int(cr_val),
                    "encounter_cr": int(cr_val) + 2,
                    "n": len(sub),
                    "party_hp_lost_pct": round(float(np.mean([x["party_hp_lost_pct"] for x in sub])), 4),
                    "pc_deaths_avg": round(float(np.mean([x["pc_deaths_avg"] for x in sub])), 4),
                    "tpk_rate": round(float(np.mean([x["tpk_rate"] for x in sub])), 4),
                    "lethality_score": round(float(np.mean([x["lethality_score"] for x in sub])), 4),
                    "lethality_sd": round(float(np.std([x["lethality_score"] for x in sub], ddof=1)), 4),
                    "avg_empirical_cr": round(float(np.mean([x["empirical_cr"] for x in sub])), 3),
                    "avg_empirical_cr_ols": round(float(np.mean([x["empirical_cr_ols"] for x in sub])), 3),
                    "avg_rounds": round(float(np.mean([x["avg_rounds"] for x in sub])), 2),
                }
            )
        by_cr_summary[key] = cr_rows

    # Build unified per-creature table
    creatures_out = []
    for i, sp in enumerate(pool):
        s_info = sum_by_name[sp.name]
        g = ai_results["greedy"][i]
        sq = ai_results["squad"][i]
        mm = ai_results["minimax"][i]
        squad_delta = round(sq["lethality_score"] - g["lethality_score"], 4)
        minimax_delta = round(mm["lethality_score"] - g["lethality_score"], 4)
        best_tact_leth = max(sq["lethality_score"], mm["lethality_score"])
        best_tact_delta = round(best_tact_leth - g["lethality_score"], 4)
        creatures_out.append(
            {
                "name": sp.name,
                "source": s_info.get("source"),
                "printed_cr": sp.cr,
                "type": sp.ctype,
                "size": sp.size,
                "dom_arch": sp.dom_arch,
                "arch_name": ARCH_NAMES[sp.dom_arch],
                "int": sp.int_val,
                "int_tier": sp.int_tier,
                "hp": sp.hp,
                "ac": sp.ac,
                "fly_sq": sp.fly_sq,
                "tags": sorted(sp.tags),
                "total_stat_idx": s_info.get("total_stat_idx"),
                "off_idx": s_info.get("off_idx"),
                "def_idx": s_info.get("def_idx"),
                "hp_ratio": s_info.get("hp_ratio"),
                "d_ac": s_info.get("d_ac"),
                "d_atk": s_info.get("d_atk"),
                "dpr_log_ratio": s_info.get("dpr_log_ratio"),
                "d_will": s_info.get("d_will"),
                "greedy": g,
                "squad": sq,
                "minimax": mm,
                "tactical_delta_squad": squad_delta,
                "tactical_delta_minimax": minimax_delta,
                "tactical_delta_best": best_tact_delta,
                "tpk_delta_squad": round(sq["tpk_rate"] - g["tpk_rate"], 4),
                "tpk_delta_minimax": round(mm["tpk_rate"] - g["tpk_rate"], 4),
            }
        )

    # Archetype summary (including Tactical AI Multiplier)
    by_archetype = []
    for a in range(6):
        sub = [c for c in creatures_out if c["dom_arch"] == a]
        g_l = [c["greedy"]["lethality_score"] for c in sub]
        sq_l = [c["squad"]["lethality_score"] for c in sub]
        mm_l = [c["minimax"]["lethality_score"] for c in sub]
        g_t = [c["greedy"]["tpk_rate"] for c in sub]
        sq_t = [c["squad"]["tpk_rate"] for c in sub]
        mm_t = [c["minimax"]["tpk_rate"] for c in sub]
        by_archetype.append(
            {
                "dom_arch": a,
                "arch_name": ARCH_NAMES[a],
                "n": len(sub),
                "mean_printed_cr": round(float(np.mean([c["printed_cr"] for c in sub])), 2),
                "greedy_lethality": round(float(np.mean(g_l)), 4),
                "squad_lethality": round(float(np.mean(sq_l)), 4),
                "minimax_lethality": round(float(np.mean(mm_l)), 4),
                "mean_squad_delta": round(float(np.mean(sq_l) - np.mean(g_l)), 4),
                "mean_minimax_delta": round(float(np.mean(mm_l) - np.mean(g_l)), 4),
                "mean_best_tact_delta": round(float(np.mean([c["tactical_delta_best"] for c in sub])), 4),
                "greedy_tpk": round(float(np.mean(g_t)), 4),
                "squad_tpk": round(float(np.mean(sq_t)), 4),
                "minimax_tpk": round(float(np.mean(mm_t)), 4),
                "mean_cr_disc_greedy": round(float(np.mean([c["greedy"]["cr_discrepancy"] for c in sub])), 3),
                "mean_cr_disc_squad": round(float(np.mean([c["squad"]["cr_discrepancy"] for c in sub])), 3),
                "mean_cr_disc_minimax": round(float(np.mean([c["minimax"]["cr_discrepancy"] for c in sub])), 3),
                "mean_total_stat_idx": round(float(np.mean([c["total_stat_idx"] for c in sub])), 3),
            }
        )

    # INT-tier summary
    by_int_tier = []
    for t in range(5):
        sub = [c for c in creatures_out if c["int_tier"] == t]
        if not sub:
            continue
        by_int_tier.append(
            {
                "int_tier": t,
                "label": INT_TIER_NAMES[t],
                "n": len(sub),
                "mean_printed_cr": round(float(np.mean([c["printed_cr"] for c in sub])), 2),
                "greedy_lethality": round(float(np.mean([c["greedy"]["lethality_score"] for c in sub])), 4),
                "squad_lethality": round(float(np.mean([c["squad"]["lethality_score"] for c in sub])), 4),
                "minimax_lethality": round(float(np.mean([c["minimax"]["lethality_score"] for c in sub])), 4),
                "mean_squad_delta": round(float(np.mean([c["tactical_delta_squad"] for c in sub])), 4),
                "mean_minimax_delta": round(float(np.mean([c["tactical_delta_minimax"] for c in sub])), 4),
                "greedy_tpk": round(float(np.mean([c["greedy"]["tpk_rate"] for c in sub])), 4),
                "squad_tpk": round(float(np.mean([c["squad"]["tpk_rate"] for c in sub])), 4),
                "minimax_tpk": round(float(np.mean([c["minimax"]["tpk_rate"] for c in sub])), 4),
            }
        )

    # Creature type summary (for types with >= 5 creatures in CR 4-7)
    by_type_map: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for c in creatures_out:
        by_type_map[c["type"]].append(c)
    by_type = []
    for ctype, sub in sorted(by_type_map.items(), key=lambda kv: -np.mean([x["minimax"]["cr_discrepancy"] for x in kv[1]])):
        if len(sub) < 5:
            continue
        by_type.append(
            {
                "type": ctype,
                "n": len(sub),
                "mean_printed_cr": round(float(np.mean([c["printed_cr"] for c in sub])), 2),
                "mean_total_stat_idx": round(float(np.mean([c["total_stat_idx"] for c in sub])), 3),
                "mean_cr_disc_greedy": round(float(np.mean([c["greedy"]["cr_discrepancy"] for c in sub])), 3),
                "mean_cr_disc_squad": round(float(np.mean([c["squad"]["cr_discrepancy"] for c in sub])), 3),
                "mean_cr_disc_minimax": round(float(np.mean([c["minimax"]["cr_discrepancy"] for c in sub])), 3),
                "minimax_tpk": round(float(np.mean([c["minimax"]["tpk_rate"] for c in sub])), 4),
            }
        )

    def slim_outlier(c: Dict[str, Any], ai_key: str) -> Dict[str, Any]:
        m = c[ai_key]
        return {
            "name": c["name"],
            "printed_cr": c["printed_cr"],
            "type": c["type"],
            "arch_name": c["arch_name"],
            "dom_arch": c["dom_arch"],
            "int": c["int"],
            "total_stat_idx": c["total_stat_idx"],
            "lethality_score": m["lethality_score"],
            "party_hp_lost_pct": m["party_hp_lost_pct"],
            "pc_deaths_avg": m["pc_deaths_avg"],
            "tpk_rate": m["tpk_rate"],
            "empirical_cr": m["empirical_cr"],
            "cr_discrepancy": m["cr_discrepancy"],
            "empirical_cr_ols": m["empirical_cr_ols"],
            "cr_discrepancy_ols": m["cr_discrepancy_ols"],
            "tags": c["tags"],
        }

    def slim_tactical(c: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": c["name"],
            "printed_cr": c["printed_cr"],
            "type": c["type"],
            "arch_name": c["arch_name"],
            "dom_arch": c["dom_arch"],
            "int": c["int"],
            "fly_sq": c["fly_sq"],
            "greedy_lethality": c["greedy"]["lethality_score"],
            "squad_lethality": c["squad"]["lethality_score"],
            "minimax_lethality": c["minimax"]["lethality_score"],
            "greedy_tpk": c["greedy"]["tpk_rate"],
            "squad_tpk": c["squad"]["tpk_rate"],
            "minimax_tpk": c["minimax"]["tpk_rate"],
            "tactical_delta_squad": c["tactical_delta_squad"],
            "tactical_delta_minimax": c["tactical_delta_minimax"],
            "tactical_delta_best": c["tactical_delta_best"],
            "tags": c["tags"],
        }

    top_over = {}
    top_under = {}
    for key, _, _ in ai_configs:
        ranked = sorted(creatures_out, key=lambda c: c[key]["cr_discrepancy"], reverse=True)
        top_over[key] = [slim_outlier(c, key) for c in ranked[:15]]
        top_under[key] = [slim_outlier(c, key) for c in ranked[-15:][::-1]]

    # Also compute consensus (mean across greedy/squad/minimax) overperformers & underperformers
    ranked_consensus = sorted(
        creatures_out,
        key=lambda c: (c["greedy"]["cr_discrepancy"] + c["squad"]["cr_discrepancy"] + c["minimax"]["cr_discrepancy"]) / 3.0,
        reverse=True,
    )

    top_tactical_squad = [
        slim_tactical(c)
        for c in sorted(creatures_out, key=lambda c: c["tactical_delta_squad"], reverse=True)[:15]
    ]
    bottom_tactical_squad = [
        slim_tactical(c)
        for c in sorted(creatures_out, key=lambda c: c["tactical_delta_squad"])[:10]
    ]
    top_tactical_minimax = [
        slim_tactical(c)
        for c in sorted(creatures_out, key=lambda c: c["tactical_delta_minimax"], reverse=True)[:15]
    ]
    bottom_tactical_minimax = [
        slim_tactical(c)
        for c in sorted(creatures_out, key=lambda c: c["tactical_delta_minimax"])[:10]
    ]

    # Check tag-level tactical gain (e.g., fly, ranged_capable, sneak_stealth, breath_or_aoe, etc.)
    tag_stats = []
    all_tags = sorted({t for c in creatures_out for t in c["tags"]})
    for tag in all_tags:
        sub = [c for c in creatures_out if tag in c["tags"]]
        if len(sub) < 8:
            continue
        tag_stats.append(
            {
                "tag": tag,
                "n": len(sub),
                "mean_cr_disc_minimax": round(float(np.mean([c["minimax"]["cr_discrepancy"] for c in sub])), 3),
                "mean_cr_disc_squad": round(float(np.mean([c["squad"]["cr_discrepancy"] for c in sub])), 3),
                "mean_cr_disc_greedy": round(float(np.mean([c["greedy"]["cr_discrepancy"] for c in sub])), 3),
                "mean_squad_delta": round(float(np.mean([c["tactical_delta_squad"] for c in sub])), 4),
                "mean_minimax_delta": round(float(np.mean([c["tactical_delta_minimax"] for c in sub])), 4),
            }
        )
    tag_stats.sort(key=lambda x: -x["mean_cr_disc_minimax"])

    elapsed = round(time.perf_counter() - t_start, 2)

    out_payload = {
        "experiment": "Experiment 4: Empirical CR Calibration Against Benchmark Level 6 Party",
        "setup": {
            "pool_size": len(pool),
            "cr_range": [4, 7],
            "monsters_per_encounter": 2,
            "trials_per_creature_per_ai": N_TRIALS,
            "max_rounds": MAX_ROUNDS,
            "total_battles": len(pool) * N_TRIALS * len(ai_configs),
            "party_bot": "SquadUtilityBot(W_HAND)",
            "party_starts": PARTY_STARTS,
            "monster_starts": MONSTER_STARTS,
            "party_total_hp": sum(p.hp for p in party),
            "party_specs": [
                {
                    "name": p.name,
                    "hp": p.hp,
                    "ac": p.ac,
                    "touch_ac": p.touch_ac,
                    "fort": p.fort,
                    "ref": p.ref,
                    "will": p.will,
                    "init_mod": p.init_mod,
                    "dom_arch": p.dom_arch,
                    "int": p.int_val,
                }
                for p in party
            ],
            "lethality_formula": "0.50 * party_hp_lost_pct + 0.35 * (pc_deaths_avg / 4.0) + 0.15 * tpk_rate",
        },
        "ai_runtime_meta": ai_meta,
        "by_printed_cr": by_cr_summary,
        "cr_calibrations": calibrations,
        "correlations_inverse_calibrated": correlations_cal,
        "correlations_direct_ols": correlations_ols,
        "by_archetype": by_archetype,
        "by_int_tier": by_int_tier,
        "by_type": by_type,
        "by_tag": tag_stats,
        "top_overperformers": top_over,
        "top_underperformers": top_under,
        "consensus_top_overperformers": [
            {
                "name": c["name"],
                "printed_cr": c["printed_cr"],
                "type": c["type"],
                "arch_name": c["arch_name"],
                "total_stat_idx": c["total_stat_idx"],
                "mean_cr_discrepancy": round(
                    (c["greedy"]["cr_discrepancy"] + c["squad"]["cr_discrepancy"] + c["minimax"]["cr_discrepancy"]) / 3.0,
                    3,
                ),
                "greedy_disc": c["greedy"]["cr_discrepancy"],
                "squad_disc": c["squad"]["cr_discrepancy"],
                "minimax_disc": c["minimax"]["cr_discrepancy"],
                "minimax_tpk": c["minimax"]["tpk_rate"],
            }
            for c in ranked_consensus[:15]
        ],
        "consensus_top_underperformers": [
            {
                "name": c["name"],
                "printed_cr": c["printed_cr"],
                "type": c["type"],
                "arch_name": c["arch_name"],
                "total_stat_idx": c["total_stat_idx"],
                "mean_cr_discrepancy": round(
                    (c["greedy"]["cr_discrepancy"] + c["squad"]["cr_discrepancy"] + c["minimax"]["cr_discrepancy"]) / 3.0,
                    3,
                ),
                "greedy_disc": c["greedy"]["cr_discrepancy"],
                "squad_disc": c["squad"]["cr_discrepancy"],
                "minimax_disc": c["minimax"]["cr_discrepancy"],
                "minimax_tpk": c["minimax"]["tpk_rate"],
            }
            for c in ranked_consensus[-15:][::-1]
        ],
        "top_tactical_gainers_squad": top_tactical_squad,
        "top_tactical_droppers_squad": bottom_tactical_squad,
        "top_tactical_gainers_minimax": top_tactical_minimax,
        "top_tactical_droppers_minimax": bottom_tactical_minimax,
        "creatures": creatures_out,
        "elapsed_sec": elapsed,
    }

    Path("out/exp4_empirical_cr.json").write_text(json.dumps(out_payload, indent=2))

    # Print concise, structured console report
    print(f"\n=== OVERALL LETHALITY BY PRINTED CR (2x MONSTER vs 4-PC LV 6 PARTY) ===")
    for key, label, _ in ai_configs:
        cal = calibrations[key]["inverse_calibration"]
        ols = calibrations[key]["direct_ols"]
        print(
            f"\n[{label}]  r={cal['r']:.3f} (R^2={cal['r2']:.3f}, rho={cal['spearman_rho']:.3f}, p={cal['p_value']:.2e}) | "
            f"Cal: EmpCR = {cal['cr_intercept']:+.2f} + {cal['cr_slope']:.2f}*leth (RMSE {cal['rmse']:.2f}) | "
            f"OLS: EmpCR = {ols['intercept']:+.2f} + {ols['slope']:.2f}*leth (RMSE {ols['rmse']:.2f})"
        )
        for row in by_cr_summary[key]:
            print(
                f"  CR {row['printed_cr']} (Enc CR {row['encounter_cr']}, n={row['n']:2d}): "
                f"HP_lost={row['party_hp_lost_pct']*100:5.1f}%  PC_deaths={row['pc_deaths_avg']:.2f}/4  "
                f"TPK={row['tpk_rate']*100:5.1f}%  Lethality={row['lethality_score']:.3f} (sd={row['lethality_sd']:.3f})  "
                f"AvgEmpCR={row['avg_empirical_cr']:.2f} (OLS {row['avg_empirical_cr_ols']:.2f})"
            )

    print("\n=== CORRELATION WITH APPENDIX 1 STAT RESIDUALS (CR DISCREPANCY vs STAT INDICES) ===")
    for key, label, _ in ai_configs:
        cc = correlations_cal[key]
        co = correlations_ols[key]
        print(
            f"  [{label:13s}] Calibrated Disc vs total_stat_idx: r={cc['total_stat_idx']['pearson_r']:+.3f} "
            f"(p={cc['total_stat_idx']['pearson_p']:.2e}, rho={cc['total_stat_idx']['spearman_rho']:+.3f}) | "
            f"off_idx: r={cc['off_idx']['pearson_r']:+.3f} | def_idx: r={cc['def_idx']['pearson_r']:+.3f} | "
            f"OLS Disc vs total_stat_idx: r={co['total_stat_idx']['pearson_r']:+.3f}"
        )

    print("\n=== ARCHETYPE LETHALITY & TACTICAL AI MULTIPLIER ===")
    for a in by_archetype:
        print(
            f"  A{a['dom_arch']} {a['arch_name']:22s} (n={a['n']:2d}): "
            f"G={a['greedy_lethality']:.3f}({a['greedy_tpk']*100:4.1f}%TPK) | "
            f"Sq={a['squad_lethality']:.3f}({a['squad_tpk']*100:4.1f}%, d={a['mean_squad_delta']:+.3f}) | "
            f"MM={a['minimax_lethality']:.3f}({a['minimax_tpk']*100:4.1f}%, d={a['mean_minimax_delta']:+.3f}) | "
            f"MM_CR_disc={a['mean_cr_disc_minimax']:+.2f}"
        )

    print("\n=== TOP 15 OVERPERFORMERS (TPK TRAPS / UNDER-CR'D, MINIMAX-2PLY) ===")
    for c in top_over["minimax"]:
        print(
            f"  {c['name']:26s} CR{int(c['printed_cr'])} -> EmpCR {c['empirical_cr']:5.2f} ({c['cr_discrepancy']:+.2f}) | "
            f"Leth={c['lethality_score']:.3f} TPK={c['tpk_rate']*100:5.1f}% | stat_idx={c['total_stat_idx']:+.2f} | A{c['dom_arch']}"
        )

    print("\n=== TOP 15 UNDERPERFORMERS (PUSHOVERS / OVER-CR'D, MINIMAX-2PLY) ===")
    for c in top_under["minimax"]:
        print(
            f"  {c['name']:26s} CR{int(c['printed_cr'])} -> EmpCR {c['empirical_cr']:5.2f} ({c['cr_discrepancy']:+.2f}) | "
            f"Leth={c['lethality_score']:.3f} TPK={c['tpk_rate']*100:5.1f}% | stat_idx={c['total_stat_idx']:+.2f} | A{c['dom_arch']}"
        )

    print("\n=== TOP 10 TACTICAL GAINERS (SQUAD - GREEDY) ===")
    for c in top_tactical_squad[:10]:
        print(
            f"  {c['name']:26s} CR{int(c['printed_cr'])} A{c['dom_arch']}: "
            f"G={c['greedy_lethality']:.3f}({c['greedy_tpk']*100:4.0f}%) -> "
            f"Sq={c['squad_lethality']:.3f}({c['squad_tpk']*100:4.0f}%)  d={c['tactical_delta_squad']:+.3f}"
        )

    print("\n=== TOP 10 TACTICAL GAINERS (MINIMAX - GREEDY) ===")
    for c in top_tactical_minimax[:10]:
        print(
            f"  {c['name']:26s} CR{int(c['printed_cr'])} A{c['dom_arch']}: "
            f"G={c['greedy_lethality']:.3f}({c['greedy_tpk']*100:4.0f}%) -> "
            f"MM={c['minimax_lethality']:.3f}({c['minimax_tpk']*100:4.0f}%)  d={c['tactical_delta_minimax']:+.3f}"
        )

    print(f"\nDone in {elapsed:.2f}s -> out/exp4_empirical_cr.json")


if __name__ == "__main__":
    main()
