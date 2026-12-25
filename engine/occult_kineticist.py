"""Tier 4 Runtime Mechanics Engine: Occult Psychic Magic & Kineticist Burn Algebra.

Implements exact PF1e Occult Adventures rules integrated with Tier 0
Specific-Overrides-General precedence (`engine/overrides.py`):
1. Psychic Magic Casting (`PsychicCastContext`, `resolve_psychic_cast`):
   - Replaces Verbal/Somatic with Thought/Emotion components (OA p. 144).
   - Ignores Arcane Spell Failure (armor) and `Silence`.
   - Emotion component blocked under fear or negative emotion effects.
   - Thought component adds +10 to all concentration DCs unless centered via move action.
   - Computes exact concentration/cast pass probability vs standard Arcane casters.
2. Kineticist Burn & Blast Algebra (`KineticistState`, `resolve_kinetic_blast`):
   - Exact max burn/round, daily burn cap, Infusion Specialization (infusion burn only),
     Gather Power (total blast burn), Composite Specialization (L16+), Elemental Overflow,
     unhealable nonlethal burn damage, and Physical vs Energy vs Composite DPR tradeoffs.

Note: `original_book_verified: false` (modeled from PRD/AoN-aligned PF1e rules).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from engine.overrides import (
    RuleOverrideEngine,
    ScopedRule,
    SpecificityTier,
    build_pf1e_default_override_engine,
)

ORIGINAL_BOOK_VERIFIED: bool = False

EMOTION_BLOCKING_CONDITIONS = frozenset(
    {
        "shaken",
        "frightened",
        "panicked",
        "cowering",
        "fear",
        "crushing_despair",
        "emotion_negative",
        "morale_negative",
    }
)

GATHER_POWER_REDUCTION: Dict[str, int] = {
    "none": 0,
    "move": 1,
    "full_round": 2,
    "full_plus_move": 3,
}

GATHER_POWER_BLASTS_PER_ROUND: Dict[str, float] = {
    "none": 1.0,
    "move": 1.0,
    "full_round": 0.5,
    "full_plus_move": 0.5,
}

_MAX_BURN_PER_ROUND_TABLE: Tuple[Tuple[int, int, int], ...] = (
    (1, 5, 1),
    (6, 8, 2),
    (9, 11, 3),
    (12, 14, 4),
    (15, 17, 5),
    (18, 19, 6),
    (20, 20, 7),
)


def register_occult_kineticist_overrides(eng: RuleOverrideEngine) -> RuleOverrideEngine:
    """Register Tier 0 Specific-Overrides-General rules for Psychic Magic and Kineticist."""
    # Psychic ignores Arcane Spell Failure (OA p. 144)
    eng.register(
        ScopedRule(
            rule_id="CRB_ARCANE_ARMOR_ASF_APPLIES",
            domain="caster_ignores_asf",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 151 (Arcane Spell Failure)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_PSYCHIC_IGNORES_ASF",
            domain="caster_ignores_asf",
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("tradition") == "psychic",
            value=True,
            citation="Occult Adventures p. 144 (Psychic Magic)",
        )
    )

    # Psychic Thought replaces Verbal -> ignores Silence (OA p. 144)
    eng.register(
        ScopedRule(
            rule_id="CRB_SILENCE_BLOCKS_VERBAL",
            domain="caster_ignores_silence",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 343 (Silence)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_PSYCHIC_THOUGHT_IGNORES_SILENCE",
            domain="caster_ignores_silence",
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("tradition") == "psychic",
            value=True,
            citation="Occult Adventures p. 144 (Thought Component)",
        )
    )

    # Psychic Emotion component blocked by fear / negative emotion (OA p. 144)
    eng.register(
        ScopedRule(
            rule_id="CRB_CASTING_ALLOWED_EMOTION_DEFAULT",
            domain="emotion_blocks_casting",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 206",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_PSYCHIC_EMOTION_BLOCKED_BY_FEAR_OR_NEGATIVE",
            domain="emotion_blocks_casting",
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: bool(
                ctx.get("tradition") == "psychic"
                and ctx.get("has_emotion_component", True)
                and ctx.get("has_negative_emotion", False)
            ),
            value=True,
            citation="Occult Adventures p. 144 (Emotion Component)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_EMOTION_IMMUNITY_BYPASSES_BLOCK",
            domain="emotion_blocks_casting",
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(ctx.get("has_emotion_immunity", False)),
            value=False,
            citation="Occult Adventures p. 144 / Emotion Immunity",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_LOGICAL_SPELL_REMOVES_EMOTION_COMPONENT",
            domain="emotion_blocks_casting",
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(
                ctx.get("tradition") == "psychic" and ctx.get("has_logical_spell", False)
            ),
            value=False,
            citation="Occult Adventures p. 128 (Logical Spell removes emotion components)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_HARMLESS_EMOTION_DOES_NOT_BLOCK",
            domain="emotion_blocks_casting",
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(
                ctx.get("tradition") == "psychic" and ctx.get("emotion_effect_harmless", False)
            ),
            value=False,
            citation="Occult Adventures p. 144 (Non-harmless emotion/fear effects only)",
        )
    )

    # Psychic Thought component +10 concentration DC penalty unless centered or Intuitive Spell (OA pp. 128, 144)
    eng.register(
        ScopedRule(
            rule_id="CRB_NO_THOUGHT_CONC_PENALTY",
            domain="thought_concentration_dc_penalty",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=0,
            citation="CRB p. 206",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_PSYCHIC_THOUGHT_PLUS_10_DC",
            domain="thought_concentration_dc_penalty",
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: bool(
                ctx.get("tradition") == "psychic"
                and ctx.get("has_thought_component", True)
                and not ctx.get("has_intuitive_spell", False)
            ),
            value=10,
            citation="Occult Adventures p. 144 (Thought Component)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_INTUITIVE_SPELL_REMOVES_THOUGHT_PENALTY",
            domain="thought_concentration_dc_penalty",
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(
                ctx.get("tradition") == "psychic" and ctx.get("has_intuitive_spell", False)
            ),
            value=0,
            citation="Occult Adventures p. 128 (Intuitive Spell removes thought components)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_CENTER_SELF_REMOVES_THOUGHT_PENALTY",
            domain="thought_concentration_dc_penalty",
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: bool(
                ctx.get("tradition") == "psychic" and ctx.get("centered", False)
            ),
            value=0,
            citation="Occult Adventures p. 144 (Center Self move action)",
        )
    )

    # Kineticist Burn is explicitly unhealable nonlethal damage until 8h rest (OA p. 10)
    eng.register(
        ScopedRule(
            rule_id="CRB_NONLETHAL_HEALABLE_DEFAULT",
            domain="burn_nonlethal_healable",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=True,
            citation="CRB p. 191",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_KINETICIST_BURN_UNHEALABLE_UNTIL_REST",
            domain="burn_nonlethal_healable",
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: bool(ctx.get("is_kineticist_burn", False)),
            value=False,
            citation="Occult Adventures p. 10 (Burn)",
        )
    )
    return eng


OCCULT_OVERRIDE_ENGINE = register_occult_kineticist_overrides(
    build_pf1e_default_override_engine()
)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _concentration_pass_prob(conc_bonus: int, dc: int) -> float:
    """Exact PF1e d20 concentration check probability (1d20 + bonus >= DC; no nat 1/20 rule)."""
    return _clamp((21.0 + float(conc_bonus) - float(dc)) / 20.0, 0.0, 1.0)


# ---------------------------------------------------------------------------
# 1. Psychic Magic Casting Engine (Occult Adventures p. 144)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PsychicCastContext:
    """Input context for resolving Psychic vs Arcane spellcasting under disruption."""

    spell_level: int = 1
    caster_level: int = 5
    casting_stat_mod: int = 4
    centered: bool = False
    has_thought_component: bool = True
    has_emotion_component: bool = True
    armor_asf_pct: float = 0.0
    in_silence: bool = False
    cast_defensively: bool = False
    grappled: bool = False
    grappler_cmd: int = 18
    active_conditions: Tuple[str, ...] = ()
    extra_concentration_bonus: int = 0
    disruption_dc_override: Optional[int] = None
    has_logical_spell: bool = False
    has_intuitive_spell: bool = False
    has_emotion_immunity: bool = False
    emotion_effect_harmless: bool = False
    harmless_conditions: Tuple[str, ...] = ()


@dataclass(frozen=True)
class PsychicCastResolution:
    """Resolved spellcasting legality, DC adjustments, and exact cast success probability."""

    tradition: str
    can_cast: bool
    blocked_reason: Optional[str]
    ignores_asf: bool
    ignores_silence: bool
    effective_asf_pct: float
    thought_dc_penalty: int
    concentration_check_needed: bool
    concentration_dc: int
    concentration_bonus: int
    concentration_pass_prob: float
    overall_cast_success_prob: float
    move_action_consumed: bool
    citations: Tuple[str, ...]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED


def _base_concentration_dc(ctx: PsychicCastContext) -> Tuple[bool, int]:
    """Compute base PF1e concentration DC before Thought component adjustment."""
    if ctx.disruption_dc_override is not None:
        return True, int(ctx.disruption_dc_override)
    dcs: List[int] = []
    if ctx.cast_defensively:
        dcs.append(15 + 2 * ctx.spell_level)
    if ctx.grappled:
        dcs.append(10 + ctx.grappler_cmd + ctx.spell_level)
    if not dcs:
        return False, 0
    return True, max(dcs)


def resolve_psychic_cast(
    ctx: PsychicCastContext,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> PsychicCastResolution:
    """Resolve a Psychic spell cast under Occult Adventures p. 144 & Tier 0 overrides."""
    eng = override_engine or OCCULT_OVERRIDE_ENGINE
    harmless_set = {c.lower().strip() for c in ctx.harmless_conditions}
    conds = {
        c.lower().strip()
        for c in ctx.active_conditions
        if c.lower().strip() not in harmless_set and "harmless" not in c.lower()
    }
    blocking_found = sorted(conds & EMOTION_BLOCKING_CONDITIONS)

    rule_ctx: Dict[str, Any] = {
        "tradition": "psychic",
        "has_thought_component": ctx.has_thought_component,
        "has_emotion_component": ctx.has_emotion_component,
        "has_negative_emotion": bool(blocking_found),
        "has_emotion_immunity": ctx.has_emotion_immunity,
        "has_logical_spell": ctx.has_logical_spell,
        "has_intuitive_spell": ctx.has_intuitive_spell,
        "emotion_effect_harmless": ctx.emotion_effect_harmless,
        "centered": ctx.centered,
    }

    ignores_asf_res = eng.resolve("caster_ignores_asf", rule_ctx)
    ignores_sil_res = eng.resolve("caster_ignores_silence", rule_ctx)
    emotion_blk_res = eng.resolve("emotion_blocks_casting", rule_ctx)
    thought_pen_res = eng.resolve("thought_concentration_dc_penalty", rule_ctx)

    ignores_asf = bool(ignores_asf_res.value)
    ignores_silence = bool(ignores_sil_res.value)
    emotion_blocked = bool(emotion_blk_res.value)
    thought_dc_penalty = int(thought_pen_res.value or 0)

    citations = tuple(
        dict.fromkeys(
            list(ignores_asf_res.citations)
            + list(ignores_sil_res.citations)
            + list(emotion_blk_res.citations)
            + list(thought_pen_res.citations)
        )
    )

    if emotion_blocked:
        return PsychicCastResolution(
            tradition="psychic",
            can_cast=False,
            blocked_reason=f"emotion_component_blocked:{','.join(blocking_found)}",
            ignores_asf=ignores_asf,
            ignores_silence=ignores_silence,
            effective_asf_pct=0.0 if ignores_asf else ctx.armor_asf_pct,
            thought_dc_penalty=thought_dc_penalty,
            concentration_check_needed=False,
            concentration_dc=0,
            concentration_bonus=ctx.caster_level + ctx.casting_stat_mod + ctx.extra_concentration_bonus,
            concentration_pass_prob=0.0,
            overall_cast_success_prob=0.0,
            move_action_consumed=ctx.centered,
            citations=citations,
        )

    eff_asf = 0.0 if ignores_asf else _clamp(ctx.armor_asf_pct, 0.0, 100.0)
    conc_needed, base_dc = _base_concentration_dc(ctx)
    conc_dc = (base_dc + thought_dc_penalty) if conc_needed else 0
    conc_bonus = ctx.caster_level + ctx.casting_stat_mod + ctx.extra_concentration_bonus
    conc_prob = _concentration_pass_prob(conc_bonus, conc_dc) if conc_needed else 1.0
    overall_prob = round(conc_prob * (1.0 - eff_asf / 100.0), 6)

    return PsychicCastResolution(
        tradition="psychic",
        can_cast=True,
        blocked_reason=None,
        ignores_asf=ignores_asf,
        ignores_silence=ignores_silence,
        effective_asf_pct=eff_asf,
        thought_dc_penalty=thought_dc_penalty,
        concentration_check_needed=conc_needed,
        concentration_dc=conc_dc,
        concentration_bonus=conc_bonus,
        concentration_pass_prob=round(conc_prob, 6),
        overall_cast_success_prob=overall_prob,
        move_action_consumed=ctx.centered,
        citations=citations,
    )


def resolve_arcane_cast(
    ctx: PsychicCastContext,
    has_verbal: bool = True,
    has_somatic: bool = True,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> PsychicCastResolution:
    """Resolve a standard Arcane spell cast under the same disruption context for comparison."""
    eng = override_engine or OCCULT_OVERRIDE_ENGINE
    rule_ctx: Dict[str, Any] = {"tradition": "arcane"}
    ignores_asf = bool(eng.resolve("caster_ignores_asf", rule_ctx).value)
    ignores_silence = bool(eng.resolve("caster_ignores_silence", rule_ctx).value)

    conc_bonus = ctx.caster_level + ctx.casting_stat_mod + ctx.extra_concentration_bonus
    if ctx.in_silence and has_verbal and not ignores_silence:
        return PsychicCastResolution(
            tradition="arcane",
            can_cast=False,
            blocked_reason="silence_blocks_verbal_component",
            ignores_asf=ignores_asf,
            ignores_silence=ignores_silence,
            effective_asf_pct=ctx.armor_asf_pct if has_somatic else 0.0,
            thought_dc_penalty=0,
            concentration_check_needed=False,
            concentration_dc=0,
            concentration_bonus=conc_bonus,
            concentration_pass_prob=0.0,
            overall_cast_success_prob=0.0,
            move_action_consumed=False,
            citations=("CRB p. 343 (Silence)",),
        )

    eff_asf = (
        0.0
        if (ignores_asf or not has_somatic)
        else _clamp(ctx.armor_asf_pct, 0.0, 100.0)
    )
    conc_needed, conc_dc = _base_concentration_dc(ctx)
    conc_prob = _concentration_pass_prob(conc_bonus, conc_dc) if conc_needed else 1.0
    overall_prob = round(conc_prob * (1.0 - eff_asf / 100.0), 6)

    return PsychicCastResolution(
        tradition="arcane",
        can_cast=True,
        blocked_reason=None,
        ignores_asf=ignores_asf,
        ignores_silence=ignores_silence,
        effective_asf_pct=eff_asf,
        thought_dc_penalty=0,
        concentration_check_needed=conc_needed,
        concentration_dc=conc_dc,
        concentration_bonus=conc_bonus,
        concentration_pass_prob=round(conc_prob, 6),
        overall_cast_success_prob=overall_prob,
        move_action_consumed=False,
        citations=("CRB pp. 151, 206",),
    )


def compare_psychic_vs_arcane_matrix(
    caster_level: int = 7,
    casting_stat_mod: int = 5,
    spell_level: int = 3,
    grappler_cmd: int = 20,
    armor_asf_pct: float = 35.0,
) -> List[Dict[str, Any]]:
    """Evaluate Arcane vs Psychic (uncentered & centered) across Normal + 5 disruption states."""
    scenarios: List[Tuple[str, Dict[str, Any]]] = [
        ("Normal", {}),
        ("Cast Defensively", {"cast_defensively": True}),
        ("Grappled", {"grappled": True, "grappler_cmd": grappler_cmd}),
        ("Silenced", {"in_silence": True}),
        ("Shaken", {"active_conditions": ("shaken",)}),
        ("Heavy Armor (35% ASF)", {"armor_asf_pct": armor_asf_pct}),
    ]
    rows: List[Dict[str, Any]] = []
    for label, overrides in scenarios:
        base_kw: Dict[str, Any] = {
            "spell_level": spell_level,
            "caster_level": caster_level,
            "casting_stat_mod": casting_stat_mod,
            **overrides,
        }
        arc = resolve_arcane_cast(PsychicCastContext(**base_kw))
        psy_uncentered = resolve_psychic_cast(PsychicCastContext(centered=False, **base_kw))
        psy_centered = resolve_psychic_cast(PsychicCastContext(centered=True, **base_kw))
        rows.append(
            {
                "state": label,
                "arcane": {
                    "can_cast": arc.can_cast,
                    "blocked_reason": arc.blocked_reason,
                    "concentration_dc": arc.concentration_dc,
                    "effective_asf_pct": arc.effective_asf_pct,
                    "success_prob": arc.overall_cast_success_prob,
                },
                "psychic_uncentered": {
                    "can_cast": psy_uncentered.can_cast,
                    "blocked_reason": psy_uncentered.blocked_reason,
                    "concentration_dc": psy_uncentered.concentration_dc,
                    "effective_asf_pct": psy_uncentered.effective_asf_pct,
                    "success_prob": psy_uncentered.overall_cast_success_prob,
                },
                "psychic_centered": {
                    "can_cast": psy_centered.can_cast,
                    "blocked_reason": psy_centered.blocked_reason,
                    "concentration_dc": psy_centered.concentration_dc,
                    "effective_asf_pct": psy_centered.effective_asf_pct,
                    "success_prob": psy_centered.overall_cast_success_prob,
                    "move_action_consumed": psy_centered.move_action_consumed,
                },
                "delta_centered_vs_arcane": round(
                    psy_centered.overall_cast_success_prob - arc.overall_cast_success_prob,
                    6,
                ),
                "delta_uncentered_vs_arcane": round(
                    psy_uncentered.overall_cast_success_prob - arc.overall_cast_success_prob,
                    6,
                ),
            }
        )
    return rows


# ---------------------------------------------------------------------------
# 2. Kineticist Burn & Blast Algebra (Occult Adventures pp. 10-15)
# ---------------------------------------------------------------------------


def max_burn_per_round(level: int) -> int:
    """Exact PF1e max burn accepted per round by Kineticist level (OA p. 10)."""
    if level < 1 or level > 20:
        raise ValueError(f"Kineticist level must be in 1..20, got {level}")
    for lo, hi, cap in _MAX_BURN_PER_ROUND_TABLE:
        if lo <= level <= hi:
            return cap
    raise ValueError(f"Unhandled level {level}")


def daily_burn_cap(con_mod: int) -> int:
    """Exact PF1e daily burn limit: max(0, 3 + Con mod) (OA p. 11; negative Con reduces cap)."""
    return max(0, 3 + int(con_mod))


def infusion_specialization(level: int) -> int:
    """Exact Infusion Specialization burn reduction (OA p. 12): 0 (<L5), 1+(L-5)//3 (L5..20, cap 6)."""
    if level < 1:
        raise ValueError(f"Kineticist level must be >= 1, got {level}")
    if level < 5:
        return 0
    return min(6, 1 + (level - 5) // 3)


def composite_specialization_reduction(level: int, is_composite: bool) -> int:
    """At L16+, Composite Specialization reduces composite blast burn cost by 1 (OA p. 13)."""
    return 1 if (is_composite and level >= 16) else 0


GATHER_POWER_MODE_ALIASES: Dict[str, str] = {
    "none": "none",
    "move": "move",
    "move_action": "move",
    "full_round": "full_round",
    "full_round_action": "full_round",
    "full_plus_move": "full_plus_move",
    "full_round_plus_move": "full_plus_move",
}


def normalize_gather_mode(mode: str) -> str:
    """Canonicalize Gather Power mode aliases to GATHER_POWER_REDUCTION / GATHER_POWER_BLASTS_PER_ROUND keys."""
    raw = (mode or "none").strip().lower()
    if raw not in GATHER_POWER_MODE_ALIASES:
        raise ValueError(
            f"Unknown gather mode {mode!r}. Expected one of {sorted(GATHER_POWER_MODE_ALIASES)}"
        )
    return GATHER_POWER_MODE_ALIASES[raw]


GATHER_POWER_SUPERCHARGE_REDUCTION: Dict[str, int] = {
    "none": 0,
    "move": 2,
    "full_round": 3,
    "full_plus_move": 5,
}


def gather_power_reduction(mode: str, level: int = 1) -> int:
    """Gather Power total burn reduction (OA p. 10-11):
    L1-10: none=0, move=1, full_round=2, full_plus_move=3.
    L11+ (Supercharge): none=0, move=2, full_round=3, full_plus_move=5.
    """
    canon = normalize_gather_mode(mode)
    if int(level) >= 11:
        return GATHER_POWER_SUPERCHARGE_REDUCTION[canon]
    return GATHER_POWER_REDUCTION[canon]


def elemental_overflow(level: int, total_burn: int) -> Dict[str, Any]:
    """Exact PF1e Elemental Overflow bonuses (OA p. 12).

    - L3+: attack_bonus = min(total_burn, level // 3), damage_bonus = 2 * attack_bonus,
      fortification_chance_pct = min(100, 5 * total_burn) (crit/sneak negation).
    - Physical stat size bonuses:
      * L6+ & burn >= 3: (+2, +2)
      * L11+ & burn >= 5: (+4, +2, +2)
      * L16+ & burn >= 7: (+6, +4, +2)
    """
    if level < 3 or total_burn <= 0:
        return {
            "active": False,
            "attack_bonus": 0,
            "damage_bonus": 0,
            "fortification_chance_pct": 0,
            "stat_bonuses_sorted": (),
            "primary_stat_bonus": 0,
            "secondary_stat_bonus": 0,
            "tertiary_stat_bonus": 0,
        }
    atk = min(int(total_burn), level // 3)
    dmg = 2 * atk
    fort_pct = min(100, 5 * int(total_burn))
    if level >= 16 and total_burn >= 7:
        stats: Tuple[int, ...] = (6, 4, 2)
    elif level >= 11 and total_burn >= 5:
        stats = (4, 2, 2)
    elif level >= 6 and total_burn >= 3:
        stats = (2, 2)
    else:
        stats = ()
    return {
        "active": True,
        "attack_bonus": atk,
        "damage_bonus": dmg,
        "fortification_chance_pct": fort_pct,
        "stat_bonuses_sorted": stats,
        "primary_stat_bonus": stats[0] if len(stats) > 0 else 0,
        "secondary_stat_bonus": stats[1] if len(stats) > 1 else 0,
        "tertiary_stat_bonus": stats[2] if len(stats) > 2 else 0,
    }


@dataclass(frozen=True)
class KineticistState:
    """State and blast configuration for a PF1e Kineticist."""

    level: int
    con_mod: int
    dex_mod: int
    current_burn: int = 0
    max_hp: Optional[float] = None
    attack_misc_bonus: int = 0
    sr_penetration_bonus: int = 0
    is_composite: bool = False
    blast_kind: str = "physical"  # "physical" | "energy"
    raw_infusion_burn: int = 0
    raw_metakinesis_burn: int = 0
    raw_composite_burn: Optional[int] = None
    gather_mode: str = "none"
    hands_free: bool = True
    free_hands: int = 2
    used_move_action_this_turn: bool = False
    damage_multiplier: float = 1.0
    character_level: Optional[int] = None
    internal_buffer_spent: int = 0
    immune_nonlethal: bool = False
    current_hp: Optional[float] = None
    temp_hp: float = 0.0
    existing_nonlethal: float = 0.0


def unhealable_burn_floor(burn_points: int, character_level: int) -> int:
    """Occult Adventures p. 10: Burn nonlethal damage (`burn * char_level`) cannot be healed until 8h rest."""
    return max(0, int(burn_points)) * max(1, int(character_level))


def apply_nonlethal_healing(
    current_nonlethal: int,
    heal_amount: int,
    *,
    burn_points: int = 0,
    character_level: int = 1,
    is_full_8h_rest: bool = False,
) -> int:
    """Apply healing to nonlethal damage while enforcing the OA p. 10 unhealable Burn floor (`nl_after >= burn * char_level`)."""
    cur = max(0, int(current_nonlethal))
    amt = max(0, int(heal_amount))
    if is_full_8h_rest:
        return max(0, cur - amt)
    floor_nl = unhealable_burn_floor(burn_points, character_level)
    effective_floor = min(cur, floor_nl)
    return max(effective_floor, cur - amt)


def is_burn_ko(nonlethal_total: float, current_hp: float, temp_hp: float = 0.0) -> bool:
    """CRB pp. 190-191: Unconscious from nonlethal damage iff `nonlethal_total > current_hp + temp_hp`."""
    return float(nonlethal_total) > (float(current_hp) + max(0.0, float(temp_hp)))


def internal_buffer_cap(kineticist_level: int) -> int:
    """Occult Adventures p. 13 / Tier4Systems.lean: Internal Buffer max points (1 at L6, 2 at L11, 3 at L16)."""
    if kineticist_level < 6:
        return 0
    if kineticist_level < 11:
        return 1
    if kineticist_level < 16:
        return 2
    return 3


@dataclass(frozen=True)
class KineticBlastResolution:
    """Resolved burn accounting, Elemental Overflow, HP impact, and expected DPR."""

    can_use_blast: bool
    blocked_reason: Optional[str]
    blast_kind: str
    is_composite: bool
    targets_touch_ac: bool
    subject_to_sr: bool
    dice_count: int
    flat_damage: int
    overflow_attack_bonus: int
    overflow_damage_bonus: int
    overflow_stat_bonuses: Tuple[int, ...]
    raw_infusion_burn: int
    infusion_specialization_reduction: int
    infusion_burn_after_spec: int
    raw_metakinesis_burn: int
    raw_composite_burn: int
    composite_specialization_reduction: int
    gather_power_reduction: int
    net_burn: int
    total_burn_after: int
    max_burn_per_round: int
    daily_burn_cap: int
    unhealable_nonlethal_damage: int
    max_hp: float
    remaining_effective_hp: float
    effective_hp_ratio: float
    attack_bonus: int
    hit_prob: float
    crit_prob: float
    sr_pass_prob: float
    expected_single_blast_damage: float
    blasts_per_round: float
    expected_dpr: float
    overflow_fortification_chance_pct: int = 0
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED


def _d20_attack_probs(attack_bonus: int, target_ac: int, crit_min: int = 20) -> Tuple[float, float]:
    """Exact PF1e d20 hit and confirmed crit probability (nat 1 misses, nat 20 hits/threatens)."""
    needed = target_ac - attack_bonus
    hit_count = 0
    threat_count = 0
    for r in range(1, 21):
        hits = r == 20 or (r >= 2 and r >= needed)
        if hits:
            hit_count += 1
            if r >= crit_min:
                threat_count += 1
    hit_prob = hit_count / 20.0
    threat_prob = threat_count / 20.0
    confirmed_crit_prob = threat_prob * hit_prob
    return hit_prob, confirmed_crit_prob


def resolve_kinetic_blast(
    state: KineticistState,
    target_full_ac: int = 20,
    target_touch_ac: int = 12,
    target_sr: int = 0,
) -> KineticBlastResolution:
    """Resolve Kineticist blast burn algebra, Elemental Overflow, HP penalty, and DPR."""
    if state.blast_kind not in ("physical", "energy"):
        raise ValueError(f"blast_kind must be 'physical' or 'energy', got {state.blast_kind!r}")
    if state.level < 1 or state.level > 20:
        raise ValueError(f"level must be in 1..20, got {state.level}")
    if state.character_level is not None and int(state.character_level) < state.level:
        raise ValueError(f"character_level ({state.character_level}) cannot be lower than kineticist level ({state.level})")

    round_cap = max_burn_per_round(state.level)
    day_cap = daily_burn_cap(state.con_mod)

    inf_spec = infusion_specialization(state.level)
    inf_after_spec = max(0, state.raw_infusion_burn - inf_spec)

    raw_comp = (2 if state.is_composite else 0) if state.raw_composite_burn is None else state.raw_composite_burn
    comp_spec = composite_specialization_reduction(state.level, state.is_composite)
    comp_after_spec = max(0, raw_comp - comp_spec)

    blocked_reason: Optional[str] = None
    canon_gather = normalize_gather_mode(state.gather_mode)
    if canon_gather != "none" and ((not state.hands_free) or int(state.free_hands) < 2):
        blocked_reason = "gather_power_requires_both_hands_free"
        gather_red = 0
    elif canon_gather in ("move", "full_round", "full_plus_move") and state.used_move_action_this_turn:
        blocked_reason = f"gather_power_{canon_gather}_conflicts_with_move_action"
        gather_red = 0
    else:
        gather_red = gather_power_reduction(canon_gather, level=state.level)
    # Exact PF1e distinction: Infusion Specialization reduces ONLY infusion burn;
    # Gather Power + legal Internal Buffer (OA p. 11: max 1 point per wild talent) reduce total blast burn.
    buf_cap = internal_buffer_cap(state.level)
    buf_spent = int(state.internal_buffer_spent)
    if buf_spent < 0 or buf_spent > buf_cap:
        if blocked_reason is None:
            blocked_reason = f"internal_buffer_exceeds_cap:{buf_spent}>{buf_cap}"
        buf_effective = 0
    elif buf_spent > 1:
        if blocked_reason is None:
            blocked_reason = f"internal_buffer_exceeds_per_talent_limit:{buf_spent}>1"
        buf_effective = 0
    else:
        buf_effective = buf_spent
    net_burn = max(0, inf_after_spec + state.raw_metakinesis_burn + comp_after_spec - gather_red - buf_effective)
    total_burn_after = state.current_burn + net_burn

    if blocked_reason is None:
        if state.immune_nonlethal and net_burn > 0:
            blocked_reason = "immune_nonlethal_cannot_accept_burn"
        elif net_burn > round_cap:
            blocked_reason = f"exceeds_max_burn_per_round:{net_burn}>{round_cap}"
        elif total_burn_after > day_cap:
            blocked_reason = f"exceeds_daily_burn_cap:{total_burn_after}>{day_cap}"
    can_use = blocked_reason is None

    overflow_burn = total_burn_after if can_use else state.current_burn
    ov = elemental_overflow(state.level, overflow_burn)

    # Effective Con/Dex boost from Elemental Overflow (assume primary -> Con, secondary -> Dex)
    ov_con_mod = ov["primary_stat_bonus"] // 2
    ov_dex_mod = ov["secondary_stat_bonus"] // 2
    eff_con_mod = state.con_mod + ov_con_mod
    eff_dex_mod = state.dex_mod + ov_dex_mod

    # Unhealable nonlethal damage = character_level * total_burn (OA p. 10-11)
    eff_char_level = int(state.character_level) if state.character_level is not None else state.level
    unhealable_nl = unhealable_burn_floor(total_burn_after if can_use else state.current_burn, eff_char_level)
    # Round-9 (R9-10 #2): Fallback max HP estimate uses character_level (matching burn nonlethal scaling)
    base_max_hp = (
        float(state.max_hp)
        if state.max_hp is not None
        else (8.0 + 4.5 * max(0, eff_char_level - 1) + eff_char_level * state.con_mod)
    )
    # Note: overflow Con increases current/max HP too, while nonlethal subtracts against current_hp + temp_hp
    max_hp_with_ov = base_max_hp + eff_char_level * ov_con_mod
    if state.current_hp is not None:
        ov_before = elemental_overflow(state.level, state.current_burn)
        delta_ov_con_mod = max(0, ov_con_mod - (ov_before["primary_stat_bonus"] // 2))
        eff_current_hp = float(state.current_hp) + eff_char_level * delta_ov_con_mod
    else:
        eff_current_hp = max_hp_with_ov
    eff_temp_hp = max(0.0, float(state.temp_hp))
    nl_total = float(unhealable_nl) + max(0.0, float(state.existing_nonlethal))
    rem_hp = (eff_current_hp + eff_temp_hp) - nl_total
    hp_ratio = round(rem_hp / max(1.0, max_hp_with_ov), 4)
    # CRB pp. 190-191 & Tier5Unified.lean:99: nonlethal == current_hp + temp_hp is staggered (legal);
    # strictly nl_total > current_hp + temp_hp knocks the kineticist unconscious and blocks the blast!
    if is_burn_ko(nl_total, eff_current_hp, eff_temp_hp):
        can_use = False
        if blocked_reason is None:
            blocked_reason = f"burn_nonlethal_ko:{nl_total}>{eff_current_hp + eff_temp_hp}"

    # Base blast dice & flat bonus
    base_dice = (state.level + 1) // 2
    dice_count = 2 * base_dice if state.is_composite else base_dice
    targets_touch = state.blast_kind == "energy"
    subject_to_sr = state.blast_kind == "energy"

    if state.blast_kind == "physical":
        flat_base = dice_count + eff_con_mod
    else:
        flat_base = eff_con_mod // 2
    flat_total = flat_base + ov["damage_bonus"]

    # Attack bonus: 3/4 BAB + Dex + Elemental Overflow + misc
    bab = (state.level * 3) // 4
    atk_bonus = bab + eff_dex_mod + ov["attack_bonus"] + state.attack_misc_bonus
    target_ac = target_touch_ac if targets_touch else target_full_ac
    hit_prob, crit_prob = _d20_attack_probs(atk_bonus, target_ac, crit_min=20)

    if subject_to_sr and target_sr > 0:
        sr_bonus = state.level + state.sr_penetration_bonus
        # Caster level check: 1d20 + CL >= SR (no nat 1/20 auto rule)
        sr_pass_prob = _clamp((21.0 + sr_bonus - target_sr) / 20.0, 0.0, 1.0)
    else:
        sr_pass_prob = 1.0

    avg_base_hit = (3.5 * dice_count + flat_total) * state.damage_multiplier
    # Crit multiplies blast damage x2 (Empower 1.5x is not multiplied on crit in PF1e; base multiplies)
    expected_single = (hit_prob * avg_base_hit + crit_prob * (3.5 * dice_count + flat_total)) * sr_pass_prob
    blasts_per_round = GATHER_POWER_BLASTS_PER_ROUND[canon_gather]
    expected_dpr = expected_single * blasts_per_round

    if not can_use:
        expected_single = 0.0
        expected_dpr = 0.0

    return KineticBlastResolution(
        can_use_blast=can_use,
        blocked_reason=blocked_reason,
        blast_kind=state.blast_kind,
        is_composite=state.is_composite,
        targets_touch_ac=targets_touch,
        subject_to_sr=subject_to_sr,
        dice_count=dice_count,
        flat_damage=flat_total,
        overflow_attack_bonus=ov["attack_bonus"],
        overflow_damage_bonus=ov["damage_bonus"],
        overflow_stat_bonuses=ov["stat_bonuses_sorted"],
        raw_infusion_burn=state.raw_infusion_burn,
        infusion_specialization_reduction=inf_spec,
        infusion_burn_after_spec=inf_after_spec,
        raw_metakinesis_burn=state.raw_metakinesis_burn,
        raw_composite_burn=raw_comp,
        composite_specialization_reduction=comp_spec,
        gather_power_reduction=gather_red,
        net_burn=net_burn,
        total_burn_after=total_burn_after if can_use else state.current_burn,
        max_burn_per_round=round_cap,
        daily_burn_cap=day_cap,
        unhealable_nonlethal_damage=unhealable_nl,
        max_hp=round(max_hp_with_ov, 2),
        remaining_effective_hp=round(rem_hp, 2),
        effective_hp_ratio=hp_ratio,
        attack_bonus=atk_bonus,
        hit_prob=round(hit_prob, 6),
        crit_prob=round(crit_prob, 6),
        sr_pass_prob=round(sr_pass_prob, 6),
        expected_single_blast_damage=round(expected_single, 4),
        blasts_per_round=blasts_per_round,
        expected_dpr=round(expected_dpr, 4),
        overflow_fortification_chance_pct=ov["fortification_chance_pct"],
    )


def safe_operating_burn_curve(
    level: int,
    con_mod: int,
    dex_mod: int,
    target_full_ac: int,
    target_touch_ac: int,
    target_sr: int = 0,
    blast_kind: str = "physical",
    is_composite: bool = False,
    gather_mode: str = "move",
) -> List[Dict[str, Any]]:
    """Compute the Kineticist operating curve across current_burn = 0..daily_burn_cap."""
    cap = daily_burn_cap(con_mod)
    curve: List[Dict[str, Any]] = []
    for burn in range(0, cap + 1):
        res = resolve_kinetic_blast(
            KineticistState(
                level=level,
                con_mod=con_mod,
                dex_mod=dex_mod,
                current_burn=burn,
                is_composite=is_composite,
                blast_kind=blast_kind,
                gather_mode=gather_mode,
                raw_composite_burn=0 if not is_composite else 2,
            ),
            target_full_ac=target_full_ac,
            target_touch_ac=target_touch_ac,
            target_sr=target_sr,
        )
        # Note: if composite blast cannot be zeroed by gather_mode, check 0-net-burn sustainable blast
        # using standard gather_mode; mark whether sustainable at current_burn.
        curve.append(
            {
                "current_burn": burn,
                "net_burn_per_blast": res.net_burn,
                "can_use_blast": res.can_use_blast,
                "overflow_attack_bonus": res.overflow_attack_bonus,
                "overflow_damage_bonus": res.overflow_damage_bonus,
                "overflow_fortification_chance_pct": res.overflow_fortification_chance_pct,
                "overflow_stat_bonuses": list(res.overflow_stat_bonuses),
                "unhealable_nonlethal_damage": res.unhealable_nonlethal_damage,
                "max_hp": res.max_hp,
                "remaining_effective_hp": res.remaining_effective_hp,
                "effective_hp_ratio": res.effective_hp_ratio,
                "hit_prob": res.hit_prob,
                "expected_dpr": res.expected_dpr,
            }
        )
    return curve
