"""Tier 4 Runtime Mechanics Engine: Mythic Tiers 1-10, Firearms, Pools & Rage Cycling.

Implements exact PF1e mechanics integrated with Tier 0 Specific-Overrides-General
precedence (`engine/overrides.py`):
1. Mythic Tier 1-10 Engine (`MythicProfile`, `resolve_mythic_turn`):
   - `mythic_power_max(tier) = 3 + 2 * tier` (Tier 1..10).
   - `surge_die_sides(tier)`: d6 (T1-3), d8 (T4-6), d10 (T7-9), d12 (T10).
   - `hard_to_kill_death_hp(con_score) = -2 * con_score` vs non-mythic `-con_score`.
   - `Amazing Initiative` (T2+): +1 standard action for 1 MP, strictly forbids casting a spell.
   - Exact reactive Surge hit-rate lift (adding Surge AFTER seeing a miss by <= S).
2. Firearms & Class Resource Pools (`FirearmSpec`, `resolve_firearm_attack`,
   `ResourcePoolState`, `can_rage_cycle`):
   - Early Firearm Touch AC <= 1 * range_increment; Advanced <= 5 * range_increment.
   - Misfire & Broken state machine (+4 misfire when broken; misfire while broken explodes).
   - Resource pools: Gunslinger Grit, Swashbuckler Panache, Monk Ki, Magus Arcane Pool.
   - Rage Cycling validator: `2 * rounds_raged` fatigue rounds unless fatigue-immune.

Note: `original_book_verified: false` (modeled from PRD/AoN-aligned PF1e rules).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from engine.ability_types import AbilityKind, resolve_ability_interaction
from engine.overrides import (
    RuleOverrideEngine,
    ScopedRule,
    SpecificityTier,
    build_pf1e_default_override_engine,
)

ORIGINAL_BOOK_VERIFIED: bool = False

FATIGUE_IMMUNITY_SOURCES = frozenset(
    {
        "tireless_rage",
        "oracle_lame_curse_5",
        "cord_of_stubborn_resolve",
        "scarlet_and_green_cabochon",
        "horizon_walker_desert",
        "undead_or_construct",
        "custom_fatigue_immunity",
    }
)


def register_mythic_pool_overrides(eng: RuleOverrideEngine) -> RuleOverrideEngine:
    """Register Tier 0 Specific-Overrides-General rules for Mythic, Firearms, and Rage Cycling."""
    # Hard to Kill overrides lethal negative HP threshold (-Con -> -2 * Con)
    eng.register(
        ScopedRule(
            rule_id="CRB_DEATH_AT_MINUS_CON",
            domain="death_hp_multiplier_of_con",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=-1,
            citation="CRB p. 189 (Dying and Death)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="MA_HARD_TO_KILL_DOUBLE_CON",
            domain="death_hp_multiplier_of_con",
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: bool(ctx.get("has_hard_to_kill", False)),
            value=-2,
            citation="Mythic Adventures p. 14 (Hard to Kill)",
        )
    )

    # Amazing Initiative extra standard action strictly forbids spellcasting
    eng.register(
        ScopedRule(
            rule_id="CRB_STANDARD_ACTION_ALLOWS_SPELL",
            domain="extra_standard_allows_spell",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=True,
            citation="CRB p. 183",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="MA_AMAZING_INITIATIVE_FORBIDS_SPELL",
            domain="extra_standard_allows_spell",
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: bool(ctx.get("is_amazing_initiative_action", False)),
            value=False,
            citation="Mythic Adventures p. 15 (Amazing Initiative)",
        )
    )

    # Rage Cycling: Core imposes 2x rounds fatigue -> Fatigue Immunity overrides
    eng.register(
        ScopedRule(
            rule_id="CRB_RAGE_ENDS_WITH_FATIGUE",
            domain="rage_cycling_immediate",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 32 (Barbarian Rage)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="PF1_FATIGUE_IMMUNITY_ENABLES_RAGE_CYCLE",
            domain="rage_cycling_immediate",
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(ctx.get("has_fatigue_immunity", False)),
            value=True,
            citation="CRB p. 33 (Tireless Rage) / APG / UC",
        )
    )

    # Firearm Touch AC override vs Core Full AC
    eng.register(
        ScopedRule(
            rule_id="CRB_RANGED_TARGETS_FULL_AC",
            domain="firearm_targets_touch_ac",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 182",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UC_EARLY_FIREARM_TOUCH_FIRST_INCREMENT",
            domain="firearm_targets_touch_ac",
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: bool(
                ctx.get("firearm_type") == "early"
                and ctx.get("distance_ft", 9999) <= ctx.get("range_increment_ft", 20)
            ),
            value=True,
            citation="Ultimate Combat p. 136 (Early Firearms)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UC_ADVANCED_FIREARM_TOUCH_FIVE_INCREMENTS",
            domain="firearm_targets_touch_ac",
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: bool(
                ctx.get("firearm_type") == "advanced"
                and ctx.get("distance_ft", 9999) <= 5 * ctx.get("range_increment_ft", 20)
            ),
            value=True,
            citation="Ultimate Combat p. 136 (Advanced Firearms)",
        )
    )
    return eng


MYTHIC_POOL_OVERRIDE_ENGINE = register_mythic_pool_overrides(
    build_pf1e_default_override_engine()
)


# ---------------------------------------------------------------------------
# 1. Mythic Tier 1-10 Engine (Mythic Adventures pp. 13-16)
# ---------------------------------------------------------------------------


def mythic_power_max(tier: int) -> int:
    """Exact PF1e Mythic Power pool: 3 + 2 * tier for tier in 1..10."""
    if tier < 1 or tier > 10:
        raise ValueError(f"Mythic tier must be in 1..10, got {tier}")
    return 3 + 2 * tier


def surge_die_sides(tier: int) -> int:
    """Exact PF1e Surge die: d6 (T1-3), d8 (T4-6), d10 (T7-9), d12 (T10)."""
    if tier < 1 or tier > 10:
        raise ValueError(f"Mythic tier must be in 1..10, got {tier}")
    if tier <= 3:
        return 6
    if tier <= 6:
        return 8
    if tier <= 9:
        return 10
    return 12


def expected_surge_roll(tier: int) -> float:
    """Expected value of 1dS Surge die: (sides + 1) / 2.0."""
    return (surge_die_sides(tier) + 1) / 2.0


def hard_to_kill_death_hp(con_score: int, is_mythic: bool = True) -> int:
    """Death HP threshold: -2 * con_score with Hard to Kill vs -con_score non-mythic."""
    if con_score < 1:
        raise ValueError(f"con_score must be >= 1, got {con_score}")
    return (-2 * con_score) if is_mythic else (-con_score)


def surge_hit_lift(
    needed_d20: int,
    tier: int,
    nat1_autofails: bool = True,
    nat20_autopasses: bool = True,
) -> Dict[str, Any]:
    """Compute exact expected attack/save hit-rate lift from reactive Surge.

    Reactive Surge is spent AFTER seeing the d20 roll miss by <= surge_die_sides.
    Natural 1 still auto-fails attacks/saves, so Surge is not spent on nat 1 when
    `nat1_autofails=True`.
    """
    sides = surge_die_sides(tier)
    base_hits = 0
    surged_hit_prob_sum = 0.0
    surge_trigger_count = 0

    for r in range(1, 21):
        if nat1_autofails and r == 1:
            is_base_hit = False
            can_surge = False
        elif nat20_autopasses and r == 20:
            is_base_hit = True
            can_surge = False
        else:
            is_base_hit = r >= needed_d20
            can_surge = not is_base_hit

        if is_base_hit:
            base_hits += 1
            surged_hit_prob_sum += 1.0
        elif can_surge:
            deficit = needed_d20 - r
            if 1 <= deficit <= sides:
                surge_trigger_count += 1
                p_convert = (sides - deficit + 1) / float(sides)
                surged_hit_prob_sum += p_convert

    base_prob = base_hits / 20.0
    surged_prob = surged_hit_prob_sum / 20.0
    lift = surged_prob - base_prob
    surge_trigger_prob = surge_trigger_count / 20.0
    lift_per_mp = (lift / surge_trigger_prob) if surge_trigger_prob > 0.0 else 0.0

    return {
        "tier": tier,
        "surge_die_sides": sides,
        "needed_d20": needed_d20,
        "base_hit_prob": round(base_prob, 6),
        "surged_hit_prob": round(surged_prob, 6),
        "hit_rate_lift": round(lift, 6),
        "relative_lift_pct": round((lift / base_prob) * 100.0, 2) if base_prob > 0 else 0.0,
        "surge_trigger_prob": round(surge_trigger_prob, 6),
        "expected_lift_per_mythic_power": round(lift_per_mp, 6),
    }


@dataclass(frozen=True)
class MythicProfile:
    """Character Mythic tier profile."""

    tier: int
    con_score: int = 16
    mythic_power_remaining: Optional[int] = None
    has_hard_to_kill: bool = True
    has_amazing_initiative: Optional[bool] = None
    amazing_initiative_used_this_round: bool = False

    def __post_init__(self) -> None:
        if self.tier <= 0:
            if self.mythic_power_remaining is not None:
                object.__setattr__(self, "mythic_power_remaining", 0)
        else:
            cap = 3 + 2 * self.tier
            if self.mythic_power_remaining is not None:
                clamped = max(0, min(cap, int(self.mythic_power_remaining)))
                object.__setattr__(self, "mythic_power_remaining", clamped)


@dataclass(frozen=True)
class MythicTurnResolution:
    """Resolved Mythic turn legality, resource spend, Surge lift, and Hard to Kill threshold."""

    tier: int
    mythic_power_max: int
    mythic_power_before: int
    mythic_power_spent: int
    mythic_power_after: int
    surge_die_sides: int
    expected_surge_roll: float
    death_hp_threshold: int
    non_mythic_death_hp_threshold: int
    negative_hp_survivability_multiplier: float
    amazing_initiative_available: bool
    amazing_initiative_used: bool
    extra_action_type: Optional[str]
    extra_action_legal: bool
    extra_action_blocked_reason: Optional[str]
    surge_analysis: Optional[Dict[str, Any]]
    citations: Tuple[str, ...]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED


def resolve_mythic_turn(
    profile: MythicProfile,
    use_amazing_initiative: bool = False,
    extra_action_type: str = "attack",
    needed_d20_for_surge: Optional[int] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
    allow_sla: bool = False,
    amazing_initiative_already_used: bool = False,
) -> MythicTurnResolution:
    """Resolve a Mythic Tier 1-10 turn including Amazing Initiative & Hard to Kill overrides."""
    eng = override_engine or MYTHIC_POOL_OVERRIDE_ENGINE
    mp_max = mythic_power_max(profile.tier)
    mp_before = mp_max if profile.mythic_power_remaining is None else max(0, min(mp_max, int(profile.mythic_power_remaining)))
    sides = surge_die_sides(profile.tier)
    exp_surge = expected_surge_roll(profile.tier)

    death_mult_res = eng.resolve(
        "death_hp_multiplier_of_con",
        {"has_hard_to_kill": profile.has_hard_to_kill},
    )
    death_mult = int(death_mult_res.value)
    death_hp = death_mult * profile.con_score
    non_mythic_death = -profile.con_score
    neg_hp_mult = round(abs(death_hp) / max(1.0, float(abs(non_mythic_death))), 2)

    ai_available = (profile.tier >= 2) if profile.has_amazing_initiative is None else (
        profile.has_amazing_initiative and profile.tier >= 2
    )

    citations = list(death_mult_res.citations)
    mp_spent = 0
    ai_used = False
    extra_legal = True
    extra_blocked_reason: Optional[str] = None

    if use_amazing_initiative:
        norm_act = extra_action_type.lower().strip()
        is_spell_action = norm_act in ("spell", "cast_spell", "spellcasting")
        is_sla_action = norm_act in ("sla", "sp", "spell_like", "kinetic_blast")
        allow_res = eng.resolve(
            "extra_standard_allows_spell",
            {"is_amazing_initiative_action": True},
        )
        citations.extend(allow_res.citations)
        allows_spell = bool(allow_res.value)
        ai_policy = "raw_spells_only" if allow_sla else "block_spells_and_sla"
        sla_interaction = resolve_ability_interaction(
            AbilityKind.SPELL_LIKE,
            "amazing_initiative",
            policy=ai_policy,
        )

        if not ai_available:
            extra_legal = False
            extra_blocked_reason = (
                "amazing_initiative_feature_not_owned"
                if profile.has_amazing_initiative is False
                else f"amazing_initiative_requires_tier_2_got_{profile.tier}"
            )
        elif profile.amazing_initiative_used_this_round or amazing_initiative_already_used:
            extra_legal = False
            extra_blocked_reason = "amazing_initiative_already_used_this_round"
        elif mp_before < 1:
            extra_legal = False
            extra_blocked_reason = "insufficient_mythic_power"
        elif is_spell_action and not allows_spell:
            extra_legal = False
            extra_blocked_reason = "amazing_initiative_forbids_casting_spells"
        elif is_sla_action and not sla_interaction.allowed:
            extra_legal = False
            extra_blocked_reason = "amazing_initiative_forbids_sla"
        else:
            ai_used = True
            mp_spent += 1

    surge_info = (
        surge_hit_lift(needed_d20_for_surge, profile.tier)
        if needed_d20_for_surge is not None
        else None
    )

    return MythicTurnResolution(
        tier=profile.tier,
        mythic_power_max=mp_max,
        mythic_power_before=mp_before,
        mythic_power_spent=mp_spent,
        mythic_power_after=mp_before - mp_spent,
        surge_die_sides=sides,
        expected_surge_roll=exp_surge,
        death_hp_threshold=death_hp,
        non_mythic_death_hp_threshold=non_mythic_death,
        negative_hp_survivability_multiplier=neg_hp_mult,
        amazing_initiative_available=ai_available,
        amazing_initiative_used=ai_used,
        extra_action_type=extra_action_type if use_amazing_initiative else None,
        extra_action_legal=extra_legal,
        extra_action_blocked_reason=extra_blocked_reason,
        surge_analysis=surge_info,
        citations=tuple(dict.fromkeys(citations)),
    )


# ---------------------------------------------------------------------------
# 2. Firearms, Class Resource Pools & Rage Cycling (UC / APG / CRB)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FirearmSpec:
    """Specification for an Early or Advanced PF1e firearm."""

    name: str
    firearm_type: str  # "early" | "advanced"
    range_increment_ft: int = 20
    base_misfire: int = 1
    damage_num_dice: int = 1
    damage_die_sides: int = 8
    crit_mult: int = 4
    crit_min: int = 20
    enhancement_bonus: int = 0
    dex_to_damage: int = 0
    is_broken: bool = False
    capacity: int = 1
    reload_action: str = "standard"  # "standard" | "move" | "free" | "full_round"
    alchemical_cartridge: bool = False


@dataclass(frozen=True)
class FirearmAttackResolution:
    """Resolved firearm Touch AC eligibility, misfire/explosion risk, and expected DPR."""

    targets_touch_ac: bool
    in_range: bool
    range_penalty: int
    effective_ac: int
    effective_misfire_max: int
    misfire_prob: float
    explosion_if_misfire: bool
    explosion_prob: float
    hit_prob: float
    crit_prob: float
    expected_dpr: float
    roll_outcome: Optional[Dict[str, Any]]
    citations: Tuple[str, ...]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED


def resolve_firearm_attack(
    spec: FirearmSpec,
    attack_bonus: int,
    target_full_ac: int,
    target_touch_ac: int,
    distance_ft: int = 20,
    d20_roll: Optional[int] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> FirearmAttackResolution:
    """Resolve a firearm attack: Touch AC window, range penalty, misfire, and broken explosion."""
    if spec.firearm_type not in ("early", "advanced"):
        raise ValueError(f"firearm_type must be 'early' or 'advanced', got {spec.firearm_type!r}")
    if spec.range_increment_ft <= 0:
        raise ValueError(f"range_increment_ft must be > 0, got {spec.range_increment_ft}")

    eng = override_engine or MYTHIC_POOL_OVERRIDE_ENGINE
    max_increments = 5 if spec.firearm_type == "early" else 10
    in_range = 0 <= distance_ft <= max_increments * spec.range_increment_ft
    increments_beyond = 0 if distance_ft <= spec.range_increment_ft else (distance_ft - 1) // spec.range_increment_ft
    range_penalty = -2 * increments_beyond

    touch_res = eng.resolve(
        "firearm_targets_touch_ac",
        {
            "firearm_type": spec.firearm_type,
            "distance_ft": distance_ft,
            "range_increment_ft": spec.range_increment_ft,
        },
    )
    targets_touch = bool(touch_res.value) and in_range
    effective_ac = target_touch_ac if targets_touch else target_full_ac

    # Broken firearms take -2 attack & damage and +4 misfire (UC p. 137)
    # Alchemical cartridges increase misfire range by +1 (UC p. 141)
    broken_atk_pen = -2 if spec.is_broken else 0
    broken_dmg_pen = -2 if spec.is_broken else 0
    cartridge_misfire = 1 if spec.alchemical_cartridge else 0
    eff_misfire_max = min(20, max(1, spec.base_misfire + cartridge_misfire + (4 if spec.is_broken else 0)))
    misfire_prob = eff_misfire_max / 20.0
    can_explode = bool(spec.is_broken) and (spec.firearm_type != "advanced")
    explosion_prob = misfire_prob if can_explode else 0.0

    eff_atk_bonus = attack_bonus + range_penalty + broken_atk_pen + spec.enhancement_bonus
    needed = effective_ac - eff_atk_bonus

    # Exact d20 distribution accounting for misfire overriding hit!
    # In PF1e, any roll <= eff_misfire_max automatically misses & misfires.
    hit_count = 0
    threat_count = 0
    if in_range:
        for r in range(1, 21):
            if r <= eff_misfire_max:
                continue
            hits = r == 20 or (r >= 2 and r >= needed)
            if hits:
                hit_count += 1
                if r >= spec.crit_min:
                    threat_count += 1

    hit_prob = hit_count / 20.0
    threat_prob = threat_count / 20.0
    # Crit confirmation also cannot confirm on a misfire or nat 1
    crit_prob = threat_prob * hit_prob

    base_avg_dmg = max(
        1.0,
        spec.damage_num_dice * ((spec.damage_die_sides + 1) / 2.0)
        + spec.enhancement_bonus
        + spec.dex_to_damage
        + broken_dmg_pen,
    )
    expected_dpr = hit_prob * base_avg_dmg + crit_prob * (spec.crit_mult - 1) * base_avg_dmg

    roll_outcome: Optional[Dict[str, Any]] = None
    if d20_roll is not None:
        if d20_roll < 1 or d20_roll > 20:
            raise ValueError(f"d20_roll must be in 1..20, got {d20_roll}")
        misfired = d20_roll <= eff_misfire_max
        if misfired:
            explosion_triggered = can_explode
            new_is_broken = True
            weapon_destroyed = can_explode
            hit = False
            splash_avg = (
                spec.damage_num_dice * ((spec.damage_die_sides + 1) / 2.0)
                if explosion_triggered
                else 0.0
            )
        else:
            explosion_triggered = False
            new_is_broken = spec.is_broken
            weapon_destroyed = False
            hit = in_range and (d20_roll == 20 or (d20_roll >= 2 and d20_roll >= needed))
            splash_avg = 0.0

        roll_outcome = {
            "d20_roll": d20_roll,
            "hit": hit,
            "misfired": misfired,
            "new_is_broken": new_is_broken,
            "weapon_destroyed": weapon_destroyed,
            "explosion_triggered": explosion_triggered,
            "explosion_splash_avg_damage": splash_avg,
        }

    return FirearmAttackResolution(
        targets_touch_ac=targets_touch,
        in_range=in_range,
        range_penalty=range_penalty,
        effective_ac=effective_ac,
        effective_misfire_max=eff_misfire_max,
        misfire_prob=round(misfire_prob, 6),
        explosion_if_misfire=can_explode,
        explosion_prob=round(explosion_prob, 6),
        hit_prob=round(hit_prob, 6),
        crit_prob=round(crit_prob, 6),
        expected_dpr=round(expected_dpr, 4),
        roll_outcome=roll_outcome,
        citations=tuple(dict.fromkeys(list(touch_res.citations) + ["UC pp. 136-137 (Misfires)"])),
    )


# ---------------------------------------------------------------------------
# Class Resource Pools & Rage Cycling
# ---------------------------------------------------------------------------


def gunslinger_grit_max(wis_mod: int) -> int:
    """Gunslinger Grit pool: max(1, Wis mod) (UC p. 9)."""
    return max(1, int(wis_mod))


def swashbuckler_panache_max(cha_mod: int) -> int:
    """Swashbuckler Panache pool: max(1, Cha mod) (ACG p. 56)."""
    return max(1, int(cha_mod))


def monk_ki_max(level: int, wis_mod: int) -> int:
    """Monk Ki pool: level // 2 + Wis mod (CRB p. 59)."""
    if level < 1:
        raise ValueError(f"Monk level must be >= 1, got {level}")
    return max(0, (level // 2) + int(wis_mod))


def magus_arcane_pool_max(level: int, int_mod: int) -> int:
    """Magus Arcane Pool: max(1, level // 2 + Int mod) (UM p. 10)."""
    if level < 1:
        raise ValueError(f"Magus level must be >= 1, got {level}")
    return max(1, (level // 2) + int(int_mod))


def alchemist_bombs_max(level: int, int_mod: int) -> int:
    """Alchemist daily Bombs pool: max(1, level + Int mod) (APG p. 27)."""
    if level < 1:
        raise ValueError(f"Alchemist level must be >= 1, got {level}")
    return max(1, int(level) + int(int_mod))


@dataclass(frozen=True)
class ResourcePoolState:
    """Standardized class resource pool state."""

    class_name: str
    pool_name: str
    level: int
    ability_mod: int
    max_points: int
    current_points: int
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED


_POOL_DISPATCH = {
    "alchemist": ("Bombs", lambda lvl, mod: alchemist_bombs_max(lvl, mod)),
    "gunslinger": ("Grit", lambda lvl, mod: gunslinger_grit_max(mod)),
    "swashbuckler": ("Panache", lambda lvl, mod: swashbuckler_panache_max(mod)),
    "monk": ("Ki Pool", lambda lvl, mod: monk_ki_max(lvl, mod)),
    "magus": ("Arcane Pool", lambda lvl, mod: magus_arcane_pool_max(lvl, mod)),
}


def compute_resource_pool(
    class_name: str,
    level: int,
    ability_mod: int,
    current_points: Optional[int] = None,
) -> ResourcePoolState:
    """Compute Alchemist Bombs, Gunslinger Grit, Swashbuckler Panache, Monk Ki, or Magus Arcane Pool."""
    key = class_name.lower().strip()
    if key not in _POOL_DISPATCH:
        raise ValueError(f"Unsupported class_name {class_name!r}. Valid: {sorted(_POOL_DISPATCH)}")
    pool_name, fn = _POOL_DISPATCH[key]
    max_pts = fn(level, ability_mod)
    curr = max_pts if current_points is None else max(0, min(max_pts, int(current_points)))
    return ResourcePoolState(
        class_name=key,
        pool_name=pool_name,
        level=level,
        ability_mod=ability_mod,
        max_points=max_pts,
        current_points=curr,
    )


def can_rage_cycle(
    rounds_raged: int,
    has_fatigue_immunity: bool = False,
    immunity_source: Optional[str] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> Dict[str, Any]:
    """Validate PF1e Rage Cycling (CRB p. 32).

    Ending rage imposes fatigue for `2 * rounds_raged` rounds, preventing re-entry
    until fatigue expires—unless `has_fatigue_immunity=True` (Tireless Rage L17,
    Lame Oracle Curse L5, Cord of Stubborn Resolve, Scarlet & Green Cabochon).
    """
    if rounds_raged < 0:
        raise ValueError(f"rounds_raged must be >= 0, got {rounds_raged}")

    eng = override_engine or MYTHIC_POOL_OVERRIDE_ENGINE
    res = eng.resolve(
        "rage_cycling_immediate",
        {"has_fatigue_immunity": has_fatigue_immunity},
    )
    can_reenter = bool(res.value) or rounds_raged == 0
    fatigue_rounds = 0 if (has_fatigue_immunity or rounds_raged == 0) else 2 * rounds_raged

    return {
        "rounds_raged": rounds_raged,
        "has_fatigue_immunity": has_fatigue_immunity,
        "immunity_source": immunity_source,
        "fatigue_rounds_remaining": fatigue_rounds,
        "can_reenter_immediately": can_reenter,
        "citations": list(res.citations),
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
    }
