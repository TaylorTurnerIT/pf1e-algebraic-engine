"""Probabilistic PF1e Shadow Magic Disbelief & Toolbox Option-Value Engine.

Implements exact Pathfinder 1e Shadow Magic disbelief resolution:
- Core Rulebook (CRB) pp. 340-341: Shadow Conjuration (20%), Shadow Evocation (20%),
  Greater Shadow Conjuration (60%), Greater Shadow Evocation (60%), Shades (80%).
- Ultimate Magic (UM) p. 156: Solid Shadows (+20% reality, capped at 100%, +1 spell level slot).
- Note: `original_book_verified: false` (rules modeled from PRD/AoN-aligned PF1e mechanics).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class ShadowSpellSpec:
    """Canonical specification for a PF1e Shadow Conjuration / Shadow Evocation spell."""

    key: str
    name: str
    school_mimicked: str
    spell_level: int
    max_mimicked_level: int
    base_reality: float
    citation: str
    original_book_verified: bool = False


SHADOW_SPELLS: Dict[str, ShadowSpellSpec] = {
    "shadow_conjuration": ShadowSpellSpec(
        key="shadow_conjuration",
        name="Shadow Conjuration",
        school_mimicked="Conjuration (summoning/creation)",
        spell_level=4,
        max_mimicked_level=3,
        base_reality=0.20,
        citation="CRB p. 340",
        original_book_verified=False,
    ),
    "shadow_evocation": ShadowSpellSpec(
        key="shadow_evocation",
        name="Shadow Evocation",
        school_mimicked="Evocation",
        spell_level=5,
        max_mimicked_level=4,
        base_reality=0.20,
        citation="CRB p. 340-341",
        original_book_verified=False,
    ),
    "greater_shadow_conjuration": ShadowSpellSpec(
        key="greater_shadow_conjuration",
        name="Greater Shadow Conjuration",
        school_mimicked="Conjuration (summoning/creation)",
        spell_level=7,
        max_mimicked_level=6,
        base_reality=0.60,
        citation="CRB p. 340",
        original_book_verified=False,
    ),
    "greater_shadow_evocation": ShadowSpellSpec(
        key="greater_shadow_evocation",
        name="Greater Shadow Evocation",
        school_mimicked="Evocation",
        spell_level=8,
        max_mimicked_level=7,
        base_reality=0.60,
        citation="CRB p. 341",
        original_book_verified=False,
    ),
    "shades": ShadowSpellSpec(
        key="shades",
        name="Shades",
        school_mimicked="Conjuration (summoning/creation)",
        spell_level=9,
        max_mimicked_level=8,
        base_reality=0.80,
        citation="CRB p. 340",
        original_book_verified=False,
    ),
}


def clamp(val: float, lo: float, hi: float) -> float:
    """Clamp val into [lo, hi]."""
    return max(lo, min(hi, val))


def get_shadow_spell(spell_key: str) -> ShadowSpellSpec:
    """Look up a canonical shadow spell specification by key."""
    if spell_key not in SHADOW_SPELLS:
        raise ValueError(
            f"Unknown shadow spell {spell_key!r}. Valid keys: {sorted(SHADOW_SPELLS)}"
        )
    return SHADOW_SPELLS[spell_key]


def compute_shadow_dc(
    spell_key: str,
    caster_stat_mod: int,
    spell_focus_bonus: int = 0,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
) -> int:
    """Compute PF1e Will disbelief save DC (10 + base_spell_level + stat + focus)."""
    if dc_override is not None:
        return int(dc_override)
    spec = get_shadow_spell(spell_key)
    return 10 + spec.spell_level + int(caster_stat_mod) + int(spell_focus_bonus) + int(extra_dc_bonus)


def effective_reality_fraction(spell_key: str, solid_shadows: bool = False) -> float:
    """Return effective shadow reality fraction, accounting for Solid Shadows (+0.20, cap 1.0)."""
    spec = get_shadow_spell(spell_key)
    bonus = 0.20 if solid_shadows else 0.0
    return min(1.0, spec.base_reality + bonus)


_METAMAGIC_ROD_MAX_LEVEL = {
    "lesser": 3,
    "normal": 6,
    "greater": 9,
}


def resolve_effective_slot_level(
    spell_key: str,
    solid_shadows: bool = False,
    metamagic_reducer: int = 0,
    metamagic_rod: bool = False,
    metamagic_rod_tier: Optional[str] = None,
    metamagic_rod_charges: Optional[int] = None,
) -> Dict[str, Any]:
    """Resolve effective spell slot level and rod/reducer legality for Solid Shadows (UM p. 156).

    Enforces PF1e rod ceilings (Lesser <=3, Normal <=6, Greater <=9), >=1 charge,
    and trait reducer caps (<=2 for spells <=3rd level, <=1 for 4th-9th level).
    """
    spec = get_shadow_spell(spell_key)
    if int(metamagic_reducer) < 0:
        raise ValueError(f"metamagic_reducer must be nonnegative, got {metamagic_reducer!r}")
    max_trait_reducer = 2 if spec.spell_level <= 3 else 1
    legal = True
    blocked_reason: Optional[str] = None
    if int(metamagic_reducer) > max_trait_reducer:
        legal = False
        blocked_reason = f"metamagic_reducer_{metamagic_reducer}_exceeds_max_trait_cap_{max_trait_reducer}"
    if not solid_shadows:
        return {
            "effective_slot_level": spec.spell_level,
            "legal": legal,
            "blocked_reason": blocked_reason,
            "rod_applied": False,
        }
    rod_valid = False
    if metamagic_rod:
        tier_norm = str(metamagic_rod_tier).strip().lower() if metamagic_rod_tier is not None else ""
        tier_cap = _METAMAGIC_ROD_MAX_LEVEL.get(tier_norm, 0) if metamagic_rod_tier is not None else 9
        tier_ok = True if metamagic_rod_tier is None else (spec.spell_level <= tier_cap)
        charges_ok = True if metamagic_rod_charges is None else (int(metamagic_rod_charges) >= 1)
        if not charges_ok:
            legal = False
            blocked_reason = "metamagic_rod_no_charges"
        elif not tier_ok:
            legal = False
            blocked_reason = (
                f"metamagic_rod_tier_{tier_norm or 'unknown'}_max_{tier_cap}_below_spell_level_{spec.spell_level}"
            )
        else:
            rod_valid = True
    if rod_valid:
        slot_lvl = spec.spell_level
    else:
        # Round-10 (R10-07 #4): Wayang Spellhunter caps at <= 3rd-level spells (DEP p. 29);
        # 4th-9th level Shadow spells permit at most -1 from Magical Lineage.
        eff_reducer = min(int(metamagic_reducer), max_trait_reducer)
        adj = max(0, 1 - eff_reducer)
        slot_lvl = spec.spell_level + adj
    if slot_lvl > 9:
        legal = False
        if blocked_reason is None:
            blocked_reason = f"effective_slot_level_{slot_lvl}_exceeds_9_requires_reducer_or_rod"
    return {
        "effective_slot_level": slot_lvl,
        "legal": legal,
        "blocked_reason": blocked_reason,
        "rod_applied": rod_valid,
    }


def effective_slot_level(
    spell_key: str,
    solid_shadows: bool = False,
    metamagic_reducer: int = 0,
    metamagic_rod: bool = False,
    metamagic_rod_tier: Optional[str] = None,
    metamagic_rod_charges: Optional[int] = None,
    strict_rod: bool = True,
) -> int:
    """Return effective spell slot level (+1 for Solid Shadows metamagic, UM p. 156).

    When `metamagic_rod=True` and explicit `metamagic_rod_tier` or `metamagic_rod_charges`
    are supplied, enforces PF1e rod ceiling (Lesser <=3, Normal <=6, Greater <=9) and >=1 charge.
    With `strict_rod=True` (default), illegal rod tier or 0 charges raises `ValueError` instead of
    silently falling back to `+1`.
    """
    res = resolve_effective_slot_level(
        spell_key=spell_key,
        solid_shadows=solid_shadows,
        metamagic_reducer=metamagic_reducer,
        metamagic_rod=metamagic_rod,
        metamagic_rod_tier=metamagic_rod_tier,
        metamagic_rod_charges=metamagic_rod_charges,
    )
    if strict_rod and solid_shadows and metamagic_rod and not res["rod_applied"]:
        raise ValueError(str(res["blocked_reason"] or "illegal_metamagic_rod"))
    return int(res["effective_slot_level"])


def disbelief_probability(dc: int, target_will_mod: int) -> float:
    """Exact PF1e d20 Will disbelief save probability (nat 1 always fails, nat 20 always succeeds)."""
    return clamp((21.0 - (dc - target_will_mod)) / 20.0, 0.05, 0.95)


def _discrete_cvar_tail(outcomes: Sequence[Tuple[float, float]], alpha: float = 0.10) -> float:
    """Compute exact lower-tail CVaR_alpha for a discrete outcome distribution [(prob, value), ...]."""
    if alpha <= 0.0 or alpha > 1.0:
        raise ValueError(f"alpha must be in (0, 1], got {alpha}")
    ordered = sorted(outcomes, key=lambda pv: pv[1])
    remaining = alpha
    weighted_sum = 0.0
    for prob, val in ordered:
        if prob <= 0.0:
            continue
        take = min(remaining, prob)
        weighted_sum += take * val
        remaining -= take
        if remaining <= 1e-15:
            break
    return weighted_sum / alpha


def evaluate_shadow_cast(
    spell_key: str,
    target_will_mod: int,
    base_value: float = 1.0,
    caster_stat_mod: int = 6,
    spell_focus_bonus: int = 0,
    solid_shadows: bool = False,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
    secondary_save_fail_prob: float = 1.0,
    secondary_partial_mult: float = 0.5,
    mimicked_spell_level: Optional[int] = None,
    metamagic_reducer: int = 0,
    metamagic_rod: bool = False,
    metamagic_rod_tier: str = "greater",
    metamagic_rod_charges: int = 3,
    is_damaging: bool = True,
    is_object_target: bool = False,
    target_sr: int = 0,
    caster_level: int = 10,
    sr_penetration_bonus: int = 0,
) -> Dict[str, Any]:
    """Compute exact analytical distribution of a Shadow Magic cast against a single target.

    When `secondary_save_fail_prob == 1.0` (e.g. summons, walls, no-save spells),
    outcomes reduce to the exact two-point disbelief mixture:
      - Fail disbelief (1 - p_disbelieve): V
      - Succeed disbelief (p_disbelieve): disbelieved_mult * V

    CRB pp. 340-341:
      - Disbelieved nondamaging Shadow Evocation / Greater Shadow Evocation
        effects have 0% effect (`disbelieved_mult = 0.0`), whereas Shadow Conjuration /
        Greater Shadow Conjuration / Shades retain `r` reality scaling/chance.
      - Objects automatically succeed on their Will disbelief save (`p_disbelieve = 1.0`).
      - All Shadow Conjuration/Evocation/Shades spells have `SR: yes` (`sr_applies = True`),
        even when mimicking a spell that does not normally allow Spell Resistance.

    When a mimicked spell also allows a secondary save (e.g. Reflex half with
    `secondary_partial_mult=0.5`, or save-negates with `secondary_partial_mult=0.0`),
    both disbelief and the secondary save resolve independently per CRB pp. 340-341.
    """
    spec = get_shadow_spell(spell_key)
    dc = compute_shadow_dc(
        spell_key=spell_key,
        caster_stat_mod=caster_stat_mod,
        spell_focus_bonus=spell_focus_bonus,
        extra_dc_bonus=extra_dc_bonus,
        dc_override=dc_override,
    )
    # CRB pp. 340-341: Objects automatically disbelieve shadow spells (`p_disbelieve = 1.0`).
    p_disbelieve = (
        1.0
        if is_object_target
        else disbelief_probability(dc=dc, target_will_mod=target_will_mod)
    )
    r = effective_reality_fraction(spell_key=spell_key, solid_shadows=solid_shadows)
    # CRB p. 341: Nondamaging Shadow Evocation / Greater Shadow Evocation has 0% effect on disbelief.
    disbelieved_mult = (
        0.0
        if (not is_damaging and spec.key in ("shadow_evocation", "greater_shadow_evocation"))
        else r
    )
    # CRB pp. 340-341: Shadow spells ALWAYS allow Spell Resistance (`SR: yes`) even when mimicking SR: no.
    sr_applies = True
    sr_val = max(0, int(target_sr))
    sr_pass_prob = (
        1.0
        if sr_val <= 0
        else clamp((21.0 + int(caster_level) + int(sr_penetration_bonus) - sr_val) / 20.0, 0.0, 1.0)
    )
    slot_info = resolve_effective_slot_level(
        spell_key=spell_key,
        solid_shadows=solid_shadows,
        metamagic_reducer=metamagic_reducer,
        metamagic_rod=metamagic_rod,
        metamagic_rod_tier=metamagic_rod_tier,
        metamagic_rod_charges=metamagic_rod_charges,
    )
    slot_lvl = int(slot_info["effective_slot_level"])
    v = float(base_value)
    # Round-9 (R9-07 #5): Reject NaN, infinite, or negative base_value inputs
    if not math.isfinite(v) or v < 0.0:
        raise ValueError(f"base_value must be finite and nonnegative, got {base_value!r}")
    p_sec_fail = clamp(float(secondary_save_fail_prob), 0.0, 1.0)
    sec_part = clamp(float(secondary_partial_mult), 0.0, 1.0)

    legal = bool(slot_info["legal"])
    blocked_reason: Optional[str] = slot_info["blocked_reason"]
    if mimicked_spell_level is not None and (
        int(mimicked_spell_level) < 0 or int(mimicked_spell_level) > spec.max_mimicked_level
    ):
        legal = False
        blocked_reason = f"mimicked_spell_level_{mimicked_spell_level}_exceeds_cap_{spec.max_mimicked_level}"

    if not legal:
        expected_mult = 0.0
        expected_value = 0.0
        variance = 0.0
        std_dev = 0.0
        disbelieved_floor_value = 0.0
        cvar_tail_10pct = 0.0
        outcomes = [(1.0, 0.0)]
    elif abs(p_sec_fail - 1.0) < 1e-12 and sr_pass_prob >= 1.0 - 1e-12:
        expected_mult = (1.0 - p_disbelieve) + p_disbelieve * disbelieved_mult
        expected_value = expected_mult * v
        variance = p_disbelieve * (1.0 - p_disbelieve) * ((1.0 - disbelieved_mult) * v) ** 2
        std_dev = math.sqrt(max(0.0, variance))
        disbelieved_floor_value = disbelieved_mult * v
        if p_disbelieve >= 0.10:
            cvar_tail_10pct = disbelieved_mult * v
        else:
            cvar_tail_10pct = (p_disbelieve * disbelieved_mult * v + (0.10 - p_disbelieve) * v) / 0.10
        outcomes = [
            (1.0 - p_disbelieve, v),
            (p_disbelieve, disbelieved_mult * v),
        ]
    else:
        if abs(p_sec_fail - 1.0) < 1e-12:
            base_outcomes = [
                (1.0 - p_disbelieve, v),
                (p_disbelieve, disbelieved_mult * v),
            ]
        else:
            base_outcomes = [
                ((1.0 - p_disbelieve) * p_sec_fail, v),
                ((1.0 - p_disbelieve) * (1.0 - p_sec_fail), sec_part * v),
                (p_disbelieve * p_sec_fail, disbelieved_mult * v),
                (p_disbelieve * (1.0 - p_sec_fail), disbelieved_mult * sec_part * v),
            ]
        if sr_pass_prob < 1.0 - 1e-12:
            outcomes = [(1.0 - sr_pass_prob, 0.0)] + [
                (sr_pass_prob * p, val) for p, val in base_outcomes
            ]
        else:
            outcomes = base_outcomes
        expected_value = sum(p * val for p, val in outcomes)
        expected_mult = expected_value / v if v != 0.0 else 0.0
        variance = sum(p * (val - expected_value) ** 2 for p, val in outcomes)
        std_dev = math.sqrt(max(0.0, variance))
        disbelieved_floor_value = min((val for p, val in outcomes if p > 0.0), default=0.0)
        cvar_tail_10pct = _discrete_cvar_tail(outcomes, alpha=0.10)

    break_even_versatility_factor = (
        (1.0 / expected_mult) if expected_mult > 0.0 else float("inf")
    )

    return {
        "spell_key": spec.key,
        "spell_name": spec.name,
        "base_spell_level": spec.spell_level,
        "max_mimicked_level": spec.max_mimicked_level,
        "mimicked_spell_level": mimicked_spell_level,
        "effective_slot_level": slot_lvl,
        "requires_rod_or_reducer_above_9th": slot_lvl > 9,
        "legal": legal,
        "blocked_reason": blocked_reason,
        "solid_shadows": solid_shadows,
        "is_damaging": bool(is_damaging),
        "is_object_target": bool(is_object_target),
        "sr_applies": sr_applies,
        "target_sr": sr_val,
        "sr_pass_prob": sr_pass_prob,
        "base_reality": spec.base_reality,
        "effective_reality": r,
        "disbelieved_multiplier": disbelieved_mult,
        "dc": dc,
        "target_will_mod": target_will_mod,
        "p_disbelieve": p_disbelieve,
        "base_value": v,
        "secondary_save_fail_prob": p_sec_fail,
        "secondary_partial_mult": sec_part,
        "expected_multiplier": expected_mult,
        "expected_value": expected_value,
        "variance": variance,
        "std_dev": std_dev,
        "disbelieved_floor_value": disbelieved_floor_value,
        "cvar_tail_10pct": cvar_tail_10pct,
        "break_even_versatility_factor": break_even_versatility_factor,
        "outcomes": outcomes,
        "original_book_verified": False,
    }


def toolbox_expected_value(
    spell_key: str,
    target_will_mod: int,
    base_value: float = 1.0,
    k_tools: int = 6,
    p_single: float = 0.12,
    per_tool_probs: Optional[Sequence[float]] = None,
    caster_stat_mod: int = 6,
    spell_focus_bonus: int = 0,
    solid_shadows: bool = False,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
    secondary_save_fail_prob: float = 1.0,
    secondary_partial_mult: float = 0.5,
    metamagic_reducer: int = 0,
    metamagic_rod: bool = False,
    metamagic_rod_tier: str = "greater",
    metamagic_rod_charges: int = 3,
    is_damaging: bool = True,
    is_object_target: bool = False,
    target_sr: int = 0,
    caster_level: int = 10,
    sr_penetration_bonus: int = 0,
) -> Dict[str, Any]:
    """Model Shadow Magic's multi-spell toolbox option value vs one rigid spell slot.

    One Shadow spell slot covers `K` distinct situational/combat spells. Under
    independent situational triggers `[p_1, ..., p_K]`, applicability rises from
    `max(p_i)` (single rigid spell) to `1 - prod(1 - p_i)`, offsetting the
    disbelief reality discount whenever `p_applicable * E[M] > p_single`.
    """
    cast_res = evaluate_shadow_cast(
        spell_key=spell_key,
        target_will_mod=target_will_mod,
        base_value=base_value,
        caster_stat_mod=caster_stat_mod,
        spell_focus_bonus=spell_focus_bonus,
        solid_shadows=solid_shadows,
        extra_dc_bonus=extra_dc_bonus,
        dc_override=dc_override,
        secondary_save_fail_prob=secondary_save_fail_prob,
        secondary_partial_mult=secondary_partial_mult,
        metamagic_reducer=metamagic_reducer,
        metamagic_rod=metamagic_rod,
        metamagic_rod_tier=metamagic_rod_tier,
        metamagic_rod_charges=metamagic_rod_charges,
        is_damaging=is_damaging,
        is_object_target=is_object_target,
        target_sr=target_sr,
        caster_level=caster_level,
        sr_penetration_bonus=sr_penetration_bonus,
    )
    if per_tool_probs is not None:
        probs = [clamp(float(p), 0.0, 1.0) for p in per_tool_probs]
        k_eff = len(probs)
        p_single_ref = max(probs) if probs else 0.0
    else:
        if k_tools < 1:
            raise ValueError(f"k_tools must be >= 1, got {k_tools}")
        p_s = clamp(float(p_single), 0.0, 1.0)
        probs = [p_s] * k_tools
        k_eff = k_tools
        p_single_ref = p_s

    p_none = 1.0
    for p in probs:
        p_none *= 1.0 - p
    p_applicable_toolbox = 1.0 - p_none

    shadow_toolbox_ev = p_applicable_toolbox * cast_res["expected_value"]
    single_real_spell_ev = p_single_ref * float(base_value)
    versatility_lift = shadow_toolbox_ev - single_real_spell_ev
    versatility_ratio = (
        shadow_toolbox_ev / single_real_spell_ev if single_real_spell_ev > 0.0 else float("inf")
    )

    exp_mult = cast_res["expected_multiplier"]
    break_even_p_applicable = (
        p_single_ref / exp_mult if exp_mult > 0.0 else float("inf")
    )
    if 0.0 < p_single_ref < 1.0 and break_even_p_applicable < 1.0:
        if break_even_p_applicable <= p_single_ref:
            break_even_k = 1
        else:
            break_even_k = math.ceil(
                math.log(1.0 - break_even_p_applicable) / math.log(1.0 - p_single_ref)
            )
    elif break_even_p_applicable >= 1.0:
        break_even_k = None  # Cannot break even against a 100%-applicable single real spell
    else:
        break_even_k = 1

    return {
        "spell_key": spell_key,
        "legal": cast_res["legal"],
        "blocked_reason": cast_res["blocked_reason"],
        "solid_shadows": solid_shadows,
        "is_damaging": bool(is_damaging),
        "is_object_target": bool(is_object_target),
        "sr_applies": True,
        "target_sr": cast_res["target_sr"],
        "sr_pass_prob": cast_res["sr_pass_prob"],
        "k_tools": k_eff,
        "p_single_reference": p_single_ref,
        "p_applicable_toolbox": p_applicable_toolbox,
        "expected_multiplier": exp_mult,
        "shadow_per_cast_ev": cast_res["expected_value"],
        "toolbox_expected_value": shadow_toolbox_ev,
        "single_real_spell_ev": single_real_spell_ev,
        "versatility_net_lift": versatility_lift,
        "toolbox_vs_single_ratio": versatility_ratio,
        "break_even_versatility_factor": cast_res["break_even_versatility_factor"],
        "break_even_p_applicable": break_even_p_applicable,
        "break_even_k_tools": break_even_k,
        "original_book_verified": False,
    }


def evaluate_against_will_distribution(
    spell_key: str,
    will_mods: Sequence[int],
    base_value: float = 1.0,
    caster_stat_mod: int = 6,
    spell_focus_bonus: int = 0,
    solid_shadows: bool = False,
    metamagic_reducer: int = 0,
    metamagic_rod: bool = False,
    metamagic_rod_tier: str = "greater",
    metamagic_rod_charges: int = 3,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
    k_toolbox_examples: Sequence[int] = (4, 6, 8),
    p_single_ref: float = 0.12,
    is_damaging: bool = True,
    is_object_target: bool = False,
    target_sr: int = 0,
    caster_level: int = 10,
    sr_penetration_bonus: int = 0,
) -> Dict[str, Any]:
    """Evaluate a Shadow spell across an empirical vector of enemy Will save modifiers."""
    if not will_mods:
        raise ValueError("will_mods must be non-empty")

    n = len(will_mods)
    p_disbs: List[float] = []
    mults: List[float] = []
    evs: List[float] = []
    within_vars: List[float] = []
    cvars: List[float] = []

    legal_flag = True
    blocked_reason: Optional[str] = None
    for w in will_mods:
        res = evaluate_shadow_cast(
            spell_key=spell_key,
            target_will_mod=w,
            base_value=base_value,
            caster_stat_mod=caster_stat_mod,
            spell_focus_bonus=spell_focus_bonus,
            solid_shadows=solid_shadows,
            metamagic_reducer=metamagic_reducer,
            metamagic_rod=metamagic_rod,
            metamagic_rod_tier=metamagic_rod_tier,
            metamagic_rod_charges=metamagic_rod_charges,
            extra_dc_bonus=extra_dc_bonus,
            dc_override=dc_override,
            is_damaging=is_damaging,
            is_object_target=is_object_target,
            target_sr=target_sr,
            caster_level=caster_level,
            sr_penetration_bonus=sr_penetration_bonus,
        )
        legal_flag = legal_flag and bool(res.get("legal", True))
        if blocked_reason is None and res.get("blocked_reason") is not None:
            blocked_reason = res["blocked_reason"]
        p_disbs.append(res["p_disbelieve"])
        mults.append(res["expected_multiplier"])
        evs.append(res["expected_value"])
        within_vars.append(res["variance"])
        cvars.append(res["cvar_tail_10pct"])

    mean_p_disb = sum(p_disbs) / n
    mean_mult = sum(mults) / n
    mean_ev = sum(evs) / n
    # Law of total variance across uniform empirical pick from the AP enemy pool:
    # Var(X) = E[Var(X|W)] + Var(E[X|W])
    mean_within_var = sum(within_vars) / n
    between_var = sum((e - mean_ev) ** 2 for e in evs) / n
    total_var = mean_within_var + between_var
    mean_within_std = sum(math.sqrt(v) for v in within_vars) / n
    total_std = math.sqrt(max(0.0, total_var))
    mean_cvar = sum(cvars) / n

    break_even_factor = (1.0 / mean_mult) if mean_mult > 0.0 else float("inf")
    toolbox_examples: Dict[str, Dict[str, Any]] = {}
    for k in k_toolbox_examples:
        p_app = 1.0 - (1.0 - p_single_ref) ** k
        tb_ev = p_app * mean_ev
        single_ev = p_single_ref * float(base_value)
        toolbox_examples[f"K={k}"] = {
            "k_tools": k,
            "p_single": p_single_ref,
            "p_applicable_toolbox": round(p_app, 4),
            "toolbox_ev": round(tb_ev, 4),
            "single_real_spell_ev": round(single_ev, 4),
            "net_lift_vs_single": round(tb_ev - single_ev, 4),
            "ratio_vs_single": round(tb_ev / single_ev, 4) if single_ev > 0.0 else None,
        }

    spec = get_shadow_spell(spell_key)
    dc = compute_shadow_dc(
        spell_key=spell_key,
        caster_stat_mod=caster_stat_mod,
        spell_focus_bonus=spell_focus_bonus,
        extra_dc_bonus=extra_dc_bonus,
        dc_override=dc_override,
    )
    eff_reality = effective_reality_fraction(spell_key, solid_shadows=solid_shadows)
    slot_lvl = effective_slot_level(
        spell_key,
        solid_shadows=solid_shadows,
        metamagic_reducer=metamagic_reducer,
        metamagic_rod=metamagic_rod,
        metamagic_rod_tier=metamagic_rod_tier,
        metamagic_rod_charges=metamagic_rod_charges,
        strict_rod=False,
    )

    return {
        "spell_key": spell_key,
        "spell_name": spec.name + (" (Solid Shadows)" if solid_shadows else ""),
        "legal": legal_flag,
        "blocked_reason": blocked_reason,
        "base_spell_level": spec.spell_level,
        "effective_slot_level": slot_lvl,
        "requires_rod_or_reducer_above_9th": slot_lvl > 9,
        "solid_shadows": solid_shadows,
        "is_damaging": bool(is_damaging),
        "is_object_target": bool(is_object_target),
        "sr_applies": True,
        "target_sr": max(0, int(target_sr)),
        "effective_reality": eff_reality,
        "dc": dc,
        "n_statblocks": n,
        "mean_p_disbelieve": round(mean_p_disb, 4),
        "mean_effective_reality_multiplier": round(mean_mult, 4),
        "mean_expected_value": round(mean_ev, 4),
        "mean_within_encounter_std_dev": round(mean_within_std, 4),
        "total_mixture_std_dev": round(total_std, 4),
        "mean_cvar_tail_10pct": round(mean_cvar, 4),
        "break_even_toolbox_versatility_factor": round(break_even_factor, 4),
        "toolbox_examples_at_p_single_0_12": toolbox_examples,
        "original_book_verified": False,
    }


def simulate_shadow_trials(
    spell_key: str,
    target_will_mod: int,
    base_value: float = 1.0,
    caster_stat_mod: int = 6,
    spell_focus_bonus: int = 0,
    solid_shadows: bool = False,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
    secondary_save_fail_prob: float = 1.0,
    secondary_partial_mult: float = 0.5,
    metamagic_reducer: int = 0,
    metamagic_rod: bool = False,
    metamagic_rod_tier: str = "greater",
    metamagic_rod_charges: int = 3,
    is_damaging: bool = True,
    is_object_target: bool = False,
    target_sr: int = 0,
    caster_level: int = 10,
    sr_penetration_bonus: int = 0,
    n_trials: int = 100_000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Deterministic seeded Monte Carlo validator for exact PF1e Shadow Magic formulas."""
    if n_trials < 1:
        raise ValueError(f"n_trials must be >= 1, got {n_trials}")

    analytical = evaluate_shadow_cast(
        spell_key=spell_key,
        target_will_mod=target_will_mod,
        base_value=base_value,
        caster_stat_mod=caster_stat_mod,
        spell_focus_bonus=spell_focus_bonus,
        solid_shadows=solid_shadows,
        extra_dc_bonus=extra_dc_bonus,
        dc_override=dc_override,
        secondary_save_fail_prob=secondary_save_fail_prob,
        secondary_partial_mult=secondary_partial_mult,
        metamagic_reducer=metamagic_reducer,
        metamagic_rod=metamagic_rod,
        metamagic_rod_tier=metamagic_rod_tier,
        metamagic_rod_charges=metamagic_rod_charges,
        is_damaging=is_damaging,
        is_object_target=is_object_target,
        target_sr=target_sr,
        caster_level=caster_level,
        sr_penetration_bonus=sr_penetration_bonus,
    )
    if not analytical.get("legal", True):
        return {
            "n_trials": n_trials,
            "seed": seed,
            "analytical_p_disbelieve": analytical["p_disbelieve"],
            "empirical_p_disbelieve": 0.0,
            "p_disbelieve_abs_err": analytical["p_disbelieve"],
            "analytical_mean": 0.0,
            "empirical_mean": 0.0,
            "mean_abs_err": 0.0,
            "analytical_variance": 0.0,
            "empirical_variance": 0.0,
            "variance_abs_err": 0.0,
            "analytical_std_dev": 0.0,
            "empirical_std_dev": 0.0,
            "analytical_cvar_tail_10pct": 0.0,
            "empirical_cvar_tail_10pct": 0.0,
            "cvar_10pct_abs_err": 0.0,
            "legal": False,
        }

    rng = random.Random(seed)
    dc = analytical["dc"]
    r = analytical["disbelieved_multiplier"]
    v = float(base_value)
    p_sec_fail = analytical["secondary_save_fail_prob"]
    sec_part = analytical["secondary_partial_mult"]
    has_secondary = abs(p_sec_fail - 1.0) >= 1e-12
    sr_val = max(0, int(target_sr))

    disbelieved_count = 0
    total = 0.0
    total_sq = 0.0
    samples: List[float] = []

    for _ in range(n_trials):
        if sr_val > 0:
            sr_roll = rng.randint(1, 20)
            if (sr_roll + int(caster_level) + int(sr_penetration_bonus)) < sr_val:
                samples.append(0.0)
                if is_object_target:
                    disbelieved_count += 1
                else:
                    roll = rng.randint(1, 20)
                    if (roll == 20) or (roll != 1 and (roll + target_will_mod) >= dc):
                        disbelieved_count += 1
                continue
        if is_object_target:
            disbelieved = True
        else:
            roll = rng.randint(1, 20)
            # PF1e rule: nat 1 always fails, nat 20 always succeeds.
            disbelieved = (roll == 20) or (roll != 1 and (roll + target_will_mod) >= dc)
        if disbelieved:
            disbelieved_count += 1
        mult = r if disbelieved else 1.0
        if has_secondary and rng.random() >= p_sec_fail:
            mult *= sec_part
        val = mult * v
        total += val
        total_sq += val * val
        samples.append(val)

    emp_p_disb = disbelieved_count / n_trials
    emp_mean = total / n_trials
    emp_var = max(0.0, (total_sq / n_trials) - emp_mean * emp_mean)
    emp_std = math.sqrt(emp_var)

    samples.sort()
    tail_n = max(1, int(round(0.10 * n_trials)))
    emp_cvar_10 = sum(samples[:tail_n]) / tail_n

    return {
        "n_trials": n_trials,
        "seed": seed,
        "analytical_p_disbelieve": analytical["p_disbelieve"],
        "empirical_p_disbelieve": emp_p_disb,
        "p_disbelieve_abs_err": abs(emp_p_disb - analytical["p_disbelieve"]),
        "analytical_mean": analytical["expected_value"],
        "empirical_mean": emp_mean,
        "mean_abs_err": abs(emp_mean - analytical["expected_value"]),
        "analytical_variance": analytical["variance"],
        "empirical_variance": emp_var,
        "variance_abs_err": abs(emp_var - analytical["variance"]),
        "analytical_std_dev": analytical["std_dev"],
        "empirical_std_dev": emp_std,
        "analytical_cvar_tail_10pct": analytical["cvar_tail_10pct"],
        "empirical_cvar_tail_10pct": emp_cvar_10,
        "cvar_10pct_abs_err": abs(emp_cvar_10 - analytical["cvar_tail_10pct"]),
        "original_book_verified": False,
    }


if __name__ == "__main__":
    print("=== PF1e Shadow Magic Monte Carlo Convergence Self-Test ===")
    for sk, ss, sec_p in [
        ("shadow_conjuration", False, 1.0),
        ("shadow_evocation", True, 0.55),
        ("greater_shadow_conjuration", False, 1.0),
        ("greater_shadow_evocation", True, 0.60),
        ("shades", False, 1.0),
    ]:
        mc = simulate_shadow_trials(
            spell_key=sk,
            target_will_mod=11,
            base_value=45.0,
            caster_stat_mod=6,
            spell_focus_bonus=2,
            solid_shadows=ss,
            secondary_save_fail_prob=sec_p,
            secondary_partial_mult=0.5,
            n_trials=100_000,
            seed=2026,
        )
        print(
            f"  {sk:26s} | solid={str(ss):5s} | "
            f"p_disb={mc['analytical_p_disbelieve']:.3f}/{mc['empirical_p_disbelieve']:.3f} | "
            f"mean={mc['analytical_mean']:.3f}/{mc['empirical_mean']:.3f} | "
            f"std={mc['analytical_std_dev']:.3f}/{mc['empirical_std_dev']:.3f} | "
            f"cvar10={mc['analytical_cvar_tail_10pct']:.3f}/{mc['empirical_cvar_tail_10pct']:.3f}"
        )
        assert mc["mean_abs_err"] < 0.25
        assert mc["variance_abs_err"] < 2.5
    tb = toolbox_expected_value("shadow_conjuration", target_will_mod=9, base_value=1.0, k_tools=6, p_single=0.12)
    print(f"  Toolbox (K=6, p_single=0.12): p_app={tb['p_applicable_toolbox']:.3f}, TB_EV={tb['toolbox_expected_value']:.4f} vs Single={tb['single_real_spell_ev']:.4f}, break_even_K={tb['break_even_k_tools']}")
