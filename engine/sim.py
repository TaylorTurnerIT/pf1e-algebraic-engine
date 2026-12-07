#!/usr/bin/env python3
"""
Pathfinder 1e Tactical Battle Simulator v2 (`run_battle_v2`).

Executes full PF1e combat resolution with:
  - Multi-square footprints (1x1..4x4) and 3D altitude z
  - Static walls, dynamic TileModifiers (Web/Grease/Obscuring Mist/Wall), and objective tiles
  - IncrementalThreatGrid updated on every move/death/round reset
  - Dynamic Delay initiative queue (universal for PCs & monsters)
  - Path-level AoOs + Selective AoO policy + Combat Reflexes multi-AoOs
  - Exact PF1e damage rules: natural 1/20, flanking +2 & every-hit Sneak Attack, Precision Immunity,
    Cover +4 AC, Concealment miss rolls, DR + material bypass, Energy Immunity/Resistance,
    Spell Resistance (d20 + CL >= SR), Spell Immunity, Regeneration + Fire/Acid suppression
  - Independent Zero-Leak BeliefBoardV2 per team fed exclusively by public CombatEvents
  - Full GM DecisionReceipt recording for inspection and debugging
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from engine.ability_types import AbilityKind, resolve_ability_interaction

from engine.belief import BeliefBoardV2
from engine.dependents import (
    DependentLink,
    UnsupportedTemplateError,
    apply_summon_template_strict,
    can_share_self_spell,
    handle_life_link_damage,
    handle_owner_ko_dependents,
    resolve_teamwork_flank_bonus,
    validate_summon_placement,
    validate_summoner_eidolon_sla_concurrency,
)
from engine.maneuvers import resolve_umr_grab_and_constrict
from engine.mythic_and_pools import (
    FirearmSpec,
    MYTHIC_POOL_OVERRIDE_ENGINE,
    MythicProfile,
    ResourcePoolState,
    can_rage_cycle,
    hard_to_kill_death_hp,
    mythic_power_max,
    resolve_firearm_attack,
    resolve_mythic_turn,
    surge_die_sides,
)
from engine.occult_kineticist import (
    KineticistState,
    OCCULT_OVERRIDE_ENGINE,
    PsychicCastContext,
    PsychicCastResolution,
    resolve_arcane_cast,
    resolve_kinetic_blast,
    resolve_psychic_cast,
)
from engine.overrides import DEFAULT_OVERRIDE_ENGINE, RuleOverrideEngine
from engine.shadow_magic import (
    SHADOW_SPELLS,
    ShadowSpellSpec,
    compute_shadow_dc,
    effective_reality_fraction,
    get_shadow_spell,
)
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    aoe_affected_tiles,
    can_melee_reach,
    find_best_terrain_v2,
    has_cover,
    is_flanking_v2,
    total_concealment,
    unit_dist_2d,
    unit_dist_3d,
)
from engine.tactical_ai import V2TacticalController
from engine.types import (
    ENERGY_TYPES,
    PHYSICAL_TYPES,
    SIZE_FOOTPRINT,
    ActionV2,
    ActiveBuff,
    AoESpec,
    AttackSpec,
    CombatEvent,
    CreatureV2,
    DecisionReceipt,
    PendingCastSpec,
    PolymorphSpec,
    SummonSpec,
    TileModifier,
    UnitV2,
)

SIZE_RANK: Dict[str, int] = {
    "Fine": -4, "Diminutive": -3, "Tiny": -2, "Small": -1,
    "Medium": 0, "Large": 1, "Huge": 2, "Gargantuan": 3, "Colossal": 4,
}

SIZE_AC_MOD: Dict[str, int] = {
    "Fine": 8, "Diminutive": 4, "Tiny": 2, "Small": 1,
    "Medium": 0, "Large": -1, "Huge": -2, "Gargantuan": -4, "Colossal": -8,
}

_MISSING = object()

SPELL_ABILITY_KINDS = frozenset(
    {"spell", "spell_arcane", "spell_divine", "spell_psychic"}
)

AMF_SUPPRESSED_ABILITY_KINDS = frozenset(
    {"spell", "spell_arcane", "spell_divine", "spell_psychic", "sp", "su"}
)


@dataclass
class Tier4CombatConfig:
    """Strictly opt-in Tier 4 combatant configuration (all capabilities off/None by default)."""

    # 1. Shadow Disbelief Magic
    shadow_spell_spec: Optional[Any] = None
    # 2. Occult Psychic Casting
    is_psychic_caster: bool = False
    psychic_center_self: bool = True
    psychic_has_thought_component: bool = True
    psychic_has_emotion_component: bool = True
    psychic_has_logical_spell: bool = False
    psychic_has_emotion_immunity: bool = False
    armor_asf_pct: float = 0.0
    in_silence: bool = False
    in_antimagic_field: bool = False
    initial_conditions: Tuple[str, ...] = ()
    # 3. Kineticist Burn & Live Kinetic Blast
    kineticist_state: Optional[KineticistState] = None
    kinetic_blast_config: Optional[Dict[str, Any]] = None
    # 4. Mythic Tier 1-10
    mythic_profile: Optional[MythicProfile] = None
    amazing_initiative_allow_sla: bool = False
    # 5. Firearms & Rage Cycling
    firearm_spec: Optional[FirearmSpec] = None
    rage_cycling_immune: bool = False
    rage_cycling_source: Optional[str] = None
    resource_pool: Optional[ResourcePoolState] = None
    # 6. Inherited-Rules Enforcement (strictly opt-in; all None/False by default)
    enforce_inherited_rules: bool = False
    polymorph_melds_gear: bool = True
    melded_armor_bonus: Optional[int] = None
    melded_shield_bonus: Optional[int] = None
    continuous_deflection_bonus: Optional[int] = None
    continuous_natural_bonus: Optional[int] = None
    allow_deadly_aim_on_rays: bool = False
    magic_item_kind: Optional[str] = None


def _get_t4_attr(unit: UnitV2, name: str, default: Any = None) -> Any:
    """Read an opt-in Tier 4 attribute from UnitV2, its attached Tier4CombatConfig, or CreatureV2 spec."""
    val = unit.__dict__.get(name, _MISSING)
    if val is not _MISSING:
        return val
    t4 = unit.__dict__.get("tier4", _MISSING)
    if t4 is not _MISSING and t4 is not None:
        t4_val = getattr(t4, name, _MISSING)
        if t4_val is not _MISSING:
            return t4_val
    spec_val = unit.spec.__dict__.get(name, _MISSING)
    if spec_val is not _MISSING:
        return spec_val
    return default


def normalize_ability_kind(ability_kind: Optional[Union[AbilityKind, str]]) -> str:
    """Normalize an AbilityKind enum or string to lowercase canonical form."""
    if ability_kind is None:
        return "na"
    raw = ability_kind.value if isinstance(ability_kind, Enum) else ability_kind
    norm = str(raw).lower().strip()
    return norm if norm else "na"


def _to_ability_kind_enum(ability_kind: Optional[Union[AbilityKind, str]]) -> AbilityKind:
    """Coerce an ability_kind string or Enum into canonical `AbilityKind` for lattice lookup."""
    if isinstance(ability_kind, AbilityKind):
        return ability_kind
    norm = normalize_ability_kind(ability_kind)
    if norm == "spell":
        return AbilityKind.SPELL_ARCANE
    return AbilityKind(norm)


def can_counterspell_ability(ability_kind: Union[AbilityKind, str]) -> bool:
    """Return True only for spells; Sp/Su/Ex/NA cannot be counterspelled or used to counterspell (CRB p. 221)."""
    norm = normalize_ability_kind(ability_kind)
    if norm not in SPELL_ABILITY_KINDS and norm not in ("sp", "su", "ex", "na"):
        return False
    return bool(resolve_ability_interaction(_to_ability_kind_enum(norm), "counterspellable").value)


def is_antimagic_suppressed(
    ability_kind: Union[AbilityKind, str],
    actor: Optional[UnitV2] = None,
    target: Optional[UnitV2] = None,
) -> bool:
    """Return True if an ability of `ability_kind` is suppressed by an Antimagic Field (CRB p. 244)."""
    kind = normalize_ability_kind(ability_kind)
    if kind in SPELL_ABILITY_KINDS or kind in ("sp", "su", "ex", "na"):
        suppressed_by_amf = bool(
            resolve_ability_interaction(_to_ability_kind_enum(kind), "suppressed_by_amf").value
        )
    else:
        suppressed_by_amf = kind in AMF_SUPPRESSED_ABILITY_KINDS
    if not suppressed_by_amf:
        return False
    actor_amf = (
        bool(actor.in_antimagic_field or _get_t4_attr(actor, "in_antimagic_field", False))
        if actor is not None
        else False
    )
    target_amf = (
        bool(target.in_antimagic_field or _get_t4_attr(target, "in_antimagic_field", False))
        if target is not None
        else False
    )
    if not (actor_amf or target_amf):
        return False
    amf_res = DEFAULT_OVERRIDE_ENGINE.resolve(
        "magic_effect_active",
        {"in_antimagic_field": True, "is_magical": True, "is_artifact_or_deity": False},
    )
    return amf_res.status == "RESOLVED" and not amf_res.value


def resolve_ability_amf_check(
    ability_kind: str,
    actor: UnitV2,
    target: Optional[UnitV2] = None,
    stats: Optional[Dict[str, Any]] = None,
    boards: Optional[Dict[int, BeliefBoardV2]] = None,
    round_num: int = 1,
) -> bool:
    """Return True if `ability_kind` functions; return False and record `amf_ability_blocks` if suppressed."""
    if not is_antimagic_suppressed(ability_kind, actor, target):
        return True
    if stats is not None:
        stats["amf_ability_blocks"] = stats.get("amf_ability_blocks", 0) + 1
        stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
    if boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="immune_resist",
                actor_uid=actor.uid,
                target_uid=target.uid if target is not None else -1,
                detail="antimagic_field",
            ),
            boards,
        )
    return False


def attach_tier4_config(unit: UnitV2, cfg: Optional[Tier4CombatConfig]) -> UnitV2:
    """Attach opt-in Tier 4 config and initialize live mutable state trackers on a UnitV2."""
    if cfg is None:
        return unit
    unit.tier4 = cfg
    unit.shadow_spell_spec = cfg.shadow_spell_spec
    unit.is_psychic_caster = cfg.is_psychic_caster
    unit.psychic_center_self = cfg.psychic_center_self
    unit.psychic_has_thought_component = cfg.psychic_has_thought_component
    unit.psychic_has_emotion_component = cfg.psychic_has_emotion_component
    unit.psychic_has_logical_spell = cfg.psychic_has_logical_spell
    unit.psychic_has_emotion_immunity = cfg.psychic_has_emotion_immunity
    unit.armor_asf_pct = cfg.armor_asf_pct
    unit.in_silence = cfg.in_silence
    if cfg.in_antimagic_field:
        unit.in_antimagic_field = True
    for cond_name in cfg.initial_conditions:
        unit.conditions.apply(cond_name, turns=99, is_magical=False)
    unit.kineticist_state = cfg.kineticist_state
    unit.kinetic_blast_config = dict(cfg.kinetic_blast_config) if cfg.kinetic_blast_config is not None else None
    unit.mythic_profile = cfg.mythic_profile
    unit.amazing_initiative_allow_sla = bool(cfg.amazing_initiative_allow_sla)
    unit.firearm_spec = cfg.firearm_spec
    unit.rage_cycling_immune = cfg.rage_cycling_immune
    unit.rage_cycling_source = cfg.rage_cycling_source
    unit.resource_pool = cfg.resource_pool
    _init_unit_tier4_state(unit)
    return unit


def _init_unit_tier4_state(unit: UnitV2) -> None:
    """Lazily initialize live mutable Tier 4 state trackers on a UnitV2 if any Tier 4 feature is present."""
    kstate: Optional[KineticistState] = _get_t4_attr(unit, "kineticist_state", None)
    if kstate is not None and not unit.__dict__.get("_kineticist_initialized", False):
        unit.kineticist_current_burn = int(kstate.current_burn)
        unit.kineticist_unhealable_nl = int(kstate.level * kstate.current_burn)
        nl = unit.kineticist_unhealable_nl
        if unit.hp > 0 and nl > unit.hp:
            unit.kineticist_unconscious = True
            unit.kineticist_nl_staggered = False
            unit.prone = True
            unit.conditions.apply("helpless", turns=999, is_magical=False)
        elif unit.hp > 0 and nl == unit.hp:
            unit.kineticist_unconscious = False
            unit.kineticist_nl_staggered = True
            unit.conditions.apply("staggered", turns=999, is_magical=False)
        else:
            unit.kineticist_unconscious = False
            unit.kineticist_nl_staggered = False
        unit._kineticist_initialized = True

    mprof: Optional[MythicProfile] = _get_t4_attr(unit, "mythic_profile", None)
    if mprof is not None and not unit.__dict__.get("_mythic_initialized", False):
        unit.mythic_power_remaining = (
            mythic_power_max(mprof.tier)
            if mprof.mythic_power_remaining is None
            else max(0, int(mprof.mythic_power_remaining))
        )
        unit.death_hp_threshold = hard_to_kill_death_hp(mprof.con_score, is_mythic=mprof.has_hard_to_kill)
        unit.is_dead = False
        unit.amazing_initiative_used_round = -1
        unit.mythic_surge_used_round = -1
        unit._mythic_initialized = True

    fspec: Optional[FirearmSpec] = _get_t4_attr(unit, "firearm_spec", None)
    if fspec is not None and not unit.__dict__.get("_firearm_initialized", False):
        unit.firearm_broken = bool(fspec.is_broken)
        unit.firearm_destroyed = False
        unit.firearm_ammo_loaded = max(0, int(getattr(fspec, "capacity", 1)))
        unit._firearm_initialized = True


def _apply_kineticist_unconsciousness(
    unit: UnitV2,
    round_num: int,
    boards: Optional[Dict[int, BeliefBoardV2]],
    stats: Optional[Dict[str, Any]],
) -> bool:
    """CRB p. 191 & OA p. 10: nl == hp -> staggered; nl > hp -> unconscious (helpless + prone)."""
    nl = int(unit.__dict__.get("kineticist_unhealable_nl", 0))
    if unit.hp > 0 and nl > unit.hp:
        if not unit.__dict__.get("kineticist_unconscious", False):
            unit.kineticist_unconscious = True
            unit.kineticist_nl_staggered = False
            unit.prone = True
            unit.conditions.durations.pop("staggered", None)
            unit.conditions.apply("helpless", turns=999, is_magical=False)
            if stats is not None:
                stats["kineticist_unconscious_events"] = stats.get("kineticist_unconscious_events", 0) + 1
            if boards:
                _broadcast_event(
                    CombatEvent(
                        round_num=round_num,
                        kind="condition",
                        actor_uid=unit.uid,
                        target_uid=unit.uid,
                        detail="kineticist_unconscious_nonlethal",
                    ),
                    boards,
                )
            return True
    elif unit.hp > 0 and nl == unit.hp:
        unit.kineticist_unconscious = False
        unit.kineticist_nl_staggered = True
        unit.conditions.apply("staggered", turns=999, is_magical=False)
    return False


def _sync_kineticist_consciousness_on_heal(unit: UnitV2) -> None:
    """Wake or un-stagger a Kineticist if HP is healed above unhealable nonlethal burn damage (CRB p. 191)."""
    nl = int(unit.__dict__.get("kineticist_unhealable_nl", 0))
    if nl <= 0:
        return
    if unit.hp > nl:
        if unit.__dict__.get("kineticist_unconscious", False):
            unit.kineticist_unconscious = False
            unit.conditions.durations.pop("helpless", None)
        if unit.__dict__.get("kineticist_nl_staggered", False):
            unit.kineticist_nl_staggered = False
            unit.conditions.durations.pop("staggered", None)
    elif unit.hp == nl:
        if unit.__dict__.get("kineticist_unconscious", False):
            unit.kineticist_unconscious = False
            unit.conditions.durations.pop("helpless", None)
        unit.kineticist_nl_staggered = True
        unit.conditions.apply("staggered", turns=999, is_magical=False)


def _normalize_shadow_spec(
    caster: UnitV2,
    shadow_spell_spec: Any,
    caster_stat_mod: Optional[int] = None,
    spell_focus_bonus: int = 0,
    solid_shadows: bool = False,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
) -> Dict[str, Any]:
    """Normalize a ShadowSpellSpec, spell key string, or dict into resolved parameters."""
    if isinstance(shadow_spell_spec, ShadowSpellSpec):
        spell_key = shadow_spell_spec.key
        cfg: Dict[str, Any] = {}
    elif isinstance(shadow_spell_spec, str):
        norm = shadow_spell_spec.strip().lower().replace(" ", "_")
        spell_key = norm
        cfg = {}
    elif isinstance(shadow_spell_spec, dict):
        cfg = shadow_spell_spec
        raw_key = cfg.get("spell_key") or cfg.get("key") or cfg.get("spell_name") or "shadow_evocation"
        if isinstance(raw_key, ShadowSpellSpec):
            spell_key = raw_key.key
        else:
            spell_key = str(raw_key).strip().lower().replace(" ", "_")
    else:
        raise TypeError(f"Unsupported shadow_spell_spec type: {type(shadow_spell_spec)!r}")

    stat_mod = caster_stat_mod
    if stat_mod is None:
        stat_mod = cfg.get("caster_stat_mod")
    if stat_mod is None:
        best_mental = max(caster.spec.int_val or 10, caster.spec.wis_val or 10)
        stat_mod = max(0, (best_mental - 10) // 2)

    return {
        "spell_key": spell_key,
        "caster_stat_mod": int(stat_mod),
        "spell_focus_bonus": int(cfg.get("spell_focus_bonus", spell_focus_bonus)),
        "solid_shadows": bool(cfg.get("solid_shadows", solid_shadows)),
        "extra_dc_bonus": int(cfg.get("extra_dc_bonus", extra_dc_bonus)),
        "dc_override": cfg.get("dc_override", dc_override),
        "ability_names": cfg.get("ability_names"),
    }


def _should_apply_shadow_magic(caster: UnitV2, ability_name: str) -> Optional[Any]:
    """Return shadow_spell_spec if `ability_name` should resolve as Shadow Magic for `caster`."""
    s_spec = _get_t4_attr(caster, "shadow_spell_spec", None)
    if s_spec is None:
        return None
    if isinstance(s_spec, dict) and s_spec.get("ability_names"):
        allowed = {str(n).lower() for n in s_spec["ability_names"]}
        return s_spec if ability_name.lower() in allowed else None
    if "shadow" in ability_name.lower():
        return s_spec
    # If the caster has no explicitly shadow-named AoE/Control/Attack, apply to all their offensive spells
    has_named_shadow = any("shadow" in a.name.lower() for a in caster.spec.aoes) or any(
        "shadow" in c.name.lower() for c in caster.spec.controls
    ) or any("shadow" in r.name.lower() for r in caster.spec.ranged_full)
    return None if has_named_shadow else s_spec


def try_mythic_reactive_surge(
    unit: UnitV2,
    d20_roll: int,
    total_before_surge: int,
    target_dc_or_ac: int,
    rng: np.random.Generator,
    round_num: int = 1,
    boards: Optional[Dict[int, BeliefBoardV2]] = None,
    stats: Optional[Dict[str, Any]] = None,
    context_label: str = "attack",
) -> Tuple[bool, int, int]:
    """Attempt Mythic Reactive Surge when a d20 roll misses by 1..surge_die_sides (MA p. 15).

    Enforces alive, can_act(), not flat-footed, d20_roll >= 2, and 1/round swift/immediate budget.
    """
    mprof: Optional[MythicProfile] = _get_t4_attr(unit, "mythic_profile", None)
    if mprof is None or d20_roll < 2:
        return False, 0, total_before_surge
    if not unit.alive or not unit.conditions.can_act() or unit.conditions.flat_footed:
        return False, 0, total_before_surge
    _init_unit_tier4_state(unit)
    if unit.__dict__.get("mythic_surge_used_round", -1) == round_num:
        return False, 0, total_before_surge
    is_off_turn = context_label in ("save", "shadow_disbelief")
    if is_off_turn:
        if unit.action_budget.immediate_debt_next_turn:
            return False, 0, total_before_surge
    elif not unit.action_budget.can_spend_swift():
        return False, 0, total_before_surge

    if not resolve_ability_amf_check("su", unit, None, stats=stats, boards=boards, round_num=round_num):
        return False, 0, total_before_surge
    mp_rem = int(unit.__dict__.get("mythic_power_remaining", 0))
    if mp_rem < 1:
        return False, 0, total_before_surge

    miss_margin = target_dc_or_ac - total_before_surge
    sides = surge_die_sides(mprof.tier)
    if not (1 <= miss_margin <= sides):
        return False, 0, total_before_surge

    if is_off_turn:
        if not unit.action_budget.spend_off_turn_immediate():
            return False, 0, total_before_surge
    else:
        if not unit.action_budget.spend_swift():
            return False, 0, total_before_surge
    unit.mythic_surge_used_round = round_num
    unit.mythic_power_remaining = mp_rem - 1
    surge_roll = int(rng.integers(1, sides + 1))
    new_total = total_before_surge + surge_roll
    converted = new_total >= target_dc_or_ac

    if stats is not None:
        stats["mythic_surges_used"] = stats.get("mythic_surges_used", 0) + 1
        stats["mythic_power_spent"] = stats.get("mythic_power_spent", 0) + 1
        if converted:
            stats["mythic_surges_converted"] = stats.get("mythic_surges_converted", 0) + 1
    if boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="mythic_surge",
                actor_uid=unit.uid,
                roll_total=new_total,
                dc=target_dc_or_ac,
                passed=converted,
                detail=f"surge_{context_label}:+{surge_roll}(d{sides})",
            ),
            boards,
        )
    return converted, surge_roll, new_total


def resolve_live_shadow_cast(
    caster: UnitV2,
    target: UnitV2,
    shadow_spell_spec: Any,
    base_value: float,
    rng: np.random.Generator,
    round_num: int = 1,
    boards: Optional[Dict[int, BeliefBoardV2]] = None,
    stats: Optional[Dict[str, Any]] = None,
    caster_stat_mod: Optional[int] = None,
    spell_focus_bonus: int = 0,
    solid_shadows: bool = False,
    extra_dc_bonus: int = 0,
    dc_override: Optional[int] = None,
    secondary_save_passed: bool = False,
    secondary_partial_mult: float = 0.5,
) -> Dict[str, Any]:
    """Resolve a live PF1e Shadow Magic Will disbelief save and reality scaling against `target`."""
    params = _normalize_shadow_spec(
        caster,
        shadow_spell_spec,
        caster_stat_mod=caster_stat_mod,
        spell_focus_bonus=spell_focus_bonus,
        solid_shadows=solid_shadows,
        extra_dc_bonus=extra_dc_bonus,
        dc_override=dc_override,
    )
    spell_key = params["spell_key"]
    spec = get_shadow_spell(spell_key)
    dc = compute_shadow_dc(
        spell_key=spell_key,
        caster_stat_mod=params["caster_stat_mod"],
        spell_focus_bonus=params["spell_focus_bonus"],
        extra_dc_bonus=params["extra_dc_bonus"],
        dc_override=params["dc_override"],
    )
    eff_reality = effective_reality_fraction(spell_key, solid_shadows=params["solid_shadows"])

    is_object = ("object" in target.spec.tags) or (target.spec.ctype.strip().lower() == "object")
    tgt_will = target.spec.will + target.conditions.combat_penalties()["saves"]
    if is_object:
        # CRB pp. 340-341: Objects automatically succeed on Will saves to disbelieve illusions
        d20 = 20
        is_nat1 = False
        is_nat20 = True
        total = 20 + tgt_will
        disbelieved = True
    else:
        d20 = int(rng.integers(1, 21))
        is_nat1 = d20 == 1
        is_nat20 = d20 == 20
        total = d20 + tgt_will
        disbelieved = is_nat20 or ((not is_nat1) and (total >= dc))

        if not disbelieved and not is_nat1:
            converted, _, surged_total = try_mythic_reactive_surge(
                target, d20, total, dc, rng, round_num, boards, stats, context_label="shadow_disbelief"
            )
            if converted:
                disbelieved = True
                total = surged_total

    reality_mult = eff_reality if disbelieved else 1.0
    sec_mult = float(secondary_partial_mult) if secondary_save_passed else 1.0
    scaled_value = float(base_value) * reality_mult * sec_mult

    if stats is not None:
        stats["shadow_disbelief_rolls"] = stats.get("shadow_disbelief_rolls", 0) + 1
        if disbelieved:
            stats["shadow_disbelieved"] = stats.get("shadow_disbelieved", 0) + 1
    if boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="save",
                actor_uid=caster.uid,
                target_uid=target.uid,
                roll_total=total,
                save_type="will",
                dc=dc,
                passed=disbelieved,
                is_nat1=is_nat1,
                is_nat20=is_nat20,
                detail=f"shadow_disbelief:{spec.key}:{'disbelieved' if disbelieved else 'believed'}",
            ),
            boards,
        )

    return {
        "spell_key": spec.key,
        "spell_name": spec.name,
        "dc": dc,
        "d20": d20,
        "roll_total": total,
        "target_will_mod": tgt_will,
        "is_nat1": is_nat1,
        "is_nat20": is_nat20,
        "disbelieved": disbelieved,
        "solid_shadows": params["solid_shadows"],
        "effective_reality": eff_reality,
        "reality_multiplier": reality_mult,
        "base_value": float(base_value),
        "scaled_value": scaled_value,
    }


def resolve_live_psychic_cast(
    caster: UnitV2,
    spell_level: int,
    rng: Optional[np.random.Generator] = None,
    round_num: int = 1,
    boards: Optional[Dict[int, BeliefBoardV2]] = None,
    stats: Optional[Dict[str, Any]] = None,
    *,
    cast_defensively: bool = False,
    moved_this_turn: bool = False,
    disruption_damage: int = 0,
    spell_name: str = "",
) -> PsychicCastResolution:
    """Resolve live Psychic spellcasting (ignores ASF/Silence, Emotion fear block, Thought +10/Center Self)."""
    wants_center = bool(_get_t4_attr(caster, "psychic_center_self", True))
    has_thought = bool(_get_t4_attr(caster, "psychic_has_thought_component", True))
    has_emotion = bool(_get_t4_attr(caster, "psychic_has_emotion_component", True))
    has_logical = bool(_get_t4_attr(caster, "psychic_has_logical_spell", False))
    has_emotion_imm = bool(_get_t4_attr(caster, "psychic_has_emotion_immunity", False))
    armor_asf_pct = float(_get_t4_attr(caster, "armor_asf_pct", 0.0) or 0.0)
    in_silence = (
        bool(_get_t4_attr(caster, "in_silence", False))
        or ("silenced" in caster.conditions.active_set())
        or ("silence" in caster.conditions.active_set())
    )

    centered = False
    if has_thought and not has_logical and wants_center and not moved_this_turn:
        if caster.action_budget.can_spend_move():
            centered = caster.action_budget.spend_move()
    caster._psychic_centered_this_turn = centered

    conds = set(caster.conditions.active_set())
    if _get_t4_attr(caster, "emotion_negative", False):
        conds.add("emotion_negative")

    cl = max(1, int(round(caster.spec.cr)))
    stat_mod = max(0, (max(caster.spec.int_val or 10, caster.spec.wis_val or 10) - 10) // 2)
    grappled = caster.grappled_turns > 0 or ("grappled" in conds)
    disruption_dc = (10 + disruption_damage + max(1, spell_level)) if disruption_damage > 0 else None

    ctx = PsychicCastContext(
        spell_level=max(1, spell_level),
        caster_level=cl,
        casting_stat_mod=stat_mod,
        centered=centered,
        has_thought_component=has_thought,
        has_emotion_component=has_emotion,
        armor_asf_pct=armor_asf_pct,
        in_silence=in_silence,
        cast_defensively=cast_defensively,
        grappled=grappled,
        active_conditions=tuple(sorted(conds)),
        disruption_dc_override=disruption_dc,
        has_logical_spell=has_logical,
        has_emotion_immunity=has_emotion_imm,
    )
    res = resolve_psychic_cast(ctx, override_engine=OCCULT_OVERRIDE_ENGINE)

    if stats is not None:
        if not res.can_cast:
            stats["psychic_emotion_blocks"] = stats.get("psychic_emotion_blocks", 0) + 1
        else:
            if res.move_action_consumed:
                stats["psychic_center_self_uses"] = stats.get("psychic_center_self_uses", 0) + 1
            if res.thought_dc_penalty > 0:
                stats["psychic_thought_penalties_applied"] = stats.get("psychic_thought_penalties_applied", 0) + 1

    if not res.can_cast and boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="immune_resist",
                actor_uid=caster.uid,
                detail=res.blocked_reason or "psychic_emotion_blocked",
            ),
            boards,
        )
    return res


def resolve_live_spell_cast_precheck(
    caster: UnitV2,
    spell_level: int,
    rng: np.random.Generator,
    round_num: int,
    boards: Dict[int, BeliefBoardV2],
    stats: Dict[str, Any],
    *,
    cast_defensively: bool = False,
    moved_this_turn: bool = False,
    disruption_damage: int = 0,
    spell_name: str = "",
) -> Tuple[bool, int, Optional[PsychicCastResolution]]:
    """Pre-cast check for Psychic casting (and opt-in Silence/ASF for non-psychics).

    Returns `(can_proceed, thought_dc_penalty, resolution)`.
    """
    is_psychic = bool(_get_t4_attr(caster, "is_psychic_caster", False))
    spell_kind: str = "spell_psychic" if is_psychic else "spell"
    if not resolve_ability_amf_check(spell_kind, caster, None, stats=stats, boards=boards, round_num=round_num):
        return False, 0, None
    armor_asf_pct = float(_get_t4_attr(caster, "armor_asf_pct", 0.0) or 0.0)
    in_silence = (
        bool(_get_t4_attr(caster, "in_silence", False))
        or ("silenced" in caster.conditions.active_set())
        or ("silence" in caster.conditions.active_set())
    )
    if not is_psychic and armor_asf_pct <= 0.0 and not in_silence:
        return True, 0, None

    if is_psychic:
        res = resolve_live_psychic_cast(
            caster,
            spell_level,
            rng=rng,
            round_num=round_num,
            boards=boards,
            stats=stats,
            cast_defensively=cast_defensively,
            moved_this_turn=moved_this_turn,
            disruption_damage=disruption_damage,
            spell_name=spell_name,
        )
        if not res.can_cast:
            return False, res.thought_dc_penalty, res
        if res.concentration_check_needed:
            d20 = int(rng.integers(1, 21))
            total = d20 + res.concentration_bonus
            if total < res.concentration_dc:
                stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
                stats["psychic_concentration_failures"] = stats.get("psychic_concentration_failures", 0) + 1
                if boards:
                    _broadcast_event(
                        CombatEvent(
                            round_num=round_num,
                            kind="cast_spell",
                            actor_uid=caster.uid,
                            roll_total=total,
                            dc=res.concentration_dc,
                            passed=False,
                            detail=f"psychic_conc_fail:{spell_name}",
                        ),
                        boards,
                    )
                return False, res.thought_dc_penalty, res
        return True, res.thought_dc_penalty, res

    # Standard Arcane / non-psychic opt-in Silence or ASF path
    cl = max(1, int(round(caster.spec.cr)))
    stat_mod = max(0, (max(caster.spec.int_val or 10, caster.spec.wis_val or 10) - 10) // 2)
    arc_ctx = PsychicCastContext(
        spell_level=max(1, spell_level),
        caster_level=cl,
        casting_stat_mod=stat_mod,
        armor_asf_pct=armor_asf_pct,
        in_silence=in_silence,
        cast_defensively=cast_defensively,
        grappled=caster.grappled_turns > 0,
    )
    arc_res = resolve_arcane_cast(arc_ctx, override_engine=OCCULT_OVERRIDE_ENGINE)
    if not arc_res.can_cast:
        stats["silence_spell_blocks"] = stats.get("silence_spell_blocks", 0) + 1
        return False, 0, arc_res
    if arc_res.effective_asf_pct > 0.0 and float(rng.random()) * 100.0 < arc_res.effective_asf_pct:
        stats["asf_spell_failures"] = stats.get("asf_spell_failures", 0) + 1
        return False, 0, arc_res
    return True, 0, arc_res


def resolve_live_kinetic_blast(
    attacker: UnitV2,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    *,
    moved_this_turn: bool = False,
    cover: bool = False,
    blast_config_override: Optional[Dict[str, Any]] = None,
    allow_zero_burn_fallback: bool = True,
) -> Dict[str, Any]:
    """Execute a live PF1e Kineticist Kinetic Blast with Gather Power, Infusion Spec, Burn NL, and Elemental Overflow."""
    kstate: Optional[KineticistState] = _get_t4_attr(attacker, "kineticist_state", None)
    if kstate is None:
        raise ValueError(f"Unit {attacker.spec.name!r} has no kineticist_state attached")
    if not target.alive or not attacker.alive:
        return {"fired": False, "damage": 0, "reason": "target_or_attacker_dead"}
    _init_unit_tier4_state(attacker)
    if (
        attacker.__dict__.get("kineticist_unconscious", False)
        or not attacker.conditions.can_act()
        or "nauseated" in attacker.conditions.active_set()
    ):
        return {"fired": False, "damage": 0, "blocked_reason": "unconscious_or_incapacitated"}
    # Kinetic Blast is (Sp): cannot be activated inside an Antimagic Field (CRB p. 244)
    if not resolve_ability_amf_check("sp", attacker, None, stats=stats, boards=boards, round_num=round_num):
        return {"fired": False, "damage": 0, "amf_blocked": True, "blocked_reason": "antimagic_field"}

    kcfg: Dict[str, Any] = dict(blast_config_override or _get_t4_attr(attacker, "kinetic_blast_config", None) or {})
    current_burn = int(attacker.__dict__.get("kineticist_current_burn", kstate.current_burn))

    desired_gather = str(kcfg.get("gather_mode", kstate.gather_mode))
    resolved_gather = bool(kcfg.get("_resolved_gather", False))
    has_free_hands = attacker.action_budget.free_hand_available and not bool(attacker.spec.occupied_limbs)
    is_staggered = "staggered" in attacker.conditions.active_set()
    eff_gather = "none"
    if has_free_hands:
        if desired_gather == "move":
            if (
                not moved_this_turn
                and not is_staggered
                and attacker.action_budget.can_spend_standard()
                and attacker.action_budget.spend_move()
            ):
                eff_gather = "move"
        elif desired_gather in ("full_round", "full_plus_move"):
            if resolved_gather:
                eff_gather = desired_gather
            elif not moved_this_turn and not is_staggered and attacker.action_budget.spend_full_round():
                attacker.pending_cast = PendingCastSpec(
                    kind="kinetic_gather",
                    ability_idx=0,
                    spell_level=max(1, min(9, int(kstate.level) // 2)),
                    anchor=(target.uid, 0),
                    damage_taken=0,
                    casting_time=desired_gather,
                )
                stats["kinetic_gather_power_uses"] = stats.get("kinetic_gather_power_uses", 0) + 1
                return {"fired": False, "damage": 0, "reason": "gathering_full_round_until_next_turn"}
            elif not moved_this_turn and not is_staggered and desired_gather == "full_plus_move":
                return {"fired": False, "damage": 0, "reason": "cannot_gather_full_round"}

    eff_state = replace(
        kstate,
        current_burn=current_burn,
        max_hp=float(attacker.spec.hp),
        blast_kind=str(kcfg.get("blast_kind", kstate.blast_kind)),
        is_composite=bool(kcfg.get("is_composite", kstate.is_composite)),
        raw_infusion_burn=int(kcfg.get("raw_infusion_burn", kstate.raw_infusion_burn)),
        raw_metakinesis_burn=int(kcfg.get("raw_metakinesis_burn", kstate.raw_metakinesis_burn)),
        raw_composite_burn=kcfg.get("raw_composite_burn", kstate.raw_composite_burn),
        gather_mode=eff_gather,
        attack_misc_bonus=int(kcfg.get("attack_misc_bonus", kstate.attack_misc_bonus)),
        sr_penetration_bonus=int(kcfg.get("sr_penetration_bonus", kstate.sr_penetration_bonus)),
        damage_multiplier=float(kcfg.get("damage_multiplier", kstate.damage_multiplier)),
    )

    kres = resolve_kinetic_blast(
        eff_state,
        target_full_ac=target.spec.ac,
        target_touch_ac=target.spec.touch_ac,
        target_sr=target.spec.sr,
    )
    if not kres.can_use_blast and allow_zero_burn_fallback:
        eff_state = replace(
            eff_state,
            is_composite=False,
            raw_infusion_burn=0,
            raw_metakinesis_burn=0,
            raw_composite_burn=0,
            damage_multiplier=1.0,
        )
        kres = resolve_kinetic_blast(
            eff_state,
            target_full_ac=target.spec.ac,
            target_touch_ac=target.spec.touch_ac,
            target_sr=target.spec.sr,
        )

    if not kres.can_use_blast:
        stats["kinetic_burn_blocked"] = stats.get("kinetic_burn_blocked", 0) + 1
        return {"fired": False, "damage": 0, "blocked_reason": kres.blocked_reason, "resolution": kres}

    if eff_gather != "none" and not resolved_gather:
        stats["kinetic_gather_power_uses"] = stats.get("kinetic_gather_power_uses", 0) + 1

    # Apply live burn and unhealable nonlethal damage
    nl_added = eff_state.level * kres.net_burn
    attacker.kineticist_current_burn = kres.total_burn_after
    if nl_added > 0:
        attacker.kineticist_unhealable_nl = int(attacker.__dict__.get("kineticist_unhealable_nl", 0)) + nl_added
        stats["kinetic_burn_taken"] = stats.get("kinetic_burn_taken", 0) + kres.net_burn
        stats["kinetic_nonlethal_taken"] = stats.get("kinetic_nonlethal_taken", 0) + nl_added

    stats["kinetic_blasts_fired"] = stats.get("kinetic_blasts_fired", 0) + 1

    # All Kinetic Blasts (Sp) are suppressed inside target's AMF; Energy blasts also check Spell Immunity/SR!
    if not resolve_ability_amf_check("sp", attacker, target, stats=stats, boards=boards, round_num=round_num):
        _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
        return {"fired": True, "damage": 0, "amf_blocked": True, "sr_blocked": True, "resolution": kres}
    if kres.subject_to_sr and target.spec.spell_immune:
        _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
        return {"fired": True, "damage": 0, "sr_blocked": True, "resolution": kres}

    if kres.subject_to_sr and target.spec.sr > 0:
        sr_d20 = int(rng.integers(1, 21))
        sr_total = sr_d20 + eff_state.level + eff_state.sr_penetration_bonus
        if sr_total < target.spec.sr:
            stats["sr_blocks"] = stats.get("sr_blocks", 0) + 1
            if boards:
                _broadcast_event(
                    CombatEvent(
                        round_num=round_num, kind="sr_block", actor_uid=attacker.uid,
                        target_uid=target.uid, roll_total=sr_total, passed=False, detail="kinetic_energy_sr_block",
                    ),
                    boards,
                )
            _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
            return {"fired": True, "damage": 0, "sr_blocked": True, "resolution": kres}

    # Concealment & hidden check
    atk_see_invis = ("see_invisibility" in attacker.active_wards) and not attacker.in_antimagic_field
    tgt_see_invis = ("see_invisibility" in target.active_wards) and not target.in_antimagic_field
    conc = total_concealment(bmap, attacker, target)
    if target.hidden and not atk_see_invis:
        conc = max(conc, 0.50)
    if conc > 0.0 and float(rng.random()) < conc:
        stats["concealment_misses"] = stats.get("concealment_misses", 0) + 1
        _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
        return {"fired": True, "damage": 0, "concealment_miss": True, "resolution": kres}

    has_uncanny = ("uncanny_dodge" in target.spec.tags) or any("uncanny" in f.lower() for f in target.spec.feats)
    denied_dex = target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny) or (attacker.hidden and not tgt_see_invis)
    if kres.targets_touch_ac:
        base_ac = target.spec.touch_ac if not denied_dex else min(target.spec.touch_ac, target.spec.effective_flat_ac)
        buff_ac = target.buff_touch_bonus()
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
        buff_ac = target.buff_ac_bonus()
    tgt_pfe_active = ("protection_from_evil" in target.active_wards) and not target.in_antimagic_field
    pfe_ac_bonus = 2 if (tgt_pfe_active and attacker.spec.is_evil) else 0
    prone_ac_mod = 4 if target.prone else 0
    tgt_cond_pens = target.conditions.combat_penalties()
    atk_cond_pens = attacker.conditions.combat_penalties()
    eff_ac = base_ac + buff_ac + pfe_ac_bonus - target.charge_ac_pen + target.total_def + (4 if cover else 0) + prone_ac_mod + tgt_cond_pens["ac"]

    d20 = int(rng.integers(1, 21))
    is_nat1 = d20 == 1
    is_nat20 = d20 == 20
    atk_bonus = kres.attack_bonus + attacker.buff_atk_bonus() + atk_cond_pens["attack"]
    total = d20 + atk_bonus
    hit = is_nat20 or ((not is_nat1) and total >= eff_ac)
    if not hit and not is_nat1:
        converted, _, surged_total = try_mythic_reactive_surge(
            attacker, d20, total, eff_ac, rng, round_num, boards, stats, context_label="kinetic_blast"
        )
        if converted:
            hit = True
            total = surged_total

    if boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="attack",
                actor_uid=attacker.uid,
                target_uid=target.uid,
                roll_total=total,
                is_nat1=is_nat1,
                is_nat20=is_nat20,
                hit=hit,
                is_touch=kres.targets_touch_ac,
                detail=f"Kinetic Blast ({kres.blast_kind})",
            ),
            boards,
        )

    dealt = 0
    if hit:
        n_imgs = 0 if (target.hidden and not atk_see_invis) else target.mirror_images_count()
        if n_imgs > 0 and float(rng.random()) >= (1.0 / (n_imgs + 1.0)):
            target.pop_mirror_image()
            stats["images_popped"] = stats.get("images_popped", 0) + 1
            if boards:
                _broadcast_event(
                    CombatEvent(round_num=round_num, kind="image_pop", actor_uid=attacker.uid, target_uid=target.uid, detail="image_absorbed"),
                    boards,
                )
        else:
            dice_dmg = float(sum(int(rng.integers(1, 7)) for _ in range(kres.dice_count)))
            base_dmg = max(1.0, dice_dmg + kres.flat_damage)
            mults: List[int] = []
            if d20 >= 20:
                if int(rng.integers(1, 21)) + atk_bonus >= eff_ac:
                    mults.append(2)
            raw_dmg = base_dmg * eff_state.damage_multiplier + (base_dmg if mults else 0.0)
            dmg_type = str(kcfg.get("dmg_type", "bludgeoning" if kres.blast_kind == "physical" else "fire"))
            mats = frozenset(kcfg.get("materials", ("magic",) if kres.blast_kind == "physical" else ()))
            dealt = _apply_damage_and_emit(
                attacker, target, raw_dmg, dmg_type, mats, 0.0, round_num, boards, rng, stats, units=units
            )
    elif (not is_nat1) and (not target.hidden or atk_see_invis) and target.mirror_images_count() > 0 and total >= eff_ac - 5:
        target.pop_mirror_image()
        stats["images_popped"] = stats.get("images_popped", 0) + 1

    knocked_out = _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
    return {
        "fired": True,
        "hit": hit,
        "damage": dealt,
        "targets_touch_ac": kres.targets_touch_ac,
        "subject_to_sr": kres.subject_to_sr,
        "net_burn": kres.net_burn,
        "unhealable_nl_total": attacker.__dict__.get("kineticist_unhealable_nl", 0),
        "knocked_unconscious": knocked_out,
        "resolution": kres,
    }


def _unit_grid_distance_ft(attacker: UnitV2, target: UnitV2) -> int:
    """Compute exact 2D/3D Euclidean edge-to-edge grid distance in feet (5 ft per square)."""
    dx = max(0, target.x - (attacker.x + attacker.spec.footprint - 1), attacker.x - (target.x + target.spec.footprint - 1))
    dy = max(0, target.y - (attacker.y + attacker.spec.footprint - 1), attacker.y - (target.y + target.spec.footprint - 1))
    dz = abs(attacker.z - target.z)
    dist_sq = math.sqrt(dx * dx + dy * dy + dz * dz)
    return int(round(dist_sq * 5.0))


def resolve_live_firearm_attack(
    attacker: UnitV2,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    *,
    atk_spec: Optional[AttackSpec] = None,
    cover: bool = False,
    firearm_spec_override: Optional[FirearmSpec] = None,
) -> int:
    """Resolve a live PF1e Firearm shot: real BattleMap distance, Touch AC window, misfire, and explosion."""
    if not attacker.alive or not target.alive:
        return 0
    if attacker.prone or not attacker.conditions.can_act() or "nauseated" in attacker.conditions.active_set():
        return 0
    _init_unit_tier4_state(attacker)
    if attacker.__dict__.get("firearm_destroyed", False):
        return 0
    attacker.firearm_ammo_loaded = max(0, int(attacker.__dict__.get("firearm_ammo_loaded", 1)) - 1)

    base_spec: Optional[FirearmSpec] = firearm_spec_override or _get_t4_attr(attacker, "firearm_spec", None)
    if base_spec is None:
        raise ValueError(f"Unit {attacker.spec.name!r} has no firearm_spec attached")

    is_broken = bool(attacker.__dict__.get("firearm_broken", base_spec.is_broken))
    cur_spec = replace(base_spec, is_broken=is_broken)
    dist_ft = _unit_grid_distance_ft(attacker, target)

    # Concealment & hidden check
    atk_see_invis = ("see_invisibility" in attacker.active_wards) and not attacker.in_antimagic_field
    tgt_see_invis = ("see_invisibility" in target.active_wards) and not target.in_antimagic_field
    conc = total_concealment(bmap, attacker, target)
    if target.hidden and not atk_see_invis:
        conc = max(conc, 0.50)

    # Pre-check Touch AC eligibility from firearm engine so we evaluate exact effective AC
    probe_res = resolve_firearm_attack(
        cur_spec,
        attack_bonus=0,
        target_full_ac=target.spec.ac,
        target_touch_ac=target.spec.touch_ac,
        distance_ft=dist_ft,
    )
    targets_touch = probe_res.targets_touch_ac
    if targets_touch:
        stats["firearm_touch_shots"] = stats.get("firearm_touch_shots", 0) + 1

    if conc > 0.0 and float(rng.random()) < conc:
        stats["concealment_misses"] = stats.get("concealment_misses", 0) + 1
        return 0

    has_uncanny = ("uncanny_dodge" in target.spec.tags) or any("uncanny" in f.lower() for f in target.spec.feats)
    denied_dex = target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny) or (attacker.hidden and not tgt_see_invis)
    if targets_touch:
        base_ac = target.spec.touch_ac if not denied_dex else min(target.spec.touch_ac, target.spec.effective_flat_ac)
        buff_ac = target.buff_touch_bonus()
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
        buff_ac = target.buff_ac_bonus()
    tgt_pfe_active = ("protection_from_evil" in target.active_wards) and not target.in_antimagic_field
    pfe_ac_bonus = 2 if (tgt_pfe_active and attacker.spec.is_evil) else 0
    prone_ac_mod = 4 if target.prone else 0
    tgt_cond_pens = target.conditions.combat_penalties()
    atk_cond_pens = attacker.conditions.combat_penalties()
    eff_ac = base_ac + buff_ac + pfe_ac_bonus - target.charge_ac_pen + target.total_def + (4 if cover else 0) + prone_ac_mod + tgt_cond_pens["ac"]

    base_atk = atk_spec.atk if atk_spec is not None else max(1, int(round(attacker.spec.cr)))
    atk_bonus = base_atk + attacker.buff_atk_bonus() + atk_cond_pens["attack"]

    d20 = int(rng.integers(1, 21))
    fres = resolve_firearm_attack(
        cur_spec,
        attack_bonus=atk_bonus,
        target_full_ac=eff_ac,
        target_touch_ac=eff_ac,
        distance_ft=dist_ft,
        d20_roll=d20,
    )
    outcome = fres.roll_outcome or {}
    misfired = bool(outcome.get("misfired", False))

    if misfired:
        stats["firearm_misfires"] = stats.get("firearm_misfires", 0) + 1
        if outcome.get("explosion_triggered", False):
            attacker.firearm_broken = True
            attacker.firearm_destroyed = True
            stats["firearm_explosions"] = stats.get("firearm_explosions", 0) + 1
            splash_dmg = sum(int(rng.integers(1, cur_spec.damage_die_sides + 1)) for _ in range(cur_spec.damage_num_dice))
            if boards:
                _broadcast_event(
                    CombatEvent(
                        round_num=round_num,
                        kind="firearm_explosion",
                        actor_uid=attacker.uid,
                        target_uid=attacker.uid,
                        roll_total=d20,
                        dmg_dealt=splash_dmg,
                        is_touch=targets_touch,
                        detail=f"{cur_spec.name}:exploded",
                    ),
                    boards,
                )
            _apply_damage_and_emit(
                attacker, attacker, float(splash_dmg), "fire", frozenset(), 0.0, round_num, boards, rng, stats, units=units
            )
            return 0
        attacker.firearm_broken = True
        if boards:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num,
                    kind="firearm_misfire",
                    actor_uid=attacker.uid,
                    target_uid=target.uid,
                    roll_total=d20,
                    is_touch=targets_touch,
                    detail=f"{cur_spec.name}:broken",
                ),
                boards,
            )
        return 0

    eff_atk_total = d20 + atk_bonus + fres.range_penalty + (-2 if is_broken else 0) + cur_spec.enhancement_bonus
    hit = bool(outcome.get("hit", False))
    if not hit and d20 != 1 and fres.in_range:
        converted, _, surged_total = try_mythic_reactive_surge(
            attacker, d20, eff_atk_total, eff_ac, rng, round_num, boards, stats, context_label="firearm_attack"
        )
        if converted:
            hit = True
            eff_atk_total = surged_total

    if boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="attack",
                actor_uid=attacker.uid,
                target_uid=target.uid,
                roll_total=eff_atk_total,
                is_nat1=(d20 == 1),
                is_nat20=(d20 == 20),
                hit=hit,
                is_touch=targets_touch,
                detail=cur_spec.name,
            ),
            boards,
        )

    if not hit:
        if (d20 != 1) and (not target.hidden or atk_see_invis) and target.mirror_images_count() > 0 and eff_atk_total >= eff_ac - 5:
            target.pop_mirror_image()
            stats["images_popped"] = stats.get("images_popped", 0) + 1
        return 0

    n_imgs = 0 if (target.hidden and not atk_see_invis) else target.mirror_images_count()
    if n_imgs > 0 and float(rng.random()) >= (1.0 / (n_imgs + 1.0)):
        target.pop_mirror_image()
        stats["images_popped"] = stats.get("images_popped", 0) + 1
        return 0

    dice_roll = sum(int(rng.integers(1, cur_spec.damage_die_sides + 1)) for _ in range(cur_spec.damage_num_dice))
    broken_dmg_pen = -2 if is_broken else 0
    base_roll = max(1.0, float(dice_roll + cur_spec.enhancement_bonus + cur_spec.dex_to_damage + broken_dmg_pen))
    mults: List[int] = []
    confirmed_crit = False
    if d20 >= cur_spec.crit_min:
        eff_atk_bonus = atk_bonus + fres.range_penalty + (-2 if is_broken else 0) + cur_spec.enhancement_bonus
        if int(rng.integers(1, 21)) + eff_atk_bonus >= eff_ac:
            confirmed_crit = True
            mults.append(max(2, cur_spec.crit_mult))

    bonus_dice = atk_spec.bonus_dice_dmg if atk_spec is not None else 0.0
    prec_extra = atk_spec.precision_dmg if atk_spec is not None else 0.0
    non_prec_dmg, prec_dmg = compute_hit_damage(base_roll, mults, precision_dmg=prec_extra, bonus_dice_dmg=bonus_dice)
    mats = atk_spec.materials if atk_spec is not None else (frozenset({"magic"}) if cur_spec.enhancement_bonus > 0 else frozenset())
    dealt = _apply_damage_and_emit(
        attacker, target, non_prec_dmg, "piercing", mats, prec_dmg, round_num, boards, rng, stats, units=units
    )

    # Gunslinger Grit regain on confirmed crit or killing blow (UC p. 9)
    pool: Optional[ResourcePoolState] = _get_t4_attr(attacker, "resource_pool", None)
    if pool is not None and pool.class_name == "gunslinger" and (confirmed_crit or not target.alive):
        if pool.current_points < pool.max_points:
            attacker.resource_pool = replace(pool, current_points=min(pool.max_points, pool.current_points + 1))
            stats["grit_points_regained"] = stats.get("grit_points_regained", 0) + 1
    return dealt


def resolve_live_amazing_initiative(
    unit: UnitV2,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    *,
    extra_action_type: str = "attack",
    atk_spec: Optional[AttackSpec] = None,
    ability_kind: str = "ex",
    allow_sla: Optional[bool] = None,
) -> int:
    """Spend 1 Mythic Power once/round (tier >= 2) for an extra non-spell/non-SLA standard attack (MA p. 15)."""
    mprof: Optional[MythicProfile] = _get_t4_attr(unit, "mythic_profile", None)
    if mprof is None or not unit.alive or not target.alive:
        return 0
    if not unit.conditions.can_act() or "nauseated" in unit.conditions.active_set():
        return 0
    _init_unit_tier4_state(unit)
    if unit.__dict__.get("amazing_initiative_used_round", -1) == round_num:
        return 0

    eff_allow_sla = (
        bool(_get_t4_attr(unit, "amazing_initiative_allow_sla", False))
        if allow_sla is None
        else bool(allow_sla)
    )
    norm_act = extra_action_type.lower().strip()
    norm_kind = normalize_ability_kind(ability_kind)
    is_spell_action = (
        norm_act in ("spell", "cast_spell", "spellcasting")
        or (norm_kind in SPELL_ABILITY_KINDS)
        or (atk_spec is not None and atk_spec.is_spell)
    )
    check_type = "spell" if is_spell_action else "attack"

    mp_rem = int(unit.__dict__.get("mythic_power_remaining", 0))
    m_res = resolve_mythic_turn(
        replace(mprof, mythic_power_remaining=mp_rem),
        use_amazing_initiative=True,
        extra_action_type=check_type,
        override_engine=MYTHIC_POOL_OVERRIDE_ENGINE,
    )
    if not m_res.extra_action_legal or not m_res.amazing_initiative_used:
        if m_res.extra_action_blocked_reason == "amazing_initiative_forbids_casting_spells":
            stats["amazing_initiative_spell_blocks"] = stats.get("amazing_initiative_spell_blocks", 0) + 1
        return 0

    if norm_kind == "sp" and not eff_allow_sla:
        stats["amazing_initiative_sla_blocks"] = stats.get("amazing_initiative_sla_blocks", 0) + 1
        return 0

    # Pick martial melee or ranged/firearm attack if atk_spec not provided
    chosen_atk = atk_spec
    is_firearm = False
    is_kinetic_blast = False
    has_kinetic = _get_t4_attr(unit, "kineticist_state", None) is not None
    if chosen_atk is None:
        if unit.spec.melee_single is not None and not unit.spec.melee_single.is_spell and can_melee_reach(unit, target, bmap):
            chosen_atk = unit.spec.melee_single
            if has_kinetic and ("blast" in chosen_atk.name.lower() or "kinetic" in chosen_atk.name.lower()):
                is_kinetic_blast = True
        elif (
            _get_t4_attr(unit, "firearm_spec", None) is not None
            and not unit.__dict__.get("firearm_destroyed", False)
            and unit.spec.ranged_range_sq > 0
            and unit_dist_3d(unit, target) <= unit.spec.ranged_range_sq
        ):
            chosen_atk = unit.spec.ranged_single
            is_firearm = True
        elif (
            unit.spec.ranged_single is not None
            and not unit.spec.ranged_single.is_spell
            and unit.spec.ranged_range_sq > 0
            and unit_dist_3d(unit, target) <= unit.spec.ranged_range_sq
        ):
            chosen_atk = unit.spec.ranged_single
            if has_kinetic:
                is_kinetic_blast = True
    else:
        is_firearm = (
            _get_t4_attr(unit, "firearm_spec", None) is not None
            and not unit.__dict__.get("firearm_destroyed", False)
            and unit_dist_3d(unit, target) > max(1, unit.spec.reach_sq)
        )
        if has_kinetic and not is_firearm and ("blast" in chosen_atk.name.lower() or "kinetic" in chosen_atk.name.lower()):
            is_kinetic_blast = True

    if chosen_atk is None and not is_firearm:
        return 0
    if chosen_atk is not None and chosen_atk.is_spell:
        stats["amazing_initiative_spell_blocks"] = stats.get("amazing_initiative_spell_blocks", 0) + 1
        return 0

    effective_kind = "sp" if is_kinetic_blast else norm_kind
    ai_policy = "raw_spells_only" if eff_allow_sla else "block_spells_and_sla"
    ai_allowed = (
        bool(resolve_ability_interaction(_to_ability_kind_enum(effective_kind), "amazing_initiative", policy=ai_policy).value)
        if effective_kind in SPELL_ABILITY_KINDS or effective_kind in ("sp", "su", "ex", "na")
        else (effective_kind != "sp" or eff_allow_sla)
    )
    if not ai_allowed:
        if effective_kind == "sp":
            stats["amazing_initiative_sla_blocks"] = stats.get("amazing_initiative_sla_blocks", 0) + 1
        else:
            stats["amazing_initiative_spell_blocks"] = stats.get("amazing_initiative_spell_blocks", 0) + 1
        return 0

    if not resolve_ability_amf_check(effective_kind, unit, target, stats=stats, boards=boards, round_num=round_num):
        return 0

    if is_firearm:
        if unit.prone:
            return 0
        fspec_ai = _get_t4_attr(unit, "firearm_spec", None)
        ammo_ai = int(unit.__dict__.get("firearm_ammo_loaded", 1))
        if ammo_ai <= 0 and fspec_ai is not None:
            r_act = str(getattr(fspec_ai, "reload_action", "standard")).lower()
            cap_ai = max(1, int(getattr(fspec_ai, "capacity", 1)))
            has_free_hand = unit.action_budget.free_hand_available and len(unit.spec.occupied_limbs) < 2
            if r_act == "free" and has_free_hand:
                unit.firearm_ammo_loaded = cap_ai
            elif r_act in ("move", "standard"):
                # Extra standard action reloads the firearm instead of firing an unloaded weapon
                unit.mythic_power_remaining = m_res.mythic_power_after
                unit.amazing_initiative_used_round = round_num
                unit.firearm_ammo_loaded = cap_ai
                stats["amazing_initiative_uses"] = stats.get("amazing_initiative_uses", 0) + 1
                stats["mythic_power_spent"] = stats.get("mythic_power_spent", 0) + 1
                stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                return 0
            else:
                return 0
    elif chosen_atk is not None and not chosen_atk.is_spell and unit.prone:
        if not can_melee_reach(unit, target, bmap) and "crossbow" not in chosen_atk.name.lower():
            return 0

    unit.mythic_power_remaining = m_res.mythic_power_after
    unit.amazing_initiative_used_round = round_num
    stats["amazing_initiative_uses"] = stats.get("amazing_initiative_uses", 0) + 1
    stats["mythic_power_spent"] = stats.get("mythic_power_spent", 0) + 1
    if boards:
        _broadcast_event(
            CombatEvent(
                round_num=round_num,
                kind="amazing_initiative",
                actor_uid=unit.uid,
                target_uid=target.uid,
                detail="extra_standard_attack",
            ),
            boards,
        )
    if is_firearm:
        cov = has_cover(bmap, unit.x, unit.y, unit.spec.footprint, target.x, target.y, target.spec.footprint, units, {unit.uid, target.uid})
        return resolve_live_firearm_attack(unit, target, units, bmap, boards, rng, round_num, stats, atk_spec=chosen_atk, cover=cov)

    flk = is_flanking_v2(unit, target, units, bmap) if can_melee_reach(unit, target, bmap) else False
    cov = False if flk or can_melee_reach(unit, target, bmap) else has_cover(
        bmap, unit.x, unit.y, unit.spec.footprint, target.x, target.y, target.spec.footprint, units, {unit.uid, target.uid}
    )
    return _resolve_single_attack(unit, chosen_atk, target, units, bmap, boards, rng, round_num, stats, flanking=flk, cover=cov)


def resolve_live_rage_cycle(
    unit: UnitV2,
    rounds_raged: int,
    stats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve ending/re-entering Rage for a combatant respecting `rage_cycling_immune` (CRB p. 32)."""
    imm = bool(_get_t4_attr(unit, "rage_cycling_immune", False))
    src = _get_t4_attr(unit, "rage_cycling_source", None)
    res = can_rage_cycle(
        rounds_raged=rounds_raged,
        has_fatigue_immunity=imm,
        immunity_source=src,
        override_engine=MYTHIC_POOL_OVERRIDE_ENGINE,
    )
    if not res["can_reenter_immediately"] and res["fatigue_rounds_remaining"] > 0:
        unit.conditions.apply("fatigued", turns=res["fatigue_rounds_remaining"], is_magical=False)
        if stats is not None:
            stats["rage_fatigue_events"] = stats.get("rage_fatigue_events", 0) + 1
    elif rounds_raged > 0 and res["can_reenter_immediately"]:
        if stats is not None:
            stats["rage_cycles_succeeded"] = stats.get("rage_cycles_succeeded", 0) + 1
    return res


def _extract_target_touch_ac(target: Any) -> int:
    """Resolve target Touch AC from UnitV2, CreatureV2, dict, or int."""
    if isinstance(target, (int, float)):
        return int(round(target))
    if isinstance(target, dict):
        return int(round(target.get("ac_touch", target.get("touch_ac", 10))))
    if hasattr(target, "spec"):
        base_t = int(target.spec.touch_ac)
        buff_t = int(target.buff_touch_bonus()) if hasattr(target, "buff_touch_bonus") else 0
        cond_ac = int(target.conditions.combat_penalties()["ac"]) if hasattr(target, "conditions") else 0
        return base_t + buff_t + cond_ac
    if hasattr(target, "touch_ac"):
        return int(target.touch_ac)
    return 10


def _extract_caster_bab(caster: Any) -> int:
    """Resolve caster BAB from UnitV2, CreatureV2, dict, or fallback."""
    if caster is None:
        return 4
    if isinstance(caster, dict):
        if "bab" in caster:
            return int(caster["bab"])
        if "level" in caster:
            return max(0, int(caster["level"]) // 2)
    if hasattr(caster, "bab"):
        return int(caster.bab)
    if hasattr(caster, "spec"):
        return max(1, int(round(caster.spec.cr * 0.5)))
    if hasattr(caster, "cr"):
        return max(1, int(round(caster.cr * 0.5)))
    return 4


def resolve_live_volley_ray_attack(
    caster: Any,
    target: Any,
    *,
    num_rays: int,
    ray_atk_bonus: int,
    ray_damage_mean: float,
    sneak_attack_mean: float = 0.0,
    allow_deadly_aim: bool = False,
    enforce_paizo_single_precision: bool = True,
    deadly_aim_atk_pen: Optional[int] = None,
    deadly_aim_dmg_bonus: Optional[float] = None,
    target_touch_ac_override: Optional[int] = None,
    crit_range_min: int = 20,
    crit_mult: int = 2,
) -> Dict[str, Any]:
    """Compute exact multi-ray expected DPR under Paizo RAW vs naive per-ray precision / Deadly Aim.

    Paizo FAQ: simultaneous ray volleys (Scorching Ray, Hellfire Ray) apply precision damage
    (Sneak Attack) AT MOST ONCE per volley, and Deadly Aim does not apply to touch attacks.
    """
    touch_ac = int(target_touch_ac_override) if target_touch_ac_override is not None else _extract_target_touch_ac(target)
    n_rays = max(0, int(num_rays))

    if allow_deadly_aim:
        bab = _extract_caster_bab(caster)
        da_steps = 1 + (max(0, bab) // 4)
        da_pen = -da_steps if deadly_aim_atk_pen is None else int(deadly_aim_atk_pen)
        da_dmg = float(2 * da_steps) if deadly_aim_dmg_bonus is None else float(deadly_aim_dmg_bonus)
    else:
        da_pen = 0
        da_dmg = 0.0

    eff_atk = int(ray_atk_bonus) + da_pen
    p_hit = max(0.05, min(0.95, (21.0 - (touch_ac - eff_atk)) / 20.0))
    p_threat_window = (21.0 - max(2, min(20, int(crit_range_min)))) / 20.0
    p_threat_hit = min(p_hit, p_threat_window)
    p_crit = p_threat_hit * p_hit

    per_ray_dmg = float(ray_damage_mean) + da_dmg
    per_ray_base_expected = (p_hit + p_crit * max(0, int(crit_mult) - 1)) * per_ray_dmg
    base_ray_dpr = n_rays * per_ray_base_expected

    p_at_least_one_hit = (1.0 - ((1.0 - p_hit) ** n_rays)) if n_rays > 0 else 0.0
    if enforce_paizo_single_precision:
        precision_apps_expected = p_at_least_one_hit
        precision_dpr = p_at_least_one_hit * float(sneak_attack_mean)
        precision_apps_max = 1 if n_rays > 0 else 0
    else:
        precision_apps_expected = n_rays * p_hit
        precision_dpr = n_rays * p_hit * float(sneak_attack_mean)
        precision_apps_max = n_rays

    total_dpr = base_ray_dpr + precision_dpr
    return {
        "num_rays": n_rays,
        "target_touch_ac": touch_ac,
        "ray_atk_bonus": int(ray_atk_bonus),
        "effective_atk_bonus": eff_atk,
        "deadly_aim_applied": bool(allow_deadly_aim),
        "deadly_aim_atk_pen": da_pen,
        "deadly_aim_dmg_bonus": da_dmg,
        "enforce_paizo_single_precision": bool(enforce_paizo_single_precision),
        "hit_prob_per_ray": round(p_hit, 6),
        "crit_prob_per_ray": round(p_crit, 6),
        "at_least_one_hit_prob": round(p_at_least_one_hit, 6),
        "precision_applications_max": precision_apps_max,
        "precision_applications_expected": round(precision_apps_expected, 6),
        "base_ray_dpr": round(base_ray_dpr, 4),
        "precision_dpr": round(precision_dpr, 4),
        "expected_dpr": round(total_dpr, 4),
    }


def resolve_live_polymorph_ac(
    base_ac: int,
    *,
    melded_armor_bonus: int = 0,
    melded_shield_bonus: int = 0,
    continuous_deflection_bonus: int = 0,
    continuous_natural_bonus: int = 0,
    form_natural_armor: int = 0,
    size_ac_mod: int = 0,
    melds_gear: bool = True,
) -> Dict[str, Any]:
    """Compute exact PF1e Polymorph AC (CRB p. 211): melded armor/shield cease functioning,
    continuous deflection/resistance items stay active, and natural armor does not stack."""
    active_armor = 0 if melds_gear else int(melded_armor_bonus)
    active_shield = 0 if melds_gear else int(melded_shield_bonus)
    disabled_armor = int(melded_armor_bonus) if melds_gear else 0
    disabled_shield = int(melded_shield_bonus) if melds_gear else 0
    active_deflection = int(continuous_deflection_bonus)
    active_natural = max(int(continuous_natural_bonus), int(form_natural_armor))
    effective_ac = (
        int(base_ac)
        + active_armor
        + active_shield
        + active_deflection
        + active_natural
        + int(size_ac_mod)
    )
    touch_ac = int(base_ac) + active_deflection + int(size_ac_mod)
    naive_ac_if_unmelded = (
        int(base_ac)
        + int(melded_armor_bonus)
        + int(melded_shield_bonus)
        + active_deflection
        + active_natural
        + int(size_ac_mod)
    )
    return {
        "effective_ac": effective_ac,
        "touch_ac": touch_ac,
        "melds_gear": bool(melds_gear),
        "active_armor_bonus": active_armor,
        "active_shield_bonus": active_shield,
        "disabled_armor_bonus": disabled_armor,
        "disabled_shield_bonus": disabled_shield,
        "active_deflection_bonus": active_deflection,
        "active_natural_armor": active_natural,
        "size_ac_mod": int(size_ac_mod),
        "naive_ac_if_unmelded": naive_ac_if_unmelded,
        "ac_delta_from_melding": effective_ac - naive_ac_if_unmelded,
    }


def resolve_live_magic_item_use(
    item_kind: str,
    spell_level: int,
    *,
    item_cl: int,
    user_cl: int,
    user_stat_mod: int,
    user_has_slots: bool = True,
    target_save_bonus: Optional[int] = None,
    user_has_spell_on_list: bool = True,
    umd_check_succeeded: bool = False,
) -> Dict[str, Any]:
    """Compute PF1e Scroll vs Wand vs Staff legality, AoO provocation, CL/DC, and save failure rate.

    - Scroll (spell completion): provokes AoO, pinned at item_cl and min DC (10 + SL + SL//2).
    - Wand (spell trigger): no AoO, usable without spell slots (e.g. L1-3 Paladin), pinned at item_cl & min DC.
    - Staff (spell trigger): no AoO, uses max(item_cl, user_cl) and wielder stat mod for DC.
    """
    kind = item_kind.strip().lower()
    sl = max(0, int(spell_level))
    min_stat_mod = sl // 2
    min_dc = 10 + sl + min_stat_mod

    if kind == "staff":
        provokes_aoo = False
        effective_cl = max(int(item_cl), int(user_cl))
        effective_dc = 10 + sl + max(int(user_stat_mod), min_stat_mod)
        usable = bool(user_has_spell_on_list or umd_check_succeeded)
        activation = "spell_trigger"
    elif kind == "wand":
        provokes_aoo = False
        effective_cl = int(item_cl)
        effective_dc = min_dc
        usable = bool(user_has_spell_on_list or umd_check_succeeded)
        activation = "spell_trigger"
    elif kind == "scroll":
        provokes_aoo = True
        effective_cl = int(item_cl)
        effective_dc = min_dc
        usable = bool(
            (user_has_spell_on_list and (user_has_slots or int(user_cl) > 0) and int(user_stat_mod) >= min_stat_mod)
            or umd_check_succeeded
        )
        activation = "spell_completion"
    else:
        provokes_aoo = kind in ("potion", "oil")
        effective_cl = int(item_cl)
        effective_dc = min_dc
        usable = True
        activation = "use_activated"

    save_fail_prob: Optional[float] = None
    if target_save_bonus is not None:
        raw_fail = (effective_dc - int(target_save_bonus) - 1) / 20.0
        save_fail_prob = round(max(0.05, min(0.95, raw_fail)), 6)

    return {
        "item_kind": kind,
        "activation": activation,
        "spell_level": sl,
        "provokes_aoo": provokes_aoo,
        "usable": usable,
        "effective_cl": effective_cl,
        "effective_dc": effective_dc,
        "item_min_cl": int(item_cl),
        "item_min_dc": min_dc,
        "target_save_bonus": int(target_save_bonus) if target_save_bonus is not None else None,
        "save_fail_prob": save_fail_prob,
    }


# ============================================================================
# Tier 1.3 Pure Combat Rules Helpers (Exact Mirror of Lean `CombatRules.lean`)
# ============================================================================

def resolve_additive_multiplier(multipliers: List[int]) -> int:
    """CRB p. 12: PF1e multipliers combine additively (x2 + x2 = x3, x3 + x3 = x5)."""
    valid = [m for m in multipliers if m >= 2]
    if not valid:
        return 1
    return 1 + sum(m - 1 for m in valid)


def compute_hit_damage(
    base_weapon_dmg: float,
    multipliers: List[int],
    precision_dmg: float = 0.0,
    bonus_dice_dmg: float = 0.0,
) -> Tuple[float, float]:
    """CRB p. 184 & Lean `precision_and_bonus_dice_never_multiply`:
    Only base weapon/Str damage multiplies; bonus dice & precision dice NEVER multiply.
    Returns `(non_precision_dmg, precision_dmg)` so precision stays subject to DR/incorporeal."""
    mult = resolve_additive_multiplier(multipliers)
    return (max(1.0, base_weapon_dmg) * mult + max(0.0, bonus_dice_dmg), max(0.0, precision_dmg))


def is_vital_strike_legal(action_kind: str) -> bool:
    """Paizo Vital Strike FAQ & Lean `vital_strike_action_restrictions`:
    Legal ONLY as a standard single attack action; forbidden on charge, full attack, AoO, Cleave, Spring Attack."""
    return action_kind in ("attack", "standard_attack", "move_melee")


def magus_spell_combat_check(free_hand: bool, weapon_crit_mult: int = 2) -> Tuple[bool, int, int]:
    """UM p. 10 & Lean `magus_spell_combat_and_spellstrike_crit`:
    Spell Combat requires a free hand (-2 attack penalty); Spellstrike spell crit is capped at x2."""
    if not free_hand:
        return (False, 0, 2)
    return (True, -2, 2)


def normalize_attack_routine(
    attacker: UnitV2,
    routine: Tuple[AttackSpec, ...],
    is_full_attack: bool = True,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
) -> Tuple[AttackSpec, ...]:
    """Enforces PF1e Bestiary p. 301 & Lean `CombatRules.lean` natural/manufactured attack laws:
    1. Occupied weapon/shield limbs cannot also make natural attacks (`occupied_limbs`).
    2. Mixing manufactured weapons with natural attacks demotes ALL natural attacks to secondary
       (-5 attack, or -2 with Multiattack; 0.5x Str damage when `str_mod > 0`).
    3. A sole primary natural attack gets 1.5x Str damage (`str_mod > 0`).
    4. Haste appends 1 extra attack ONLY for manufactured or primary natural attacks (NEVER secondary!)."""
    occupied = set(attacker.spec.occupied_limbs)
    for a in routine:
        if a.attack_kind == "manufactured" and a.limb_id:
            occupied.add(a.limb_id)

    filtered: List[AttackSpec] = []
    for a in routine:
        if a.attack_kind == "natural" and a.limb_id and a.limb_id in occupied:
            continue  # Blocked: limb already holds a weapon or shield!
        filtered.append(a)

    has_manufactured = any(a.attack_kind == "manufactured" for a in filtered)
    natural_count = sum(1 for a in filtered if a.attack_kind == "natural")
    spec_natural_count = sum(1 for a in attacker.spec.melee_full if a.attack_kind == "natural")
    is_sole_natural = (
        len(filtered) == 1
        and natural_count == 1
        and not has_manufactured
        and spec_natural_count <= 1
    )
    normalized: List[AttackSpec] = []

    for a in filtered:
        if a.attack_kind == "natural":
            demoted = has_manufactured and a.is_primary
            eff_primary = a.is_primary and not has_manufactured
            atk_adj = 0
            dmg_adj = 0.0
            explicit_mult = getattr(a, "str_mult", None)
            if explicit_mult is None:
                nm_l = a.name.lower()
                if "1.5x str" in nm_l or "1.5x_str" in nm_l or "150%" in nm_l:
                    explicit_mult = 1.5
            if demoted or not eff_primary:
                if demoted:
                    atk_adj = -2 if attacker.spec.has_multiattack else -5
                if a.str_mod > 0:
                    if explicit_mult is not None and float(explicit_mult) > 0.5:
                        dmg_adj = -float(int(math.floor(a.str_mod * float(explicit_mult))) - (a.str_mod // 2))
                    elif demoted:
                        dmg_adj = -(a.str_mod - (a.str_mod // 2))
            elif eff_primary and is_sole_natural and a.str_mod > 0:
                # Sole natural attack gets 1.5x Str bonus!
                if explicit_mult is None or float(explicit_mult) < 1.5:
                    dmg_adj = float((a.str_mod * 3) // 2 - a.str_mod)
            elif eff_primary and not is_sole_natural and a.str_mod > 0:
                # Multiple natural attacks: primary gets at most 1.0x Str (CRB p. 302)
                if explicit_mult is not None and float(explicit_mult) > 1.0:
                    dmg_adj = -float(int(math.floor(a.str_mod * float(explicit_mult))) - a.str_mod)
            normalized.append(replace(a, is_primary=eff_primary, atk=a.atk + atk_adj, dmg=max(1.0, a.dmg + dmg_adj)))
        else:
            normalized.append(a)

    # Tier 0 Override: Haste adds 1 extra primary/manufactured attack on a full attack, NEVER a secondary natural!
    if is_full_attack and attacker.has_haste() and normalized:
        for cand in normalized:
            haste_res = override_engine.resolve(
                "haste_extra_attack_allowed",
                {
                    "is_full_attack": True,
                    "has_haste": True,
                    "attack_kind": cand.attack_kind,
                    "is_primary": cand.is_primary,
                },
            )
            if haste_res.status == "RESOLVED" and haste_res.value:
                normalized.append(cand)
                break

    return tuple(normalized)

_SUMMON_BESTIARY_CACHE: Optional[Dict[str, CreatureV2]] = None
_SUMMON_INDEX_CACHE: Optional[Any] = None
_SUMMON_TEMPLATE_SPEC_CACHE: Dict[Tuple[str, str, bool], CreatureV2] = {}


def _resolve_summon_spec(sspec: SummonSpec) -> CreatureV2:
    """Fast cached Bestiary + Template + Augment Summoning resolver (<0.01 ms after warm)."""
    global _SUMMON_BESTIARY_CACHE, _SUMMON_INDEX_CACHE
    key = (sspec.creature_name, sspec.template_name, sspec.augment_summoning)
    if key in _SUMMON_TEMPLATE_SPEC_CACHE:
        return _SUMMON_TEMPLATE_SPEC_CACHE[key]

    if _SUMMON_BESTIARY_CACHE is None:
        from engine.pf1_ingest import load_bestiary_v2
        _SUMMON_BESTIARY_CACHE = load_bestiary_v2()
    from engine.pf1_ingest import find_creature
    try:
        base = find_creature(_SUMMON_BESTIARY_CACHE, sspec.creature_name)
    except KeyError:
        base = find_creature(_SUMMON_BESTIARY_CACHE, "Dire Wolf")

    c = base
    if sspec.template_name:
        # Tier 2.1 Fail-Loud Bestiary 1 Celestial/Fiendish template resolver (fixes ExtremeRT-1 EG-07)
        if sspec.template_name.strip().lower() in ("celestial", "fiendish"):
            c = apply_summon_template_strict(c, sspec.template_name, actual_hd=sspec.actual_hd)
        else:
            if _SUMMON_INDEX_CACHE is None:
                from pf1_sys.rules_compiler import PF1SystemIndex
                _SUMMON_INDEX_CACHE = PF1SystemIndex.load_or_build()
            from pf1_sys.rules_compiler import apply_template
            if not _SUMMON_INDEX_CACHE.lookup_template(sspec.template_name):
                raise UnsupportedTemplateError(f"Unknown summon template '{sspec.template_name}'.")
            c = apply_template(c, sspec.template_name, _SUMMON_INDEX_CACHE)

    if sspec.augment_summoning:
        # Exact PF1e Augment Summoning (CRB p. 118): +4 enhancement Str (+2 atk/dmg) & +4 enhancement Con (+2 HP/HD, +2 Fort)
        hd_actual = getattr(sspec, "actual_hd", 0) or max(1, int(round(c.hp / 8.5)))
        new_m = tuple(replace(a, atk=a.atk + 2, dmg=round(a.dmg + 2.0, 1)) for a in c.melee_full)
        c = replace(
            c,
            name=f"Aug {c.name}",
            hp=c.hp + 2 * hd_actual,
            fort=c.fort + 2,
            cmd=c.cmd + 2,
            melee_full=new_m,
            melee_single=new_m[0] if new_m else c.melee_single,
        )

    c = replace(c, morale_retreat_hp=0.0, tags=c.tags | frozenset({"summoned"}))
    _SUMMON_TEMPLATE_SPEC_CACHE[key] = c
    return c


def spawn_summon_units(
    caster: UnitV2,
    sspec: SummonSpec,
    anchor: Tuple[int, int],
    units: List[UnitV2],
    u_by_id: Dict[int, UnitV2],
    team_units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    threat_grid: IncrementalThreatGrid,
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
) -> List[UnitV2]:
    """Spawns live summoned CreatureV2 tokens onto open tiles near `anchor` and registers zero-leak beliefs."""
    if sspec.is_summoner_sla:
        is_master = bool("master_summoner" in caster.spec.tags or _get_t4_attr(caster, "is_master_summoner", False))
        sla_ok, _, _ = validate_summoner_eidolon_sla_concurrency(
            caster.uid, units, is_master_summoner=is_master, incoming_is_sla=True, override_engine=DEFAULT_OVERRIDE_ENGINE
        )
        if not sla_ok:
            stats["summoner_sla_blocked_by_eidolon"] = stats.get("summoner_sla_blocked_by_eidolon", 0) + 1
            return []
    spec = _resolve_summon_spec(sspec)
    # APG p. 167 (fixes ExtremeRT-1 EG-02): Superior Summoning adds +1 ONLY when base count > 1!
    n_spawn = sspec.count + (1 if (sspec.superior_summoning and sspec.count > 1) else 0)
    fp = spec.footprint
    # Tier 2.1 (EG-04): Pre-validate legal unoccupied squares within spell range before spawning!
    legal_positions = validate_summon_placement(bmap, units, caster, anchor, fp, n_spawn, max(sspec.range_sq, 6))
    if not legal_positions:
        stats["summon_placement_failures"] = stats.get("summon_placement_failures", 0) + 1
        return []

    spawned: List[UnitV2] = []
    next_uid = max((u.uid for u in units), default=200) + 1
    if next_uid < 300:
        next_uid = 300

    for placed_pos in legal_positions:
        su = UnitV2(
            uid=next_uid, team=caster.team, spec=spec,
            x=placed_pos[0], y=placed_pos[1], z=0, hp=spec.hp,
            aoo_left=spec.aoos_per_round,
            is_summon=True, summon_turns_left=sspec.duration, summoner_uid=caster.uid,
            dependent_link=DependentLink(kind="summon", owner_uid=caster.uid, banish_on_owner_ko=False),
        )
        next_uid += 1
        units.append(su)
        u_by_id[su.uid] = su
        team_units.append(su)
        threat_grid.update_unit(su)
        # Register zero-leak visual belief on opposing team's BeliefBoard!
        opps = [o for o in units if o.alive and o.team != caster.team]
        boards[1 - caster.team].initialize_encounter(opps, [su], rng)
        spawned.append(su)

    stats["summons_cast"] = stats.get("summons_cast", 0) + 1
    stats["summons_spawned"] = stats.get("summons_spawned", 0) + len(spawned)
    _broadcast_event(
        CombatEvent(round_num=round_num, kind="cast_spell", actor_uid=caster.uid, detail=sspec.name),
        boards,
    )
    return spawned


def apply_polymorph_to_unit(
    caster: UnitV2,
    pspec: PolymorphSpec,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    threat_grid: IncrementalThreatGrid,
    round_num: int,
    stats: Dict[str, Any],
) -> bool:
    """Transforms `caster` mid-combat into `pspec` form with dynamic footprint, reach, fly, natural attacks & breath."""
    # Official Paizo FAQ #v5748eaic9t5u & Lean `CombatRules.lean`:
    # Non-polymorph actual size spells are suppressed while polymorphed; polymorph replaces actual size
    # while preserving effective weapon-size increases (Lead Blades / Impact / Strong Jaw)!
    base_rank = SIZE_RANK.get((caster.original_spec or caster.spec).size, 0)
    tgt_rank = SIZE_RANK.get(pspec.target_size, base_rank)
    step_delta = tgt_rank - base_rank
    if pspec.is_size_only:
        if not caster.size_ledger.apply_actual_size(step_delta):
            return False
    else:
        if caster.polymorphed_turns > 0 and caster.original_spec is not None:
            # Replace active polymorph cleanly: restore base spec & clamp HP/aoe_uses (no double-poly HP stacking!)
            orig = caster.original_spec
            caster.spec = orig
            caster.hp = min(caster.hp, orig.hp)
            n_orig_aoe = len(orig.aoes)
            caster.aoe_uses = caster.aoe_uses[:n_orig_aoe]
            caster.aoe_cds = caster.aoe_cds[:n_orig_aoe]
            caster.polymorphed_turns = 0
            caster.polymorph_form = ""
            caster.size_ledger.clear_polymorph()
        caster.size_ledger.apply_polymorph(step_delta)
    if caster.original_spec is None:
        caster.original_spec = caster.spec
    base = caster.original_spec
    target_fp = SIZE_FOOTPRINT.get(pspec.target_size, base.footprint)

    # Verify target footprint fits cleanly (try shifting up to 1 square if cramped)
    occ = set()
    for o in units:
        if o.alive and o.uid != caster.uid and o.z == caster.z:
            occ.update(o.footprint_tiles())
    new_x, new_y, eff_fp = caster.x, caster.y, base.footprint
    for dx, dy in ((0, 0), (-1, 0), (0, -1), (1, 0), (0, 1), (-1, -1)):
        ax, ay = caster.x + dx, caster.y + dy
        if 0 <= ax <= bmap.width - target_fp and 0 <= ay <= bmap.height - target_fp:
            if not bmap.footprint_blocked(ax, ay, target_fp):
                tiles = {(ax + ix, ay + iy) for ix in range(target_fp) for iy in range(target_fp)}
                if not (tiles & occ):
                    new_x, new_y, eff_fp = ax, ay, target_fp
                    break

    d_str = pspec.str_bonus // 2
    d_dex = pspec.dex_bonus // 2
    d_con = pspec.con_bonus // 2
    actual_new_size = pspec.target_size if eff_fp == target_fp else base.size
    sz_ac_pen = SIZE_AC_MOD.get(actual_new_size, 0) - SIZE_AC_MOD.get(base.size, 0)
    d_ac = pspec.nac_bonus + d_dex + sz_ac_pen
    d_tac = d_dex + sz_ac_pen
    lvl = max(1, int(round(base.cr)))
    hp_add = max(0, d_con * lvl)

    # Build polymorphed attack routine
    base_atk = base.melee_single.atk if base.melee_single else int(round(base.cr * 0.75)) + 3
    if pspec.natural_attacks:
        new_melee = tuple(
            replace(na, atk=base_atk + d_str + sz_ac_pen, dmg=round(na.dmg + max(2, d_str + 3), 1))
            for na in pspec.natural_attacks
        )
    else:
        new_melee = tuple(
            replace(a, atk=a.atk + d_str + sz_ac_pen, dmg=round(a.dmg + d_str * 1.5 + 1.5, 1))
            for a in base.melee_full
        )

    new_aoes = base.aoes
    if pspec.breath_weapon is not None:
        new_aoes = base.aoes + (pspec.breath_weapon,)
        caster.aoe_uses.append(pspec.breath_weapon.uses)
        caster.aoe_cds.append(0)

    caster.x, caster.y = new_x, new_y
    is_humanoid_poly = ("alter self" in pspec.name.lower()) or ("humanoid" in pspec.form_name.lower())
    use_meld = bool(
        _get_t4_attr(caster, "polymorph_melds_gear", True)
        or _get_t4_attr(caster, "enforce_inherited_rules", False)
        or (not pspec.is_size_only and not is_humanoid_poly)
    )
    melded_arm = int(_get_t4_attr(caster, "melded_armor_bonus", 0) or 0)
    melded_shd = int(_get_t4_attr(caster, "melded_shield_bonus", 0) or 0)
    if use_meld and not pspec.is_size_only and (melded_arm > 0 or melded_shd > 0):
        cont_defl = int(_get_t4_attr(caster, "continuous_deflection_bonus", 0) or 0)
        cont_nat = int(_get_t4_attr(caster, "continuous_natural_bonus", 0) or 0)
        unarmored_base = base.ac - melded_arm - melded_shd - cont_defl - cont_nat
        poly_ac_info = resolve_live_polymorph_ac(
            unarmored_base + d_dex,
            melded_armor_bonus=melded_arm,
            melded_shield_bonus=melded_shd,
            continuous_deflection_bonus=cont_defl,
            continuous_natural_bonus=cont_nat,
            form_natural_armor=pspec.nac_bonus,
            size_ac_mod=sz_ac_pen,
            melds_gear=True,
        )
        new_poly_ac = max(5, poly_ac_info["effective_ac"])
    else:
        new_poly_ac = max(5, base.ac + d_ac)
    caster.spec = replace(
        base,
        name=f"{base.name} [{pspec.form_name}]",
        size=actual_new_size,
        footprint=eff_fp,
        hp=base.hp + hp_add,
        ac=new_poly_ac,
        touch_ac=max(5, base.touch_ac + d_tac),
        fort=base.fort + d_con,
        ref=base.ref + d_dex,
        cmd=base.cmd + d_str + d_dex - sz_ac_pen,
        fly_sq=max(base.fly_sq, pspec.fly_sq),
        reach_sq=max(base.reach_sq, pspec.reach_sq),
        melee_full=new_melee,
        melee_single=new_melee[0] if new_melee else base.melee_single,
        aoes=new_aoes,
        has_pounce=base.has_pounce or pspec.grant_pounce,
        has_grab=base.has_grab or pspec.grant_grab,
        appearance=replace(base.appearance, size=pspec.target_size, footprint=eff_fp, has_visible_wings=pspec.fly_sq > 0),
    )
    caster.hp += hp_add
    caster.polymorphed_turns = pspec.duration
    caster.polymorph_form = pspec.form_name
    threat_grid.update_unit(caster)
    stats["polymorphs_cast"] = stats.get("polymorphs_cast", 0) + 1
    _broadcast_event(
        CombatEvent(round_num=round_num, kind="cast_buff", actor_uid=caster.uid, detail=f"Polymorph: {pspec.form_name}"),
        boards,
    )
    return True


def _broadcast_event(ev: CombatEvent, boards: Dict[int, BeliefBoardV2]) -> None:
    for b in boards.values():
        b.observe_event(ev)


def _apply_damage_and_emit(
    attacker: UnitV2,
    target: UnitV2,
    raw_dmg: float,
    dmg_type: str,
    materials: frozenset,
    is_precision_extra: float,
    round_num: int,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    stats: Dict[str, Any],
    is_aoe: bool = False,
    units: Optional[List[UnitV2]] = None,
    threat_grid: Optional[IncrementalThreatGrid] = None,
) -> int:
    """Applies exact PF1e Swarm immunity, DR, energy immunity/resistance, precision-before-DR, and regen suppression."""
    if not target.alive:
        return 0
    raw_i = max(1, int(round(raw_dmg)))
    blocked = 0
    dealt = raw_i

    # Bestiary Swarm Traits: immune to weapon damage; AoE spells deal +50% damage!
    if target.spec.is_swarm:
        if dmg_type in PHYSICAL_TYPES and not is_aoe and "force" not in materials:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                    target_uid=target.uid, dmg_dealt=0, dmg_blocked=raw_i,
                    dmg_type=dmg_type, detail="swarm_weapon_immune",
                ),
                boards,
            )
            return 0
        if is_aoe:
            dealt = int(round(dealt * 1.5))

    # Energy immunity & resistance
    if dmg_type in ENERGY_TYPES:
        if dmg_type in target.spec.energy_immune:
            dealt = 0
            blocked = raw_i
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                    target_uid=target.uid, dmg_dealt=0, dmg_blocked=raw_i,
                    dmg_type=dmg_type, detail="immune",
                ),
                boards,
            )
            return 0
        res_map = dict(target.spec.energy_resist)
        res_v = res_map.get(dmg_type, 0)
        if res_v > 0:
            blocked = min(dealt, res_v)
            dealt -= blocked
    # Precision / Sneak Attack damage MUST be added BEFORE DR & Incorporeal halving (CRB p. 562; fixes ExtremeRT-2!)
    if is_precision_extra > 0.0:
        if target.spec.precision_immune:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="precision_immune", actor_uid=attacker.uid,
                    target_uid=target.uid, detail="precision_immune",
                ),
                boards,
            )
        else:
            dealt += int(round(is_precision_extra))
            stats["sneak_hits"] += 1

    # Physical Damage Reduction & Incorporeal defenses (CRB p. 562)
    if dmg_type in PHYSICAL_TYPES:
        if target.spec.is_incorporeal:
            if "ghost_touch" in materials or "force" in materials:
                pass  # 100% full damage
            elif "magic" in materials:
                half_blocked = dealt - max(1, dealt // 2) if dealt > 0 else 0
                blocked += half_blocked
                dealt -= half_blocked
            else:
                blocked += dealt
                dealt = 0
        if dealt > 0 and target.spec.dr_amount > 0:
            if target.spec.dr_bypass_all and target.spec.dr_bypass:
                bypassed = target.spec.dr_bypass.issubset(materials)
            else:
                bypassed = bool(target.spec.dr_bypass and (materials & target.spec.dr_bypass))
            if not bypassed:
                dr_blk = min(dealt, target.spec.dr_amount)
                blocked += dr_blk
                dealt -= dr_blk
            else:
                stats["dr_bypasses"] += 1
    elif target.spec.is_incorporeal and dmg_type != "force" and "ghost_touch" not in materials:
        # Corporeal non-force energy/spell effects deal 50% damage to incorporeal targets
        if dealt > 0:
            half_blocked = dealt - max(1, dealt // 2)
            blocked += half_blocked
            dealt -= half_blocked

    # Tier 2.1: Synthesist temporary HP pool absorbs damage BEFORE base HP (UM p. 80)
    hp_dmg = dealt
    if hp_dmg > 0 and target.temp_hp > 0:
        absorbed = min(target.temp_hp, hp_dmg)
        target.temp_hp -= absorbed
        hp_dmg -= absorbed
        stats["temp_hp_absorbed"] = stats.get("temp_hp_absorbed", 0) + absorbed

    # Tier 2.1: Summoner Life Link (APG p. 55) transfers lethal overflow to linked Summoner HP!
    if hp_dmg > 0 and units is not None:
        hp_dmg = handle_life_link_damage(target, hp_dmg, units, stats)

    mprof_tgt: Optional[MythicProfile] = _get_t4_attr(target, "mythic_profile", None)
    if mprof_tgt is not None:
        _init_unit_tier4_state(target)
        death_hp = hard_to_kill_death_hp(mprof_tgt.con_score, is_mythic=mprof_tgt.has_hard_to_kill)
        target.death_hp_threshold = death_hp
        raw_hp = target.hp - hp_dmg
        if raw_hp <= death_hp:
            target.hp = death_hp
            target.is_dead = True
        else:
            target.hp = raw_hp
            target.is_dead = False
            if mprof_tgt.has_hard_to_kill and hp_dmg > 0 and raw_hp <= -mprof_tgt.con_score:
                stats["mythic_hard_to_kill_saves"] = stats.get("mythic_hard_to_kill_saves", 0) + 1
    else:
        target.hp = max(0, target.hp - hp_dmg)

    if _get_t4_attr(target, "kineticist_state", None) is not None:
        _apply_kineticist_unconsciousness(target, round_num, boards, stats)

    # Track damage taken during an active 1-round PendingCast for Concentration DC 10 + damage + spell_level!
    if dealt > 0 and target.pending_cast is not None:
        target.pending_cast.damage_taken += dealt

    # Tier 2.1: Summoner KO immediately banishes linked Eidolon (PZO1131 p. 25), NOT Companions!
    if target.hp <= 0 and units is not None:
        handle_owner_ko_dependents(target, units, threat_grid, stats)

    # Check Regeneration Suppression!
    if dealt > 0 and target.spec.regen_amount > 0 and (dmg_type in target.spec.regen_suppress or (materials & target.spec.regen_suppress)):
        target.regen_suppressed_turns = 2
        stats["regen_suppressions"] += 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="regen", actor_uid=attacker.uid,
                target_uid=target.uid, dmg_dealt=0, dmg_type=dmg_type, detail="suppressed",
            ),
            boards,
        )

    # Exact PF1e Regeneration rule: creature with unsuppressed regeneration cannot be killed by non-suppressing damage!
    if target.spec.regen_amount > 0 and target.regen_suppressed_turns == 0 and target.hp <= 0:
        target.hp = 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="regen", actor_uid=target.uid,
                target_uid=target.uid, dmg_dealt=target.spec.regen_amount, detail="regenerated",
            ),
            boards,
        )

    _broadcast_event(
        CombatEvent(
            round_num=round_num, kind="damage", actor_uid=attacker.uid,
            target_uid=target.uid, dmg_dealt=dealt, dmg_blocked=blocked,
            dmg_type=dmg_type, materials=materials,
            detail="melee" if unit_dist_3d(attacker, target) <= max(1, attacker.spec.reach_sq) else "ranged",
        ),
        boards,
    )
    return dealt


def _check_spell_defenses(
    caster: UnitV2,
    target: UnitV2,
    is_spell: bool,
    subject_to_sr: bool,
    round_num: int,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    stats: Dict[str, Any],
) -> bool:
    """Returns True if spell penetrates Antimagic Field, Spell Immunity, and SR; emits CombatEvents."""
    if not is_spell:
        return True
    # Tier 0 Override: Antimagic Field suppresses spells cast from or into an AMF (CRB p. 244)
    if not resolve_ability_amf_check("spell", caster, target, stats=stats, boards=boards, round_num=round_num):
        return False
    if target.spec.spell_immune:
        stats["spell_immune_blocks"] += 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="immune_resist", actor_uid=caster.uid,
                target_uid=target.uid, detail="spell_immune",
            ),
            boards,
        )
        return False
    if subject_to_sr and target.spec.sr > 0:
        cl = max(1, int(round(caster.spec.cr)))
        d20 = int(rng.integers(1, 21))
        total = d20 + cl + caster.spec.sr_pen
        passed = total >= target.spec.sr
        if not passed:
            stats["sr_blocks"] += 1
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="sr_block", actor_uid=caster.uid,
                    target_uid=target.uid, roll_total=total, passed=False, detail="sr_block",
                ),
                boards,
            )
            return False
        else:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="sr_check", actor_uid=caster.uid,
                    target_uid=target.uid, roll_total=total, passed=True, detail="sr_pass",
                ),
                boards,
            )
    return True


def _resolve_single_attack(
    attacker: UnitV2,
    atk_spec: AttackSpec,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    flanking: bool = False,
    charge: bool = False,
    cover: bool = False,
    extra_multipliers: Optional[List[int]] = None,
) -> int:
    if not target.alive:
        return 0
    if atk_spec.is_spell:
        if not _check_spell_defenses(attacker, target, True, True, round_num, boards, rng, stats):
            return 0

    is_ranged_atk = atk_spec.is_spell or (unit_dist_3d(attacker, target) > max(1, attacker.spec.reach_sq))
    if attacker.prone and is_ranged_atk and not atk_spec.is_spell and "crossbow" not in atk_spec.name.lower():
        return 0
    tgt_pfe_active = ("protection_from_evil" in target.active_wards) and not target.in_antimagic_field
    # Tier 0 Override: Protection from Evil hedges summoned melee (CRB p. 327), EXCEPT Eidolons (PZO1131 p. 25)!
    if tgt_pfe_active and attacker.is_summon and not is_ranged_atk:
        sr_beat = False
        if attacker.spec.sr > 0:
            tgt_cl = max(1, int(round(target.spec.cr)))
            atk_cl = max(1, int(round(attacker.spec.cr)))
            sr_beat = (int(rng.integers(1, 21)) + atk_cl) >= (tgt_cl + 11)
        hedge_res = DEFAULT_OVERRIDE_ENGINE.resolve(
            "pfe_hedges_melee",
            {
                "target_has_pfe": True,
                "attacker_is_summon": True,
                "attacker_beat_sr": sr_beat,
                "attacker_is_eidolon": attacker.is_eidolon or attacker.spec.is_eidolon,
            },
        )
        if hedge_res.status == "RESOLVED" and hedge_res.value:
            stats["pfe_blocks"] = stats.get("pfe_blocks", 0) + 1
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                    target_uid=target.uid, detail="pfe_hedged_summon",
                ),
                boards,
            )
            return 0

    # Concealment & hidden-target miss roll (negated by active See Invisibility ward!)
    atk_see_invis = ("see_invisibility" in attacker.active_wards) and not attacker.in_antimagic_field
    tgt_see_invis = ("see_invisibility" in target.active_wards) and not target.in_antimagic_field
    conc = total_concealment(bmap, attacker, target)
    if target.hidden and not atk_see_invis:
        conc = max(conc, 0.50)
    if conc > 0.0 and float(rng.random()) < conc:
        stats["concealment_misses"] += 1
        return 0

    has_uncanny = ("uncanny_dodge" in target.spec.tags) or any("uncanny" in f.lower() for f in target.spec.feats)
    denied_dex = target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny) or (attacker.hidden and not tgt_see_invis)
    if atk_spec.is_touch:
        base_ac = target.spec.touch_ac if not denied_dex else min(target.spec.touch_ac, target.spec.effective_flat_ac)
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
    buff_ac = target.buff_touch_bonus() if atk_spec.is_touch else target.buff_ac_bonus()
    pfe_ac_bonus = 2 if (tgt_pfe_active and attacker.spec.is_evil) else 0
    prone_ac_mod = (4 if is_ranged_atk else -4) if target.prone else 0
    tgt_cond_pens = target.conditions.combat_penalties()
    atk_cond_pens = attacker.conditions.combat_penalties()
    eff_ac = base_ac + buff_ac + pfe_ac_bonus - target.charge_ac_pen + target.total_def + (4 if cover else 0) + prone_ac_mod + tgt_cond_pens["ac"]

    d20 = int(rng.integers(1, 21))
    is_nat1 = d20 == 1
    is_nat20 = d20 == 20
    prone_atk_pen = -4 if (attacker.prone and not is_ranged_atk) else 0
    # Tier 2.1: Hunter Tactics / Teamwork Feats (Pack Flanking + Outflank + Precise Strike)
    flank_bonus, outflank_crit_aoo, precise_strike_dmg = resolve_teamwork_flank_bonus(
        attacker, target, units, bmap, flanking
    )
    bonus = atk_spec.atk + attacker.buff_atk_bonus() + flank_bonus + (2 if charge else 0) + prone_atk_pen + atk_cond_pens["attack"]
    total = d20 + bonus
    hit = is_nat20 or ((not is_nat1) and total >= eff_ac)
    if (not hit) and (not is_nat1) and (_get_t4_attr(attacker, "mythic_profile", None) is not None):
        converted, _, surged_total = try_mythic_reactive_surge(
            attacker, d20, total, eff_ac, rng, round_num, boards, stats, context_label="attack"
        )
        if converted:
            hit = True
            total = surged_total

    _broadcast_event(
        CombatEvent(
            round_num=round_num, kind="attack", actor_uid=attacker.uid,
            target_uid=target.uid, roll_total=total, is_nat1=is_nat1, is_nat20=is_nat20,
            hit=hit, is_touch=atk_spec.is_touch, detail=atk_spec.name,
        ),
        boards,
    )
    if not hit:
        if (not is_nat1) and (not target.hidden or atk_see_invis) and target.mirror_images_count() > 0 and total >= eff_ac - 5:
            target.pop_mirror_image()
            stats["images_popped"] = stats.get("images_popped", 0) + 1
            _broadcast_event(
                CombatEvent(round_num=round_num, kind="image_pop", actor_uid=attacker.uid, target_uid=target.uid, detail="near_miss_pop"),
                boards,
            )
        return 0

    n_imgs = 0 if (target.hidden and not atk_see_invis) else target.mirror_images_count()
    if n_imgs > 0 and float(rng.random()) >= (1.0 / (n_imgs + 1.0)):
        target.pop_mirror_image()
        stats["images_popped"] = stats.get("images_popped", 0) + 1
        _broadcast_event(
            CombatEvent(round_num=round_num, kind="image_pop", actor_uid=attacker.uid, target_uid=target.uid, detail="image_absorbed"),
            boards,
        )
        return 0

    # Tier 1.3 Additive Multiplier & Non-Multiplied Bonus/Precision Dice (CRB pp. 12, 184, 562)
    base_roll = max(1.0, atk_spec.dmg * float(rng.uniform(0.78, 1.22)))
    mults: List[int] = list(extra_multipliers) if extra_multipliers else []
    confirmed_crit = False
    if d20 >= atk_spec.crit_range_min:
        confirm = int(rng.integers(1, 21)) + bonus >= eff_ac
        if confirm:
            confirmed_crit = True
            mults.append(max(2, int(round(atk_spec.crit_mult))))

    sneak_extra = atk_spec.precision_dmg + precise_strike_dmg
    if (flank_bonus > 0 or denied_dex) and attacker.spec.has_sneak and attacker.spec.sneak_dice > 0:
        sneak_extra += float(sum(int(rng.integers(1, 7)) for _ in range(attacker.spec.sneak_dice)))

    non_prec_dmg, prec_dmg = compute_hit_damage(
        base_roll, mults, precision_dmg=sneak_extra, bonus_dice_dmg=atk_spec.bonus_dice_dmg
    )
    shadow_disbelieved_atk = False
    shadow_reality_mult = 1.0
    if atk_spec.is_spell:
        s_spec = _should_apply_shadow_magic(attacker, atk_spec.name)
        if s_spec is not None:
            sh_res = resolve_live_shadow_cast(
                attacker, target, s_spec, base_value=1.0, rng=rng, round_num=round_num, boards=boards, stats=stats
            )
            shadow_disbelieved_atk = bool(sh_res["disbelieved"])
            shadow_reality_mult = float(sh_res["reality_multiplier"])
            non_prec_dmg *= shadow_reality_mult
            prec_dmg *= shadow_reality_mult
    if confirmed_crit and outflank_crit_aoo:
        # Outflank (APG p. 165): confirmed crit grants linked flanking ally an immediate AoO!
        non_prec_dmg += base_roll * 0.65
        stats["outflank_aoos"] = stats.get("outflank_aoos", 0) + 1

    dealt = _apply_damage_and_emit(
        attacker, target, non_prec_dmg, atk_spec.dmg_type, atk_spec.materials,
        prec_dmg, round_num, boards, rng, stats, units=units
    )
    eff_drain_levels = int(atk_spec.energy_drain_levels * shadow_reality_mult) if shadow_disbelieved_atk else atk_spec.energy_drain_levels
    if dealt > 0 and eff_drain_levels > 0 and target.alive:
        nl = target.conditions.apply_negative_levels(
            eff_drain_levels,
            active_wards=target.active_wards,
            in_antimagic_field=target.in_antimagic_field,
        )
        if nl > 0:
            target.hp = max(0, target.hp - 5 * nl)
            stats["negative_levels_inflicted"] = stats.get("negative_levels_inflicted", 0) + nl
    if dealt > 0 and atk_spec.has_grab and not shadow_disbelieved_atk and target.alive and target.grappled_turns == 0:
        g_out, c_dealt = resolve_umr_grab_and_constrict(attacker, target, rng, constrict_dmg=attacker.spec.constrict_dmg)
        if c_dealt > 0:
            stats["constrict_dmg_dealt"] = stats.get("constrict_dmg_dealt", 0) + c_dealt
    if dealt > 0 and atk_spec.has_trip and not shadow_disbelieved_atk and target.alive and not target.prone and target.z == 0:
        if int(rng.integers(1, 21)) + atk_spec.atk >= target.spec.cmd:
            target.prone = True
            stats["trips_landed"] = stats.get("trips_landed", 0) + 1
    return dealt


def _check_spell_interrupt(
    caster: UnitV2,
    spell_level: int,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
) -> bool:
    """Fires any opponent's Readied Spell Interrupt; returns True if spell fizzles!"""
    from engine.spatial import has_los
    for opp in units:
        if not opp.alive or opp.team == caster.team or not opp.ready_interrupt:
            continue
        if opp.spec.ranged_single is None:
            continue
        if unit_dist_3d(opp, caster) > opp.spec.ranged_range_sq:
            continue
        if not has_los(bmap, opp.x, opp.y, opp.spec.footprint, caster.x, caster.y, caster.spec.footprint):
            continue
        opp.ready_interrupt = False
        dmg = _resolve_single_attack(
            opp, opp.spec.ranged_single, caster, units, bmap, boards, rng, round_num, stats
        )
        if not caster.alive:
            return True
        if dmg > 0:
            cl = max(1, int(round(caster.spec.cr)))
            thought_pen = 0
            if _get_t4_attr(caster, "is_psychic_caster", False):
                has_thought = bool(_get_t4_attr(caster, "psychic_has_thought_component", True))
                has_logical = bool(_get_t4_attr(caster, "psychic_has_logical_spell", False))
                centered = bool(caster.__dict__.get("_psychic_centered_this_turn", False))
                if has_thought and not has_logical and not centered:
                    thought_pen = 10
            conc_roll = int(rng.integers(1, 21)) + cl + 4
            if conc_roll < 10 + dmg + max(1, spell_level) + thought_pen:
                stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
                return True
    return False


def _trigger_aoos(
    provoker: UnitV2,
    prev_pos: Tuple[int, int],
    prev_z: int,
    units: List[UnitV2],
    bmap: BattleMap,
    threat_grid: IncrementalThreatGrid,
    controllers: Dict[int, V2TacticalController],
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    max_aoos: int = 99,
    is_movement: bool = True,
) -> int:
    enemy_team = 1 - provoker.team
    cand_uids = threat_grid.threateners_at(
        enemy_team, prev_pos[0], prev_pos[1], provoker.spec.footprint, prev_z, require_aoo_ready=True
    )
    if not cand_uids:
        return 0
    u_by_id = {u.uid: u for u in units}
    taken = 0
    total_dmg = 0
    for ruid in sorted(cand_uids):
        if taken >= max_aoos or not provoker.alive:
            break
        reactor = u_by_id.get(ruid)
        if reactor is None or not reactor.alive or reactor.aoo_left <= 0 or reactor.spec.melee_single is None:
            continue
        # PF1e Acrobatics Tumble through threatened squares (vs reactor CMD)
        if is_movement and provoker.spec.acrobatics_mod >= 4:
            if int(rng.integers(1, 21)) + provoker.spec.acrobatics_mod >= reactor.spec.cmd:
                stats["tumbles_succeeded"] = stats.get("tumbles_succeeded", 0) + 1
                continue
        ctrl = controllers[reactor.team]
        if ctrl.should_take_aoo(reactor, provoker, units, bmap, boards[reactor.team]):
            reactor.aoo_left -= 1
            threat_grid.update_unit(reactor)
            taken += 1
            stats["aoos_taken"] += 1
            dealt = _resolve_single_attack(
                reactor, reactor.spec.melee_single, provoker, units, bmap, boards, rng, round_num, stats
            )
            total_dmg += dealt
            if not provoker.alive:
                threat_grid.update_unit(provoker)
        else:
            stats["aoos_held"] += 1
    return total_dmg


def _place_team(
    specs: List[CreatureV2],
    team: int,
    start_uid: int,
    bmap: BattleMap,
) -> List[UnitV2]:
    """Deterministic clean multi-square placement on left (team 0) or right (team 1) of map."""
    units: List[UnitV2] = []
    occ: set = set()
    x_cols = (1, 2, 0, 3) if team == 0 else (bmap.width - 2, bmap.width - 3, bmap.width - 1, bmap.width - 4)
    y_center = bmap.height // 2
    y_offsets = [0, -2, 2, -4, 4, -1, 1, -3, 3]

    for idx, sp in enumerate(specs):
        fp = sp.footprint
        placed = False
        for xc in x_cols:
            ax = min(max(0, xc - (fp - 1 if team == 1 else 0)), bmap.width - fp)
            for yo in y_offsets:
                ay = min(max(0, y_center + yo - fp // 2), bmap.height - fp)
                tiles = {(ax + dx, ay + dy) for dx in range(fp) for dy in range(fp)}
                if not bmap.footprint_blocked(ax, ay, fp) and not (tiles & occ):
                    occ |= tiles
                    units.append(
                        UnitV2(
                            uid=start_uid + idx, team=team, spec=sp,
                            x=ax, y=ay, z=0, hp=sp.hp, aoo_left=sp.aoos_per_round,
                        )
                    )
                    placed = True
                    break
            if placed:
                break
        if not placed:
            # Fallback scan
            for ax in range(bmap.width - fp + 1):
                for ay in range(bmap.height - fp + 1):
                    tiles = {(ax + dx, ay + dy) for dx in range(fp) for dy in range(fp)}
                    if not bmap.footprint_blocked(ax, ay, fp) and not (tiles & occ):
                        occ |= tiles
                        units.append(
                            UnitV2(
                                uid=start_uid + idx, team=team, spec=sp,
                                x=ax, y=ay, z=0, hp=sp.hp, aoo_left=sp.aoos_per_round,
                            )
                        )
                        placed = True
                        break
                if placed:
                    break
    # Tier 2.1: Automatically wire declarative DependentLink bindings (`owner_slot_idx >= 0`)!
    for idx, u in enumerate(units):
        sp = u.spec
        if sp.owner_slot_idx >= 0 and sp.owner_slot_idx < len(units):
            kind = sp.dependent_kind or ("eidolon" if sp.is_eidolon else "animal_companion")
            u.dependent_link = DependentLink(
                kind=kind,
                owner_uid=units[sp.owner_slot_idx].uid,
                banish_on_owner_ko=(kind == "eidolon"),
                life_link_active=sp.life_link_active,
                share_spells=sp.share_spells,
                shared_teamwork_feats=sp.shared_teamwork_feats,
            )
    return units


# ============================================================================
# Main v2 Battle Runner
# ============================================================================

def run_battle_v2(
    team0_specs: List[CreatureV2],
    team1_specs: List[CreatureV2],
    ctrl0: V2TacticalController,
    ctrl1: V2TacticalController,
    seed: int = 42,
    bmap: Optional[BattleMap] = None,
    belief_mode0: str = "realistic",
    belief_mode1: str = "realistic",
    max_rounds: int = 16,
    record_receipts: bool = False,
    team0_tier4: Optional[Sequence[Optional[Tier4CombatConfig]]] = None,
    team1_tier4: Optional[Sequence[Optional[Tier4CombatConfig]]] = None,
    tier4_by_name: Optional[Dict[str, Tier4CombatConfig]] = None,
    tier4_by_uid: Optional[Dict[int, Tier4CombatConfig]] = None,
) -> Dict[str, Any]:
    rng = np.random.default_rng(seed)
    bm = bmap.copy() if bmap is not None else BattleMap(12, 12)

    t0_units = _place_team(team0_specs, team=0, start_uid=0, bmap=bm)
    t1_units = _place_team(team1_specs, team=1, start_uid=100, bmap=bm)
    units = t0_units + t1_units
    u_by_id = {u.uid: u for u in units}

    # Opt-in Tier 4 configuration attachment (strictly no-op when unconfigured)
    for idx, u in enumerate(t0_units):
        cfg = None
        if team0_tier4 is not None and idx < len(team0_tier4) and team0_tier4[idx] is not None:
            cfg = team0_tier4[idx]
        elif tier4_by_uid is not None and u.uid in tier4_by_uid:
            cfg = tier4_by_uid[u.uid]
        elif tier4_by_name is not None and u.spec.name in tier4_by_name:
            cfg = tier4_by_name[u.spec.name]
        if cfg is not None:
            attach_tier4_config(u, cfg)
        else:
            _init_unit_tier4_state(u)
    for idx, u in enumerate(t1_units):
        cfg = None
        if team1_tier4 is not None and idx < len(team1_tier4) and team1_tier4[idx] is not None:
            cfg = team1_tier4[idx]
        elif tier4_by_uid is not None and u.uid in tier4_by_uid:
            cfg = tier4_by_uid[u.uid]
        elif tier4_by_name is not None and u.spec.name in tier4_by_name:
            cfg = tier4_by_name[u.spec.name]
        if cfg is not None:
            attach_tier4_config(u, cfg)
        else:
            _init_unit_tier4_state(u)

    # Initialize independent Zero-Leak BeliefBoards
    boards = {
        0: BeliefBoardV2(team=0, mode=belief_mode0),
        1: BeliefBoardV2(team=1, mode=belief_mode1),
    }
    boards[0].initialize_encounter(t0_units, t1_units, rng)
    boards[1].initialize_encounter(t1_units, t0_units, rng)

    controllers = {0: ctrl0, 1: ctrl1}
    threat_grid = IncrementalThreatGrid(bm, units)

    # Initiative order
    inits = {u.uid: int(rng.integers(1, 21)) + u.spec.init_mod + 0.01 * u.spec.init_mod for u in units}
    base_order = sorted([u.uid for u in units], key=lambda uid: inits[uid], reverse=True)

    stats: Dict[str, Any] = {
        "rounds": 0,
        "aoe_casts": 0,
        "aoe_ff_hits": 0,
        "aoe_multi_hits": 0,
        "flank_attacks": 0,
        "total_melee_attacks": 0,
        "delays_used": 0,
        "heals_cast": 0,
        "buffs_cast": 0,
        "terrains_cast": 0,
        "probes_used": 0,
        "aoos_taken": 0,
        "aoos_held": 0,
        "retreats": 0,
        "dr_bypasses": 0,
        "sr_blocks": 0,
        "spell_immune_blocks": 0,
        "regen_suppressions": 0,
        "sneak_hits": 0,
        "concealment_misses": 0,
        "trips_landed": 0,
        "tumbles_succeeded": 0,
        "spells_interrupted": 0,
        "stealth_hides": 0,
        "summons_cast": 0,
        "summons_spawned": 0,
        "polymorphs_cast": 0,
        "images_popped": 0,
        # Tier 4 opt-in telemetry counters
        "shadow_disbelief_rolls": 0,
        "shadow_disbelieved": 0,
        "psychic_emotion_blocks": 0,
        "psychic_center_self_uses": 0,
        "psychic_thought_penalties_applied": 0,
        "kinetic_burn_taken": 0,
        "kinetic_blasts_fired": 0,
        "kineticist_unconscious_events": 0,
        "mythic_surges_used": 0,
        "mythic_surges_converted": 0,
        "amazing_initiative_uses": 0,
        "amazing_initiative_spell_blocks": 0,
        "amazing_initiative_sla_blocks": 0,
        "amf_ability_blocks": 0,
        "mythic_hard_to_kill_saves": 0,
        "firearm_touch_shots": 0,
        "firearm_misfires": 0,
        "firearm_explosions": 0,
        "turn_latencies_ms": [],
    }
    receipts: List[Dict[str, Any]] = []
    turn_snapshots: List[Dict[str, Any]] = []

    for rnd in range(1, max_rounds + 1):
        stats["rounds"] = rnd
        bm.tick_modifiers()

        # Reset AoOs & tick buffs/conditions/cooldowns/regen/stealth at round start
        for u in units:
            if not u.alive:
                continue
            if rnd == 1:
                u.conditions.flat_footed = True
            else:
                u.conditions.tick()
            u.aoo_left = u.spec.aoos_per_round
            u.charge_ac_pen = 0
            u.total_def = 0
            u.ready_interrupt = False
            u._psychic_centered_this_turn = False
            for i in range(len(u.aoe_cds)):
                if u.aoe_cds[i] > 0:
                    u.aoe_cds[i] -= 1
            for ab in u.active_buffs:
                ab.turns_left -= 1
            u.active_buffs = [ab for ab in u.active_buffs if ab.turns_left > 0 and (ab.mirror_images > 0 or "mirror image" not in ab.name.lower())]
            # Tick Summon duration & Polymorph duration cleanly
            if u.is_summon and u.summon_turns_left > 0:
                u.summon_turns_left -= 1
                if u.summon_turns_left <= 0:
                    u.hp = 0
                    threat_grid.update_unit(u)
                    continue
            if u.polymorphed_turns > 0:
                u.polymorphed_turns -= 1
                if u.polymorphed_turns <= 0 and u.original_spec is not None:
                    u.spec = u.original_spec
                    u.hp = min(u.hp, u.spec.hp)
                    u.polymorph_form = ""
                    u.original_spec = None
                    u.size_ledger.clear_polymorph()
            # Expire invisibility hidden flag if buff expired; otherwise Perception check or stealth drift
            if u.hidden:
                still_invis = any("invisibility" in ab.name.lower() for ab in u.active_buffs)
                if not still_invis:
                    u.hidden = False
                    _broadcast_event(
                        CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"),
                        boards,
                    )
                else:
                    # Opponents get passive Perception check vs moving invisible DC (20 + stealth//2)
                    spotted = False
                    for opp in units:
                        if opp.alive and opp.team != u.team:
                            if int(rng.integers(1, 21)) + opp.spec.perception_mod >= 20 + max(0, u.spec.stealth_mod // 2):
                                spotted = True
                                break
                    if spotted:
                        _broadcast_event(
                            CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"),
                            boards,
                        )
                    else:
                        _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_drift", actor_uid=u.uid), boards)

            # Regeneration / Fast Healing
            if u.spec.regen_amount > 0 and u.hp < u.spec.hp:
                if u.regen_suppressed_turns > 0:
                    u.regen_suppressed_turns -= 1
                else:
                    healed = min(u.spec.regen_amount, u.spec.hp - u.hp)
                    u.hp += healed
                    _sync_kineticist_consciousness_on_heal(u)
                    _broadcast_event(
                        CombatEvent(
                            round_num=rnd, kind="regen", actor_uid=u.uid,
                            target_uid=u.uid, dmg_dealt=healed, detail="regenerated",
                        ),
                        boards,
                    )
            elif u.spec.fast_heal > 0 and u.hp < u.spec.hp:
                u.hp = min(u.spec.hp, u.hp + u.spec.fast_heal)
                _sync_kineticist_consciousness_on_heal(u)

            threat_grid.update_unit(u)

        # Dynamic turn queue supporting universal Delay-for-Flank!
        queue: List[Tuple[int, bool]] = [(uid, True) for uid in base_order]
        delayed_waiting: List[int] = []

        while queue or delayed_waiting:
            if not any(u.alive and not u.is_summon for u in t0_units) or not any(u.alive and not u.is_summon for u in t1_units):
                break
            if not queue:
                # Wake any remaining delayed units at end of round
                queue = [(duid, False) for duid in delayed_waiting]
                delayed_waiting = []

            uid, can_delay = queue.pop(0)
            u = u_by_id[uid]
            if not u.alive:
                continue
            u.conditions.clear_flat_footed()
            u.action_budget.start_turn()

            # Tier 1.1: Resolve pending 1-round cast (e.g., Summon Monster or Kineticist full-round gather) at start of caster's NEXT turn!
            if u.pending_cast is not None:
                pc = u.pending_cast
                u.pending_cast = None
                interrupted = False
                if pc.damage_taken > 0:
                    if pc.kind == "kinetic_gather":
                        kstate_pc = _get_t4_attr(u, "kineticist_state", None)
                        conc_bonus = (int(kstate_pc.level) + int(kstate_pc.con_mod)) if kstate_pc is not None else (max(1, int(round(u.spec.cr))) + 4)
                    else:
                        conc_bonus = max(1, int(round(u.spec.cr))) + 4
                    thought_pen = 0
                    if pc.kind != "kinetic_gather" and _get_t4_attr(u, "is_psychic_caster", False):
                        has_thought = bool(_get_t4_attr(u, "psychic_has_thought_component", True))
                        has_logical = bool(_get_t4_attr(u, "psychic_has_logical_spell", False))
                        if has_thought and not has_logical:
                            thought_pen = 10
                    conc_roll = int(rng.integers(1, 21)) + conc_bonus
                    if conc_roll < 10 + pc.damage_taken + max(1, pc.spell_level) + thought_pen:
                        interrupted = True
                        stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
                if (not interrupted) and pc.kind == "summon":
                    sspec = u.spec.summons[pc.ability_idx]
                    team_list = t0_units if u.team == 0 else t1_units
                    spawned = spawn_summon_units(u, sspec, pc.anchor, units, u_by_id, team_list, bm, boards, threat_grid, rng, rnd, stats)
                    for su in spawned:
                        base_order.append(su.uid)
                        queue.insert(0, (su.uid, False))
                elif (
                    (not interrupted)
                    and pc.kind == "kinetic_gather"
                    and u.alive
                    and u.conditions.can_act()
                    and "nauseated" not in u.conditions.active_set()
                    and not u.__dict__.get("kineticist_unconscious", False)
                ):
                    tgt_pc = u_by_id.get(pc.anchor[0])
                    if tgt_pc is None or not tgt_pc.alive:
                        opp_cands = [
                            e for e in units
                            if e.alive and e.team != u.team
                            and (u.spec.ranged_range_sq <= 0 or unit_dist_3d(u, e) <= u.spec.ranged_range_sq)
                        ]
                        tgt_pc = min(opp_cands, key=lambda e: unit_dist_3d(u, e)) if opp_cands else None
                    if tgt_pc is not None and tgt_pc.alive:
                        is_stag_pc = "staggered" in u.conditions.active_set()
                        if pc.casting_time == "full_plus_move" and (not is_stag_pc) and u.action_budget.spend_move():
                            ready_gather = "full_plus_move"
                        else:
                            ready_gather = "full_round"
                        if u.action_budget.spend_standard():
                            cov_pc = has_cover(bm, u.x, u.y, u.spec.footprint, tgt_pc.x, tgt_pc.y, tgt_pc.spec.footprint, units, {u.uid, tgt_pc.uid})
                            kcfg_ov = dict(_get_t4_attr(u, "kinetic_blast_config", None) or {})
                            kcfg_ov["gather_mode"] = ready_gather
                            kcfg_ov["_resolved_gather"] = True
                            resolve_live_kinetic_blast(
                                u, tgt_pc, units, bm, boards, rng, rnd, stats,
                                moved_this_turn=True, cover=cov_pc, blast_config_override=kcfg_ov,
                            )
                            if not tgt_pc.alive:
                                threat_grid.update_unit(tgt_pc)

            # Tier 1.2: Tick active poisons/diseases/curses & check negative-level death threshold (CRB p. 562)
            if u.conditions.afflictions:
                u.conditions.tick_afflictions({"fort": u.spec.fort, "ref": u.spec.ref, "will": u.spec.will}, rng)
            if u.conditions.is_dead_from_negative_levels(u.effective_hit_dice()):
                u.hp = 0
                threat_grid.update_unit(u)
                continue

            if u.debuff_turns > 0:
                u.debuff_turns -= 1
                continue
            if not u.conditions.can_act():
                continue
            if u.grappled_turns > 0:
                u.grappled_turns -= 1
                continue

            ctrl = controllers[u.team]
            # Exact set of same-team allies who have NOT acted yet this round (prevents useless delays!)
            pending_ally_uids = {
                quid for quid, _ in queue
                if u_by_id[quid].alive and u_by_id[quid].team == u.team
            }
            act, receipt = ctrl.choose_action(
                u, units, bm, boards[u.team], threat_grid, rnd,
                can_delay=can_delay, pending_ally_uids=pending_ally_uids,
            )
            stats["turn_latencies_ms"].append(receipt.latency_ms)

            if record_receipts:
                receipts.append(asdict(receipt))
                turn_snapshots.append({
                    "round": rnd,
                    "actor_uid": u.uid,
                    "actor_name": u.spec.name,
                    "action": receipt.chosen_action,
                    "units": [
                        {"uid": x.uid, "name": x.spec.name, "team": x.team, "x": x.x, "y": x.y,
                         "z": x.z, "hp": x.hp, "max_hp": x.spec.hp, "fp": x.spec.footprint, "alive": x.alive}
                        for x in units
                    ],
                })

            # Handle Delay: insert back after next ally acts!
            if act.kind == "delay" and can_delay:
                stats["delays_used"] += 1
                delayed_waiting.append(uid)
                continue

            # Execute movement + Path-Level AoOs
            prev_pos = (u.x, u.y)
            prev_z = u.z
            moved = (act.dest != prev_pos) or (act.dest_z != prev_z)
            moved_action = moved and (
                act.move_cost > 1
                or max(abs(act.dest[0] - prev_pos[0]), abs(act.dest[1] - prev_pos[1])) > 1
                or act.dest_z != prev_z
            )
            if moved:
                if act.path_aoos > 0:
                    _trigger_aoos(
                        u, prev_pos, prev_z, units, bm, threat_grid, controllers,
                        boards, rng, rnd, stats, max_aoos=act.path_aoos
                    )
                if not u.alive:
                    continue
                u.x, u.y, u.z = act.dest[0], act.dest[1], act.dest_z
                if moved_action:
                    u.action_budget.spend_move()
                if u.z > 0:
                    _broadcast_event(CombatEvent(round_num=rnd, kind="fly", actor_uid=u.uid), boards)
                threat_grid.update_unit(u)

            # Execute Action Payload (strictly enforcing nauseated, staggered, prone, and action budget)
            active_conds = u.conditions.active_set()
            is_nauseated = "nauseated" in active_conds
            is_staggered = "staggered" in active_conds
            standard_blocked = (
                is_nauseated
                or (is_staggered and moved_action)
                or (not u.action_budget.can_spend_standard())
            )

            if act.kind == "stand_up":
                if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                    _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                if u.alive and u.action_budget.spend_move():
                    u.prone = False
                    if (not is_nauseated) and (not is_staggered) and u.action_budget.can_spend_standard() and act.target_uid >= 0 and u.spec.melee_single is not None:
                        tgt = u_by_id.get(act.target_uid)
                        if tgt and tgt.alive and can_melee_reach(u, tgt, bm):
                            u.action_budget.spend_standard()
                            flk = is_flanking_v2(u, tgt, units, bm)
                            stats["total_melee_attacks"] += 1
                            if flk:
                                stats["flank_attacks"] += 1
                            _resolve_single_attack(u, u.spec.melee_single, tgt, units, bm, boards, rng, rnd, stats, flanking=flk)
                            if not tgt.alive:
                                threat_grid.update_unit(tgt)

            elif act.kind == "ready_interrupt" and not standard_blocked:
                u.action_budget.spend_standard()
                u.ready_interrupt = True

            elif act.kind in ("full_melee", "move_melee", "charge") and not standard_blocked:
                if (u.prone or is_staggered) and act.kind == "charge":
                    pass
                else:
                    if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                        u.hidden = False
                        _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                    tgt = u_by_id.get(act.target_uid)
                    if tgt and tgt.alive and can_melee_reach(u, tgt, bm):
                        flk = is_flanking_v2(u, tgt, units, bm)
                        if act.kind == "charge":
                            u.charge_ac_pen = 2
                        # Tier 0 Override: Charge single attack vs Pounce full attack; Tier 1.3 Routine Normalization + Haste check!
                        charge_mode_res = DEFAULT_OVERRIDE_ENGINE.resolve(
                            "charge_attack_mode", {"has_pounce": u.spec.has_pounce}
                        )
                        is_full_atk = (
                            u.conditions.can_full_attack()
                            and not moved_action
                            and u.action_budget.can_spend_full_round()
                            and (act.kind == "full_melee" or (act.kind == "charge" and charge_mode_res.value == "full_attack"))
                        )
                        if is_full_atk:
                            u.action_budget.spend_full_round()
                        else:
                            u.action_budget.spend_standard()
                        raw_routine = u.spec.melee_full if is_full_atk else ((u.spec.melee_single,) if u.spec.melee_single else ())
                        routine = normalize_attack_routine(u, raw_routine, is_full_attack=is_full_atk)
                        for a in routine:
                            if not tgt.alive:
                                break
                            stats["total_melee_attacks"] += 1
                            if flk:
                                stats["flank_attacks"] += 1
                            _resolve_single_attack(
                                u, a, tgt, units, bm, boards, rng, rnd, stats,
                                flanking=flk, charge=(act.kind == "charge")
                            )
                        if not tgt.alive:
                            threat_grid.update_unit(tgt)

            elif act.kind in ("ranged", "probe") and not standard_blocked:
                if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                tgt = u_by_id.get(act.target_uid)
                if tgt and tgt.alive:
                    if act.kind == "probe":
                        stats["probes_used"] += 1
                    # Provoke AoO if firing ranged in melee threat
                    aoo_dmg = 0
                    if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                        aoo_dmg = _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                    if u.alive:
                        cov = has_cover(bm, u.x, u.y, u.spec.footprint, tgt.x, tgt.y, tgt.spec.footprint, units, {u.uid, tgt.uid})
                        kstate_u = _get_t4_attr(u, "kineticist_state", None)
                        if kstate_u is not None:
                            blast_fizzled = False
                            if aoo_dmg > 0:
                                eff_sl = max(1, min(9, int(kstate_u.level) // 2))
                                conc_dc = 10 + aoo_dmg + eff_sl
                                conc_roll = int(rng.integers(1, 21)) + int(kstate_u.level) + int(kstate_u.con_mod)
                                if conc_roll < conc_dc:
                                    blast_fizzled = True
                                    stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
                            if not blast_fizzled:
                                resolve_live_kinetic_blast(
                                    u, tgt, units, bm, boards, rng, rnd, stats,
                                    moved_this_turn=moved_action, cover=cov,
                                )
                        elif _get_t4_attr(u, "firearm_spec", None) is not None:
                            if not u.prone:
                                fspec_u = _get_t4_attr(u, "firearm_spec", None)
                                cap_u = max(1, int(getattr(fspec_u, "capacity", 1)))
                                reload_act = str(getattr(fspec_u, "reload_action", "standard")).lower()
                                has_free_hand = u.action_budget.free_hand_available and len(u.spec.occupied_limbs) < 2
                                ammo_u = int(u.__dict__.get("firearm_ammo_loaded", cap_u))
                                can_shoot_now = True
                                if ammo_u <= 0:
                                    if reload_act == "free" and has_free_hand:
                                        u.firearm_ammo_loaded = cap_u
                                        stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                                    elif reload_act == "move" and (not moved_action) and u.action_budget.spend_move():
                                        u.firearm_ammo_loaded = cap_u
                                        stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                                        if is_staggered:
                                            can_shoot_now = False
                                    elif reload_act == "standard" and u.action_budget.spend_standard():
                                        u.firearm_ammo_loaded = cap_u
                                        stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                                        can_shoot_now = False
                                    elif reload_act == "full_round" and (not moved_action) and (not is_staggered) and u.action_budget.spend_full_round():
                                        u.firearm_ammo_loaded = cap_u
                                        stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                                        can_shoot_now = False
                                    else:
                                        can_shoot_now = False
                                if can_shoot_now and int(u.__dict__.get("firearm_ammo_loaded", 0)) > 0:
                                    can_full_firearm = (
                                        u.conditions.can_full_attack()
                                        and (not moved)
                                        and (not moved_action)
                                        and u.action_budget.can_spend_full_round()
                                        and (act.kind != "probe")
                                        and len(u.spec.ranged_full) > 1
                                        and not u.spec.ranged_full[0].is_spell
                                    )
                                    if act.kind == "probe" and act.ability_idx < len(u.spec.ranged_full):
                                        routine = (u.spec.ranged_full[act.ability_idx],)
                                        u.action_budget.spend_standard()
                                    elif can_full_firearm and (reload_act == "free" or int(u.__dict__.get("firearm_ammo_loaded", 0)) > 1):
                                        u.action_budget.spend_full_round()
                                        routine = u.spec.ranged_full + ((u.spec.ranged_full[0],) if u.has_haste() else ())
                                    else:
                                        u.action_budget.spend_standard()
                                        routine = (u.spec.ranged_full[0] if u.spec.ranged_full else u.spec.ranged_single,)
                                    for a in routine:
                                        if not tgt.alive or u.__dict__.get("firearm_destroyed", False):
                                            break
                                        if int(u.__dict__.get("firearm_ammo_loaded", 0)) <= 0:
                                            if reload_act == "free" and has_free_hand:
                                                u.firearm_ammo_loaded = cap_u
                                                stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                                            else:
                                                break
                                        resolve_live_firearm_attack(
                                            u, tgt, units, bm, boards, rng, rnd, stats,
                                            atk_spec=a, cover=cov,
                                        )
                                    # Standard-action single shot can be followed by move-action reload if move unused and not staggered
                                    if (
                                        int(u.__dict__.get("firearm_ammo_loaded", 0)) <= 0
                                        and reload_act == "move"
                                        and (not is_staggered)
                                        and (not moved_action)
                                        and u.action_budget.spend_move()
                                    ):
                                        u.firearm_ammo_loaded = cap_u
                                        stats["firearm_reloads"] = stats.get("firearm_reloads", 0) + 1
                        else:
                            if act.kind == "probe" and act.ability_idx < len(u.spec.ranged_full):
                                routine = (u.spec.ranged_full[act.ability_idx],)
                                u.action_budget.spend_standard()
                            elif (
                                u.conditions.can_full_attack()
                                and (not moved)
                                and (not moved_action)
                                and u.action_budget.can_spend_full_round()
                                and len(u.spec.ranged_full) > 1
                                and not u.spec.ranged_full[0].is_spell
                            ):
                                u.action_budget.spend_full_round()
                                routine = u.spec.ranged_full + ((u.spec.ranged_full[0],) if u.has_haste() else ())
                            else:
                                u.action_budget.spend_standard()
                                routine = (u.spec.ranged_full[0] if u.spec.ranged_full else u.spec.ranged_single,)
                            for a in routine:
                                if not tgt.alive or a is None:
                                    break
                                if u.prone and (not a.is_spell) and ("crossbow" not in a.name.lower()):
                                    continue
                                if a.is_spell:
                                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                                        u, 1, rng, rnd, boards, stats,
                                        cast_defensively=False, moved_this_turn=moved_action, spell_name=a.name,
                                    )
                                    if not can_cast:
                                        break
                                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=a.name), boards)
                                _resolve_single_attack(u, a, tgt, units, bm, boards, rng, rnd, stats, cover=cov)
                        if not tgt.alive:
                            threat_grid.update_unit(tgt)

            elif act.kind == "aoe" and not standard_blocked:
                u.action_budget.spend_standard()
                aspec = u.spec.aoes[act.ability_idx]
                if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                if aspec.uses > 0:
                    u.aoe_uses[act.ability_idx] -= 1
                if aspec.cooldown > 0:
                    u.aoe_cds[act.ability_idx] = aspec.cooldown
                fizzled = False
                is_su_aoe = (not aspec.is_spell) and ("breath" in aspec.name.lower() or "whirlwind" in aspec.name.lower())
                if is_su_aoe and not resolve_ability_amf_check("su", u, None, stats=stats, boards=boards, round_num=rnd):
                    fizzled = True
                elif aspec.is_spell:
                    threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                        u, aspec.spell_level, rng, rnd, boards, stats,
                        cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=aspec.name,
                    )
                    if not can_cast:
                        fizzled = True
                    else:
                        _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=aspec.name), boards)
                        if threatened_now and not _get_t4_attr(u, "is_psychic_caster", False):
                            _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                        if u.alive:
                            fizzled = _check_spell_interrupt(u, aspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    stats["aoe_casts"] += 1
                    ox = u.x + u.spec.footprint // 2
                    oy = u.y + u.spec.footprint // 2
                    tiles = aoe_affected_tiles(bm, (ox, oy), act.aoe_center, aspec)
                    e_hits = 0
                    shadow_spec = _should_apply_shadow_magic(u, aspec.name) if aspec.is_spell else None
                    for tgt in units:
                        if not tgt.alive or (tgt.uid == u.uid and aspec.shape in ("line", "cone")):
                            continue
                        if abs(tgt.z - u.z) > max(2, aspec.radius_sq):
                            continue
                        if set(tgt.footprint_tiles()) & tiles:
                            if tgt.team == u.team:
                                stats["aoe_ff_hits"] += 1
                            else:
                                e_hits += 1
                            if is_su_aoe and not resolve_ability_amf_check("su", u, tgt, stats=stats, boards=boards, round_num=rnd):
                                continue
                            if not _check_spell_defenses(u, tgt, aspec.is_spell, aspec.subject_to_sr, rnd, boards, rng, stats):
                                continue
                            reality_mult = 1.0
                            if shadow_spec is not None:
                                sh_res = resolve_live_shadow_cast(
                                    u, tgt, shadow_spec, base_value=1.0, rng=rng, round_num=rnd, boards=boards, stats=stats
                                )
                                reality_mult = sh_res["reality_multiplier"]
                            sv_mod = (
                                tgt.spec.ref if aspec.save_type == "ref"
                                else (tgt.spec.fort if aspec.save_type == "fort" else tgt.spec.will)
                            ) + tgt.conditions.combat_penalties()["saves"]
                            d20 = int(rng.integers(1, 21))
                            passed = (d20 == 20) or ((d20 != 1) and (d20 + sv_mod >= aspec.dc))
                            if not passed and d20 != 1 and _get_t4_attr(tgt, "mythic_profile", None) is not None:
                                converted, _, _ = try_mythic_reactive_surge(
                                    tgt, d20, d20 + sv_mod, aspec.dc, rng, rnd, boards, stats, context_label="save"
                                )
                                if converted:
                                    passed = True
                            _broadcast_event(
                                CombatEvent(
                                    round_num=rnd, kind="save", actor_uid=u.uid, target_uid=tgt.uid,
                                    save_type=aspec.save_type, dc=aspec.dc, passed=passed,
                                    is_nat1=(d20 == 1), is_nat20=(d20 == 20), detail=aspec.name,
                                ),
                                boards,
                            )
                            dmg = aspec.dmg * float(rng.uniform(0.80, 1.20)) * reality_mult
                            if passed:
                                dmg = dmg * 0.5 if aspec.half_on_save else 0.0
                            if dmg > 0.0:
                                _apply_damage_and_emit(u, tgt, dmg, aspec.dmg_type, frozenset(), 0.0, rnd, boards, rng, stats, is_aoe=True, units=units, threat_grid=threat_grid)
                                if not tgt.alive:
                                    threat_grid.update_unit(tgt)
                    if e_hits >= 2:
                        stats["aoe_multi_hits"] += 1

            elif act.kind == "control" and not standard_blocked:
                u.action_budget.spend_standard()
                cspec = u.spec.controls[act.ability_idx]
                u.ctrl_uses[act.ability_idx] -= 1
                tgt = u_by_id.get(act.target_uid)
                fizzled = False
                is_su_ctrl = (not cspec.is_spell) and (
                    "aura" in cspec.name.lower() or "gaze" in cspec.name.lower() or "fear" in cspec.name.lower()
                )
                if is_su_ctrl and not resolve_ability_amf_check("su", u, None, stats=stats, boards=boards, round_num=rnd):
                    fizzled = True
                elif cspec.is_spell:
                    threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                        u, cspec.spell_level, rng, rnd, boards, stats,
                        cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=cspec.name,
                    )
                    if not can_cast:
                        fizzled = True
                    else:
                        _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=cspec.name), boards)
                        fizzled = _check_spell_interrupt(u, cspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled and tgt and tgt.alive:
                    if cspec.is_mind_affecting and tgt.spec.mind_immune:
                        _broadcast_event(
                            CombatEvent(round_num=rnd, kind="immune_resist", actor_uid=u.uid, target_uid=tgt.uid, detail="mind_immune"),
                            boards,
                        )
                    elif is_su_ctrl and not resolve_ability_amf_check("su", u, tgt, stats=stats, boards=boards, round_num=rnd):
                        pass
                    elif _check_spell_defenses(u, tgt, cspec.is_spell, cspec.subject_to_sr, rnd, boards, rng, stats):
                        shadow_blocks = False
                        if cspec.is_spell:
                            shadow_spec = _should_apply_shadow_magic(u, cspec.name)
                            if shadow_spec is not None:
                                sh_res = resolve_live_shadow_cast(
                                    u, tgt, shadow_spec, base_value=1.0, rng=rng, round_num=rnd, boards=boards, stats=stats
                                )
                                if sh_res["disbelieved"]:
                                    # CRB pp. 340-341: Disbelieved nondamaging shadow spells have 0% effect
                                    shadow_blocks = True
                        if not shadow_blocks:
                            sv_mod = (
                                tgt.spec.will if cspec.save_type == "will"
                                else (tgt.spec.fort if cspec.save_type == "fort" else tgt.spec.ref)
                            ) + tgt.conditions.combat_penalties()["saves"]
                            d20 = int(rng.integers(1, 21))
                            passed = (d20 == 20) or ((d20 != 1) and (d20 + sv_mod >= cspec.dc))
                            if not passed and d20 != 1 and _get_t4_attr(tgt, "mythic_profile", None) is not None:
                                converted, _, _ = try_mythic_reactive_surge(
                                    tgt, d20, d20 + sv_mod, cspec.dc, rng, rnd, boards, stats, context_label="save"
                                )
                                if converted:
                                    passed = True
                            _broadcast_event(
                                CombatEvent(
                                    round_num=rnd, kind="save", actor_uid=u.uid, target_uid=tgt.uid,
                                    save_type=cspec.save_type, dc=cspec.dc, passed=passed,
                                    is_nat1=(d20 == 1), is_nat20=(d20 == 20), detail=cspec.name,
                                ),
                                boards,
                            )
                            if not passed:
                                applied_c = tgt.conditions.apply(
                                    cspec.effect,
                                    turns=cspec.duration,
                                    immune_mind=tgt.spec.mind_immune,
                                    active_wards=tgt.active_wards,
                                    in_antimagic_field=tgt.in_antimagic_field,
                                    is_magical=cspec.is_spell,
                                    is_compulsion=cspec.is_mind_affecting,
                                )
                                if applied_c not in ("immune", "immune_fom", "suppressed_pfe", "suppressed_antimagic"):
                                    if not (applied_c == "shaken" and _get_t4_attr(tgt, "is_psychic_caster", False)):
                                        tgt.debuff_turns = max(tgt.debuff_turns, cspec.duration)

            elif act.kind == "heal" and not standard_blocked:
                u.action_budget.spend_standard()
                hspec = u.spec.heals[act.ability_idx]
                u.heal_uses[act.ability_idx] -= 1
                heal_kind = "su" if "channel" in hspec.name.lower() else "spell"
                if resolve_ability_amf_check(heal_kind, u, None, stats=stats, boards=boards, round_num=rnd):
                    stats["heals_cast"] += 1
                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=hspec.name), boards)
                    if hspec.is_aoe_allies:
                        for a in units:
                            if a.alive and a.team == u.team and unit_dist_3d(u, a) <= hspec.radius_sq:
                                if resolve_ability_amf_check(heal_kind, u, a, stats=stats, boards=boards, round_num=rnd):
                                    a.hp = min(a.spec.hp, a.hp + int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15)))))
                                    _sync_kineticist_consciousness_on_heal(a)
                    else:
                        ally_t = u_by_id.get(act.target_uid)
                        if ally_t and ally_t.alive:
                            if resolve_ability_amf_check(heal_kind, u, ally_t, stats=stats, boards=boards, round_num=rnd):
                                ally_t.hp = min(ally_t.spec.hp, ally_t.hp + int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15)))))
                                _sync_kineticist_consciousness_on_heal(ally_t)

            elif act.kind == "buff" and not standard_blocked:
                u.action_budget.spend_standard()
                bspec = u.spec.buffs[act.ability_idx]
                u.buff_uses[act.ability_idx] -= 1
                threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                can_cast, _, _ = resolve_live_spell_cast_precheck(
                    u, bspec.spell_level, rng, rnd, boards, stats,
                    cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=bspec.name,
                )
                fizzled = (not can_cast) or _check_spell_interrupt(u, bspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    stats["buffs_cast"] += 1
                    if bspec.target_scope == "allies":
                        targets = [a for a in units if a.alive and a.team == u.team]
                    else:
                        # Tier 2.1 Share Spells (CRB p. 50): extend 'self' buff to linked adjacent dependent!
                        targets = [u] + [
                            a for a in units
                            if a.alive and a.team == u.team and a.uid != u.uid and can_share_self_spell(u, a, bm)
                        ]
                    for a in targets:
                        a.active_buffs.append(
                            ActiveBuff(
                                name=bspec.name, ac_bonus=bspec.ac_bonus, touch_ac_bonus=bspec.touch_ac_bonus,
                                atk_bonus=bspec.atk_bonus, extra_attack=bspec.extra_attack,
                                concealment=bspec.concealment, mirror_images=bspec.mirror_images,
                                turns_left=bspec.duration,
                            )
                        )
                        _broadcast_event(
                            CombatEvent(round_num=rnd, kind="cast_buff", actor_uid=a.uid, detail=bspec.name),
                            boards,
                        )
                        bn = bspec.name.lower()
                        if "protection from evil" in bn:
                            a.active_wards.add("protection_from_evil")
                        if "freedom of movement" in bn:
                            a.active_wards.add("freedom_of_movement")
                        if "death ward" in bn:
                            a.active_wards.add("death_ward")
                        if "see invisibility" in bn:
                            a.active_wards.add("see_invisibility")
                        if "antimagic field" in bn:
                            a.in_antimagic_field = True
                        if "invisibility" in bn and "see invisibility" not in bn:
                            a.hidden = True
                            stats["stealth_hides"] = stats.get("stealth_hides", 0) + 1
                            _broadcast_event(
                                CombatEvent(round_num=rnd, kind="stealth_hide", actor_uid=a.uid, detail=f"{a.x},{a.y},{a.z}"),
                                boards,
                            )

            elif act.kind == "summon" and not standard_blocked:
                sspec = u.spec.summons[act.ability_idx]
                sla_blocked = False
                if sspec.is_summoner_sla:
                    is_master = bool("master_summoner" in u.spec.tags or _get_t4_attr(u, "is_master_summoner", False))
                    sla_ok, _, _ = validate_summoner_eidolon_sla_concurrency(
                        u.uid, units, is_master_summoner=is_master, incoming_is_sla=True, override_engine=DEFAULT_OVERRIDE_ENGINE
                    )
                    if not sla_ok:
                        stats["summoner_sla_blocked_by_eidolon"] = stats.get("summoner_sla_blocked_by_eidolon", 0) + 1
                        sla_blocked = True
                if not sla_blocked:
                    u.action_budget.spend_standard()
                    u.summon_uses[act.ability_idx] -= 1
                    threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                        u, sspec.spell_level, rng, rnd, boards, stats,
                        cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=sspec.name,
                    )
                    fizzled = (not can_cast) or _check_spell_interrupt(u, sspec.spell_level, units, bm, boards, rng, rnd, stats)
                    if u.alive and not fizzled and not u.in_antimagic_field:
                        anchor = act.aoe_center if act.aoe_center != (-1, -1) else (u.x, u.y)
                        # Tier 0 Override: 1-round baseline vs Summoner SLA / Sacred Summons / Acadamae Graduate standard action!
                        cast_res = DEFAULT_OVERRIDE_ENGINE.resolve(
                            "summon_casting_time",
                            {
                                "is_summoner_sla": sspec.is_summoner_sla,
                                "has_sacred_summons": u.spec.has_sacred_summons,
                                "alignment_subtype_match": sspec.alignment_subtype_match,
                                "has_acadamae_graduate": u.spec.has_acadamae_graduate,
                                "is_summon_monster_spell": "summon monster" in sspec.name.lower(),
                            },
                        )
                        if cast_res.value == "1_round":
                            u.pending_cast = PendingCastSpec(
                                kind="summon",
                                ability_idx=act.ability_idx,
                                spell_level=sspec.spell_level,
                                anchor=anchor,
                                damage_taken=0,
                                casting_time="1_round",
                            )
                        else:
                            team_list = t0_units if u.team == 0 else t1_units
                            spawned = spawn_summon_units(u, sspec, anchor, units, u_by_id, team_list, bm, boards, threat_grid, rng, rnd, stats)
                            for su in spawned:
                                base_order.append(su.uid)
                                queue.insert(0, (su.uid, False))

            elif act.kind == "polymorph" and not standard_blocked:
                u.action_budget.spend_standard()
                pspec = u.spec.polymorphs[act.ability_idx]
                u.poly_uses[act.ability_idx] -= 1
                threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                can_cast, _, _ = resolve_live_spell_cast_precheck(
                    u, pspec.spell_level, rng, rnd, boards, stats,
                    cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=pspec.name,
                )
                fizzled = (not can_cast) or _check_spell_interrupt(u, pspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    apply_polymorph_to_unit(u, pspec, units, bm, boards, threat_grid, rnd, stats)

            elif act.kind == "terrain" and not standard_blocked:
                u.action_budget.spend_standard()
                tspec = u.spec.terrains[act.ability_idx]
                u.terrain_uses[act.ability_idx] -= 1
                threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                can_cast, _, _ = resolve_live_spell_cast_precheck(
                    u, tspec.spell_level, rng, rnd, boards, stats,
                    cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=tspec.name,
                )
                if can_cast:
                    stats["terrains_cast"] += 1
                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=tspec.name), boards)
                    tres = find_best_terrain_v2(u, tspec, units, bm)
                    if tres is not None:
                        _, tiles, _ = tres
                        bm.add_modifier(
                            tiles,
                            TileModifier(
                                kind=tspec.name.lower().replace(" ", "_"),
                                difficult=tspec.difficult,
                                concealment=tspec.concealment,
                                blocks_move=tspec.blocks_move,
                                blocks_los=tspec.blocks_los,
                                turns_left=tspec.duration,
                                owner_team=u.team,
                            ),
                        )
                        # Re-sync threat grid if wall blocked LoS
                        if tspec.blocks_los or tspec.blocks_move:
                            for x in units:
                                if x.alive:
                                    threat_grid.update_unit(x)

            elif act.kind == "retreat":
                stats["retreats"] += 1
                # If reached map border or aloft safe distance, unit escapes battlefield!
                at_edge = (
                    u.x == 0 or u.y == 0
                    or u.x + u.spec.footprint >= bm.width
                    or u.y + u.spec.footprint >= bm.height
                )
                if at_edge or u.z > 0:
                    u.fled = True
                    threat_grid.update_unit(u)

            elif act.kind == "defend":
                u.total_def = 4

            # Tier 4 Amazing Initiative (tier >= 2): 1x/round extra martial standard attack for 1 MP (NEVER spells/nauseated!)
            if (
                u.alive
                and u.conditions.can_act()
                and "nauseated" not in u.conditions.active_set()
                and act.kind not in ("delay", "retreat")
                and _get_t4_attr(u, "mythic_profile", None) is not None
            ):
                ai_tgt = u_by_id.get(act.target_uid)
                if ai_tgt is None or not ai_tgt.alive or ai_tgt.team == u.team:
                    ai_cands = [
                        e for e in units
                        if e.alive and e.team != u.team and (
                            (u.spec.melee_single is not None and not u.spec.melee_single.is_spell and can_melee_reach(u, e, bm))
                            or (
                                (
                                    _get_t4_attr(u, "firearm_spec", None) is not None
                                    or (u.spec.ranged_single is not None and not u.spec.ranged_single.is_spell)
                                )
                                and u.spec.ranged_range_sq > 0
                                and unit_dist_3d(u, e) <= u.spec.ranged_range_sq
                            )
                        )
                    ]
                    ai_tgt = min(ai_cands, key=lambda e: unit_dist_3d(u, e)) if ai_cands else None
                if ai_tgt is not None and ai_tgt.alive:
                    resolve_live_amazing_initiative(u, ai_tgt, units, bm, boards, rng, rnd, stats)
                    if not ai_tgt.alive:
                        threat_grid.update_unit(ai_tgt)

            # After a frontline ally acts (or no frontline allies remain in queue), wake delayed flankers!
            if delayed_waiting:
                is_frontline_actor = (u.spec.melee_single is not None) and (not u.spec.heals) and (not u.spec.aoes)
                more_frontline_left = any(
                    u_by_id[quid].alive
                    and u_by_id[quid].team == u.team
                    and u_by_id[quid].spec.melee_single is not None
                    and not u_by_id[quid].spec.heals
                    and not u_by_id[quid].spec.aoes
                    for quid, _ in queue
                )
                if is_frontline_actor or not more_frontline_left:
                    wake = [duid for duid in delayed_waiting if u_by_id[duid].team == u.team]
                    if wake:
                        delayed_waiting = [duid for duid in delayed_waiting if duid not in wake]
                        queue = [(duid, False) for duid in wake] + queue

        if not any(u.alive and not u.is_summon for u in t0_units) or not any(u.alive and not u.is_summon for u in t1_units):
            break

    t0_core = [u for u in t0_units if not u.is_summon]
    t1_core = [u for u in t1_units if not u.is_summon]
    t0_alive = sum(1 for u in t0_core if u.alive)
    t1_alive = sum(1 for u in t1_core if u.alive)
    t1_fled = sum(1 for u in t1_core if u.fled)
    if t0_alive > 0 and t1_alive == 0:
        winner = 0
    elif t1_alive > 0 and t0_alive == 0:
        winner = 1
    else:
        r0 = sum(u.hp for u in t0_core if u.alive) / max(1, sum(u.spec.hp for u in t0_core))
        r1 = sum(u.hp for u in t1_core if u.alive) / max(1, sum(u.spec.hp for u in t1_core))
        winner = 0 if r0 >= r1 else 1

    lats = stats.pop("turn_latencies_ms")
    stats["mean_turn_ms"] = round(float(np.mean(lats)), 4) if lats else 0.0
    stats["p95_turn_ms"] = round(float(np.percentile(lats, 95)), 4) if lats else 0.0

    combatant_tier4_state: Dict[int, Dict[str, Any]] = {}
    for u in units:
        if any(
            _get_t4_attr(u, k, None) is not None and _get_t4_attr(u, k, False) is not False
            for k in (
                "shadow_spell_spec", "is_psychic_caster", "kineticist_state",
                "mythic_profile", "firearm_spec", "rage_cycling_immune",
            )
        ):
            combatant_tier4_state[u.uid] = {
                "name": u.spec.name,
                "team": u.team,
                "hp": u.hp,
                "alive": u.alive,
                "mythic_power_remaining": u.__dict__.get("mythic_power_remaining"),
                "death_hp_threshold": u.__dict__.get("death_hp_threshold"),
                "is_dead": u.__dict__.get("is_dead", False),
                "kineticist_current_burn": u.__dict__.get("kineticist_current_burn"),
                "kineticist_unhealable_nl": u.__dict__.get("kineticist_unhealable_nl"),
                "kineticist_unconscious": u.__dict__.get("kineticist_unconscious", False),
                "firearm_broken": u.__dict__.get("firearm_broken"),
                "firearm_destroyed": u.__dict__.get("firearm_destroyed"),
            }

    return {
        "winner": winner,
        "team0_alive": t0_alive,
        "team1_alive": t1_alive,
        "team1_fled": t1_fled,
        "team0_hp_pct": round(sum(u.hp for u in t0_core if u.alive) / max(1, sum(u.spec.hp for u in t0_core)), 3),
        "team1_hp_pct": round(sum(u.hp for u in t1_core if u.alive) / max(1, sum(u.spec.hp for u in t1_core)), 3),
        "stats": stats,
        "combatant_tier4_state": combatant_tier4_state,
        "tms": {
            "team0_retractions": boards[0].total_retractions,
            "team0_epochs": boards[0].total_epoch_transitions,
            "team1_retractions": boards[1].total_retractions,
            "team1_epochs": boards[1].total_epoch_transitions,
            "team0_knowledge": boards[0].knowledge_rolls,
        },
        "receipts": receipts if record_receipts else [],
        "snapshots": turn_snapshots if record_receipts else [],
    }


if __name__ == "__main__":
    from engine.pf1_ingest import build_lv6_party_v2, find_creature, load_bestiary_v2
    best = load_bestiary_v2()
    party = build_lv6_party_v2()
    brine = find_creature(best, "Young Brine Dragon")
    res = run_battle_v2(
        party, [brine],
        V2TacticalController(), V2TacticalController(),
        seed=7, record_receipts=True,
    )
    print(f"Quick Smoke Fight (Party vs Young Brine Dragon): winner=Team {res['winner']} in {res['stats']['rounds']} rounds | mean_turn={res['stats']['mean_turn_ms']:.3f} ms")
    print("Stats:", res["stats"])
    print("Sample Receipt 0:", res["receipts"][0]["actor_name"], "->", res["receipts"][0]["chosen_action"])
    print("  Top-3:", [(c["action_desc"], c["total_score"]) for c in res["receipts"][0]["top_candidates"]])
    print("ENGINE SIMULATOR SMOKE TEST: PASS")
