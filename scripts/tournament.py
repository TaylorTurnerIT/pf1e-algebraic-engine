#!/usr/bin/env python3
"""
Multi-Model Pathfinder 1e Creature AI Tournament:
Compares 6 distinct, interpretable AI paradigms on real Bestiary 1-4 CR 4-7 creatures:
  1. Greedy-DPR          (naive VTT highest-damage baseline)
  2. Hand-Utility        (hand-authored Convex Archetype dials + INT/WIS cognitive mask)
  3. CMA-Utility         (CMA-ES evolved Convex Archetype dials on Train split -> Held-Out Test)
  4. MAP-Elites-Utility  (Quality-Diversity 4x4 behavioral archive matched to creature archetype)
  5. GOAP-2Step          (INT-gated 2-step symbolic tactical combo planner over Utility dials)
  6. Minimax-2Ply        (adversarial best-response lookahead, no INT handicap)

Evaluates:
  - Mirrored 6x6 round-robin win rates on unseen Bestiary squads
  - Exact zero-sum Nash Equilibrium via scipy.optimize.linprog
  - Archetype & Intelligence Lore Fidelity score (0-100)
  - Per-turn runtime latency (ms)
"""
import json
import math
import random
import time
from pathlib import Path
from typing import List, Tuple, Dict, Any
import numpy as np
from scipy.optimize import linprog

import sys
sys.path.insert(0, str(Path(__file__).parent))
import pf1_arena as arena

# ============================================================================
# 1. Interpretable 12-Dial Action Feature Extractor & Cognitive Mask
# ============================================================================

DIAL_NAMES = [
    "dmg", "kill", "focus", "aoe", "ctrl", "flank",
    "standoff", "aloft", "aoo_avoid", "survive", "engage", "charge_bold"
]

# Hand-authored 6x12 Archetype Dial Matrix (rows = Convex Archetypes 0..5)
# 0: Control/SLA Specialist, 1: Reach/Grapple Bruiser, 2: Apex Flying Boss,
# 3: Ranged Skirmisher, 4: Agile Low-HP Ambusher, 5: Mindless Tank/Hazard
W_HAND = np.array([
    # dmg  kill focus  aoe  ctrl flank stand aloft aoo  surv engag chrg
    [ 2.2, 2.0,  0.8,  3.2, 3.4,  0.6,  2.2,  1.6, 2.2,  1.8, -0.5, -1.0], # A0 Control/SLA
    [ 2.8, 2.2,  1.0,  1.6, 1.2,  1.2, -0.9,  0.2, 1.0,  0.5,  1.6,  0.6], # A1 Reach Bruiser
    [ 2.6, 2.2,  1.0,  3.6, 2.2,  0.8,  1.2,  1.8, 1.8,  1.0,  0.6,  0.3], # A2 Apex Flying Boss
    [ 2.6, 2.4,  1.2,  2.2, 1.8,  0.4,  2.6,  1.8, 2.4,  1.8, -0.8, -1.2], # A3 Ranged Skirmisher
    [ 2.6, 2.6,  1.4,  1.8, 1.8,  2.4,  1.0,  1.0, 2.0,  1.6,  0.8,  0.2], # A4 Agile Ambusher
    [ 3.0, 1.8,  0.6,  1.5, 1.2,  0.5, -1.4,  0.0, 0.3,  0.0,  1.8,  0.9], # A5 Mindless Tank
], dtype=float)

# Target (standoff_dist, non_melee_rate) per archetype for MAP-Elites niche matching
ARCH_BEHAVIOR_TARGETS = np.array([
    [3.8, 0.65],  # A0 Control / SLA
    [1.2, 0.10],  # A1 Reach Bruiser
    [2.8, 0.45],  # A2 Apex Flying Boss
    [4.4, 0.72],  # A3 Ranged Skirmisher
    [2.0, 0.25],  # A4 Agile Ambusher
    [1.0, 0.05],  # A5 Mindless Tank
], dtype=float)

def apply_cognitive_mask(dials: np.ndarray, spec: arena.CreatureSpec) -> np.ndarray:
    """Apply INT/WIS/Mindless cognitive profile cleanly over any 12-dial vector."""
    d = dials.copy()
    tier = spec.int_tier
    if spec.is_mindless or tier == 0:
        d[6] = min(d[6], -0.4)   # Never kites away
        d[8] *= 0.15             # Mostly ignores AoOs
        d[9] = 0.0               # Never retreats / total-defenses
        d[2] *= 0.4              # Minimal tactical focus fire
    elif tier == 1:  # Animal (INT 1-2)
        d[8] *= 0.45
        d[9] *= 0.55
        d[5] *= 0.6
    elif tier == 2:  # Instinctive (INT 3-7)
        d[8] *= 0.75
        d[9] *= 0.80
    elif tier >= 4:  # Genius (INT 14+)
        d[2] *= 1.15             # Sharp focus fire
        d[4] *= 1.15             # High value on disabling key threats
        d[8] *= 1.15             # Careful about AoOs
    return d

def action_features(unit: arena.UnitState, act: arena.Action, units: List[arena.UnitState], use_int_fog: bool = True) -> np.ndarray:
    """Compute the 12 readable Utility AI features for one candidate PF1e action."""
    f = np.zeros(12, dtype=float)
    enemies = [u for u in units if u.alive and u.team != unit.team]
    allies = [u for u in units if u.alive and u.team == unit.team and u.uid != unit.uid]
    if not enemies:
        return f

    target = next((u for u in enemies if u.uid == act.target_uid), None)
    dist_moved = arena.cheb_dist(unit.x, unit.y, act.dest[0], act.dest[1])

    # Direct expected damage + kill + focus fire
    ed = 0.0
    if act.kind == "full_melee" and target and unit.spec.melee_full:
        fl = arena.is_flanking(act.dest[0], act.dest[1], target, units, unit.team, unit.uid)
        ed = arena.expected_attack_dmg(unit, unit.spec.melee_full, target, is_flank=fl)
        if fl:
            f[5] = 1.5 if unit.spec.has_sneak else 1.0
    elif act.kind == "move_melee" and target and unit.spec.melee_single:
        fl = arena.is_flanking(act.dest[0], act.dest[1], target, units, unit.team, unit.uid)
        ed = arena.expected_attack_dmg(unit, (unit.spec.melee_single,), target, is_flank=fl)
        if fl:
            f[5] = 1.5 if unit.spec.has_sneak else 1.0
    elif act.kind == "charge" and target:
        entries = unit.spec.melee_full if (unit.spec.has_pounce and unit.spec.melee_full) else ((unit.spec.melee_single,) if unit.spec.melee_single else ())
        fl = arena.is_flanking(act.dest[0], act.dest[1], target, units, unit.team, unit.uid)
        ed = arena.expected_attack_dmg(unit, entries, target, atk_mod=2, is_flank=fl)
        f[11] = -1.0  # AC penalty indicator (positive charge_bold counteracts or favors it)
        if fl:
            f[5] = 1.0
    elif act.kind == "ranged" and target and unit.spec.ranged_full:
        entries = unit.spec.ranged_full if (dist_moved <= 1 and unit.debuff_turns == 0) else (unit.spec.ranged_single,)
        cov = arena.has_cover(act.dest[0], act.dest[1], target.x, target.y)
        ed = arena.expected_attack_dmg(unit, entries, target, cover=cov)

    if ed > 0 and target:
        f[0] = ed / 35.0
        hp_frac = target.hp / float(target.spec.hp)
        f[2] = 1.0 - hp_frac
        if ed >= target.hp:
            f[1] = 1.2
        elif ed >= 0.55 * target.hp:
            f[1] = 0.6 * (ed / float(target.hp))

    # AoE / Breath net value
    if act.kind == "aoe" and unit.spec.aoe_dmg > 0:
        cx, cy = act.aoe_center
        e_dmg = 0.0
        a_dmg = 0.0
        kills = 0.0
        for u in units:
            if not u.alive or u.uid == unit.uid:
                continue
            if arena.cheb_dist(u.x, u.y, cx, cy) <= 1:
                pf = arena.fail_save_prob(unit.spec.aoe_dc, u.spec.ref)
                exp_d = unit.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
                if u.team != unit.team:
                    e_dmg += exp_d
                    if exp_d >= u.hp:
                        kills += 1.0
                else:
                    a_dmg += exp_d
        f[3] = (e_dmg - 1.4 * a_dmg) / 35.0
        f[1] = max(f[1], min(1.5, kills * 0.9))

    # Control SLA value (with INT-gated weak-save perception!)
    if act.kind == "control" and target and unit.ctrl_left > 0:
        true_sv = getattr(target.spec, unit.spec.ctrl_save)
        if not use_int_fog or unit.spec.int_tier >= 4:
            perc_sv = true_sv
        elif unit.spec.int_tier == 3:
            perc_sv = 0.80 * true_sv + 0.20 * 5.0
        elif unit.spec.int_tier == 2:
            perc_sv = 0.45 * true_sv + 0.55 * 5.0
        else:
            perc_sv = 5.0  # Mindless / Animal cannot read enemy saves
        pf = arena.fail_save_prob(unit.spec.ctrl_dc, int(round(perc_sv)))
        # Value scaling: disabling a high-HP unbroken high-DPR enemy is huge
        target_threat = 1.0 + (target.hp / float(target.spec.hp)) * 0.6
        if target.spec.melee_full and len(target.spec.melee_full) >= 2:
            target_threat += 0.35
        f[4] = pf * target_threat

    # Positioning: standoff, aloft, AoO risk, survival, melee engagement
    min_ed = min(arena.cheb_dist(act.dest[0], act.dest[1], e.x, e.y) for e in enemies)
    f[6] = min(min_ed, 6) / 6.0
    f[7] = 1.0 if act.aloft else 0.0
    f[8] = -float(act.provokes_aoo)

    my_wound = 1.0 - (unit.hp / float(unit.spec.hp))
    threats_at_dest = sum(
        1 for e in enemies
        if arena.cheb_dist(e.x, e.y, act.dest[0], act.dest[1]) <= e.spec.reach_sq and (e.aloft == act.aloft)
    )
    safety = (0.6 if act.kind == "defend" else 0.0) + (0.45 if act.kind == "disengage" else 0.0) + 0.35 * f[6] + 0.35 * f[7] - 0.45 * threats_at_dest
    f[9] = my_wound * safety

    # Engaging enemy backliners / threatening enemies in melee
    engage_val = 0.0
    if not act.aloft and unit.spec.melee_single:
        for e in enemies:
            if arena.cheb_dist(act.dest[0], act.dest[1], e.x, e.y) <= unit.spec.reach_sq and not e.aloft:
                engage_val += 0.5 + (0.5 if (e.spec.ranged_full or e.spec.ctrl_uses > 0) else 0.0)
    f[10] = min(1.5, engage_val)

    return f

# ============================================================================
# 2. Six Distinct Competing AI Models
# ============================================================================

class GreedyDPRBot:
    name = "Greedy-DPR"
    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        best_a = acts[0]
        best_s = -1e9
        enemies = [u for u in units if u.alive and u.team != unit.team]
        for a in acts:
            f = action_features(unit, a, units, use_int_fog=True)
            min_d = min((arena.cheb_dist(a.dest[0], a.dest[1], e.x, e.y) for e in enemies), default=0)
            # Pure immediate damage, tie-break by getting closer
            sc = f[0] + f[3] - 0.04 * min_d + (0.01 if a.kind == "charge" else 0.0)
            if sc > best_s:
                best_s = sc
                best_a = a
        return best_a

class ArchetypeUtilityBot:
    def __init__(self, W_matrix: np.ndarray, name: str = "Hand-Utility"):
        self.W = np.array(W_matrix, dtype=float)
        self.name = name

    def get_dials(self, spec: arena.CreatureSpec) -> np.ndarray:
        w_blend = np.array(spec.arch_w, dtype=float) @ self.W
        return apply_cognitive_mask(w_blend, spec)

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        dials = self.get_dials(unit.spec)
        best_a = acts[0]
        best_s = -1e9
        for a in acts:
            sc = float(dials @ action_features(unit, a, units, use_int_fog=True))
            if sc > best_s:
                best_s = sc
                best_a = a
        return best_a

class MAPElitesArchiveBot:
    """Selects and blends elite 12-dial genomes from a 4x4 Quality-Diversity behavioral archive."""
    name = "MAP-Elites-Utility"
    def __init__(self, archive_genomes: Dict[Tuple[int, int], np.ndarray], grid_centers: Tuple[np.ndarray, np.ndarray]):
        self.archive = archive_genomes
        self.dist_bins, self.spec_bins = grid_centers

    def get_dials(self, spec: arena.CreatureSpec) -> np.ndarray:
        # Target behavior coordinate from creature's Convex Archetype blend
        tgt = np.array(spec.arch_w, dtype=float) @ ARCH_BEHAVIOR_TARGETS
        # Soft inverse-distance blend over populated archive cells (top-3 closest niches)
        scored = []
        for (i, j), genome in self.archive.items():
            cx = self.dist_bins[i]
            cy = self.spec_bins[j]
            d = math.hypot((cx - tgt[0]) / 2.0, (cy - tgt[1]) / 0.35)
            scored.append((d, genome))
        scored.sort(key=lambda x: x[0])
        top = scored[:3]
        ws = np.array([math.exp(-1.5 * d) for d, _ in top])
        ws /= ws.sum()
        dials = sum(w * g for w, (_, g) in zip(ws, top))
        return apply_cognitive_mask(dials, spec)

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        dials = self.get_dials(unit.spec)
        best_a = acts[0]
        best_s = -1e9
        for a in acts:
            sc = float(dials @ action_features(unit, a, units, use_int_fog=True))
            if sc > best_s:
                best_s = sc
                best_a = a
        return best_a

class GOAP2StepBot:
    """INT-gated 2-step symbolic tactical combo planner layered over Hand-Utility dials."""
    name = "GOAP-2Step"
    def __init__(self, base_W: np.ndarray, gamma: float = 0.55):
        self.base = ArchetypeUtilityBot(base_W, "GOAP-Base")
        self.gamma = gamma

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        dials = self.base.get_dials(unit.spec)
        scored = [(float(dials @ action_features(unit, a, units, use_int_fog=True)), a) for a in acts]
        scored.sort(key=lambda x: -x[0])

        # Low-INT creatures (< 8) stay 1-step (faithful to cognitive profile)
        if unit.spec.int_tier < 3 or len(scored) <= 1:
            return scored[0][1]

        # Tactical/Genius creatures run 2-step beam search over top-5 actions
        best_a = scored[0][1]
        best_val = -1e9
        for s1, a1 in scored[:5]:
            nxt = arena.expected_state_after_action(unit, a1, units)
            me2 = next(u for u in nxt if u.uid == unit.uid)
            if not me2.alive:
                val = s1 - 8.0
            else:
                acts2 = arena.generate_actions(me2, nxt)
                s2 = max(float(dials @ action_features(me2, a2, nxt, use_int_fog=True)) for a2 in acts2)
                val = s1 + self.gamma * s2
            if val > best_val:
                best_val = val
                best_a = a1
        return best_a

class SquadUtilityBot:
    """
    Zero-lookahead (~0.08 ms) Convex Archetype Utility AI enhanced with two simple rules:
      1. Shared Squad Focus Target (for INT >= 8 allies): prioritizes killing the team's best focus target.
      2. Explicit Lethal-Threat Awareness: penalizes ending in melee of an unbroken bruiser when wounded,
         and penalizes passive Disengage/Defend when an enemy can be damaged or finished.
    """
    name = "Squad-Utility"
    def __init__(self, W_matrix: np.ndarray):
        self.W = np.array(W_matrix, dtype=float)

    def _squad_focus_uid(self, unit: arena.UnitState, units: List[arena.UnitState]) -> int:
        enemies = [u for u in units if u.alive and u.team != unit.team]
        if not enemies:
            return -1
        # Prioritize enemy with lowest remaining HP / highest threat-to-HP ratio (action-economy elimination)
        def score_e(e: arena.UnitState) -> float:
            dpr_est = sum(a.dmg for a in e.spec.melee_full) if e.spec.melee_full else (e.spec.aoe_dmg or 15.0)
            return (dpr_est / max(8.0, float(e.hp))) + (0.6 if e.hp < 0.5 * e.spec.hp else 0.0)
        return max(enemies, key=score_e).uid

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        w_blend = np.array(unit.spec.arch_w, dtype=float) @ self.W
        dials = apply_cognitive_mask(w_blend, unit.spec)
        focus_uid = self._squad_focus_uid(unit, units) if unit.spec.int_tier >= 3 else -1

        best_a = acts[0]
        best_s = -1e9
        for a in acts:
            f = action_features(unit, a, units, use_int_fog=True)
            sc = float(dials @ f)
            # Squad focus-fire coordination bonus for tactical/genius creatures
            if focus_uid != -1 and a.target_uid == focus_uid and a.kind in ("full_melee", "move_melee", "charge", "ranged"):
                sc += 1.35
            # Anti-passivity rule: do not waste turns on pure Defend/Disengage unless critically wounded (<30% HP)
            if a.kind in ("defend", "disengage") and (unit.hp / float(unit.spec.hp)) > 0.30:
                sc -= 2.2
            # Reward killing blow strongly (PF1e action-economy rule)
            if f[1] >= 1.1:
                sc += 2.0
            if sc > best_s:
                best_s = sc
                best_a = a
        return best_a

class CognitiveHybridBot:
    """
    INT-tiered multi-paradigm architecture: a creature's Intelligence literally picks its solver!
      - Mindless / Animal (INT <= 2) : 1-step Hand-Utility (impulsive, relentless, fast)
      - Instinctive (INT 3-7)        : 1-step CMA-Utility (learned pragmatic combat)
      - Tactical (INT 8-13)          : GOAP-2Step (2-turn combo planning + squad focus)
      - Genius (INT 14+)             : Minimax-2Ply (adversarial counter-response foresight)
    """
    name = "Cognitive-Hybrid"
    def __init__(self, hand_bot, cma_bot, squad_bot, goap_bot, minimax_bot):
        self.hand = hand_bot
        self.cma = cma_bot
        self.squad = squad_bot
        self.goap = goap_bot
        self.minimax = minimax_bot

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        t = unit.spec.int_tier
        if t <= 1:
            return self.hand.choose_action(unit, units)
        elif t == 2:
            return self.cma.choose_action(unit, units)
        elif t == 3:
            return self.goap.choose_action(unit, units)
        else:
            return self.minimax.choose_action(unit, units)

def board_eval(units: List[arena.UnitState], my_team: int) -> float:
    """Exact tactical state evaluation for adversarial Minimax-2Ply."""
    my_hp = 0.0
    my_max = 0.0
    en_hp = 0.0
    en_max = 0.0
    my_alive = 0
    en_alive = 0
    en_debuff = 0.0
    my_debuff = 0.0
    for u in units:
        if u.team == my_team:
            my_hp += u.hp
            my_max += u.spec.hp
            if u.alive:
                my_alive += 1
                if u.debuff_turns > 0:
                    my_debuff += 1.0
        else:
            en_hp += u.hp
            en_max += u.spec.hp
            if u.alive:
                en_alive += 1
                if u.debuff_turns > 0:
                    en_debuff += 1.0
    hp_diff = (my_hp / max(1.0, my_max)) - (en_hp / max(1.0, en_max))
    alive_diff = (my_alive - en_alive) / 3.0
    debuff_diff = (en_debuff - my_debuff) / 3.0
    return 3.0 * hp_diff + 1.4 * alive_diff + 0.45 * debuff_diff

class Minimax2PlyBot:
    """Adversarial 2-ply best-response planner (no INT handicap: pure rational minimax)."""
    name = "Minimax-2Ply"
    def __init__(self, pre_W: np.ndarray):
        self.pre = ArchetypeUtilityBot(pre_W, "Pre")

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        acts = arena.generate_actions(unit, units)
        # Fast pre-ordering without INT fog to select top-5 candidate actions
        pre_dials = np.array(unit.spec.arch_w) @ self.pre.W
        scored = [(float(pre_dials @ action_features(unit, a, units, use_int_fog=False)), a) for a in acts]
        scored.sort(key=lambda x: -x[0])

        best_a = scored[0][1]
        best_val = -1e9
        for s1, a1 in scored[:5]:
            s_after_me = arena.expected_state_after_action(unit, a1, units)
            enemies = [u for u in s_after_me if u.alive and u.team != unit.team]
            if not enemies:
                return a1  # Instant winning move!
            # Pick most threatening enemy (closest alive enemy with highest HP) to respond
            responder = max(enemies, key=lambda e: (e.hp / e.spec.hp) - 0.08 * arena.cheb_dist(e.x, e.y, a1.dest[0], a1.dest[1]))
            e_acts = arena.generate_actions(responder, s_after_me)
            # Pre-rank enemy's top-4 responses by raw threat
            e_dials = np.array(responder.spec.arch_w) @ self.pre.W
            e_scored = [(float(e_dials @ action_features(responder, ea, s_after_me, use_int_fog=False)), ea) for ea in e_acts]
            e_scored.sort(key=lambda x: -x[0])

            worst_for_me = 1e9
            for _, ea in e_scored[:4]:
                s_after_en = arena.expected_state_after_action(responder, ea, s_after_me)
                v = board_eval(s_after_en, unit.team) + 0.06 * s1
                if v < worst_for_me:
                    worst_for_me = v
            if worst_for_me > best_val:
                best_val = worst_for_me
                best_a = a1
        return best_a

# ============================================================================
# 3. Parametrization & CMA-ES Training (36 Compact Interpretable Parameters)
# ============================================================================

def unpack_36_params(theta: np.ndarray) -> np.ndarray:
    """
    Map 36 compact parameters -> 6x12 Archetype Dial Matrix anchored around W_HAND:
      theta[0:12]  : global delta across all 12 dials
      theta[12:36] : 6 archetypes x 4 axis deltas:
                     axis 0 -> standoff & aloft (dials 6, 7)
                     axis 1 -> aoe & ctrl (dials 3, 4)
                     axis 2 -> flank & engage (dials 5, 10)
                     axis 3 -> survive & -charge_bold (dials 9, -11)
    """
    W = W_HAND.copy() + theta[:12][None, :]
    offsets = theta[12:].reshape(6, 4)
    for k in range(6):
        W[k, 6] += offsets[k, 0]
        W[k, 7] += 0.6 * offsets[k, 0]
        W[k, 3] += offsets[k, 1]
        W[k, 4] += offsets[k, 1]
        W[k, 5] += offsets[k, 2]
        W[k, 10] += offsets[k, 2]
        W[k, 9] += offsets[k, 3]
        W[k, 11] -= 0.6 * offsets[k, 3]
    return W

def train_cma_es(train_matches, sparring_bots, generations=32, pop_size=14, seed=42):
    """Genuine CMA-ES over 36 interpretable archetype parameters on Training Bestiary split."""
    rng = np.random.default_rng(seed)
    dim = 36
    mean = np.zeros(dim)
    sigma = 0.55
    mu = pop_size // 2
    weights = np.log(mu + 0.5) - np.log(np.arange(1, mu + 1))
    weights /= weights.sum()
    mueff = 1.0 / np.sum(weights ** 2)

    cc = (4 + mueff / dim) / (dim + 4 + 2 * mueff / dim)
    cs = (mueff + 2) / (dim + mueff + 5)
    c1 = 2 / ((dim + 1.3) ** 2 + mueff)
    cmu = min(1 - c1, 2 * (mueff - 2 + 1 / mueff) / ((dim + 2) ** 2 + mueff))
    damps = 1 + 2 * max(0.0, math.sqrt((mueff - 1) / (dim + 1)) - 1) + cs
    chiN = math.sqrt(dim) * (1 - 1 / (4 * dim) + 1 / (21 * dim * dim))

    pc = np.zeros(dim)
    ps = np.zeros(dim)
    C = np.eye(dim)

    best_theta = mean.copy()
    best_fit = -1e9
    history = []

    for gen in range(generations):
        eigvals, eigvecs = np.linalg.eigh(C)
        eigvals = np.maximum(eigvals, 1e-8)
        B = eigvecs
        D = np.sqrt(eigvals)
        invsqrtC = B @ np.diag(1.0 / D) @ B.T

        # Sample deterministic minibatch of 14 training matches per generation (mirrored = 28 games)
        batch_idx = [(gen * 7 + k) % len(train_matches) for k in range(14)]
        cands = []
        fits = []
        for p in range(pop_size):
            z = rng.standard_normal(dim)
            x = mean + sigma * (B @ (D * z))
            bot = ArchetypeUtilityBot(unpack_36_params(x), "CMA-Cand")
            score_sum = 0.0
            hp_diff_sum = 0.0
            n_games = 0
            for bi, m_idx in enumerate(batch_idx):
                sq0, sq1, mseed = train_matches[m_idx]
                opp = sparring_bots[bi % len(sparring_bots)]
                r1 = arena.run_battle(sq0, sq1, bot, opp, seed=mseed)
                r2 = arena.run_battle(sq0, sq1, opp, bot, seed=mseed)
                score_sum += r1["score0"] + (1.0 - r2["score0"])
                hp_diff_sum += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
                n_games += 2
            # Smooth fitness: win rate + small HP-margin tiebreaker - tiny L2 reg to prevent wild weights
            fit = (score_sum / n_games) + 0.15 * (hp_diff_sum / n_games) - 0.004 * float(np.mean(x ** 2))
            cands.append(x)
            fits.append(fit)

        order = np.argsort(fits)[::-1]
        if fits[order[0]] > best_fit:
            best_fit = fits[order[0]]
            best_theta = cands[order[0]].copy()
        history.append({"gen": gen, "best_fit": round(float(fits[order[0]]), 4), "mean_fit": round(float(np.mean(fits)), 4), "sigma": round(float(sigma), 3)})

        old_mean = mean.copy()
        mean = sum(weights[i] * cands[order[i]] for i in range(mu))
        y_w = (mean - old_mean) / sigma
        ps = (1 - cs) * ps + math.sqrt(cs * (2 - cs) * mueff) * (invsqrtC @ y_w)
        hsig = int(np.linalg.norm(ps) / math.sqrt(1 - (1 - cs) ** (2 * (gen + 1))) < (1.4 + 2 / (dim + 1)) * chiN)
        pc = (1 - cc) * pc + hsig * math.sqrt(cc * (2 - cc) * mueff) * y_w

        rank_mu = sum(weights[i] * np.outer((cands[order[i]] - old_mean) / sigma, (cands[order[i]] - old_mean) / sigma) for i in range(mu))
        C = (1 - c1 - cmu) * C + c1 * (np.outer(pc, pc) + (1 - hsig) * cc * (2 - cc) * C) + cmu * rank_mu
        C = 0.5 * (C + C.T)
        sigma *= math.exp((cs / damps) * (np.linalg.norm(ps) / chiN - 1))
        sigma = float(np.clip(sigma, 0.08, 1.5))

    return unpack_36_params(best_theta), history

# ============================================================================
# 4. MAP-Elites Quality-Diversity Training (4x4 Behavioral Niche Grid)
# ============================================================================

def train_map_elites(train_matches, sparring_bot, n_evals=140, seed=99):
    """Illuminate a 4x4 grid of (standoff_distance, non_melee_action_rate) over 12-dial genomes."""
    rng = np.random.default_rng(seed)
    dist_edges = np.array([1.4, 2.3, 3.3])        # 4 bins: <1.4, 1.4-2.3, 2.3-3.3, >3.3
    spec_edges = np.array([0.16, 0.34, 0.55])     # 4 bins: <0.16, 0.16-0.34, 0.34-0.55, >0.55
    dist_centers = np.array([1.0, 1.85, 2.8, 4.1])
    spec_centers = np.array([0.08, 0.25, 0.44, 0.70])

    archive_genome: Dict[Tuple[int, int], np.ndarray] = {}
    archive_fit: Dict[Tuple[int, int], float] = {}

    eval_subset = train_matches[:10]  # 10 mirrored pairs = 20 games per genome

    for step in range(n_evals):
        if step < 6:
            # Seed with the 6 hand-authored archetype rows first
            g = W_HAND[step].copy()
        elif step < 28 or not archive_genome:
            base = W_HAND[step % 6]
            g = base + rng.normal(0, 0.9, size=12)
        else:
            parent = archive_genome[random.Random(seed + step).choice(list(archive_genome.keys()))]
            g = parent + rng.normal(0, 0.45, size=12)

        # Evaluate this uniform 12-dial genome across diverse training squads
        uniform_W = np.tile(g, (6, 1))
        bot = ArchetypeUtilityBot(uniform_W, "ME-Cand")
        sc_sum = 0.0
        hp_sum = 0.0
        dist_sum = 0.0
        non_melee = 0
        total_turns = 0
        for sq0, sq1, mseed in eval_subset:
            r1 = arena.run_battle(sq0, sq1, bot, sparring_bot, seed=mseed, track_telemetry=True)
            r2 = arena.run_battle(sq0, sq1, sparring_bot, bot, seed=mseed, track_telemetry=True)
            sc_sum += r1["score0"] + (1.0 - r2["score0"])
            hp_sum += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
            for t in (r1["tel0"], r2["tel1"]):
                total_turns += t["turns"]
                dist_sum += sum(t["arch_dist_sum"])
                non_melee += t["aoe_uses"] + t["ctrl_uses"]
                # Count ranged-capable distance behavior implicitly through standoff + special uses
        fit = (sc_sum / (2 * len(eval_subset))) + 0.15 * (hp_sum / (2 * len(eval_subset)))
        avg_dist = dist_sum / max(1, total_turns)
        # Also include dial inclination toward standoff/ranged/ctrl as behavior proxy when units have spells
        spec_rate = (non_melee / max(1, total_turns)) + 0.18 * (1.0 / (1.0 + math.exp(-0.7 * (g[3] + g[4] - 2.5))))
        bi = int(np.digitize(avg_dist, dist_edges))
        bj = int(np.digitize(spec_rate, spec_edges))
        cell = (bi, bj)
        if cell not in archive_fit or fit > archive_fit[cell]:
            archive_fit[cell] = fit
            archive_genome[cell] = g.copy()

    return archive_genome, archive_fit, (dist_centers, spec_centers)

# ============================================================================
# 5. Lore Fidelity Scorer & Exact Minimax LP Equilibrium Solver
# ============================================================================

def compute_lore_fidelity(tel: dict) -> Dict[str, float]:
    """Compute transparent 0-100 Archetype & Intelligence Lore Fidelity score from battle telemetry."""
    # 1. Archetype Distance Separation: Skirmishers(A3) & Controllers(A0) vs Bruisers(A1) & Mindless(A5)
    kiter_turns = tel["arch_turns"][0] + tel["arch_turns"][3]
    melee_turns = tel["arch_turns"][1] + tel["arch_turns"][5]
    kiter_d = (tel["arch_dist_sum"][0] + tel["arch_dist_sum"][3]) / max(1, kiter_turns)
    melee_d = (tel["arch_dist_sum"][1] + tel["arch_dist_sum"][5]) / max(1, melee_turns)
    dist_gap = kiter_d - melee_d
    s_dist = 25.0 * max(0.0, min(1.0, dist_gap / 1.8))

    # 2. Mindless Relentlessness (INT — creatures advance & melee rather than kiting)
    mindless_rate = tel["mindless_advance"] / max(1, tel["mindless_turns"])
    s_mindless = 25.0 * max(0.0, min(1.0, mindless_rate / 0.85))

    # 3. INT-Scaled Weak-Save Reading
    smart_rate = tel["smart_weak_save_hits"] / max(1, tel["smart_ctrl_total"])
    dumb_rate = tel["dumb_weak_save_hits"] / max(1, tel["dumb_ctrl_total"])
    ctrl_presence = min(1.0, (tel["smart_ctrl_total"] + tel["dumb_ctrl_total"]) / max(1.0, 0.04 * tel["turns"]))
    # Rewards both smart creatures targeting weak saves AND keeping a realistic gap above dumb creatures
    int_gap_score = max(0.0, min(1.0, (smart_rate - dumb_rate + 0.05) / 0.30))
    s_int = 25.0 * ctrl_presence * (0.55 * smart_rate + 0.45 * int_gap_score)

    # 4. Tactical Signature Discipline (AoO avoidance + Flanking + AoE/Control utilization)
    aoo_rate = tel["aoos_taken"] / max(1, tel["turns"])
    flank_rate = tel["flanks"] / max(1, tel["turns"])
    spec_rate = (tel["aoe_uses"] + tel["ctrl_uses"]) / max(1, tel["turns"])
    s_disc = 25.0 * (
        0.45 * max(0.0, min(1.0, 1.0 - aoo_rate / 0.25))
        + 0.25 * min(1.0, flank_rate / 0.14)
        + 0.30 * min(1.0, spec_rate / 0.18)
    )

    return {
        "total": round(s_dist + s_mindless + s_int + s_disc, 1),
        "dist_sep": round(s_dist, 1),
        "kiter_dist": round(kiter_d, 2),
        "melee_dist": round(melee_d, 2),
        "mindless": round(s_mindless, 1),
        "mindless_rate": round(mindless_rate, 3),
        "int_save": round(s_int, 1),
        "smart_weak_rate": round(smart_rate, 3),
        "dumb_weak_rate": round(dumb_rate, 3),
        "tactical_disc": round(s_disc, 1),
        "aoo_rate": round(aoo_rate, 3),
        "flank_rate": round(flank_rate, 3),
        "spec_rate": round(spec_rate, 3),
    }

def solve_minimax_lp(win_matrix: np.ndarray) -> Tuple[np.ndarray, float]:
    """
    Solve exact zero-sum Nash equilibrium for symmetric win-rate matrix W (W[i,j] in [0,1], W[i,j]+W[j,i]=1).
    Returns (equilibrium_probs, game_value_minus_half).
    """
    n = win_matrix.shape[0]
    # Shift payoff to strictly positive M = W + 1.0 so v > 0; maximize v s.t. M^T p >= v*1, sum(p)=1, p>=0
    M = win_matrix + 1.0
    # Variables x = [p_0, ..., p_{n-1}, v]; minimize -v
    c = np.zeros(n + 1)
    c[-1] = -1.0
    # -M^T p + v <= 0
    A_ub = np.hstack([-M.T, np.ones((n, 1))])
    b_ub = np.zeros(n)
    A_eq = np.zeros((1, n + 1))
    A_eq[0, :n] = 1.0
    b_eq = np.array([1.0])
    bounds = [(0.0, 1.0)] * n + [(None, None)]
    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    p = np.maximum(0.0, res.x[:n])
    p /= p.sum()
    return p, float(res.x[-1] - 1.5)

# ============================================================================
# 6. Main Experiment Runner
# ============================================================================

def build_stratified_splits(pool: List[arena.CreatureSpec], seed=123):
    rng = random.Random(seed)
    by_arch = {k: [] for k in range(6)}
    for sp in pool:
        by_arch[sp.dom_arch].append(sp)
    train_pool, test_pool = [], []
    for k in range(6):
        lst = by_arch[k]
        rng.shuffle(lst)
        mid = len(lst) // 2
        train_pool.extend(lst[:mid])
        test_pool.extend(lst[mid:])
    return train_pool, test_pool

def sample_balanced_matches(pool: List[arena.CreatureSpec], n_matches: int, seed: int):
    """Sample 3v3 mixed-archetype encounters matched tightly on total CR (+/- 1 CR)."""
    rng = random.Random(seed)
    by_arch = {k: [c for c in pool if c.dom_arch == k] for k in range(6)}
    matches = []
    for m in range(n_matches):
        for _ in range(40):
            # Pick 3 distinct archetypes per squad so every fight has genuine tactical interplay
            a0 = rng.sample(range(6), 3)
            a1 = rng.sample(range(6), 3)
            sq0 = [rng.choice(by_arch[a]) for a in a0]
            sq1 = [rng.choice(by_arch[a]) for a in a1]
            if abs(sum(c.cr for c in sq0) - sum(c.cr for c in sq1)) <= 1.0:
                matches.append((sq0, sq1, seed * 1000 + m))
                break
    return matches

def merge_telemetry(dst: dict, src: dict):
    for k in ("turns", "aoos_taken", "flanks", "aoe_uses", "ctrl_uses",
              "smart_weak_save_hits", "smart_ctrl_total", "dumb_weak_save_hits",
              "dumb_ctrl_total", "mindless_advance", "mindless_turns"):
        dst[k] += src[k]
    for i in range(6):
        dst["arch_dist_sum"][i] += src["arch_dist_sum"][i]
        dst["arch_turns"][i] += src["arch_turns"][i]

def main():
    t_start = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    train_pool, test_pool = build_stratified_splits(pool, seed=2026)
    train_matches = sample_balanced_matches(train_pool, n_matches=60, seed=101)
    test_matches = sample_balanced_matches(test_pool, n_matches=30, seed=202)
    print(f"Pool: {len(pool)} creatures -> Train={len(train_pool)} (unseen at test), Test={len(test_pool)}")
    print(f"Matches: {len(train_matches)} train pairs, {len(test_matches)} held-out test pairs (mirrored = {2*len(test_matches)} games per pair)")

    # Base models
    greedy_bot = GreedyDPRBot()
    hand_bot = ArchetypeUtilityBot(W_HAND, "Hand-Utility")
    squad_bot = SquadUtilityBot(W_HAND)
    goap_bot = GOAP2StepBot(W_HAND, gamma=0.55)
    minimax_bot = Minimax2PlyBot(W_HAND)

    # 1. Train CMA-ES Archetype Utility AI on Train split ONLY against diverse sparring opponents
    print("\n[1/3] Training CMA-ES Archetype Utility AI (30 gens x 14 pop, 36 params vs Greedy+Hand+Squad)...")
    t0 = time.perf_counter()
    W_cma, cma_hist = train_cma_es(train_matches, [greedy_bot, hand_bot, squad_bot], generations=30, pop_size=14, seed=42)
    print(f"      Done in {time.perf_counter() - t0:.1f}s | Gen 0 fit={cma_hist[0]['best_fit']:.3f} -> Best fit={max(h['best_fit'] for h in cma_hist):.3f}")
    cma_bot = ArchetypeUtilityBot(W_cma, "CMA-Utility")

    # 2. Train MAP-Elites Behavioral Archive on Train split ONLY
    print("[2/3] Illuminating MAP-Elites 4x4 Behavioral Archive (140 evals)...")
    t0 = time.perf_counter()
    me_archive, me_fits, me_centers = train_map_elites(train_matches, hand_bot, n_evals=140, seed=99)
    print(f"      Done in {time.perf_counter() - t0:.1f}s | Populated {len(me_archive)}/16 behavioral cells | Best cell fit={max(me_fits.values()):.3f}")
    me_bot = MAPElitesArchiveBot(me_archive, me_centers)

    # 3. Tiered Cognitive Hybrid (uses CMA + GOAP + Minimax gated by creature INT)
    hybrid_bot = CognitiveHybridBot(hand_bot, cma_bot, squad_bot, goap_bot, minimax_bot)

    models = [greedy_bot, hand_bot, cma_bot, me_bot, squad_bot, goap_bot, hybrid_bot, minimax_bot]
    names = [m.name for m in models]
    n_m = len(models)

    # 4. Run Full Mirrored 8x8 Round-Robin Tournament on Held-Out Unseen Bestiary Squads!
    print(f"\n[3/3] Running Held-Out 8x8 Mirrored Round-Robin ({n_m*(n_m-1)//2} pairs x {2*len(test_matches)} games = {n_m*(n_m-1)*len(test_matches)} battles)...")
    win_mat = np.full((n_m, n_m), 0.5)
    hp_mat = np.zeros((n_m, n_m))
    tels = [arena.make_telemetry() for _ in range(n_m)]
    turn_times = [0.0] * n_m
    turn_counts = [0] * n_m

    class TimedWrapper:
        def __init__(self, inner, idx):
            self.inner = inner
            self.idx = idx
        def choose_action(self, u, units):
            t_a = time.perf_counter()
            act = self.inner.choose_action(u, units)
            turn_times[self.idx] += (time.perf_counter() - t_a) * 1000.0
            turn_counts[self.idx] += 1
            return act

    wrapped = [TimedWrapper(m, i) for i, m in enumerate(models)]

    for i in range(n_m):
        for j in range(i + 1, n_m):
            wins_i = 0.0
            hp_diff_i = 0.0
            total_g = 0
            for sq0, sq1, mseed in test_matches:
                # Mirrored pair: (i controls sq0 vs j controls sq1) AND (j controls sq0 vs i controls sq1)
                r1 = arena.run_battle(sq0, sq1, wrapped[i], wrapped[j], seed=mseed, track_telemetry=True)
                r2 = arena.run_battle(sq0, sq1, wrapped[j], wrapped[i], seed=mseed, track_telemetry=True)
                wins_i += r1["score0"] + (1.0 - r2["score0"])
                hp_diff_i += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
                total_g += 2
                merge_telemetry(tels[i], r1["tel0"])
                merge_telemetry(tels[i], r2["tel1"])
                merge_telemetry(tels[j], r1["tel1"])
                merge_telemetry(tels[j], r2["tel0"])
            wr = wins_i / total_g
            win_mat[i, j] = wr
            win_mat[j, i] = 1.0 - wr
            hp_mat[i, j] = hp_diff_i / total_g
            hp_mat[j, i] = -hp_diff_i / total_g
            print(f"  {names[i]:19s} vs {names[j]:19s}: {wr*100:5.1f}%  (avg HP diff {hp_diff_i/total_g:+.1%})")

    # Solve Exact Minimax LP Nash Equilibrium
    nash_p, _ = solve_minimax_lp(win_mat)

    # Compute overall averages, Lore Fidelity, and Latency
    model_stats = []
    print("\n=== HELD-OUT TOURNAMENT STANDINGS (UNSEEN BESTIARY 1-4 SQUADS) ===")
    print(f"{'Model':20s} | {'Avg Win%':8s} | {'vs Greedy':9s} | {'Nash LP%':8s} | {'Lore /100':9s} | {'ms/turn':7s}")
    print("-" * 78)
    for i, nm in enumerate(names):
        avg_wr = float(np.mean([win_mat[i, j] for j in range(n_m) if j != i]))
        vs_greedy = float(win_mat[i, 0])
        lore = compute_lore_fidelity(tels[i])
        ms_per_turn = turn_times[i] / max(1, turn_counts[i])
        st = {
            "name": nm,
            "avg_win_rate": round(avg_wr, 4),
            "vs_greedy": round(vs_greedy, 4),
            "nash_prob": round(float(nash_p[i]), 4),
            "lore": lore,
            "ms_per_turn": round(ms_per_turn, 4),
        }
        model_stats.append(st)
        print(f"{nm:20s} | {avg_wr*100:7.1f}% | {vs_greedy*100:8.1f}% | {nash_p[i]*100:7.1f}% | {lore['total']:8.1f}  | {ms_per_turn:6.3f}")

    # Inspect what CMA-ES actually learned (interpretable dial shifts!)
    delta_W = W_cma - W_HAND
    mean_shift = delta_W.mean(axis=0)
    print("\n=== WHAT CMA-ES LEARNED (MEAN DIAL SHIFT FROM HAND-AUTHORED WEIGHTS) ===")
    for nm, val in sorted(zip(DIAL_NAMES, mean_shift), key=lambda x: -abs(x[1])):
        print(f"  {nm:14s}: {val:+.3f}  (hand avg {W_HAND[:, DIAL_NAMES.index(nm)].mean():+.2f} -> cma avg {W_cma[:, DIAL_NAMES.index(nm)].mean():+.2f})")

    # Inspect Lore Telemetry breakdown
    print("\n=== LORE FIDELITY BREAKDOWN ===")
    for st in model_stats:
        l = st["lore"]
        print(
            f"  {st['name']:19s}: total={l['total']:5.1f} | kiter_d={l['kiter_dist']:.2f} vs melee_d={l['melee_dist']:.2f} | "
            f"mindless_adv={l['mindless_rate']:.0%} | smart_weak_sv={l['smart_weak_rate']:.0%} vs dumb={l['dumb_weak_rate']:.0%} | "
            f"AoO={l['aoo_rate']:.2f}/t flank={l['flank_rate']:.2f}/t spec={l['spec_rate']:.2f}/t"
        )

    # Save full experiment results
    out = {
        "counts": {
            "pool": len(pool),
            "train_creatures": len(train_pool),
            "test_creatures": len(test_pool),
            "test_games_per_pair": 2 * len(test_matches),
            "total_tournament_games": n_m * (n_m - 1) * len(test_matches),
        },
        "models": names,
        "win_matrix": [[round(float(x), 4) for x in row] for row in win_mat],
        "hp_matrix": [[round(float(x), 4) for x in row] for row in hp_mat],
        "model_stats": model_stats,
        "cma_history": cma_hist,
        "cma_dial_shifts": [{"dial": nm, "hand": round(float(W_HAND[:, i].mean()), 3), "cma": round(float(W_cma[:, i].mean()), 3), "shift": round(float(mean_shift[i]), 3)} for i, nm in enumerate(DIAL_NAMES)],
        "map_elites_grid": [
            {"i": int(i), "j": int(j), "fit": round(float(me_fits[(i, j)]), 3)}
            for (i, j) in sorted(me_fits)
        ],
        "elapsed_sec": round(time.perf_counter() - t_start, 2),
    }
    Path("out/tournament_results.json").write_text(json.dumps(out, indent=2))
    print(f"\nFinished full experiment in {out['elapsed_sec']}s -> out/tournament_results.json")

if __name__ == "__main__":
    main()
