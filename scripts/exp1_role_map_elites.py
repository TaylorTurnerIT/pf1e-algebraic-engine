#!/usr/bin/env python3
"""
Experiment 1: Role-Scoped Co-Evolved MAP-Elites for Pathfinder 1e Creature AI.

Fixes the two core failure modes of uniform MAP-Elites (44.9% win rate, 9/16 grid coverage):
  1. Role-Scoped Mirrored Evaluation: each 12-dial candidate genome controls ONLY creatures of
     Convex Archetype k (dom_arch == k) on exact mirrored training matches where both squads
     contain role k, while teammates run SquadUtilityBot(W_HAND) in Phase 1 and co-evolved
     partner elites in Phase 2.
  2. Role-Partitioned 3x3 Behavioral Archives (6 roles x 9 niches = 54 cells) over
     (avg_enemy_distance, tactical_finesse_rate) with bootstrap-calibrated per-role tertile
     edges, plus projection onto the original 4x4 global behavioral grid.
  3. Co-Evolutionary Role-Scoped Refinement: transfers each role's Phase-1 3x3 QD stepping
     stones into exact test-time convex blending (unit.spec.arch_w @ W_elites) +
     apply_cognitive_mask, co-evolving all 6 specialist rows inside their PF1e archetype
     tactical domains using pure combat fitness verified on multi-opponent mirrored matches.
"""
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
DEFAULT_SAVE_PATH = ROOT_DIR / "out" / "exp1_role_map_elites.json"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pf1_arena as arena
import tournament as T

ARCHETYPE_NAMES = [
    "Control/SLA Specialist",
    "Reach/Grapple Bruiser",
    "Apex Flying Boss",
    "Ranged Skirmisher",
    "Agile Low-HP Ambusher",
    "Mindless Tank/Hazard",
]

# Original tournament.py 4x4 global behavioral grid edges for direct comparison
GLOBAL_DIST_EDGES = np.array([1.4, 2.3, 3.3], dtype=float)
GLOBAL_SPEC_EDGES = np.array([0.16, 0.34, 0.55], dtype=float)

# General Phase-1 exploration bounds (allows illuminating full 3x3 behavioral range per role)
# Order: 0:dmg, 1:kill, 2:focus, 3:aoe, 4:ctrl, 5:flank, 6:standoff, 7:aloft, 8:aoo_avoid, 9:survive, 10:engage, 11:charge_bold
DIAL_LOW = np.array([1.0, 0.2, 0.0, -0.5, -0.5, 0.0, -2.5, -1.0, 0.0, -1.0, -2.0, -1.5], dtype=float)
DIAL_HIGH = np.array([6.5, 5.5, 4.5,  5.0,  5.0, 4.5,  4.0,  4.0, 4.5,  3.0,  3.5,  3.5], dtype=float)

# Role-scoped tactical domain constraints for specialist elite selection & Phase-2 co-evolution
# Derived strictly from each PF1e Convex Archetype's role definition (preserves role identity without turtling)
ROLE_DIAL_OVERRIDES: Dict[int, Dict[int, Tuple[Optional[float], Optional[float]]]] = {
    0: {3: (1.0, None), 4: (1.0, None), 6: (1.4, None), 9: (None, 1.1), 10: (None, 0.0), 11: (0.0, None)},  # A0 Control/SLA: backline caster
    1: {6: (None, -0.8), 9: (None, 0.8), 10: (0.8, None)},                                                 # A1 Reach Bruiser: melee frontline
    2: {3: (1.0, None), 7: (0.6, None), 9: (None, 1.0)},                                                   # A2 Apex Flying Boss: airborne AoE apex
    3: {6: (1.6, None), 9: (None, 1.1), 10: (None, 0.0), 11: (0.0, None)},                                 # A3 Ranged Skirmisher: standoff kiter
    4: {5: (1.2, None), 9: (None, 1.0)},                                                                   # A4 Agile Ambusher: lethal flanker
    5: {6: (None, -1.0), 9: (None, 0.3), 10: (1.0, None)},                                                 # A5 Mindless Tank: relentless melee tank
}

# L2 regularization mask around W_HAND[k] (weaker on charge_bold because W_HAND had inverted sign)
L2_DIAL_MASK = np.array([1.0, 1.0, 1.0, 0.6, 0.6, 1.0, 0.9, 0.9, 1.0, 0.6, 0.9, 0.2], dtype=float)


def clip_genome(g: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(g, dtype=float), DIAL_LOW, DIAL_HIGH)


def clip_role_genome(role_k: int, g: np.ndarray) -> np.ndarray:
    """Clip a 12-dial genome into role k's specialist tactical domain."""
    out = clip_genome(g).copy()
    for d_idx, (lo, hi) in ROLE_DIAL_OVERRIDES[role_k].items():
        if lo is not None:
            out[d_idx] = max(out[d_idx], lo)
        if hi is not None:
            out[d_idx] = min(out[d_idx], hi)
    return out


# ============================================================================
# 1. Importable RoleMAPElitesBot (for Grand Showdown & Benchmarks)
# ============================================================================

class RoleMAPElitesBot:
    """
    Zero-lookahead (~0.07 ms/turn) Role-Scoped Co-Evolved MAP-Elites Utility AI.
    Blends the 6 learned role elite 12-dial genomes via unit.spec.arch_w (convex weights)
    and applies the INT/WIS/Mindless cognitive mask.
    """
    name = "Role-MAP-Elites"

    def __init__(
        self,
        W_elites: np.ndarray,
        role_archives: Optional[Dict[int, Dict[str, Any]]] = None,
        name: str = "Role-MAP-Elites",
    ):
        self.W_elites = np.array(W_elites, dtype=float)
        if self.W_elites.shape != (6, 12):
            raise ValueError(f"Expected W_elites shape (6, 12), got {self.W_elites.shape}")
        self.role_archives = role_archives or {}
        self.name = name

    @classmethod
    def from_saved(
        cls,
        path: Union[str, Path] = DEFAULT_SAVE_PATH,
        name: str = "Role-MAP-Elites",
    ) -> "RoleMAPElitesBot":
        p = Path(path)
        if not p.is_absolute() and not p.exists():
            alt = ROOT_DIR / p
            if alt.exists():
                p = alt
        data = json.loads(p.read_text())
        W = np.array(data["W_elites"], dtype=float)
        archives = {int(k): v for k, v in data.get("role_archives", {}).items()}
        return cls(W_elites=W, role_archives=archives, name=name)

    def get_dials(self, spec: arena.CreatureSpec) -> np.ndarray:
        w_blend = np.array(spec.arch_w, dtype=float) @ self.W_elites
        return T.apply_cognitive_mask(w_blend, spec)

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        dials = self.get_dials(unit.spec)
        best_a = acts[0]
        best_s = -1e9
        for a in acts:
            sc = float(dials @ T.action_features(unit, a, units, use_int_fog=True))
            if sc > best_s:
                best_s = sc
                best_a = a
        return best_a


# ============================================================================
# 2. Role-Scoped Evaluation & Exact Mirrored Match Slicing
# ============================================================================

def _record_role_behavior(stats: dict, unit: arena.UnitState, act: arena.Action, units: List[arena.UnitState]):
    enemies = [u for u in units if u.alive and u.team != unit.team]
    if not enemies:
        return
    stats["turns"] += 1
    stats["dist_sum"] += min(arena.cheb_dist(act.dest[0], act.dest[1], e.x, e.y) for e in enemies)
    tgt = next((u for u in enemies if u.uid == act.target_uid), None)
    is_flank = bool(
        tgt is not None
        and act.kind in ("full_melee", "move_melee", "charge")
        and arena.is_flanking(act.dest[0], act.dest[1], tgt, units, unit.team, unit.uid)
    )
    if act.kind in ("ranged", "aoe", "control") or is_flank:
        stats["tact"] += 1
    if act.kind in ("ranged", "aoe", "control", "disengage", "defend"):
        stats["non_melee"] += 1
    if act.kind in ("aoe", "control"):
        stats["aoe_ctrl"] += 1


class RoleScopedPolicy:
    """Controls ONLY dom_arch == role_k with candidate 12-dial genome; teammates run teammate_bot."""

    def __init__(self, role_k: int, genome: np.ndarray, teammate_bot):
        self.role_k = role_k
        self.genome = np.asarray(genome, dtype=float)
        self.teammate_bot = teammate_bot
        self.stats = {"turns": 0, "dist_sum": 0.0, "tact": 0, "non_melee": 0, "aoe_ctrl": 0}

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        if unit.spec.dom_arch != self.role_k:
            return self.teammate_bot.choose_action(unit, units)
        acts = arena.generate_actions(unit, units)
        dials = T.apply_cognitive_mask(self.genome, unit.spec)
        best_a = acts[0]
        best_s = -1e9
        for a in acts:
            sc = float(dials @ T.action_features(unit, a, units, use_int_fog=True))
            if sc > best_s:
                best_s = sc
                best_a = a
        _record_role_behavior(self.stats, unit, best_a, units)
        return best_a


class CoEvolvedBlendPolicy:
    """Runs full convex-blended RoleMAPElitesBot(W_matrix) while logging role_k behavior."""

    def __init__(self, W_matrix: np.ndarray, role_k: int):
        self.bot = RoleMAPElitesBot(W_matrix)
        self.role_k = role_k
        self.stats = {"turns": 0, "dist_sum": 0.0, "tact": 0, "non_melee": 0, "aoe_ctrl": 0}

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        act = self.bot.choose_action(unit, units)
        if unit.spec.dom_arch == self.role_k:
            _record_role_behavior(self.stats, unit, act, units)
        return act


def build_mirrored_role_matches(
    train_matches: List[Tuple[list, list, int]],
    fast_pairs: int = 9,
) -> Tuple[Dict[int, list], Dict[int, list]]:
    """
    For each role k in 0..5, collect all training matches where BOTH sq0 and sq1 contain
    a creature with dom_arch == k. Running each match mirrored cancels squad-strength and
    initiative-tie bias while guaranteeing role k is active in every single game.
    """
    full_pairs: Dict[int, list] = {}
    fast_subset: Dict[int, list] = {}
    for k in range(6):
        both = [
            m for m in train_matches
            if any(c.dom_arch == k for c in m[0]) and any(c.dom_arch == k for c in m[1])
        ]
        full_pairs[k] = both
        idx = np.linspace(0, len(both) - 1, min(fast_pairs, len(both)), dtype=int)
        fast_subset[k] = [both[int(i)] for i in idx]
    return full_pairs, fast_subset


def evaluate_role_mirrored(
    role_k: int,
    genome: np.ndarray,
    match_pairs: List[Tuple[list, list, int]],
    sparring_bots: list,
    teammate_bot=None,
    W_base: Optional[np.ndarray] = None,
    l2_reg: float = 0.007,
    all_opponents_per_match: bool = False,
    enforce_role_domain: bool = False,
) -> Dict[str, Any]:
    """
    Exact mirrored evaluation of a 12-dial candidate genome for role k.
    - If W_base is None: Phase-1 role-scoped mode (genome controls dom_arch==k; teammates run teammate_bot).
    - If W_base is given: Phase-2 co-evolved convex-blend mode (W_trial[k] = genome).
    """
    g = clip_role_genome(role_k, genome) if enforce_role_domain else clip_genome(genome)
    if W_base is None:
        pol = RoleScopedPolicy(role_k, g, teammate_bot)
    else:
        W_trial = W_base.copy()
        W_trial[role_k] = g
        pol = CoEvolvedBlendPolicy(W_trial, role_k)

    sc_sum = 0.0
    hp_sum = 0.0
    n_games = 0
    n_opps = len(sparring_bots)

    for idx, (sq0, sq1, mseed) in enumerate(match_pairs):
        opps_here = sparring_bots if all_opponents_per_match else [sparring_bots[idx % n_opps]]
        for opp in opps_here:
            r1 = arena.run_battle(sq0, sq1, pol, opp, seed=mseed, track_telemetry=False)
            r2 = arena.run_battle(sq0, sq1, opp, pol, seed=mseed, track_telemetry=False)
            sc_sum += r1["score0"] + (1.0 - r2["score0"])
            hp_sum += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
            n_games += 2

    win_rate = sc_sum / max(1, n_games)
    hp_diff = hp_sum / max(1, n_games)

    anchor = clip_role_genome(role_k, T.W_HAND[role_k].copy())
    anchor[11] = 0.8
    reg_pen = l2_reg * float(np.mean(L2_DIAL_MASK * ((g - anchor) ** 2)))
    fit = win_rate + 0.22 * hp_diff - reg_pen

    turns = max(1, pol.stats["turns"])
    avg_dist = pol.stats["dist_sum"] / turns
    tact_rate = pol.stats["tact"] / turns
    non_melee_rate = pol.stats["non_melee"] / turns
    aoe_ctrl_rate = pol.stats["aoe_ctrl"] / turns

    g_bi = int(np.digitize(avg_dist, GLOBAL_DIST_EDGES))
    g_bj = int(np.digitize(non_melee_rate, GLOBAL_SPEC_EDGES))
    proxy_spec = aoe_ctrl_rate + 0.18 * (1.0 / (1.0 + math.exp(-0.7 * (g[3] + g[4] - 2.5))))
    gp_bj = int(np.digitize(proxy_spec, GLOBAL_SPEC_EDGES))

    return {
        "fit": float(fit),
        "win_rate": float(win_rate),
        "hp_diff": float(hp_diff),
        "n_games": n_games,
        "avg_dist": float(avg_dist),
        "tact_rate": float(tact_rate),
        "non_melee_rate": float(non_melee_rate),
        "aoe_ctrl_rate": float(aoe_ctrl_rate),
        "global_cell": (g_bi, g_bj),
        "global_proxy_cell": (g_bi, gp_bj),
        "genome": g,
    }


def make_diverse_probes(role_k: int) -> List[np.ndarray]:
    """Generate 14 domain-grounded initial behavioral probes spanning distance and tactical axes."""
    base = T.W_HAND[role_k].copy()
    # Order: 0:dmg, 1:kill, 2:focus, 3:aoe, 4:ctrl, 5:flank, 6:standoff, 7:aloft, 8:aoo_avoid, 9:survive, 10:engage, 11:charge_bold
    deltas = [
        np.zeros(12),                                                                     # 0: Hand baseline
        np.array([ 1.2,  0.4,  0.9, -1.0, -1.0,  0.4, -0.3, -0.2,  0.4, -0.6,  0.2,  1.8]),  # 1: Pragmatic focus striker
        np.array([ 1.4,  0.8,  1.2, -1.6, -1.8, -1.5, -1.4, -0.6,  0.0, -0.9,  1.0,  1.6]),  # 2: Close focus brute (low-tact)
        np.array([ 1.0,  0.4,  0.6, -1.2, -1.4,  2.2, -1.2, -0.4,  0.8, -0.6,  1.2,  2.0]),  # 3: Close flank specialist
        np.array([ 1.8,  0.8,  0.4, -2.0, -2.0, -2.0, -1.8, -0.8, -0.5, -1.0,  1.4, -1.2]),  # 4: Relentless raw charger
        np.array([ 0.8,  0.2,  0.8,  0.4,  0.4,  1.8,  0.2,  0.2,  0.8, -0.2,  0.6,  1.8]),  # 5: Mid-range tactical flanker
        np.array([ 0.4,  0.2,  0.4,  1.6,  1.6,  0.6,  0.4,  0.4,  0.8, -0.2, -0.2,  1.4]),  # 6: Mid-range AoE/Ctrl hybrid
        np.array([ 1.2,  0.6,  1.0, -0.8, -1.0,  0.6,  1.0,  0.6,  1.2, -0.2, -0.8,  2.0]),  # 7: Standoff focus skirmisher
        np.array([ 0.4,  0.2,  0.6,  1.6,  1.6, -0.4,  1.4,  1.0,  1.2,  0.4, -1.2,  1.6]),  # 8: Deep standoff controller
        np.array([ 0.4,  0.0,  0.4, -1.4, -1.4, -1.8,  2.0,  1.2,  1.4,  1.0, -1.4,  1.8]),  # 9: Defensive low-tact kiter
        np.array([ 1.2,  0.4,  0.8,  0.8, -1.2,  0.8, -0.2,  0.2,  0.6, -0.8,  0.2,  1.8]),  # 10: Burst AoE striker
        np.array([ 1.0,  0.4,  1.0, -1.2,  0.8,  0.6,  0.6,  0.4,  1.0, -0.4, -0.4,  1.8]),  # 11: Control + focus sniper
        np.array([ 1.6,  0.2,  1.4, -1.6, -1.8, -1.8,  0.4, -0.2,  0.6, -0.8, -0.2,  2.2]),  # 12: Pure DPR/focus no-flank
        np.array([ 1.0,  0.6,  0.8,  0.6,  0.4,  1.4, -0.8,  0.0,  0.4, -0.8,  0.8,  1.2]),  # 13: Close tactical hybrid
    ]
    return [clip_genome(base + d) for d in deltas]


def calibrate_tertile_edges(records: List[Dict[str, Any]]) -> Tuple[List[float], List[float]]:
    """Calibrate 3x3 grid bin edges cleanly at 33rd and 67th percentiles of role bootstrap samples."""
    dists = np.array([r["avg_dist"] for r in records], dtype=float)
    tacts = np.array([r["tact_rate"] for r in records], dtype=float)

    def make_edges(vals: np.ndarray, min_span: float) -> List[float]:
        q1, q2 = float(np.quantile(vals, 0.33)), float(np.quantile(vals, 0.67))
        if q2 - q1 < min_span:
            mid = float(np.median(vals))
            q1, q2 = mid - min_span * 0.5, mid + min_span * 0.5
        return [round(q1, 3), round(q2, 3)]

    return make_edges(dists, 0.15), make_edges(tacts, 0.06)


def assign_cell(res: Dict[str, Any], edges: Tuple[List[float], List[float]]) -> Tuple[int, int]:
    bi = int(np.digitize(res["avg_dist"], edges[0]))
    bj = int(np.digitize(res["tact_rate"], edges[1]))
    return (bi, bj)


def sample_mutant(
    archive: Dict[Tuple[int, int], Dict[str, Any]],
    rng: np.random.Generator,
    sigma_iso: float = 0.42,
    sigma_line: float = 0.35,
    role_k: Optional[int] = None,
) -> np.ndarray:
    """Iso+LineDD directional crossover + Gaussian mutation over archive elites."""
    keys = list(archive.keys())
    if len(keys) >= 2 and rng.random() < 0.55:
        i1, i2 = rng.choice(len(keys), size=2, replace=False)
        p1 = archive[keys[int(i1)]]["genome"]
        p2 = archive[keys[int(i2)]]["genome"]
        g = p1 + rng.normal(0.0, sigma_iso * 0.65, size=12) + rng.normal(0.0, sigma_line) * (p2 - p1)
    else:
        p1 = archive[keys[int(rng.integers(len(keys)))]]["genome"]
        g = p1 + rng.normal(0.0, sigma_iso, size=12)
    return clip_role_genome(role_k, g) if role_k is not None else clip_genome(g)


# ============================================================================
# 3. Two-Phase Role-Scoped Co-Evolved MAP-Elites Training
# ============================================================================

def train_role_scoped_map_elites(
    train_matches: List[Tuple[list, list, int]],
    phase1_evals_per_role: int = 44,
    phase2_mutants_per_role: int = 16,
    seed: int = 2026,
) -> Dict[str, Any]:
    """
    Phase 1: Role-Scoped Mirrored MAP-Elites Illumination (dom_arch == k, teammates = SquadUtilityBot(W_HAND)).
    Phase 2: Co-Evolved Convex-Blend Refinement inside each role's specialist tactical domain
             using pure combat fitness verified on multi-opponent mirrored matches.
    """
    rng = np.random.default_rng(seed)
    full_pairs, fast_pairs = build_mirrored_role_matches(train_matches, fast_pairs=9)

    greedy_bot = T.GreedyDPRBot()
    hand_bot = T.ArchetypeUtilityBot(T.W_HAND, "Hand-Utility")
    squad_bot = T.SquadUtilityBot(T.W_HAND)
    p1_opponents = [squad_bot, hand_bot, greedy_bot]

    role_grid_edges: Dict[int, Tuple[List[float], List[float]]] = {}
    phase1_archives: Dict[int, Dict[Tuple[int, int], Dict[str, Any]]] = {k: {} for k in range(6)}
    global_4x4_archive: Dict[Tuple[int, int], Dict[str, Any]] = {}
    global_proxy_archive: Dict[Tuple[int, int], Dict[str, Any]] = {}

    t_p1 = time.perf_counter()
    print(f"[Phase 1] Role-Scoped Mirrored MAP-Elites ({phase1_evals_per_role} evals/role x 6 roles, teammates=SquadUtilityBot)...")

    for k in range(6):
        probes = make_diverse_probes(k)
        pairs_fast = fast_pairs[k]
        bootstrap_res = []

        # Step A: Evaluate 14 diverse behavioral probes to calibrate role k's 3x3 grid
        for cand in probes:
            res = evaluate_role_mirrored(
                role_k=k,
                genome=cand,
                match_pairs=pairs_fast,
                sparring_bots=p1_opponents,
                teammate_bot=squad_bot,
                W_base=None,
                enforce_role_domain=False,
            )
            bootstrap_res.append(res)

        edges_k = calibrate_tertile_edges(bootstrap_res)
        role_grid_edges[k] = edges_k
        arch = phase1_archives[k]

        def insert_record(res: Dict[str, Any], target_arch: Dict[Tuple[int, int], Dict[str, Any]]):
            cell = assign_cell(res, edges_k)
            res["cell"] = cell
            if cell not in target_arch or res["fit"] > target_arch[cell]["fit"]:
                target_arch[cell] = res
            gc = res["global_cell"]
            if gc not in global_4x4_archive or res["fit"] > global_4x4_archive[gc]["fit"]:
                global_4x4_archive[gc] = {**res, "role_k": k}
            gpc = res["global_proxy_cell"]
            if gpc not in global_proxy_archive or res["fit"] > global_proxy_archive[gpc]["fit"]:
                global_proxy_archive[gpc] = {**res, "role_k": k}

        for res in bootstrap_res:
            insert_record(res, arch)

        # Step B: MAP-Elites evolutionary illumination via Iso+LineDD & Gaussian mutation
        for step in range(len(probes), phase1_evals_per_role):
            if step < len(probes) + 6:
                cand = clip_genome(T.W_HAND[k] + rng.normal(0.0, 1.05, size=12))
            else:
                sigma = 0.48 if step < 30 else 0.26
                cand = sample_mutant(arch, rng, sigma_iso=sigma, sigma_line=0.40)

            res = evaluate_role_mirrored(
                role_k=k,
                genome=cand,
                match_pairs=pairs_fast,
                sparring_bots=p1_opponents,
                teammate_bot=squad_bot,
                W_base=None,
                enforce_role_domain=False,
            )
            insert_record(res, arch)

        best_c = max(arch.values(), key=lambda x: x["fit"])
        print(
            f"  A{k} ({ARCHETYPE_NAMES[k]:22s}): {len(arch)}/9 cells | edges=({edges_k[0]}, {edges_k[1]}) | "
            f"fast fit={best_c['fit']:.3f} (wr={best_c['win_rate']*100:5.1f}%, dist={best_c['avg_dist']:.2f}, tact={best_c['tact_rate']:.2f})"
        )

    p1_elapsed = time.perf_counter() - t_p1

    # Phase-1 Full Verification:
    # Project each role's illuminated QD cells into its role-scoped tactical domain and
    # run deep ALL-3-OPPONENTS mirrored verification (90-120 games!) over top finalists.
    t_v1 = time.perf_counter()
    W_p1 = T.W_HAND.copy()
    p1_verified_summary = {}
    for k in range(6):
        pairs_full = full_pairs[k]
        arch = phase1_archives[k]
        ranked_cells = []
        for cell, entry in arch.items():
            # Verify both the raw archive cell (for archive stats) and its role-domain projection
            vres = evaluate_role_mirrored(
                role_k=k,
                genome=entry["genome"],
                match_pairs=pairs_full,
                sparring_bots=p1_opponents,
                teammate_bot=squad_bot,
                W_base=None,
                all_opponents_per_match=False,
                enforce_role_domain=True,
            )
            entry["full_fit"] = vres["fit"]
            entry["full_win_rate"] = vres["win_rate"]
            entry["full_hp_diff"] = vres["hp_diff"]
            ranked_cells.append((vres["fit"], vres["genome"]))

        ranked_cells.sort(key=lambda x: -x[0])
        finalists = [g for _, g in ranked_cells[:3]] + [clip_role_genome(k, T.W_HAND[k])]
        if len(ranked_cells) >= 3:
            finalists.append(clip_role_genome(k, np.mean([g for _, g in ranked_cells[:3]], axis=0)))

        best_deep = None
        for g in finalists:
            dres = evaluate_role_mirrored(
                role_k=k,
                genome=g,
                match_pairs=pairs_full,
                sparring_bots=p1_opponents,
                teammate_bot=squad_bot,
                W_base=None,
                all_opponents_per_match=True,
                enforce_role_domain=True,
            )
            if best_deep is None or dres["fit"] > best_deep["fit"]:
                best_deep = dres

        W_p1[k] = best_deep["genome"].copy()
        p1_verified_summary[k] = {
            "cells_filled": len(arch),
            "deep_verify_games": best_deep["n_games"],
            "best_deep_fit": round(best_deep["fit"], 4),
            "best_deep_wr": round(best_deep["win_rate"], 4),
            "best_deep_hp": round(best_deep["hp_diff"], 4),
            "best_dist": round(best_deep["avg_dist"], 2),
            "best_tact": round(best_deep["tact_rate"], 3),
        }

    v1_elapsed = time.perf_counter() - t_v1
    total_p1_cells = sum(len(phase1_archives[k]) for k in range(6))
    print(
        f"  Phase 1 done in {p1_elapsed:.1f}s (deep verify {v1_elapsed:.1f}s) | "
        f"Role archives: {total_p1_cells}/54 ({total_p1_cells/54*100:.1f}%) | "
        f"Global 4x4 raw: {len(global_4x4_archive)}/16 | Global 4x4 proxy: {len(global_proxy_archive)}/16"
    )

    # Phase 2: Co-Evolutionary Convex-Blend Refinement (exact arch_w @ W test-time execution)
    t_p2 = time.perf_counter()
    W_co = W_p1.copy()
    co_archives: Dict[int, Dict[Tuple[int, int], Dict[str, Any]]] = {k: {} for k in range(6)}

    print(f"\n[Phase 2] Role-Scoped Co-Evolved Convex-Blend Refinement ({phase2_mutants_per_role} mutants/role + P1 transfer + deep 3-opp verify)...")
    for k in range(6):
        pairs_fast = fast_pairs[k]
        pairs_full = full_pairs[k]
        edges_k = role_grid_edges[k]
        co_arch = co_archives[k]

        def insert_co(res: Dict[str, Any]):
            c = assign_cell(res, edges_k)
            res["cell"] = c
            if c not in co_arch or res["fit"] > co_arch[c]["fit"]:
                co_arch[c] = res
            gc = res["global_cell"]
            if gc not in global_4x4_archive or res["fit"] > global_4x4_archive[gc]["fit"]:
                global_4x4_archive[gc] = {**res, "role_k": k}
            gpc = res["global_proxy_cell"]
            if gpc not in global_proxy_archive or res["fit"] > global_proxy_archive[gpc]["fit"]:
                global_proxy_archive[gpc] = {**res, "role_k": k}

        # Transfer ALL Phase-1 niche elites (projected into role k's domain) + W_co[k] + role-clipped W_HAND[k]
        seed_genomes = (
            [W_co[k].copy(), clip_role_genome(k, T.W_HAND[k])]
            + [clip_role_genome(k, e["genome"]) for e in phase1_archives[k].values()]
        )
        for g in seed_genomes:
            res = evaluate_role_mirrored(
                role_k=k,
                genome=g,
                match_pairs=pairs_fast,
                sparring_bots=p1_opponents,
                W_base=W_co,
                enforce_role_domain=True,
            )
            insert_co(res)

        # Co-evolve inside role k's specialist domain
        for step in range(phase2_mutants_per_role):
            sigma = 0.36 if step < phase2_mutants_per_role // 2 else 0.20
            cand = sample_mutant(co_arch, rng, sigma_iso=sigma, sigma_line=0.35, role_k=k)
            res = evaluate_role_mirrored(
                role_k=k,
                genome=cand,
                match_pairs=pairs_fast,
                sparring_bots=p1_opponents,
                W_base=W_co,
                enforce_role_domain=True,
            )
            insert_co(res)

        # Deep ALL-3-OPPONENTS full mirrored verification (90-120 games!) over top-3 + centroid + current W_co[k]
        top_cells = sorted(co_arch.values(), key=lambda x: -x["fit"])[:3]
        verify_cands = [W_co[k].copy()] + [e["genome"] for e in top_cells]
        if len(top_cells) >= 2:
            verify_cands.append(clip_role_genome(k, np.mean([e["genome"] for e in top_cells], axis=0)))

        best_full = None
        for g in verify_cands:
            vres = evaluate_role_mirrored(
                role_k=k,
                genome=g,
                match_pairs=pairs_full,
                sparring_bots=p1_opponents,
                W_base=W_co,
                all_opponents_per_match=True,
                enforce_role_domain=True,
            )
            if best_full is None or vres["fit"] > best_full["fit"]:
                best_full = vres

        W_co[k] = best_full["genome"].copy()
        print(
            f"  A{k} ({ARCHETYPE_NAMES[k]:22s}): co-cells={len(co_arch)}/9 | "
            f"deep {best_full['n_games']:3d}g fit={best_full['fit']:.3f} (wr={best_full['win_rate']*100:5.1f}%, hp={best_full['hp_diff']:+.1%}, dist={best_full['avg_dist']:.2f})"
        )

    p2_elapsed = time.perf_counter() - t_p2

    # Full 60-match (120 mirrored games x 3 opps = 360 games) train-split validation
    def eval_joint_on_train(W_mat: np.ndarray) -> Dict[str, Any]:
        b = RoleMAPElitesBot(W_mat)
        tel = arena.make_telemetry()
        res_map = {}
        hp_map = []
        for opp in (greedy_bot, hand_bot, squad_bot):
            w_sum = 0.0
            h_sum = 0.0
            for sq0, sq1, ms in train_matches:
                r1 = arena.run_battle(sq0, sq1, b, opp, seed=ms, track_telemetry=True)
                r2 = arena.run_battle(sq0, sq1, opp, b, seed=ms, track_telemetry=True)
                w_sum += r1["score0"] + (1.0 - r2["score0"])
                h_sum += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
                T.merge_telemetry(tel, r1["tel0"])
                T.merge_telemetry(tel, r2["tel1"])
            res_map[opp.name] = round(w_sum / (2 * len(train_matches)), 4)
            hp_map.append(h_sum / (2 * len(train_matches)))
        lore_tr = T.compute_lore_fidelity(tel)
        res_map["avg"] = round(float(np.mean([res_map["Greedy-DPR"], res_map["Hand-Utility"], res_map["Squad-Utility"]])), 4)
        res_map["avg_hp_diff"] = round(float(np.mean(hp_map)), 4)
        res_map["train_lore"] = lore_tr["total"]
        return res_map

    train_check = {
        "W_HAND": eval_joint_on_train(T.W_HAND),
        "W_phase1": eval_joint_on_train(W_p1),
        "W_phase2_co": eval_joint_on_train(W_co),
    }
    W_blend = 0.5 * (W_p1 + W_co)
    train_check["W_p1_co_blend"] = eval_joint_on_train(W_blend)

    print(
        f"  Phase 2 done in {p2_elapsed:.1f}s | Joint Train avg WR (Lore): "
        f"Hand={train_check['W_HAND']['avg']*100:.1f}% ({train_check['W_HAND']['train_lore']}) -> "
        f"P1={train_check['W_phase1']['avg']*100:.1f}% ({train_check['W_phase1']['train_lore']}) -> "
        f"P2-Co={train_check['W_phase2_co']['avg']*100:.1f}% ({train_check['W_phase2_co']['train_lore']}) | "
        f"Blend={train_check['W_p1_co_blend']['avg']*100:.1f}% ({train_check['W_p1_co_blend']['train_lore']})"
    )

    # Pure combat selection on full train_matches (no Lore tie-breaker needed!)
    candidates = [
        ("W_phase2_co", W_co, train_check["W_phase2_co"]["avg"] + 0.18 * train_check["W_phase2_co"]["avg_hp_diff"]),
        ("W_phase1", W_p1, train_check["W_phase1"]["avg"] + 0.18 * train_check["W_phase1"]["avg_hp_diff"]),
        ("W_p1_co_blend", W_blend, train_check["W_p1_co_blend"]["avg"] + 0.18 * train_check["W_p1_co_blend"]["avg_hp_diff"]),
    ]
    selected_label, W_final, _ = max(candidates, key=lambda x: x[2])
    print(f"  Selected final elite matrix on train split: {selected_label}")

    return {
        "selected_label": selected_label,
        "W_elites": W_final,
        "W_phase1": W_p1,
        "W_phase2_co": W_co,
        "role_grid_edges": role_grid_edges,
        "phase1_archives": phase1_archives,
        "co_archives": co_archives,
        "global_4x4_archive": global_4x4_archive,
        "global_proxy_archive": global_proxy_archive,
        "p1_verified_summary": p1_verified_summary,
        "train_check": train_check,
        "timing": {
            "phase1_sec": round(p1_elapsed, 2),
            "verify1_sec": round(v1_elapsed, 2),
            "phase2_sec": round(p2_elapsed, 2),
        },
    }


# ============================================================================
# 4. Held-Out Benchmark Runner
# ============================================================================

def benchmark_on_test(bot: RoleMAPElitesBot, test_matches: List[Tuple[list, list, int]]) -> Dict[str, Any]:
    """Benchmark RoleMAPElitesBot on 30 held-out test matches (60 mirrored games per opponent)."""
    opponents = [
        T.GreedyDPRBot(),
        T.ArchetypeUtilityBot(T.W_HAND, "Hand-Utility"),
        T.SquadUtilityBot(T.W_HAND),
        T.Minimax2PlyBot(T.W_HAND),
    ]

    total_tel = arena.make_telemetry()
    turn_ms = 0.0
    turn_cnt = 0

    class TimedBot:
        def choose_action(self, u, units):
            nonlocal turn_ms, turn_cnt
            t0 = time.perf_counter()
            act = bot.choose_action(u, units)
            turn_ms += (time.perf_counter() - t0) * 1000.0
            turn_cnt += 1
            return act

    timed = TimedBot()
    matchups = []

    print(f"\n[Benchmark] Testing {bot.name} on {len(test_matches)} held-out matches ({2*len(test_matches)} mirrored games/opponent)...")
    for opp in opponents:
        opp_tel = arena.make_telemetry()
        wins = 0.0
        hp_diff = 0.0
        total_g = 0
        for sq0, sq1, mseed in test_matches:
            r1 = arena.run_battle(sq0, sq1, timed, opp, seed=mseed, track_telemetry=True)
            r2 = arena.run_battle(sq0, sq1, opp, timed, seed=mseed, track_telemetry=True)
            wins += r1["score0"] + (1.0 - r2["score0"])
            hp_diff += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
            total_g += 2
            T.merge_telemetry(opp_tel, r1["tel0"])
            T.merge_telemetry(opp_tel, r2["tel1"])
            T.merge_telemetry(total_tel, r1["tel0"])
            T.merge_telemetry(total_tel, r2["tel1"])

        wr = wins / total_g
        avg_hp = hp_diff / total_g
        lore_m = T.compute_lore_fidelity(opp_tel)
        matchups.append({
            "opponent": opp.name,
            "games": total_g,
            "win_rate": round(wr, 4),
            "avg_hp_diff": round(avg_hp, 4),
            "lore_total": lore_m["total"],
        })
        print(f"  vs {opp.name:15s}: {wr*100:5.1f}% win | avg HP diff {avg_hp:+.1%} | Lore {lore_m['total']:5.1f}/100")

    avg_wr = float(np.mean([m["win_rate"] for m in matchups]))
    avg_hp = float(np.mean([m["avg_hp_diff"] for m in matchups]))
    lore_all = T.compute_lore_fidelity(total_tel)
    ms_per_turn = turn_ms / max(1, turn_cnt)

    print(
        f"  OVERALL (4 opps): {avg_wr*100:5.1f}% avg win | avg HP diff {avg_hp:+.1%} | "
        f"Lore {lore_all['total']:5.1f}/100 | {ms_per_turn:.4f} ms/turn"
    )
    print(
        f"  LORE BREAKDOWN  : dist_sep={lore_all['dist_sep']:.1f}/25 (kiter={lore_all['kiter_dist']:.2f} vs melee={lore_all['melee_dist']:.2f}) | "
        f"mindless={lore_all['mindless']:.1f}/25 ({lore_all['mindless_rate']:.1%}) | "
        f"int_save={lore_all['int_save']:.1f}/25 (smart={lore_all['smart_weak_rate']:.1%} vs dumb={lore_all['dumb_weak_rate']:.1%}) | "
        f"disc={lore_all['tactical_disc']:.1f}/25 (AoO={lore_all['aoo_rate']:.3f}, flank={lore_all['flank_rate']:.3f}, spec={lore_all['spec_rate']:.3f})"
    )

    return {
        "matchups": matchups,
        "avg_win_rate": round(avg_wr, 4),
        "avg_hp_diff": round(avg_hp, 4),
        "lore": lore_all,
        "ms_per_turn": round(ms_per_turn, 4),
        "total_turns_timed": turn_cnt,
    }


def serialize_archive(arch: Dict[Tuple[int, int], Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for (i, j) in sorted(arch):
        e = arch[(i, j)]
        row = {
            "i": int(i),
            "j": int(j),
            "fit": round(float(e["fit"]), 4),
            "win_rate": round(float(e["win_rate"]), 4),
            "hp_diff": round(float(e["hp_diff"]), 4),
            "avg_dist": round(float(e["avg_dist"]), 3),
            "tact_rate": round(float(e["tact_rate"]), 3),
            "non_melee_rate": round(float(e["non_melee_rate"]), 3),
            "genome": [round(float(x), 4) for x in e["genome"]],
        }
        if "full_fit" in e:
            row["full_fit"] = round(float(e["full_fit"]), 4)
            row["full_win_rate"] = round(float(e["full_win_rate"]), 4)
        if "role_k" in e:
            row["role_k"] = int(e["role_k"])
        rows.append(row)
    return rows


def main():
    t_start = time.perf_counter()

    # 1. Exact tournament split
    pool = arena.load_bestiary_pool(4.0, 7.0)
    train_pool, test_pool = T.build_stratified_splits(pool, seed=2026)
    train_matches = T.sample_balanced_matches(train_pool, n_matches=60, seed=101)
    test_matches = T.sample_balanced_matches(test_pool, n_matches=30, seed=202)

    print(
        f"Exp 1: Role-Scoped Co-Evolved MAP-Elites | "
        f"Pool={len(pool)} (Train={len(train_pool)}, Test={len(test_pool)}) | "
        f"Matches: {len(train_matches)} train, {len(test_matches)} test"
    )

    # 2. Train Role-Scoped Co-Evolved MAP-Elites strictly on train_matches
    train_res = train_role_scoped_map_elites(
        train_matches=train_matches,
        phase1_evals_per_role=44,
        phase2_mutants_per_role=16,
        seed=2026,
    )

    W_elites = train_res["W_elites"]
    p1_arch = train_res["phase1_archives"]
    co_arch = train_res["co_archives"]
    g_arch = train_res["global_4x4_archive"]
    gp_arch = train_res["global_proxy_archive"]
    edges = train_res["role_grid_edges"]

    # Coverage metrics
    role_p1_filled = sum(len(p1_arch[k]) for k in range(6))
    role_co_filled = sum(len(co_arch[k]) for k in range(6))
    role_union_filled = sum(len(set(p1_arch[k].keys()) | set(co_arch[k].keys())) for k in range(6))
    global_filled = len(g_arch)
    global_proxy_filled = len(gp_arch)

    per_role_coverage = {}
    for k in range(6):
        best_p1 = max(p1_arch[k].values(), key=lambda x: x.get("full_fit", x["fit"]))
        best_co = max(co_arch[k].values(), key=lambda x: x["fit"])
        p1_sum = train_res["p1_verified_summary"][k]
        per_role_coverage[str(k)] = {
            "archetype": ARCHETYPE_NAMES[k],
            "phase1_cells_filled": len(p1_arch[k]),
            "phase1_total_cells": 9,
            "co_cells_filled": len(co_arch[k]),
            "union_cells_filled": len(set(p1_arch[k].keys()) | set(co_arch[k].keys())),
            "phase1_best_deep_fit": p1_sum["best_deep_fit"],
            "phase1_best_deep_wr": p1_sum["best_deep_wr"],
            "phase1_best_cell_fit": round(float(best_p1.get("full_fit", best_p1["fit"])), 4),
            "co_best_fast_fit": round(float(best_co["fit"]), 4),
            "co_best_fast_wr": round(float(best_co["win_rate"]), 4),
            "grid_edges": {
                "dist_edges": edges[k][0],
                "tact_edges": edges[k][1],
            },
        }

    save_path = DEFAULT_SAVE_PATH
    save_path.parent.mkdir(parents=True, exist_ok=True)

    role_archives_json = {
        str(k): {
            "archetype": ARCHETYPE_NAMES[k],
            "grid_edges": {
                "dist_edges": edges[k][0],
                "tact_edges": edges[k][1],
            },
            "phase1_cells": serialize_archive(p1_arch[k]),
            "phase2_co_cells": serialize_archive(co_arch[k]),
            "elite_genome": [round(float(x), 4) for x in W_elites[k]],
        }
        for k in range(6)
    }

    dial_shifts = []
    mean_shift = (W_elites - T.W_HAND).mean(axis=0)
    for i, nm in enumerate(T.DIAL_NAMES):
        dial_shifts.append({
            "dial": nm,
            "hand_avg": round(float(T.W_HAND[:, i].mean()), 3),
            "role_me_avg": round(float(W_elites[:, i].mean()), 3),
            "shift": round(float(mean_shift[i]), 3),
        })

    out_data = {
        "experiment": "exp1_role_scoped_co_evolved_map_elites",
        "selected_matrix": train_res["selected_label"],
        "counts": {
            "pool": len(pool),
            "train_creatures": len(train_pool),
            "test_creatures": len(test_pool),
            "train_matches": len(train_matches),
            "test_matches": len(test_matches),
            "test_games_per_opponent": 2 * len(test_matches),
        },
        "dial_names": list(T.DIAL_NAMES),
        "archetype_names": list(ARCHETYPE_NAMES),
        "W_elites": [[round(float(x), 4) for x in row] for row in W_elites],
        "W_phase1": [[round(float(x), 4) for x in row] for row in train_res["W_phase1"]],
        "W_phase2_co": [[round(float(x), 4) for x in row] for row in train_res["W_phase2_co"]],
        "dial_shifts": dial_shifts,
        "coverage": {
            "role_phase1_filled": role_p1_filled,
            "role_phase1_total": 54,
            "role_phase1_pct": round(role_p1_filled / 54.0, 4),
            "role_co_filled": role_co_filled,
            "role_co_total": 54,
            "role_co_pct": round(role_co_filled / 54.0, 4),
            "role_union_filled": role_union_filled,
            "role_union_total": 54,
            "role_union_pct": round(role_union_filled / 54.0, 4),
            "global_4x4_raw_filled": global_filled,
            "global_4x4_proxy_filled": global_proxy_filled,
            "global_4x4_total": 16,
            "global_4x4_raw_pct": round(global_filled / 16.0, 4),
            "global_4x4_proxy_pct": round(global_proxy_filled / 16.0, 4),
            "prior_uniform_4x4_filled": 9,
            "prior_uniform_4x4_total": 16,
            "per_role": per_role_coverage,
        },
        "role_archives": role_archives_json,
        "global_4x4_grid": serialize_archive(g_arch),
        "global_4x4_proxy_grid": serialize_archive(gp_arch),
        "train_progression": train_res["train_check"],
        "training_timing": train_res["timing"],
    }
    save_path.write_text(json.dumps(out_data, indent=2))

    # 3. Load via RoleMAPElitesBot.from_saved() and run held-out benchmark
    bot = RoleMAPElitesBot.from_saved(save_path)
    t_bench = time.perf_counter()
    bench_res = benchmark_on_test(bot, test_matches)
    bench_sec = round(time.perf_counter() - t_bench, 2)

    out_data["benchmark"] = bench_res
    out_data["benchmark_sec"] = bench_sec
    out_data["elapsed_sec"] = round(time.perf_counter() - t_start, 2)
    save_path.write_text(json.dumps(out_data, indent=2))

    print(f"\nSaved results to {save_path} | Total elapsed: {out_data['elapsed_sec']}s")


if __name__ == "__main__":
    main()
