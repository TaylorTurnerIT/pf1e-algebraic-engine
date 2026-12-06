#!/usr/bin/env python3
"""
Native v2.1 CMA-ES Weight Retraining (`W_v21`, 6x16 matrix) directly inside `engine/sim.py`.

Trains a structured 22-parameter delta (16 global v2.1 dial shifts + 6 per-archetype
aggression/survival shifts) anchored on `W_cma_lore` (6x12 padded with [1,1,1,1])
using a strict 50/50 train/test creature split over CR 4-7 Bestiary creatures.
Outputs `out/v21_cma_retrain.json` with full learning curve and held-out test ablation.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.pf1_ingest import build_lv6_party_v2, find_creature, load_bestiary_v2
from engine.sim import run_battle_v2
from engine.tactical_ai import V2TacticalController, _DEFAULT_W_CMA_LORE
from engine.types import CreatureV2

DIAL_NAMES_16 = [
    "dmg", "kill", "focus", "aoe", "ctrl", "flank",
    "standoff", "aloft", "aoo_avoid", "survive", "engage", "charge_bold",
    "heal_w", "buff_w", "terrain_w", "voi_w",
]


def load_base_v1_padded() -> np.ndarray:
    p = "out/exp2_cma_minimax.json"
    if os.path.exists(p):
        data = json.load(open(p, "r", encoding="utf-8"))
        w12 = np.array(data["W_cma_lore"], dtype=float)
    else:
        w12 = _DEFAULT_W_CMA_LORE.copy()
    return np.hstack([w12, np.ones((6, 4), dtype=float)])


def theta_to_w(theta: np.ndarray, w_base: np.ndarray) -> np.ndarray:
    """Maps 22-dim CMA vector -> 6x16 matrix preserving lore archetype structure."""
    w = w_base.copy()
    g_shift = theta[:16]
    a_agg = theta[16:22]  # per-archetype offense/defense tilt
    for a in range(6):
        w[a, :12] += g_shift[:12] * 0.65
        w[a, 12:16] = np.clip(w[a, 12:16] + g_shift[12:16] * 0.45, 0.4, 2.2)
        w[a, 0] += a_agg[a] * 0.45   # dmg
        w[a, 9] -= a_agg[a] * 0.35   # survive trade-off
        w[a, 5] += a_agg[a] * 0.30   # flank boldness
    # Enforce sane physical bounds
    w[:, 0] = np.clip(w[:, 0], 1.5, 6.5)
    w[:, 1] = np.clip(w[:, 1], 0.5, 3.5)
    w[:, 3] = np.clip(w[:, 3], 2.0, 7.5)
    w[:, 4] = np.clip(w[:, 4], 0.2, 4.0)
    w[:, 5] = np.clip(w[:, 5], 0.1, 5.0)
    w[:, 8] = np.clip(w[:, 8], 0.1, 5.0)
    w[:, 9] = np.clip(w[:, 9], -0.5, 3.5)
    return w


def eval_candidate_on_batch(
    w_cand: np.ndarray,
    w_base: np.ndarray,
    train_pool: List[CreatureV2],
    party: List[CreatureV2],
    batch_seed: int,
    n_squad_pairs: int = 5,
    n_party_fights: int = 6,
) -> Tuple[float, Dict[str, float]]:
    rng = np.random.default_rng(batch_seed)
    c_cand = V2TacticalController(w_matrix=w_cand)
    c_base = V2TacticalController(w_matrix=w_base)

    # 1. Mirror-paired 3v3 squad fights vs v1 baseline (both sides tested on identical squads & seeds!)
    sq_wins = 0.0
    hp_margin = 0.0
    for k in range(n_squad_pairs):
        picks = rng.choice(len(train_pool), size=6, replace=False)
        sq_a = [train_pool[picks[0]], train_pool[picks[1]], train_pool[picks[2]]]
        sq_b = [train_pool[picks[3]], train_pool[picks[4]], train_pool[picks[5]]]
        s = int(batch_seed * 100 + k)
        r1 = run_battle_v2(sq_a, sq_b, c_cand, c_base, seed=s, max_rounds=10)
        sq_wins += 1.0 if r1["winner"] == 0 else 0.0
        hp_margin += (r1["team0_hp_pct"] - r1["team1_hp_pct"])

        r2 = run_battle_v2(sq_a, sq_b, c_base, c_cand, seed=s, max_rounds=10)
        sq_wins += 1.0 if r2["winner"] == 1 else 0.0
        hp_margin += (r2["team1_hp_pct"] - r2["team0_hp_pct"])

    n_sq_games = 2.0 * n_squad_pairs
    wr_sq = sq_wins / n_sq_games
    hp_m = hp_margin / n_sq_games

    # 2. Monster squads vs Lv 6 Party (rewarding monster survival, PC KOs, and damage dealt!)
    pc_dmg_score = 0.0
    for k in range(n_party_fights):
        picks = rng.choice(len(train_pool), size=2, replace=False)
        sq = [train_pool[picks[0]], train_pool[picks[1]]]
        r = run_battle_v2(party, sq, c_base, c_cand, seed=int(batch_seed * 200 + k), max_rounds=10)
        pc_ko_frac = (4 - r["team0_alive"]) / 4.0
        pc_dmg_frac = 1.0 - r["team0_hp_pct"]
        win_b = 1.0 if r["winner"] == 1 else 0.0
        pc_dmg_score += 0.45 * win_b + 0.35 * pc_ko_frac + 0.20 * pc_dmg_frac
    party_leth = pc_dmg_score / max(1, n_party_fights)

    # Mild L2 lore regularizer to stay faithful to archetype roles
    lore_pen = 0.008 * float(np.mean((w_cand - w_base) ** 2))
    fitness = 0.55 * wr_sq + 0.20 * (0.5 + 0.5 * hp_m) + 0.25 * party_leth - lore_pen
    return fitness, {"wr_sq": wr_sq, "hp_m": hp_m, "party_leth": party_leth}


def run_heldout_evaluation(
    w_v21: np.ndarray,
    w_v1: np.ndarray,
    test_pool: List[CreatureV2],
    party: List[CreatureV2],
    bestiary: Dict[str, CreatureV2],
) -> Dict[str, Any]:
    c_new = V2TacticalController(w_matrix=w_v21)
    c_old = V2TacticalController(w_matrix=w_v1)
    rng = np.random.default_rng(9090)

    # A. 50 mirror-paired held-out 3v3 squad fights (25 pairs x 2 sides)
    new_wins, old_wins = 0, 0
    new_hp, old_hp = [], []
    trips_tot, tumbles_tot, hides_tot, interr_tot = 0, 0, 0, 0
    for k in range(25):
        picks = rng.choice(len(test_pool), size=6, replace=False)
        sq_a = [test_pool[picks[0]], test_pool[picks[1]], test_pool[picks[2]]]
        sq_b = [test_pool[picks[3]], test_pool[picks[4]], test_pool[picks[5]]]
        r1 = run_battle_v2(sq_a, sq_b, c_new, c_old, seed=5000 + k, max_rounds=12)
        new_wins += 1 if r1["winner"] == 0 else 0
        old_wins += 1 if r1["winner"] == 1 else 0
        new_hp.append(r1["team0_hp_pct"])
        old_hp.append(r1["team1_hp_pct"])

        r2 = run_battle_v2(sq_a, sq_b, c_old, c_new, seed=5000 + k, max_rounds=12)
        new_wins += 1 if r2["winner"] == 1 else 0
        old_wins += 1 if r2["winner"] == 0 else 0
        new_hp.append(r2["team1_hp_pct"])
        old_hp.append(r2["team0_hp_pct"])

        for rx in (r1, r2):
            trips_tot += rx["stats"].get("trips_landed", 0)
            tumbles_tot += rx["stats"].get("tumbles_succeeded", 0)
            hides_tot += rx["stats"].get("stealth_hides", 0)
            interr_tot += rx["stats"].get("spells_interrupted", 0)

    # B. 40 held-out Monster Squads vs Lv 6 Party (Party uses fixed c_old; Monsters compare c_new vs c_old)
    new_tpk, old_tpk = 0, 0
    new_kos, old_kos = 0, 0
    new_pc_hp_rem, old_pc_hp_rem = [], []
    for k in range(20):
        picks = rng.choice(len(test_pool), size=2, replace=False)
        sq = [test_pool[picks[0]], test_pool[picks[1]]]
        for s_off in (0, 1):
            sd = 7000 + k * 2 + s_off
            rn = run_battle_v2(party, sq, c_old, c_new, seed=sd, max_rounds=12)
            ro = run_battle_v2(party, sq, c_old, c_old, seed=sd, max_rounds=12)
            new_tpk += 1 if rn["winner"] == 1 else 0
            old_tpk += 1 if ro["winner"] == 1 else 0
            new_kos += (4 - rn["team0_alive"])
            old_kos += (4 - ro["team0_alive"])
            new_pc_hp_rem.append(rn["team0_hp_pct"])
            old_pc_hp_rem.append(ro["team0_hp_pct"])

    # C. Party-side upgrade test: Party uses W_v21 vs W_v1 against 5 tough boss encounters (8 seeds each = 40 fights each)
    boss_encounters = [
        ("Brine + White Dragon", [find_creature(bestiary, "Young Brine Dragon"), find_creature(bestiary, "Young White Dragon")]),
        ("2x Bralani Azata", [find_creature(bestiary, "Bralani Azata")] * 2),
        ("Drider + Troll + Wolf", [find_creature(bestiary, "Drider"), find_creature(bestiary, "Troll"), find_creature(bestiary, "Dire Wolf")]),
        ("2x Troll + Wolf", [find_creature(bestiary, "Troll"), find_creature(bestiary, "Troll"), find_creature(bestiary, "Dire Wolf")]),
        ("2x Brain Ooze", [find_creature(bestiary, "Brain Ooze")] * 2),
    ]
    boss_rows = []
    for label, mons in boss_encounters:
        w_n, w_o = 0, 0
        hp_n, hp_o = [], []
        for s in range(8):
            rn = run_battle_v2(party, mons, c_new, c_old, seed=8100 + s, max_rounds=14)
            ro = run_battle_v2(party, mons, c_old, c_old, seed=8100 + s, max_rounds=14)
            w_n += 1 if rn["winner"] == 0 else 0
            w_o += 1 if ro["winner"] == 0 else 0
            hp_n.append(rn["team0_hp_pct"])
            hp_o.append(ro["team0_hp_pct"])
        boss_rows.append({
            "encounter": label,
            "v21_party_win_pct": round(100.0 * w_n / 8.0, 1),
            "v1_party_win_pct": round(100.0 * w_o / 8.0, 1),
            "v21_party_hp_pct": round(100.0 * float(np.mean(hp_n)), 1),
            "v1_party_hp_pct": round(100.0 * float(np.mean(hp_o)), 1),
        })

    return {
        "heldout_3v3_games": 50,
        "v21_3v3_win_pct": round(100.0 * new_wins / 50.0, 1),
        "v1_3v3_win_pct": round(100.0 * old_wins / 50.0, 1),
        "v21_3v3_hp_pct": round(100.0 * float(np.mean(new_hp)), 1),
        "v1_3v3_hp_pct": round(100.0 * float(np.mean(old_hp)), 1),
        "heldout_vs_party_games": 40,
        "v21_monster_tpk_pct": round(100.0 * new_tpk / 40.0, 1),
        "v1_monster_tpk_pct": round(100.0 * old_tpk / 40.0, 1),
        "v21_pc_kos_per_fight": round(new_kos / 40.0, 2),
        "v1_pc_kos_per_fight": round(old_kos / 40.0, 2),
        "v21_pc_hp_rem_pct": round(100.0 * float(np.mean(new_pc_hp_rem)), 1),
        "v1_pc_hp_rem_pct": round(100.0 * float(np.mean(old_pc_hp_rem)), 1),
        "v21_mechanics_counts": {
            "trips_landed": trips_tot,
            "tumbles_succeeded": tumbles_tot,
            "stealth_hides": hides_tot,
            "spells_interrupted": interr_tot,
        },
        "boss_party_comparison": boss_rows,
    }


def main() -> None:
    t0 = time.perf_counter()
    print("[1/4] Loading Bestiary v2.1 & building strict 50/50 train/test split...")
    bestiary = load_bestiary_v2()
    party = build_lv6_party_v2()
    w_base = load_base_v1_padded()

    pool = [
        c for c in bestiary.values()
        if 4.0 <= c.cr <= 7.0 and (c.melee_single is not None) and (c.land_sq >= 4 or c.fly_sq >= 6)
    ]
    pool.sort(key=lambda c: c.name)
    rng_split = np.random.default_rng(2026)
    perm = rng_split.permutation(len(pool))
    half = len(pool) // 2
    train_pool = [pool[i] for i in perm[:half]]
    test_pool = [pool[i] for i in perm[half:]]
    print(f"   CR 4-7 pool={len(pool)} -> train={len(train_pool)}, held-out test={len(test_pool)}")

    # Compact CMA-ES over 22-dim structured delta space
    dim = 22
    gens = 16
    lam = 10
    mu = 4
    weights = np.log(mu + 0.5) - np.log(np.arange(1, mu + 1))
    weights /= np.sum(weights)
    mu_eff = 1.0 / np.sum(weights ** 2)

    cc = 4.0 / (dim + 4.0)
    cs = (mu_eff + 2.0) / (dim + mu_eff + 5.0)
    c1 = 2.0 / ((dim + 1.3) ** 2 + mu_eff)
    cmu = min(1.0 - c1, 2.0 * (mu_eff - 2.0 + 1.0 / mu_eff) / ((dim + 2.0) ** 2 + mu_eff))
    damps = 1.0 + 2.0 * max(0.0, np.sqrt((mu_eff - 1.0) / (dim + 1.0)) - 1.0) + cs
    chi_n = np.sqrt(dim) * (1.0 - 1.0 / (4.0 * dim) + 1.0 / (21.0 * dim * dim))

    mean = np.zeros(dim, dtype=float)
    sigma = 0.45
    pc = np.zeros(dim, dtype=float)
    ps = np.zeros(dim, dtype=float)
    C = np.eye(dim, dtype=float)
    rng_cma = np.random.default_rng(42)

    best_theta = mean.copy()
    best_fit = -1e9
    history: List[Dict[str, Any]] = []

    print(f"[2/4] Running native v2.1 CMA-ES ({gens} gens x {lam} pop, 16 fights/eval)...")
    for gen in range(1, gens + 1):
        eigvals, B = np.linalg.eigh(C)
        eigvals = np.maximum(eigvals, 1e-8)
        D = np.sqrt(eigvals)
        invsqrtC = B @ np.diag(1.0 / D) @ B.T

        zs = rng_cma.standard_normal((lam, dim))
        xs = [mean + sigma * (B @ (D * z)) for z in zs]

        # Common random numbers across population within generation!
        gen_seed = 300 + gen
        fits = []
        metas = []
        for x in xs:
            w_c = theta_to_w(x, w_base)
            f, m = eval_candidate_on_batch(w_c, w_base, train_pool, party, batch_seed=gen_seed)
            fits.append(f)
            metas.append(m)

        order = np.argsort(fits)[::-1]
        top_fit = float(fits[order[0]])
        mean_fit = float(np.mean(fits))
        top_meta = metas[order[0]]

        if top_fit > best_fit:
            best_fit = top_fit
            best_theta = xs[order[0]].copy()

        # CMA-ES update
        old_mean = mean.copy()
        mean = sum(weights[i] * xs[order[i]] for i in range(mu))
        y_w = (mean - old_mean) / sigma
        ps = (1.0 - cs) * ps + np.sqrt(cs * (2.0 - cs) * mu_eff) * (invsqrtC @ y_w)
        hsig = float(np.linalg.norm(ps) / np.sqrt(1.0 - (1.0 - cs) ** (2 * gen)) < (1.4 + 2.0 / (dim + 1.0)) * chi_n)
        pc = (1.0 - cc) * pc + hsig * np.sqrt(cc * (2.0 - cc) * mu_eff) * y_w
        artmp = np.array([(xs[order[i]] - old_mean) / sigma for i in range(mu)])
        C = (
            (1.0 - c1 - cmu) * C
            + c1 * (np.outer(pc, pc) + (1.0 - hsig) * cc * (2.0 - cc) * C)
            + cmu * (artmp.T @ np.diag(weights) @ artmp)
        )
        C = 0.5 * (C + C.T)
        sigma *= float(np.exp((cs / damps) * (np.linalg.norm(ps) / chi_n - 1.0)))
        sigma = float(np.clip(sigma, 0.05, 1.5))

        history.append({
            "gen": gen,
            "best_fit": round(top_fit, 4),
            "mean_fit": round(mean_fit, 4),
            "top_wr_sq": round(100.0 * top_meta["wr_sq"], 1),
            "top_party_leth": round(100.0 * top_meta["party_leth"], 1),
            "sigma": round(sigma, 3),
        })
        if gen in (1, 4, 8, 12, gens):
            print(f"   Gen {gen:02d}/{gens}: best_fit={top_fit:.4f} mean_fit={mean_fit:.4f} (3v3_WR={100*top_meta['wr_sq']:.1f}%, party_leth={100*top_meta['party_leth']:.1f}%, sigma={sigma:.3f})")

    # Pick final candidate comparing best_theta vs final CMA mean on a clean validation batch
    w_mean = theta_to_w(mean, w_base)
    w_best = theta_to_w(best_theta, w_base)
    f_m, _ = eval_candidate_on_batch(w_mean, w_base, train_pool, party, batch_seed=999, n_squad_pairs=10, n_party_fights=10)
    f_b, _ = eval_candidate_on_batch(w_best, w_base, train_pool, party, batch_seed=999, n_squad_pairs=10, n_party_fights=10)
    w_v21 = w_mean if f_m >= f_b else w_best
    chosen_src = "final_mean" if f_m >= f_b else "best_sample"
    print(f"[3/4] Validation pick: {chosen_src} (mean_val={f_m:.4f} vs best_val={f_b:.4f})")

    print("[4/4] Running strict HELD-OUT TEST evaluation (170 fights: W_v21 vs W_v1)...")
    heldout = run_heldout_evaluation(w_v21, w_base, test_pool, party, bestiary)
    print(
        f"   Held-out 3v3: W_v21 {heldout['v21_3v3_win_pct']}% vs W_v1 {heldout['v1_3v3_win_pct']}% "
        f"(HP {heldout['v21_3v3_hp_pct']}% vs {heldout['v1_3v3_hp_pct']}%)"
    )
    print(
        f"   Held-out vs Party: TPK {heldout['v21_monster_tpk_pct']}% vs {heldout['v1_monster_tpk_pct']}% | "
        f"KOs/fight {heldout['v21_pc_kos_per_fight']} vs {heldout['v1_pc_kos_per_fight']}"
    )

    dial_deltas = [round(float(np.mean(w_v21[:, j] - w_base[:, j])), 3) for j in range(16)]
    out_obj = {
        "experiment": "v21_native_cma_retrain",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "train_creatures": len(train_pool),
        "test_creatures": len(test_pool),
        "dial_names": DIAL_NAMES_16,
        "chosen_source": chosen_src,
        "W_v1_padded": np.round(w_base, 4).tolist(),
        "W_v21": np.round(w_v21, 4).tolist(),
        "mean_dial_deltas": dict(zip(DIAL_NAMES_16, dial_deltas)),
        "history": history,
        "heldout_eval": heldout,
    }
    os.makedirs("out", exist_ok=True)
    with open("out/v21_cma_retrain.json", "w", encoding="utf-8") as f:
        json.dump(out_obj, f, indent=2)
    print(f"Saved out/v21_cma_retrain.json in {out_obj['elapsed_s']}s.")


if __name__ == "__main__":
    main()
