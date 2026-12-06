#!/usr/bin/env python3
"""
Experiment 6: Exact Geometric AoE Template Placement + Propagator Belief Networks (Partial Knowledge & TMS).

Upgrades our PF1e tactical combat model with two core algebraic engines:
  1. Full-Grid Geometric AoE Solver:
     - Searches ALL 100 grid squares (empty bridge tiles & edge-clipped tiles!) for 15-ft/20-ft circular
       bursts (dx^2 + dy^2 <= 5, 21-square circle) AND exact directional 60-ft Lines (Dragon Breath).
     - Enforces zero casual friendly fire while maximizing multi-target enemy coverage.
  2. Propagator Belief Board with Truth Maintenance System (TMS):
     - Tracks defeasible Visual Priors + PF1e Knowledge Checks (DC = 10 + CR, +1 fact per +5 margin)
       + Hard Monotonic Roll Evidence (IntervalCells for AC, Touch AC, MaxHP; discrete Bayesian
       posteriors for Fort/Ref/Will; monotonic TraitSetCell for Immunities/SR/Flight/AoE).
     - When hard roll evidence contradicts a soft visual prior (e.g., Brain Ooze looks like AC [5,14]
       ooze, but an attack total of 21 misses -> AC >= 22 -> contradiction!), the TMS retracts the
       visual prior premise and recomputes bounds from hard evidence alone.
     - Shared squad BeliefBoard for INT >= 8 teammates; isolated beliefs for low-INT units.

Runs:
  - Exp 6A: Enemy-Centered 3x3 AoE vs Full-Grid Zero-FF Exact Template Placement (FF rate & targets/AoE)
  - Exp 6B: Value of Knowledge across Young Brine Dragon, Brain Ooze (deceptive AC/Touch), Will-o'-Wisp
            (deceptive Spell Immunity/Touch AC), and a 40-monster stratified CR 4-7 pool
  - Live traced combat showing exact TMS visual-prior retraction + zero-FF multi-target AoE placement.
"""
from __future__ import annotations

import collections
import json
import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pf1_arena as arena
import tournament as T
import exp2_cma_minimax as e2
import exp3_squad_htn as e3
import exp4_empirical_cr as e4
import exp5_squad_htn_minimax as e5

# ============================================================================
# 1. Exact Geometric AoE Templates (Full-Grid Burst + 60-ft Directional Line)
# ============================================================================

# Precompute 21-square Euclidean circular burst mask (radius ~15-20 ft: dx^2 + dy^2 <= 5)
BURST_RADIUS_SQ = 5  # covers 5x5 minus the 4 extreme corners (21 squares, diameter 25 ft!)

def burst_tiles(cx: int, cy: int, radius_sq: int = BURST_RADIUS_SQ) -> List[Tuple[int, int]]:
    out = []
    r = int(math.isqrt(radius_sq))
    for x in range(max(0, cx - r), min(arena.GRID_SIZE, cx + r + 1)):
        for y in range(max(0, cy - r), min(arena.GRID_SIZE, cy + r + 1)):
            if (x - cx) ** 2 + (y - cy) ** 2 <= radius_sq:
                out.append((x, y))
    return out

def line_tiles(ox: int, oy: int, tx: int, ty: int, max_len: int = 12) -> List[Tuple[int, int]]:
    """60-ft line from (ox, oy) passing through (tx, ty) extended to grid edge (up to max_len squares)."""
    dx = tx - ox
    dy = ty - oy
    if dx == 0 and dy == 0:
        return []
    dist = math.hypot(dx, dy)
    ux, uy = dx / dist, dy / dist
    tiles = []
    seen = set()
    for step in range(1, max_len * 2 + 1):
        px = round(ox + ux * (step * 0.5))
        py = round(oy + uy * (step * 0.5))
        if not (0 <= px < arena.GRID_SIZE and 0 <= py < arena.GRID_SIZE):
            break
        if (px, py) == (ox, oy):
            continue
        if (px, py) not in seen:
            seen.add((px, py))
            tiles.append((px, py))
            if len(tiles) >= max_len:
                break
    return tiles

def unit_aoe_shape(spec: arena.CreatureSpec) -> str:
    """Distinguish line breath weapons (e.g., Brine/Blue/Black Dragon) vs circular bursts."""
    nm = spec.name.lower()
    if "brine dragon" in nm or "black dragon" in nm or "blue dragon" in nm or "copper dragon" in nm or "bronze dragon" in nm:
        return "line"
    return "burst"

def aoe_affected_tiles(origin: Tuple[int, int], center: Tuple[int, int], shape: str) -> Set[Tuple[int, int]]:
    if shape == "line":
        return set(line_tiles(origin[0], origin[1], center[0], center[1], max_len=12))
    return set(burst_tiles(center[0], center[1], BURST_RADIUS_SQ))

def find_best_aoe_placements(
    caster: arena.UnitState,
    origin: Tuple[int, int],
    units: List[arena.UnitState],
    belief_board: Optional["BeliefBoard"],
    allow_friendly_fire: bool = False,
    legacy_3x3_enemy_only: bool = False,
) -> List[Tuple[float, Tuple[int, int], int, int]]:
    """
    Search ALL valid empty & occupied squares (for burst) or aim directions (for line)
    to maximize multi-target enemy coverage with ZERO friendly fire!
    Returns top-3 tuples: (score, center_xy, enemy_hits, ally_hits).
    """
    enemies = [u for u in units if u.alive and u.team != caster.team]
    allies = [u for u in units if u.alive and u.team == caster.team and u.uid != caster.uid]
    if not enemies:
        return []

    shape = "legacy3x3" if legacy_3x3_enemy_only else unit_aoe_shape(caster.spec)
    cands = []

    if shape == "legacy3x3":
        # Old behavior: only center directly on enemy squares with cheb_dist <= 1
        for e in enemies:
            if arena.cheb_dist(origin[0], origin[1], e.x, e.y) > caster.spec.aoe_range_sq:
                continue
            eh = sum(1 for oe in enemies if arena.cheb_dist(oe.x, oe.y, e.x, e.y) <= 1)
            ah = sum(1 for al in allies if arena.cheb_dist(al.x, al.y, e.x, e.y) <= 1)
            sc = eh * caster.spec.aoe_dmg - ah * caster.spec.aoe_dmg * 1.4
            cands.append((sc, (e.x, e.y), eh, ah))
        cands.sort(key=lambda x: (-x[0], x[3]))
        return cands[:2]

    if shape == "line":
        # Search lines aimed through every enemy AND midpoints between enemy pairs
        aim_targets = [(e.x, e.y) for e in enemies]
        for i in range(len(enemies)):
            for j in range(i + 1, len(enemies)):
                aim_targets.append(((enemies[i].x + enemies[j].x) // 2, (enemies[i].y + enemies[j].y) // 2))
        seen_masks = set()
        for ax, ay in aim_targets:
            if (ax, ay) == origin:
                continue
            tiles = set(line_tiles(origin[0], origin[1], ax, ay, max_len=12))
            e_hit = [e for e in enemies if (e.x, e.y) in tiles]
            if not e_hit:
                continue
            a_hit = [al for al in allies if (al.x, al.y) in tiles]
            if a_hit and not allow_friendly_fire:
                continue
            mask = (tuple(e.uid for e in e_hit), tuple(al.uid for al in a_hit))
            if mask in seen_masks:
                continue
            seen_masks.add(mask)
            dmg_sum = 0.0
            for e in e_hit:
                ref_est = belief_board.expected_save(e, "ref") if belief_board else float(e.spec.ref)
                pf = arena.fail_save_prob(caster.spec.aoe_dc, int(round(ref_est)))
                imm_mult = 0.0 if (belief_board and belief_board.is_known_aoe_immune(e, caster.spec)) else 1.0
                dmg_sum += imm_mult * caster.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
            sc = dmg_sum + 10.0 * len(e_hit) - 35.0 * len(a_hit)
            cands.append((sc, (ax, ay), len(e_hit), len(a_hit)))
        cands.sort(key=lambda x: (-x[0], x[3]))
        return cands[:3]

    # Full-grid burst search over ALL 100 grid tiles within aoe_range_sq!
    ox, oy = origin
    rng_sq = caster.spec.aoe_range_sq
    e_pos = [(e, e.x, e.y) for e in enemies]
    a_pos = [(al, al.x, al.y) for al in allies]

    best_by_mask: Dict[Tuple[int, ...], Tuple[float, Tuple[int, int], int, int]] = {}
    for cx in range(arena.GRID_SIZE):
        if abs(cx - ox) > rng_sq:
            continue
        for cy in range(arena.GRID_SIZE):
            if abs(cy - oy) > rng_sq:
                continue
            e_hit = [e for e, ex, ey in e_pos if (ex - cx) ** 2 + (ey - cy) ** 2 <= BURST_RADIUS_SQ]
            if not e_hit:
                continue
            a_hit = [al for al, ax, ay in a_pos if (ax - cx) ** 2 + (ay - cy) ** 2 <= BURST_RADIUS_SQ]
            if a_hit and not allow_friendly_fire:
                continue
            mask = tuple(e.uid for e in e_hit)
            # Compute expected damage + kills using current beliefs
            dmg_sum = 0.0
            kills = 0
            for e in e_hit:
                ref_est = belief_board.expected_save(e, "ref") if belief_board else float(e.spec.ref)
                rem_hp_est = belief_board.expected_rem_hp(e) if belief_board else float(e.hp)
                pf = arena.fail_save_prob(caster.spec.aoe_dc, int(round(ref_est)))
                imm_mult = 0.0 if (belief_board and belief_board.is_known_aoe_immune(e, caster.spec)) else 1.0
                ed = imm_mult * caster.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
                dmg_sum += min(ed, rem_hp_est + 6.0)
                if ed >= rem_hp_est:
                    kills += 1
            # Tiny centering tiebreaker (prefer empty bridge or enemy square safely away from allies)
            min_ally_d = min((math.hypot(ax - cx, ay - cy) for _, ax, ay in a_pos), default=5.0)
            sc = dmg_sum + 14.0 * len(e_hit) + 12.0 * kills + 0.3 * min_ally_d - 45.0 * len(a_hit)
            prev = best_by_mask.get(mask)
            if prev is None or sc > prev[0]:
                best_by_mask[mask] = (sc, (cx, cy), len(e_hit), len(a_hit))

    cands = sorted(best_by_mask.values(), key=lambda x: (-x[0], x[3]))
    return cands[:3]


# ============================================================================
# 2. Propagator Belief Network with Truth Maintenance System (TMS)
# ============================================================================

SAVE_GRID = np.arange(-2, 17, dtype=float)  # discrete support for Fort / Ref / Will

@dataclass
class IntervalCell:
    """Join-semilattice cell [lo, hi] with TMS distinction between defeasible soft priors and hard roll facts."""
    name: str
    soft_lo: float
    soft_hi: float
    soft_label: str
    soft_active: bool = True
    hard_lo: float = -999.0
    hard_hi: float = 999.0
    retracted_count: int = 0
    history: List[str] = field(default_factory=list)

    def current_bounds(self) -> Tuple[float, float]:
        if self.soft_active:
            lo = max(self.soft_lo, self.hard_lo)
            hi = min(self.soft_hi, self.hard_hi)
            if lo <= hi:
                return lo, hi
        # Fallback to hard bounds clamped to sane physical range
        lo = max(self.hard_lo, 1.0)
        hi = min(self.hard_hi, 300.0 if "HP" in self.name else 40.0)
        if lo > hi:
            # Handle extreme temporary modifier shift gracefully
            mid = 0.5 * (self.hard_lo + self.hard_hi)
            return mid - 1.0, mid + 1.0
        return lo, hi

    def expected(self) -> float:
        lo, hi = self.current_bounds()
        return 0.5 * (lo + hi)

    def tighten_hard(self, new_lo: float, new_hi: float, reason: str) -> Optional[str]:
        """Monotonically tighten hard bounds; if soft visual prior hits contradiction (⊤), TMS retracts it!"""
        old_lo, old_hi = self.current_bounds()
        self.hard_lo = max(self.hard_lo, new_lo)
        self.hard_hi = min(self.hard_hi, new_hi)
        event = None
        if self.soft_active:
            test_lo = max(self.soft_lo, self.hard_lo)
            test_hi = min(self.soft_hi, self.hard_hi)
            if test_lo > test_hi:
                # CONTRADICTION (⊤)! TMS retracts the defeasible visual prior premise!
                self.soft_active = False
                self.retracted_count += 1
                nlo, nhi = self.current_bounds()
                event = (
                    f"TMS CONTRADICTION on {self.name}: {reason} conflicts with soft prior "
                    f"'{self.soft_label}' [{self.soft_lo:.0f},{self.soft_hi:.0f}] -> RETRACTED prior; "
                    f"new bounds [{nlo:.0f},{nhi:.0f}]"
                )
                self.history.append(event)
                return event
        nlo, nhi = self.current_bounds()
        if abs(nlo - old_lo) >= 0.5 or abs(nhi - old_hi) >= 0.5:
            event = f"{self.name}: {reason} -> [{old_lo:.0f},{old_hi:.0f}] => [{nlo:.0f},{nhi:.0f}]"
            self.history.append(event)
        return event

    def set_knowledge_exact(self, val: float, margin: float, reason: str):
        """Passed Knowledge check narrows the cell directly as hard lore knowledge."""
        self.soft_active = False
        self.hard_lo = max(self.hard_lo, val - margin)
        self.hard_hi = min(self.hard_hi, val + margin)
        self.history.append(f"{self.name}: {reason} -> [{self.hard_lo:.0f},{self.hard_hi:.0f}]")


@dataclass
class SavePosteriorCell:
    """Discrete Bayesian cell over save modifier s in [-2..+16] with defeasible prior reset."""
    name: str
    probs: np.ndarray
    prior_label: str

    @classmethod
    def from_gaussian(cls, name: str, mean: float, sd: float, label: str) -> "SavePosteriorCell":
        p = np.exp(-0.5 * ((SAVE_GRID - mean) / max(0.8, sd)) ** 2)
        p /= p.sum()
        return cls(name=name, probs=p, prior_label=label)

    def expected(self) -> float:
        return float(np.dot(SAVE_GRID, self.probs))

    def observe_save(self, dc: int, passed: bool):
        like = np.array([
            (1.0 - arena.fail_save_prob(dc, int(s))) if passed else arena.fail_save_prob(dc, int(s))
            for s in SAVE_GRID
        ])
        self.probs = self.probs * like
        tot = float(self.probs.sum())
        if tot > 1e-12:
            self.probs /= tot
        else:
            self.probs = np.ones_like(SAVE_GRID) / len(SAVE_GRID)

    def set_exact(self, true_sv: int, sd: float = 0.9):
        p = np.exp(-0.5 * ((SAVE_GRID - true_sv) / sd) ** 2)
        p /= p.sum()
        self.probs = p


@dataclass
class UnitBelief:
    uid: int
    ac: IntervalCell
    touch_ac: IntervalCell
    max_hp: IntervalCell
    fort: SavePosteriorCell
    ref: SavePosteriorCell
    will: SavePosteriorCell
    dmg_taken: int = 0
    prev_dmg_taken: int = 0
    known_traits: Set[str] = field(default_factory=set)
    observed_caster: bool = False
    observed_aoe: bool = False
    observed_fly: bool = False
    observed_spell_immune: bool = False
    observed_acid_immune: bool = False
    observed_dpr_est: float = 20.0
    knowledge_margin: int = -10


def init_visual_belief(target: arena.UnitState, observer_int_tier: int, rng: random.Random, knowledge_mode: str, knowledge_bonus: int) -> UnitBelief:
    """
    Create initial partial-information Belief Cells from:
      1. Visual appearance cues ONLY (which can mislead on deceptive monsters like Brain Ooze or Will-o'-Wisp!)
      2. PF1e Knowledge check (DC = 10 + CR, +1 fact per +5 margin)
    """
    sp = target.spec
    is_pc = target.team == 0

    # --- 1. Visual Appearance Priors (Observable without Knowledge checks) ---
    if observer_int_tier <= 0:
        # Mindless (INT —): completely flat uninformative priors (⊥)
        ac_cell = IntervalCell("AC", 10, 26, "mindless_flat")
        tac_cell = IntervalCell("TouchAC", 8, 22, "mindless_flat")
        hp_cell = IntervalCell("MaxHP", 25, 110, "mindless_flat")
        fort = SavePosteriorCell.from_gaussian("Fort", 6.0, 4.5, "flat")
        ref = SavePosteriorCell.from_gaussian("Ref", 6.0, 4.5, "flat")
        will = SavePosteriorCell.from_gaussian("Will", 6.0, 4.5, "flat")
        dpr_est = 20.0
    elif is_pc:
        # Monster observing a PC's visible gear (plate armor vs leather vs robes!)
        nm = sp.name.lower()
        if "fighter" in nm or "cleric" in nm:
            # Heavy armor looks identical on Round 1 (Fighter and Cleric both wear heavy armor!)
            ac_cell = IntervalCell("AC", 18, 24, "heavy_armor_visual")
            tac_cell = IntervalCell("TouchAC", 10, 14, "heavy_armor_visual")
            hp_cell = IntervalCell("MaxHP", 45, 72, "heavy_armor_visual")
            # Visual prior guesses heavy armor = strong Fort, weak Ref, mediocre Will (until Cleric casts!)
            fort = SavePosteriorCell.from_gaussian("Fort", 7.5, 2.2, "heavy_armor")
            ref = SavePosteriorCell.from_gaussian("Ref", 3.5, 2.0, "heavy_armor")
            will = SavePosteriorCell.from_gaussian("Will", 5.0, 3.0, "heavy_armor")
            dpr_est = 22.0
        elif "rogue" in nm:
            ac_cell = IntervalCell("AC", 16, 21, "light_armor_visual")
            tac_cell = IntervalCell("TouchAC", 13, 17, "light_armor_visual")
            hp_cell = IntervalCell("MaxHP", 36, 56, "light_armor_visual")
            fort = SavePosteriorCell.from_gaussian("Fort", 4.5, 2.2, "light_armor")
            ref = SavePosteriorCell.from_gaussian("Ref", 8.5, 2.0, "light_armor")
            will = SavePosteriorCell.from_gaussian("Will", 4.0, 2.2, "light_armor")
            dpr_est = 20.0
        else:  # Wizard (robes & staff!)
            ac_cell = IntervalCell("AC", 11, 17, "robes_visual")
            tac_cell = IntervalCell("TouchAC", 11, 15, "robes_visual")
            hp_cell = IntervalCell("MaxHP", 28, 46, "robes_visual")
            fort = SavePosteriorCell.from_gaussian("Fort", 4.0, 2.0, "robes")
            ref = SavePosteriorCell.from_gaussian("Ref", 5.0, 2.2, "robes")
            will = SavePosteriorCell.from_gaussian("Will", 7.5, 2.2, "robes")
            dpr_est = 24.0
    else:
        # Party observing a Monster's visible form (type/size/shape — deliberately DECEPTIVE on Brain Ooze & Will-o'-Wisp!)
        ct = sp.ctype
        if ct == "ooze":
            # Classic ooze visual stereotype: very low AC & Touch AC, awful Will, high HP!
            # (Brain Ooze VIOLATES this completely with AC 23, Touch 19, Will +6!)
            ac_cell = IntervalCell("AC", 5, 14, "ooze_stereotype")
            tac_cell = IntervalCell("TouchAC", 5, 12, "ooze_stereotype")
            hp_cell = IntervalCell("MaxHP", 65, 130, "ooze_stereotype")
            fort = SavePosteriorCell.from_gaussian("Fort", 6.5, 2.5, "ooze")
            ref = SavePosteriorCell.from_gaussian("Ref", 1.0, 2.5, "ooze")
            will = SavePosteriorCell.from_gaussian("Will", 0.0, 3.0, "ooze")
            dpr_est = 24.0
        elif ct == "dragon":
            ac_cell = IntervalCell("AC", 17, 25, "dragon_scales")
            tac_cell = IntervalCell("TouchAC", 9, 14, "dragon_scales")
            hp_cell = IntervalCell("MaxHP", 60, 110, "dragon_frame")
            fort = SavePosteriorCell.from_gaussian("Fort", 8.0, 2.2, "dragon")
            ref = SavePosteriorCell.from_gaussian("Ref", 7.0, 2.2, "dragon")
            will = SavePosteriorCell.from_gaussian("Will", 7.5, 2.5, "dragon")
            dpr_est = 38.0
        elif "wisp" in sp.name.lower() or ct == "aberration":
            # Glowing orb / weird aberration: moderate AC/Touch guess, strong Will guess
            # (Will-o'-Wisp VIOLATES this with AC 26, Touch 26, and Spell Immunity!)
            ac_cell = IntervalCell("AC", 15, 21, "aberration_visual")
            tac_cell = IntervalCell("TouchAC", 11, 16, "aberration_visual")
            hp_cell = IntervalCell("MaxHP", 45, 95, "aberration_visual")
            fort = SavePosteriorCell.from_gaussian("Fort", 5.5, 2.5, "aberration")
            ref = SavePosteriorCell.from_gaussian("Ref", 6.0, 2.5, "aberration")
            will = SavePosteriorCell.from_gaussian("Will", 8.0, 2.5, "aberration")
            dpr_est = 22.0
        else:
            # General size-based visual prior
            sz_hp = {"Tiny": (28, 60), "Small": (35, 70), "Medium": (45, 95), "Large": (65, 125), "Huge": (90, 160)}.get(sp.size, (45, 95))
            sz_tac = {"Tiny": (13, 19), "Small": (12, 16), "Medium": (10, 15), "Large": (8, 13), "Huge": (7, 11)}.get(sp.size, (10, 15))
            ac_cell = IntervalCell("AC", 15, 23, f"{sp.size}_visual")
            tac_cell = IntervalCell("TouchAC", sz_tac[0], sz_tac[1], f"{sp.size}_visual")
            hp_cell = IntervalCell("MaxHP", sz_hp[0], sz_hp[1], f"{sp.size}_visual")
            fort = SavePosteriorCell.from_gaussian("Fort", 6.5, 3.0, "general")
            ref = SavePosteriorCell.from_gaussian("Ref", 6.0, 3.0, "general")
            will = SavePosteriorCell.from_gaussian("Will", 5.5, 3.0, "general")
            dpr_est = 26.0

    bel = UnitBelief(
        uid=target.uid, ac=ac_cell, touch_ac=tac_cell, max_hp=hp_cell,
        fort=fort, ref=ref, will=will,
        observed_fly=(sp.fly_sq > 0 and sp.ctype in ("dragon", "magical beast", "outsider")),
        observed_dpr_est=dpr_est,
    )

    # --- 2. Apply Knowledge Regime (PF1e DC = 10 + CR, +1 fact per +5 margin!) ---
    if knowledge_mode == "omniscient":
        bel.ac.set_knowledge_exact(sp.ac, 0.0, "omniscient")
        bel.touch_ac.set_knowledge_exact(sp.touch_ac, 0.0, "omniscient")
        bel.max_hp.set_knowledge_exact(sp.hp, 0.0, "omniscient")
        bel.fort.set_exact(sp.fort, sd=0.3)
        bel.ref.set_exact(sp.ref, sd=0.3)
        bel.will.set_exact(sp.will, sd=0.3)
        bel.observed_fly = sp.fly_sq > 0
        bel.observed_aoe = sp.aoe_dmg > 0
        bel.observed_spell_immune = ("wisp" in sp.name.lower())
        bel.observed_acid_immune = ("brine dragon" in sp.name.lower() or "black dragon" in sp.name.lower())
        bel.observed_dpr_est = sum(a.dmg for a in sp.melee_full) if sp.melee_full else (sp.aoe_dmg or 20.0)
        bel.knowledge_margin = 99
        return bel

    if knowledge_mode == "blind" or observer_int_tier <= 1:
        bel.knowledge_margin = -10
        return bel

    # PF1e Knowledge check: DC = 10 + CR (for PCs inspecting monster) or 10 + 6 = 16 (for smart monster sizing up Lv6 PCs)
    dc = int(10 + round(sp.cr))
    if knowledge_mode == "full_lore":
        margin = 12  # Automatic DC + 10+ success (3 facts!)
    else:  # "pf1_roll": realistic d20 + knowledge_bonus vs DC = 10 + CR
        roll = rng.randint(1, 20) + knowledge_bonus
        margin = roll - dc

    bel.knowledge_margin = margin
    if margin >= 0:
        # Fact 1 (Pass DC): Major defenses / immunities & weakest save!
        if "wisp" in sp.name.lower():
            bel.observed_spell_immune = True
            bel.known_traits.add("spell_immune")
        if "brine dragon" in sp.name.lower() or "black dragon" in sp.name.lower():
            bel.observed_acid_immune = True
            bel.known_traits.add("acid_immune")
        # Reveal weakest save accurately
        saves = [("fort", sp.fort, bel.fort), ("ref", sp.ref, bel.ref), ("will", sp.will, bel.will)]
        weak_nm, weak_val, weak_cell = min(saves, key=lambda x: x[1])
        weak_cell.set_exact(weak_val, sd=1.0)
        bel.known_traits.add(f"weak_{weak_nm}")
    if margin >= 5:
        # Fact 2 (Beat DC by 5+): Exact AC / Touch AC & Special Attacks!
        bel.ac.set_knowledge_exact(sp.ac, 1.0, f"Knowledge(+{margin})")
        bel.touch_ac.set_knowledge_exact(sp.touch_ac, 1.0, f"Knowledge(+{margin})")
        bel.observed_fly = sp.fly_sq > 0
        bel.observed_aoe = sp.aoe_dmg > 0
        bel.known_traits.add("defenses_known")
    if margin >= 10:
        # Fact 3 (Beat DC by 10+): Full saves + HP bracket + lethal threat!
        bel.fort.set_exact(sp.fort, sd=0.8)
        bel.ref.set_exact(sp.ref, sd=0.8)
        bel.will.set_exact(sp.will, sd=0.8)
        bel.max_hp.set_knowledge_exact(sp.hp, 6.0, f"Knowledge(+{margin})")
        bel.observed_dpr_est = sum(a.dmg for a in sp.melee_full) if sp.melee_full else (sp.aoe_dmg or 20.0)
        bel.known_traits.add("full_dossier")

    return bel


class BeliefBoard:
    """Shared Propagator Belief Network for one team (tracks cells, updates monotonically on every combat event)."""
    def __init__(self, team: int, units: List[arena.UnitState], rng: random.Random, knowledge_mode: str, knowledge_bonus: int):
        self.team = team
        self.knowledge_mode = knowledge_mode
        allies = [u for u in units if u.team == team]
        max_int = max((u.spec.int_tier for u in allies), default=0)
        self.can_update = (max_int >= 2)
        self.beliefs: Dict[int, UnitBelief] = {}
        self.tms_events: List[Dict[str, Any]] = []
        for u in units:
            if u.team != team:
                self.beliefs[u.uid] = init_visual_belief(u, max_int, rng, knowledge_mode, knowledge_bonus)

    def get(self, uid: int) -> UnitBelief:
        return self.beliefs[uid]

    def expected_ac(self, u: arena.UnitState, is_touch: bool = False) -> float:
        b = self.beliefs[u.uid]
        return b.touch_ac.expected() if is_touch else b.ac.expected()

    def expected_save(self, u: arena.UnitState, attr: str) -> float:
        b = self.beliefs[u.uid]
        return getattr(b, attr).expected()

    def expected_rem_hp(self, u: arena.UnitState) -> float:
        if not u.alive:
            return 0.0
        b = self.beliefs[u.uid]
        return max(4.0, b.max_hp.expected() - b.dmg_taken)

    def is_known_aoe_immune(self, target: arena.UnitState, caster_spec: arena.CreatureSpec) -> bool:
        b = self.beliefs[target.uid]
        if b.observed_spell_immune and caster_spec.name.startswith(("Wizard", "Cleric")):
            return True
        if b.observed_acid_immune and "brine" in caster_spec.name.lower():
            return True
        return False

    def observe_attack_roll(self, round_num: int, attacker: arena.UnitState, target: arena.UnitState, total_roll: int, is_nat1: bool, is_nat20: bool, hit: bool, is_touch: bool, dmg: int):
        """Propagator rule: narrow AC or TouchAC interval from every non-nat1/nat20 attack roll."""
        if not self.can_update or target.uid not in self.beliefs:
            return
        b = self.beliefs[target.uid]
        # Account for known temporary AC modifiers on target
        temp_ac = target.total_def - target.charge_ac_pen - (2 if target.debuff_turns > 0 else 0)
        cell = b.touch_ac if is_touch else b.ac
        if not is_nat1 and not is_nat20:
            adj_roll = total_roll - temp_ac
            if hit:
                ev = cell.tighten_hard(-999.0, float(adj_roll), f"R{round_num} hit on {adj_roll}")
            else:
                ev = cell.tighten_hard(float(adj_roll + 1), 999.0, f"R{round_num} miss on {adj_roll}")
            if ev:
                self.tms_events.append({"round": round_num, "team": self.team, "target": target.spec.name, "event": ev})

        if dmg > 0:
            self.observe_damage(round_num, target, dmg)

    def observe_damage(self, round_num: int, target: arena.UnitState, dmg: int):
        """Propagator rule: narrow MaxHP interval from cumulative damage + bloodied/critical visual cues."""
        if not self.can_update or target.uid not in self.beliefs or dmg <= 0:
            return
        b = self.beliefs[target.uid]
        b.prev_dmg_taken = b.dmg_taken
        b.dmg_taken += dmg
        hp_frac = target.hp / float(target.spec.hp)
        if not target.alive:
            ev = b.max_hp.tighten_hard(float(b.prev_dmg_taken + 1), float(b.dmg_taken), f"R{round_num} KO at {b.dmg_taken} dmg")
        elif hp_frac <= 0.25:
            ev = b.max_hp.tighten_hard(float(b.dmg_taken + 1), float(math.ceil(b.dmg_taken / 0.75)), f"R{round_num} critical at {b.dmg_taken} dmg")
        elif hp_frac <= 0.50:
            ev = b.max_hp.tighten_hard(float(b.dmg_taken + 1), float(b.dmg_taken * 2), f"R{round_num} bloodied at {b.dmg_taken} dmg")
        else:
            ev = b.max_hp.tighten_hard(float(b.dmg_taken * 2 + 1), 999.0, f"R{round_num} unbloodied at {b.dmg_taken} dmg")
        if ev:
            self.tms_events.append({"round": round_num, "team": self.team, "target": target.spec.name, "event": ev})

    def observe_save(self, round_num: int, target: arena.UnitState, save_attr: str, dc: int, passed: bool):
        if not self.can_update or target.uid not in self.beliefs:
            return
        b = self.beliefs[target.uid]
        cell: SavePosteriorCell = getattr(b, save_attr)
        old_e = cell.expected()
        cell.observe_save(dc, passed)
        new_e = cell.expected()
        if abs(new_e - old_e) >= 0.4:
            self.tms_events.append({
                "round": round_num, "team": self.team, "target": target.spec.name,
                "event": f"{save_attr.upper()}: R{round_num} {'passed' if passed else 'failed'} DC {dc} -> E[{save_attr}] {old_e:+.1f} => {new_e:+.1f}"
            })

    def observe_spell_immunity(self, round_num: int, target: arena.UnitState):
        if not self.can_update or target.uid not in self.beliefs:
            return
        b = self.beliefs[target.uid]
        if not b.observed_spell_immune:
            b.observed_spell_immune = True
            b.known_traits.add("spell_immune")
            self.tms_events.append({
                "round": round_num, "team": self.team, "target": target.spec.name,
                "event": f"TMS TRAIT DISCOVERY: R{round_num} spell negated -> Spell Immune confirmed!"
            })

    def observe_enemy_action(self, round_num: int, actor: arena.UnitState, act: arena.Action, dmg_dealt: int):
        """Infer caster role (Cleric in heavy armor!) and flight/AoE from observed behavior."""
        if not self.can_update or actor.uid not in self.beliefs:
            return
        b = self.beliefs[actor.uid]
        if act.aloft and not b.observed_fly:
            b.observed_fly = True
            b.known_traits.add("fly")
        if act.kind == "aoe":
            b.observed_aoe = True
        if act.kind in ("aoe", "control") and not b.observed_caster and actor.team == 0 and "cleric" in actor.spec.name.lower():
            b.observed_caster = True
            b.will = SavePosteriorCell.from_gaussian("Will", 9.0, 1.5, "observed_divine_cast")
            self.tms_events.append({
                "round": round_num, "team": self.team, "target": actor.spec.name,
                "event": f"TMS ROLE INFERENCE: R{round_num} heavy-armor PC cast spell -> retracted martial Will prior, Will => +9.0"
            })
        if dmg_dealt > b.observed_dpr_est:
            b.observed_dpr_est = 0.5 * b.observed_dpr_est + 0.5 * dmg_dealt


# ============================================================================
# 3. Belief-Aware Action Generator, Resolver & Policy
# ============================================================================

def expected_attack_dmg_belief(
    attacker: arena.UnitState,
    entries: Tuple[arena.AttackEntry, ...],
    target: arena.UnitState,
    board: BeliefBoard,
    atk_mod: int = 0,
    is_flank: bool = False,
    cover: bool = False,
) -> float:
    if not entries:
        return 0.0
    # Wizard ranged touch ray is a spell -> blocked by Will-o'-Wisp Spell Immunity if known!
    if board.get(target.uid).observed_spell_immune and attacker.spec.name.startswith("Wizard") and entries[0].is_touch:
        return 0.0
    ac_bonus = target.total_def - target.charge_ac_pen - (2 if target.debuff_turns > 0 else 0) + (4 if cover else 0)
    atk_pen = -2 if (attacker.debuff_turns > 0 or attacker.grappled_turns > 0) else 0
    flank_bonus = 2 if is_flank else 0
    sneak_dmg = 7.0 if (is_flank and attacker.spec.has_sneak) else 0.0
    total = 0.0
    for idx, e in enumerate(entries):
        est_ac = int(round(board.expected_ac(target, is_touch=e.is_touch))) + ac_bonus
        p = arena.hit_prob(e.atk + atk_mod + atk_pen + flank_bonus, est_ac)
        dmg = e.dmg + (sneak_dmg if idx == 0 else 0.0)
        total += p * dmg
    return total


def generate_actions_v2(
    unit: arena.UnitState,
    units: List[arena.UnitState],
    board: BeliefBoard,
    use_exact_aoe: bool = True,
) -> List[arena.Action]:
    """Generate legal actions with upgraded full-grid zero-FF AoE placement."""
    base_acts = arena.generate_actions(unit, units)
    if not use_exact_aoe or unit.spec.aoe_dmg <= 0 or unit.aoe_cd > 0:
        return base_acts

    # Replace old enemy-only 3x3 AoEs with exact full-grid zero-friendly-fire AoE placements!
    filtered = [a for a in base_acts if a.kind != "aoe"]
    enemies = [u for u in units if u.alive and u.team != unit.team]
    occ = arena.occupied_tiles(units, unit.uid)

    # Candidate origins: current position + safe standoff/kite tile (on ground or aloft)
    origins = [((unit.x, unit.y), unit.aloft)]
    for a in base_acts:
        if a.kind in ("disengage", "aoe", "ranged", "control"):
            pair = (a.dest, a.aloft)
            if pair not in origins:
                origins.append(pair)
            if len(origins) >= 3:
                break

    seen_aoe = set()
    for pos, al in origins:
        placements = find_best_aoe_placements(
            unit, pos, units, board, allow_friendly_fire=False, legacy_3x3_enemy_only=False
        )
        for sc, ctr, eh, ah in placements[:2]:
            key = (pos, al, ctr)
            if key in seen_aoe:
                continue
            seen_aoe.add(key)
            prov = arena.count_aoo_provokers(unit, pos, "aoe", units)
            # Tag primary affected enemy uid for telemetry
            tiles = aoe_affected_tiles(pos, ctr, unit_aoe_shape(unit.spec))
            tuid = next((e.uid for e in enemies if (e.x, e.y) in tiles), enemies[0].uid)
            filtered.append(arena.Action("aoe", pos, al, tuid, aoe_center=ctr, provokes_aoo=prov))

    return filtered


class BeliefTacticalBot:
    """
    Belief-driven HTN-Minimax-Synergy controller:
      - NEVER reads true enemy AC, Touch AC, MaxHP, Saves, or Immunities directly!
      - Reasons strictly from its team's Propagator BeliefBoard.
      - Uses full-grid zero-FF AoE placement when use_exact_aoe=True.
    """
    def __init__(self, W_cma_lore: np.ndarray, use_exact_aoe: bool = True, name: str = "Belief-HTN-Minimax"):
        self.W = np.array(W_cma_lore, dtype=float)
        self.use_exact_aoe = use_exact_aoe
        self.name = name
        self.base_util = T.ArchetypeUtilityBot(self.W, "Base")

    def _build_belief_shadow_units(self, unit: arena.UnitState, units: List[arena.UnitState], board: BeliefBoard) -> List[arena.UnitState]:
        """Construct a shadow copy of `units` where every enemy's hidden stats are replaced by the team's current BeliefBoard estimates!"""
        shadow = []
        for u in units:
            if u.team == unit.team or not u.alive:
                shadow.append(u.copy())
                continue
            b = board.get(u.uid)
            sp = u.spec
            est_max_hp = max(12, int(round(b.max_hp.expected())))
            est_rem_hp = max(3, int(round(board.expected_rem_hp(u))))
            est_ac = int(round(b.ac.expected()))
            est_tac = int(round(b.touch_ac.expected()))
            est_fort = int(round(b.fort.expected()))
            est_ref = int(round(b.ref.expected()))
            est_will = int(round(b.will.expected()))
            # Replace enemy CreatureSpec with belief-projected spec so NO hidden stat leaks!
            shadow_spec = arena.CreatureSpec(
                name=sp.name, cr=sp.cr, ctype=sp.ctype, size=sp.size,
                hp=est_max_hp, ac=est_ac, touch_ac=est_tac,
                fort=est_fort, ref=est_ref, will=est_will,
                init_mod=sp.init_mod, land_sq=sp.land_sq,
                fly_sq=(sp.fly_sq if b.observed_fly else 0),
                reach_sq=sp.reach_sq,
                melee_full=sp.melee_full, melee_single=sp.melee_single,
                ranged_full=sp.ranged_full, ranged_single=sp.ranged_single,
                ranged_range_sq=sp.ranged_range_sq,
                aoe_dmg=(sp.aoe_dmg if b.observed_aoe else 0.0),
                aoe_dc=sp.aoe_dc, aoe_range_sq=sp.aoe_range_sq,
                ctrl_dc=sp.ctrl_dc, ctrl_save=sp.ctrl_save,
                ctrl_range_sq=sp.ctrl_range_sq, ctrl_uses=sp.ctrl_uses,
                has_pounce=sp.has_pounce, has_grab=sp.has_grab, has_sneak=sp.has_sneak,
                is_incorporeal=sp.is_incorporeal, fast_heal=sp.fast_heal, dr=sp.dr,
                int_val=sp.int_val, wis_val=sp.wis_val, int_tier=sp.int_tier,
                is_mindless=sp.is_mindless, dom_arch=sp.dom_arch, arch_w=sp.arch_w, tags=sp.tags,
            )
            su = u.copy()
            su.spec = shadow_spec
            su.hp = min(est_max_hp, est_rem_hp)
            shadow.append(su)
        return shadow

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState], board: BeliefBoard) -> arena.Action:
        enemies = [u for u in units if u.alive and u.team != unit.team]
        if not enemies:
            return arena.Action("defend", (unit.x, unit.y), unit.aloft)

        # Build zero-leak belief shadow state
        shadow_units = self._build_belief_shadow_units(unit, units, board)
        s_me = next(u for u in shadow_units if u.uid == unit.uid)
        s_enemies = [u for u in shadow_units if u.alive and u.team != unit.team]
        s_allies = [u for u in shadow_units if u.alive and u.team == unit.team]

        acts = generate_actions_v2(s_me, shadow_units, board, use_exact_aoe=self.use_exact_aoe)
        dials = self.base_util.get_dials(unit.spec)

        # Lanchester target triage strictly on belief-projected HP & threats
        def lanchester_val(se: arena.UnitState) -> float:
            b = board.get(se.uid)
            th = max(12.0, b.observed_dpr_est)
            if se.team == 0 and "wizard" in se.spec.name.lower():
                th += 10.0  # Visible robed caster priority
            return th / max(8.0, float(se.hp))

        primary_uid = max(s_enemies, key=lanchester_val).uid

        # Score all candidate actions strictly under belief expectations (including Spell/Acid immunity!)
        scored: List[Tuple[float, arena.Action]] = []
        shape = unit_aoe_shape(unit.spec)
        for a in acts:
            f = T.action_features(s_me, a, shadow_units, use_int_fog=False)
            # Zero out known-immune spells (Will-o'-Wisp Spell Immunity / Brine Dragon Acid Immunity)
            if a.kind == "control" and a.target_uid != -1:
                b_tgt = board.get(a.target_uid)
                if b_tgt.observed_spell_immune and unit.spec.name.startswith(("Wizard", "Cleric")):
                    f[4] = -2.0
            if a.kind == "ranged" and a.target_uid != -1:
                b_tgt = board.get(a.target_uid)
                if b_tgt.observed_spell_immune and unit.spec.name.startswith("Wizard"):
                    f[0] = 0.0
                    f[1] = 0.0
            if a.kind == "aoe":
                # Recompute exact multi-target value on real template shape using belief Ref & immunities!
                tiles = aoe_affected_tiles(a.dest, a.aoe_center, shape) if self.use_exact_aoe else None
                e_dmg = a_dmg = kills = 0.0
                e_hits = a_hits = 0
                for su in shadow_units:
                    if not su.alive or su.uid == s_me.uid:
                        continue
                    hit_flag = ((su.x, su.y) in tiles) if tiles is not None else (arena.cheb_dist(su.x, su.y, a.aoe_center[0], a.aoe_center[1]) <= 1)
                    if not hit_flag:
                        continue
                    pf = arena.fail_save_prob(unit.spec.aoe_dc, su.spec.ref)
                    ed = unit.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
                    if su.team != unit.team:
                        if board.is_known_aoe_immune(su, unit.spec):
                            ed = 0.0
                        e_dmg += ed
                        if ed > 0:
                            e_hits += 1
                            if ed >= su.hp:
                                kills += 1.0
                    else:
                        a_dmg += ed
                        a_hits += 1
                f[3] = (e_dmg - 2.5 * a_dmg) / 35.0
                f[1] = max(f[1], min(1.8, kills * 0.95))
                if a_hits > 0 and self.use_exact_aoe:
                    f[3] -= 3.5 * a_hits  # Strict tabletop no-friendly-fire preference
                if e_hits >= 2 and a_hits == 0:
                    f[3] += 0.45 * (e_hits - 1)  # Multi-target reward

            sc = float(dials @ f)
            if a.target_uid == primary_uid and a.kind in ("full_melee", "move_melee", "charge", "ranged") and f[0] > 0:
                sc += 1.05
            if a.kind in ("defend", "disengage") and (unit.hp / float(unit.spec.hp)) > 0.30:
                sc -= 2.1
            scored.append((sc, a))

        scored.sort(key=lambda x: -x[0])

        # Low-INT creatures stay 1-step
        if unit.spec.int_tier < 3 or len(scored) <= 1:
            return scored[0][1]

        # Tactical & Genius (INT >= 8): 2-ply adversarial verification inside the BELIEF shadow world!
        top_k = 4 if unit.spec.int_tier == 3 else 5
        best_a = scored[0][1]
        best_val = -1e9
        for s1, a1 in scored[:top_k]:
            # Fast expected state transition on shadow world (respecting real template shape & known immunities!)
            s_next = [u.copy() for u in shadow_units]
            me_n = next(u for u in s_next if u.uid == unit.uid)
            me_n.x, me_n.y = a1.dest
            me_n.aloft = a1.aloft
            if a1.provokes_aoo > 0 and a1.kind not in ("disengage", "defend"):
                me_n.hp = max(0, me_n.hp - 12 * a1.provokes_aoo)
            if a1.kind == "aoe":
                tiles = aoe_affected_tiles(a1.dest, a1.aoe_center, shape) if self.use_exact_aoe else None
                for u2 in s_next:
                    if not u2.alive or u2.uid == me_n.uid:
                        continue
                    in_t = ((u2.x, u2.y) in tiles) if tiles is not None else (arena.cheb_dist(u2.x, u2.y, a1.aoe_center[0], a1.aoe_center[1]) <= 1)
                    if in_t:
                        if u2.team != me_n.team and board.is_known_aoe_immune(u2, unit.spec):
                            continue
                        pf = arena.fail_save_prob(unit.spec.aoe_dc, u2.spec.ref)
                        ed = unit.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
                        u2.hp = max(0, u2.hp - int(round(ed)))
            elif a1.kind == "control" and a1.target_uid != -1:
                t2 = next((u for u in s_next if u.uid == a1.target_uid and u.alive), None)
                if t2 and not (board.get(t2.uid).observed_spell_immune and unit.spec.name.startswith(("Wizard", "Cleric"))):
                    pf = arena.fail_save_prob(unit.spec.ctrl_dc, t2.spec.will if unit.spec.ctrl_save == "will" else getattr(t2.spec, unit.spec.ctrl_save))
                    if pf >= 0.50:
                        t2.debuff_turns = max(t2.debuff_turns, 2)
            elif a1.target_uid != -1 and a1.kind in ("full_melee", "move_melee", "charge", "ranged"):
                t2 = next((u for u in s_next if u.uid == a1.target_uid and u.alive), None)
                if t2:
                    dm = arena.cheb_dist(unit.x, unit.y, a1.dest[0], a1.dest[1])
                    if a1.kind == "full_melee":
                        ed = expected_attack_dmg_belief(me_n, unit.spec.melee_full, t2, board, is_flank=arena.is_flanking(me_n.x, me_n.y, t2, s_next, me_n.team, me_n.uid))
                    elif a1.kind == "move_melee":
                        ed = expected_attack_dmg_belief(me_n, (unit.spec.melee_single,), t2, board, is_flank=arena.is_flanking(me_n.x, me_n.y, t2, s_next, me_n.team, me_n.uid))
                    elif a1.kind == "charge":
                        ents = unit.spec.melee_full if unit.spec.has_pounce else (unit.spec.melee_single,)
                        ed = expected_attack_dmg_belief(me_n, ents, t2, board, atk_mod=2)
                    else:
                        ents = unit.spec.ranged_full if (dm <= 1 and me_n.debuff_turns == 0) else (unit.spec.ranged_single,)
                        ed = expected_attack_dmg_belief(me_n, ents, t2, board, cover=arena.has_cover(me_n.x, me_n.y, t2.x, t2.y))
                    t2.hp = max(0, t2.hp - int(round(ed)))

            en_next = [u for u in s_next if u.alive and u.team != unit.team]
            if not en_next:
                return a1

            # 1-ply worst enemy counter-attack in belief shadow state
            resp = max(en_next, key=lambda e: board.get(e.uid).observed_dpr_est - 2.0 * arena.cheb_dist(e.x, e.y, a1.dest[0], a1.dest[1]))
            e_acts = arena.generate_actions(resp, s_next)
            e_ranked = sorted(e_acts, key=lambda ea: -e2.fast_enemy_action_threat(resp, ea, s_next))[:3]
            worst = 1e9
            for ea in e_ranked:
                s_en, _ = e2.expected_state_int_aware(resp, ea, s_next, use_int_fog=False)
                v = e2.tactical_board_eval(s_en, unit.team, unit.uid, resp.uid) + 0.075 * s1
                p_u = next((u for u in s_en if u.uid == primary_uid), None)
                if p_u is not None and not p_u.alive:
                    v += 0.16
                if v < worst:
                    worst = v
            if worst > best_val:
                best_val = worst
                best_a = a1
        return best_a


# ============================================================================
# 4. Battle Runner With Exact AoE Templates & Live Propagator Updates
# ============================================================================

def apply_action_v2(
    rng: random.Random,
    round_num: int,
    unit: arena.UnitState,
    act: arena.Action,
    units: List[arena.UnitState],
    boards: Tuple[BeliefBoard, BeliefBoard],
    use_exact_aoe: bool,
    aoe_stats: Dict[str, Any],
) -> str:
    """Resolve one turn with true PF1e rolls, exact AoE templates, Spell/Acid immunities, and live BeliefBoard propagation."""
    my_board = boards[unit.team]
    en_board = boards[1 - unit.team]

    unit.charge_ac_pen = 0
    unit.total_def = 0
    if unit.aoe_cd > 0:
        unit.aoe_cd -= 1
    if unit.spec.fast_heal > 0 and unit.alive:
        unit.hp = min(unit.spec.hp, unit.hp + unit.spec.fast_heal)

    # Helper to roll attack and propagate evidence to attacker's team BeliefBoard!
    def do_attacks(entries, target, atk_mod=0, is_flank=False, cover=False):
        if not entries or not target.alive:
            return 0
        # Will-o'-Wisp Spell Immunity blocks Wizard's arcane ranged touch ray!
        if "wisp" in target.spec.name.lower() and unit.spec.name.startswith("Wizard") and entries[0].is_touch:
            my_board.observe_spell_immunity(round_num, target)
            return 0
        ac_bonus = target.total_def - target.charge_ac_pen - (2 if target.debuff_turns > 0 else 0) + (4 if cover else 0)
        atk_pen = -2 if (unit.debuff_turns > 0 or unit.grappled_turns > 0) else 0
        flank_b = 2 if is_flank else 0
        sneak = 7 if (is_flank and unit.spec.has_sneak) else 0
        tot = 0
        for idx, e in enumerate(entries):
            if not target.alive:
                break
            roll = rng.randint(1, 20)
            total_atk = roll + e.atk + atk_mod + atk_pen + flank_b
            tgt_ac = (target.spec.touch_ac if e.is_touch else target.spec.ac) + ac_bonus
            hit = (roll == 20) or (roll != 1 and total_atk >= tgt_ac)
            dmg_int = 0
            if hit:
                base = e.dmg * rng.uniform(0.75, 1.25)
                if roll == 20 and (rng.randint(1, 20) + e.atk + atk_mod + atk_pen + flank_b >= tgt_ac):
                    base *= 1.8
                if idx == 0:
                    base += sneak
                if target.spec.is_incorporeal and not e.is_touch:
                    base *= 0.5
                elif target.spec.dr > 0 and not e.is_touch and unit.spec.cr < 8:
                    base = max(1.0, base - target.spec.dr * 0.5)
                dmg_int = max(1, int(round(base)))
                target.hp = max(0, target.hp - dmg_int)
                tot += dmg_int
            my_board.observe_attack_roll(
                round_num, unit, target, total_atk,
                is_nat1=(roll == 1), is_nat20=(roll == 20),
                hit=hit, is_touch=e.is_touch, dmg=dmg_int,
            )
        return tot

    # AoOs
    if act.provokes_aoo > 0 and act.kind not in ("disengage", "defend"):
        dm = arena.cheb_dist(unit.x, unit.y, act.dest[0], act.dest[1])
        for e in units:
            if not e.alive or e.team == unit.team or e.aoo_left <= 0 or not e.spec.melee_single:
                continue
            prov_m = dm > 1 and arena.can_melee_reach(e, e.x, e.y, e.aloft, unit)
            prov_a = act.kind in ("ranged", "control") and arena.cheb_dist(e.x, e.y, act.dest[0], act.dest[1]) <= e.spec.reach_sq and (e.aloft == act.aloft)
            if prov_m or prov_a:
                e.aoo_left -= 1
                arena.resolve_attack_rolls(rng, e, (e.spec.melee_single,), unit)
                if not unit.alive:
                    return f"{unit.spec.name} dropped by AoO!"

    prev_pos = (unit.x, unit.y)
    dist_moved = arena.cheb_dist(prev_pos[0], prev_pos[1], act.dest[0], act.dest[1])
    unit.x, unit.y = act.dest
    unit.aloft = act.aloft
    target = next((u for u in units if u.uid == act.target_uid and u.alive), None)

    dmg_dealt = 0
    note = ""
    if act.kind == "full_melee" and target and unit.spec.melee_full:
        fl = arena.is_flanking(unit.x, unit.y, target, units, unit.team, unit.uid)
        dmg_dealt = do_attacks(unit.spec.melee_full, target, is_flank=fl)
        note = f"full-attacks {target.spec.name} (-{dmg_dealt} HP)"
    elif act.kind == "move_melee" and target and unit.spec.melee_single:
        fl = arena.is_flanking(unit.x, unit.y, target, units, unit.team, unit.uid)
        dmg_dealt = do_attacks((unit.spec.melee_single,), target, is_flank=fl)
        note = f"strikes {target.spec.name} (-{dmg_dealt} HP)"
    elif act.kind == "charge" and target:
        unit.charge_ac_pen = 2
        ents = unit.spec.melee_full if (unit.spec.has_pounce and unit.spec.melee_full) else (unit.spec.melee_single,)
        dmg_dealt = do_attacks(ents, target, atk_mod=2)
        note = f"charges {target.spec.name} (-{dmg_dealt} HP)"
    elif act.kind == "ranged" and target and unit.spec.ranged_full:
        ents = unit.spec.ranged_full if (dist_moved <= 1 and unit.debuff_turns == 0) else (unit.spec.ranged_single,)
        cov = arena.has_cover(unit.x, unit.y, target.x, target.y)
        dmg_dealt = do_attacks(ents, target, cover=cov)
        note = f"shoots {target.spec.name} (-{dmg_dealt} HP)"
    elif act.kind == "aoe" and unit.spec.aoe_dmg > 0 and unit.aoe_cd == 0:
        unit.aoe_cd = 3
        shape = unit_aoe_shape(unit.spec)
        tiles = aoe_affected_tiles(act.dest, act.aoe_center, shape) if use_exact_aoe else None
        e_hits = a_hits = 0
        hit_strs = []
        for u in units:
            if not u.alive or u.uid == unit.uid:
                continue
            in_t = ((u.x, u.y) in tiles) if tiles is not None else (arena.cheb_dist(u.x, u.y, act.aoe_center[0], act.aoe_center[1]) <= 1)
            if not in_t:
                continue
            if u.team != unit.team:
                e_hits += 1
                # Check Will-o'-Wisp Spell Immunity vs Wizard/Cleric AoE spells!
                if "wisp" in u.spec.name.lower() and unit.spec.name.startswith(("Wizard", "Cleric")):
                    my_board.observe_spell_immunity(round_num, u)
                    hit_strs.append(f"{u.spec.name} IMMUNE!")
                    continue
                sv_roll = rng.randint(1, 20) + u.spec.ref
                passed = sv_roll >= unit.spec.aoe_dc
                my_board.observe_save(round_num, u, "ref", unit.spec.aoe_dc, passed)
                d = max(1, int(round(unit.spec.aoe_dmg * rng.uniform(0.8, 1.2) * (0.5 if passed else 1.0))))
                u.hp = max(0, u.hp - d)
                dmg_dealt += d
                my_board.observe_damage(round_num, u, d)
                hit_strs.append(f"{u.spec.name} -{d}")
            else:
                a_hits += 1
                sv_roll = rng.randint(1, 20) + u.spec.ref
                passed = sv_roll >= unit.spec.aoe_dc
                d = max(1, int(round(unit.spec.aoe_dmg * rng.uniform(0.8, 1.2) * (0.5 if passed else 1.0))))
                u.hp = max(0, u.hp - d)
                hit_strs.append(f"ALLY {u.spec.name} -{d}")
        aoe_stats["casts"] += 1
        aoe_stats["enemy_hits"] += e_hits
        aoe_stats["ally_hits"] += a_hits
        if a_hits > 0:
            aoe_stats["ff_casts"] += 1
        if e_hits >= 2:
            aoe_stats["multi_casts"] += 1
        empty_center = not any(u.alive and (u.x, u.y) == act.aoe_center for u in units)
        if empty_center and e_hits >= 1:
            aoe_stats["empty_square_casts"] += 1
        note = f"fires {shape} AoE @{list(act.aoe_center)}{' [EMPTY SQ]' if empty_center else ''} -> {', '.join(hit_strs)}"
    elif act.kind == "control" and target and unit.ctrl_left > 0:
        unit.ctrl_left -= 1
        if "wisp" in target.spec.name.lower() and unit.spec.name.startswith(("Wizard", "Cleric")):
            my_board.observe_spell_immunity(round_num, target)
            note = f"casts Control on {target.spec.name} -> SPELL IMMUNE!"
        else:
            sv = getattr(target.spec, unit.spec.ctrl_save)
            passed = (rng.randint(1, 20) + sv) >= unit.spec.ctrl_dc
            my_board.observe_save(round_num, target, unit.spec.ctrl_save, unit.spec.ctrl_dc, passed)
            if not passed:
                target.debuff_turns = max(target.debuff_turns, 2)
                note = f"casts Control on {target.spec.name} -> DEBUFFED!"
            else:
                note = f"casts Control on {target.spec.name} -> saved"
    elif act.kind == "defend":
        unit.total_def = 4
        note = "Total Defense"
    else:
        note = f"repositions to {list(act.dest)}"

    en_board.observe_enemy_action(round_num, unit, act, dmg_dealt)
    if unit.debuff_turns > 0:
        unit.debuff_turns -= 1
    if unit.grappled_turns > 0:
        unit.grappled_turns -= 1
    return note


def run_belief_encounter(
    party_specs: List[arena.CreatureSpec],
    monster_specs: List[arena.CreatureSpec],
    party_bot: BeliefTacticalBot,
    monster_bot: BeliefTacticalBot,
    party_k_mode: str,
    monster_k_mode: str,
    seed: int,
    use_exact_aoe: bool = True,
    party_k_bonus: int = 11,   # Lv 6 Wizard/Cleric: 6 ranks + 3 class + 2-4 INT -> +11
    monster_k_bonus: int = 8,
    trace: bool = False,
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

    b0 = BeliefBoard(0, units, rng, party_k_mode, party_k_bonus)
    b1 = BeliefBoard(1, units, rng, monster_k_mode, monster_k_bonus)
    boards = (b0, b1)

    init_order = sorted(units, key=lambda u: (rng.randint(1, 20) + u.spec.init_mod, u.spec.init_mod, -u.uid), reverse=True)
    order_uids = [u.uid for u in init_order]
    aoe_stats = {
        0: {"casts": 0, "enemy_hits": 0, "ally_hits": 0, "ff_casts": 0, "multi_casts": 0, "empty_square_casts": 0},
        1: {"casts": 0, "enemy_hits": 0, "ally_hits": 0, "ff_casts": 0, "multi_casts": 0, "empty_square_casts": 0},
    }
    log = []

    for rnd in range(12):
        for u in units:
            u.aoo_left = 1
        for uid_t in order_uids:
            u = units[uid_t]
            if not u.alive:
                continue
            if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
                break
            pol = party_bot if u.team == 0 else monster_bot
            act = pol.choose_action(u, units, boards[u.team])
            note = apply_action_v2(rng, rnd + 1, u, act, units, boards, use_exact_aoe=use_exact_aoe, aoe_stats=aoe_stats[u.team])
            if trace:
                lbl = u.spec.name if u.team == 0 else f"{u.spec.name} #{u.uid - len(party_specs) + 1}"
                log.append(f"R{rnd+1} {lbl}: {note}")
        if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
            break

    p_units = [u for u in units if u.team == 0]
    m_units = [u for u in units if u.team == 1]
    hp_lost = 1.0 - sum(u.hp for u in p_units) / float(sum(u.spec.hp for u in p_units))
    deaths = sum(1 for u in p_units if not u.alive)
    tpk = 1.0 if deaths == len(p_units) else 0.0
    p_win = 1.0 if (all(not u.alive for u in m_units) and deaths < len(p_units)) else 0.0
    retract0 = sum(b.ac.retracted_count + b.touch_ac.retracted_count + b.max_hp.retracted_count for b in b0.beliefs.values())
    return {
        "party_win": p_win,
        "tpk": tpk,
        "pc_deaths": deaths,
        "hp_lost": hp_lost,
        "lethality": 0.50 * hp_lost + 0.35 * (deaths / 4.0) + 0.15 * tpk,
        "aoe_party": aoe_stats[0],
        "aoe_monster": aoe_stats[1],
        "party_retractions": retract0,
        "party_tms_events": b0.tms_events,
        "monster_tms_events": b1.tms_events,
        "log": log,
    }


def main():
    t0 = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    by_name = {c.name: c for c in pool}
    party = e4.build_benchmark_party()

    exp2_data = json.loads((REPO_ROOT / "out" / "exp2_cma_minimax.json").read_text())
    W = np.array(exp2_data["W_cma_lore"], dtype=float)

    bot_legacy = BeliefTacticalBot(W, use_exact_aoe=False, name="Legacy-3x3")
    bot_exact = BeliefTacticalBot(W, use_exact_aoe=True, name="Exact-Template")

    # ========================================================================
    # Experiment 6A: Enemy-Centered 3x3 vs Full-Grid Zero-FF Template Placement
    # ========================================================================
    print("=== EXP 6A: EXACT FULL-GRID ZERO-FF TEMPLATE PLACEMENT vs LEGACY ENEMY-CENTERED 3x3 ===")
    aoe_cases = [
        ("2x Young Brine Dragon", [by_name["Young Brine Dragon"]] * 2),
        ("2x Brain Ooze", [by_name["Brain Ooze"]] * 2),
        ("2x Young White Dragon", [by_name["Young White Dragon"]] * 2),
        ("2x Drider", [by_name["Drider"]] * 2),
    ]
    exp6a = {}
    for label, m_specs in aoe_cases:
        res_pair = {}
        for mode_nm, bot_use, exact_flag in [("legacy_3x3", bot_legacy, False), ("exact_grid", bot_exact, True)]:
            p_win = tpk = 0.0
            p_casts = p_eh = p_ah = p_ff = p_multi = p_emp = 0
            m_casts = m_eh = m_ah = m_ff = m_multi = 0
            n_tr = 50
            for s in range(n_tr):
                r = run_belief_encounter(party, m_specs, bot_use, bot_use, "pf1_roll", "pf1_roll", seed=9000 + s, use_exact_aoe=exact_flag)
                p_win += r["party_win"]
                tpk += r["tpk"]
                ap = r["aoe_party"]
                am = r["aoe_monster"]
                p_casts += ap["casts"]; p_eh += ap["enemy_hits"]; p_ah += ap["ally_hits"]; p_ff += ap["ff_casts"]; p_multi += ap["multi_casts"]; p_emp += ap["empty_square_casts"]
                m_casts += am["casts"]; m_eh += am["enemy_hits"]; m_ah += am["ally_hits"]; m_ff += am["ff_casts"]; m_multi += am["multi_casts"]
            res_pair[mode_nm] = {
                "party_win_pct": round(100 * p_win / n_tr, 1),
                "tpk_pct": round(100 * tpk / n_tr, 1),
                "party_targets_per_aoe": round(p_eh / max(1, p_casts), 2),
                "party_ff_rate_pct": round(100 * p_ff / max(1, p_casts), 1),
                "party_multi_pct": round(100 * p_multi / max(1, p_casts), 1),
                "party_empty_sq_pct": round(100 * p_emp / max(1, p_casts), 1),
                "monster_targets_per_aoe": round(m_eh / max(1, m_casts), 2),
                "monster_ff_rate_pct": round(100 * m_ff / max(1, m_casts), 1),
            }
        exp6a[label] = res_pair
        L, E = res_pair["legacy_3x3"], res_pair["exact_grid"]
        print(
            f"  {label:24s} | Party AoE hits: {L['party_targets_per_aoe']:.2f}->{E['party_targets_per_aoe']:.2f} "
            f"| FF: {L['party_ff_rate_pct']:4.1f}%->{E['party_ff_rate_pct']:4.1f}% "
            f"| Multi: {L['party_multi_pct']:4.1f}%->{E['party_multi_pct']:4.1f}% "
            f"| EmptySq: {E['party_empty_sq_pct']:4.1f}% | Win: {L['party_win_pct']:4.1f}%->{E['party_win_pct']:4.1f}%"
        )

    # ========================================================================
    # Experiment 6B: Value of Knowledge (Blind vs PF1 Roll vs Full Lore vs Omniscient)
    # ========================================================================
    print("\n=== EXP 6B: VALUE OF KNOWLEDGE (Propagator Belief Board + TMS) ===")
    regimes = ["blind", "pf1_roll", "full_lore", "omniscient"]
    cases_6b = [
        ("Young Brine Dragon", [by_name["Young Brine Dragon"]] * 2, 70),
        ("Brain Ooze", [by_name["Brain Ooze"]] * 2, 70),
        ("Will-o'-Wisp", [by_name["Will-o'-Wisp"]] * 2, 70),
    ]
    exp6b = {}
    for cname, m_specs, n_tr in cases_6b:
        exp6b[cname] = {}
        print(f"\n  [{cname}] (n={n_tr} trials/regime, monsters run pf1_roll):")
        for reg in regimes:
            pw = tpk = leth = deaths = retr = 0.0
            for s in range(n_tr):
                r = run_belief_encounter(party, m_specs, bot_exact, bot_exact, reg, "pf1_roll", seed=12000 + s, use_exact_aoe=True)
                pw += r["party_win"]
                tpk += r["tpk"]
                leth += r["lethality"]
                deaths += r["pc_deaths"]
                retr += r["party_retractions"]
            row = {
                "party_win_pct": round(100 * pw / n_tr, 1),
                "tpk_pct": round(100 * tpk / n_tr, 1),
                "lethality": round(leth / n_tr, 3),
                "avg_deaths": round(deaths / n_tr, 2),
                "avg_tms_retractions": round(retr / n_tr, 2),
            }
            exp6b[cname][reg] = row
            print(f"    {reg:11s}: PartyWin={row['party_win_pct']:5.1f}% | TPK={row['tpk_pct']:5.1f}% | Deaths={row['avg_deaths']:.2f} | TMS Retractions={row['avg_tms_retractions']:.2f}/fight")

    # Broad 40-Monster Stratified CR 5-7 Bestiary Pool (Knowledge Value across diverse creatures!)
    rng_pool = random.Random(2026)
    cr57 = [c for c in pool if 5.0 <= c.cr <= 7.0]
    strat40 = rng_pool.sample(cr57, 40)
    exp6b["40-Monster CR 5-7 Pool"] = {}
    print(f"\n  [40-Monster Stratified CR 5-7 Pool] (40 creatures x 6 trials = 240 battles/regime):")
    for reg in regimes:
        pw = tpk = leth = deaths = retr = 0.0
        tot = 0
        for ci, sp in enumerate(strat40):
            for s in range(6):
                r = run_belief_encounter(party, [sp, sp], bot_exact, bot_exact, reg, "pf1_roll", seed=20000 + ci * 20 + s, use_exact_aoe=True)
                pw += r["party_win"]
                tpk += r["tpk"]
                leth += r["lethality"]
                deaths += r["pc_deaths"]
                retr += r["party_retractions"]
                tot += 1
        row = {
            "party_win_pct": round(100 * pw / tot, 1),
            "tpk_pct": round(100 * tpk / tot, 1),
            "lethality": round(leth / tot, 3),
            "avg_deaths": round(deaths / tot, 2),
            "avg_tms_retractions": round(retr / tot, 2),
        }
        exp6b["40-Monster CR 5-7 Pool"][reg] = row
        print(f"    {reg:11s}: PartyWin={row['party_win_pct']:5.1f}% | TPK={row['tpk_pct']:5.1f}% | Deaths={row['avg_deaths']:.2f} | TMS Retractions={row['avg_tms_retractions']:.2f}/fight")

    # ========================================================================
    # Capture Live TMS Belief Trace on Blind Brain Ooze + Empty-Square AoE Snapshot!
    # ========================================================================
    best_trace = None
    for s in range(12000, 12040):
        tr = run_belief_encounter(party, [by_name["Brain Ooze"]] * 2, bot_exact, bot_exact, "blind", "pf1_roll", seed=s, use_exact_aoe=True, trace=True)
        has_retract = tr["party_retractions"] >= 2
        has_empty_multi = tr["aoe_party"]["multi_casts"] >= 1 and tr["aoe_party"]["empty_square_casts"] >= 1
        if has_retract and has_empty_multi:
            best_trace = tr
            best_trace["seed"] = s
            break
    if best_trace is None:
        best_trace = run_belief_encounter(party, [by_name["Brain Ooze"]] * 2, bot_exact, bot_exact, "blind", "pf1_roll", seed=12002, use_exact_aoe=True, trace=True)
        best_trace["seed"] = 12002

    print(f"\n=== LIVE TMS BELIEF TRACE (Blind Party vs 2x Brain Ooze, seed={best_trace['seed']}) ===")
    for ev in best_trace["party_tms_events"][:12]:
        print(f"  [Party TMS] ({ev['target']}) {ev['event']}")
    for ev in best_trace["monster_tms_events"][:4]:
        print(f"  [Ooze  TMS] ({ev['target']}) {ev['event']}")
    print("  Sample Combat Log (first 10 turns):")
    for line in best_trace["log"][:10]:
        print("   ", line)

    out = {
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "exp6a_aoe_geometry": exp6a,
        "exp6b_value_of_knowledge": exp6b,
        "brain_ooze_tms_trace": {
            "seed": best_trace["seed"],
            "party_win": best_trace["party_win"],
            "party_retractions": best_trace["party_retractions"],
            "aoe_party": best_trace["aoe_party"],
            "party_tms_events": best_trace["party_tms_events"][:16],
            "monster_tms_events": best_trace["monster_tms_events"][:8],
            "log": best_trace["log"][:16],
        },
    }
    (REPO_ROOT / "out" / "exp6_knowledge_and_aoe.json").write_text(json.dumps(out, indent=2))
    print(f"\nFinished Experiment 6 in {out['elapsed_sec']}s -> out/exp6_knowledge_and_aoe.json")


if __name__ == "__main__":
    main()
