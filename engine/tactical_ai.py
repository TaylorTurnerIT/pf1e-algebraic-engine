#!/usr/bin/env python3
"""
Pathfinder 1e Tactical AI Controller v2 (`V2TacticalController`).

Unifies all 8 upgrades in one clean, algebraic, zero-leak controller:
  1. Learned CMA-Minimax 6x12 archetype weights (`W_cma_lore`) blended by creature simplex
  2. Strict Zero-Leak BeliefBoardV2 shadow units (never peeks at hidden enemy stats)
  3. Combined-Threat 2-Ply Lookahead (deadliest responder 2-ply + O(n_enemies) focus-fire sum)
  4. Gated, bounded Squad-HTN coordination + Universal Pack Delay-for-Flank & Open-Lane Setup
  5. Selective AoO policy with Combat Reflexes support
  6. Unified HP-swing valuation for Attacks, Zero-FF AoEs, Controls, Healing, Buffs, Terrain & VoI Probing
  7. Morale / Retreat thresholds + Objective tile weights
  8. GM Override modes (`normal`, `reckless`, `cautious`, `retreat`, `focus:<uid>`) + DecisionReceipt
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from engine.belief import BeliefBoardV2
from engine.dependents import validate_summoner_eidolon_sla_concurrency
from engine.maneuvers import MANEUVER_ACTION_ORDER, attacker_has_improved_maneuver
from engine.overrides import DEFAULT_OVERRIDE_ENGINE
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    can_melee_reach,
    dijkstra_move_map,
    find_best_aoe_v2,
    find_best_terrain_v2,
    footprint_dist_2d,
    has_cover,
    has_los,
    has_open_opposite_lane,
    is_flanking_v2,
    total_concealment,
    unit_dist_2d,
    unit_dist_3d,
)
from engine.types import (
    ActionV2,
    AoESpec,
    AttackSpec,
    BuffSpec,
    CandidateSummary,
    ControlSpec,
    DecisionReceipt,
    HealSpec,
    TerrainSpec,
    UnitV2,
    is_personal_range_buff,
)

# Fallback W_cma_lore (loaded from out/exp2_cma_minimax.json when available)
_DEFAULT_W_CMA_LORE = np.array(
    [
        [3.29001, 1.4, 1.47819, 4.56698, 2.3, 1.57621, 2.3, 2.37283, 2.94244, 0.93711, -2.04277, -0.18359],
        [3.89001, 1.4, 1.67819, 5.18770, 0.4, 3.34599, -3.00033, -0.13456, 1.74244, 0.0, 1.22700, 1.27408],
        [3.69001, 1.4, 1.67819, 4.50356, 1.7, 0.54576, -0.56528, 1.66647, 2.54244, 0.0, -2.17323, 1.51029],
        [3.69001, 1.4, 1.87819, 5.18139, 1.97455, 0.78255, 2.6, 0.84881, 3.14244, 0.78538, -2.93643, -0.29255],
        [3.69001, 1.4, 2.07819, 4.40403, 1.59719, 2.55091, -1.41357, 0.47750, 2.74244, 1.13026, -1.56808, 0.78052],
        [4.09001, 1.4, 1.07819, 4.00000, 0.3, 0.20000, -3.0, -0.50000, 0.10000, 0.0, 2.00000, 1.80000],
    ],
    dtype=float,
)

ARCH_NAMES = (
    "Control / SLA",
    "Reach / Bruiser",
    "Apex Flyer",
    "Ranged Skirmisher",
    "Agile Ambusher",
    "Mindless Tank",
)


def load_cma_weights(path: str = "out/v21_cma_retrain.json") -> np.ndarray:
    """Loads native 6x16 v2.1 CMA-ES weights if available, else pads 6x12 v1 weights with [1,1,1,1]."""
    for cand_path, key in ((path, "W_v21"), ("out/exp2_cma_minimax.json", "W_cma_lore")):
        if os.path.exists(cand_path):
            try:
                with open(cand_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                w = np.array(data[key], dtype=float)
                if w.shape == (6, 16):
                    return w
                if w.shape == (6, 12):
                    return np.hstack([w, np.ones((6, 4), dtype=float)])
            except Exception:
                pass
    return np.hstack([_DEFAULT_W_CMA_LORE.copy(), np.ones((6, 4), dtype=float)])


def _hit_prob(atk: int, ac: float) -> float:
    return float(np.clip((21.0 - (ac - atk)) / 20.0, 0.05, 0.95))


def _ai_vital_strike_mult(unit: UnitV2, action_kind: str) -> int:
    """Return Vital Strike damage-dice multiplier (1 if inapplicable) matching sim.py RAW / EitR rules."""
    feats_l = [str(f).lower() for f in unit.spec.feats]
    has_vs = bool(unit.spec.has_vital_strike) or any("vital strike" in f for f in feats_l)
    if not has_vs:
        return 1
    eitr = bool(unit.spec.use_elephant_in_the_room)
    if action_kind == "move_melee":
        legal = True
    elif action_kind == "spring_attack":
        legal = eitr
    elif action_kind == "charge":
        legal = eitr and bool(unit.spec.has_savage_charge)
    else:
        legal = False
    if not legal:
        return 1
    if any("greater vital strike" in f for f in feats_l):
        return 4
    if any("improved vital strike" in f for f in feats_l):
        return 3
    return 2


def _has_spring_attack(unit: UnitV2) -> bool:
    feats_l = [str(f).lower() for f in unit.spec.feats]
    tags_l = {str(t).lower() for t in unit.spec.tags}
    return ("spring_attack" in tags_l) or any("spring attack" in f or "spring-heeled" in f for f in feats_l)


def _has_spring_heeled_reaping(unit: UnitV2) -> bool:
    feats_l = [str(f).lower() for f in unit.spec.feats]
    tags_l = {str(t).lower() for t in unit.spec.tags}
    return ("spring_heeled_reaping" in tags_l) or any("spring-heeled reaping" in f for f in feats_l)


def expected_attack_dmg_belief(
    attacker: UnitV2,
    atk_spec: AttackSpec,
    target_shadow: UnitV2,
    board: BeliefBoardV2,
    bmap: BattleMap,
    units: List[UnitV2],
    flanking: bool = False,
    charge: bool = False,
    cover: bool = False,
    vital_strike_mult: int = 1,
) -> float:
    """Expected damage of a single AttackSpec evaluated strictly through BeliefBoardV2."""
    if target_shadow.uid in board.beliefs:
        base_ac = board.expected_ac(target_shadow.uid, is_touch=atk_spec.is_touch)
        b_mult, flat_red = board.expected_damage_multiplier(
            target_shadow.uid,
            atk_spec.dmg_type,
            atk_spec.materials,
            is_spell=atk_spec.is_spell,
            subject_to_sr=atk_spec.is_spell,
            caster_cl=max(1, int(round(attacker.spec.cr))),
        )
        prec_imm = bool(board.beliefs[target_shadow.uid].precision_immune is True)
    else:
        base_ac = float(target_shadow.spec.touch_ac if atk_spec.is_touch else target_shadow.spec.ac)
        b_mult, flat_red = 1.0, float(target_shadow.spec.dr_amount if atk_spec.dmg_type in ("bludgeoning", "piercing", "slashing") else 0)
        prec_imm = target_shadow.spec.precision_immune

    if b_mult <= 0.0:
        return 0.0

    # Visible live AC modifiers (buffs, charge, total defense, cover, prone)
    is_ranged_atk = atk_spec.is_spell or (unit_dist_3d(attacker, target_shadow) > max(1, attacker.spec.reach_sq))
    prone_ac_mod = (4.0 if is_ranged_atk else -4.0) if target_shadow.prone else 0.0
    eff_ac = base_ac - target_shadow.charge_ac_pen + target_shadow.total_def + (4.0 if cover else 0.0) + prone_ac_mod
    # Note: for enemies tracked by BeliefBoardV2, observed cast_buff already shifted the EpochIntervalCell!
    if target_shadow.uid not in board.beliefs:
        eff_ac += target_shadow.buff_touch_bonus() if atk_spec.is_touch else target_shadow.buff_ac_bonus()

    prone_atk_pen = -4 if (attacker.prone and not is_ranged_atk) else 0
    grap_atk_pen = -2 if (attacker.grappled_turns > 0) else 0
    disarm_atk_pen = -4 if (attacker.disarmed_turns > 0 and atk_spec.attack_kind == "manufactured") else 0
    atk_bonus = atk_spec.atk + attacker.buff_atk_bonus() + (2 if flanking else 0) + (2 if charge else 0) + prone_atk_pen + grap_atk_pen + disarm_atk_pen
    p_hit = _hit_prob(atk_bonus, eff_ac)
    # Concealment & hidden-position uncertainty discount (including blinded 50% miss)
    conc = total_concealment(bmap, attacker, target_shadow)
    if target_shadow.hidden:
        conc = max(conc, 0.50)
        rad = board.beliefs[target_shadow.uid].pos_uncertainty_radius if target_shadow.uid in board.beliefs else 2
        p_hit *= 1.0 / (1.0 + 0.5 * rad)
    if "blinded" in attacker.conditions.active_set():
        conc = max(conc, 0.50)
    p_hit *= (1.0 - conc)

    vs_scale = 1.0 + 0.60 * max(0, vital_strike_mult - 1) if vital_strike_mult > 1 else 1.0
    raw_base = atk_spec.dmg * vs_scale * (0.45 if (attacker.disarmed_turns > 0 and atk_spec.attack_kind == "manufactured") else 1.0)
    base_dmg = max(0.0, raw_base - flat_red)
    # Sneak attack & precision damage (unmultiplied on crit; blocked by precision immunity)
    sneak_dmg = 0.0
    if not prec_imm:
        sneak_dmg += atk_spec.precision_dmg
        if flanking and attacker.spec.has_sneak and attacker.spec.sneak_dice > 0:
            sneak_dmg += attacker.spec.sneak_dice * 3.5
    # Free riders: Trip, Grab + Constrict, and Energy Drain
    trip_bonus = 3.5 if (atk_spec.has_trip and not target_shadow.prone and target_shadow.z == 0) else 0.0
    grab_bonus = (3.0 + 0.55 * attacker.spec.constrict_dmg) if (atk_spec.has_grab and target_shadow.grappled_turns == 0) else 0.0
    drain_bonus = 7.0 * atk_spec.energy_drain_levels if atk_spec.energy_drain_levels > 0 else 0.0

    # Exact weapon threat range crit uplift (15-20 keen fauchards/falchions matter!)
    threat_w = max(1, 21 - max(15, min(20, int(atk_spec.crit_range_min)))) / 20.0
    crit_up = 1.0 + threat_w * p_hit * max(0.0, atk_spec.crit_mult - 1.0)
    return p_hit * b_mult * (base_dmg * crit_up + atk_spec.bonus_dice_dmg + sneak_dmg + trip_bonus + grab_bonus + drain_bonus)


def expected_routine_dmg_belief(
    attacker: UnitV2,
    routine: Tuple[AttackSpec, ...],
    target_shadow: UnitV2,
    board: BeliefBoardV2,
    bmap: BattleMap,
    units: List[UnitV2],
    flanking: bool = False,
    charge: bool = False,
    cover: bool = False,
) -> float:
    total = 0.0
    for a in routine:
        total += expected_attack_dmg_belief(attacker, a, target_shadow, board, bmap, units, flanking, charge, cover)
    # Haste extra attack at highest BAB on full attacks!
    if attacker.has_haste() and len(routine) >= 1 and not charge:
        total += expected_attack_dmg_belief(attacker, routine[0], target_shadow, board, bmap, units, flanking, False, cover)
    return total


def _expected_aoe_unit_dmg(
    caster: UnitV2,
    spec: AoESpec,
    target_shadow: UnitV2,
    board: BeliefBoardV2,
) -> float:
    if target_shadow.uid in board.beliefs:
        b_mult, flat_red = board.expected_damage_multiplier(
            target_shadow.uid,
            spec.dmg_type,
            frozenset(),
            is_spell=spec.is_spell,
            subject_to_sr=spec.subject_to_sr,
            caster_cl=max(1, int(round(caster.spec.cr))),
        )
        p_pass = board.save_pass_prob(target_shadow.uid, spec.save_type, spec.dc)
    else:
        b_mult, flat_red = 1.0, 0.0
        sv = target_shadow.spec.ref if spec.save_type == "ref" else (target_shadow.spec.fort if spec.save_type == "fort" else target_shadow.spec.will)
        p_pass = float(np.clip((21.0 - (spec.dc - sv)) / 20.0, 0.05, 0.95))
    if b_mult <= 0.0:
        return 0.0
    save_mult = (0.5 * p_pass + 1.0 * (1.0 - p_pass)) if spec.half_on_save else (1.0 - p_pass)
    return max(0.0, spec.dmg * save_mult - flat_red) * b_mult


def _unit_dpr_proxy(u: UnitV2) -> float:
    """Fast proxy for a unit's baseline offensive output per round (used for focus fire & buff math)."""
    best = 0.0
    if u.spec.melee_full:
        best = max(best, sum(a.dmg * 0.55 for a in u.spec.melee_full))
    if u.spec.ranged_full:
        best = max(best, sum(a.dmg * 0.50 for a in u.spec.ranged_full))
    if u.spec.aoes:
        best = max(best, max(a.dmg * 0.9 for a in u.spec.aoes))
    if u.spec.has_sneak:
        best += u.spec.sneak_dice * 3.0
    return max(4.0, best)


def _describe_action(unit: UnitV2, act: ActionV2, units_by_id: Dict[int, UnitV2]) -> str:
    tgt_name = units_by_id[act.target_uid].spec.name if act.target_uid in units_by_id else ""
    z_tag = f" z={act.dest_z}" if act.dest_z > 0 else ""
    if act.kind == "full_melee":
        return f"Full Melee -> {tgt_name} @ {act.dest}{z_tag}"
    if act.kind == "move_melee":
        return f"Move+Melee -> {tgt_name} @ {act.dest}{z_tag} (aoos={act.path_aoos})"
    if act.kind == "charge":
        return f"Charge -> {tgt_name} @ {act.dest}{z_tag}"
    if act.kind == "ranged":
        return f"Ranged -> {tgt_name} @ {act.dest}{z_tag}"
    if act.kind == "probe":
        an = unit.spec.ranged_full[act.ability_idx].name if act.ability_idx < len(unit.spec.ranged_full) else "Probe"
        return f"VoI Probe ({an}) -> {tgt_name} @ {act.dest}"
    if act.kind == "aoe":
        an = unit.spec.aoes[act.ability_idx].name if act.ability_idx < len(unit.spec.aoes) else "AoE"
        tgt_s = f" -> {tgt_name}" if tgt_name else ""
        return f"AoE {an}{tgt_s} @ center={act.aoe_center} from {act.dest}{z_tag}"
    if act.kind == "control":
        cn = unit.spec.controls[act.ability_idx].name if act.ability_idx < len(unit.spec.controls) else "Control"
        return f"Control {cn} -> {tgt_name} @ {act.dest}"
    if act.kind == "heal":
        hn = unit.spec.heals[act.ability_idx].name if act.ability_idx < len(unit.spec.heals) else "Heal"
        return f"Heal {hn} -> {tgt_name or 'Allies'} @ {act.dest}"
    if act.kind == "buff":
        bn = unit.spec.buffs[act.ability_idx].name if act.ability_idx < len(unit.spec.buffs) else "Buff"
        return f"Buff {bn} @ {act.dest}"
    if act.kind == "terrain":
        tn = unit.spec.terrains[act.ability_idx].name if act.ability_idx < len(unit.spec.terrains) else "Terrain"
        return f"Terrain {tn} @ {act.aoe_center}"
    if act.kind == "summon":
        sn = unit.spec.summons[act.ability_idx].name if act.ability_idx < len(unit.spec.summons) else "Summon"
        cn = unit.spec.summons[act.ability_idx].creature_name if act.ability_idx < len(unit.spec.summons) else ""
        return f"Summon {sn} ({cn}) @ {act.aoe_center}"
    if act.kind == "polymorph":
        pn = unit.spec.polymorphs[act.ability_idx].form_name if act.ability_idx < len(unit.spec.polymorphs) else "Form"
        return f"Polymorph -> {pn} @ {act.dest}"
    if act.kind == "stand_up":
        return f"Stand Up{(' + Strike -> ' + tgt_name) if tgt_name else ''} @ {act.dest}"
    if act.kind == "ready_interrupt":
        return f"Ready Spell Interrupt -> {tgt_name} @ {act.dest}"
    if act.kind == "delay":
        return f"Delay for Flank @ {act.dest}"
    if act.kind == "retreat":
        return f"Morale Retreat -> {act.dest}{z_tag}"
    if act.kind == "disengage":
        return f"Disengage -> {act.dest}{z_tag}"
    if act.kind == "maneuver":
        mn = MANEUVER_ACTION_ORDER[act.ability_idx] if 0 <= act.ability_idx < len(MANEUVER_ACTION_ORDER) else "maneuver"
        return f"Maneuver ({mn}) -> {tgt_name or 'self'} @ {act.dest}"
    if act.kind == "spring_attack":
        t2_s = ""
        if act.ability_idx > 0 and (act.ability_idx - 1) in units_by_id:
            t2_s = f" + {units_by_id[act.ability_idx - 1].spec.name}"
        return f"Spring Attack -> {tgt_name}{t2_s} via {act.aoe_center} -> {act.dest}"
    if act.kind == "consumable":
        cn = unit.combat_consumables[act.ability_idx].get("name", "Potion") if 0 <= act.ability_idx < len(unit.combat_consumables) else "Potion"
        return f"Consumable ({cn}) @ {act.dest}"
    return f"Total Defense @ {act.dest}"


# ============================================================================
# V2TacticalController
# ============================================================================

class V2TacticalController:
    """
    Production PF1e v2 Tactical AI Controller.
    Supports ablation flags (`combined_threat`, `enable_voi`, `enable_htn`, `enable_delay_flank`)
    and GM override modes (`normal`, `reckless`, `cautious`, `retreat`, `focus:<uid>`).
    """

    def __init__(
        self,
        w_matrix: Optional[np.ndarray] = None,
        combined_threat: bool = True,
        enable_voi: bool = True,
        enable_htn: bool = True,
        enable_delay_flank: bool = True,
        enable_morale: bool = True,
        override_mode: str = "normal",
    ):
        w_in = load_cma_weights() if w_matrix is None else np.array(w_matrix, dtype=float)
        if w_in.shape == (6, 12):
            w_in = np.hstack([w_in, np.ones((6, 4), dtype=float)])
        self.W: np.ndarray = w_in
        self.combined_threat: bool = combined_threat
        self.enable_voi: bool = enable_voi
        self.enable_htn: bool = enable_htn
        self.enable_delay_flank: bool = enable_delay_flank
        self.enable_morale: bool = enable_morale
        self.override_mode: str = override_mode

    def _dials_for(self, unit: UnitV2) -> np.ndarray:
        aw = np.array(unit.spec.arch_w, dtype=float)
        if aw.shape != (6,) or aw.sum() <= 1e-6:
            aw = np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0])
        else:
            aw = aw / aw.sum()
        dials = aw @ self.W  # shape (12,)
        # Apply GM override mode cleanly to dials
        mode = self.override_mode.lower()
        if mode == "reckless":
            dials = dials.copy()
            dials[0] *= 1.35  # dmg
            dials[1] *= 1.30  # kill
            dials[8] *= 0.25  # aoo_avoid
            dials[9] *= 0.20  # survive
            dials[11] += 1.50  # charge_bold
        elif mode == "cautious":
            dials = dials.copy()
            dials[6] += 1.20  # standoff
            dials[8] *= 1.60  # aoo_avoid
            dials[9] += 1.80  # survive
            dials[11] -= 1.20  # charge_bold
        return dials

    def _doctrine_and_role(self, unit: UnitV2, allies: List[UnitV2]) -> Tuple[str, str]:
        arch_label = ARCH_NAMES[unit.spec.dom_arch % 6]
        int_tier = unit.spec.int_tier
        if int_tier <= 0:
            doc = f"Mindless Reflex ({arch_label})"
        elif int_tier <= 2:
            doc = f"Instinctive Pack ({arch_label})"
        elif len([a for a in allies if a.alive and a.spec.int_tier >= 3]) >= 2 and self.enable_htn:
            doc = f"Squad-HTN + Combined-Threat 2-Ply ({arch_label})"
        else:
            doc = f"Solo Combined-Threat 2-Ply ({arch_label})" if self.combined_threat else f"Solo 2-Ply ({arch_label})"

        if unit.spec.heals and any(u > 0 for u in unit.heal_uses):
            role = "Healer / Support"
        elif unit.spec.has_sneak or ("pack_flanker" in unit.spec.tags and len(allies) >= 2):
            role = "Flank Striker"
        elif unit.spec.aoes or unit.spec.controls or unit.spec.terrains:
            role = "Blaster / Controller"
        elif unit.spec.fly_sq > 0:
            role = "Aerial Striker"
        elif unit.spec.ranged_single is not None and unit.spec.ranged_range_sq >= 8 and unit.spec.dom_arch == 3:
            role = "Ranged Skirmisher"
        else:
            role = "Frontline Bruiser"
        return doc, role

    # ------------------------------------------------------------------
    # Selective AoO Policy (Upgrade 4: Combat Reflexes + Hold AoO)
    # ------------------------------------------------------------------

    def should_take_aoo(
        self,
        reactor: UnitV2,
        provoker: UnitV2,
        units: List[UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
    ) -> bool:
        """
        Decides whether `reactor` spends an AoO against `provoker`.
        If `aoo_left >= 2` (Combat Reflexes), always strikes!
        If `aoo_left == 1` and intelligent (`int_tier >= 3`), holds AoO against a high-AC tank
        ONLY when a higher-priority squishy caster/flanker is also threatened in melee reach.
        """
        if not reactor.alive or reactor.aoo_left <= 0 or reactor.spec.melee_single is None:
            return False
        has_combat_reflexes = (
            ("combat_reflexes" in reactor.spec.tags)
            or any("combat reflexes" in f.lower() for f in reactor.spec.feats)
        )
        has_uncanny = (
            ("uncanny_dodge" in reactor.spec.tags)
            or any("uncanny" in f.lower() for f in reactor.spec.feats)
        )
        if not reactor.conditions.can_take_aoo(has_combat_reflexes=has_combat_reflexes, has_uncanny_dodge=has_uncanny):
            return False
        if reactor.grappled_turns > 0 or reactor.debuff_turns > 0:
            return False
        if reactor.aoo_left >= 2 or reactor.spec.int_tier <= 2 or self.override_mode == "reckless":
            return True

        # Check expected value of hitting provoker vs holding for another threatened enemy
        p_shadow = board.build_belief_shadow_unit(provoker)
        p_dmg = expected_attack_dmg_belief(reactor, reactor.spec.melee_single, p_shadow, board, bmap, units)
        if p_dmg >= p_shadow.hp * 0.75:
            return True  # Take the kill!

        # Check if another higher-value threatened enemy (caster/wounded/flanker) is standing in reach
        for other in units:
            if not other.alive or other.team == reactor.team or other.uid == provoker.uid:
                continue
            if not can_melee_reach(reactor, other, bmap):
                continue
            o_shadow = board.build_belief_shadow_unit(other)
            o_dmg = expected_attack_dmg_belief(reactor, reactor.spec.melee_single, o_shadow, board, bmap, units)
            o_is_caster = (other.uid in board.beliefs and board.beliefs[other.uid].inferred_caster)
            if o_is_caster and o_dmg > p_dmg * 1.35 and p_shadow.spec.appearance.armor_class_visual == "heavy_armor":
                return False  # Hold single AoO for the caster standing in reach!
        return True

    # ------------------------------------------------------------------
    # Gated, Bounded Squad-HTN Assignment (Only when >=2 tactical allies)
    # ------------------------------------------------------------------

    def _htn_primary_targets(
        self,
        actor: UnitV2,
        allies: List[UnitV2],
        shadow_enemies: List[UnitV2],
        board: BeliefBoardV2,
        bmap: BattleMap,
    ) -> Dict[int, int]:
        """Returns {ally_uid: assigned_enemy_uid} via bipartite LSA when >=2 tactical allies exist."""
        if not self.enable_htn or actor.spec.int_tier < 3:
            return {}
        tactical_allies = [a for a in allies if a.alive and a.spec.int_tier >= 3 and a.debuff_turns == 0]
        if len(tactical_allies) < 2 or not shadow_enemies:
            return {}

        n_a = len(tactical_allies)
        n_e = len(shadow_enemies)
        # Allow multiple allies to focus-fire a single boss or assign across squad
        if n_e == 1:
            return {a.uid: shadow_enemies[0].uid for a in tactical_allies}

        # Cost matrix (lower is better): prioritize wounded high-threat targets reachable by each ally
        cost = np.zeros((n_a, n_e), dtype=float)
        for i, a in enumerate(tactical_allies):
            for j, e in enumerate(shadow_enemies):
                dist = unit_dist_3d(a, e)
                hp_frac = e.hp / max(1.0, float(e.spec.hp))
                threat = _unit_dpr_proxy(e)
                # Prefer close, wounded, high-threat enemies; ranged allies suffer less distance penalty
                dist_pen = dist * (0.25 if (a.spec.ranged_single or a.spec.aoes) else 0.75)
                kill_bonus = 2.5 if e.hp <= _unit_dpr_proxy(a) * 1.2 else (1.0 - hp_frac) * 1.5
                cost[i, j] = dist_pen - kill_bonus - 0.08 * threat

        row_ind, col_ind = linear_sum_assignment(cost)
        assigned: Dict[int, int] = {}
        for r, c in zip(row_ind, col_ind):
            assigned[tactical_allies[r].uid] = shadow_enemies[c].uid
        return assigned

    # ------------------------------------------------------------------
    # Candidate Action Generation (Multi-Square, 3D, Dijkstra, All Mechanics)
    # ------------------------------------------------------------------

    def _generate_candidates(
        self,
        unit: UnitV2,
        allies: List[UnitV2],
        shadow_enemies: List[UnitV2],
        shadow_units: List[UnitV2],
        bmap: BattleMap,
        threat_grid: IncrementalThreatGrid,
        board: BeliefBoardV2,
        can_delay: bool,
        pending_ally_uids: Optional[Set[int]] = None,
    ) -> List[ActionV2]:
        cands: List[ActionV2] = []
        enemy_team = 1 - unit.team
        active_conds = unit.conditions.active_set()
        is_nauseated = "nauseated" in active_conds
        is_staggered = "staggered" in active_conds
        is_panicked = "panicked" in active_conds
        is_paralyzed_psychic = (
            ("paralyzed" in active_conds)
            and bool(unit.__dict__.get("is_psychic_caster", False))
        )
        has_std = unit.action_budget.can_spend_standard()

        # Movement maps at ground z=0 and (for flyers) aloft z=3 (15 ft), scaled by condition speed multipliers
        speed_mult = unit.conditions.speed_multiplier()
        if is_paralyzed_psychic or speed_mult <= 0.0 or unit.grappled_turns > 0:
            dmap_ground: Dict[Tuple[int, int], Tuple[int, int]] = {(unit.x, unit.y): (0, 0)}
            dmap_air: Dict[Tuple[int, int], Tuple[int, int]] = {}
        else:
            g_spd = unit.spec.land_sq if unit.spec.land_sq > 0 else unit.spec.fly_sq
            g_budget = min(g_spd, 14) if speed_mult >= 1.0 else (max(1, int(min(g_spd, 14) * speed_mult)) if g_spd > 0 else 0)
            dmap_ground = (
                dijkstra_move_map(unit, shadow_units, bmap, threat_grid=threat_grid, max_cost=g_budget, dest_z=0)
                if g_budget > 0
                else {(unit.x, unit.y): (0, 0)}
            )
            dmap_air = {}
            if unit.spec.fly_sq > 0:
                a_budget = min(unit.spec.fly_sq, 12) if speed_mult >= 1.0 else max(1, int(min(unit.spec.fly_sq, 12) * speed_mult))
                if a_budget > 0:
                    dmap_air = dijkstra_move_map(unit, shadow_units, bmap, threat_grid=threat_grid, max_cost=a_budget, dest_z=3)

        # Always allow staying in place to defend (fallback)
        cands.append(ActionV2("defend", (unit.x, unit.y), unit.z, -1, 0, (-1, -1), 0, 0))

        # Panicked units MUST flee if able (CRB p. 568); cannot attack, cast offensively, or delay
        if is_panicked:
            pool = dmap_air if (unit.spec.fly_sq > 0 and dmap_air) else dmap_ground
            if pool and shadow_enemies:
                best_ret = max(
                    pool.items(),
                    key=lambda kv: (
                        min(unit_dist_2d(unit, e, ax=kv[0][0], ay=kv[0][1]) for e in shadow_enemies)
                        - 2.0 * kv[1][1]
                        + (2.0 if (kv[0][0] in (0, bmap.width - unit.spec.footprint) or kv[0][1] in (0, bmap.height - unit.spec.footprint)) else 0.0)
                    ),
                )
                ret_z = 3 if (unit.spec.fly_sq > 0 and dmap_air) else 0
                cands.append(ActionV2("retreat", best_ret[0], ret_z, -1, 0, (-1, -1), best_ret[1][1], best_ret[1][0]))
            return cands

        if is_paralyzed_psychic:
            # Physically paralyzed: cannot stand up, delay, move, or make weapon attacks; can cast purely mental spells in place!
            pass
        # 0. Prone recovery: Stand Up (move action, provokes 1 AoO if threatened) + optional standard strike!
        elif unit.prone:
            stand_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
            # Stand up alone
            cands.append(ActionV2("stand_up", (unit.x, unit.y), unit.z, -1, 0, (-1, -1), stand_aoo, 0))
            if not is_nauseated and has_std:
                # Stand up + melee strike (not allowed when staggered: stand up is a move action)
                if unit.spec.melee_single is not None:
                    for e in shadow_enemies:
                        if can_melee_reach(unit, e, bmap):
                            if not is_staggered:
                                cands.append(ActionV2("stand_up", (unit.x, unit.y), unit.z, e.uid, 0, (-1, -1), stand_aoo, 0))
                            # Stay prone and attack (full_melee if able, else single move_melee)
                            mkind = "full_melee" if unit.conditions.can_full_attack() else "move_melee"
                            cands.append(ActionV2(mkind, (unit.x, unit.y), unit.z, e.uid, 0, (-1, -1), 0, 0))
                # Prone ranged allowed ONLY for crossbows or spells (CRB p. 567)
                if unit.spec.ranged_single is not None and unit.spec.ranged_range_sq > 0:
                    if unit.spec.ranged_single.is_spell or "crossbow" in unit.spec.ranged_single.name.lower():
                        for e in shadow_enemies:
                            if unit_dist_3d(unit, e) <= unit.spec.ranged_range_sq and has_los(bmap, unit.x, unit.y, unit.spec.footprint, e.x, e.y, e.spec.footprint):
                                cands.append(ActionV2("ranged", (unit.x, unit.y), unit.z, e.uid, 0, (-1, -1), 0, 0))
            return cands

        # 1. Morale Retreat candidate (or GM override == "retreat")
        hp_frac = unit.hp / max(1.0, float(unit.spec.hp))
        ally_hp = sum(a.hp for a in allies if a.alive)
        enemy_hp_est = sum(e.hp for e in shadow_enemies if e.alive)
        wants_retreat = (self.override_mode == "retreat") or (
            self.enable_morale
            and unit.spec.morale_retreat_hp > 0.0
            and hp_frac <= unit.spec.morale_retreat_hp
            and (enemy_hp_est > ally_hp * 1.15 or len([a for a in allies if a.alive]) == 1)
        )
        if wants_retreat:
            # Find farthest safe square toward map border (or aloft for flyers)
            pool = dmap_air if (unit.spec.fly_sq > 0 and dmap_air) else dmap_ground
            if pool:
                best_ret = max(
                    pool.items(),
                    key=lambda kv: (
                        min(unit_dist_2d(unit, e, ax=kv[0][0], ay=kv[0][1]) for e in shadow_enemies)
                        - 2.0 * kv[1][1]
                        + (2.0 if (kv[0][0] in (0, bmap.width - unit.spec.footprint) or kv[0][1] in (0, bmap.height - unit.spec.footprint)) else 0.0)
                    ),
                )
                ret_z = 3 if (unit.spec.fly_sq > 0 and dmap_air) else 0
                cands.append(ActionV2("retreat", best_ret[0], ret_z, -1, 0, (-1, -1), best_ret[1][1], best_ret[1][0]))

        # Nauseated or standard-action-spent units can ONLY take a single move action (CRB p. 567)
        if is_nauseated or not has_std:
            if dmap_ground and shadow_enemies:
                nearest_e = min(shadow_enemies, key=lambda e: unit_dist_3d(unit, e))
                if is_nauseated:
                    # Prefer safe repositioning away from threats when nauseated
                    best_safe = max(
                        dmap_ground.items(),
                        key=lambda kv: (
                            min(unit_dist_2d(unit, e, ax=kv[0][0], ay=kv[0][1]) for e in shadow_enemies)
                            - 3.0 * kv[1][1]
                        ),
                    )
                    cands.append(ActionV2("disengage", best_safe[0], 0, nearest_e.uid, 0, (-1, -1), best_safe[1][1], best_safe[1][0]))
                else:
                    best_adv = min(
                        dmap_ground.items(),
                        key=lambda kv: (
                            footprint_dist_2d(kv[0][0], kv[0][1], unit.spec.footprint, nearest_e.x, nearest_e.y, nearest_e.spec.footprint)
                            + 1.5 * kv[1][1]
                        ),
                    )
                    cands.append(ActionV2("disengage", best_adv[0], 0, nearest_e.uid, 0, (-1, -1), best_adv[1][1], best_adv[1][0]))
            return cands

        # 2. Universal Delay-for-Flank candidate (ONLY for flank specialists when an unacted frontline ally can still engage!)
        if (
            (not is_paralyzed_psychic)
            and can_delay
            and self.enable_delay_flank
            and unit.spec.melee_single is not None
            and unit.debuff_turns == 0
            and unit.grappled_turns == 0
            and (unit.spec.has_sneak or "pack_flanker" in unit.spec.tags)
        ):
            # Only delay if a frontline melee ally (not a backline healer/wizard) STILL HAS A TURN LEFT this round
            # and is not already adjacent to an enemy (i.e. delaying actually lets them close and set a new flank!)
            unacted_frontline = [
                a for a in allies
                if a.alive
                and a.uid != unit.uid
                and (pending_ally_uids is None or a.uid in pending_ally_uids)
                and a.spec.melee_single is not None
                and a.debuff_turns == 0
                and a.grappled_turns == 0
                and not a.spec.heals
                and not a.spec.aoes
                and not any(can_melee_reach(a, e, bmap) for e in shadow_enemies)
            ]
            if unacted_frontline:
                r_u = max(1, unit.spec.reach_sq)
                ufp = unit.spec.footprint
                already_can_flank = False
                for e in shadow_enemies:
                    if e.z > r_u:
                        continue
                    x0 = max(0, e.x - r_u - ufp + 1)
                    x1 = min(bmap.width - ufp, e.x + e.spec.footprint - 1 + r_u)
                    y0 = max(0, e.y - r_u - ufp + 1)
                    y1 = min(bmap.height - ufp, e.y + e.spec.footprint - 1 + r_u)
                    for px in range(x0, x1 + 1):
                        for py in range(y0, y1 + 1):
                            if (px, py) in dmap_ground and is_flanking_v2(unit, e, shadow_units, bmap, ax=px, ay=py, az=0):
                                already_can_flank = True
                                break
                        if already_can_flank:
                            break
                    if already_can_flank:
                        break
                # Also check if a flanking charge is already available right now!
                if not already_can_flank:
                    spd_g = unit.spec.land_sq if unit.spec.land_sq > 0 else unit.spec.fly_sq
                    if any(
                        any(can_melee_reach(a, e, bmap) for a in allies if a.alive and a.uid != unit.uid and a.spec.melee_single)
                        and unit_dist_2d(unit, e) <= min(spd_g * 2, 18) + r_u
                        for e in shadow_enemies
                    ):
                        already_can_flank = True
                if not already_can_flank:
                    cands.append(ActionV2("delay", (unit.x, unit.y), unit.z, -1, 0, (-1, -1), 0, 0))

        # 3. Full Melee (from current square or 5-ft step!) & Move+Melee
        charge_blocked = (
            bool({"entangled", "fatigued", "exhausted", "grappled", "pinned", "paralyzed", "panicked", "frightened"} & active_conds)
            or unit.grappled_turns > 0
            or is_staggered
        )
        if unit.spec.melee_single is not None and not is_paralyzed_psychic:
            r_u = max(1, unit.spec.reach_sq)
            ufp = unit.spec.footprint
            five_ft_tiles = [
                pos for pos, (mc, aoos) in dmap_ground.items()
                if (pos == (unit.x, unit.y) and unit.z == 0)
                or (max(abs(pos[0] - unit.x), abs(pos[1] - unit.y)) <= 1 and mc <= 1 and aoos == 0 and unit.z == 0)
            ]
            if unit.z > 0 and (unit.x, unit.y) in dmap_air:
                five_ft_tiles.append((unit.x, unit.y))

            dmap_charge: Optional[Dict[Tuple[int, int], Tuple[int, int]]] = None
            for e in shadow_enemies:
                # Full attack options (stay or 5-ft step; blocked when staggered!)
                if unit.conditions.can_full_attack():
                    best_full_pos = None
                    best_full_rank = (-1, -1, -1)
                    for pos in five_ft_tiles:
                        z_here = 0 if pos in dmap_ground and unit.z == 0 else unit.z
                        if not can_melee_reach(unit, e, bmap, ax=pos[0], ay=pos[1], az=z_here):
                            continue
                        flk = 1 if is_flanking_v2(unit, e, shadow_units, bmap, ax=pos[0], ay=pos[1], az=z_here) else 0
                        lane = 1 if has_open_opposite_lane(unit, e, shadow_units, bmap, ax=pos[0], ay=pos[1]) else 0
                        stay = 1 if pos == (unit.x, unit.y) else 0
                        rk = (flk, lane, stay)
                        if rk > best_full_rank:
                            best_full_rank = rk
                            best_full_pos = (pos, z_here)
                    if best_full_pos is not None:
                        pos, z_here = best_full_pos
                        mc = 0 if pos == (unit.x, unit.y) else 1
                        cands.append(ActionV2("full_melee", pos, z_here, e.uid, 0, (-1, -1), 0, mc))

                # O(local) bounding box around enemy e instead of scanning whole dmap!
                if e.z > r_u:
                    continue
                x0 = max(0, e.x - r_u - ufp + 1)
                x1 = min(bmap.width - ufp, e.x + e.spec.footprint - 1 + r_u)
                y0 = max(0, e.y - r_u - ufp + 1)
                y1 = min(bmap.height - ufp, e.y + e.spec.footprint - 1 + r_u)

                reach_tiles: List[Tuple[Tuple[int, int], int, int, int, int]] = []
                for px in range(x0, x1 + 1):
                    for py in range(y0, y1 + 1):
                        dm = dmap_ground.get((px, py))
                        if dm is None:
                            continue
                        mc, aoos = dm
                        if is_staggered and (mc > 1 or (mc == 1 and aoos > 0) or max(abs(px - unit.x), abs(py - unit.y)) > 1):
                            continue  # Staggered cannot combine move action (>5ft) + standard attack!
                        if not can_melee_reach(unit, e, bmap, ax=px, ay=py, az=0):
                            continue
                        flk = 1 if is_flanking_v2(unit, e, shadow_units, bmap, ax=px, ay=py, az=0) else 0
                        lane = 1 if has_open_opposite_lane(unit, e, shadow_units, bmap, ax=px, ay=py) else 0
                        reach_tiles.append(((px, py), mc, aoos, flk, lane))

                if reach_tiles:
                    best_mv = max(reach_tiles, key=lambda t: (t[3] * 3 - t[2] * 2 + t[4] * 1.2 - 0.1 * t[1]))
                    cands.append(ActionV2("move_melee", best_mv[0], 0, e.uid, 0, (-1, -1), best_mv[2], best_mv[1]))
                    min_aoo_mv = min(reach_tiles, key=lambda t: (t[2], t[1], -t[3], -t[4]))
                    if min_aoo_mv[0] != best_mv[0]:
                        cands.append(ActionV2("move_melee", min_aoo_mv[0], 0, e.uid, 0, (-1, -1), min_aoo_mv[2], min_aoo_mv[1]))
                elif not charge_blocked:
                    # Double-move / Charge only if enemy is within 2x move speed and not entangled/fatigued/exhausted/grappled!
                    spd_g = unit.spec.land_sq if unit.spec.land_sq > 0 else unit.spec.fly_sq
                    chg_lim = min(spd_g * 2, 18)
                    if unit_dist_2d(unit, e) <= chg_lim + r_u:
                        if dmap_charge is None:
                            dmap_charge = dijkstra_move_map(
                                unit, shadow_units, bmap, threat_grid=threat_grid,
                                max_cost=chg_lim, dest_z=0
                            )
                        chg_tiles = []
                        for px in range(x0, x1 + 1):
                            for py in range(y0, y1 + 1):
                                dm = dmap_charge.get((px, py))
                                if dm is None or dm[0] <= spd_g:
                                    continue
                                if not can_melee_reach(unit, e, bmap, ax=px, ay=py, az=0):
                                    continue
                                flk = 1 if is_flanking_v2(unit, e, shadow_units, bmap, ax=px, ay=py, az=0) else 0
                                lane = 1 if has_open_opposite_lane(unit, e, shadow_units, bmap, ax=px, ay=py) else 0
                                chg_tiles.append(((px, py), dm[0], dm[1], flk, lane))
                        if chg_tiles:
                            best_chg = max(chg_tiles, key=lambda t: (t[3] * 3 + t[4] * 1.2 - t[2] * 2 - 0.1 * t[1]))
                            cands.append(ActionV2("charge", best_chg[0], 0, e.uid, 0, (-1, -1), best_chg[2], best_chg[1]))

        # 4. Ranged Attacks & Cheap VoI Probes (can move to safe/aloft tile first!)
        ranged_pool = unit.spec.ranged_full if unit.spec.ranged_full else ((unit.spec.ranged_single,) if unit.spec.ranged_single is not None else ())
        only_bombs_empty = (
            unit.bomb_charges_left == 0
            and bool(ranged_pool)
            and all((not r.is_spell) and ("bomb" in r.name.lower()) for r in ranged_pool)
        )
        has_spell_ranged = any(r.is_spell for r in ranged_pool)
        if (
            unit.spec.ranged_single is not None
            and unit.spec.ranged_range_sq > 0
            and not only_bombs_empty
            and (not is_paralyzed_psychic or has_spell_ranged)
        ):
            # Choose best firing spot (stay if safe, else 5-ft step or kite tile or aloft z=3)
            safe_spots: List[Tuple[Tuple[int, int], int, int, int]] = []
            if not threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z):
                safe_spots.append(((unit.x, unit.y), unit.z, 0, 0))
            else:
                # Try 5-ft step out of threat first
                for pos, (mc, aoos) in dmap_ground.items():
                    if mc <= 1 and aoos == 0 and not threat_grid.is_threatened(enemy_team, pos[0], pos[1], unit.spec.footprint, 0):
                        safe_spots.append((pos, 0, mc, aoos))
                        break
            # Add best standoff ground tile (for ranged/casters) OR forward staging tile (for melee strikers!)
            is_melee_striker = (unit.spec.has_sneak or unit.spec.dom_arch in (1, 4)) and unit.spec.melee_single is not None
            if dmap_ground:
                if is_melee_striker:
                    # Advance toward nearest enemy into next-turn flanking staging distance (2-4 sq, 0 AoOs, unthreatened)
                    stage_g = min(
                        dmap_ground.items(),
                        key=lambda kv: (
                            kv[1][1] * 8.0
                            + (6.0 if threat_grid.is_threatened(enemy_team, kv[0][0], kv[0][1], unit.spec.footprint, 0) else 0.0)
                            + abs(min(unit_dist_2d(unit, e, ax=kv[0][0], ay=kv[0][1]) for e in shadow_enemies) - 3.0)
                        ),
                    )
                    if all(s[0] != stage_g[0] or s[1] != 0 for s in safe_spots):
                        safe_spots.append((stage_g[0], 0, stage_g[1][0], stage_g[1][1]))
                else:
                    kite_g = max(
                        dmap_ground.items(),
                        key=lambda kv: (
                            min(unit_dist_2d(unit, e, ax=kv[0][0], ay=kv[0][1]) for e in shadow_enemies)
                            - 3.0 * kv[1][1]
                            - (2.0 if threat_grid.is_threatened(enemy_team, kv[0][0], kv[0][1], unit.spec.footprint, 0) else 0.0)
                        ),
                    )
                    if all(s[0] != kite_g[0] or s[1] != 0 for s in safe_spots):
                        safe_spots.append((kite_g[0], 0, kite_g[1][0], kite_g[1][1]))
            if dmap_air:
                kite_a = max(
                    dmap_air.items(),
                    key=lambda kv: (
                        min(unit_dist_2d(unit, e, ax=kv[0][0], ay=kv[0][1]) for e in shadow_enemies)
                        - 2.0 * kv[1][1]
                    ),
                )
                safe_spots.append((kite_a[0], 3, kite_a[1][0], kite_a[1][1]))

            if not safe_spots:
                safe_spots.append(((unit.x, unit.y), unit.z, 0, 0))

            for e in shadow_enemies:
                for pos, pz, mc, aoos in safe_spots[:2]:
                    if is_staggered and (mc > 1 or (mc == 1 and aoos > 0) or pz != unit.z or max(abs(pos[0] - unit.x), abs(pos[1] - unit.y)) > 1):
                        continue
                    d3 = unit_dist_3d(unit, e, ax=pos[0], ay=pos[1], az=pz)
                    if d3 > unit.spec.ranged_range_sq:
                        continue
                    if not has_los(bmap, pos[0], pos[1], unit.spec.footprint, e.x, e.y, e.spec.footprint):
                        continue
                    cast_aoo = 1 if threat_grid.is_threatened(enemy_team, pos[0], pos[1], unit.spec.footprint, pz, require_aoo_ready=True) else 0
                    # Spell cantrips (Acid Splash, Ray of Frost) are VoI probes; bows/javelins are standard ranged
                    if self.enable_voi and any(r.is_spell for r in unit.spec.ranged_full):
                        for ridx, rspec in enumerate(unit.spec.ranged_full):
                            cands.append(ActionV2("probe", pos, pz, e.uid, ridx, (-1, -1), aoos + cast_aoo, mc))
                    else:
                        cands.append(ActionV2("ranged", pos, pz, e.uid, 0, (-1, -1), aoos + cast_aoo, mc))

        # 5. Full-Grid Zero-FF AoEs (Breath Weapon / Fireball / Lightning Bolt)
        for aidx, aspec in enumerate(unit.spec.aoes):
            if aidx >= len(unit.aoe_uses):
                continue
            uses_left = unit.aoe_uses[aidx]
            cd_left = unit.aoe_cds[aidx] if aidx < len(unit.aoe_cds) else 0
            if (uses_left == 0) or (cd_left > 0):
                continue
            # Build per-enemy expected damage weights strictly from BeliefBoardV2
            e_weights = {
                e.uid: _expected_aoe_unit_dmg(unit, aspec, e, board)
                for e in shadow_enemies
            }
            if max(e_weights.values(), default=0.0) <= 0.5:
                continue

            # Try casting from current safe tile or aloft / repositioned line-up tile
            cast_spots = [((unit.x, unit.y), unit.z, 0, 0)]
            if dmap_air and unit.z == 0:
                best_air = min(
                    dmap_air.items(),
                    key=lambda kv: (kv[1][1], abs(kv[0][0] - unit.x) + abs(kv[0][1] - unit.y)),
                )
                cast_spots.append((best_air[0], 3, best_air[1][0], best_air[1][1]))
            elif aspec.shape in ("line", "cone") and dmap_ground:
                # Sample up to 3 repositioned tiles closer to enemy centroid for better line/cone geometry
                ecx = int(round(sum(e.x for e in shadow_enemies) / len(shadow_enemies)))
                ecy = int(round(sum(e.y for e in shadow_enemies) / len(shadow_enemies)))
                sorted_g = sorted(
                    dmap_ground.items(),
                    key=lambda kv: (kv[1][1], abs(kv[0][0] - ecx) + abs(kv[0][1] - ecy)),
                )
                for pos, (mc, aoos) in sorted_g[:2]:
                    if pos != (unit.x, unit.y):
                        cast_spots.append((pos, 0, mc, aoos))

            allow_ff = (unit.spec.int_tier <= 1) or (self.override_mode == "reckless")
            for pos, pz, mc, aoos in cast_spots:
                if is_staggered and (mc > 1 or (mc == 1 and aoos > 0) or pz != unit.z or max(abs(pos[0] - unit.x), abs(pos[1] - unit.y)) > 1):
                    continue
                tmp_caster = unit.copy()
                tmp_caster.x, tmp_caster.y, tmp_caster.z = pos[0], pos[1], pz
                res = find_best_aoe_v2(tmp_caster, aspec, shadow_units, bmap, enemy_weights=e_weights, allow_ff=allow_ff)
                if res is not None:
                    center, hit_e, hit_a, _ = res
                    cast_aoo = (
                        1
                        if (aspec.is_spell and threat_grid.is_threatened(enemy_team, pos[0], pos[1], unit.spec.footprint, pz, require_aoo_ready=True))
                        else 0
                    )
                    # Tag focus_uid as primary target label if caught in the AoE
                    focus_id = -1
                    if self.override_mode.startswith("focus:"):
                        try:
                            focus_id = int(self.override_mode.split(":", 1)[1])
                        except Exception:
                            focus_id = -1
                    prim_tgt = focus_id if focus_id in hit_e else hit_e[0]
                    cands.append(ActionV2("aoe", pos, pz, prim_tgt, aidx, center, aoos + cast_aoo, mc))

        # 6. Control Spells (Hold Person, Slow, Dominate Person, Blindness)
        for cidx, cspec in enumerate(unit.spec.controls):
            if cidx >= len(unit.ctrl_uses) or unit.ctrl_uses[cidx] <= 0:
                continue
            cast_aoo = (
                1
                if (cspec.is_spell and threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True))
                else 0
            )
            for e in shadow_enemies:
                if e.debuff_turns > 0:
                    continue
                if unit_dist_3d(unit, e) > cspec.range_sq:
                    continue
                if not has_los(bmap, unit.x, unit.y, unit.spec.footprint, e.x, e.y, e.spec.footprint):
                    continue
                cands.append(ActionV2("control", (unit.x, unit.y), unit.z, e.uid, cidx, (-1, -1), cast_aoo, 0))

        # 7. Healing (Cure Serious Wounds, Channel Positive Energy)
        for hidx, hspec in enumerate(unit.spec.heals):
            if hidx >= len(unit.heal_uses) or unit.heal_uses[hidx] <= 0:
                continue
            is_pos_heal = not any(k in hspec.name.lower() for k in ("negative", "inflict", "harm", "unholy"))
            wounded_allies = [
                a for a in allies
                if a.alive and a.hp < a.spec.hp * 0.72
                and not (is_pos_heal and a.spec.ctype.strip().lower() == "undead")
            ]
            if not wounded_allies:
                continue
            if hspec.is_aoe_allies:
                in_rng = [a for a in wounded_allies if unit_dist_3d(unit, a) <= hspec.radius_sq]
                if in_rng:
                    cast_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
                    cands.append(ActionV2("heal", (unit.x, unit.y), unit.z, in_rng[0].uid, hidx, (unit.x, unit.y), cast_aoo, 0))
            else:
                most_hurt = min(wounded_allies, key=lambda a: a.hp / max(1.0, float(a.spec.hp)))
                # Find tile adjacent to most_hurt (or self if self-healing)
                if most_hurt.uid == unit.uid:
                    cast_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
                    cands.append(ActionV2("heal", (unit.x, unit.y), unit.z, unit.uid, hidx, (-1, -1), cast_aoo, 0))
                else:
                    adj_tiles = [
                        (pos, mc, aoos)
                        for pos, (mc, aoos) in dmap_ground.items()
                        if footprint_dist_2d(pos[0], pos[1], unit.spec.footprint, most_hurt.x, most_hurt.y, most_hurt.spec.footprint) <= max(1, hspec.range_sq)
                    ]
                    if adj_tiles and not is_staggered:
                        best_h = min(adj_tiles, key=lambda t: (t[2], t[1]))
                        cast_aoo = 1 if threat_grid.is_threatened(enemy_team, best_h[0][0], best_h[0][1], unit.spec.footprint, 0, require_aoo_ready=True) else 0
                        cands.append(ActionV2("heal", best_h[0], 0, most_hurt.uid, hidx, (-1, -1), best_h[2] + cast_aoo, best_h[1]))

        # 8. Buffs (Haste, Shield, Bless, Barkskin, Blur, Mirror Image, Invisibility)
        for bidx, bspec in enumerate(unit.spec.buffs):
            if bidx >= len(unit.buff_uses) or unit.buff_uses[bidx] <= 0:
                continue
            # Don't recast an already active buff of the same name
            if any(ab.name == bspec.name for ab in unit.active_buffs):
                continue
            cast_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
            # Try 5-ft step out of threat if threatened before buffing
            bpos = (unit.x, unit.y)
            bmc = 0
            if cast_aoo > 0:
                for pos, (mc, aoos) in dmap_ground.items():
                    if mc <= 1 and aoos == 0 and not threat_grid.is_threatened(enemy_team, pos[0], pos[1], unit.spec.footprint, 0, require_aoo_ready=True):
                        bpos, bmc, cast_aoo = pos, mc, 0
                        break
            cands.append(ActionV2("buff", bpos, unit.z if bpos == (unit.x, unit.y) else 0, unit.uid, bidx, (-1, -1), cast_aoo, bmc))

        # 9. Terrain Control (Web, Grease, Obscuring Mist, Wall)
        for tidx, tspec in enumerate(unit.spec.terrains):
            if tidx >= len(unit.terrain_uses) or unit.terrain_uses[tidx] <= 0:
                continue
            tres = find_best_terrain_v2(unit, tspec, shadow_units, bmap)
            if tres is not None:
                tcenter, _, _ = tres
                cast_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
                cands.append(ActionV2("terrain", (unit.x, unit.y), unit.z, -1, tidx, tcenter, cast_aoo, 0))

        # 9a. Multi-Stage Summon Spells (`Summon Monster I-IX`, `Summon Nature's Ally`)
        active_own_summons = sum(1 for a in allies if a.alive and a.is_summon)
        if active_own_summons < 2:
            for sidx, sspec in enumerate(unit.spec.summons):
                if sidx >= len(unit.summon_uses) or unit.summon_uses[sidx] <= 0:
                    continue
                if sspec.is_summoner_sla:
                    is_master = bool("master_summoner" in unit.spec.tags or getattr(unit, "is_master_summoner", False))
                    sla_ok, _, _ = validate_summoner_eidolon_sla_concurrency(
                        unit.uid, allies, is_master_summoner=is_master, incoming_is_sla=True, override_engine=DEFAULT_OVERRIDE_ENGINE
                    )
                    if not sla_ok:
                        continue
                # Pick highest-value spawn tile near nearest enemy (preferring flanking opposite an ally!)
                nearest_e = min(shadow_enemies, key=lambda e: unit_dist_3d(unit, e))
                best_sp = (max(0, min(bmap.width - 2, nearest_e.x - 1)), max(0, min(bmap.height - 2, nearest_e.y)))
                best_sc = -1e9
                for dx in range(-2, 3):
                    for dy in range(-2, 3):
                        sx, sy = nearest_e.x + dx, nearest_e.y + dy
                        if not (0 <= sx < bmap.width and 0 <= sy < bmap.height):
                            continue
                        if bmap.is_blocked(sx, sy):
                            continue
                        if max(abs(sx - unit.x), abs(sy - unit.y)) > sspec.range_sq:
                            continue
                        # Favor adjacent to target AND opposite a melee ally for flanking setup!
                        d_e = max(abs(sx - nearest_e.x), abs(sy - nearest_e.y))
                        if d_e < 1 or d_e > 2:
                            continue
                        sc = 3.0 - d_e
                        for al in allies:
                            if al.alive and al.uid != unit.uid and al.spec.melee_single is not None:
                                # Opposite side vector check
                                if (sx - nearest_e.x) * (al.x - nearest_e.x) + (sy - nearest_e.y) * (al.y - nearest_e.y) < 0:
                                    sc += 4.0
                        if sc > best_sc:
                            best_sc = sc
                            best_sp = (sx, sy)
                cast_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
                cands.append(ActionV2("summon", (unit.x, unit.y), unit.z, nearest_e.uid, sidx, best_sp, cast_aoo, 0))

        # 9a2. Multi-Stage Polymorph Spells (`Enlarge Person`, `Beast Shape`, `Form of the Dragon`)
        if unit.polymorphed_turns == 0:
            for pidx, pspec in enumerate(unit.spec.polymorphs):
                if pidx >= len(unit.poly_uses) or unit.poly_uses[pidx] <= 0:
                    continue
                cast_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
                ppos, pmc = (unit.x, unit.y), 0
                if cast_aoo > 0:
                    for pos, (mc, aoos) in dmap_ground.items():
                        if mc <= 1 and aoos == 0 and not threat_grid.is_threatened(enemy_team, pos[0], pos[1], unit.spec.footprint, 0, require_aoo_ready=True):
                            ppos, pmc, cast_aoo = pos, mc, 0
                            break
                cands.append(ActionV2("polymorph", ppos, unit.z if ppos == (unit.x, unit.y) else 0, unit.uid, pidx, (-1, -1), cast_aoo, pmc))

        # 9b. Ready Action Spell Interrupt (archers/skirmishers disrupting an inferred enemy caster!)
        if (
            (not is_paralyzed_psychic)
            and unit.spec.ranged_single is not None
            and not unit.spec.ranged_single.is_spell
            and unit.spec.ranged_range_sq >= 8
            and unit.spec.int_tier >= 3
            and not threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z)
        ):
            for e in shadow_enemies:
                if e.hidden or e.debuff_turns > 0:
                    continue
                b = board.beliefs.get(e.uid)
                if b is not None and b.inferred_caster and unit_dist_3d(unit, e) <= unit.spec.ranged_range_sq:
                    if has_los(bmap, unit.x, unit.y, unit.spec.footprint, e.x, e.y, e.spec.footprint):
                        cands.append(ActionV2("ready_interrupt", (unit.x, unit.y), unit.z, e.uid, 0, (-1, -1), 0, 0))

        # 9c. Grapple Escape, Active Combat Maneuvers, Spring Attack, and Combat Consumables
        is_grappled_now = (unit.grappled_turns > 0) or ("grappled" in active_conds)
        if is_grappled_now and not is_paralyzed_psychic:
            # 5 = escape_grapple in MANEUVER_ACTION_ORDER
            cands.append(ActionV2("maneuver", (unit.x, unit.y), unit.z, unit.grappler_uid, 5, (-1, -1), 0, 0))

        if (
            (not is_paralyzed_psychic)
            and (not is_grappled_now)
            and unit.spec.melee_single is not None
            and unit.spec.int_tier >= 2
        ):
            eitr_u = bool(unit.spec.use_elephant_in_the_room)
            feats_l = [str(f).lower() for f in unit.spec.feats]
            trained_maneuvers: List[Tuple[int, str]] = []
            for m_idx, m_name in enumerate(MANEUVER_ACTION_ORDER):
                if m_name == "escape_grapple":
                    continue
                if m_name == "hamstring" and not eitr_u:
                    continue
                is_imp = attacker_has_improved_maneuver(unit, m_name, free_rider=False, use_elephant_in_the_room=eitr_u)
                if (
                    is_imp
                    or (m_name == "grapple" and (unit.spec.has_grab or unit.spec.constrict_dmg > 0))
                    or (m_name == "trip" and unit.spec.has_trip)
                    or (m_name == "dirty_trick" and any("dirty trick" in f for f in feats_l))
                ):
                    trained_maneuvers.append((m_idx, m_name))
            if trained_maneuvers:
                for e in shadow_enemies:
                    if e.z > max(1, unit.spec.reach_sq):
                        continue
                    # Pick best tile in melee reach for this maneuver (prefer current tile / 0 AoO)
                    m_pos = None
                    m_mc, m_aoo = 0, 0
                    if can_melee_reach(unit, e, bmap):
                        m_pos = (unit.x, unit.y)
                    elif not is_staggered:
                        r_u = max(1, unit.spec.reach_sq)
                        ufp = unit.spec.footprint
                        best_t = None
                        for px in range(max(0, e.x - r_u - ufp + 1), min(bmap.width - ufp, e.x + e.spec.footprint - 1 + r_u) + 1):
                            for py in range(max(0, e.y - r_u - ufp + 1), min(bmap.height - ufp, e.y + e.spec.footprint - 1 + r_u) + 1):
                                dm = dmap_ground.get((px, py))
                                if dm is not None and can_melee_reach(unit, e, bmap, ax=px, ay=py, az=0):
                                    cand_t = (dm[1], dm[0], (px, py))
                                    if best_t is None or cand_t < best_t:
                                        best_t = cand_t
                        if best_t is not None:
                            m_aoo, m_mc, m_pos = best_t
                    if m_pos is None:
                        continue
                    for m_idx, m_name in trained_maneuvers:
                        if m_name == "trip" and (e.prone or e.z > 0 or e.spec.appearance.ctype_silhouette == "ooze"):
                            continue
                        if m_name == "grapple" and e.grappled_turns > 0:
                            continue
                        if m_name == "disarm" and (e.disarmed_turns > 0 or e.spec.appearance.weapon_visual not in ("two_handed_melee", "shield_melee", "dual_light", "bow_ranged")):
                            continue
                        prov_aoo = 0 if attacker_has_improved_maneuver(unit, m_name, free_rider=False, use_elephant_in_the_room=eitr_u) else 1
                        cands.append(ActionV2("maneuver", m_pos, 0, e.uid, m_idx, (-1, -1), m_aoo + prov_aoo, m_mc))

        # 9d. Spring Attack & Spring-Heeled Reaping hit-and-run candidates
        if (
            (not is_paralyzed_psychic)
            and (not is_grappled_now)
            and (not is_staggered)
            and unit.z == 0
            and unit.spec.melee_single is not None
            and _has_spring_attack(unit)
            and dmap_ground
        ):
            spd_g = min(unit.spec.land_sq if unit.spec.land_sq > 0 else unit.spec.fly_sq, 14)
            r_u = max(1, unit.spec.reach_sq)
            ufp = unit.spec.footprint
            can_reap2 = _has_spring_heeled_reaping(unit)
            for e in shadow_enemies:
                if e.z > r_u:
                    continue
                strike_cands: List[Tuple[int, Tuple[int, int]]] = []
                for px in range(max(0, e.x - r_u - ufp + 1), min(bmap.width - ufp, e.x + e.spec.footprint - 1 + r_u) + 1):
                    for py in range(max(0, e.y - r_u - ufp + 1), min(bmap.height - ufp, e.y + e.spec.footprint - 1 + r_u) + 1):
                        dm = dmap_ground.get((px, py))
                        if dm is None or dm[0] >= spd_g:
                            continue
                        if can_melee_reach(unit, e, bmap, ax=px, ay=py, az=0):
                            strike_cands.append((dm[0], (px, py)))
                if not strike_cands:
                    continue
                strike_cands.sort(key=lambda x: x[0])
                d_in, spos = strike_cands[0]
                rem_mv = spd_g - d_in
                if rem_mv < 1:
                    continue
                # Check optional 2nd target reachable from strike tile for Spring-Heeled Reaping!
                second_uid_tag = 0
                if can_reap2:
                    for e2 in shadow_enemies:
                        if e2.uid != e.uid and e2.z <= r_u and can_melee_reach(unit, e2, bmap, ax=spos[0], ay=spos[1], az=0):
                            second_uid_tag = e2.uid + 1
                            break
                # Pick best safe retreat tile within remaining movement budget!
                best_end = None
                best_end_sc = -1e9
                for ex in range(max(0, spos[0] - rem_mv), min(bmap.width - ufp, spos[0] + rem_mv) + 1):
                    for ey in range(max(0, spos[1] - rem_mv), min(bmap.height - ufp, spos[1] + rem_mv) + 1):
                        if (ex, ey) == spos or bmap.footprint_blocked(ex, ey, ufp):
                            continue
                        if any(o.alive and o.uid != unit.uid and o.z == 0 and (set(o.footprint_tiles()) & set(unit.footprint_tiles(ex, ey))) for o in shadow_units):
                            continue
                        d_out = max(abs(ex - spos[0]), abs(ey - spos[1]))
                        if d_in + d_out > spd_g:
                            continue
                        min_d = min(unit_dist_2d(unit, oe, ax=ex, ay=ey) for oe in shadow_enemies)
                        thr = 1 if threat_grid.is_threatened(enemy_team, ex, ey, ufp, 0) else 0
                        sc = min_d * 2.0 - thr * 6.0
                        if sc > best_end_sc:
                            best_end_sc = sc
                            best_end = ((ex, ey), d_out)
                if best_end is not None:
                    cands.append(ActionV2("spring_attack", best_end[0], 0, e.uid, second_uid_tag, spos, 0, d_in + best_end[1]))

        # 9e. Combat Consumables (Healing / Buff / Restoration Potions)
        if unit.combat_consumables and not is_paralyzed_psychic:
            for cidx, citem in enumerate(unit.combat_consumables):
                if int(citem.get("qty", 0)) <= 0:
                    continue
                ckind = str(citem.get("kind", "heal")).lower()
                if ckind == "heal" and unit.hp >= unit.spec.hp * 0.65:
                    continue
                if ckind == "buff" and any(ab.name.lower() == str(citem.get("name", "")).lower() for ab in unit.active_buffs):
                    continue
                if ckind == "restore" and not ({"fatigued", "exhausted"} & active_conds) and unit.conditions.negative_levels <= 0:
                    continue
                c_aoo = 1 if threat_grid.is_threatened(enemy_team, unit.x, unit.y, unit.spec.footprint, unit.z, require_aoo_ready=True) else 0
                cpos, cmc = (unit.x, unit.y), 0
                if c_aoo > 0 and not is_grappled_now:
                    for pos, (mc, aoos) in dmap_ground.items():
                        if mc <= 1 and aoos == 0 and not threat_grid.is_threatened(enemy_team, pos[0], pos[1], unit.spec.footprint, 0, require_aoo_ready=True):
                            cpos, cmc, c_aoo = pos, mc, 0
                            break
                cands.append(ActionV2("consumable", cpos, unit.z if cpos == (unit.x, unit.y) else 0, unit.uid, cidx, (-1, -1), c_aoo, cmc))

        # 10. Advance / Disengage (if unable to reach melee/ranged cleanly)
        if (not is_paralyzed_psychic) and not any(c.kind in ("full_melee", "move_melee", "charge", "ranged", "aoe") for c in cands):
            if dmap_ground:
                nearest_e = min(shadow_enemies, key=lambda e: unit_dist_3d(unit, e))
                best_adv = min(
                    dmap_ground.items(),
                    key=lambda kv: (
                        footprint_dist_2d(kv[0][0], kv[0][1], unit.spec.footprint, nearest_e.x, nearest_e.y, nearest_e.spec.footprint)
                        + 1.5 * kv[1][1]
                    ),
                )
                cands.append(ActionV2("disengage", best_adv[0], 0, nearest_e.uid, 0, (-1, -1), best_adv[1][1], best_adv[1][0]))

        # Deduplicate identical candidates cleanly
        seen: Set[ActionV2] = set()
        uniq: List[ActionV2] = []
        for c in cands:
            if c not in seen:
                seen.add(c)
                uniq.append(c)
        return uniq

    # ------------------------------------------------------------------
    # Unified HP-Swing Action Scoring + Combined-Threat 2-Ply Counter-Response
    # ------------------------------------------------------------------

    def _immediate_hp_swing(
        self,
        unit: UnitV2,
        act: ActionV2,
        allies: List[UnitV2],
        shadow_enemies: List[UnitV2],
        shadow_units: List[UnitV2],
        shadow_by_id: Dict[int, UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
        dials: np.ndarray,
        round_num: int,
    ) -> Tuple[float, float, float]:
        """
        Computes `(hp_swing, coord_bonus, voi_bonus)` on a unified HP-equivalent scale.
        """
        dmg_w = max(0.5, dials[0] / 3.6)
        kill_w = max(0.5, dials[1] / 1.4)
        aoe_w = max(0.5, dials[3] / 4.5)
        ctrl_w = max(0.3, dials[4] / 1.8)
        flank_w = max(0.3, dials[5] / 2.0)
        heal_w = float(np.clip(dials[12], 0.4, 2.2)) if len(dials) >= 16 else 1.0
        buff_w = float(np.clip(dials[13], 0.4, 2.2)) if len(dials) >= 16 else 1.0
        terr_w = float(np.clip(dials[14], 0.4, 2.2)) if len(dials) >= 16 else 1.0
        voi_w = float(np.clip(dials[15], 0.3, 2.2)) if len(dials) >= 16 else 1.0

        hp_swing = 0.0
        coord_bonus = 0.0
        voi_bonus = 0.0

        # GM focus:<uid> override bonus
        focus_uid = -1
        if self.override_mode.startswith("focus:"):
            try:
                focus_uid = int(self.override_mode.split(":", 1)[1])
            except Exception:
                focus_uid = -1

        exp_rounds_left = max(1.5, 4.5 - 0.5 * max(0, round_num - 1))

        # Zero-leak Observed Threat Priority (strictly from BeliefBoardV2 public CombatEvents!)
        obs_threat_bonus: Dict[int, float] = {}
        if unit.spec.int_tier >= 3 and shadow_enemies:
            tot_obs_dmg = sum(
                (board.beliefs[e.uid].observed_damage_dealt if e.uid in board.beliefs else 0.0)
                for e in shadow_enemies
            )
            if tot_obs_dmg >= 25.0:
                for e in shadow_enemies:
                    b_e = board.beliefs.get(e.uid)
                    if b_e is None:
                        continue
                    share = b_e.observed_damage_dealt / tot_obs_dmg
                    if share >= 0.45:
                        obs_threat_bonus[e.uid] = min(14.0, 6.0 + 10.0 * (share - 0.40))

        if act.kind in ("full_melee", "move_melee", "charge"):
            tgt = shadow_by_id.get(act.target_uid)
            if tgt is None:
                return -10.0, 0.0, 0.0
            flk = is_flanking_v2(unit, tgt, shadow_units, bmap, ax=act.dest[0], ay=act.dest[1], az=act.dest_z)
            if act.kind == "full_melee" or (act.kind == "charge" and unit.spec.has_pounce):
                edmg = expected_routine_dmg_belief(
                    unit, unit.spec.melee_full, tgt, board, bmap, shadow_units,
                    flanking=flk, charge=(act.kind == "charge")
                )
            else:
                vs_m = _ai_vital_strike_mult(unit, act.kind)
                edmg = expected_attack_dmg_belief(
                    unit, unit.spec.melee_single, tgt, board, bmap, shadow_units,
                    flanking=flk, charge=(act.kind == "charge"), vital_strike_mult=vs_m
                )
            kill_prob = min(1.0, edmg / max(1.0, float(tgt.hp)))
            hp_swing = edmg * dmg_w + (12.0 * kill_prob * kill_w if edmg >= tgt.hp * 0.7 else 0.0)
            coord_bonus += obs_threat_bonus.get(tgt.uid, 0.0)
            if flk:
                coord_bonus += 2.2 * flank_w
            elif has_open_opposite_lane(unit, tgt, shadow_units, bmap, ax=act.dest[0], ay=act.dest[1]):
                # Open-lane setup for flanking teammates (Rogues / pack allies!)
                has_flanker_ally = any(
                    a.alive and a.uid != unit.uid and (a.spec.has_sneak or "pack_flanker" in a.spec.tags)
                    for a in allies
                )
                if has_flanker_ally:
                    coord_bonus += 3.2
            if act.target_uid == focus_uid:
                coord_bonus += 85.0
            if self.enable_voi:
                voi_bonus = board.compute_voi_bonus(unit, act, act.target_uid, round_num)

        elif act.kind in ("ranged", "probe"):
            tgt = shadow_by_id.get(act.target_uid)
            if tgt is None:
                return -10.0, 0.0, 0.0
            cov = has_cover(
                bmap, act.dest[0], act.dest[1], unit.spec.footprint,
                tgt.x, tgt.y, tgt.spec.footprint, shadow_units, ignore_uids={unit.uid, tgt.uid}
            )
            if act.kind == "probe" and act.ability_idx < len(unit.spec.ranged_full):
                edmg = expected_attack_dmg_belief(
                    unit, unit.spec.ranged_full[act.ability_idx], tgt, board, bmap, shadow_units, cover=cov
                )
            elif unit.conditions.can_full_attack() and act.move_cost == 0 and len(unit.spec.ranged_full) > 1 and not unit.spec.ranged_full[0].is_spell:
                edmg = expected_routine_dmg_belief(unit, unit.spec.ranged_full, tgt, board, bmap, shadow_units, cover=cov)
            else:
                rspec = unit.spec.ranged_full[0] if unit.spec.ranged_full else unit.spec.ranged_single
                edmg = expected_attack_dmg_belief(unit, rspec, tgt, board, bmap, shadow_units, cover=cov)
            kill_prob = min(1.0, edmg / max(1.0, float(tgt.hp)))
            hp_swing = edmg * dmg_w + (11.0 * kill_prob * kill_w if edmg >= tgt.hp * 0.7 else 0.0)
            # Melee strikers closing toward flanking staging distance while firing their bow gain tactical position value!
            if (unit.spec.has_sneak or unit.spec.dom_arch in (1, 4)) and unit.spec.melee_single is not None and act.move_cost > 0:
                d_before = min(unit_dist_2d(unit, e) for e in shadow_enemies)
                d_after = min(unit_dist_2d(unit, e, ax=act.dest[0], ay=act.dest[1]) for e in shadow_enemies)
                if d_before > 4 and d_after < d_before:
                    coord_bonus += min(5.0, (d_before - d_after) * 1.1)
            # Known regeneration suppressor bonus (finish regenerating foe with fire/acid!)
            if tgt.uid in board.beliefs:
                tb = board.beliefs[tgt.uid]
                atk_used = unit.spec.ranged_full[act.ability_idx] if (act.kind == "probe" and act.ability_idx < len(unit.spec.ranged_full)) else (unit.spec.ranged_full[0] if unit.spec.ranged_full else unit.spec.ranged_single)
                if atk_used is not None and tb.known_regen_suppress and atk_used.dmg_type in tb.known_regen_suppress:
                    hp_swing += 12.0 if tgt.hp <= tgt.spec.hp * 0.65 else 5.0
            if act.target_uid == focus_uid:
                coord_bonus += 85.0
            if self.enable_voi:
                voi_bonus = board.compute_voi_bonus(unit, act, act.target_uid, round_num)

        elif act.kind == "aoe":
            aspec = unit.spec.aoes[act.ability_idx]
            tmp_c = unit.copy()
            tmp_c.x, tmp_c.y, tmp_c.z = act.dest[0], act.dest[1], act.dest_z
            from engine.spatial import aoe_affected_tiles
            ox = tmp_c.x + tmp_c.spec.footprint // 2
            oy = tmp_c.y + tmp_c.spec.footprint // 2
            tiles = aoe_affected_tiles(bmap, (ox, oy), act.aoe_center, aspec)
            total_edmg = 0.0
            kill_bonus = 0.0
            ff_pen = 0.0
            hits = 0
            for u in shadow_units:
                if not u.alive or (u.uid == unit.uid and aspec.shape in ("line", "cone")):
                    continue
                if set(u.footprint_tiles()) & tiles:
                    if u.team != unit.team:
                        d = _expected_aoe_unit_dmg(unit, aspec, u, board)
                        total_edmg += d
                        hits += 1
                        if d >= u.hp * 0.75:
                            kill_bonus += 10.0 * kill_w
                        if u.uid == focus_uid:
                            coord_bonus += 65.0
                    else:
                        ff_pen += aspec.dmg * 2.5
            # Slot economy: slightly prefer multi-target bursts or breath weapons over burning a Lv3 slot on 1 foe
            slot_cost = 2.0 * aspec.spell_level if (aspec.uses > 0 and hits == 1) else 0.0
            hp_swing = total_edmg * aoe_w + kill_bonus - ff_pen - slot_cost
            if self.enable_voi and act.target_uid >= 0:
                voi_bonus = board.compute_voi_bonus(unit, act, act.target_uid, round_num)

        elif act.kind == "control":
            cspec = unit.spec.controls[act.ability_idx]
            tgt = shadow_by_id.get(act.target_uid)
            if tgt is None:
                return -10.0, 0.0, 0.0
            b = board.beliefs.get(tgt.uid)
            if cspec.effect == "dispel":
                # Zero-leak Dispel Magic valuation strictly from observed active buffs!
                obs_b = len(b.observed_buffs) if b is not None else len(tgt.active_buffs)
                obs_conc = b.observed_concealment if b is not None else tgt.buff_concealment()
                if obs_b <= 0 and obs_conc <= 0.0:
                    return -12.0, 0.0, 0.0
                # High value against buffed carries (Haste/Displacement/Barkskin/Mirror Image)
                strip_val = (14.0 * min(3, obs_b) + (14.0 if obs_conc >= 0.4 else 0.0)) * (1.25 if "greater" in cspec.name.lower() else 1.0)
                hp_swing = strip_val * ctrl_w
                coord_bonus += obs_threat_bonus.get(tgt.uid, 0.0) * 1.2
            else:
                # PF1e: Hold Person / Charm Person / Dominate Person only affect humanoid silhouettes!
                if "person" in cspec.name.lower() and tgt.spec.appearance.ctype_silhouette != "humanoid":
                    return -15.0, 0.0, 0.0
                if b is not None:
                    if (cspec.is_spell and b.spell_immune is True) or (cspec.is_mind_affecting and b.mind_immune is True):
                        return -8.0, 0.0, 0.0
                    b_mult, _ = board.expected_damage_multiplier(
                        tgt.uid, "force", frozenset(), is_spell=cspec.is_spell,
                        subject_to_sr=cspec.subject_to_sr, caster_cl=max(1, int(round(unit.spec.cr)))
                    )
                    p_fail = 1.0 - board.save_pass_prob(tgt.uid, cspec.save_type, cspec.dc)
                else:
                    b_mult = 1.0
                    p_fail = 0.55
                # Value = denied enemy DPR over duration * severity (paralyzed=1.0, blinded/frightened=0.75, staggered=0.55)
                sev = 1.0 if cspec.effect == "paralyzed" else (0.75 if cspec.effect in ("blinded", "frightened") else 0.55)
                denied_hp = _unit_dpr_proxy(tgt) * cspec.duration * sev * p_fail * b_mult
                hp_swing = denied_hp * ctrl_w
                coord_bonus += obs_threat_bonus.get(tgt.uid, 0.0)
            if act.target_uid == focus_uid:
                coord_bonus += 10.0

        elif act.kind == "heal":
            hspec = unit.spec.heals[act.ability_idx]
            is_pos_heal = not any(k in hspec.name.lower() for k in ("negative", "inflict", "harm", "unholy"))
            if hspec.is_aoe_allies:
                total_h = 0.0
                for a in allies:
                    if a.alive and unit_dist_3d(unit, a, ax=act.dest[0], ay=act.dest[1]) <= hspec.radius_sq:
                        if is_pos_heal and a.spec.ctype.strip().lower() == "undead":
                            continue
                        missing = max(0, a.spec.hp - a.hp)
                        eff = min(float(missing), hspec.heal_avg)
                        ko_save = 14.0 if (a.hp <= a.spec.hp * 0.35 and eff >= 8.0) else 0.0
                        total_h += eff * 1.15 + ko_save
                hp_swing = total_h * heal_w
            else:
                ally_t = next((a for a in allies if a.uid == act.target_uid), None)
                if ally_t is None or (is_pos_heal and ally_t.spec.ctype.strip().lower() == "undead"):
                    return -5.0, 0.0, 0.0
                missing = max(0, ally_t.spec.hp - ally_t.hp)
                eff = min(float(missing), hspec.heal_avg)
                # Prevented-KO bonus makes healing beat chip attacks whenever an ally is critically low!
                ko_save = 18.0 if ally_t.hp <= ally_t.spec.hp * 0.38 else (6.0 if ally_t.hp <= ally_t.spec.hp * 0.55 else 0.0)
                hp_swing = (eff * 1.10 + ko_save) * heal_w

        elif act.kind == "buff":
            bspec = unit.spec.buffs[act.ability_idx]
            # Unified HP-swing value = expected_rounds_remaining * (delta_team_DPR + delta_damage_prevented)
            if bspec.target_scope == "allies" and not is_personal_range_buff(bspec):
                affected = [a for a in allies if a.alive]
            else:
                affected = [unit]
            delta_dpr = 0.0
            delta_def = 0.0
            for a in affected:
                base_dpr = _unit_dpr_proxy(a)
                if bspec.extra_attack and (a.spec.melee_full or a.spec.ranged_full):
                    # Haste adds a full-BAB extra attack (~+28% martial DPR!)
                    delta_dpr += base_dpr * 0.28
                if bspec.atk_bonus > 0:
                    delta_dpr += base_dpr * (0.07 * bspec.atk_bonus)
                # Defensive value scales with whether enemy threats can hit this unit
                inc_threat = 15.0 if a.uid == unit.uid else 9.0
                if bspec.ac_bonus > 0:
                    delta_def += inc_threat * (0.05 * bspec.ac_bonus)
                if bspec.concealment > 0:
                    delta_def += inc_threat * bspec.concealment
                if bspec.mirror_images > 0:
                    # Exact PF1e Mirror Image absorption: average N/(N+1) on first few incoming strikes!
                    img_mit = bspec.mirror_images / (bspec.mirror_images + 1.0)
                    delta_def += inc_threat * img_mit * 0.72
            urgency = 1.00 if round_num <= 2 else 0.65
            hp_swing = (delta_dpr + delta_def) * min(exp_rounds_left, float(bspec.duration)) * urgency * buff_w

        elif act.kind == "summon":
            sspec = unit.spec.summons[act.ability_idx]
            n_cr = sspec.count + (1 if sspec.superior_summoning else 0)
            aug_mult = 1.38 if sspec.augment_summoning else 1.0
            # Expected summoned DPR + HP meatshield absorption + Rogue flank unlock!
            tier_dpr = (5.0 + 3.2 * sspec.spell_level) * aug_mult * n_cr
            meatshield_val = (10.0 + 5.5 * sspec.spell_level) * aug_mult * n_cr * 0.45
            has_sneak_ally = any(a.alive and a.spec.has_sneak for a in allies)
            flank_unlock = 11.0 if has_sneak_ally else 4.0
            urgency = 1.15 if round_num <= 2 else 0.55
            hp_swing = (tier_dpr * min(2.6, exp_rounds_left) * 0.65 + meatshield_val + flank_unlock) * urgency * buff_w
            coord_bonus = 3.5

        elif act.kind == "polymorph":
            pspec = unit.spec.polymorphs[act.ability_idx]
            d_str = pspec.str_bonus / 2.0
            nat_dpr = sum(a.dmg + d_str + 3.0 for a in pspec.natural_attacks) * 0.60 if pspec.natural_attacks else (_unit_dpr_proxy(unit) * 1.25)
            cur_dpr = _unit_dpr_proxy(unit)
            dpr_gain = max(4.0, nat_dpr - cur_dpr * 0.65)
            def_gain = pspec.nac_bonus * 1.8 + (8.0 if pspec.fly_sq > 0 else 0.0) + (7.5 if pspec.grant_pounce else 0.0)
            breath_gain = (pspec.breath_weapon.dmg * 0.55) if pspec.breath_weapon is not None else 0.0
            urgency = 1.25 if round_num <= 2 else 0.45
            hp_swing = (dpr_gain * min(2.8, exp_rounds_left) + def_gain + breath_gain) * urgency * buff_w
            coord_bonus = 2.5

        elif act.kind == "terrain":
            tspec = unit.spec.terrains[act.ability_idx]
            if tspec.blocks_move:
                hp_swing = 15.0 * (1.2 if round_num <= 2 else 0.6) * terr_w
            elif tspec.concealment > 0 and not tspec.difficult:
                # Obscuring Mist protects against ranged foes or helps defensive retreat/control
                ranged_e = sum(1 for e in shadow_enemies if e.spec.ranged_single is not None or e.spec.aoes)
                hp_swing = (9.0 + 7.5 * ranged_e) * (1.1 if round_num <= 2 else 0.5) * terr_w
            else:
                # Web / Grease difficult terrain: count enemies caught inside
                from engine.spatial import aoe_affected_tiles
                dummy = AoESpec(tspec.name, "burst", tspec.radius_sq, tspec.range_sq, 0.0, "force", tspec.dc)
                tiles = aoe_affected_tiles(bmap, (unit.x, unit.y), act.aoe_center, dummy)
                caught = [e for e in shadow_enemies if set(e.footprint_tiles()) & tiles]
                hp_swing = sum(_unit_dpr_proxy(e) * 0.65 for e in caught) * (1.15 if round_num <= 2 else 0.6) * terr_w

        elif act.kind == "stand_up":
            # Standing up clears -4 melee AC / -4 melee atk penalties and restores movement!
            base_rec = 12.0
            if act.target_uid >= 0 and unit.spec.melee_single is not None:
                tgt = shadow_by_id.get(act.target_uid)
                if tgt is not None:
                    u_stand = unit.copy()
                    u_stand.prone = False
                    flk = is_flanking_v2(u_stand, tgt, shadow_units, bmap)
                    base_rec += expected_attack_dmg_belief(u_stand, unit.spec.melee_single, tgt, board, bmap, shadow_units, flanking=flk) * dmg_w
            hp_swing = base_rec

        elif act.kind == "ready_interrupt":
            tgt = shadow_by_id.get(act.target_uid)
            if tgt is None or unit.spec.ranged_single is None:
                return -10.0, 0.0, 0.0
            edmg = expected_attack_dmg_belief(unit, unit.spec.ranged_single, tgt, board, bmap, shadow_units)
            # Expected disruption value if arrow hits and interrupts an enemy spell
            p_hit = _hit_prob(unit.spec.ranged_single.atk + unit.buff_atk_bonus(), board.expected_ac(tgt.uid) if tgt.uid in board.beliefs else float(tgt.spec.ac))
            hp_swing = edmg * dmg_w + p_hit * 9.5
            coord_bonus = 2.0

        elif act.kind == "delay":
            # Delay ONLY beats an immediate action when waiting for an unacted frontline ally upgrades
            # a weak/unflanked turn into a high-probability flanking strike this same round!
            melee_allies = [
                a for a in allies
                if a.alive and a.uid != unit.uid and a.spec.melee_single is not None
                and a.debuff_turns == 0 and not a.spec.heals and not a.spec.aoes
            ]
            ally_can_engage = any(
                unit_dist_2d(a, e) <= a.max_move_sq * 2 + max(1, a.spec.reach_sq)
                and unit_dist_2d(unit, e) <= unit.max_move_sq * 2 + max(1, unit.spec.reach_sq)
                for a in melee_allies
                for e in shadow_enemies
            )
            if ally_can_engage:
                # Expected net value of delaying = anticipated flanking hit minus small initiative tempo penalty
                sneak_exp = (unit.spec.sneak_dice * 3.5 * 0.75) if unit.spec.has_sneak else 4.5
                hp_swing = 7.5 + sneak_exp
                coord_bonus = 2.0
            else:
                hp_swing = -10.0

        elif act.kind == "retreat":
            hp_swing = 120.0 if self.override_mode == "retreat" else 22.0

        elif act.kind == "disengage":
            # Moving closer toward enemy or objective
            nearest_e = min(shadow_enemies, key=lambda e: unit_dist_3d(unit, e))
            d_before = unit_dist_3d(unit, nearest_e)
            d_after = unit_dist_3d(unit, nearest_e, ax=act.dest[0], ay=act.dest[1], az=act.dest_z)
            hp_swing = (d_before - d_after) * 2.5

        elif act.kind == "spring_attack":
            tgt = shadow_by_id.get(act.target_uid)
            if tgt is None or unit.spec.melee_single is None:
                return -10.0, 0.0, 0.0
            spos = act.aoe_center if act.aoe_center != (-1, -1) else (unit.x, unit.y)
            vs_m = _ai_vital_strike_mult(unit, "spring_attack")
            flk1 = is_flanking_v2(unit, tgt, shadow_units, bmap, ax=spos[0], ay=spos[1], az=0)
            edmg = expected_attack_dmg_belief(
                unit, unit.spec.melee_single, tgt, board, bmap, shadow_units,
                flanking=flk1, vital_strike_mult=vs_m,
            )
            if act.ability_idx > 0:
                t2 = shadow_by_id.get(act.ability_idx - 1)
                if t2 is not None and t2.uid != tgt.uid:
                    flk2 = is_flanking_v2(unit, t2, shadow_units, bmap, ax=spos[0], ay=spos[1], az=0)
                    edmg += expected_attack_dmg_belief(
                        unit, unit.spec.melee_single, t2, board, bmap, shadow_units,
                        flanking=flk2, vital_strike_mult=vs_m,
                    )
            kill_prob = min(1.0, edmg / max(1.0, float(tgt.hp)))
            hp_swing = edmg * dmg_w + (12.0 * kill_prob * kill_w if edmg >= tgt.hp * 0.7 else 0.0)
            coord_bonus += obs_threat_bonus.get(tgt.uid, 0.0) + 3.5

        elif act.kind == "maneuver":
            m_name = MANEUVER_ACTION_ORDER[act.ability_idx] if 0 <= act.ability_idx < len(MANEUVER_ACTION_ORDER) else "trip"
            if m_name == "escape_grapple":
                is_caster_or_ranged = bool(unit.spec.aoes or unit.spec.controls or unit.spec.heals or unit.spec.ranged_single)
                low_hp = unit.hp < unit.spec.hp * 0.65
                hp_swing = (26.0 if (is_caster_or_ranged or low_hp) else 14.0) + 0.35 * _unit_dpr_proxy(unit)
            else:
                tgt = shadow_by_id.get(act.target_uid)
                if tgt is None:
                    return -10.0, 0.0, 0.0
                my_cmb = (unit.spec.melee_single.atk if unit.spec.melee_single else int(round(unit.spec.cr))) + unit.buff_atk_bonus() + 2
                est_cmd = float(tgt.spec.cmd)
                p_ok = _hit_prob(my_cmb, est_cmd)
                t_dpr = _unit_dpr_proxy(tgt)
                b_t = board.beliefs.get(tgt.uid)
                is_caster_t = bool(b_t.inferred_caster) if b_t is not None else bool(tgt.spec.aoes or tgt.spec.controls)
                if m_name == "grapple":
                    val = (t_dpr * (1.35 if is_caster_t else 0.85) + unit.spec.constrict_dmg * 1.1)
                elif m_name == "trip":
                    # Prone denies full-attack, gives allies +4 melee attack, and provokes AoO on stand!
                    melee_allies_n = sum(1 for a in allies if a.alive and a.spec.melee_single is not None)
                    val = t_dpr * 0.75 + 6.0 * min(3, melee_allies_n)
                elif m_name == "disarm":
                    val = t_dpr * 1.10
                elif m_name == "dirty_trick":
                    val = t_dpr * 0.95 + 6.0
                elif m_name == "hamstring":
                    val = t_dpr * 0.70 + 5.0
                else:  # bull_rush
                    val = t_dpr * 0.55 + 4.0
                maneuver_w = max(0.85, ctrl_w, 0.85 * dmg_w)
                hp_swing = p_ok * val * maneuver_w
                coord_bonus += obs_threat_bonus.get(tgt.uid, 0.0)

        elif act.kind == "consumable":
            if 0 <= act.ability_idx < len(unit.combat_consumables):
                citem = unit.combat_consumables[act.ability_idx]
                ckind = str(citem.get("kind", "heal")).lower()
                if ckind == "heal":
                    missing = max(0, unit.spec.hp - unit.hp)
                    eff = min(float(missing), float(citem.get("heal_avg", 10.0)))
                    ko_save = 20.0 if unit.hp <= unit.spec.hp * 0.35 else (7.0 if unit.hp <= unit.spec.hp * 0.55 else 0.0)
                    hp_swing = (eff * 1.10 + ko_save) * heal_w
                elif ckind == "buff":
                    base_dpr = _unit_dpr_proxy(unit)
                    d_dpr = (base_dpr * 0.28 if citem.get("extra_attack") else 0.0) + base_dpr * 0.07 * int(citem.get("atk_bonus", 0))
                    d_def = 15.0 * (0.05 * int(citem.get("ac_bonus", 0)) + float(citem.get("concealment", 0.0)))
                    hp_swing = (d_dpr + d_def) * min(exp_rounds_left, float(citem.get("duration", 6))) * buff_w
                else:  # restore
                    hp_swing = 18.0 * heal_w

        elif act.kind == "defend":
            hp_swing = 2.0

        # Objective tile bonus (Upgrade 4)
        if bmap.objectives:
            for tile in unit.footprint_tiles(act.dest[0], act.dest[1]):
                if tile in bmap.objectives:
                    coord_bonus += bmap.objectives[tile]

        # Aloft bonus for flying creatures (dials[7])
        if act.dest_z > 0 and unit.spec.fly_sq > 0:
            coord_bonus += max(0.0, dials[7] * 1.8)

        # Scale VoI bonus by native v2.1 dial
        voi_bonus *= voi_w
        return hp_swing, coord_bonus, voi_bonus

    def _combined_threat_cost(
        self,
        unit: UnitV2,
        act: ActionV2,
        shadow_enemies: List[UnitV2],
        shadow_units: List[UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
        dials: np.ndarray,
    ) -> float:
        """
        Upgrade 3: Combined-Threat Counter-Response.
        1. Path & Cast AoO cost (scaled by `aoo_avoid` dial).
        2. Exact 2-ply counter-attack from the DEADLIEST reachable enemy responder.
        3. Plus `O(n_enemies)` focus-fire threat sum from ALL OTHER reachable enemies
           (discounted by 0.55 so an exposed charge into 4 bruisers is accurately penalized!).
        """
        aoo_w = max(0.2, dials[8] / 2.2)
        surv_w = max(0.25, 0.65 + 0.35 * dials[9])

        # Effective AC at destination
        ac_pen = 2 if act.kind == "charge" else 0
        ac_bon = 4 if act.kind == "defend" else 0
        if act.kind == "buff":
            ac_bon += unit.spec.buffs[act.ability_idx].ac_bonus
        my_ac = unit.spec.ac + unit.buff_ac_bonus() - ac_pen + ac_bon
        my_tac = unit.spec.touch_ac + unit.buff_touch_bonus() - ac_pen + ac_bon

        # 1. Path & cast AoO cost (discounted by Acrobatics Tumble probability on movement!)
        tumble_fail_prob = 1.0
        if act.move_cost > 0 and act.kind in ("move_melee", "charge", "disengage", "retreat") and unit.spec.acrobatics_mod >= 4:
            # PF1e Tumble DC = enemy CMD (~19 baseline); high-Acrobatics rogues slip past reach!
            p_tumble = float(np.clip((21.0 - (19.0 - unit.spec.acrobatics_mod)) / 20.0, 0.05, 0.90))
            tumble_fail_prob = 1.0 - p_tumble
        aoo_dmg_est = act.path_aoos * 10.5 * aoo_w * tumble_fail_prob

        # Mindless / reckless low-INT creatures barely simulate enemy counter-responses
        if unit.spec.int_tier <= 1:
            return aoo_dmg_est

        # Compute counter-attack threat from every alive shadow enemy (skipping target if likely killed!)
        responder_threats: List[float] = []
        for e in shadow_enemies:
            if not e.alive or e.debuff_turns > 0:
                continue
            d3 = unit_dist_3d(unit, e, ax=act.dest[0], ay=act.dest[1], az=act.dest_z)
            e_reach = max(1, e.spec.reach_sq)
            e_move = e.max_move_sq
            threat = 0.0

            # Can enemy full-attack us from current position?
            if d3 <= e_reach and e.spec.melee_full:
                for a in e.spec.melee_full:
                    p = _hit_prob(a.atk, my_tac if a.is_touch else my_ac)
                    threat += p * a.dmg
            # Can enemy move and single-attack us?
            elif d3 <= e_move + e_reach and e.spec.melee_single is not None:
                if act.dest_z == 0 or e.spec.fly_sq > 0:
                    a = e.spec.melee_single
                    p = _hit_prob(a.atk, my_tac if a.is_touch else my_ac)
                    threat += p * a.dmg * 0.90
            # Can enemy shoot or blast us at range?
            if e.spec.ranged_single is not None and d3 <= max(8, e.spec.ranged_range_sq):
                a = e.spec.ranged_single
                p = _hit_prob(a.atk, my_tac if a.is_touch else my_ac)
                threat = max(threat, p * a.dmg * 0.85)
            if e.spec.aoes and d3 <= 12:
                threat = max(threat, e.spec.aoes[0].dmg * 0.65)

            # Discount threat from our own target if our action is likely to kill or disable them
            if e.uid == act.target_uid and act.kind in ("full_melee", "move_melee", "charge", "ranged"):
                threat *= 0.65

            if threat > 0.0:
                responder_threats.append(threat)

        if not responder_threats:
            return aoo_dmg_est

        responder_threats.sort(reverse=True)
        # Single-responder 2-ply = max threat only; Combined-Threat = max + 0.55 * sum(others)
        if self.combined_threat:
            incoming = responder_threats[0] + 0.55 * sum(responder_threats[1:])
        else:
            incoming = responder_threats[0]

        # Lethal risk amplification: exposing yourself to lethal focus fire is heavily penalized!
        lethal_mult = 1.65 if incoming >= unit.hp * 0.85 else (1.25 if incoming >= unit.hp * 0.55 else 1.0)
        return aoo_dmg_est + incoming * 0.62 * surv_w * lethal_mult

    # ------------------------------------------------------------------
    # Public Decision Entry Point (Returns ActionV2 + Full DecisionReceipt)
    # ------------------------------------------------------------------

    def choose_action(
        self,
        unit: UnitV2,
        units: List[UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
        threat_grid: IncrementalThreatGrid,
        round_num: int,
        can_delay: bool = True,
        pending_ally_uids: Optional[Set[int]] = None,
    ) -> Tuple[ActionV2, DecisionReceipt]:
        t0 = time.perf_counter()

        # Build STRICT ZERO-LEAK shadow state for all enemies!
        allies = [u for u in units if u.alive and u.team == unit.team]
        live_enemies = [u for u in units if u.alive and u.team != unit.team]
        shadow_enemies = [board.build_belief_shadow_unit(e) for e in live_enemies]
        shadow_units = [u.copy() for u in allies] + shadow_enemies
        shadow_by_id = {u.uid: u for u in shadow_units}

        dials = self._dials_for(unit)
        doctrine, role = self._doctrine_and_role(unit, allies)

        if not shadow_enemies:
            act = ActionV2("defend", (unit.x, unit.y), unit.z)
            ms = (time.perf_counter() - t0) * 1000.0
            receipt = DecisionReceipt(
                round_num=round_num, actor_uid=unit.uid, actor_name=unit.spec.name, team=unit.team,
                override_mode=self.override_mode, doctrine=doctrine, role=role,
                chosen_action="Total Defense (no enemies)", latency_ms=round(ms, 3),
                belief_summary=board.summary_dict(), recent_tms_events=board.recent_tms_events(4),
            )
            return act, receipt

        # Gated Squad-HTN target assignments (only when >=2 tactical allies)
        htn_assign = self._htn_primary_targets(unit, allies, shadow_enemies, board, bmap)
        my_htn_target = htn_assign.get(unit.uid, -1)

        cands = self._generate_candidates(
            unit, allies, shadow_enemies, shadow_units, bmap, threat_grid, board, can_delay, pending_ally_uids
        )

        scored: List[Tuple[float, ActionV2, CandidateSummary]] = []
        for act in cands:
            hp_swing, coord_b, voi_b = self._immediate_hp_swing(
                unit, act, allies, shadow_enemies, shadow_units, shadow_by_id, bmap, board, dials, round_num
            )
            # Bounded Squad-HTN coordination delta (never swamps 2-ply counter-attack math!)
            if my_htn_target >= 0 and act.target_uid == my_htn_target and act.kind in ("full_melee", "move_melee", "charge", "ranged", "control"):
                coord_b += 2.6

            threat_cost = self._combined_threat_cost(unit, act, shadow_enemies, shadow_units, bmap, board, dials)
            total_sc = hp_swing + coord_b + voi_b - threat_cost
            summary = CandidateSummary(
                action_desc=_describe_action(unit, act, shadow_by_id),
                total_score=round(total_sc, 2),
                hp_swing=round(hp_swing, 2),
                threat_cost=round(threat_cost, 2),
                coord_bonus=round(coord_b, 2),
                voi_bonus=round(voi_b, 2),
            )
            scored.append((total_sc, act, summary))

        scored.sort(key=lambda x: x[0], reverse=True)
        best_score, best_act, best_sum = scored[0]
        ms = (time.perf_counter() - t0) * 1000.0

        receipt = DecisionReceipt(
            round_num=round_num,
            actor_uid=unit.uid,
            actor_name=unit.spec.name,
            team=unit.team,
            override_mode=self.override_mode,
            doctrine=doctrine,
            role=role,
            chosen_action=best_sum.action_desc,
            latency_ms=round(ms, 3),
            top_candidates=[s for _, _, s in scored[:3]],
            belief_summary=board.summary_dict(),
            recent_tms_events=board.recent_tms_events(4),
        )
        return best_act, receipt
