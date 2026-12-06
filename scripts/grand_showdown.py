#!/usr/bin/env python3
"""
Grand Unified 8-Model Showdown on 133 Unseen Held-Out CR 4-7 Bestiary Creatures:
Pits all 3 new Wave-2 architectures against our Wave-1 champions & baselines:
  - Squad-HTN         (Exp 3: zero-training HTN + exact bipartite linear_sum_assignment)
  - CMA-Minimax       (Exp 2: lore-regularized CMA-ES + INT-gated 2-ply Minimax)
  - Role-MAP-Elites   (Exp 1: role-scoped 6x(3x3) MAP-Elites specialists)
  - CMA-Lore-Utility  (Exp 2: pure 1-step lore-regularized CMA-ES Utility AI)
  - Minimax-2Ply      (Wave-1 undefeated champion, 100% prior Nash LP)
  - Squad-Utility     (Wave-1 zero-lookahead shared-focus rule bot)
  - Hand-Utility      (Wave-1 pure hand-authored Convex Archetype bot)
  - Greedy-DPR        (naive VTT baseline)
"""
import json
import sys
import time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import pf1_arena as arena
import tournament as tour
from exp1_role_map_elites import RoleMAPElitesBot
from exp2_cma_minimax import CMAMinimaxBot
from exp3_squad_htn import SquadHTNBot

def main():
    t0 = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    _, test_pool = tour.build_stratified_splits(pool, seed=2026)
    test_matches = tour.sample_balanced_matches(test_pool, n_matches=36, seed=202)

    # Load Wave-2 bots directly from saved experiment artifacts (zero retraining)
    role_me = RoleMAPElitesBot.from_saved()
    role_me.name = "Role-MAP-Elites"

    cma_mm = CMAMinimaxBot.from_saved()
    cma_mm.name = "CMA-Minimax"

    cma_lore_data = json.loads(Path("out/exp2_cma_minimax.json").read_text())
    W_cma_lore = np.array(cma_lore_data["W_cma_lore"], dtype=float)
    cma_lore_util = tour.ArchetypeUtilityBot(W_cma_lore, "CMA-Lore-Utility")

    squad_htn = SquadHTNBot.from_saved()
    squad_htn.name = "Squad-HTN"

    # Wave-1 champions & baselines
    minimax = tour.Minimax2PlyBot(tour.W_HAND)
    squad_util = tour.SquadUtilityBot(tour.W_HAND)
    hand_util = tour.ArchetypeUtilityBot(tour.W_HAND, "Hand-Utility")
    greedy = tour.GreedyDPRBot()

    models = [squad_htn, cma_mm, role_me, cma_lore_util, minimax, squad_util, hand_util, greedy]
    names = [m.name for m in models]
    n_m = len(models)

    win_mat = np.full((n_m, n_m), 0.5)
    hp_mat = np.zeros((n_m, n_m))
    tels = [arena.make_telemetry() for _ in range(n_m)]
    turn_times = [0.0] * n_m
    turn_counts = [0] * n_m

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
    print(f"Running Grand Unified Showdown: {n_m} models, {n_m*(n_m-1)//2} pairs x {2*len(test_matches)} mirrored games = {n_m*(n_m-1)*len(test_matches)} held-out battles...")

    for i in range(n_m):
        for j in range(i + 1, n_m):
            wi = 0.0
            hpi = 0.0
            g = 0
            for sq0, sq1, mseed in test_matches:
                r1 = arena.run_battle(sq0, sq1, wrapped[i], wrapped[j], seed=mseed, track_telemetry=True)
                r2 = arena.run_battle(sq0, sq1, wrapped[j], wrapped[i], seed=mseed, track_telemetry=True)
                wi += r1["score0"] + (1.0 - r2["score0"])
                hpi += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
                g += 2
                tour.merge_telemetry(tels[i], r1["tel0"])
                tour.merge_telemetry(tels[i], r2["tel1"])
                tour.merge_telemetry(tels[j], r1["tel1"])
                tour.merge_telemetry(tels[j], r2["tel0"])
            wr = wi / g
            win_mat[i, j] = wr
            win_mat[j, i] = 1.0 - wr
            hp_mat[i, j] = hpi / g
            hp_mat[j, i] = -hpi / g

    nash_p, _ = tour.solve_minimax_lp(win_mat)

    stats = []
    print("\n=== GRAND UNIFIED SHOWDOWN STANDINGS (2,016 HELD-OUT BATTLES ON 133 UNSEEN MONSTERS) ===")
    print(f"{'Model':18s} | {'Avg Win%':8s} | {'vs Minimax':10s} | {'Nash LP%':8s} | {'Lore /100':9s} | {'ms/turn':7s}")
    print("-" * 78)
    mm_idx = names.index("Minimax-2Ply")
    for i, nm in enumerate(names):
        avg_wr = float(np.mean([win_mat[i, j] for j in range(n_m) if j != i]))
        avg_hp = float(np.mean([hp_mat[i, j] for j in range(n_m) if j != i]))
        vs_mm = float(win_mat[i, mm_idx])
        lore = tour.compute_lore_fidelity(tels[i])
        ms = turn_times[i] / max(1, turn_counts[i])
        st = {
            "name": nm,
            "avg_win_rate": round(avg_wr, 4),
            "avg_hp_diff": round(avg_hp, 4),
            "vs_minimax": round(vs_mm, 4),
            "nash_prob": round(float(nash_p[i]), 4),
            "lore": lore,
            "ms_per_turn": round(ms, 4),
        }
        stats.append(st)

    for st in sorted(stats, key=lambda x: -x["avg_win_rate"]):
        print(f"{st['name']:18s} | {st['avg_win_rate']*100:7.1f}% | {st['vs_minimax']*100:9.1f}% | {st['nash_prob']*100:7.1f}% | {st['lore']['total']:8.1f}  | {st['ms_per_turn']:6.3f}")

    print("\n=== KEY HEAD-TO-HEAD CLASHES AMONG TOP 4 ===")
    top4 = ["Squad-HTN", "CMA-Minimax", "Minimax-2Ply", "Role-MAP-Elites"]
    for a in range(len(top4)):
        for b in range(a + 1, len(top4)):
            ia, ib = names.index(top4[a]), names.index(top4[b])
            print(f"  {top4[a]:16s} vs {top4[b]:16s}: {win_mat[ia, ib]*100:5.1f}%  (HP diff {hp_mat[ia, ib]:+.1%})")

    out = {
        "total_games": n_m * (n_m - 1) * len(test_matches),
        "games_per_pair": 2 * len(test_matches),
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "models": names,
        "win_matrix": [[round(float(x), 4) for x in row] for row in win_mat],
        "hp_matrix": [[round(float(x), 4) for x in row] for row in hp_mat],
        "model_stats": stats,
    }
    Path("out/grand_showdown.json").write_text(json.dumps(out, indent=2))
    print(f"\nDone in {out['elapsed_sec']}s -> out/grand_showdown.json")

if __name__ == "__main__":
    main()
