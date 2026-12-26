#!/usr/bin/env python3
"""
Epoch-Tagged Propagator/TMS Belief Board & Value-of-Information Engine for PF1e Tactical Engine v2.

CRITICAL DESIGN INVARIANT — ZERO INFORMATION LEAK:
  - Under "blind" mode (or before Knowledge checks unlock specific facts), the AI NEVER reads hidden
    fields of target.spec (ac, touch_ac, hp, fort, ref, will, melee_full, ranged_full, aoes, controls,
    heals, buffs, dr_amount, dr_bypass, energy_resist, energy_immune, sr, spell_immune,
    precision_immune, mind_immune, regen_amount, regen_suppress, reach_sq, fly_sq, cr, etc.).
  - Every Round-1 prior derives STRICTLY from VisibleAppearance plus live CombatEvents.
  - Only _unlock_knowledge_facts (skipped in "blind" mode) and _unlock_all_exact ("omniscient" mode)
    may copy hidden target stats into UnitBeliefV2.
  - build_belief_shadow_unit(live_target) NEVER reads any hidden field from live_target.spec.
"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

import numpy as np

if __package__ in (None, ""):
    _REPO_ROOT = str(Path(__file__).resolve().parent.parent)
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)

from engine.types import (
    ENERGY_TYPES,
    MONSTER_RARITY_BASE_DC,
    PHYSICAL_TYPES,
    SIZE_FOOTPRINT,
    TYPE_KNOWLEDGE_SKILL,
    ActionV2,
    ActiveBuff,
    AoESpec,
    AttackSpec,
    BuffSpec,
    CombatEvent,
    ControlSpec,
    CreatureV2,
    HealSpec,
    TerrainSpec,
    UnitV2,
    VisibleAppearance,
)

# ============================================================================
# 1. Epoch-Tagged Propagator / TMS Interval Cell
# ============================================================================

@dataclass
class EpochIntervalCell:
    """Epoch-tagged Propagator/TMS interval cell [lo, hi] for AC, Touch AC, and SR."""
    name: str
    lo: int
    hi: int
    prior_lo: int
    prior_hi: int
    prior_source: str
    epoch: int = 0
    known_exact: Optional[int] = None
    hard_lo: Optional[int] = None
    hard_hi: Optional[int] = None
    retraction_count: int = 0
    epoch_transitions: int = 0

    def __post_init__(self) -> None:
        if self.lo > self.hi:
            self.lo, self.hi = self.hi, self.lo

    def _floor_val(self) -> int:
        return 0 if self.name.lower() == "sr" else 5

    def point_estimate(self) -> float:
        if self.known_exact is not None:
            return float(self.known_exact)
        return 0.5 * (self.lo + self.hi)

    def uncertainty_width(self) -> int:
        if self.known_exact is not None:
            return 0
        return max(0, self.hi - self.lo)

    def set_exact(self, val: int, source: str = "knowledge") -> None:
        ival = int(val)
        self.known_exact = ival
        self.lo = ival
        self.hi = ival
        self.hard_lo = ival
        self.hard_hi = ival
        if source:
            self.prior_source = source

    def start_new_epoch(self, reason: str, delta_hint: int = 0) -> str:
        prev_epoch = self.epoch
        self.epoch += 1
        self.epoch_transitions += 1
        self.known_exact = None
        self.hard_lo = None
        self.hard_hi = None

        floor_val = self._floor_val()
        if delta_hint > 0:
            new_lo = max(self.lo, self.lo + delta_hint - 1)
            new_hi = min(45, self.hi + delta_hint + 2)
            if new_lo > new_hi:
                new_lo = new_hi
            self.lo = new_lo
            self.hi = new_hi
        elif delta_hint < 0:
            new_lo = max(floor_val, self.lo + delta_hint - 2)
            new_hi = max(new_lo, self.hi)
            self.lo = new_lo
            self.hi = new_hi
        else:
            new_lo = max(floor_val, self.lo - 2)
            new_hi = max(new_lo, min(45, self.hi + 6))
            self.lo = new_lo
            self.hi = new_hi

        return f"{self.name}: Epoch {prev_epoch}->{self.epoch} ({reason}) -> [{self.lo}, {self.hi}]"

    def observe_roll(
        self,
        roll_total: int,
        hit: bool,
        is_nat1: bool = False,
        is_nat20: bool = False,
    ) -> Optional[str]:
        if is_nat1 or is_nat20:
            return None

        floor_val = self._floor_val()

        if hit:
            # Hit implies target defense <= roll_total
            if self.hard_lo is not None and roll_total < self.hard_lo:
                msg = self.start_new_epoch(
                    "hard_hit_below_prev_miss",
                    delta_hint=roll_total - self.hard_lo,
                )
                self.hard_hi = roll_total
                self.hi = min(self.hi, roll_total)
                self.lo = min(self.lo, roll_total)
                return f"{msg} [hit {roll_total}]"

            self.hard_hi = roll_total if self.hard_hi is None else min(self.hard_hi, roll_total)

            if roll_total < self.lo:
                old_lo, old_hi = self.lo, self.hi
                self.retraction_count += 1
                self.lo = min(roll_total, max(floor_val, roll_total - 3))
                self.hi = roll_total
                self.known_exact = None
                return (
                    f"{self.name}: Soft prior retracted (hit {roll_total} < {old_lo}) "
                    f"[{old_lo}, {old_hi}] -> [{self.lo}, {self.hi}]"
                )

            self.hi = min(self.hi, roll_total)
            if self.lo == self.hi:
                self.known_exact = self.lo
            return None

        # Miss implies target defense >= roll_total + 1
        lb = roll_total + 1
        if self.hard_hi is not None and lb > self.hard_hi:
            msg = self.start_new_epoch(
                "hard_miss_above_prev_hit",
                delta_hint=lb - self.hard_hi,
            )
            self.hard_lo = lb
            self.lo = max(self.lo, lb)
            self.hi = max(self.lo, min(45, max(self.hi, lb + 4)))
            return f"{msg} [miss {roll_total}]"

        self.hard_lo = lb if self.hard_lo is None else max(self.hard_lo, lb)

        if lb > self.hi:
            old_lo, old_hi = self.lo, self.hi
            self.retraction_count += 1
            self.lo = lb
            self.hi = max(lb, min(45, lb + 4))
            self.known_exact = None
            return (
                f"{self.name}: Soft prior retracted (miss {roll_total} -> >= {lb} > {old_hi}) "
                f"[{old_lo}, {old_hi}] -> [{self.lo}, {self.hi}]"
            )

        self.lo = max(self.lo, lb)
        if self.lo == self.hi:
            self.known_exact = self.lo
        return None

    def copy(self) -> "EpochIntervalCell":
        return EpochIntervalCell(
            name=self.name,
            lo=self.lo,
            hi=self.hi,
            prior_lo=self.prior_lo,
            prior_hi=self.prior_hi,
            prior_source=self.prior_source,
            epoch=self.epoch,
            known_exact=self.known_exact,
            hard_lo=self.hard_lo,
            hard_hi=self.hard_hi,
            retraction_count=self.retraction_count,
            epoch_transitions=self.epoch_transitions,
        )


# ============================================================================
# 2. Discrete Bayesian Save Posterior Cell
# ============================================================================

class SavePosteriorCell:
    """Discrete Bayesian belief over PF1e save bonus in [-2, ..., +16] (19 points)."""

    vals: np.ndarray = np.arange(-2, 17, dtype=float)

    def __init__(self, prior_mean: float, prior_std: float = 3.0) -> None:
        self.prior_mean = float(prior_mean)
        self.prior_std = max(0.5, float(prior_std))
        logits = -0.5 * ((self.vals - self.prior_mean) / self.prior_std) ** 2
        probs = np.exp(logits - np.max(logits))
        self.probs: np.ndarray = probs / float(np.sum(probs))

    def set_exact(self, val: int) -> None:
        clipped = int(np.clip(int(val), -2, 16))
        p = np.zeros_like(self.vals, dtype=float)
        p[clipped + 2] = 1.0
        self.probs = p

    def widen_on_epoch(self, shift: float = 0.0) -> None:
        sigma = 1.5 if abs(shift) > 1e-6 else 1.8
        diff = self.vals[:, None] - (self.vals[None, :] + float(shift))
        kernel = np.exp(-0.5 * (diff / sigma) ** 2)
        kernel /= np.sum(kernel, axis=0, keepdims=True)
        shifted = kernel @ self.probs
        uniform = np.full_like(self.vals, 1.0 / len(self.vals))
        p = 0.85 * shifted + 0.15 * uniform
        self.probs = p / float(np.sum(p))

    def observe_save(
        self,
        dc: int,
        passed: bool,
        is_nat1: bool = False,
        is_nat20: bool = False,
    ) -> None:
        # In PF1e, natural 1 auto-fails and natural 20 auto-passes regardless of save bonus.
        if is_nat1 or is_nat20:
            return
        p_pass = np.clip((21.0 - (float(dc) - self.vals)) / 20.0, 0.05, 0.95)
        likelihood = p_pass if passed else (1.0 - p_pass)
        post = self.probs * likelihood
        total = float(np.sum(post))
        if total > 1e-12:
            self.probs = post / total
        else:
            self.probs = likelihood / float(np.sum(likelihood))

    def mean(self) -> float:
        return float(np.dot(self.vals, self.probs))

    def std(self) -> float:
        m = self.mean()
        var = float(np.dot((self.vals - m) ** 2, self.probs))
        return float(np.sqrt(max(0.0, var)))

    def pass_prob(self, dc: int) -> float:
        p_pass = np.clip((21.0 - (float(dc) - self.vals)) / 20.0, 0.05, 0.95)
        return float(np.dot(p_pass, self.probs))

    def copy(self) -> "SavePosteriorCell":
        c = SavePosteriorCell.__new__(SavePosteriorCell)
        c.prior_mean = self.prior_mean
        c.prior_std = self.prior_std
        c.probs = self.probs.copy()
        return c


# ============================================================================
# 3. Equipment & Visual Priors (STRICTLY from VisibleAppearance)
# ============================================================================

_SR_SUSPECT_SILHOUETTES: FrozenSet[str] = frozenset({"outsider", "dragon", "aberration", "fey"})

_SIZE_REACH: Dict[str, int] = {
    "Fine": 1,
    "Diminutive": 1,
    "Tiny": 1,
    "Small": 1,
    "Medium": 1,
    "Large": 2,
    "Huge": 3,
    "Gargantuan": 4,
    "Colossal": 4,
}

_SIZE_HP_MULT: Dict[str, float] = {
    "Fine": 0.55,
    "Diminutive": 0.60,
    "Tiny": 0.65,
    "Small": 0.85,
    "Medium": 1.00,
    "Large": 1.45,
    "Huge": 2.00,
    "Gargantuan": 2.60,
    "Colossal": 3.00,
}

_SIZE_TOUCH_SHIFT: Dict[str, int] = {
    "Fine": 2,
    "Diminutive": 2,
    "Tiny": 2,
    "Small": 1,
    "Medium": 0,
    "Large": -1,
    "Huge": -2,
    "Gargantuan": -3,
    "Colossal": -3,
}


def visual_priors_from_appearance(app: VisibleAppearance) -> Dict[str, Any]:
    """
    Synthesize Round-1 combat priors STRICTLY from VisibleAppearance.
    Never reads any hidden CreatureV2 attribute.
    """
    armor = app.armor_class_visual.lower().strip()
    weapon = app.weapon_visual.lower().strip()
    sil = app.ctype_silhouette.lower().strip()
    size = app.size

    # 1. Armor visual baseline
    if armor == "heavy_armor":
        ac_lo, ac_hi = 17, 23
        touch_lo, touch_hi = 9, 13
        fort_m, ref_m, will_m = 7.0, 2.0, 4.0
        hp_base = 55.0
        inferred_caster = False
    elif armor == "light_armor":
        ac_lo, ac_hi = 14, 19
        touch_lo, touch_hi = 12, 16
        fort_m, ref_m, will_m = 4.5, 6.5, 3.5
        hp_base = 42.0
        inferred_caster = False
    elif armor == "robes":
        ac_lo, ac_hi = 11, 15
        touch_lo, touch_hi = 11, 15
        fort_m, ref_m, will_m = 3.0, 4.0, 7.0
        hp_base = 34.0
        inferred_caster = True
    elif armor == "natural_scales":
        ac_lo, ac_hi = 16, 22
        touch_lo, touch_hi = 9, 13
        fort_m, ref_m, will_m = 7.0, 4.5, 5.0
        hp_base = 60.0
        inferred_caster = False
    elif armor == "amorphous":
        ac_lo, ac_hi = 7, 13
        touch_lo, touch_hi = 7, 12
        fort_m, ref_m, will_m = 5.0, 1.0, 1.5
        hp_base = 52.0
        inferred_caster = False
    elif armor == "incorporeal":
        ac_lo, ac_hi = 13, 18
        touch_lo, touch_hi = 13, 18
        fort_m, ref_m, will_m = 3.0, 6.0, 6.5
        hp_base = 40.0
        inferred_caster = False
    else:  # "none" or unrecognized
        ac_lo, ac_hi = 12, 17
        touch_lo, touch_hi = 11, 15
        fort_m, ref_m, will_m = 5.0, 4.5, 4.0
        hp_base = 45.0
        inferred_caster = False

    # 2. Silhouette save & SR suspicion priors
    sr_suspected = sil in _SR_SUSPECT_SILHOUETTES
    sr_lo, sr_hi = (0, 18) if sr_suspected else (0, 0)

    if sil == "dragon":
        fort_m = max(fort_m, 7.5)
        ref_m = max(ref_m, 6.0)
        will_m = max(will_m, 7.0)
        hp_base = max(hp_base, 72.0)
    elif sil == "outsider":
        fort_m = max(fort_m, 6.5)
        ref_m = max(ref_m, 6.0)
        will_m = max(will_m, 6.5)
    elif sil == "ooze":
        fort_m = max(fort_m, 5.5)
        ref_m = min(ref_m, 1.0)
        will_m = min(will_m, 1.5)
    elif sil == "undead":
        fort_m = min(fort_m, 3.5)
        will_m = max(will_m, 6.5)
    elif sil == "construct":
        fort_m = min(fort_m, 3.0)
        ref_m = min(ref_m, 2.5)
        will_m = min(will_m, 2.5)
        hp_base += 10.0
    elif sil == "aberration":
        will_m = max(will_m, 6.5)
    elif sil == "fey":
        fort_m = min(fort_m, 3.0)
        ref_m = max(ref_m, 7.0)
        will_m = max(will_m, 6.5)
        hp_base = min(hp_base, 38.0)
    elif sil in ("beast", "animal", "magical beast"):
        fort_m = max(fort_m, 6.5)
        ref_m = max(ref_m, 5.5)
        will_m = min(will_m, 3.0)

    # 3. Size adjustments (reach, HP scale, touch AC shift)
    reach_sq = _SIZE_REACH.get(size, 1)
    hp_est = round(hp_base * _SIZE_HP_MULT.get(size, 1.0), 1)
    t_shift = _SIZE_TOUCH_SHIFT.get(size, 0)
    touch_lo = max(5, touch_lo + t_shift)
    touch_hi = max(touch_lo, touch_hi + t_shift)

    # 4. Weapon visual offensive priors
    melee_attacks = 1
    melee_atk = 6
    melee_dmg = 7.0
    melee_dmg_type = "bludgeoning"
    ranged_atk: Optional[int] = None
    ranged_dmg: Optional[float] = None
    ranged_range_sq = 0
    ranged_dmg_type = "piercing"
    ranged_is_spell = False

    if weapon == "two_handed_melee":
        melee_attacks = 1
        melee_atk = 10
        melee_dmg = 15.0
        melee_dmg_type = "slashing"
    elif weapon == "shield_melee":
        melee_attacks = 1
        melee_atk = 9
        melee_dmg = 11.0
        melee_dmg_type = "slashing"
        ac_lo = min(45, ac_lo + 2)
        ac_hi = min(45, ac_hi + 2)
    elif weapon == "dual_light":
        melee_attacks = 2
        melee_atk = 8
        melee_dmg = 7.5
        melee_dmg_type = "piercing"
    elif weapon == "bow_ranged":
        melee_attacks = 1
        melee_atk = 6
        melee_dmg = 6.0
        melee_dmg_type = "piercing"
        ranged_atk = 9
        ranged_dmg = 10.0
        ranged_range_sq = 10
        ranged_dmg_type = "piercing"
    elif weapon == "staff_focus":
        inferred_caster = True
        melee_attacks = 1
        melee_atk = 4
        melee_dmg = 5.0
        melee_dmg_type = "bludgeoning"
        ranged_atk = 7
        ranged_dmg = 14.0
        ranged_range_sq = 10
        ranged_dmg_type = "force"
        ranged_is_spell = True
    elif weapon == "natural_claws":
        melee_dmg_type = "slashing"
        if size == "Large":
            melee_attacks = 2
            melee_atk = 10
            melee_dmg = 11.0
        elif size in ("Huge", "Gargantuan", "Colossal"):
            melee_attacks = 2
            melee_atk = 13
            melee_dmg = 16.0
        elif size in ("Small", "Tiny", "Diminutive", "Fine"):
            melee_attacks = 1
            melee_atk = 6
            melee_dmg = 5.0
        else:
            melee_attacks = 2
            melee_atk = 7
            melee_dmg = 8.0
    elif weapon == "tentacles":
        melee_attacks = 2
        melee_atk = 8
        melee_dmg = 9.0
        melee_dmg_type = "bludgeoning"
        reach_sq = max(reach_sq, 2)
    else:  # "none" or unrecognized
        melee_attacks = 1
        melee_atk = 6
        melee_dmg = 7.0
        melee_dmg_type = "bludgeoning"

    # 5. Movement priors strictly from VisibleAppearance
    est_fly_sq = 10 if app.has_visible_wings else 0
    if armor in ("amorphous", "heavy_armor") or size in ("Small", "Tiny", "Diminutive", "Fine"):
        est_land_sq = 4
    elif size in ("Large", "Huge", "Gargantuan", "Colossal") and weapon == "natural_claws":
        est_land_sq = 8
    else:
        est_land_sq = 6

    return {
        "ac_lo": ac_lo,
        "ac_hi": ac_hi,
        "touch_lo": touch_lo,
        "touch_hi": touch_hi,
        "sr_lo": sr_lo,
        "sr_hi": sr_hi,
        "sr_suspected": sr_suspected,
        "fort_mean": fort_m,
        "ref_mean": ref_m,
        "will_mean": will_m,
        "hp_est": hp_est,
        "reach_sq": reach_sq,
        "est_fly_sq": est_fly_sq,
        "est_land_sq": est_land_sq,
        "inferred_caster": inferred_caster,
        "melee_attacks": melee_attacks,
        "melee_atk": melee_atk,
        "melee_dmg": melee_dmg,
        "melee_dmg_type": melee_dmg_type,
        "ranged_atk": ranged_atk,
        "ranged_dmg": ranged_dmg,
        "ranged_range_sq": ranged_range_sq,
        "ranged_dmg_type": ranged_dmg_type,
        "ranged_is_spell": ranged_is_spell,
        "prior_source": f"visual:{armor}+{weapon}+{sil}",
    }


# ============================================================================
# 4. Per-Target Belief State
# ============================================================================

@dataclass
class UnitBeliefV2:
    """Complete belief state for a single enemy target uid."""
    uid: int
    team: int
    name: str
    appearance: VisibleAppearance
    ac: EpochIntervalCell
    touch_ac: EpochIntervalCell
    sr: EpochIntervalCell
    fort: SavePosteriorCell
    ref: SavePosteriorCell
    will: SavePosteriorCell
    hp_est: float
    hp_exact: Optional[int] = None
    dmg_taken: int = 0
    sr_suspected: bool = False
    sr_observed: bool = False
    energy_immune: Dict[str, Optional[bool]] = field(
        default_factory=lambda: {et: None for et in ENERGY_TYPES}
    )
    energy_resist: Dict[str, int] = field(
        default_factory=lambda: {et: 0 for et in ENERGY_TYPES}
    )
    dr_est: int = 0
    dr_known: bool = False
    known_dr_bypass: Set[str] = field(default_factory=set)
    failed_dr_materials: Set[str] = field(default_factory=set)
    spell_immune: Optional[bool] = None
    precision_immune: Optional[bool] = None
    mind_immune: Optional[bool] = None
    regen_active: bool = False
    regen_amount_est: int = 0
    known_regen_suppress: Set[str] = field(default_factory=set)
    tested_regen_types: Set[str] = field(default_factory=set)
    inferred_caster: bool = False
    inferred_divine: bool = False
    observed_fly: bool = False
    observed_reach_sq: int = 1
    observed_melee_atk: Optional[int] = None
    observed_melee_dpr: Optional[float] = None
    observed_ranged_atk: Optional[int] = None
    observed_ranged_dpr: Optional[float] = None
    observed_aoe_dmg: Optional[float] = None
    observed_aoe_type: Optional[str] = None
    knowledge_facts_unlocked: int = 0

    # Visual / unlocked auxiliary fields used by build_belief_shadow_unit (zero leak)
    prior_melee_attacks: int = 1
    prior_melee_atk: int = 6
    prior_melee_dmg: float = 7.0
    prior_melee_dmg_type: str = "bludgeoning"
    prior_ranged_atk: Optional[int] = None
    prior_ranged_dmg: Optional[float] = None
    prior_ranged_range_sq: int = 0
    prior_ranged_dmg_type: str = "piercing"
    prior_ranged_is_spell: bool = False
    prior_fly_sq: int = 0
    prior_land_sq: int = 6
    observed_aoe_dc: Optional[int] = None
    observed_aoe_shape: str = "burst"
    observed_aoe_radius_sq: int = 2
    observed_aoe_range_sq: int = 10
    known_aoes: Tuple[AoESpec, ...] = ()
    observed_concealment: float = 0.0
    last_dmg_round: int = -1
    recent_dmg_types_this_round: Set[str] = field(default_factory=set)
    # Position-uncertainty beliefs for Stealth / Invisibility (zero-leak!)
    last_known_pos: Optional[Tuple[int, int]] = None
    last_known_z: int = 0
    pos_uncertainty_radius: int = 0
    believed_hidden: bool = False
    # Strictly zero-leak observed combat threat & active buffs (populated ONLY from CombatEvents)
    observed_damage_dealt: float = 0.0
    observed_buffs: Set[str] = field(default_factory=set)
    observed_kills: int = 0
    # Populated ONLY in "omniscient" mode by _unlock_all_exact
    known_spec_override: Optional[CreatureV2] = None

    def expected_rem_hp(self) -> float:
        base = float(self.hp_exact) if self.hp_exact is not None else self.hp_est
        return max(1.0, base - self.dmg_taken)

    def copy(self) -> "UnitBeliefV2":
        return UnitBeliefV2(
            uid=self.uid,
            team=self.team,
            name=self.name,
            appearance=self.appearance,
            ac=self.ac.copy(),
            touch_ac=self.touch_ac.copy(),
            sr=self.sr.copy(),
            fort=self.fort.copy(),
            ref=self.ref.copy(),
            will=self.will.copy(),
            hp_est=self.hp_est,
            hp_exact=self.hp_exact,
            dmg_taken=self.dmg_taken,
            sr_suspected=self.sr_suspected,
            sr_observed=self.sr_observed,
            energy_immune=dict(self.energy_immune),
            energy_resist=dict(self.energy_resist),
            dr_est=self.dr_est,
            dr_known=self.dr_known,
            known_dr_bypass=set(self.known_dr_bypass),
            failed_dr_materials=set(self.failed_dr_materials),
            spell_immune=self.spell_immune,
            precision_immune=self.precision_immune,
            mind_immune=self.mind_immune,
            regen_active=self.regen_active,
            regen_amount_est=self.regen_amount_est,
            known_regen_suppress=set(self.known_regen_suppress),
            tested_regen_types=set(self.tested_regen_types),
            inferred_caster=self.inferred_caster,
            inferred_divine=self.inferred_divine,
            observed_fly=self.observed_fly,
            observed_reach_sq=self.observed_reach_sq,
            observed_melee_atk=self.observed_melee_atk,
            observed_melee_dpr=self.observed_melee_dpr,
            observed_ranged_atk=self.observed_ranged_atk,
            observed_ranged_dpr=self.observed_ranged_dpr,
            observed_aoe_dmg=self.observed_aoe_dmg,
            observed_aoe_type=self.observed_aoe_type,
            knowledge_facts_unlocked=self.knowledge_facts_unlocked,
            prior_melee_attacks=self.prior_melee_attacks,
            prior_melee_atk=self.prior_melee_atk,
            prior_melee_dmg=self.prior_melee_dmg,
            prior_melee_dmg_type=self.prior_melee_dmg_type,
            prior_ranged_atk=self.prior_ranged_atk,
            prior_ranged_dmg=self.prior_ranged_dmg,
            prior_ranged_range_sq=self.prior_ranged_range_sq,
            prior_ranged_dmg_type=self.prior_ranged_dmg_type,
            prior_ranged_is_spell=self.prior_ranged_is_spell,
            prior_fly_sq=self.prior_fly_sq,
            prior_land_sq=self.prior_land_sq,
            observed_aoe_dc=self.observed_aoe_dc,
            observed_aoe_shape=self.observed_aoe_shape,
            observed_aoe_radius_sq=self.observed_aoe_radius_sq,
            observed_aoe_range_sq=self.observed_aoe_range_sq,
            known_aoes=self.known_aoes,
            observed_concealment=self.observed_concealment,
            last_dmg_round=self.last_dmg_round,
            recent_dmg_types_this_round=set(self.recent_dmg_types_this_round),
            last_known_pos=self.last_known_pos,
            last_known_z=self.last_known_z,
            pos_uncertainty_radius=self.pos_uncertainty_radius,
            believed_hidden=self.believed_hidden,
            observed_damage_dealt=self.observed_damage_dealt,
            observed_buffs=set(self.observed_buffs),
            observed_kills=self.observed_kills,
            known_spec_override=self.known_spec_override,
        )


# ============================================================================
# 5. Squad BeliefBoardV2 (TMS + Knowledge Checks + VoI + Zero-Leak Shadows)
# ============================================================================

_REACH_RE = re.compile(r"reach\s*[:= ]\s*(\d+)")


def compute_monster_knowledge_dc(cr: float, rarity: str = "standard") -> int:
    """PF1e RAW monster identification DC: floor(base + CR) with common=5, standard=10, rare=15."""
    base = MONSTER_RARITY_BASE_DC.get(str(rarity or "standard").strip().lower(), 10)
    cr_floor = math.floor(max(0.0, float(cr)))
    return max(5, int(base + cr_floor))


class BeliefBoardV2:
    """
    Propagator/TMS Belief Board for one team with three information regimes:
      - "blind":      Visual priors + live combat observations ONLY. Zero hidden-stat reads.
      - "realistic":  Visual priors + PF1e Knowledge checks (DC = 10 + CR, +1 fact/+5 margin) + live events.
      - "omniscient": Exact stats unlocked on Round 1 (upper-bound benchmark).
    """

    def __init__(self, team: int, mode: str = "realistic") -> None:
        if mode not in ("blind", "realistic", "omniscient"):
            raise ValueError(f"Unsupported BeliefBoardV2 mode: {mode!r}")
        self.team: int = team
        self.mode: str = mode
        self.beliefs: Dict[int, UnitBeliefV2] = {}
        self.tms_log: List[str] = []
        self.knowledge_rolls: Dict[int, Dict[str, Any]] = {}
        self.total_retractions: int = 0
        self.total_epoch_transitions: int = 0

    def initialize_encounter(
        self,
        allies: List[UnitV2],
        enemies: List[UnitV2],
        rng: Optional[np.random.Generator] = None,
    ) -> None:
        if rng is None:
            rng = np.random.default_rng()

        for e in enemies:
            app = e.spec.appearance
            priors = visual_priors_from_appearance(app)
            src = priors["prior_source"]
            # Display label: in blind mode do not branch on name; store safe label or spec.name
            label = getattr(e.spec, "name", f"Unit#{e.uid}")

            b = UnitBeliefV2(
                uid=e.uid,
                team=e.team,
                name=label,
                appearance=app,
                ac=EpochIntervalCell(
                    name="AC",
                    lo=priors["ac_lo"],
                    hi=priors["ac_hi"],
                    prior_lo=priors["ac_lo"],
                    prior_hi=priors["ac_hi"],
                    prior_source=src,
                ),
                touch_ac=EpochIntervalCell(
                    name="TouchAC",
                    lo=priors["touch_lo"],
                    hi=priors["touch_hi"],
                    prior_lo=priors["touch_lo"],
                    prior_hi=priors["touch_hi"],
                    prior_source=src,
                ),
                sr=EpochIntervalCell(
                    name="SR",
                    lo=priors["sr_lo"],
                    hi=priors["sr_hi"],
                    prior_lo=priors["sr_lo"],
                    prior_hi=priors["sr_hi"],
                    prior_source=f"visual:{app.ctype_silhouette}",
                ),
                fort=SavePosteriorCell(priors["fort_mean"], prior_std=3.0),
                ref=SavePosteriorCell(priors["ref_mean"], prior_std=3.0),
                will=SavePosteriorCell(priors["will_mean"], prior_std=3.0),
                hp_est=priors["hp_est"],
                sr_suspected=priors["sr_suspected"],
                sr_observed=False,
                inferred_caster=priors["inferred_caster"],
                observed_fly=bool(app.has_visible_wings),
                observed_reach_sq=priors["reach_sq"],
                prior_melee_attacks=priors["melee_attacks"],
                prior_melee_atk=priors["melee_atk"],
                prior_melee_dmg=priors["melee_dmg"],
                prior_melee_dmg_type=priors["melee_dmg_type"],
                prior_ranged_atk=priors["ranged_atk"],
                prior_ranged_dmg=priors["ranged_dmg"],
                prior_ranged_range_sq=priors["ranged_range_sq"],
                prior_ranged_dmg_type=priors["ranged_dmg_type"],
                prior_ranged_is_spell=priors["ranged_is_spell"],
                prior_fly_sq=priors["est_fly_sq"],
                prior_land_sq=priors["est_land_sq"],
            )
            self.beliefs[e.uid] = b

            if self.mode == "omniscient":
                self._unlock_all_exact(b, e)
            elif self.mode == "realistic":
                self._run_knowledge_check(b, e, allies, rng)
            # Under "blind" mode: strictly do nothing beyond visual priors.

    # ------------------------------------------------------------------
    # Explicit Knowledge & Omniscient Unlock Helpers (NEVER called in blind)
    # ------------------------------------------------------------------

    def _run_knowledge_check(
        self,
        b: UnitBeliefV2,
        e: UnitV2,
        allies: List[UnitV2],
        rng: np.random.Generator,
    ) -> None:
        skill = TYPE_KNOWLEDGE_SKILL.get(e.spec.ctype.lower(), "arcana")
        alive_allies = [a for a in allies if a.alive]

        best_ally: Optional[UnitV2] = None
        best_bonus: int = -999
        best_trained: bool = False

        for a in alive_allies:
            kb_map = dict(a.spec.knowledge_bonuses)
            if skill in kb_map:
                bonus = int(kb_map[skill])
                if (not best_trained) or (bonus > best_bonus):
                    best_ally = a
                    best_bonus = bonus
                    best_trained = True
            elif not best_trained:
                int_mod = ((a.spec.int_val if a.spec.int_val is not None else 10) - 10) // 2
                if best_ally is None or int_mod > best_bonus:
                    best_ally = a
                    best_bonus = int_mod

        rarity = str(getattr(e.spec, "knowledge_rarity", "standard") or "standard").strip().lower()
        dc = compute_monster_knowledge_dc(e.spec.cr, rarity=rarity)

        if best_ally is None:
            self.knowledge_rolls[e.uid] = {
                "target_uid": e.uid,
                "target_name": b.name,
                "skill": skill,
                "rarity": rarity,
                "roller_uid": -1,
                "roller_name": "none",
                "trained": False,
                "bonus": 0,
                "d20": 0,
                "total": 0,
                "dc": dc,
                "passed": False,
                "facts_unlocked": 0,
            }
            return

        d20 = int(rng.integers(1, 21))
        raw_total = d20 + best_bonus
        if best_trained or dc <= 10:
            total = raw_total
            passed = total >= dc
        else:
            # PF1e RAW: untrained Knowledge checks cannot attempt DC > 10.
            total = min(10, raw_total)
            passed = False
        facts = (1 + (total - dc) // 5) if passed else 0

        if facts > 0:
            self._unlock_knowledge_facts(b, e, facts)

        self.knowledge_rolls[e.uid] = {
            "target_uid": e.uid,
            "target_name": b.name,
            "skill": skill,
            "rarity": rarity,
            "roller_uid": best_ally.uid,
            "roller_name": best_ally.spec.name,
            "trained": best_trained,
            "bonus": best_bonus,
            "d20": d20,
            "total": total,
            "dc": dc,
            "passed": passed,
            "facts_unlocked": facts,
        }
        status = f"PASS ({facts} facts)" if passed else "FAIL"
        tr_tag = "trained" if best_trained else "untrained cap 10"
        self.tms_log.append(
            f"R0 [{b.name}] Knowledge({skill}) by {best_ally.spec.name} ({tr_tag}): "
            f"{d20}{best_bonus:+d}={total} vs DC {dc} -> {status}"
        )

    def _unlock_knowledge_facts(self, b: UnitBeliefV2, e: UnitV2, facts: int) -> None:
        if facts <= 0:
            return
        sp = e.spec
        b.knowledge_facts_unlocked = max(b.knowledge_facts_unlocked, min(4, int(facts)))

        # Fact 1: Immunities & Critical Defenses
        if facts >= 1:
            b.spell_immune = bool(sp.spell_immune)
            b.precision_immune = bool(sp.precision_immune)
            b.mind_immune = bool(sp.mind_immune)
            for et in ENERGY_TYPES:
                b.energy_immune[et] = et in sp.energy_immune
            for et, amt in sp.energy_resist:
                et_l = et.lower()
                b.energy_resist[et_l] = max(b.energy_resist.get(et_l, 0), int(amt))
            if sp.regen_amount > 0:
                b.regen_active = True
                b.regen_amount_est = int(sp.regen_amount)
                b.known_regen_suppress.update(s.lower() for s in sp.regen_suppress)
            if sp.sr > 0:
                b.sr.set_exact(int(sp.sr), source="knowledge")
                b.sr_suspected = True
                b.sr_observed = True
            else:
                b.sr.set_exact(0, source="knowledge")

        # Fact 2: Exact AC, Touch AC, DR & bypass, HP
        if facts >= 2:
            b.ac.set_exact(int(sp.ac), source="knowledge")
            b.touch_ac.set_exact(int(sp.touch_ac), source="knowledge")
            b.dr_est = int(sp.dr_amount)
            b.dr_known = True
            b.known_dr_bypass = set(m.lower() for m in sp.dr_bypass)
            b.hp_exact = int(sp.hp)
            b.hp_est = float(sp.hp)

        # Fact 3: Exact Fort / Ref / Will saves
        if facts >= 3:
            b.fort.set_exact(int(sp.fort))
            b.ref.set_exact(int(sp.ref))
            b.will.set_exact(int(sp.will))

        # Fact 4: Special offense warning (AoE, reach, flight)
        if facts >= 4:
            if sp.aoes:
                primary_aoe = max(sp.aoes, key=lambda a: a.dmg)
                b.observed_aoe_dmg = float(primary_aoe.dmg)
                b.observed_aoe_type = primary_aoe.dmg_type.lower()
                b.observed_aoe_dc = int(primary_aoe.dc)
                b.observed_aoe_shape = primary_aoe.shape
                b.observed_aoe_radius_sq = int(primary_aoe.radius_sq)
                b.observed_aoe_range_sq = int(primary_aoe.range_sq)
                b.known_aoes = tuple(sp.aoes)
            b.observed_reach_sq = int(sp.reach_sq)
            b.prior_fly_sq = int(sp.fly_sq)
            if sp.fly_sq > 0:
                b.observed_fly = True

    def _unlock_all_exact(self, b: UnitBeliefV2, e: UnitV2) -> None:
        self._unlock_knowledge_facts(b, e, facts=4)
        sp = e.spec
        b.known_spec_override = sp
        b.prior_land_sq = int(sp.land_sq)
        if sp.melee_full:
            b.observed_melee_atk = int(sp.melee_full[0].atk)
            b.observed_melee_dpr = float(sum(a.dmg for a in sp.melee_full))
        elif sp.melee_single is not None:
            b.observed_melee_atk = int(sp.melee_single.atk)
            b.observed_melee_dpr = float(sp.melee_single.dmg)
        if sp.ranged_full:
            b.observed_ranged_atk = int(sp.ranged_full[0].atk)
            b.observed_ranged_dpr = float(sum(a.dmg for a in sp.ranged_full))
        elif sp.ranged_single is not None:
            b.observed_ranged_atk = int(sp.ranged_single.atk)
            b.observed_ranged_dpr = float(sp.ranged_single.dmg)
        if any(a.is_spell for a in sp.aoes) or any(c.is_spell for c in sp.controls) or sp.buffs or sp.heals:
            b.inferred_caster = True
        self.tms_log.append(f"R0 [{b.name}] Omniscient exact profile loaded")

    # ------------------------------------------------------------------
    # Live Combat Event Ingestion (Propagator + Epoch-TMS)
    # ------------------------------------------------------------------

    def observe_event(self, ev: CombatEvent) -> None:
        kind = ev.kind.lower().strip()

        if kind == "attack":
            self._handle_attack(ev)
        elif kind == "damage":
            self._handle_damage(ev)
        elif kind == "immune_resist":
            self._handle_immune_resist(ev)
        elif kind in ("sr_block", "sr_pass", "sr_check"):
            self._handle_sr(ev, kind)
        elif kind == "precision_immune":
            self._handle_precision_immune(ev)
        elif kind == "save":
            self._handle_save(ev)
        elif kind == "cast_buff":
            self._handle_cast_buff(ev)
        elif kind == "dispel":
            self._handle_dispel(ev)
        elif kind == "cast_spell":
            self._handle_cast_spell(ev)
        elif kind == "regen":
            self._handle_regen(ev)
        elif kind == "fly":
            self._handle_fly(ev)
        elif kind == "stealth_hide":
            if ev.actor_uid in self.beliefs:
                b = self.beliefs[ev.actor_uid]
                b.believed_hidden = True
                m = re.match(r"(\d+),(\d+)(?:,(\d+))?", ev.detail.strip())
                if m:
                    b.last_known_pos = (int(m.group(1)), int(m.group(2)))
                    b.last_known_z = int(m.group(3)) if m.group(3) else 0
                b.pos_uncertainty_radius = max(1, b.pos_uncertainty_radius)
                self.tms_log.append(f"R{ev.round_num} [{b.name}] vanished at {b.last_known_pos} (±{b.pos_uncertainty_radius} sq)")
        elif kind == "stealth_drift":
            if ev.actor_uid in self.beliefs:
                b = self.beliefs[ev.actor_uid]
                if b.believed_hidden:
                    b.pos_uncertainty_radius = min(8, b.pos_uncertainty_radius + 3)
        elif kind == "stealth_reveal":
            if ev.actor_uid in self.beliefs:
                b = self.beliefs[ev.actor_uid]
                was_hid = b.believed_hidden
                b.believed_hidden = False
                b.pos_uncertainty_radius = 0
                m = re.match(r"(\d+),(\d+)(?:,(\d+))?", ev.detail.strip())
                if m:
                    b.last_known_pos = (int(m.group(1)), int(m.group(2)))
                    b.last_known_z = int(m.group(3)) if m.group(3) else 0
                if was_hid:
                    self.tms_log.append(f"R{ev.round_num} [{b.name}] revealed at {b.last_known_pos}!")

    def _handle_attack(self, ev: CombatEvent) -> None:
        # 1. Target AC / Touch AC update
        if ev.target_uid in self.beliefs:
            b = self.beliefs[ev.target_uid]
            cell = b.touch_ac if ev.is_touch else b.ac
            prev_ret = cell.retraction_count
            prev_ep = cell.epoch_transitions
            msg = cell.observe_roll(
                ev.roll_total,
                hit=ev.hit,
                is_nat1=ev.is_nat1,
                is_nat20=ev.is_nat20,
            )
            self.total_retractions += cell.retraction_count - prev_ret
            self.total_epoch_transitions += cell.epoch_transitions - prev_ep
            if msg:
                self.tms_log.append(f"R{ev.round_num} [{b.name}] {msg}")

        # 2. Actor offensive attack bonus & reach update
        if ev.actor_uid in self.beliefs:
            b = self.beliefs[ev.actor_uid]
            det = ev.detail.lower()
            is_ranged = any(tok in det for tok in ("ranged", "bow", "ray", "spell", "thrown", "crossbow"))
            if ev.is_nat1 and ev.roll_total > 0:
                inferred_atk = ev.roll_total - 1
            elif ev.is_nat20 and ev.roll_total >= 20:
                inferred_atk = ev.roll_total - 20
            else:
                inferred_atk = ev.roll_total - 10

            if is_ranged:
                if b.observed_ranged_atk is None:
                    b.observed_ranged_atk = inferred_atk
                else:
                    b.observed_ranged_atk = int(round(0.6 * b.observed_ranged_atk + 0.4 * inferred_atk))
            else:
                if b.observed_melee_atk is None:
                    b.observed_melee_atk = inferred_atk
                else:
                    b.observed_melee_atk = int(round(0.6 * b.observed_melee_atk + 0.4 * inferred_atk))

            m = _REACH_RE.search(det)
            if m:
                r_sq = int(m.group(1))
                if r_sq > b.observed_reach_sq:
                    b.observed_reach_sq = r_sq
                    self.tms_log.append(f"R{ev.round_num} [{b.name}] observed reach={r_sq} sq")

    def _handle_damage(self, ev: CombatEvent) -> None:
        dtype = ev.dmg_type.lower().strip()
        det = ev.detail.lower()

        # 1. Target damage / resistance / immunity / DR update
        if ev.target_uid in self.beliefs:
            b = self.beliefs[ev.target_uid]
            dealt = max(0, int(ev.dmg_dealt))
            blocked = max(0, int(ev.dmg_blocked))
            b.dmg_taken += dealt

            if b.hp_exact is None and not b.regen_active and b.dmg_taken >= b.hp_est:
                b.hp_est = float(b.dmg_taken + 12)

            if ev.round_num != b.last_dmg_round:
                b.recent_dmg_types_this_round.clear()
                b.last_dmg_round = ev.round_num
            if dtype:
                b.recent_dmg_types_this_round.add(dtype)

            if dtype in ENERGY_TYPES:
                if dealt > 0:
                    b.energy_immune[dtype] = False
                    if blocked > 0:
                        prev_res = b.energy_resist.get(dtype, 0)
                        if blocked > prev_res:
                            b.energy_resist[dtype] = blocked
                            self.tms_log.append(
                                f"R{ev.round_num} [{b.name}] observed {dtype} resist >= {blocked}"
                            )
                elif dealt == 0 and blocked > 0:
                    if blocked >= 15 or "immune" in det:
                        b.energy_immune[dtype] = True
                        self.tms_log.append(
                            f"R{ev.round_num} [{b.name}] inferred {dtype} immunity (blocked {blocked})"
                        )
                    else:
                        prev_res = b.energy_resist.get(dtype, 0)
                        if blocked > prev_res:
                            b.energy_resist[dtype] = blocked
                            self.tms_log.append(
                                f"R{ev.round_num} [{b.name}] observed {dtype} resist >= {blocked}"
                            )
            elif dtype in PHYSICAL_TYPES:
                mats = frozenset(m.lower() for m in ev.materials)
                if blocked > 0:
                    was_known = b.dr_known
                    prev_dr = b.dr_est
                    b.dr_known = True
                    b.dr_est = max(b.dr_est, blocked)
                    if mats:
                        b.failed_dr_materials.update(mats)
                    else:
                        b.failed_dr_materials.add("nonmagical")
                    if (not was_known) or b.dr_est > prev_dr:
                        self.tms_log.append(
                            f"R{ev.round_num} [{b.name}] observed DR >= {b.dr_est}"
                        )
                elif blocked == 0 and dealt > 0 and b.dr_known and mats:
                    new_mats = set(mats) - b.known_dr_bypass
                    b.known_dr_bypass.update(mats)
                    if new_mats:
                        self.tms_log.append(
                            f"R{ev.round_num} [{b.name}] DR bypassed by {sorted(new_mats)}"
                        )

        # 2. Actor offensive DPR / AoE damage observation
        if ev.actor_uid in self.beliefs:
            b = self.beliefs[ev.actor_uid]
            raw = float(max(0, int(ev.dmg_dealt) + int(ev.dmg_blocked)))
            if raw > 0.0:
                b.observed_damage_dealt += float(max(0, int(ev.dmg_dealt)))
                if any(tok in det for tok in ("aoe", "breath", "burst", "cone", "line")):
                    b.observed_aoe_dmg = (
                        raw if b.observed_aoe_dmg is None else (0.5 * b.observed_aoe_dmg + 0.5 * raw)
                    )
                    if dtype:
                        b.observed_aoe_type = dtype
                elif any(tok in det for tok in ("ranged", "bow", "ray", "spell", "thrown")):
                    b.observed_ranged_dpr = (
                        raw if b.observed_ranged_dpr is None else (0.6 * b.observed_ranged_dpr + 0.4 * raw)
                    )
                else:
                    b.observed_melee_dpr = (
                        raw if b.observed_melee_dpr is None else (0.6 * b.observed_melee_dpr + 0.4 * raw)
                    )

    def _handle_immune_resist(self, ev: CombatEvent) -> None:
        if ev.target_uid not in self.beliefs:
            return
        b = self.beliefs[ev.target_uid]
        det = ev.detail.lower().strip()
        dtype = ev.dmg_type.lower().strip()

        if det == "spell_immune" or "spell_immune" in det or "spell immunity" in det:
            b.spell_immune = True
            self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed Spell Immunity")
        elif det == "mind_immune" or "mind_immune" in det or "mind immunity" in det:
            b.mind_immune = True
            self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed Mind-Affecting Immunity")
        elif det == "precision_immune" or "precision" in det:
            b.precision_immune = True
            self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed Precision Immunity")
        elif dtype in ENERGY_TYPES:
            if "resist" in det and "immune" not in det and ev.dmg_blocked > 0:
                b.energy_resist[dtype] = max(b.energy_resist.get(dtype, 0), int(ev.dmg_blocked))
                self.tms_log.append(
                    f"R{ev.round_num} [{b.name}] TMS: observed {dtype} resistance {b.energy_resist[dtype]}"
                )
            else:
                b.energy_immune[dtype] = True
                self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed {dtype} immunity")

    def _handle_sr(self, ev: CombatEvent, kind: str) -> None:
        if ev.target_uid not in self.beliefs:
            return
        b = self.beliefs[ev.target_uid]
        prev_ret = b.sr.retraction_count
        prev_ep = b.sr.epoch_transitions

        if kind == "sr_block" or (kind == "sr_check" and not ev.passed):
            b.sr_observed = True
            b.sr_suspected = True
            msg = b.sr.observe_roll(
                ev.roll_total,
                hit=False,
                is_nat1=ev.is_nat1,
                is_nat20=ev.is_nat20,
            )
            self.total_retractions += b.sr.retraction_count - prev_ret
            self.total_epoch_transitions += b.sr.epoch_transitions - prev_ep
            suffix = f" ({msg})" if msg else ""
            self.tms_log.append(
                f"R{ev.round_num} [{b.name}] TMS: SR blocked CL check {ev.roll_total} "
                f"-> SR [{b.sr.lo}, {b.sr.hi}]{suffix}"
            )
        else:
            msg = b.sr.observe_roll(
                ev.roll_total,
                hit=True,
                is_nat1=ev.is_nat1,
                is_nat20=ev.is_nat20,
            )
            self.total_retractions += b.sr.retraction_count - prev_ret
            self.total_epoch_transitions += b.sr.epoch_transitions - prev_ep
            if msg:
                self.tms_log.append(f"R{ev.round_num} [{b.name}] {msg}")

    def _handle_precision_immune(self, ev: CombatEvent) -> None:
        if ev.target_uid not in self.beliefs:
            return
        b = self.beliefs[ev.target_uid]
        b.precision_immune = True
        self.tms_log.append(
            f"R{ev.round_num} [{b.name}] TMS: observed Precision Immunity (crit/sneak negated)"
        )

    def _handle_save(self, ev: CombatEvent) -> None:
        if ev.target_uid not in self.beliefs:
            return
        b = self.beliefs[ev.target_uid]
        st = ev.save_type.lower().strip()
        if st in ("fort", "fortitude"):
            b.fort.observe_save(ev.dc, passed=ev.passed, is_nat1=ev.is_nat1, is_nat20=ev.is_nat20)
        elif st in ("ref", "reflex"):
            b.ref.observe_save(ev.dc, passed=ev.passed, is_nat1=ev.is_nat1, is_nat20=ev.is_nat20)
        elif st == "will":
            b.will.observe_save(ev.dc, passed=ev.passed, is_nat1=ev.is_nat1, is_nat20=ev.is_nat20)

    def _mark_caster_and_divine(self, b: UnitBeliefV2, round_num: int) -> None:
        b.inferred_caster = True
        if b.appearance.armor_class_visual == "heavy_armor" and not b.inferred_divine:
            b.inferred_divine = True
            b.will.widen_on_epoch(shift=2.5)
            self.tms_log.append(
                f"R{round_num} [{b.name}] inferred divine caster (heavy armor + spell) -> Will nudged up"
            )

    def _handle_cast_buff(self, ev: CombatEvent) -> None:
        # Caster inference
        if ev.actor_uid in self.beliefs:
            self._mark_caster_and_divine(self.beliefs[ev.actor_uid], ev.round_num)

        # Recipient of buff (self-buff if target_uid unset or not tracked)
        tgt_uid = ev.target_uid if ev.target_uid in self.beliefs else ev.actor_uid
        if tgt_uid not in self.beliefs:
            return
        b = self.beliefs[tgt_uid]
        raw_name = ev.detail.strip() or "buff"
        det = raw_name.lower()
        b.observed_buffs.add(raw_name)

        if "blur" in det:
            b.observed_concealment = max(b.observed_concealment, 0.20)
            self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed {raw_name} (20% concealment)")
            return
        if "displacement" in det:
            b.observed_concealment = max(b.observed_concealment, 0.50)
            self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed {raw_name} (50% concealment)")
            return
        if "stoneskin" in det:
            b.dr_known = True
            b.dr_est = max(b.dr_est, 10)
            b.known_dr_bypass.add("adamantine")
            self.tms_log.append(f"R{ev.round_num} [{b.name}] TMS: observed {raw_name} (DR 10/adamantine)")
            return

        ac_delta: Optional[int] = None
        touch_delta = 0
        save_mode = ""
        save_shift = 0.0

        if "shield of faith" in det:
            ac_delta = 3
            touch_delta = 3
        elif "shield" in det:
            ac_delta = 4
        elif "mage armor" in det or "ironskin" in det:
            ac_delta = 4
        elif "barkskin" in det:
            ac_delta = 3
        elif "haste" in det:
            ac_delta = 1
            touch_delta = 1
            save_mode = "ref"
            save_shift = 1.0
        elif "protection" in det or "magic circle" in det or "deflection" in det:
            ac_delta = 2
            touch_delta = 2
            save_mode = "all"
            save_shift = 2.0
        elif "dodge" in det or "cat's grace" in det:
            ac_delta = 2
            touch_delta = 2
            save_mode = "ref"
            save_shift = 1.0
        else:
            # Generic unknown buff: start new epoch with delta_hint=0 and widen saves
            ac_delta = 0
            save_mode = "all"
            save_shift = 0.5

        if ac_delta is not None:
            msg = b.ac.start_new_epoch(f"cast_buff:{raw_name}", delta_hint=ac_delta)
            self.total_epoch_transitions += 1
            self.tms_log.append(f"R{ev.round_num} [{b.name}] {msg}")

        if touch_delta > 0:
            tmsg = b.touch_ac.start_new_epoch(f"cast_buff:{raw_name}", delta_hint=touch_delta)
            self.total_epoch_transitions += 1
            self.tms_log.append(f"R{ev.round_num} [{b.name}] {tmsg}")

        if save_mode == "ref":
            b.ref.widen_on_epoch(shift=save_shift)
        elif save_mode == "all":
            b.fort.widen_on_epoch(shift=save_shift)
            b.ref.widen_on_epoch(shift=save_shift)
            b.will.widen_on_epoch(shift=save_shift)

    def _handle_dispel(self, ev: CombatEvent) -> None:
        if ev.target_uid not in self.beliefs:
            return
        b = self.beliefs[ev.target_uid]
        raw_name = ev.detail.strip()
        if raw_name:
            b.observed_buffs = {bn for bn in b.observed_buffs if bn.lower() != raw_name.lower()}
            det = raw_name.lower()
            if "blur" in det or "displacement" in det:
                b.observed_concealment = 0.0
        msg = b.ac.start_new_epoch(f"dispel:{raw_name or 'magic'}", delta_hint=-2)
        self.total_epoch_transitions += 1
        self.tms_log.append(f"R{ev.round_num} [{b.name}] {msg}")

    def _handle_cast_spell(self, ev: CombatEvent) -> None:
        if ev.actor_uid not in self.beliefs:
            return
        b = self.beliefs[ev.actor_uid]
        self._mark_caster_and_divine(b, ev.round_num)
        if ev.detail:
            self.tms_log.append(f"R{ev.round_num} [{b.name}] cast spell: {ev.detail}")

    def _handle_regen(self, ev: CombatEvent) -> None:
        uid = ev.target_uid if ev.target_uid in self.beliefs else ev.actor_uid
        if uid not in self.beliefs:
            return
        b = self.beliefs[uid]
        b.regen_active = True
        det = ev.detail.lower().strip()
        dtype = ev.dmg_type.lower().strip()

        if "suppress" in det:
            if dtype:
                b.known_regen_suppress.add(dtype)
                b.tested_regen_types.add(dtype)
                self.tms_log.append(
                    f"R{ev.round_num} [{b.name}] TMS: regeneration suppressed by {dtype}"
                )
        else:
            healed = max(0, int(ev.dmg_dealt))
            if healed > 0:
                b.regen_amount_est = max(b.regen_amount_est, healed)
                b.dmg_taken = max(0, b.dmg_taken - healed)
            if b.last_dmg_round in (ev.round_num, ev.round_num - 1):
                for dt in b.recent_dmg_types_this_round:
                    if dt not in b.known_regen_suppress:
                        b.tested_regen_types.add(dt)
            self.tms_log.append(
                f"R{ev.round_num} [{b.name}] TMS: regenerated {healed} HP (est regen={b.regen_amount_est})"
            )

    def _handle_fly(self, ev: CombatEvent) -> None:
        uid = ev.actor_uid if ev.actor_uid in self.beliefs else ev.target_uid
        if uid not in self.beliefs:
            return
        b = self.beliefs[uid]
        if not b.observed_fly:
            b.observed_fly = True
            b.prior_fly_sq = max(b.prior_fly_sq, 8)
            self.tms_log.append(f"R{ev.round_num} [{b.name}] observed flight capability")

    # ------------------------------------------------------------------
    # Damage Multiplier, Value of Information (VoI), & Shadow Unit
    # ------------------------------------------------------------------

    def expected_damage_multiplier(
        self,
        target_uid: int,
        dmg_type: str,
        materials: FrozenSet[str] = frozenset(),
        is_spell: bool = False,
        subject_to_sr: bool = False,
        caster_cl: int = 6,
    ) -> Tuple[float, float]:
        if target_uid not in self.beliefs:
            return (1.0, 0.0)
        b = self.beliefs[target_uid]

        if is_spell and b.spell_immune is True:
            return (0.0, 0.0)

        sr_mult = 1.0
        if is_spell and subject_to_sr:
            if b.sr.known_exact is not None or b.sr_observed or b.sr.lo > 0:
                sr_est = b.sr.point_estimate()
                if sr_est > 0.0:
                    sr_mult = float(np.clip((21.0 - (sr_est - float(caster_cl))) / 20.0, 0.05, 1.0))

        dtype = dmg_type.lower().strip()
        if dtype in ENERGY_TYPES:
            if b.energy_immune.get(dtype) is True:
                return (0.0, 0.0)
            resist = float(b.energy_resist.get(dtype, 0))
            return (sr_mult, resist)

        if dtype in PHYSICAL_TYPES:
            if b.dr_known and b.dr_est > 0:
                mats_l = frozenset(m.lower() for m in materials)
                if b.known_dr_bypass and (mats_l & b.known_dr_bypass):
                    dr_red = 0.0
                else:
                    dr_red = float(b.dr_est)
            else:
                dr_red = 0.0
            return (sr_mult, dr_red)

        return (sr_mult, 0.0)

    def _extract_action_probe_meta(
        self, actor: UnitV2, act: ActionV2
    ) -> Tuple[str, FrozenSet[str], bool, bool, int, bool]:
        """
        Inspect actor's OWN spec for ActionV2 metadata:
        returns (dmg_type, materials, is_spell, subject_to_sr, spell_level, attacks_normal_ac).
        """
        sp = actor.spec
        k = act.kind

        if k == "full_melee":
            if sp.melee_full:
                atk = sp.melee_full[0]
                mats = frozenset().union(*(a.materials for a in sp.melee_full))
                return (atk.dmg_type.lower(), mats, atk.is_spell, atk.is_spell, 0, not atk.is_touch)
            if sp.melee_single is not None:
                atk = sp.melee_single
                return (atk.dmg_type.lower(), atk.materials, atk.is_spell, atk.is_spell, 0, not atk.is_touch)
            return ("slashing", frozenset(), False, False, 0, True)

        if k in ("move_melee", "charge"):
            atk = sp.melee_single or (sp.melee_full[0] if sp.melee_full else None)
            if atk is not None:
                return (atk.dmg_type.lower(), atk.materials, atk.is_spell, atk.is_spell, 0, not atk.is_touch)
            return ("slashing", frozenset(), False, False, 0, True)

        if k == "ranged":
            atk = sp.ranged_single or (sp.ranged_full[0] if sp.ranged_full else None)
            if atk is not None:
                return (atk.dmg_type.lower(), atk.materials, atk.is_spell, atk.is_spell, 0, not atk.is_touch)
            return ("piercing", frozenset(), False, False, 0, True)

        if k == "aoe":
            if 0 <= act.ability_idx < len(sp.aoes):
                aoe = sp.aoes[act.ability_idx]
                return (aoe.dmg_type.lower(), frozenset(), aoe.is_spell, aoe.subject_to_sr, aoe.spell_level, False)
            return ("", frozenset(), True, True, 3, False)

        if k == "control":
            if 0 <= act.ability_idx < len(sp.controls):
                ctrl = sp.controls[act.ability_idx]
                return ("", frozenset(), ctrl.is_spell, ctrl.subject_to_sr, ctrl.spell_level, False)
            return ("", frozenset(), True, True, 2, False)

        if k == "probe":
            # Probe is typically a cheap cantrip / level-0 spell or ranged energy/material test
            if 0 <= act.ability_idx < len(sp.ranged_full):
                atk = sp.ranged_full[act.ability_idx]
                return (
                    atk.dmg_type.lower(),
                    atk.materials,
                    True if atk.is_spell else False,
                    True if atk.is_spell else False,
                    0,
                    not atk.is_touch,
                )
            if sp.ranged_single is not None:
                atk = sp.ranged_single
                return (
                    atk.dmg_type.lower(),
                    atk.materials,
                    atk.is_spell,
                    atk.is_spell,
                    0,
                    not atk.is_touch,
                )
            if 0 <= act.ability_idx < len(sp.aoes) and sp.aoes[act.ability_idx].spell_level <= 1:
                aoe = sp.aoes[act.ability_idx]
                return (aoe.dmg_type.lower(), frozenset(), aoe.is_spell, aoe.subject_to_sr, aoe.spell_level, False)
            if sp.melee_single is not None and sp.melee_single.dmg_type.lower() in ENERGY_TYPES:
                atk = sp.melee_single
                return (atk.dmg_type.lower(), atk.materials, atk.is_spell, atk.is_spell, 0, not atk.is_touch)
            return ("force", frozenset(), True, True, 0, False)

        return ("", frozenset(), False, False, 0, False)

    @staticmethod
    def _actor_has_cheap_probe(actor: UnitV2) -> bool:
        sp = actor.spec
        if sp.ranged_single is not None and sp.ranged_single.is_spell:
            return True
        if any(a.is_spell for a in sp.ranged_full):
            return True
        for i, aoe in enumerate(sp.aoes):
            if aoe.is_spell and aoe.spell_level <= 1:
                if i >= len(actor.aoe_uses) or actor.aoe_uses[i] != 0:
                    return True
        for i, ctrl in enumerate(sp.controls):
            if ctrl.is_spell and ctrl.spell_level <= 1:
                if i >= len(actor.ctrl_uses) or actor.ctrl_uses[i] != 0:
                    return True
        return False

    def compute_voi_bonus(
        self,
        actor: UnitV2,
        act: ActionV2,
        target_uid: int,
        round_num: int,
    ) -> float:
        """
        Compute HP-equivalent Value of Information (VoI) bonus in [0.0, 8.0] (with a slight
        caution discount for high-slot spells into unprobed Spell Immunity / SR when a cheap probe exists).
        """
        if round_num > 5 or target_uid not in self.beliefs:
            return 0.0
        if act.kind in ("heal", "buff", "terrain", "disengage", "retreat", "defend", "delay"):
            return 0.0

        b = self.beliefs[target_uid]
        dmg_type, materials, is_spell, subject_to_sr, spell_level, attacks_normal_ac = (
            self._extract_action_probe_meta(actor, act)
        )

        bonus = 0.0

        # 1. High-slot spell caution when SR/Spell Immunity is suspected and unprobed
        unprobed_sr_imm = b.sr_suspected and (b.spell_immune is None) and (not b.sr_observed)
        if is_spell and subject_to_sr and spell_level >= 2 and unprobed_sr_imm:
            # Zero SR-probing VoI for high-slot spells; slight caution discount if a cheap probe exists
            if self._actor_has_cheap_probe(actor):
                bonus -= 1.5
        elif (act.kind == "probe" or (is_spell and spell_level <= 1)) and unprobed_sr_imm:
            # 2. Cheap Spell/SR probe (+4.0)
            bonus += 4.0

        # 3. Regeneration suppression probe (+6.0 for untested fire/acid, +3.5 for other untested energy)
        if b.regen_active and not b.known_regen_suppress:
            if dmg_type in ENERGY_TYPES and dmg_type not in b.tested_regen_types:
                if dmg_type in ("fire", "acid"):
                    bonus += 6.0
                else:
                    bonus += 3.5

        # 4. Untested DR material probe (+3.0)
        if b.dr_known and b.dr_est >= 5 and not b.known_dr_bypass and dmg_type in PHYSICAL_TYPES:
            mats_l = frozenset(m.lower() for m in materials)
            if mats_l and any(m not in b.failed_dr_materials for m in mats_l):
                bonus += 3.0

        # 5. Wide AC uncertainty (+0.8) for normal AC-targeting attacks
        if attacks_normal_ac and act.kind in ("move_melee", "ranged", "probe"):
            if b.ac.uncertainty_width() >= 6:
                bonus += 0.8

        return float(min(8.0, bonus))

    def build_belief_shadow_unit(self, live_target: UnitV2) -> UnitV2:
        """
        Synthesize a shadow UnitV2 for planning/evaluation.

        ZERO-LEAK GUARANTEE:
          - For allies (uid not in self.beliefs), returns live_target.copy().
          - For enemies (uid in self.beliefs), reads ONLY live_target's public positional/condition
            fields and live_target.spec.appearance, plus self.beliefs[live_target.uid].
            NEVER reads any hidden field of live_target.spec!
        """
        if live_target.uid not in self.beliefs:
            return live_target.copy()

        b = self.beliefs[live_target.uid]
        app = live_target.spec.appearance

        ac_val = int(round(b.ac.point_estimate()))
        touch_val = int(round(b.touch_ac.point_estimate()))
        sr_val = (
            int(round(b.sr.point_estimate()))
            if (b.sr.known_exact is not None or b.sr_observed or b.sr.lo > 0)
            else 0
        )
        fort_val = int(round(b.fort.mean()))
        ref_val = int(round(b.ref.mean()))
        will_val = int(round(b.will.mean()))

        shadow_hp = max(1, int(round(b.hp_est - b.dmg_taken))) if live_target.alive else 0
        base_max_hp = int(round(b.hp_exact if b.hp_exact is not None else b.hp_est))
        max_hp = max(1, base_max_hp, shadow_hp)

        if b.known_spec_override is not None:
            # Omniscient mode only: base offensive/trait profile copied from belief's exact spec
            ov = b.known_spec_override
            shadow_spec = CreatureV2(
                name=b.name,
                cr=ov.cr,
                ctype=ov.ctype,
                size=app.size,
                footprint=app.footprint,
                hp=max_hp,
                ac=ac_val,
                touch_ac=touch_val,
                fort=fort_val,
                ref=ref_val,
                will=will_val,
                cmd=ov.cmd,
                init_mod=ov.init_mod,
                land_sq=ov.land_sq,
                fly_sq=ov.fly_sq,
                reach_sq=b.observed_reach_sq,
                melee_full=ov.melee_full,
                melee_single=ov.melee_single,
                ranged_full=ov.ranged_full,
                ranged_single=ov.ranged_single,
                ranged_range_sq=ov.ranged_range_sq,
                aoes=ov.aoes,
                controls=ov.controls,
                heals=ov.heals,
                buffs=ov.buffs,
                terrains=ov.terrains,
                dr_amount=b.dr_est if b.dr_known else 0,
                dr_bypass=frozenset(b.known_dr_bypass),
                energy_resist=tuple(sorted((k, v) for k, v in b.energy_resist.items() if v > 0)),
                energy_immune=frozenset(k for k, v in b.energy_immune.items() if v is True),
                sr=sr_val,
                spell_immune=bool(b.spell_immune is True),
                precision_immune=bool(b.precision_immune is True),
                mind_immune=bool(b.mind_immune is True),
                is_incorporeal=ov.is_incorporeal,
                fast_heal=ov.fast_heal,
                regen_amount=b.regen_amount_est if b.regen_active else 0,
                regen_suppress=frozenset(b.known_regen_suppress),
                has_pounce=ov.has_pounce,
                has_grab=ov.has_grab,
                has_sneak=ov.has_sneak,
                sneak_dice=ov.sneak_dice,
                aoos_per_round=ov.aoos_per_round,
                appearance=app,
            )
        else:
            # Strict zero-leak synthesis from UnitBeliefV2 + VisibleAppearance ONLY
            m_atk = b.observed_melee_atk if b.observed_melee_atk is not None else b.prior_melee_atk
            m_dmg = b.observed_melee_dpr if b.observed_melee_dpr is not None else b.prior_melee_dmg
            melee_single = AttackSpec(
                name="Estimated Melee",
                atk=int(m_atk),
                dmg=float(m_dmg),
                dmg_type=b.prior_melee_dmg_type,
            )
            melee_full = tuple(melee_single for _ in range(max(1, b.prior_melee_attacks)))

            if (
                b.observed_ranged_atk is not None
                or b.observed_ranged_dpr is not None
                or b.prior_ranged_atk is not None
            ):
                r_atk = (
                    b.observed_ranged_atk
                    if b.observed_ranged_atk is not None
                    else (b.prior_ranged_atk if b.prior_ranged_atk is not None else 7)
                )
                r_dmg = (
                    b.observed_ranged_dpr
                    if b.observed_ranged_dpr is not None
                    else (b.prior_ranged_dmg if b.prior_ranged_dmg is not None else 10.0)
                )
                r_rng = b.prior_ranged_range_sq if b.prior_ranged_range_sq > 0 else 10
                ranged_single: Optional[AttackSpec] = AttackSpec(
                    name="Estimated Ranged",
                    atk=int(r_atk),
                    dmg=float(r_dmg),
                    dmg_type=b.prior_ranged_dmg_type,
                    is_spell=b.prior_ranged_is_spell,
                )
                ranged_full: Tuple[AttackSpec, ...] = (ranged_single,)
            else:
                ranged_single = None
                ranged_full = ()
                r_rng = 0

            if b.known_aoes:
                aoes: Tuple[AoESpec, ...] = b.known_aoes
            elif b.observed_aoe_dmg is not None:
                aoes = (
                    AoESpec(
                        name="Observed AoE",
                        shape=b.observed_aoe_shape,
                        radius_sq=b.observed_aoe_radius_sq,
                        range_sq=b.observed_aoe_range_sq,
                        dmg=float(b.observed_aoe_dmg),
                        dmg_type=b.observed_aoe_type or "fire",
                        dc=b.observed_aoe_dc if b.observed_aoe_dc is not None else 15,
                        save_type="ref",
                        uses=1,
                    ),
                )
            else:
                aoes = ()

            fly_sq = b.prior_fly_sq
            if (b.observed_fly or live_target.z > 0) and fly_sq == 0:
                fly_sq = 8

            shadow_spec = CreatureV2(
                name=b.name,
                cr=5.0,
                ctype=app.ctype_silhouette,
                size=app.size,
                footprint=app.footprint,
                hp=max_hp,
                ac=ac_val,
                touch_ac=touch_val,
                fort=fort_val,
                ref=ref_val,
                will=will_val,
                cmd=12 + int(m_atk),
                init_mod=max(-2, ref_val - 2),
                land_sq=b.prior_land_sq,
                fly_sq=fly_sq,
                reach_sq=b.observed_reach_sq,
                melee_full=melee_full,
                melee_single=melee_single,
                ranged_full=ranged_full,
                ranged_single=ranged_single,
                ranged_range_sq=r_rng,
                aoes=aoes,
                controls=(),
                heals=(),
                buffs=(),
                terrains=(),
                dr_amount=b.dr_est if b.dr_known else 0,
                dr_bypass=frozenset(b.known_dr_bypass),
                energy_resist=tuple(sorted((k, v) for k, v in b.energy_resist.items() if v > 0)),
                energy_immune=frozenset(k for k, v in b.energy_immune.items() if v is True),
                sr=sr_val,
                spell_immune=bool(b.spell_immune is True),
                precision_immune=bool(b.precision_immune is True),
                mind_immune=bool(b.mind_immune is True),
                is_incorporeal=(app.armor_class_visual == "incorporeal"),
                fast_heal=0,
                regen_amount=b.regen_amount_est if b.regen_active else 0,
                regen_suppress=frozenset(b.known_regen_suppress),
                has_pounce=False,
                has_grab=False,
                has_sneak=False,
                sneak_dice=0,
                aoos_per_round=1,
                appearance=app,
            )

        # Strict zero-leak position handling: if target is hidden/invisible, NEVER read live (x, y, z)!
        if live_target.hidden and self.mode != "omniscient":
            sx, sy = b.last_known_pos if b.last_known_pos is not None else (0, 0)
            sz = b.last_known_z
            shidden = True
        else:
            sx, sy, sz = live_target.x, live_target.y, live_target.z
            b.last_known_pos = (sx, sy)
            b.last_known_z = sz
            b.believed_hidden = False
            b.pos_uncertainty_radius = 0
            shidden = False

        return UnitV2(
            uid=live_target.uid,
            team=live_target.team,
            spec=shadow_spec,
            x=sx,
            y=sy,
            z=sz,
            hp=shadow_hp,
            active_buffs=[ActiveBuff(**vars(ab)) for ab in live_target.active_buffs],
            debuff_turns=live_target.debuff_turns,
            grappled_turns=live_target.grappled_turns,
            prone=live_target.prone,
            hidden=shidden,
            ready_interrupt=live_target.ready_interrupt,
            charge_ac_pen=live_target.charge_ac_pen,
            total_def=live_target.total_def,
            fled=live_target.fled,
        )

    # ------------------------------------------------------------------
    # Reporting, Inspection & Deep Copy
    # ------------------------------------------------------------------

    def expected_ac(self, target_uid: int, is_touch: bool = False) -> float:
        b = self.beliefs[target_uid]
        return b.touch_ac.point_estimate() if is_touch else b.ac.point_estimate()

    def expected_save(self, target_uid: int, save_type: str) -> float:
        b = self.beliefs[target_uid]
        st = save_type.lower().strip()
        if st in ("fort", "fortitude"):
            return b.fort.mean()
        if st in ("ref", "reflex"):
            return b.ref.mean()
        return b.will.mean()

    def save_pass_prob(self, target_uid: int, save_type: str, dc: int) -> float:
        b = self.beliefs[target_uid]
        st = save_type.lower().strip()
        if st in ("fort", "fortitude"):
            return b.fort.pass_prob(dc)
        if st in ("ref", "reflex"):
            return b.ref.pass_prob(dc)
        return b.will.pass_prob(dc)

    def summary_dict(self) -> Dict[str, str]:
        name_counts: Dict[str, int] = {}
        for b in self.beliefs.values():
            name_counts[b.name] = name_counts.get(b.name, 0) + 1

        out: Dict[str, str] = {}
        for uid, b in sorted(self.beliefs.items()):
            key = f"{b.name}#{uid}" if name_counts[b.name] > 1 else b.name
            ac_str = (
                f"{b.ac.known_exact}"
                if b.ac.known_exact is not None
                else f"[{b.ac.lo},{b.ac.hi}]"
            )
            tac_str = (
                f"{b.touch_ac.known_exact}"
                if b.touch_ac.known_exact is not None
                else f"[{b.touch_ac.lo},{b.touch_ac.hi}]"
            )
            parts = [
                f"AC={ac_str}(E{b.ac.epoch})",
                f"T={tac_str}",
                f"HP~{b.expected_rem_hp():.0f}/{b.hp_exact if b.hp_exact is not None else b.hp_est:.0f}",
                f"F/R/W={b.fort.mean():.1f}/{b.ref.mean():.1f}/{b.will.mean():.1f}",
            ]
            traits: List[str] = []
            if b.knowledge_facts_unlocked > 0:
                traits.append(f"Know:{b.knowledge_facts_unlocked}")
            if b.spell_immune is True:
                traits.append("SpellImm")
            if b.precision_immune is True:
                traits.append("PrecImm")
            if b.mind_immune is True:
                traits.append("MindImm")
            if b.sr.known_exact is not None and b.sr.known_exact > 0:
                traits.append(f"SR={b.sr.known_exact}")
            elif b.sr_observed or b.sr.lo > 0:
                traits.append(f"SR[{b.sr.lo},{b.sr.hi}]")
            if b.dr_known and b.dr_est > 0:
                byp = "/".join(sorted(b.known_dr_bypass)) if b.known_dr_bypass else "?"
                traits.append(f"DR{b.dr_est}/{byp}")
            imm_e = sorted(k for k, v in b.energy_immune.items() if v is True)
            if imm_e:
                traits.append("Imm:" + ",".join(imm_e))
            res_e = sorted(f"{k}{v}" for k, v in b.energy_resist.items() if v > 0)
            if res_e:
                traits.append("Res:" + ",".join(res_e))
            if b.regen_active:
                sup = ",".join(sorted(b.known_regen_suppress)) if b.known_regen_suppress else "?"
                traits.append(f"Regen{b.regen_amount_est}({sup})")
            if b.believed_hidden:
                traits.append(f"Hidden@{b.last_known_pos}±{b.pos_uncertainty_radius}")
            if b.inferred_divine:
                traits.append("DivineCaster")
            elif b.inferred_caster:
                traits.append("Caster")
            if traits:
                parts.append(" ".join(traits))
            out[key] = " | ".join(parts)
        return out

    def recent_tms_events(self, n: int = 5) -> List[str]:
        if n <= 0:
            return []
        return list(self.tms_log[-n:])

    def copy(self) -> "BeliefBoardV2":
        nb = BeliefBoardV2(team=self.team, mode=self.mode)
        nb.beliefs = {uid: b.copy() for uid, b in self.beliefs.items()}
        nb.tms_log = list(self.tms_log)
        nb.knowledge_rolls = {uid: dict(rec) for uid, rec in self.knowledge_rolls.items()}
        nb.total_retractions = self.total_retractions
        nb.total_epoch_transitions = self.total_epoch_transitions
        return nb


# ============================================================================
# 6. Automated Self-Tests & Proofs
# ============================================================================

def _run_self_tests() -> None:
    # ------------------------------------------------------------------
    # Test 1 — Automated Zero-Leak Invariance Proof
    # ------------------------------------------------------------------
    shared_app = VisibleAppearance(
        size="Medium",
        footprint=1,
        ctype_silhouette="humanoid",
        armor_class_visual="robes",
        weapon_visual="staff_focus",
        has_visible_wings=False,
    )

    ally_spec = CreatureV2(
        name="Party Wizard",
        cr=6.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=38,
        ac=14,
        touch_ac=12,
        fort=4,
        ref=5,
        will=8,
        cmd=14,
        init_mod=2,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec("Quarterstaff", 3, 3.5, "bludgeoning"),
        ranged_single=AttackSpec("Acid Splash", 6, 2.0, "acid", is_touch=True, is_spell=True),
        ranged_range_sq=6,
        aoes=(
            AoESpec(
                name="Fireball",
                shape="burst",
                radius_sq=4,
                range_sq=16,
                dmg=21.0,
                dmg_type="fire",
                dc=17,
                save_type="ref",
                spell_level=3,
            ),
        ),
        knowledge_bonuses=(
            ("arcana", 14),
            ("dungeoneering", 12),
            ("planes", 13),
            ("religion", 11),
            ("local", 10),
            ("nature", 10),
        ),
        appearance=shared_app,
    )
    ally = UnitV2(uid=1, team=0, spec=ally_spec, x=1, y=1, hp=ally_spec.hp)

    target_a_spec = CreatureV2(
        name="Target A",
        cr=1.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=20,
        ac=11,
        touch_ac=11,
        fort=1,
        ref=1,
        will=1,
        cmd=12,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(AttackSpec("Club", 4, 5.0, "bludgeoning"),),
        melee_single=AttackSpec("Club", 4, 5.0, "bludgeoning"),
        appearance=shared_app,
    )
    target_b_spec = CreatureV2(
        name="Target B",
        cr=12.0,
        ctype="outsider",
        size="Medium",
        footprint=1,
        hp=160,
        ac=29,
        touch_ac=19,
        fort=14,
        ref=13,
        will=15,
        cmd=36,
        init_mod=8,
        land_sq=10,
        fly_sq=16,
        reach_sq=3,
        melee_full=(
            AttackSpec("Eldritch Cleaver", 22, 45.0, "slashing", frozenset({"magic", "adamantine"})),
            AttackSpec("Eldritch Cleaver", 17, 45.0, "slashing", frozenset({"magic", "adamantine"})),
        ),
        melee_single=AttackSpec("Eldritch Cleaver", 22, 45.0, "slashing", frozenset({"magic", "adamantine"})),
        ranged_full=(AttackSpec("Hell Ray", 20, 30.0, "fire", is_touch=True, is_spell=True),),
        ranged_single=AttackSpec("Hell Ray", 20, 30.0, "fire", is_touch=True, is_spell=True),
        ranged_range_sq=16,
        aoes=(
            AoESpec(
                name="Fireball",
                shape="burst",
                radius_sq=4,
                range_sq=16,
                dmg=35.0,
                dmg_type="fire",
                dc=21,
                save_type="ref",
                spell_level=3,
            ),
        ),
        controls=(
            ControlSpec(
                name="Hold Monster",
                range_sq=12,
                dc=22,
                save_type="will",
                effect="paralyzed",
                is_mind_affecting=True,
                spell_level=5,
            ),
        ),
        dr_amount=15,
        dr_bypass=frozenset({"adamantine"}),
        energy_resist=(("fire", 20), ("cold", 15)),
        energy_immune=frozenset({"electricity"}),
        sr=24,
        spell_immune=True,
        precision_immune=True,
        mind_immune=True,
        regen_amount=10,
        regen_suppress=frozenset({"good"}),
        has_pounce=True,
        has_sneak=True,
        sneak_dice=6,
        aoos_per_round=4,
        appearance=shared_app,
    )

    uA = UnitV2(uid=10, team=1, spec=target_a_spec, x=6, y=6, hp=target_a_spec.hp)
    uB = UnitV2(uid=10, team=1, spec=target_b_spec, x=6, y=6, hp=target_b_spec.hp)

    boardA = BeliefBoardV2(team=0, mode="blind")
    boardB = BeliefBoardV2(team=0, mode="blind")
    boardA.initialize_encounter([ally], [uA], rng=np.random.default_rng(42))
    boardB.initialize_encounter([ally], [uB], rng=np.random.default_rng(42))

    sA = boardA.build_belief_shadow_unit(uA)
    sB = boardB.build_belief_shadow_unit(uB)

    assert sA.hp == sB.hp, f"HP leak: {sA.hp} != {sB.hp}"
    assert sA.spec.hp == sB.spec.hp, f"MaxHP leak: {sA.spec.hp} != {sB.spec.hp}"
    assert sA.spec.ac == sB.spec.ac, f"AC leak: {sA.spec.ac} != {sB.spec.ac}"
    assert sA.spec.touch_ac == sB.spec.touch_ac, f"TouchAC leak: {sA.spec.touch_ac} != {sB.spec.touch_ac}"
    assert (sA.spec.fort, sA.spec.ref, sA.spec.will) == (sB.spec.fort, sB.spec.ref, sB.spec.will), "Save leak!"
    assert sA.spec.melee_full == sB.spec.melee_full, "Melee full leak!"
    assert sA.spec.melee_single == sB.spec.melee_single, "Melee single leak!"
    assert sA.spec.ranged_full == sB.spec.ranged_full, "Ranged full leak!"
    assert sA.spec.ranged_single == sB.spec.ranged_single, "Ranged single leak!"
    assert sA.spec.ranged_range_sq == sB.spec.ranged_range_sq, "Ranged range leak!"
    assert sA.spec.dr_amount == sB.spec.dr_amount and sA.spec.dr_bypass == sB.spec.dr_bypass, "DR leak!"
    assert sA.spec.sr == sB.spec.sr and sA.spec.spell_immune == sB.spec.spell_immune, "SR/SpellImm leak!"
    assert sA.spec.precision_immune == sB.spec.precision_immune, "PrecisionImm leak!"
    assert sA.spec.mind_immune == sB.spec.mind_immune, "MindImm leak!"
    assert sA.spec.energy_resist == sB.spec.energy_resist, "EnergyResist leak!"
    assert sA.spec.energy_immune == sB.spec.energy_immune, "EnergyImm leak!"
    assert sA.spec.regen_amount == sB.spec.regen_amount, "Regen leak!"
    assert sA.spec.aoes == sB.spec.aoes, "AoE leak!"
    assert sA.spec.controls == sB.spec.controls, "Controls leak!"
    assert sA.spec.reach_sq == sB.spec.reach_sq and sA.spec.fly_sq == sB.spec.fly_sq, "Reach/Fly leak!"

    # Dynamic access-trap check: ensure blind mode raises if ANY hidden field on spec is touched!
    class _LeakTrapSpec:
        def __init__(self, app: VisibleAppearance) -> None:
            self.name = "TrappedTarget"
            self.appearance = app

        def __getattr__(self, item: str) -> Any:
            raise AssertionError(f"INFORMATION LEAK: accessed hidden spec field '{item}' in blind mode!")

    trap_unit = UnitV2(uid=99, team=1, spec=target_b_spec, x=5, y=5, hp=160)
    trap_unit.spec = _LeakTrapSpec(shared_app)  # type: ignore[assignment]
    trap_board = BeliefBoardV2(team=0, mode="blind")
    trap_board.initialize_encounter([ally], [trap_unit], rng=np.random.default_rng(7))
    trap_shadow = trap_board.build_belief_shadow_unit(trap_unit)
    assert trap_shadow.spec.ac == sA.spec.ac
    assert trap_shadow.hp == sA.hp
    print("ZERO-LEAK INVARIANCE PROOF: PASS")

    # ------------------------------------------------------------------
    # Test 2 — Epoch-TMS Mid-Combat Shield Buff Proof
    # ------------------------------------------------------------------
    skirmisher_app = VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False)
    skirmisher_spec = CreatureV2(
        name="Magus Skirmisher",
        cr=5.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=45,
        ac=16,
        touch_ac=13,
        fort=5,
        ref=6,
        will=5,
        cmd=18,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        appearance=skirmisher_app,
    )
    u_skirm = UnitV2(uid=20, team=1, spec=skirmisher_spec, x=4, y=4, hp=45)

    # Scenario A: explicit cast_buff ("Shield") observed
    board_sA = BeliefBoardV2(team=0, mode="blind")
    board_sA.initialize_encounter([ally], [u_skirm], rng=np.random.default_rng(1))
    bA = board_sA.beliefs[20]
    assert bA.ac.lo <= bA.ac.hi

    board_sA.observe_event(CombatEvent(round_num=1, kind="attack", actor_uid=1, target_uid=20, roll_total=16, hit=True))
    assert bA.ac.hi <= 16 and bA.ac.lo <= bA.ac.hi and bA.ac.epoch == 0

    board_sA.observe_event(CombatEvent(round_num=2, kind="cast_buff", actor_uid=20, detail="Shield"))
    assert bA.ac.epoch == 1 and bA.ac.epoch_transitions == 1
    assert bA.ac.hard_hi is None and bA.ac.hard_lo is None
    assert bA.ac.lo <= bA.ac.hi

    board_sA.observe_event(CombatEvent(round_num=2, kind="attack", actor_uid=1, target_uid=20, roll_total=19, hit=False))
    assert bA.ac.lo == 20 and bA.ac.lo <= bA.ac.hi
    assert bA.ac.retraction_count == 0
    assert bA.ac.epoch_transitions == 1

    # Scenario B: unobserved buff -> hard-vs-hard surprise contradiction
    board_sB = BeliefBoardV2(team=0, mode="blind")
    board_sB.initialize_encounter([ally], [u_skirm], rng=np.random.default_rng(2))
    bB = board_sB.beliefs[20]

    board_sB.observe_event(CombatEvent(round_num=1, kind="attack", actor_uid=1, target_uid=20, roll_total=16, hit=True))
    assert bB.ac.hard_hi == 16 and bB.ac.lo <= bB.ac.hi

    # Nat 1 and Nat 20 must NOT corrupt bounds or trigger transitions
    board_sB.observe_event(
        CombatEvent(round_num=1, kind="attack", actor_uid=1, target_uid=20, roll_total=25, hit=False, is_nat1=True)
    )
    board_sB.observe_event(
        CombatEvent(round_num=1, kind="attack", actor_uid=1, target_uid=20, roll_total=5, hit=True, is_nat20=True)
    )
    assert bB.ac.hard_hi == 16 and bB.ac.epoch == 0

    # Round 2 miss 19 without cast_buff -> automatic Epoch 0->1, retires stale hard_hi=16, sets [20, 24]
    board_sB.observe_event(CombatEvent(round_num=2, kind="attack", actor_uid=1, target_uid=20, roll_total=19, hit=False))
    assert bB.ac.epoch == 1 and bB.ac.epoch_transitions == 1
    assert bB.ac.hard_hi is None and bB.ac.hard_lo == 20
    assert bB.ac.lo == 20 and bB.ac.hi == 24 and bB.ac.lo <= bB.ac.hi
    assert board_sB.total_epoch_transitions == 1
    assert any("Epoch 0->1" in msg for msg in board_sB.tms_log)

    # Buff expires in Round 5: hit 16 below hard_lo=20 -> automatic Epoch 1->2
    board_sB.observe_event(CombatEvent(round_num=5, kind="attack", actor_uid=1, target_uid=20, roll_total=16, hit=True))
    assert bB.ac.epoch == 2 and bB.ac.lo <= bB.ac.hi and bB.ac.hi <= 16
    print("EPOCH-TMS SHIELD PROOF: PASS")

    # ------------------------------------------------------------------
    # Test 3 — Knowledge Roll & VoI Probing Proof
    # ------------------------------------------------------------------
    # 3A: Verify TYPE_KNOWLEDGE_SKILL routing
    expected_routing = {
        "dragon": "arcana",
        "ooze": "dungeoneering",
        "outsider": "planes",
        "undead": "religion",
        "humanoid": "local",
        "animal": "nature",
        "fey": "nature",
    }
    for ctype, expected_skill in expected_routing.items():
        assert TYPE_KNOWLEDGE_SKILL[ctype] == expected_skill, f"Wrong skill for {ctype}"

    test_monsters = []
    for idx, (ctype, _) in enumerate(expected_routing.items(), start=30):
        mspec = CreatureV2(
            name=f"Test {ctype.title()}",
            cr=4.0,
            ctype=ctype,
            size="Medium",
            footprint=1,
            hp=50,
            ac=18,
            touch_ac=12,
            fort=6,
            ref=5,
            will=5,
            cmd=18,
            init_mod=2,
            land_sq=6,
            fly_sq=0,
            reach_sq=1,
            dr_amount=5,
            dr_bypass=frozenset({"silver"}),
            appearance=VisibleAppearance("Medium", 1, ctype if ctype != "animal" else "beast", "natural_scales", "natural_claws", False),
        )
        test_monsters.append(UnitV2(uid=idx, team=1, spec=mspec, x=5, y=5, hp=50))

    know_board = BeliefBoardV2(team=0, mode="realistic")
    know_board.initialize_encounter([ally], test_monsters, rng=np.random.default_rng(123))
    for u in test_monsters:
        rec = know_board.knowledge_rolls[u.uid]
        assert rec["skill"] == expected_routing[u.spec.ctype], f"Knowledge roll routed wrong skill: {rec}"

    # Untrained Knowledge check cap at 10 (fails DC 14)
    untrained_ally = UnitV2(
        uid=2,
        team=0,
        spec=CreatureV2(
            name="Fighter",
            cr=5.0,
            ctype="humanoid",
            size="Medium",
            footprint=1,
            hp=52,
            ac=20,
            touch_ac=11,
            fort=7,
            ref=3,
            will=3,
            cmd=20,
            init_mod=1,
            land_sq=4,
            fly_sq=0,
            reach_sq=1,
            knowledge_bonuses=(),
        ),
        x=1,
        y=1,
        hp=52,
    )
    untrained_board = BeliefBoardV2(team=0, mode="realistic")
    untrained_board.initialize_encounter([untrained_ally], [test_monsters[0]], rng=np.random.default_rng(9))
    urec = untrained_board.knowledge_rolls[test_monsters[0].uid]
    assert urec["trained"] is False and urec["total"] <= 10 and urec["passed"] is False

    # 3A-ii: Rarity & Fractional CR RAW DC parity
    assert compute_monster_knowledge_dc(0.5, "standard") == 10
    assert compute_monster_knowledge_dc(0.33, "common") == 5
    assert compute_monster_knowledge_dc(5.0, "common") == 10
    assert compute_monster_knowledge_dc(5.0, "standard") == 15
    assert compute_monster_knowledge_dc(5.0, "rare") == 20
    common_goblin = UnitV2(
        uid=39,
        team=1,
        spec=CreatureV2(
            name="Goblin",
            cr=0.33,
            ctype="humanoid",
            size="Small",
            footprint=1,
            hp=6,
            ac=16,
            touch_ac=13,
            fort=3,
            ref=2,
            will=-1,
            cmd=11,
            init_mod=6,
            land_sq=6,
            fly_sq=0,
            reach_sq=1,
            knowledge_rarity="common",
        ),
        x=5,
        y=5,
        hp=6,
    )
    common_board = BeliefBoardV2(team=0, mode="realistic")
    common_board.initialize_encounter([untrained_ally], [common_goblin], rng=np.random.default_rng(7))
    grec = common_board.knowledge_rolls[common_goblin.uid]
    assert grec["dc"] == 5 and grec["rarity"] == "common" and grec["trained"] is False

    # 3B: VoI Probing Proof — Regenerating Troll (Fire probe -> +6.0)
    troll_app = VisibleAppearance("Large", 2, "humanoid", "none", "natural_claws", False)
    troll_spec = CreatureV2(
        name="Troll",
        cr=5.0,
        ctype="humanoid",
        size="Large",
        footprint=2,
        hp=63,
        ac=16,
        touch_ac=11,
        fort=11,
        ref=4,
        will=3,
        cmd=21,
        init_mod=2,
        land_sq=6,
        fly_sq=0,
        reach_sq=2,
        regen_amount=5,
        regen_suppress=frozenset({"fire", "acid"}),
        appearance=troll_app,
    )
    u_troll = UnitV2(uid=40, team=1, spec=troll_spec, x=6, y=6, hp=63)
    voi_board = BeliefBoardV2(team=0, mode="blind")
    voi_board.initialize_encounter([ally], [u_troll], rng=np.random.default_rng(5))
    # Observe Troll regenerating 5 HP with unknown suppressor
    voi_board.observe_event(CombatEvent(round_num=1, kind="regen", actor_uid=40, dmg_dealt=5))
    assert voi_board.beliefs[40].regen_active is True
    assert not voi_board.beliefs[40].known_regen_suppress

    fire_prober = UnitV2(
        uid=3,
        team=0,
        spec=CreatureV2(
            name="Fire Evoker",
            cr=6.0,
            ctype="humanoid",
            size="Medium",
            footprint=1,
            hp=36,
            ac=14,
            touch_ac=12,
            fort=4,
            ref=5,
            will=7,
            cmd=14,
            init_mod=2,
            land_sq=6,
            fly_sq=0,
            reach_sq=1,
            ranged_single=AttackSpec("Fire Bolt", 6, 4.5, "fire", is_touch=True, is_spell=True),
            ranged_range_sq=6,
            aoes=(
                AoESpec("Fireball", "burst", 4, 16, 21.0, "fire", 17, "ref", spell_level=3),
            ),
        ),
        x=2,
        y=2,
        hp=36,
    )
    fire_probe_act = ActionV2(kind="probe", dest=(2, 2), target_uid=40)
    troll_voi = voi_board.compute_voi_bonus(fire_prober, fire_probe_act, target_uid=40, round_num=2)
    assert abs(troll_voi - 6.0) < 1e-6, f"Expected +6.0 VoI for Fire probe on Troll, got {troll_voi}"

    # Once fire suppression is observed, VoI for fire regen probe drops to 0.0
    voi_board.observe_event(
        CombatEvent(round_num=2, kind="regen", actor_uid=3, target_uid=40, dmg_type="fire", detail="suppressed")
    )
    assert "fire" in voi_board.beliefs[40].known_regen_suppress
    assert voi_board.compute_voi_bonus(fire_prober, fire_probe_act, target_uid=40, round_num=3) == 0.0

    # 3C: VoI Probing Proof — Outsider/Aberration with suspected SR/Spell Immunity (cantrip probe -> +4.0)
    outsider_app = VisibleAppearance("Medium", 1, "outsider", "natural_scales", "natural_claws", True)
    outsider_spec = CreatureV2(
        name="Bearded Devil",
        cr=5.0,
        ctype="outsider",
        size="Medium",
        footprint=1,
        hp=57,
        ac=19,
        touch_ac=12,
        fort=8,
        ref=6,
        will=3,
        cmd=21,
        init_mod=6,
        land_sq=8,
        fly_sq=0,
        reach_sq=2,
        sr=16,
        appearance=outsider_app,
    )
    u_out = UnitV2(uid=50, team=1, spec=outsider_spec, x=7, y=7, hp=57)
    sr_board = BeliefBoardV2(team=0, mode="blind")
    sr_board.initialize_encounter([fire_prober], [u_out], rng=np.random.default_rng(11))
    assert sr_board.beliefs[50].sr_suspected is True
    assert sr_board.beliefs[50].spell_immune is None
    assert sr_board.beliefs[50].sr_observed is False

    cantrip_act = ActionV2(kind="probe", dest=(2, 2), target_uid=50)
    sr_voi = sr_board.compute_voi_bonus(fire_prober, cantrip_act, target_uid=50, round_num=1)
    assert abs(sr_voi - 4.0) < 1e-6, f"Expected +4.0 VoI for cantrip probe on Outsider, got {sr_voi}"

    # High-slot spell (Fireball, spell_level=3) gets zero VoI (and caution discount since cheap probe exists)
    fireball_act = ActionV2(kind="aoe", dest=(2, 2), target_uid=50, ability_idx=0, aoe_center=(7, 7))
    fb_voi = sr_board.compute_voi_bonus(fire_prober, fireball_act, target_uid=50, round_num=1)
    assert fb_voi <= 0.0, f"Expected <= 0.0 VoI for level-3 spell into unprobed SR, got {fb_voi}"

    # Test SR block event & damage multiplier update
    sr_board.observe_event(CombatEvent(round_num=1, kind="sr_block", actor_uid=3, target_uid=50, roll_total=14))
    assert sr_board.beliefs[50].sr_observed is True
    assert sr_board.beliefs[50].sr.lo == 15
    sr_mult, _ = sr_board.expected_damage_multiplier(50, "fire", is_spell=True, subject_to_sr=True, caster_cl=6)
    assert 0.05 <= sr_mult < 1.0, f"Expected reduced SR multiplier, got {sr_mult}"

    # Test DR material probe (+3.0)
    sr_board.observe_event(
        CombatEvent(round_num=1, kind="damage", actor_uid=2, target_uid=50, dmg_dealt=4, dmg_blocked=5, dmg_type="slashing")
    )
    assert sr_board.beliefs[50].dr_known and sr_board.beliefs[50].dr_est == 5
    silver_fighter = UnitV2(
        uid=4,
        team=0,
        spec=CreatureV2(
            name="Silver Paladin",
            cr=5.0,
            ctype="humanoid",
            size="Medium",
            footprint=1,
            hp=50,
            ac=20,
            touch_ac=11,
            fort=8,
            ref=4,
            will=6,
            cmd=19,
            init_mod=1,
            land_sq=4,
            fly_sq=0,
            reach_sq=1,
            melee_single=AttackSpec("Silver Longsword", 10, 9.5, "slashing", frozenset({"silver"})),
        ),
        x=6,
        y=7,
        hp=50,
    )
    # Tighten AC slightly so wide-AC bonus doesn't mix in, verifying DR probe +3.0 cleanly
    sr_board.beliefs[50].ac.set_exact(19, source="test")
    silver_act = ActionV2(kind="move_melee", dest=(6, 7), target_uid=50)
    dr_voi = sr_board.compute_voi_bonus(silver_fighter, silver_act, target_uid=50, round_num=2)
    assert abs(dr_voi - 3.0) < 1e-6, f"Expected +3.0 VoI for silver DR probe, got {dr_voi}"

    print("KNOWLEDGE ROLL & VOI PROBING PROOF: PASS")


if __name__ == "__main__":
    _run_self_tests()
