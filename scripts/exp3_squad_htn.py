#!/usr/bin/env python3
"""
Experiment 3: Squad-Level Tactical Assignment via HTN + Linear Sum Assignment (SquadHTNBot).

Zero-training, deterministic, purely rule-based squad tactics for Pathfinder 1e 3v3 skirmishes:
  - Low-INT creatures (int_tier <= 2: Mindless/Animal/Instinctive) act independently using
    standard 1-step ArchetypeUtilityBot(W_HAND), faithful to their cognitive profile.
  - Tactical & Genius creatures (int_tier >= 3) invoke a fast Squad Commander:
      1. Lanchester Threat-to-HP Target Triage (optimal elimination ordering)
      2. Top-Level HTN Squad Doctrine Selector (CLUSTER_SHATTER / FOCUS_EXECUTE / BREACH_AND_PIN)
      3. Exact Bipartite Role Assignment via scipy.optimize.linear_sum_assignment across 4 roles
         scored on a unified HP-swing combat value scale:
           - PRIMARY_STRIKER     : Focus & finish primary target (minimizing overkill waste)
           - FLANK_PIN           : Establish flanking (+2 hit / Sneak) or pin enemy backliners
           - AOE_CONTROL         : Clean multi-target AoE (FF-safe) or weak-save Control SLA
           - OVERWATCH_SECONDARY : Redirect surplus firepower to secondary target or support focus
      4. Role-Specific HTN Turn-Plan Decomposition with Expected Overkill Prevention,
         Two-Way AoE Friendly-Fire Avoidance, Exact AoO Costing, and Retaliation Awareness.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, str(Path(__file__).parent))
import pf1_arena as arena
import tournament as tm

ROLE_NAMES = (
    "PRIMARY_STRIKER",
    "FLANK_PIN",
    "AOE_CONTROL",
    "OVERWATCH_SECONDARY",
)
ROLE_PRIMARY_STRIKER = 0
ROLE_FLANK_PIN = 1
ROLE_AOE_CONTROL = 2
ROLE_OVERWATCH_SECONDARY = 3

DOCTRINE_NAMES = (
    "CLUSTER_SHATTER",
    "FOCUS_EXECUTE",
    "BREACH_AND_PIN",
)


@dataclass
class SquadPlan:
    doctrine: str
    tactical_uids: Tuple[int, ...]
    assignments: Dict[int, int]  # uid -> role index
    target_order: Tuple[int, ...]  # enemy uids ordered by Lanchester priority
    primary_uid: int
    secondary_uid: int
    primary_solo_covered_by: int  # uid of ally that can reliably solo-kill primary (-1 if none)
    primary_focus_killable: bool  # True if squad combined strike dmg can kill primary this round
    planned_aoe_center: Optional[Tuple[int, int]]  # blast center claimed by AOE_CONTROL ally
    planned_aoe_owner: int
    backline_pin_uid: int  # best unpinned enemy backliner to disrupt (-1 if none)
    enemy_threats: Dict[int, float]


def make_htn_telemetry() -> Dict[str, Any]:
    return {
        "total_decisions": 0,
        "low_int_fallback_turns": 0,
        "tactical_turns": 0,
        "multi_tactical_turns": 0,
        "distinct_role_turns": 0,
        "role_counts": {r: 0 for r in ROLE_NAMES},
        "doctrine_counts": {d: 0 for d in DOCTRINE_NAMES},
        "overkill_redirects": 0,
        "economy_of_force_saves": 0,
        "flank_opportunities_taken": 0,
        "backline_pins_taken": 0,
        "ff_aoe_avoided": 0,
        "aoe_zone_dodges": 0,
        "weak_save_ctrl_plans": 0,
        "diverged_from_hand": 0,
    }


def _perceived_save(observer: arena.UnitState, target: arena.UnitState, save_attr: str) -> float:
    """INT-gated save perception matching tournament.py action_features."""
    true_sv = float(getattr(target.spec, save_attr))
    if observer.spec.int_tier >= 4:
        return true_sv
    if observer.spec.int_tier == 3:
        return 0.80 * true_sv + 0.20 * 5.0
    if observer.spec.int_tier == 2:
        return 0.45 * true_sv + 0.55 * 5.0
    return 5.0


def _is_backliner(e: arena.UnitState) -> bool:
    """Identify enemy ranged/caster/control threats vulnerable to melee pinning AoOs."""
    return bool(
        e.spec.ranged_full
        or e.ctrl_left > 0
        or (e.spec.aoe_dmg > 0 and e.spec.dom_arch in (0, 3))
    )


def _enemy_full_and_single_dpr(e: arena.UnitState, ref_ally: arena.UnitState) -> Tuple[float, float]:
    """Return (un-debuffed full DPR, single-attack/debuffed DPR) of enemy e against ref_ally."""
    full_m = arena.expected_attack_dmg(e, e.spec.melee_full, ref_ally) if e.spec.melee_full else 0.0
    sing_m = arena.expected_attack_dmg(e, (e.spec.melee_single,), ref_ally) if e.spec.melee_single else 0.0
    full_r = arena.expected_attack_dmg(e, e.spec.ranged_full, ref_ally) if e.spec.ranged_full else 0.0
    sing_r = arena.expected_attack_dmg(e, (e.spec.ranged_single,), ref_ally) if e.spec.ranged_single else 0.0
    return max(full_m, full_r), max(sing_m, sing_r)


def _estimate_enemy_threat(e: arena.UnitState, allies: List[arena.UnitState]) -> float:
    """Estimate enemy's per-turn tactical threat (HP-swing equivalent) against our alive squad."""
    if not allies:
        return 10.0
    nearest_ally = min(allies, key=lambda a: arena.cheb_dist(e.x, e.y, a.x, a.y))
    full_dpr, sing_dpr = _enemy_full_and_single_dpr(e, nearest_ally)
    threat = max(full_dpr if e.debuff_turns == 0 else sing_dpr * 0.85, 6.0)
    if e.spec.aoe_dmg > 0 and e.aoe_cd == 0:
        max_ally_cluster = max(
            sum(1 for al in allies if arena.cheb_dist(al.x, al.y, a0.x, a0.y) <= 2)
            for a0 in allies
        )
        threat += e.spec.aoe_dmg * (0.45 + 0.35 * min(2, max_ally_cluster))
    if e.ctrl_left > 0:
        threat += 7.5
    if e.spec.fast_heal > 0:
        threat += 1.6 * e.spec.fast_heal
    return threat


def _estimate_control_hp_value(
    caster: arena.UnitState,
    target: arena.UnitState,
    allies: List[arena.UnitState],
    min_perc_sv: float,
    overkill_prevention: bool,
) -> Tuple[float, float, bool]:
    """
    Estimate expected HP-swing equivalent of landing a Control SLA on target.
    Returns (hp_equiv, fail_prob, is_weak_save).
    """
    psv = _perceived_save(caster, target, caster.spec.ctrl_save)
    pf = arena.fail_save_prob(caster.spec.ctrl_dc, int(round(psv)))
    is_weak = psv <= min_perc_sv + 1.0

    nearest_ally = min(allies, key=lambda a: arena.cheb_dist(target.x, target.y, a.x, a.y))
    full_dpr, sing_dpr = _enemy_full_and_single_dpr(target, nearest_ally)
    # Debuff lasts 2 rounds: denies full attack (full - single) + -2 atk / -2 AC (~5 HP/round)
    denied_dpr = max(0.0, full_dpr - sing_dpr)
    hp_frac = target.hp / float(target.spec.hp)
    # Discount by target health (debuffing a nearly-dead foe wastes the 2-round duration)
    dur_factor = 0.35 + 0.85 * hp_frac
    hp_eq = pf * (1.25 * denied_dpr + 6.5) * dur_factor
    if overkill_prevention and hp_frac <= 0.32:
        hp_eq *= 0.30
    return hp_eq, pf, is_weak


def _estimate_ally_strike_on(
    ally: arena.UnitState,
    enemy: arena.UnitState,
    units: List[arena.UnitState],
) -> Tuple[float, bool, bool, str]:
    """
    Fast analytical estimate of ally's best single-target weapon strike on enemy this turn.
    Returns (expected_dmg, can_flank, is_ranged, mode).
    """
    best_dmg = 0.0
    best_flank = False
    best_ranged = False
    best_mode = "none"

    dist = arena.cheb_dist(ally.x, ally.y, enemy.x, enemy.y)
    move_sq = ally.max_move_sq
    can_fly = ally.spec.fly_sq > 0
    melee_height_ok = (not enemy.aloft) or can_fly or (ally.spec.reach_sq >= 3)

    # 1. Full melee (stand or 5-ft step)
    if ally.spec.melee_full and ally.debuff_turns == 0 and melee_height_ok:
        step_reach = ally.spec.reach_sq + (1 if ally.grappled_turns == 0 else 0)
        if dist <= step_reach and (ally.aloft == enemy.aloft or ally.spec.reach_sq >= 3):
            fl = arena.is_flanking(ally.x, ally.y, enemy, units, ally.team, ally.uid)
            if not fl and ally.grappled_turns == 0 and not enemy.aloft:
                occ = arena.occupied_tiles(units, ally.uid)
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nx, ny = ally.x + dx, ally.y + dy
                        if (
                            arena.valid_tile(nx, ny, occ, ally.aloft)
                            and arena.cheb_dist(nx, ny, enemy.x, enemy.y) <= ally.spec.reach_sq
                            and arena.is_flanking(nx, ny, enemy, units, ally.team, ally.uid)
                        ):
                            fl = True
                            break
                    if fl:
                        break
            ed = arena.expected_attack_dmg(ally, ally.spec.melee_full, enemy, is_flank=fl)
            if ed > best_dmg:
                best_dmg = ed
                best_flank = fl
                best_ranged = False
                best_mode = "full_melee"

    # 2. Move melee / Charge (with Pounce)
    if ally.spec.melee_single and move_sq > 0 and melee_height_ok and dist <= move_sq + ally.spec.reach_sq:
        fl = False
        if not enemy.aloft:
            for al in units:
                if al.alive and al.team == ally.team and al.uid != ally.uid and not al.aloft:
                    if arena.cheb_dist(al.x, al.y, enemy.x, enemy.y) <= al.spec.reach_sq:
                        fl = True
                        break
        if ally.spec.has_pounce and ally.spec.melee_full and ally.debuff_turns == 0 and dist >= ally.spec.reach_sq + 2:
            ed = arena.expected_attack_dmg(ally, ally.spec.melee_full, enemy, atk_mod=2, is_flank=fl)
            mode = "charge"
        else:
            ed = arena.expected_attack_dmg(ally, (ally.spec.melee_single,), enemy, is_flank=fl)
            mode = "move_melee"
        if ed > best_dmg:
            best_dmg = ed
            best_flank = fl
            best_ranged = False
            best_mode = mode

    # 3. Ranged full or kite-ranged
    if ally.spec.ranged_full:
        if dist <= ally.spec.ranged_range_sq:
            cov = arena.has_cover(ally.x, ally.y, enemy.x, enemy.y)
            entries = ally.spec.ranged_full if ally.debuff_turns == 0 else (ally.spec.ranged_single,)
            ed = arena.expected_attack_dmg(ally, entries, enemy, cover=cov)
            if ed > best_dmg:
                best_dmg = ed
                best_flank = False
                best_ranged = True
                best_mode = "ranged"
        elif dist <= ally.spec.ranged_range_sq + move_sq and ally.spec.ranged_single:
            ed = arena.expected_attack_dmg(ally, (ally.spec.ranged_single,), enemy, cover=False)
            if ed > best_dmg:
                best_dmg = ed
                best_flank = False
                best_ranged = True
                best_mode = "ranged"

    return best_dmg, best_flank, best_ranged, best_mode


def _eval_aoe_center(
    caster: arena.UnitState,
    center: Tuple[int, int],
    units: List[arena.UnitState],
    cap_overkill: bool,
) -> Dict[str, float]:
    """Evaluate expected enemy/ally impact of a 3x3 AoE blast at center."""
    cx, cy = center
    e_dmg = 0.0
    e_raw = 0.0
    e_hp_frac = 0.0
    e_hits = 0
    e_kills = 0
    a_dmg = 0.0
    a_hits = 0
    a_kills = 0
    a_crit_hits = 0
    for u in units:
        if not u.alive or u.uid == caster.uid:
            continue
        if arena.cheb_dist(u.x, u.y, cx, cy) <= 1:
            pf = arena.fail_save_prob(caster.spec.aoe_dc, u.spec.ref)
            exp_d = caster.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
            if u.team != caster.team:
                e_hits += 1
                e_raw += exp_d
                eff = min(exp_d, float(u.hp)) if cap_overkill else exp_d
                e_dmg += eff
                e_hp_frac += eff / max(15.0, float(u.spec.hp))
                if exp_d >= u.hp:
                    e_kills += 1
            else:
                a_hits += 1
                a_dmg += exp_d
                if exp_d >= u.hp:
                    a_kills += 1
                if u.hp / float(u.spec.hp) < 0.40:
                    a_crit_hits += 1
    return {
        "e_dmg": e_dmg,
        "e_raw": e_raw,
        "e_hp_frac": e_hp_frac,
        "e_hits": float(e_hits),
        "e_kills": float(e_kills),
        "a_dmg": a_dmg,
        "a_hits": float(a_hits),
        "a_kills": float(a_kills),
        "a_crit_hits": float(a_crit_hits),
    }


def _best_aoe_option(
    caster: arena.UnitState,
    enemies: List[arena.UnitState],
    units: List[arena.UnitState],
    overkill_prevention: bool,
    ff_avoidance: bool,
) -> Tuple[float, Optional[Tuple[int, int]], Dict[str, float]]:
    """Find best reachable enemy-centered AoE blast in HP-swing units."""
    if caster.spec.aoe_dmg <= 0 or caster.aoe_cd > 0:
        return -100.0, None, {}
    max_reach = caster.spec.aoe_range_sq + caster.max_move_sq
    best_sc = -100.0
    best_ctr = None
    best_info: Dict[str, float] = {}
    for e in enemies:
        if arena.cheb_dist(caster.x, caster.y, e.x, e.y) > max_reach:
            continue
        info = _eval_aoe_center(caster, (e.x, e.y), units, cap_overkill=overkill_prevention)
        if ff_avoidance:
            ff_pen = 1.35 * info["a_dmg"] + 32.0 * info["a_kills"] + 14.0 * info["a_crit_hits"]
            if info["a_hits"] > 0 and info["e_hits"] <= 1:
                ff_pen += 22.0
            sc = info["e_dmg"] + 18.0 * info["e_kills"] - ff_pen
            if info["e_hits"] >= 2 and info["a_hits"] == 0:
                sc += 8.0
        else:
            sc = info["e_raw"] + 14.0 * info["e_kills"] - 0.85 * info["a_dmg"]
            if info["e_hits"] >= 2:
                sc += 4.0
        if sc > best_sc:
            best_sc = sc
            best_ctr = (e.x, e.y)
            best_info = info
    return best_sc, best_ctr, best_info


def _best_ctrl_option(
    caster: arena.UnitState,
    enemies: List[arena.UnitState],
    allies: List[arena.UnitState],
    primary_uid: int,
    primary_solo_covered: bool,
    overkill_prevention: bool,
) -> Tuple[float, int, float]:
    """Find best INT-faithful weak-save Control SLA target in HP-swing units."""
    if caster.ctrl_left <= 0:
        return -100.0, -1, 0.0
    max_reach = caster.spec.ctrl_range_sq + caster.max_move_sq
    avail = [
        e for e in enemies
        if e.debuff_turns == 0 and arena.cheb_dist(caster.x, caster.y, e.x, e.y) <= max_reach
    ]
    if not avail:
        return -100.0, -1, 0.0

    min_perc_sv = min(_perceived_save(caster, e, caster.spec.ctrl_save) for e in enemies)
    best_sc = -100.0
    best_uid = -1
    best_pf = 0.0
    for e in avail:
        hp_eq, pf, is_weak = _estimate_control_hp_value(
            caster, e, allies, min_perc_sv, overkill_prevention
        )
        sc = hp_eq * (1.18 if is_weak else 0.72)
        if overkill_prevention and primary_solo_covered and e.uid == primary_uid:
            sc *= 0.25
        if sc > best_sc:
            best_sc = sc
            best_uid = e.uid
            best_pf = pf
    return best_sc, best_uid, best_pf


def _action_expected_damage(
    unit: arena.UnitState,
    act: arena.Action,
    units: List[arena.UnitState],
) -> Tuple[float, Optional[arena.UnitState], bool]:
    """Compute exact expected direct damage of a weapon attack action."""
    if act.kind not in ("full_melee", "move_melee", "charge", "ranged"):
        return 0.0, None, False
    target = next((u for u in units if u.alive and u.uid == act.target_uid and u.team != unit.team), None)
    if target is None:
        return 0.0, None, False
    dist_moved = arena.cheb_dist(unit.x, unit.y, act.dest[0], act.dest[1])
    if act.kind == "full_melee" and unit.spec.melee_full:
        fl = arena.is_flanking(act.dest[0], act.dest[1], target, units, unit.team, unit.uid)
        return arena.expected_attack_dmg(unit, unit.spec.melee_full, target, is_flank=fl), target, fl
    if act.kind == "move_melee" and unit.spec.melee_single:
        fl = arena.is_flanking(act.dest[0], act.dest[1], target, units, unit.team, unit.uid)
        return arena.expected_attack_dmg(unit, (unit.spec.melee_single,), target, is_flank=fl), target, fl
    if act.kind == "charge":
        entries = (
            unit.spec.melee_full
            if (unit.spec.has_pounce and unit.spec.melee_full)
            else ((unit.spec.melee_single,) if unit.spec.melee_single else ())
        )
        fl = arena.is_flanking(act.dest[0], act.dest[1], target, units, unit.team, unit.uid)
        return arena.expected_attack_dmg(unit, entries, target, atk_mod=2, is_flank=fl), target, fl
    if act.kind == "ranged" and unit.spec.ranged_full:
        entries = unit.spec.ranged_full if (dist_moved <= 1 and unit.debuff_turns == 0) else (unit.spec.ranged_single,)
        cov = arena.has_cover(act.dest[0], act.dest[1], target.x, target.y)
        return arena.expected_attack_dmg(unit, entries, target, cover=cov), target, False
    return 0.0, target, False


def _expected_aoo_damage(unit: arena.UnitState, act: arena.Action, enemies: List[arena.UnitState]) -> float:
    """Exact expected damage from enemies that get an AoO against this action."""
    if act.provokes_aoo <= 0 or act.kind in ("disengage", "defend"):
        return 0.0
    dist_moved = arena.cheb_dist(unit.x, unit.y, act.dest[0], act.dest[1])
    total = 0.0
    for e in enemies:
        if e.aoo_left <= 0 or not e.spec.melee_single:
            continue
        prov_move = dist_moved > 1 and arena.can_melee_reach(e, e.x, e.y, e.aloft, unit)
        prov_act = (
            act.kind in ("ranged", "control")
            and arena.cheb_dist(e.x, e.y, act.dest[0], act.dest[1]) <= e.spec.reach_sq
            and (e.aloft == act.aloft)
        )
        if prov_move or prov_act:
            total += arena.expected_attack_dmg(e, (e.spec.melee_single,), unit)
    return total


def _expected_retaliation_damage(
    unit: arena.UnitState,
    act: arena.Action,
    enemies: List[arena.UnitState],
    killed_uid: int,
    debuffed_uid: int,
) -> float:
    """Fast expected melee counter-attack exposure at act.dest."""
    dx, dy = act.dest
    fake = unit.copy()
    fake.x, fake.y = dx, dy
    fake.aloft = act.aloft
    fake.charge_ac_pen = 2 if act.kind == "charge" else 0
    fake.total_def = 4 if act.kind == "defend" else 0

    incoming = 0.0
    for e in enemies:
        if e.uid == killed_uid or not e.spec.melee_single:
            continue
        d = arena.cheb_dist(e.x, e.y, dx, dy)
        can_reach_h = (e.aloft == act.aloft) or (e.spec.fly_sq > 0) or (not act.aloft) or (e.spec.reach_sq >= 3)
        if not can_reach_h:
            continue
        is_deb = e.debuff_turns > 0 or (e.uid == debuffed_uid)
        if d <= e.spec.reach_sq + 1 and not is_deb and e.spec.melee_full:
            incoming += arena.expected_attack_dmg(e, e.spec.melee_full, fake)
        elif d <= e.max_move_sq + e.spec.reach_sq:
            entries = (
                e.spec.melee_full
                if (e.spec.has_pounce and not is_deb and e.spec.melee_full)
                else (e.spec.melee_single,)
            )
            ed = arena.expected_attack_dmg(e, entries, fake)
            incoming += (0.55 if not is_deb else 0.35) * ed
    return incoming


class SquadHTNBot:
    """
    Squad-Level Tactical Assignment via HTN + Linear Sum Assignment (scipy.optimize.linear_sum_assignment).

    Exports a clean zero-arg constructor `SquadHTNBot()` and `SquadHTNBot.from_saved()`
    for drop-in use in any PF1e Arena tournament or Grand Showdown.
    """

    def __init__(
        self,
        W_matrix: Optional[np.ndarray] = None,
        overkill_prevention: bool = True,
        ff_avoidance: bool = True,
        name: str = "Squad-HTN",
        track_stats: bool = False,
    ):
        self.W = np.array(tm.W_HAND if W_matrix is None else W_matrix, dtype=float)
        self.overkill_prevention = overkill_prevention
        self.ff_avoidance = ff_avoidance
        self.name = name
        self.low_int_bot = tm.ArchetypeUtilityBot(self.W, "Hand-Fallback")
        self.track_stats = track_stats
        self.stats = make_htn_telemetry()

    @classmethod
    def from_saved(cls, **_kwargs) -> "SquadHTNBot":
        """Rule-based zero-training policy: returns the default configured SquadHTNBot."""
        return cls()

    def reset_stats(self) -> None:
        self.stats = make_htn_telemetry()

    def _build_squad_plan(
        self,
        unit: arena.UnitState,
        units: List[arena.UnitState],
    ) -> SquadPlan:
        allies = sorted(
            [u for u in units if u.alive and u.team == unit.team],
            key=lambda u: u.uid,
        )
        tactical_allies = [u for u in allies if u.spec.int_tier >= 3]
        enemies = sorted(
            [u for u in units if u.alive and u.team != unit.team],
            key=lambda u: u.uid,
        )

        # 1. Lanchester Target Triage: optimal elimination order maximizing threat * squad_dpr / hp
        strike_cache: Dict[Tuple[int, int], Tuple[float, bool, bool, str]] = {}
        enemy_threats: Dict[int, float] = {}
        lanchester_scores: Dict[int, float] = {}

        for e in enemies:
            th = _estimate_enemy_threat(e, allies)
            enemy_threats[e.uid] = th
            squad_dpr = 0.0
            for al in allies:
                st = _estimate_ally_strike_on(al, e, units)
                strike_cache[(al.uid, e.uid)] = st
                squad_dpr += st[0]
            eff_dpr = max(6.0, squad_dpr)
            wound_boost = 1.25 if e.hp < 0.55 * e.spec.hp else 1.0
            kill_boost = 1.45 if squad_dpr >= 0.90 * e.hp else 1.0
            lanchester_scores[e.uid] = (th * eff_dpr * wound_boost * kill_boost) / max(8.0, float(e.hp))

        enemies_ranked = sorted(enemies, key=lambda e: (-lanchester_scores[e.uid], e.hp, e.uid))
        primary = enemies_ranked[0]
        secondary = enemies_ranked[1] if len(enemies_ranked) >= 2 else None

        # Check combined strike damage and cheapest reliable solo-finisher on primary
        tact_strike_sum = sum(strike_cache[(al.uid, primary.uid)][0] for al in tactical_allies)
        primary_focus_killable = tact_strike_sum >= 0.90 * primary.hp

        solo_candidates = []
        for al in tactical_allies:
            dmg1 = strike_cache[(al.uid, primary.uid)][0]
            # Reliable solo finish under d20 roll variance (>= 1.30x remaining HP)
            if dmg1 >= 1.30 * primary.hp:
                # Cheapest reliable finisher minimizes wasted overkill!
                solo_candidates.append((dmg1 - primary.hp, al.uid))
        solo_candidates.sort()
        primary_solo_covered_by = solo_candidates[0][1] if (self.overkill_prevention and solo_candidates) else -1

        # Identify best unpinned enemy backliner for FLANK_PIN
        backline_pin_uid = -1
        best_bp_score = -1.0
        for e in enemies_ranked:
            if not _is_backliner(e) or e.aloft:
                continue
            already_pinned = any(
                al.spec.melee_single is not None
                and not al.aloft
                and arena.cheb_dist(al.x, al.y, e.x, e.y) <= al.spec.reach_sq
                for al in allies
            )
            if already_pinned:
                continue
            bp_sc = enemy_threats[e.uid] * (1.15 if e.uid != primary.uid else 0.95)
            if bp_sc > best_bp_score:
                best_bp_score = bp_sc
                backline_pin_uid = e.uid

        # Precompute AoE & Control options in HP-swing units for each tactical ally
        aoe_opts: Dict[int, Tuple[float, Optional[Tuple[int, int]], Dict[str, float]]] = {}
        ctrl_opts: Dict[int, Tuple[float, int, float]] = {}
        has_cluster_aoe = False
        for al in tactical_allies:
            a_sc, a_ctr, a_info = _best_aoe_option(
                al, enemies_ranked, units, self.overkill_prevention, self.ff_avoidance
            )
            aoe_opts[al.uid] = (a_sc, a_ctr, a_info)
            if a_ctr is not None and a_info.get("e_hits", 0) >= 2 and a_sc >= 22.0:
                if (not self.ff_avoidance) or (a_info.get("a_kills", 0) == 0 and a_info.get("a_crit_hits", 0) == 0):
                    has_cluster_aoe = True
            c_sc, c_uid, c_pf = _best_ctrl_option(
                al,
                enemies_ranked,
                allies,
                primary.uid,
                primary_solo_covered=(primary_solo_covered_by != -1),
                overkill_prevention=self.overkill_prevention,
            )
            ctrl_opts[al.uid] = (c_sc, c_uid, c_pf)

        # 2. HTN Top-Level Doctrine Selector
        if has_cluster_aoe:
            doctrine = "CLUSTER_SHATTER"
        elif primary.hp <= 0.65 * primary.spec.hp or primary_focus_killable:
            doctrine = "FOCUS_EXECUTE"
        else:
            doctrine = "BREACH_AND_PIN"

        # 3. Build K x 4 Affinity Matrix in unified HP-swing units and solve via linear_sum_assignment
        k = len(tactical_allies)
        aff = np.full((k, 4), -25.0, dtype=float)
        primary_kill_val = min(24.0, 0.85 * enemy_threats[primary.uid] + 6.0)

        for i, al in enumerate(tactical_allies):
            kiter_w = al.spec.arch_w[0] + al.spec.arch_w[3]
            melee_w = al.spec.arch_w[1] + al.spec.arch_w[4] + al.spec.arch_w[5]
            raw1, fl1, rng1, mode1 = strike_cache[(al.uid, primary.uid)]

            # Role 0: PRIMARY_STRIKER (Focus & finish target_1; penalize overkill waste!)
            if self.overkill_prevention:
                eff1 = min(raw1, float(primary.hp))
                overkill1 = max(0.0, raw1 - float(primary.hp))
                kill_b = primary_kill_val if raw1 >= 0.95 * primary.hp else (0.35 * primary_kill_val if raw1 >= 0.65 * primary.hp else 0.0)
                aff[i, ROLE_PRIMARY_STRIKER] = (
                    eff1
                    + kill_b
                    - 0.55 * overkill1
                    + (4.0 if doctrine == "FOCUS_EXECUTE" else 0.0)
                    - (8.0 if raw1 <= 0.1 else 0.0)
                )
            else:
                kill_b = primary_kill_val if raw1 >= 0.95 * primary.hp else 0.0
                aff[i, ROLE_PRIMARY_STRIKER] = (
                    raw1 + kill_b + (4.0 if doctrine == "FOCUS_EXECUTE" else 0.0) - (8.0 if raw1 <= 0.1 else 0.0)
                )

            # Role 1: FLANK_PIN (Flank focus target or pin enemy backliner; keep pure kiters out of melee!)
            if al.spec.melee_single is not None and al.grappled_turns == 0 and kiter_w < 0.62:
                flank_target = (
                    secondary
                    if (self.overkill_prevention and primary_solo_covered_by not in (-1, al.uid) and secondary is not None)
                    else primary
                )
                raw_ft, fl_ft, _, mode_ft = strike_cache[(al.uid, flank_target.uid)]
                flank_sc = 0.0
                if mode_ft in ("full_melee", "move_melee", "charge"):
                    eff_ft = min(raw_ft, float(flank_target.hp)) if self.overkill_prevention else raw_ft
                    flank_sc = 0.90 * eff_ft + (10.0 if (fl_ft and al.spec.has_sneak) else (6.0 if fl_ft else 2.0))
                pin_sc = 0.0
                if backline_pin_uid != -1:
                    bp_e = next(e for e in enemies_ranked if e.uid == backline_pin_uid)
                    d_bp = arena.cheb_dist(al.x, al.y, bp_e.x, bp_e.y)
                    if d_bp <= al.max_move_sq + al.spec.reach_sq:
                        raw_bp = strike_cache[(al.uid, bp_e.uid)][0]
                        eff_bp = min(raw_bp, float(bp_e.hp)) if self.overkill_prevention else raw_bp
                        pin_sc = 0.85 * eff_bp + 7.5 + 2.5 * (al.spec.reach_sq - 1)
                        # Do not abandon an existing full_melee on primary just to chase a backliner
                        if mode1 == "full_melee" and backline_pin_uid != primary.uid:
                            pin_sc -= 8.0
                aff[i, ROLE_FLANK_PIN] = (
                    max(flank_sc, pin_sc)
                    + 3.5 * melee_w
                    - 10.0 * kiter_w
                    + (3.0 if doctrine == "BREACH_AND_PIN" else 0.0)
                )
            else:
                aff[i, ROLE_FLANK_PIN] = -45.0

            # Role 2: AOE_CONTROL (Clean cluster AoE or high-leverage weak-save Control SLA)
            a_sc, a_ctr, a_info = aoe_opts[al.uid]
            c_sc, c_uid, _ = ctrl_opts[al.uid]
            if a_ctr is None and c_uid == -1:
                aff[i, ROLE_AOE_CONTROL] = -55.0
            else:
                best_spec = max(a_sc, c_sc)
                doc_b = 7.0 if (doctrine == "CLUSTER_SHATTER" and a_ctr is not None and a_info.get("e_hits", 0) >= 2) else 0.0
                aff[i, ROLE_AOE_CONTROL] = best_spec + doc_b + 3.5 * al.spec.arch_w[0]

            # Role 3: OVERWATCH_SECONDARY (Overkill redirect to target_2 OR safe ranged/aloft focus support)
            if secondary is not None and self.overkill_prevention and primary_solo_covered_by not in (-1, al.uid):
                raw2, _, rng2, _ = strike_cache[(al.uid, secondary.uid)]
                eff2 = min(raw2, float(secondary.hp))
                sec_kill_val = min(22.0, 0.80 * enemy_threats[secondary.uid] + 5.0)
                kill2 = sec_kill_val if raw2 >= 0.95 * secondary.hp else 0.0
                aff[i, ROLE_OVERWATCH_SECONDARY] = (
                    eff2 + kill2 + 4.0 + (3.5 if (rng2 or al.spec.fly_sq > 0) else 0.0)
                )
            else:
                eff1_s = min(raw1, float(primary.hp)) if self.overkill_prevention else raw1
                aff[i, ROLE_OVERWATCH_SECONDARY] = (
                    0.88 * eff1_s + (4.5 if (rng1 or al.spec.fly_sq > 0) else 0.0) + 2.5 * al.spec.arch_w[3]
                )

        row_ind, col_ind = linear_sum_assignment(-aff)
        assignments = {tactical_allies[r].uid: int(c) for r, c in zip(row_ind, col_ind)}

        # Identify whether an AOE_CONTROL ally has claimed a multi-target AoE blast zone
        planned_aoe_center: Optional[Tuple[int, int]] = None
        planned_aoe_owner = -1
        for uid, role in assignments.items():
            if role == ROLE_AOE_CONTROL:
                a_sc, a_ctr, a_info = aoe_opts[uid]
                c_sc, _, _ = ctrl_opts[uid]
                if a_ctr is not None and a_sc >= c_sc and a_info.get("e_hits", 0) >= 2 and a_sc >= 18.0:
                    planned_aoe_center = a_ctr
                    planned_aoe_owner = uid
                    break

        return SquadPlan(
            doctrine=doctrine,
            tactical_uids=tuple(al.uid for al in tactical_allies),
            assignments=assignments,
            target_order=tuple(e.uid for e in enemies_ranked),
            primary_uid=primary.uid,
            secondary_uid=secondary.uid if secondary is not None else -1,
            primary_solo_covered_by=primary_solo_covered_by,
            primary_focus_killable=primary_focus_killable,
            planned_aoe_center=planned_aoe_center,
            planned_aoe_owner=planned_aoe_owner,
            backline_pin_uid=backline_pin_uid,
            enemy_threats=enemy_threats,
        )

    def _score_action_htn(
        self,
        unit: arena.UnitState,
        act: arena.Action,
        units: List[arena.UnitState],
        allies: List[arena.UnitState],
        dials: np.ndarray,
        plan: SquadPlan,
        role: int,
        enemies: List[arena.UnitState],
        has_offensive: bool,
        best_weapon_kills_primary: bool,
        can_full_melee_primary: bool,
        min_perc_ctrl_sv: float,
    ) -> Tuple[float, Dict[str, bool]]:
        """
        Score one candidate action on a unified HP-swing scale (~1.0 unit = 10 HP value),
        combining combat physics, archetype positioning, AoO/retaliation safety, and HTN role plan.
        """
        flags = {
            "overkill_redirect": False,
            "economy_save": False,
            "flank_taken": False,
            "backline_pin": False,
            "ff_avoided": False,
            "aoe_dodged": False,
            "weak_save_ctrl": False,
        }

        sc = 0.0
        ed, target, is_flank = _action_expected_damage(unit, act, units)
        killed_uid = -1
        debuffed_uid = -1

        # ------------------------------------------------------------------
        # 1. Direct Offensive HP-Swing Value (Weapon / AoE / Control)
        # ------------------------------------------------------------------
        if ed > 0.0 and target is not None:
            eff_ed = min(ed, float(target.hp)) if self.overkill_prevention else ed
            sc += eff_ed / 10.0
            sc += 1.9 * (eff_ed / max(15.0, float(target.spec.hp)))
            if ed >= target.hp:
                killed_uid = target.uid
                sc += 2.35 + 0.06 * plan.enemy_threats.get(target.uid, 12.0)
            elif ed >= 0.65 * target.hp:
                sc += 0.85 * (ed / float(target.hp))
            if is_flank:
                # Extra synergy value for establishing flanking geometry for teammates
                sc += 0.85 if unit.spec.has_sneak else 0.50

        elif act.kind == "aoe" and unit.spec.aoe_dmg > 0:
            info = _eval_aoe_center(unit, act.aoe_center, units, cap_overkill=self.overkill_prevention)
            sc += (info["e_dmg"] / 10.0) + 1.85 * info["e_hp_frac"] + 2.8 * info["e_kills"]
            if self.ff_avoidance:
                if info["a_hits"] > 0:
                    ff_cost = 1.35 * (info["a_dmg"] / 10.0) + 4.2 * info["a_kills"] + 1.45 * info["a_crit_hits"]
                    if info["e_hits"] <= 1:
                        ff_cost += 2.2
                    sc -= ff_cost
                    flags["ff_avoided"] = True
                elif info["e_hits"] >= 2:
                    sc += 0.90
            else:
                if info["a_hits"] > 0:
                    sc -= 0.85 * (info["a_dmg"] / 10.0)
                if info["e_hits"] >= 2:
                    sc += 0.45

        elif act.kind == "control" and act.target_uid != -1 and unit.ctrl_left > 0:
            ctrl_tgt = next((e for e in enemies if e.uid == act.target_uid), None)
            if ctrl_tgt is not None:
                hp_eq, pf, is_weak = _estimate_control_hp_value(
                    unit, ctrl_tgt, allies, min_perc_ctrl_sv, self.overkill_prevention
                )
                sc += hp_eq / 10.0
                if is_weak and pf >= 0.45:
                    sc += 0.85 * pf
                    flags["weak_save_ctrl"] = True
                    if pf >= 0.50:
                        debuffed_uid = ctrl_tgt.uid
                else:
                    # Tactical/genius casters avoid blowing Control SLAs on strong saves
                    sc -= 1.35

        # ------------------------------------------------------------------
        # 2. Exact Expected AoO Cost & Retaliation Exposure
        # ------------------------------------------------------------------
        aoo_dmg = _expected_aoo_damage(unit, act, enemies)
        if aoo_dmg > 0.0:
            sc -= 1.65 * (aoo_dmg / 10.0) + 0.80
            if aoo_dmg >= unit.hp:
                sc -= 4.0

        hp_frac = unit.hp / float(unit.spec.hp)
        kiter_w = unit.spec.arch_w[0] + unit.spec.arch_w[3]
        currently_threatened = any(arena.can_melee_reach(e, e.x, e.y, e.aloft, unit) for e in enemies)
        retal_dmg = _expected_retaliation_damage(unit, act, enemies, killed_uid, debuffed_uid)
        # Healthy melee bruisers absorb hits to deal full attacks; wounded units and kiters avoid exposure
        retal_weight = 0.22 + 0.42 * (1.0 - hp_frac) + 0.48 * kiter_w
        sc -= retal_weight * (retal_dmg / 10.0)
        if retal_dmg >= unit.hp and killed_uid == -1 and act.kind not in ("defend", "disengage"):
            sc -= 0.95

        # Penalize reckless non-pounce charges by squishy kiters
        if act.kind == "charge" and not unit.spec.has_pounce and kiter_w > 0.45:
            sc -= 1.8 * kiter_w

        # ------------------------------------------------------------------
        # 3. Archetype Positioning Fidelity (Standoff / Aloft / Engage)
        # ------------------------------------------------------------------
        min_ed = min(arena.cheb_dist(act.dest[0], act.dest[1], e.x, e.y) for e in enemies)
        stand_f = min(min_ed, 6) / 6.0
        sc += 0.55 * dials[6] * stand_f
        if act.aloft:
            sc += 0.45 * dials[7]
            # Extra bonus for hovering safely aloft while still attacking ground-bound enemies
            if act.kind in ("ranged", "aoe", "control") and all(not e.aloft and e.spec.fly_sq == 0 and e.spec.reach_sq < 3 for e in enemies):
                sc += 0.65

        engage_val = 0.0
        if not act.aloft and unit.spec.melee_single:
            for e in enemies:
                if e.uid != killed_uid and not e.aloft and arena.cheb_dist(act.dest[0], act.dest[1], e.x, e.y) <= unit.spec.reach_sq:
                    engage_val += 0.45 + (0.45 if _is_backliner(e) else 0.0)
        sc += 0.35 * dials[10] * min(1.5, engage_val)

        # ------------------------------------------------------------------
        # 4. Anti-Passivity & Smart Advancing / Pinned-Kiter Withdraw
        # ------------------------------------------------------------------
        if act.kind == "defend":
            if has_offensive:
                sc -= 2.4 if hp_frac > 0.28 else 0.4
            else:
                sc -= 1.2
        elif act.kind == "disengage":
            if act.target_uid != -1:
                # Advance move toward nearest enemy when out of attack range
                sc += 1.6 if not has_offensive else -1.5
            else:
                # Pure withdraw/kite disengage: allow pinned kiters to escape without eating AoO!
                if has_offensive:
                    if currently_threatened and (kiter_w > 0.45 or hp_frac < 0.45):
                        sc -= 0.45
                    else:
                        sc -= 2.1 if hp_frac > 0.30 else 0.2

        # Two-way AoE zone coordination: melee allies try not to walk into an ally's primed AoE blast
        if (
            self.ff_avoidance
            and plan.planned_aoe_center is not None
            and plan.planned_aoe_owner != unit.uid
            and act.kind in ("full_melee", "move_melee", "charge")
            and killed_uid == -1
        ):
            if arena.cheb_dist(act.dest[0], act.dest[1], plan.planned_aoe_center[0], plan.planned_aoe_center[1]) <= 1:
                sc -= 0.90
                flags["aoe_dodged"] = True

        # ------------------------------------------------------------------
        # 5. HTN Role-Specific Turn-Plan Decomposition
        # ------------------------------------------------------------------
        other_covers_primary = (
            self.overkill_prevention
            and plan.primary_solo_covered_by not in (-1, unit.uid)
            and plan.secondary_uid != -1
        )
        safe_move = (act.provokes_aoo == 0) or (killed_uid != -1)

        if role == ROLE_PRIMARY_STRIKER:
            # Sub-task 1a: Economy-of-Force Finisher on primary target
            if best_weapon_kills_primary and self.overkill_prevention:
                if (
                    act.kind in ("full_melee", "move_melee", "charge", "ranged")
                    and act.target_uid == plan.primary_uid
                    and killed_uid == plan.primary_uid
                ):
                    sc += 1.65
                    flags["economy_save"] = True
                elif act.kind == "control" and act.target_uid == plan.primary_uid:
                    sc -= 2.5
                elif act.kind == "aoe":
                    info = _eval_aoe_center(unit, act.aoe_center, units, cap_overkill=True)
                    if info["e_hits"] <= 1:
                        sc -= 1.8
            # Sub-task 1b: Focus fire on primary target
            if act.kind in ("full_melee", "move_melee", "charge", "ranged") and act.target_uid == plan.primary_uid:
                sc += 1.25
            elif act.kind == "aoe":
                p_e = next(e for e in enemies if e.uid == plan.primary_uid)
                if arena.cheb_dist(p_e.x, p_e.y, act.aoe_center[0], act.aoe_center[1]) <= 1:
                    info = _eval_aoe_center(unit, act.aoe_center, units, cap_overkill=self.overkill_prevention)
                    if info["e_hits"] >= 2 and (not self.ff_avoidance or info["a_hits"] == 0):
                        sc += 1.05

        elif role == ROLE_FLANK_PIN:
            flank_target_uid = plan.secondary_uid if other_covers_primary else plan.primary_uid
            # Sub-task 2a: Establish Flanking on focus/secondary target (without walking through AoOs)
            if act.kind in ("full_melee", "move_melee", "charge") and act.target_uid == flank_target_uid:
                if is_flank and safe_move:
                    sc += 1.85 if unit.spec.has_sneak else 1.35
                    flags["flank_taken"] = True
                    if other_covers_primary and flank_target_uid == plan.secondary_uid:
                        flags["overkill_redirect"] = True
                elif safe_move:
                    sc += 0.85
            # Sub-task 2b: Pin unpinned enemy backliner (without abandoning a full attack on primary or eating AoO)
            if (
                plan.backline_pin_uid != -1
                and act.kind in ("full_melee", "move_melee", "charge")
                and act.target_uid == plan.backline_pin_uid
                and not act.aloft
                and safe_move
            ):
                if (not can_full_melee_primary) or (plan.backline_pin_uid == plan.primary_uid) or other_covers_primary:
                    sc += 1.20 + (0.35 if unit.spec.reach_sq >= 2 else 0.0)
                    flags["backline_pin"] = True
            # Keep melee flankers dealing damage rather than burning weak Control SLAs
            if act.kind == "control" and self.overkill_prevention and other_covers_primary and act.target_uid == plan.primary_uid:
                sc -= 1.8

        elif role == ROLE_AOE_CONTROL:
            # Sub-task 3a: Clean multi-target AoE (priority in CLUSTER_SHATTER)
            if act.kind == "aoe":
                info = _eval_aoe_center(unit, act.aoe_center, units, cap_overkill=self.overkill_prevention)
                if info["e_hits"] >= 2:
                    if not self.ff_avoidance or (info["a_kills"] == 0 and info["a_crit_hits"] == 0):
                        sc += 1.85 if plan.doctrine == "CLUSTER_SHATTER" else 1.20
                elif info["e_hits"] == 1 and (not self.ff_avoidance or info["a_hits"] == 0):
                    if not (self.overkill_prevention and best_weapon_kills_primary and act.target_uid == plan.primary_uid):
                        sc += 0.35
            # Sub-task 3b: Weak-Save Control SLA on healthy high-threat target
            elif act.kind == "control" and act.target_uid != -1:
                ctrl_tgt = next((e for e in enemies if e.uid == act.target_uid), None)
                if ctrl_tgt is not None:
                    _, pf, is_weak = _estimate_control_hp_value(
                        unit, ctrl_tgt, allies, min_perc_ctrl_sv, self.overkill_prevention
                    )
                    ctrl_hp_frac = ctrl_tgt.hp / float(ctrl_tgt.spec.hp)
                    if is_weak and pf >= 0.48 and ctrl_hp_frac > 0.35:
                        sc += 0.90 * pf
                        if other_covers_primary and ctrl_tgt.uid != plan.primary_uid:
                            sc += 0.55
                            flags["overkill_redirect"] = True
                    if self.overkill_prevention and (
                        ctrl_hp_frac <= 0.32 or (other_covers_primary and ctrl_tgt.uid == plan.primary_uid)
                    ):
                        sc -= 2.0
            # Sub-task 3c: Safe Overwatch Fallback when AoE/Control unavailable or blocked by FF
            elif act.kind in ("ranged", "full_melee", "move_melee", "charge"):
                fallback_tgt = plan.secondary_uid if other_covers_primary else plan.primary_uid
                if act.target_uid == fallback_tgt:
                    sc += 0.85
                    if other_covers_primary and fallback_tgt == plan.secondary_uid:
                        flags["overkill_redirect"] = True

        elif role == ROLE_OVERWATCH_SECONDARY:
            if other_covers_primary:
                # Sub-task 4a: Overkill Prevention Redirect -> pressure secondary target!
                if act.kind in ("full_melee", "move_melee", "charge", "ranged") and act.target_uid == plan.secondary_uid:
                    sc += 1.45
                    flags["overkill_redirect"] = True
                elif act.kind in ("full_melee", "move_melee", "charge", "ranged") and act.target_uid == plan.primary_uid:
                    sc -= 0.95
            else:
                # Sub-task 4b: Secondary Focus-Fire Support on primary target
                if act.kind in ("full_melee", "move_melee", "charge", "ranged") and act.target_uid == plan.primary_uid:
                    sc += 1.15
                    if act.kind == "ranged" or act.aloft:
                        sc += 0.25

        return sc, flags

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        if self.track_stats:
            self.stats["total_decisions"] += 1

        enemies = [u for u in units if u.alive and u.team != unit.team]
        if not enemies:
            return arena.Action("defend", (unit.x, unit.y), unit.aloft)

        # Low-INT creatures (Mindless / Animal / Instinctive) run standard 1-step Hand-Utility
        if unit.spec.int_tier <= 2:
            if self.track_stats:
                self.stats["low_int_fallback_turns"] += 1
            return self.low_int_bot.choose_action(unit, units)

        # Tactical & Genius creatures (int_tier >= 3): run Squad Commander (HTN + LSA)
        allies = [u for u in units if u.alive and u.team == unit.team]
        plan = self._build_squad_plan(unit, units)
        role = plan.assignments[unit.uid]

        acts = arena.generate_actions(unit, units)
        dials = self.low_int_bot.get_dials(unit.spec)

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
                ed, _, _ = _action_expected_damage(unit, a, units)
                if ed >= primary_e.hp:
                    best_weapon_kills_primary = True

        min_perc_ctrl_sv = (
            min(_perceived_save(unit, e, unit.spec.ctrl_save) for e in enemies)
            if unit.ctrl_left > 0
            else 0.0
        )

        best_act = acts[0]
        best_sc = -1e9
        best_flags: Dict[str, bool] = {}
        any_aoe_ff_penalized = False

        for a in acts:
            sc, flg = self._score_action_htn(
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
            if flg["ff_avoided"]:
                any_aoe_ff_penalized = True
            if sc > best_sc:
                best_sc = sc
                best_act = a
                best_flags = flg

        if self.track_stats:
            st = self.stats
            st["tactical_turns"] += 1
            st["doctrine_counts"][plan.doctrine] += 1
            st["role_counts"][ROLE_NAMES[role]] += 1
            if len(plan.tactical_uids) >= 2:
                st["multi_tactical_turns"] += 1
                if len(set(plan.assignments.values())) == len(plan.tactical_uids):
                    st["distinct_role_turns"] += 1
            if best_flags.get("overkill_redirect"):
                st["overkill_redirects"] += 1
            if best_flags.get("economy_save"):
                st["economy_of_force_saves"] += 1
            if best_flags.get("flank_taken"):
                st["flank_opportunities_taken"] += 1
            if best_flags.get("backline_pin"):
                st["backline_pins_taken"] += 1
            if any_aoe_ff_penalized and best_act.kind != "aoe":
                st["ff_aoe_avoided"] += 1
            if (
                best_flags.get("aoe_dodged") is False
                and plan.planned_aoe_center is not None
                and plan.planned_aoe_owner != unit.uid
                and best_act.kind in ("full_melee", "move_melee", "charge")
            ):
                if arena.cheb_dist(best_act.dest[0], best_act.dest[1], plan.planned_aoe_center[0], plan.planned_aoe_center[1]) > 1:
                    st["aoe_zone_dodges"] += 1
            if best_flags.get("weak_save_ctrl") and best_act.kind == "control":
                st["weak_save_ctrl_plans"] += 1
            hand_act = self.low_int_bot.choose_action(unit, units)
            if best_act != hand_act:
                st["diverged_from_hand"] += 1

        return best_act


# ============================================================================
# Evaluation Harness
# ============================================================================

def _squad_mean_int_tier(squad: List[arena.CreatureSpec]) -> float:
    return float(np.mean([c.int_tier for c in squad]))


def _squad_tactical_count(squad: List[arena.CreatureSpec]) -> int:
    return sum(1 for c in squad if c.int_tier >= 3)


def evaluate_bot_against_opponents(
    bot: Any,
    opponents: List[Tuple[str, Any]],
    matches: List[Tuple[List[arena.CreatureSpec], List[arena.CreatureSpec], int]],
    measure_timing: bool = True,
) -> Dict[str, Any]:
    """Run mirrored battles on matches against each opponent and collect detailed splits + telemetry."""
    total_tel = arena.make_telemetry()
    bot_time_ms = 0.0
    bot_turns = 0

    class TimedBot:
        def __init__(self, inner):
            self.inner = inner

        def choose_action(self, u, units):
            nonlocal bot_time_ms, bot_turns
            if measure_timing:
                t0 = time.perf_counter()
                a = self.inner.choose_action(u, units)
                bot_time_ms += (time.perf_counter() - t0) * 1000.0
                bot_turns += 1
                return a
            return self.inner.choose_action(u, units)

    wrapped = TimedBot(bot)
    per_opp: Dict[str, Dict[str, Any]] = {}

    split_mean_hi = {"wins": 0.0, "games": 0, "hp_diff": 0.0}
    split_mean_lo = {"wins": 0.0, "games": 0, "hp_diff": 0.0}
    split_tact2_hi = {"wins": 0.0, "games": 0, "hp_diff": 0.0}
    split_tact2_lo = {"wins": 0.0, "games": 0, "hp_diff": 0.0}

    for opp_name, opp_bot in opponents:
        wins = 0.0
        hp_diff = 0.0
        games = 0
        opp_hi_w, opp_hi_g = 0.0, 0
        opp_lo_w, opp_lo_g = 0.0, 0
        opp_t2_hi_w, opp_t2_hi_g = 0.0, 0
        opp_t2_lo_w, opp_t2_lo_g = 0.0, 0

        for sq0, sq1, mseed in matches:
            r1 = arena.run_battle(sq0, sq1, wrapped, opp_bot, seed=mseed, track_telemetry=True)
            w1 = r1["score0"]
            hd1 = r1["hp0"] - r1["hp1"]
            tm.merge_telemetry(total_tel, r1["tel0"])

            r2 = arena.run_battle(sq0, sq1, opp_bot, wrapped, seed=mseed, track_telemetry=True)
            w2 = 1.0 - r2["score0"]
            hd2 = r2["hp1"] - r2["hp0"]
            tm.merge_telemetry(total_tel, r2["tel1"])

            wins += w1 + w2
            hp_diff += hd1 + hd2
            games += 2

            for sq, w, hd in ((sq0, w1, hd1), (sq1, w2, hd2)):
                if _squad_mean_int_tier(sq) >= 3.0:
                    split_mean_hi["wins"] += w
                    split_mean_hi["games"] += 1
                    split_mean_hi["hp_diff"] += hd
                    opp_hi_w += w
                    opp_hi_g += 1
                else:
                    split_mean_lo["wins"] += w
                    split_mean_lo["games"] += 1
                    split_mean_lo["hp_diff"] += hd
                    opp_lo_w += w
                    opp_lo_g += 1

                if _squad_tactical_count(sq) >= 2:
                    split_tact2_hi["wins"] += w
                    split_tact2_hi["games"] += 1
                    split_tact2_hi["hp_diff"] += hd
                    opp_t2_hi_w += w
                    opp_t2_hi_g += 1
                else:
                    split_tact2_lo["wins"] += w
                    split_tact2_lo["games"] += 1
                    split_tact2_lo["hp_diff"] += hd
                    opp_t2_lo_w += w
                    opp_t2_lo_g += 1

        per_opp[opp_name] = {
            "win_rate": round(wins / games, 4),
            "wins": round(wins, 1),
            "games": games,
            "avg_hp_diff": round(hp_diff / games, 4),
            "high_int_mean_ge3_win_rate": round(opp_hi_w / max(1, opp_hi_g), 4),
            "high_int_mean_ge3_games": opp_hi_g,
            "low_int_mean_lt3_win_rate": round(opp_lo_w / max(1, opp_lo_g), 4),
            "low_int_mean_lt3_games": opp_lo_g,
            "tact_ge2_win_rate": round(opp_t2_hi_w / max(1, opp_t2_hi_g), 4),
            "tact_ge2_games": opp_t2_hi_g,
            "tact_lt2_win_rate": round(opp_t2_lo_w / max(1, opp_t2_lo_g), 4),
            "tact_lt2_games": opp_t2_lo_g,
        }

    avg_wr = float(np.mean([v["win_rate"] for v in per_opp.values()]))
    avg_hp = float(np.mean([v["avg_hp_diff"] for v in per_opp.values()]))
    lore = tm.compute_lore_fidelity(total_tel)
    ms_per_turn = bot_time_ms / max(1, bot_turns)

    return {
        "name": getattr(bot, "name", type(bot).__name__),
        "avg_win_rate": round(avg_wr, 4),
        "avg_hp_diff": round(avg_hp, 4),
        "per_opponent": per_opp,
        "int_split": {
            "high_int_mean_ge3": {
                "win_rate": round(split_mean_hi["wins"] / max(1, split_mean_hi["games"]), 4),
                "wins": round(split_mean_hi["wins"], 1),
                "games": split_mean_hi["games"],
                "avg_hp_diff": round(split_mean_hi["hp_diff"] / max(1, split_mean_hi["games"]), 4),
            },
            "low_int_mean_lt3": {
                "win_rate": round(split_mean_lo["wins"] / max(1, split_mean_lo["games"]), 4),
                "wins": round(split_mean_lo["wins"], 1),
                "games": split_mean_lo["games"],
                "avg_hp_diff": round(split_mean_lo["hp_diff"] / max(1, split_mean_lo["games"]), 4),
            },
            "tact_allies_ge2": {
                "win_rate": round(split_tact2_hi["wins"] / max(1, split_tact2_hi["games"]), 4),
                "wins": round(split_tact2_hi["wins"], 1),
                "games": split_tact2_hi["games"],
                "avg_hp_diff": round(split_tact2_hi["hp_diff"] / max(1, split_tact2_hi["games"]), 4),
            },
            "tact_allies_lt2": {
                "win_rate": round(split_tact2_lo["wins"] / max(1, split_tact2_lo["games"]), 4),
                "wins": round(split_tact2_lo["wins"], 1),
                "games": split_tact2_lo["games"],
                "avg_hp_diff": round(split_tact2_lo["hp_diff"] / max(1, split_tact2_lo["games"]), 4),
            },
        },
        "lore": lore,
        "ms_per_turn": round(ms_per_turn, 4),
        "total_turns": bot_turns,
    }


def summarize_htn_stats(st: Dict[str, Any]) -> Dict[str, Any]:
    tact = max(1, st["tactical_turns"])
    multi = max(1, st["multi_tactical_turns"])
    tot = max(1, st["total_decisions"])
    return {
        "total_decisions": st["total_decisions"],
        "tactical_turns": st["tactical_turns"],
        "low_int_fallback_turns": st["low_int_fallback_turns"],
        "tactical_turn_share": round(st["tactical_turns"] / tot, 4),
        "multi_tactical_turns": st["multi_tactical_turns"],
        "distinct_role_turns": st["distinct_role_turns"],
        "distinct_role_rate_when_multi": round(st["distinct_role_turns"] / multi, 4),
        "role_counts": st["role_counts"],
        "role_shares": {r: round(st["role_counts"][r] / tact, 4) for r in ROLE_NAMES},
        "doctrine_counts": st["doctrine_counts"],
        "doctrine_shares": {d: round(st["doctrine_counts"][d] / tact, 4) for d in DOCTRINE_NAMES},
        "overkill_redirects": st["overkill_redirects"],
        "overkill_redirect_rate": round(st["overkill_redirects"] / tact, 4),
        "economy_of_force_saves": st["economy_of_force_saves"],
        "flank_opportunities_taken": st["flank_opportunities_taken"],
        "backline_pins_taken": st["backline_pins_taken"],
        "ff_aoe_avoided": st["ff_aoe_avoided"],
        "aoe_zone_dodges": st["aoe_zone_dodges"],
        "weak_save_ctrl_plans": st["weak_save_ctrl_plans"],
        "diverged_from_hand": st["diverged_from_hand"],
        "divergence_rate_vs_hand": round(st["diverged_from_hand"] / tact, 4),
    }


def run_train_diagnostic() -> None:
    """Optional diagnostic on train_matches only (never used on test_matches for tuning)."""
    pool = arena.load_bestiary_pool(4.0, 7.0)
    train_pool, _ = tm.build_stratified_splits(pool, seed=2026)
    train_matches = tm.sample_balanced_matches(train_pool, n_matches=30, seed=101)
    opponents = [
        ("Greedy-DPR", tm.GreedyDPRBot()),
        ("Hand-Utility", tm.ArchetypeUtilityBot(tm.W_HAND, "Hand-Utility")),
        ("Squad-Utility", tm.SquadUtilityBot(tm.W_HAND)),
        ("GOAP-2Step", tm.GOAP2StepBot(tm.W_HAND, gamma=0.55)),
        ("Minimax-2Ply", tm.Minimax2PlyBot(tm.W_HAND)),
    ]
    bot_full = SquadHTNBot(overkill_prevention=True, ff_avoidance=True, name="Squad-HTN", track_stats=True)
    bot_base = SquadHTNBot(overkill_prevention=False, ff_avoidance=False, name="Squad-HTN-Base", track_stats=False)
    for b in (bot_base, bot_full):
        res = evaluate_bot_against_opponents(b, opponents, train_matches)
        hi = res["int_split"]["high_int_mean_ge3"]["win_rate"] * 100
        lo = res["int_split"]["low_int_mean_lt3"]["win_rate"] * 100
        print(
            f"[TRAIN] {res['name']:15s} | avg={res['avg_win_rate']*100:5.1f}% | "
            + " ".join(f"{k[:5]}={v['win_rate']*100:4.1f}%" for k, v in res["per_opponent"].items())
            + f" | hiINT={hi:4.1f}% loINT={lo:4.1f}% | Lore={res['lore']['total']:5.1f} | {res['ms_per_turn']:.3f}ms"
        )
        print("        Lore detail:", res["lore"])
    print("Train HTN telemetry:", json.dumps(summarize_htn_stats(bot_full.stats), indent=2))


def main() -> None:
    if "--train-diag" in sys.argv:
        run_train_diagnostic()
        return

    t_start = time.perf_counter()
    pool = arena.load_bestiary_pool(4.0, 7.0)
    train_pool, test_pool = tm.build_stratified_splits(pool, seed=2026)
    test_matches = tm.sample_balanced_matches(test_pool, n_matches=30, seed=202)

    opponents = [
        ("Greedy-DPR", tm.GreedyDPRBot()),
        ("Hand-Utility", tm.ArchetypeUtilityBot(tm.W_HAND, "Hand-Utility")),
        ("Squad-Utility", tm.SquadUtilityBot(tm.W_HAND)),
        ("GOAP-2Step", tm.GOAP2StepBot(tm.W_HAND, gamma=0.55)),
        ("Minimax-2Ply", tm.Minimax2PlyBot(tm.W_HAND)),
    ]

    # 1. Primary model: SquadHTNBot (full HTN + LSA + Overkill Prevention + AoE FF Avoidance)
    bot_full_timed = SquadHTNBot(
        W_matrix=tm.W_HAND,
        overkill_prevention=True,
        ff_avoidance=True,
        name="Squad-HTN",
        track_stats=False,
    )
    res_full = evaluate_bot_against_opponents(bot_full_timed, opponents, test_matches, measure_timing=True)

    # Separate deterministic telemetry pass (no overhead added to ms_per_turn)
    bot_full_tel = SquadHTNBot(
        W_matrix=tm.W_HAND,
        overkill_prevention=True,
        ff_avoidance=True,
        name="Squad-HTN",
        track_stats=True,
    )
    _ = evaluate_bot_against_opponents(bot_full_tel, opponents, test_matches, measure_timing=False)
    htn_telemetry = summarize_htn_stats(bot_full_tel.stats)

    # 2. Ablation variant: SquadHTN-Base (HTN + LSA WITHOUT Overkill Prevention & AoE FF Avoidance)
    bot_base = SquadHTNBot(
        W_matrix=tm.W_HAND,
        overkill_prevention=False,
        ff_avoidance=False,
        name="Squad-HTN-Base",
        track_stats=False,
    )
    res_base = evaluate_bot_against_opponents(bot_base, opponents, test_matches, measure_timing=True)

    # 3. Direct reference baselines on the exact same high-INT vs low-INT squad splits
    ref_hand = evaluate_bot_against_opponents(
        tm.ArchetypeUtilityBot(tm.W_HAND, "Hand-Utility"), opponents, test_matches, measure_timing=True
    )
    ref_squad = evaluate_bot_against_opponents(
        tm.SquadUtilityBot(tm.W_HAND), opponents, test_matches, measure_timing=True
    )

    elapsed = round(time.perf_counter() - t_start, 2)

    print("=== EXPERIMENT 3: SQUAD-LEVEL HTN + LINEAR SUM ASSIGNMENT (HELD-OUT TEST) ===")
    print(
        f"Pool={len(pool)} | Train={len(train_pool)} | Test={len(test_pool)} | "
        f"Test matches={len(test_matches)} (60 mirrored games/opponent)"
    )
    print()
    header = (
        f"{'Model':17s} | {'Avg%':6s} | {'Greedy':6s} | {'Hand':6s} | {'Squad':6s} | "
        f"{'GOAP':6s} | {'Minimax':7s} | {'Hi-INT':6s} | {'Lo-INT':6s} | {'Lore':5s} | {'ms/t':6s}"
    )
    print(header)
    print("-" * len(header))
    for r in (ref_hand, ref_squad, res_base, res_full):
        po = r["per_opponent"]
        hi = r["int_split"]["high_int_mean_ge3"]["win_rate"] * 100
        lo = r["int_split"]["low_int_mean_lt3"]["win_rate"] * 100
        print(
            f"{r['name']:17s} | {r['avg_win_rate']*100:5.1f}% | "
            f"{po['Greedy-DPR']['win_rate']*100:5.1f}% | "
            f"{po['Hand-Utility']['win_rate']*100:5.1f}% | "
            f"{po['Squad-Utility']['win_rate']*100:5.1f}% | "
            f"{po['GOAP-2Step']['win_rate']*100:5.1f}% | "
            f"{po['Minimax-2Ply']['win_rate']*100:6.1f}% | "
            f"{hi:5.1f}% | {lo:5.1f}% | {r['lore']['total']:5.1f} | {r['ms_per_turn']:6.3f}"
        )

    print("\n=== INT SPLIT COMPARISON (MEAN_INT_TIER >= 3 vs < 3, AND >= 2 TACTICAL ALLIES) ===")
    for r in (ref_hand, ref_squad, res_base, res_full):
        sp = r["int_split"]
        print(
            f"  {r['name']:16s}: "
            f"mean>=3={sp['high_int_mean_ge3']['win_rate']*100:5.1f}% (n={sp['high_int_mean_ge3']['games']}) vs "
            f"mean<3={sp['low_int_mean_lt3']['win_rate']*100:5.1f}% (n={sp['low_int_mean_lt3']['games']}) | "
            f"tact>=2={sp['tact_allies_ge2']['win_rate']*100:5.1f}% (n={sp['tact_allies_ge2']['games']}) vs "
            f"tact<2={sp['tact_allies_lt2']['win_rate']*100:5.1f}% (n={sp['tact_allies_lt2']['games']})"
        )

    print("\n=== SQUAD-HTN ROLE-ASSIGNMENT & COORDINATION TELEMETRY ===")
    print(
        f"  Tactical turns: {htn_telemetry['tactical_turns']}/{htn_telemetry['total_decisions']} "
        f"({htn_telemetry['tactical_turn_share']:.1%}) | "
        f"Multi-tactical turns: {htn_telemetry['multi_tactical_turns']} | "
        f"Distinct role rate: {htn_telemetry['distinct_role_rate_when_multi']:.1%}"
    )
    print(f"  Role shares    : {htn_telemetry['role_shares']}")
    print(f"  Doctrine shares: {htn_telemetry['doctrine_shares']}")
    print(
        f"  Coordination triggers: overkill_redirects={htn_telemetry['overkill_redirects']}, "
        f"economy_saves={htn_telemetry['economy_of_force_saves']}, "
        f"flanks={htn_telemetry['flank_opportunities_taken']}, "
        f"backline_pins={htn_telemetry['backline_pins_taken']}, "
        f"ff_aoe_avoided={htn_telemetry['ff_aoe_avoided']}, "
        f"aoe_zone_dodges={htn_telemetry['aoe_zone_dodges']}, "
        f"weak_save_ctrl={htn_telemetry['weak_save_ctrl_plans']}, "
        f"diverged_vs_hand={htn_telemetry['divergence_rate_vs_hand']:.1%}"
    )
    print(f"\nElapsed: {elapsed}s")

    out_payload = {
        "experiment": "exp3_squad_htn",
        "counts": {
            "pool": len(pool),
            "train_creatures": len(train_pool),
            "test_creatures": len(test_pool),
            "test_matches": len(test_matches),
            "games_per_opponent": 2 * len(test_matches),
            "high_int_squads_mean_ge3_per_opp": sum(
                1 for sq0, sq1, _ in test_matches for sq in (sq0, sq1) if _squad_mean_int_tier(sq) >= 3.0
            ),
            "tact_ge2_squads_per_opp": sum(
                1 for sq0, sq1, _ in test_matches for sq in (sq0, sq1) if _squad_tactical_count(sq) >= 2
            ),
        },
        "squad_htn": res_full,
        "squad_htn_base_ablation": res_base,
        "baselines_on_same_split": {
            "Hand-Utility": ref_hand,
            "Squad-Utility": ref_squad,
        },
        "htn_telemetry": htn_telemetry,
        "elapsed_sec": elapsed,
    }
    out_path = Path("out/exp3_squad_htn.json")
    out_path.write_text(json.dumps(out_payload, indent=2))
    print(f"Saved results -> {out_path}")


if __name__ == "__main__":
    main()
