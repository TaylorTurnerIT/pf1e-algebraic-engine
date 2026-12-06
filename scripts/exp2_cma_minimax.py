#!/usr/bin/env python3
"""
Experiment 2: CMA-Guided INT-Gated Minimax (CMAMinimaxBot) for PF1e Bestiary AI.

Combines:
  1. Lore-Regularized CMA-ES (36 compact archetype parameters -> 6x12 matrix W_cma_lore)
     trained strictly on the Train Bestiary split against [Greedy-DPR, Hand-Utility, Squad-Utility],
     using zero-variance Lore-preserving archetype bounds in unpack_lore_36 so signature AoE/Control
     abilities, kiter standoff, flying elevation, and mindless melee identity are preserved while
     optimizing combat win rate and HP margin.
  2. INT-Gated Adversarial Reasoning (CMAMinimaxBot):
       - Mindless (INT -, tier 0) & Animal (INT 1-2, tier 1):
           Pure 1-step ArchetypeUtilityBot(W_cma_lore) (fast, relentless, no lookahead).
       - Instinctive (INT 3-7, tier 2):
           1-step Squad-style W_cma_lore with genuine noisy save perception, pack focus, and
           shallow lethal-threat self-preservation.
       - Tactical (INT 8-13, tier 3) & Genius (INT 14+, tier 4):
           INT-fog-aware 2-ply adversarial Minimax pre-ordered and leaf-blended with
           W_cma_lore (Tactical: top-4 x top-3; Genius: top-5 x top-4), with exact
           probability-weighted expected value for control abilities against the responder.

Exports CMAMinimaxBot.from_saved() for direct import into downstream evaluations.
"""
import json
import math
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pf1_arena as arena
import tournament as T


DEFAULT_OUT_PATH = REPO_ROOT / "out" / "exp2_cma_minimax.json"


# ============================================================================
# 1. Zero-Variance Lore-Preserving 36-Param Unpacker
# ============================================================================

def unpack_lore_36(theta: np.ndarray) -> np.ndarray:
    """
    Map 36 compact archetype parameters via tournament.unpack_36_params, then apply
    gentle, zero-variance archetype-identity bounds anchored to W_HAND so CMA-ES
    optimizes combat strength without inverting survival/kills or collapsing signature
    AoE/Control abilities, kiter spacing, or mindless aggression.
    """
    W = T.unpack_36_params(theta)

    # 1. Prevent pathological inversions (negative survive, collapsed kill/focus/AoO)
    W[:, 9] = np.maximum(W[:, 9], 0.0)                    # Never reward wounded units for standing in threats
    W[:, 1] = np.maximum(W[:, 1], 1.4)                    # Always value killing blows (PF1e action economy)
    W[:, 2] = np.maximum(W[:, 2], 0.7)                    # Preserve focus fire
    W[:, 8] = np.maximum(W[:, 8], 0.90 * T.W_HAND[:, 8])  # Preserve archetype AoO avoidance discipline

    # 2. Gentle fixed floors on signature AoE & Control for casters, bosses, skirmishers, ambushers
    W[0, 3] = max(W[0, 3], 3.0)
    W[0, 4] = max(W[0, 4], 2.3)
    W[2, 3] = max(W[2, 3], 3.4)
    W[2, 4] = max(W[2, 4], 1.7)
    W[3, 3] = max(W[3, 3], 2.1)
    W[3, 4] = max(W[3, 4], 1.3)
    W[4, 4] = max(W[4, 4], 1.1)

    # 3. Preserve Bruiser(A1) & Mindless Tank(A5) relentless melee identity
    W[1, 10] = max(W[1, 10], 1.1)
    W[1, 6] = min(W[1, 6], -0.6)
    W[1, 4] = float(np.clip(W[1, 4], 0.0, 0.4))
    W[5, 10] = max(W[5, 10], 1.6)
    W[5, 6] = min(W[5, 6], -1.2)
    W[5, 4] = float(np.clip(W[5, 4], 0.0, 0.2))
    W[5, 11] = max(W[5, 11], 0.7)

    # 4. Preserve Kiter(A0, A3) standoff separation & Apex Boss(A2) flying identity
    W[0, 6] = max(W[0, 6], 2.3)
    W[0, 10] = min(W[0, 10], -0.4)
    W[3, 6] = max(W[3, 6], 2.6)
    W[3, 10] = min(W[3, 10], -0.6)
    W[2, 7] = max(W[2, 7], 1.2)
    return W


# ============================================================================
# 2. INT-Fog Save Perception & Expected-Value Transition
# ============================================================================

def perceived_save(attacker: arena.UnitState, target: arena.UnitState, use_int_fog: bool = True) -> int:
    """
    INT-gated enemy save perception for control abilities:
      - Genius (tier 4): exact save reading
      - Tactical (tier 3): accurate 80/20 shrinkage toward baseline +5
      - Instinctive (tier 2): genuinely noisy perception (unbiased deterministic hash in [-7.5, +7.5])
      - Mindless / Animal (tier <= 1): flat +5 baseline (cannot read saves)
    """
    true_sv = getattr(target.spec, attacker.spec.ctrl_save)
    tier = attacker.spec.int_tier
    if not use_int_fog or tier >= 4:
        return true_sv
    if tier == 3:
        return int(round(0.80 * true_sv + 0.20 * 5.0))
    if tier == 2:
        h = (
            (attacker.uid * 2654435761)
            ^ (target.uid * 2246822519)
            ^ (len(target.spec.name) * 3266489917)
            ^ (attacker.ctrl_left * 668265263)
        ) & 0xFFFF
        noise = (h / 65535.0) * 15.0 - 7.5
        return max(-1, min(15, int(round(5.0 + noise))))
    return 5


def expected_state_int_aware(
    unit: arena.UnitState,
    act: arena.Action,
    units: List[arena.UnitState],
    use_int_fog: bool = True,
    force_ctrl_debuff: Optional[bool] = None,
) -> Tuple[List[arena.UnitState], float]:
    """
    INT-fog-aware deterministic expected-value transition for 2-ply Minimax lookahead.
    Returns (next_units, ctrl_pf), where ctrl_pf is the perceived fail-save probability
    if act.kind == 'control', else 0.0.
    """
    new_units = [u.copy() for u in units]
    me = next(u for u in new_units if u.uid == unit.uid)
    me.charge_ac_pen = 0
    me.total_def = 0
    if me.aoe_cd > 0:
        me.aoe_cd -= 1
    if me.spec.fast_heal > 0 and me.alive:
        me.hp = min(me.spec.hp, me.hp + me.spec.fast_heal)

    # Expected AoO damage before movement/action completes
    if act.provokes_aoo > 0 and act.kind not in ("disengage", "defend"):
        dist_moved = arena.cheb_dist(me.x, me.y, act.dest[0], act.dest[1])
        for e in new_units:
            if not e.alive or e.team == me.team or e.aoo_left <= 0 or not e.spec.melee_single:
                continue
            prov_move = dist_moved > 1 and arena.can_melee_reach(e, e.x, e.y, e.aloft, me)
            prov_act = (
                act.kind in ("ranged", "control")
                and arena.cheb_dist(e.x, e.y, act.dest[0], act.dest[1]) <= e.spec.reach_sq
                and (e.aloft == act.aloft)
            )
            if prov_move or prov_act:
                e.aoo_left -= 1
                ed = arena.expected_attack_dmg(e, (e.spec.melee_single,), me)
                me.hp = max(0, me.hp - int(round(ed)))
                if not me.alive:
                    return new_units, 0.0

    dist_moved = arena.cheb_dist(me.x, me.y, act.dest[0], act.dest[1])
    me.x, me.y = act.dest
    me.aloft = act.aloft
    target = next((u for u in new_units if u.uid == act.target_uid and u.alive), None)
    ctrl_pf = 0.0

    if act.kind == "full_melee" and target and me.spec.melee_full:
        fl = arena.is_flanking(me.x, me.y, target, new_units, me.team, me.uid)
        ed = arena.expected_attack_dmg(me, me.spec.melee_full, target, is_flank=fl)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "move_melee" and target and me.spec.melee_single:
        fl = arena.is_flanking(me.x, me.y, target, new_units, me.team, me.uid)
        ed = arena.expected_attack_dmg(me, (me.spec.melee_single,), target, is_flank=fl)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "charge" and target:
        me.charge_ac_pen = 2
        entries = (
            me.spec.melee_full
            if (me.spec.has_pounce and me.spec.melee_full)
            else ((me.spec.melee_single,) if me.spec.melee_single else ())
        )
        fl = arena.is_flanking(me.x, me.y, target, new_units, me.team, me.uid)
        ed = arena.expected_attack_dmg(me, entries, target, atk_mod=2, is_flank=fl)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "ranged" and target and me.spec.ranged_full:
        entries = (
            me.spec.ranged_full
            if (dist_moved <= 1 and me.debuff_turns == 0)
            else (me.spec.ranged_single,)
        )
        cov = arena.has_cover(me.x, me.y, target.x, target.y)
        ed = arena.expected_attack_dmg(me, entries, target, cover=cov)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "aoe" and me.spec.aoe_dmg > 0 and me.aoe_cd == 0:
        me.aoe_cd = 3
        cx, cy = act.aoe_center
        for u in new_units:
            if not u.alive or u.uid == me.uid:
                continue
            if arena.cheb_dist(u.x, u.y, cx, cy) <= 1:
                pf = arena.fail_save_prob(me.spec.aoe_dc, u.spec.ref)
                ed = me.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
                u.hp = max(0, u.hp - int(round(ed)))
    elif act.kind == "control" and target and me.ctrl_left > 0:
        me.ctrl_left -= 1
        perc_sv = perceived_save(me, target, use_int_fog=use_int_fog)
        ctrl_pf = arena.fail_save_prob(me.spec.ctrl_dc, perc_sv)
        if force_ctrl_debuff is True:
            target.debuff_turns = max(target.debuff_turns, 2)
        elif force_ctrl_debuff is None and ctrl_pf >= 0.70:
            target.debuff_turns = max(target.debuff_turns, 2)
    elif act.kind == "defend":
        me.total_def = 4

    if me.debuff_turns > 0:
        me.debuff_turns -= 1
    if me.grappled_turns > 0:
        me.grappled_turns -= 1
    return new_units, ctrl_pf


def fast_enemy_action_threat(
    responder: arena.UnitState,
    ea: arena.Action,
    units: List[arena.UnitState],
) -> float:
    """Fast lethal-threat scorer to pre-rank the responder's deadliest counter-moves."""
    k = ea.kind
    if k in ("defend", "disengage"):
        return -1.0
    if k == "aoe":
        cx, cy = ea.aoe_center
        net = 0.0
        for u in units:
            if not u.alive or u.uid == responder.uid:
                continue
            if arena.cheb_dist(u.x, u.y, cx, cy) <= 1:
                d = responder.spec.aoe_dmg * 0.78
                if u.team != responder.team:
                    net += d + (18.0 if d >= u.hp else 0.0)
                else:
                    net -= 1.2 * d
        return net - 8.0 * ea.provokes_aoo

    tgt = next((u for u in units if u.alive and u.uid == ea.target_uid), None)
    if tgt is None:
        return -1.0
    if k == "control":
        pf = arena.fail_save_prob(
            responder.spec.ctrl_dc,
            perceived_save(responder, tgt, use_int_fog=True),
        )
        return 22.0 * pf * (1.0 + 0.4 * (tgt.hp / float(tgt.spec.hp))) - 8.0 * ea.provokes_aoo

    ed = 0.0
    if k == "full_melee" and responder.spec.melee_full:
        fl = arena.is_flanking(ea.dest[0], ea.dest[1], tgt, units, responder.team, responder.uid)
        ed = arena.expected_attack_dmg(responder, responder.spec.melee_full, tgt, is_flank=fl)
    elif k == "move_melee" and responder.spec.melee_single:
        fl = arena.is_flanking(ea.dest[0], ea.dest[1], tgt, units, responder.team, responder.uid)
        ed = arena.expected_attack_dmg(responder, (responder.spec.melee_single,), tgt, is_flank=fl)
    elif k == "charge":
        entries = (
            responder.spec.melee_full
            if (responder.spec.has_pounce and responder.spec.melee_full)
            else ((responder.spec.melee_single,) if responder.spec.melee_single else ())
        )
        ed = arena.expected_attack_dmg(responder, entries, tgt, atk_mod=2)
    elif k == "ranged" and responder.spec.ranged_full:
        dm = arena.cheb_dist(responder.x, responder.y, ea.dest[0], ea.dest[1])
        entries = (
            responder.spec.ranged_full
            if (dm <= 1 and responder.debuff_turns == 0)
            else (responder.spec.ranged_single,)
        )
        cov = arena.has_cover(ea.dest[0], ea.dest[1], tgt.x, tgt.y)
        ed = arena.expected_attack_dmg(responder, entries, tgt, cover=cov)

    kill_bon = 22.0 if ed >= tgt.hp else (8.0 * (1.0 - tgt.hp / float(tgt.spec.hp)))
    return ed + kill_bon - 8.0 * ea.provokes_aoo


def tactical_board_eval(
    units: List[arena.UnitState],
    my_team: int,
    me_uid: int,
    responder_uid: int,
    ctrl_uid: int = -1,
    ctrl_pf: float = 0.0,
) -> float:
    """
    2-ply leaf board evaluation extending tournament.board_eval with continuous expected
    control value, focus-fire pressure, and secondary melee exposure awareness.
    """
    my_hp = my_max = en_hp = en_max = 0.0
    my_alive = en_alive = 0
    en_debuff = my_debuff = 0.0
    en_focus = my_fragile = 0.0
    me_u: Optional[arena.UnitState] = None
    other_enemies: List[arena.UnitState] = []

    for u in units:
        if u.team == my_team:
            my_hp += u.hp
            my_max += u.spec.hp
            if u.alive:
                my_alive += 1
                my_fragile += (1.0 - u.hp / float(u.spec.hp)) ** 2
                if u.debuff_turns > 0:
                    my_debuff += 1.0
                if u.uid == me_uid:
                    me_u = u
        else:
            en_hp += u.hp
            en_max += u.spec.hp
            if u.alive:
                en_alive += 1
                en_focus += (1.0 - u.hp / float(u.spec.hp)) ** 2
                if u.uid == ctrl_uid:
                    en_debuff += ctrl_pf ** 1.25
                elif u.debuff_turns > 0:
                    en_debuff += 1.0
                if u.uid != responder_uid:
                    other_enemies.append(u)

    # Secondary melee exposure check against non-responder enemies who could full-attack us next
    sec_exp = 0.0
    if me_u is not None and other_enemies:
        inc = 0.0
        for oe in other_enemies:
            if oe.spec.melee_full and oe.debuff_turns == 0 and oe.aloft == me_u.aloft:
                if arena.cheb_dist(oe.x, oe.y, me_u.x, me_u.y) <= oe.spec.reach_sq + 1:
                    inc += arena.expected_attack_dmg(oe, oe.spec.melee_full, me_u)
        if inc > 0.0:
            sec_exp = min(0.32, 0.22 * (inc / max(10.0, float(me_u.hp))))

    hp_diff = (my_hp / max(1.0, my_max)) - (en_hp / max(1.0, en_max))
    alive_diff = (my_alive - en_alive) / 3.0
    debuff_diff = (en_debuff - my_debuff) / 3.0
    focus_diff = (en_focus - my_fragile) / 3.0
    return 3.0 * hp_diff + 1.55 * alive_diff + 0.50 * debuff_diff + 0.24 * focus_diff - sec_exp


# ============================================================================
# 3. CMAMinimaxBot (CMA-Guided INT-Gated Adversarial Minimax)
# ============================================================================

class CMAMinimaxBot:
    """
    CMA-Guided INT-Gated Minimax creature controller:
      - Tier 0 (Mindless) & Tier 1 (Animal): pure 1-step ArchetypeUtilityBot(W_cma_lore)
      - Tier 2 (Instinctive, INT 3-7): 1-step Squad-style W_cma_lore with genuine noisy
        save perception and shallow lethal-threat self-preservation
      - Tier 3 (Tactical, INT 8-13): 2-ply INT-fog Minimax (top-4 x top-3) guided by W_cma_lore
      - Tier 4 (Genius, INT 14+): 2-ply Minimax (top-5 x top-4) guided by W_cma_lore
    """
    name = "CMA-Minimax"

    def __init__(
        self,
        W_matrix: np.ndarray,
        name: str = "CMA-Minimax",
        alpha_s1: float = 0.055,
    ):
        self.W = np.array(W_matrix, dtype=float)
        self.name = name
        self.alpha_s1 = float(alpha_s1)
        self.base_utility = T.ArchetypeUtilityBot(self.W, "CMA-Lore-Utility")
        self._dial_cache: Dict[str, np.ndarray] = {}

    @classmethod
    def from_saved(
        cls,
        path: str | Path = "out/exp2_cma_minimax.json",
        name: str = "CMA-Minimax",
    ) -> "CMAMinimaxBot":
        """Load W_cma_lore cleanly from out/exp2_cma_minimax.json for Grand Showdown imports."""
        p = Path(path)
        if not p.exists():
            alt = REPO_ROOT / path
            if alt.exists():
                p = alt
            elif DEFAULT_OUT_PATH.exists():
                p = DEFAULT_OUT_PATH
            else:
                raise FileNotFoundError(f"Could not find saved CMA-Minimax weights at {path}")
        data = json.loads(p.read_text())
        W = np.array(data["W_cma_lore"], dtype=float)
        alpha_s1 = float(data.get("config", {}).get("alpha_s1", 0.055))
        return cls(W, name=name, alpha_s1=alpha_s1)

    def _get_dials(self, spec: arena.CreatureSpec) -> np.ndarray:
        d = self._dial_cache.get(spec.name)
        if d is None:
            d = self.base_utility.get_dials(spec)
            self._dial_cache[spec.name] = d
        return d

    def _instinctive_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        """Tier 2 (INT 3-7): 1-step Squad-style utility with noisy save perception & self-preservation."""
        acts = arena.generate_actions(unit, units)
        dials = self._get_dials(unit.spec)
        enemies = [u for u in units if u.alive and u.team != unit.team]
        if not enemies:
            return acts[0]

        def prey_score(e: arena.UnitState) -> float:
            dpr = (
                sum(a.dmg for a in e.spec.melee_full)
                if e.spec.melee_full
                else (e.spec.aoe_dmg or 15.0)
            )
            return (dpr / max(8.0, float(e.hp))) + (0.6 if e.hp < 0.55 * e.spec.hp else 0.0)

        focus_uid = max(enemies, key=prey_score).uid
        hp_frac = unit.hp / float(unit.spec.hp)
        best_a = acts[0]
        best_s = -1e9

        for a in acts:
            f = T.action_features(unit, a, units, use_int_fog=True)
            # Replace deterministic shrinkage on control with genuine unbiased noisy save perception
            if a.kind == "control" and unit.ctrl_left > 0:
                tgt = next((e for e in enemies if e.uid == a.target_uid), None)
                if tgt is not None:
                    psv = perceived_save(unit, tgt, use_int_fog=True)
                    pf = arena.fail_save_prob(unit.spec.ctrl_dc, psv)
                    f[4] = pf * (1.0 + 0.15 * (tgt.hp / float(tgt.spec.hp)))

            sc = float(dials @ f)
            if a.target_uid == focus_uid and a.kind in ("full_melee", "move_melee", "charge", "ranged"):
                sc += 1.15
            if f[1] >= 1.1:
                sc += 2.0
            if a.kind in ("defend", "disengage") and hp_frac > 0.32:
                sc -= 2.1

            # Shallow self-preservation check when wounded and not securing a kill
            if hp_frac < 0.48 and f[1] < 1.1:
                inc_dmg = 0.0
                for e in enemies:
                    if (
                        e.spec.melee_single
                        and e.aloft == a.aloft
                        and arena.cheb_dist(e.x, e.y, a.dest[0], a.dest[1]) <= e.spec.reach_sq + 1
                    ):
                        entries = (
                            e.spec.melee_full
                            if (e.spec.melee_full and e.debuff_turns == 0)
                            else (e.spec.melee_single,)
                        )
                        inc_dmg += arena.expected_attack_dmg(e, entries, unit)
                if inc_dmg >= unit.hp * 0.85:
                    sc -= 1.4 * (1.0 - hp_frac)

            if sc > best_s:
                best_s = sc
                best_a = a
        return best_a

    def _pick_responder(self, enemies: List[arena.UnitState], dest: Tuple[int, int]) -> arena.UnitState:
        """Select the highest-threat enemy likely to punish our action."""
        def threat(e: arena.UnitState) -> float:
            if e.spec.melee_full and e.debuff_turns == 0:
                dpr = sum(x.dmg for x in e.spec.melee_full)
            elif e.spec.melee_single:
                dpr = e.spec.melee_single.dmg
            else:
                dpr = 0.0
            if e.spec.aoe_dmg > 0 and e.aoe_cd == 0:
                dpr = max(dpr, e.spec.aoe_dmg * 1.1)
            if e.spec.ranged_full:
                dpr = max(dpr, sum(x.dmg for x in e.spec.ranged_full))
            d = arena.cheb_dist(e.x, e.y, dest[0], dest[1])
            can_full = d <= e.spec.reach_sq + 1 and e.debuff_turns == 0 and bool(e.spec.melee_full)
            return dpr * (1.35 if can_full else 1.0) - 2.4 * d + 8.0 * (e.hp / float(e.spec.hp))

        return max(enemies, key=threat)

    def _select_diverse_top(
        self,
        scored: List[Tuple[float, arena.Action]],
        k: int,
    ) -> List[Tuple[float, arena.Action]]:
        """Keep top-(k-1) CMA-scored actions plus best competitive unseen action kind for slot k."""
        if len(scored) <= k:
            return scored
        chosen = list(scored[: k - 1])
        seen_kinds = {a.kind for _, a in chosen}
        top_score = scored[0][0]
        pick = scored[k - 1]
        for s, a in scored[k - 1 :]:
            if a.kind not in seen_kinds and s >= top_score - 2.2:
                pick = (s, a)
                break
        chosen.append(pick)
        return chosen

    def _eval_responder(
        self,
        responder: arena.UnitState,
        state: List[arena.UnitState],
        my_team: int,
        me_uid: int,
        top_en: int,
        s1: float,
        ctrl_uid: int = -1,
        ctrl_pf: float = 0.0,
    ) -> float:
        e_acts = arena.generate_actions(responder, state)
        e_scored = [(fast_enemy_action_threat(responder, ea, state), ea) for ea in e_acts]
        e_scored.sort(key=lambda x: -x[0])
        worst = 1e9
        for _, ea in e_scored[:top_en]:
            s_en, _ = expected_state_int_aware(responder, ea, state, use_int_fog=True)
            v = (
                tactical_board_eval(
                    s_en,
                    my_team,
                    me_uid,
                    responder.uid,
                    ctrl_uid=ctrl_uid,
                    ctrl_pf=ctrl_pf,
                )
                + self.alpha_s1 * s1
            )
            if v < worst:
                worst = v
        return worst

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        tier = unit.spec.int_tier

        # Mindless (INT -) & Animal (INT 1-2): pure 1-step ArchetypeUtilityBot(W_cma_lore)
        if tier <= 1 or unit.spec.is_mindless:
            return self.base_utility.choose_action(unit, units)

        # Instinctive (INT 3-7): 1-step Squad-style with noisy save perception & self-preservation
        if tier == 2:
            return self._instinctive_action(unit, units)

        # Tactical (INT 8-13): top-4 x top-3; Genius (INT 14+): top-5 x top-4
        top_my, top_en = (4, 3) if tier == 3 else (5, 4)
        acts = arena.generate_actions(unit, units)
        dials = self._get_dials(unit.spec)
        enemies_now = [u for u in units if u.alive and u.team != unit.team]
        best_pf = 0.0
        if unit.ctrl_left > 0 and enemies_now:
            best_pf = max(
                arena.fail_save_prob(unit.spec.ctrl_dc, perceived_save(unit, e, use_int_fog=True))
                for e in enemies_now
            )

        scored: List[Tuple[float, arena.Action]] = []
        for a in acts:
            f = T.action_features(unit, a, units, use_int_fog=True)
            if a.kind == "control" and unit.ctrl_left > 0:
                tgt = next((u for u in enemies_now if u.uid == a.target_uid), None)
                if tgt is not None:
                    pf = arena.fail_save_prob(
                        unit.spec.ctrl_dc,
                        perceived_save(unit, tgt, use_int_fog=True),
                    )
                    # Smart casters avoid spending limited SLAs on low-odds saves when better targets or damage exist
                    rel = 1.0 if (pf >= best_pf - 0.08 and pf >= 0.50) else 0.25
                    t_mod = (
                        1.0
                        + 0.15 * (tgt.hp / float(tgt.spec.hp))
                        + (0.10 if (tgt.spec.melee_full and len(tgt.spec.melee_full) >= 2) else 0.0)
                    )
                    f[4] = (pf ** 1.5) * rel * t_mod * 1.50
            scored.append((float(dials @ f), a))
        scored.sort(key=lambda x: -x[0])
        candidates = self._select_diverse_top(scored, top_my)

        best_a = candidates[0][1]
        best_val = -1e9
        for s1, a1 in candidates:
            s_after_me, ctrl_pf = expected_state_int_aware(
                unit, a1, units, use_int_fog=True, force_ctrl_debuff=False
            )
            enemies = [u for u in s_after_me if u.alive and u.team != unit.team]
            if not enemies:
                return a1  # Instant winning move

            responder = self._pick_responder(enemies, a1.dest)
            ctrl_uid = a1.target_uid if a1.kind == "control" else -1
            eff_pf = ctrl_pf if (ctrl_pf >= best_pf - 0.08 and ctrl_pf >= 0.50) else (ctrl_pf * 0.30)
            if a1.kind == "control" and ctrl_uid == responder.uid and ctrl_pf > 0.0:
                # Exact probability-weighted expectation over responder failing vs passing save
                v_pass = self._eval_responder(
                    responder, s_after_me, unit.team, unit.uid, top_en, s1,
                    ctrl_uid=ctrl_uid, ctrl_pf=0.0,
                )
                s_fail = [u.copy() for u in s_after_me]
                r_fail = next(u for u in s_fail if u.uid == responder.uid)
                r_fail.debuff_turns = max(r_fail.debuff_turns, 2)
                v_fail = self._eval_responder(
                    r_fail, s_fail, unit.team, unit.uid, min(2, top_en), s1,
                    ctrl_uid=ctrl_uid, ctrl_pf=1.0,
                )
                val = eff_pf * v_fail + (1.0 - eff_pf) * v_pass
            else:
                val = self._eval_responder(
                    responder, s_after_me, unit.team, unit.uid, top_en, s1,
                    ctrl_uid=ctrl_uid, ctrl_pf=eff_pf,
                )

            if val > best_val:
                best_val = val
                best_a = a1

        return best_a


def load_cma_lore_utility(path: str | Path = "out/exp2_cma_minimax.json") -> T.ArchetypeUtilityBot:
    """Convenience loader for ArchetypeUtilityBot(W_cma_lore)."""
    bot = CMAMinimaxBot.from_saved(path)
    return T.ArchetypeUtilityBot(bot.W, "CMA-Lore-Utility")


# ============================================================================
# 4. Lore-Regularized CMA-ES Trainer (36 Compact Archetype Params)
# ============================================================================

def train_cma_es_lore(
    train_matches,
    sparring_bots,
    generations: int = 28,
    pop_size: int = 14,
    batch_size: int = 13,
    seed: int = 42,
) -> Tuple[np.ndarray, List[Dict[str, float]]]:
    """
    Evolve 36-param Convex Archetype Dial Matrix W_cma_lore on train_matches using
    clean zero-variance Lore-preserving bounds (unpack_lore_36) and optimizing combat
    win rate + HP margin against [Greedy-DPR, Hand-Utility, Squad-Utility].
    """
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

    history: List[Dict[str, float]] = []
    finalists: List[np.ndarray] = []

    def eval_theta(x: np.ndarray, batch) -> Tuple[float, float]:
        W = unpack_lore_36(x)
        bot = T.ArchetypeUtilityBot(W, "CMA-Lore-Cand")
        sc_sum = 0.0
        hp_sum = 0.0
        n_g = 0
        for bi, (sq0, sq1, ms) in enumerate(batch):
            opp = sparring_bots[bi % len(sparring_bots)]
            r1 = arena.run_battle(sq0, sq1, bot, opp, seed=ms)
            r2 = arena.run_battle(sq0, sq1, opp, bot, seed=ms)
            sc_sum += r1["score0"] + (1.0 - r2["score0"])
            hp_sum += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
            n_g += 2
        wr = sc_sum / n_g
        hp_m = hp_sum / n_g
        fit = wr + 0.15 * hp_m - 0.012 * float(np.mean(x ** 2))
        return fit, wr

    for gen in range(generations):
        eigvals, eigvecs = np.linalg.eigh(C)
        eigvals = np.maximum(eigvals, 1e-8)
        B = eigvecs
        D = np.sqrt(eigvals)
        invsqrtC = B @ np.diag(1.0 / D) @ B.T

        batch = [train_matches[(gen * 7 + k) % len(train_matches)] for k in range(batch_size)]
        cands: List[np.ndarray] = []
        fits: List[float] = []
        wrs: List[float] = []
        for _ in range(pop_size):
            x = mean + sigma * (B @ (D * rng.standard_normal(dim)))
            f, wr = eval_theta(x, batch)
            cands.append(x)
            fits.append(f)
            wrs.append(wr)

        order = np.argsort(fits)[::-1]
        best_i = int(order[0])
        if gen >= generations - 5:
            finalists.append(cands[best_i].copy())

        history.append(
            {
                "gen": gen,
                "best_fit": round(float(fits[best_i]), 4),
                "mean_fit": round(float(np.mean(fits)), 4),
                "best_wr": round(float(wrs[best_i]), 4),
                "sigma": round(float(sigma), 3),
            }
        )

        old_mean = mean.copy()
        mean = sum(weights[i] * cands[order[i]] for i in range(mu))
        y_w = (mean - old_mean) / sigma
        ps = (1 - cs) * ps + math.sqrt(cs * (2 - cs) * mueff) * (invsqrtC @ y_w)
        hsig = int(
            np.linalg.norm(ps) / math.sqrt(1 - (1 - cs) ** (2 * (gen + 1)))
            < (1.4 + 2 / (dim + 1)) * chiN
        )
        pc = (1 - cc) * pc + hsig * math.sqrt(cc * (2 - cc) * mueff) * y_w

        rank_mu = sum(
            weights[i]
            * np.outer((cands[order[i]] - old_mean) / sigma, (cands[order[i]] - old_mean) / sigma)
            for i in range(mu)
        )
        C = (1 - c1 - cmu) * C + c1 * (np.outer(pc, pc) + (1 - hsig) * cc * (2 - cc) * C) + cmu * rank_mu
        C = 0.5 * (C + C.T)
        sigma = float(np.clip(sigma * math.exp((cs / damps) * (np.linalg.norm(ps) / chiN - 1)), 0.08, 1.5))

    # Full-train-set verification over final mean + last 5 generation elites
    finalists.append(mean.copy())
    best_x = mean.copy()
    best_full_fit = -1e9
    for cand_x in finalists:
        f_full, _ = eval_theta(cand_x, train_matches)
        if f_full > best_full_fit:
            best_full_fit = f_full
            best_x = cand_x.copy()

    return unpack_lore_36(best_x), history


# ============================================================================
# 5. Held-Out Benchmark & Telemetry Harness
# ============================================================================

class TimedBot:
    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.time_ms = 0.0
        self.turns = 0

    def choose_action(self, unit: arena.UnitState, units: List[arena.UnitState]) -> arena.Action:
        t0 = time.perf_counter()
        act = self.inner.choose_action(unit, units)
        self.time_ms += (time.perf_counter() - t0) * 1000.0
        self.turns += 1
        return act

    @property
    def ms_per_turn(self) -> float:
        return self.time_ms / max(1, self.turns)


def run_matchup(bot_a, bot_b, matches) -> Tuple[float, float, dict, dict]:
    """Run mirrored pairs on matches; returns (wr_a, avg_hp_diff_a, tel_a, tel_b)."""
    wins_a = 0.0
    hp_diff_a = 0.0
    tel_a = arena.make_telemetry()
    tel_b = arena.make_telemetry()
    total_g = 0
    for sq0, sq1, mseed in matches:
        r1 = arena.run_battle(sq0, sq1, bot_a, bot_b, seed=mseed, track_telemetry=True)
        r2 = arena.run_battle(sq0, sq1, bot_b, bot_a, seed=mseed, track_telemetry=True)
        wins_a += r1["score0"] + (1.0 - r2["score0"])
        hp_diff_a += (r1["hp0"] - r1["hp1"]) + (r2["hp1"] - r2["hp0"])
        T.merge_telemetry(tel_a, r1["tel0"])
        T.merge_telemetry(tel_a, r2["tel1"])
        T.merge_telemetry(tel_b, r1["tel1"])
        T.merge_telemetry(tel_b, r2["tel0"])
        total_g += 2
    return wins_a / total_g, hp_diff_a / total_g, tel_a, tel_b


def main():
    t_start = time.perf_counter()

    # Exact same Bestiary split and matches as scripts/tournament.py
    pool = arena.load_bestiary_pool(4.0, 7.0)
    train_pool, test_pool = T.build_stratified_splits(pool, seed=2026)
    train_matches = T.sample_balanced_matches(train_pool, 60, seed=101)
    test_matches = T.sample_balanced_matches(test_pool, 30, seed=202)
    print(
        f"Pool: {len(pool)} creatures -> Train={len(train_pool)}, Test={len(test_pool)} | "
        f"Train={len(train_matches)} pairs, Test={len(test_matches)} pairs ({2*len(test_matches)} mirrored games/opp)"
    )

    greedy_bot = T.GreedyDPRBot()
    hand_bot = T.ArchetypeUtilityBot(T.W_HAND, "Hand-Utility")
    squad_bot = T.SquadUtilityBot(T.W_HAND)
    minimax_bot = T.Minimax2PlyBot(T.W_HAND)
    baselines = [greedy_bot, hand_bot, squad_bot, minimax_bot]

    # 1. Train Lore-Regularized CMA-ES on train_matches ONLY
    print("\n[1/2] Evolving Lore-Regularized CMA-ES (28 gens x 14 pop, 36 params) on train_matches...")
    t0 = time.perf_counter()
    W_cma_lore, cma_hist = train_cma_es_lore(
        train_matches,
        [greedy_bot, hand_bot, squad_bot],
        generations=28,
        pop_size=14,
        batch_size=13,
        seed=42,
    )
    train_sec = time.perf_counter() - t0
    print(
        f"      Done in {train_sec:.1f}s | Gen 0 fit={cma_hist[0]['best_fit']:.3f} -> "
        f"Peak fit={max(h['best_fit'] for h in cma_hist):.3f}"
    )

    # 2. Build both candidate bots
    alpha_s1 = 0.055
    cma_lore_utility = T.ArchetypeUtilityBot(W_cma_lore, "CMA-Lore-Utility")
    cma_minimax = CMAMinimaxBot(W_cma_lore, name="CMA-Minimax", alpha_s1=alpha_s1)

    # 3. Benchmark both candidates against the 4 baselines on held-out test_matches
    print("\n[2/2] Benchmarking CMA-Lore-Utility and CMA-Minimax on 30 held-out test_matches (60 games/opp)...")
    model_results: Dict[str, dict] = {}
    mm_ref_tel = arena.make_telemetry()
    mm_ref_timed = TimedBot(minimax_bot)

    for cand in [cma_lore_utility, cma_minimax]:
        timed_cand = TimedBot(cand)
        agg_tel = arena.make_telemetry()
        vs_opps: Dict[str, dict] = {}
        print(f"\n--- {cand.name} ---")
        for opp in baselines:
            opp_runner = mm_ref_timed if opp is minimax_bot else opp
            wr, hp_diff, tel_c, tel_o = run_matchup(timed_cand, opp_runner, test_matches)
            T.merge_telemetry(agg_tel, tel_c)
            if opp is minimax_bot:
                T.merge_telemetry(mm_ref_tel, tel_o)
            vs_opps[opp.name] = {
                "win_rate": round(float(wr), 4),
                "avg_hp_diff": round(float(hp_diff), 4),
                "games": 2 * len(test_matches),
            }
            print(f"  vs {opp.name:16s}: {wr*100:5.1f}%  (avg HP diff {hp_diff:+.1%})")

        lore = T.compute_lore_fidelity(agg_tel)
        avg_wr = float(np.mean([v["win_rate"] for v in vs_opps.values()]))
        avg_hp = float(np.mean([v["avg_hp_diff"] for v in vs_opps.values()]))
        model_results[cand.name] = {
            "name": cand.name,
            "vs_opponents": vs_opps,
            "avg_win_rate_vs_4_baselines": round(avg_wr, 4),
            "avg_hp_diff_vs_4_baselines": round(avg_hp, 4),
            "lore": lore,
            "telemetry_counts": {
                "turns": int(agg_tel["turns"]),
                "aoe_uses": int(agg_tel["aoe_uses"]),
                "ctrl_uses": int(agg_tel["ctrl_uses"]),
                "smart_weak_save_hits": int(agg_tel["smart_weak_save_hits"]),
                "smart_ctrl_total": int(agg_tel["smart_ctrl_total"]),
                "dumb_weak_save_hits": int(agg_tel["dumb_weak_save_hits"]),
                "dumb_ctrl_total": int(agg_tel["dumb_ctrl_total"]),
                "mindless_advance": int(agg_tel["mindless_advance"]),
                "mindless_turns": int(agg_tel["mindless_turns"]),
                "aoos_taken": int(agg_tel["aoos_taken"]),
                "flanks": int(agg_tel["flanks"]),
            },
            "ms_per_turn": round(float(timed_cand.ms_per_turn), 4),
        }
        print(
            f"  SUMMARY | Avg vs 4: {avg_wr*100:5.1f}% | Lore: {lore['total']:5.1f}/100 | "
            f"ms/turn: {timed_cand.ms_per_turn:.3f}"
        )
        print(
            f"  LORE    | dist_sep={lore['dist_sep']} ({lore['kiter_dist']:.2f} vs {lore['melee_dist']:.2f}) | "
            f"mindless={lore['mindless_rate']:.1%} | smart_weak={lore['smart_weak_rate']:.1%} vs dumb_weak={lore['dumb_weak_rate']:.1%} | "
            f"AoO={lore['aoo_rate']:.3f}/t flank={lore['flank_rate']:.3f}/t spec={lore['spec_rate']:.3f}/t"
        )

    # Head-to-head: CMA-Minimax vs CMA-Lore-Utility
    h2h_wr, h2h_hp, _, _ = run_matchup(cma_minimax, cma_lore_utility, test_matches)
    print(f"\nHead-to-head | CMA-Minimax vs CMA-Lore-Utility: {h2h_wr*100:5.1f}% (avg HP diff {h2h_hp:+.1%})")
    model_results["CMA-Minimax"]["head_to_head_vs_peer"] = {
        "opponent": "CMA-Lore-Utility",
        "win_rate": round(float(h2h_wr), 4),
        "avg_hp_diff": round(float(h2h_hp), 4),
        "games": 2 * len(test_matches),
    }
    model_results["CMA-Lore-Utility"]["head_to_head_vs_peer"] = {
        "opponent": "CMA-Minimax",
        "win_rate": round(float(1.0 - h2h_wr), 4),
        "avg_hp_diff": round(float(-h2h_hp), 4),
        "games": 2 * len(test_matches),
    }

    # Dial shifts from W_HAND
    delta_W = W_cma_lore - T.W_HAND
    mean_shift = delta_W.mean(axis=0)
    dial_shifts = [
        {
            "dial": nm,
            "hand": round(float(T.W_HAND[:, i].mean()), 3),
            "cma_lore": round(float(W_cma_lore[:, i].mean()), 3),
            "shift": round(float(mean_shift[i]), 3),
        }
        for i, nm in enumerate(T.DIAL_NAMES)
    ]
    print("\n=== W_cma_lore MEAN DIAL SHIFTS FROM W_HAND ===")
    for ds in sorted(dial_shifts, key=lambda x: -abs(x["shift"])):
        print(f"  {ds['dial']:12s}: {ds['shift']:+.3f}  (hand {ds['hand']:+.2f} -> cma_lore {ds['cma_lore']:+.2f})")

    mm_ref_lore = T.compute_lore_fidelity(mm_ref_tel)
    elapsed = round(time.perf_counter() - t_start, 2)

    out_payload = {
        "experiment": "exp2_cma_minimax",
        "config": {
            "cr_range": [4.0, 7.0],
            "split_seed": 2026,
            "train_seed": 101,
            "test_seed": 202,
            "train_matches": len(train_matches),
            "test_matches": len(test_matches),
            "games_per_opponent": 2 * len(test_matches),
            "cma_generations": 28,
            "cma_pop_size": 14,
            "cma_batch_size": 13,
            "cma_seed": 42,
            "alpha_s1": alpha_s1,
            "tactical_width": [4, 3],
            "genius_width": [5, 4],
        },
        "counts": {
            "pool": len(pool),
            "train_creatures": len(train_pool),
            "test_creatures": len(test_pool),
        },
        "dial_names": list(T.DIAL_NAMES),
        "W_cma_lore": [[round(float(x), 5) for x in row] for row in W_cma_lore],
        "cma_lore_dial_shifts": dial_shifts,
        "cma_lore_history": cma_hist,
        "models": model_results,
        "minimax_2ply_same_run_ref": {
            "lore": mm_ref_lore,
            "ms_per_turn": round(float(mm_ref_timed.ms_per_turn), 4),
        },
        "train_sec": round(train_sec, 2),
        "elapsed_sec": elapsed,
    }

    DEFAULT_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUT_PATH.write_text(json.dumps(out_payload, indent=2))
    print(f"\nSaved Experiment 2 results to {DEFAULT_OUT_PATH} in {elapsed:.2f}s")


if __name__ == "__main__":
    main()
