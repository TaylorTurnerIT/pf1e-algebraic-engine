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
import re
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
from engine.maneuvers import (
    MANEUVER_ACTION_ORDER,
    attacker_has_improved_maneuver,
    resolve_combat_maneuver,
    resolve_umr_grab_and_constrict,
)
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
from engine.overrides import DEFAULT_OVERRIDE_ENGINE, RuleOverrideEngine, build_eitr_2021_override_engine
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
    dijkstra_move_map,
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
    infer_buff_duration_minutes,
    is_personal_range_buff,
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
    casting_tradition: str = ""         # "" | "spell_arcane" | "spell_divine" | "spell_psychic"
    psychic_center_self: bool = True
    psychic_has_thought_component: bool = True
    psychic_has_emotion_component: bool = True
    psychic_has_logical_spell: bool = False
    psychic_has_intuitive_spell: bool = False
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
    # 7. Optional 3PP Elephant in the Room (2021) Rules (strictly opt-in; False by default)
    use_elephant_in_the_room: bool = False
    has_savage_charge: bool = False
    uses_risky_strike: bool = False
    uses_defensive_stance: bool = False
    risky_strike_grip: str = "2h"
    risky_strike_is_offhand: bool = False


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


def effective_aoos_per_round(spec: CreatureV2) -> int:
    """CRB pp. 119, 137: 1 AoO/round without Combat Reflexes, else 1 + max(0, dex_mod)."""
    if spec.aoos_per_round <= 0:
        return 0
    has_cr = any("combat reflexes" in f.lower() for f in spec.feats) or ("combat_reflexes" in spec.tags)
    if not has_cr:
        return 1
    if spec.dex_val is not None:
        dex_est = max(0, (int(spec.dex_val) - 10) // 2)
    else:
        size_mod = SIZE_AC_MOD.get(spec.size, 0)
        dex_est = max(0, spec.init_mod, spec.touch_ac - 10 - size_mod)
    return min(spec.aoos_per_round, 1 + dex_est)


def _effective_spec_ability_kind(spec: Any) -> str:
    """Resolve canonical ability kind ('spell'|'sp'|'su'|'ex'|'na') for AoESpec/ControlSpec."""
    explicit = str(getattr(spec, "ability_kind", "") or "").strip().lower()
    if explicit:
        return normalize_ability_kind(explicit)
    if getattr(spec, "is_spell", False):
        return "spell"
    nm = str(getattr(spec, "name", "")).lower()
    if "(ex)" in nm:
        return "ex"
    if getattr(spec, "subject_to_sr", False) or "sla" in nm or "(sp)" in nm:
        return "sp"
    return "su"


def _is_mind_affecting_immune(tgt: UnitV2) -> bool:
    """Bestiary 1 pp. 307-310: Construct, Undead, Ooze, Plant, Vermin are intrinsically mind-immune."""
    if tgt.spec.mind_immune:
        return True
    if tgt.spec.ctype.strip().lower() in ("undead", "construct", "ooze", "plant", "vermin"):
        return True
    return "mind_affecting" in tgt.conditions.immunities


def _is_fort_non_object_immune(tgt: UnitV2, save_type: str, affects_objects: bool = False) -> bool:
    """Bestiary 1 pp. 307, 309: Constructs & Undead are immune to Fort effects unless affects_objects."""
    if save_type != "fort" or affects_objects:
        return False
    return tgt.spec.ctype.strip().lower() in ("construct", "undead")


def _is_mental_control_spec(cspec: Any) -> bool:
    """CRB p. 327 & Paizo PfE FAQ: Protection from Evil suppresses ongoing mental control, not Confusion/Fear."""
    explicit = getattr(cspec, "is_mental_control", None)
    if explicit is not None:
        return bool(explicit)
    if not getattr(cspec, "is_mind_affecting", False):
        return False
    nm = str(getattr(cspec, "name", "")).lower()
    eff = str(getattr(cspec, "effect", "")).lower()
    if eff in ("charmed", "dominated", "controlled"):
        return True
    return any(
        k in nm
        for k in (
            "dominate", "charm", "suggestion", "command", "geas", "quest",
            "compel", "possession", "magic jar", "control",
        )
    )


def _is_unit_in_amf(u: UnitV2, units: Sequence[UnitV2]) -> bool:
    """CRB p. 244: True if unit is inside its own or any active 10-ft (2-sq) Antimagic Field emanation."""
    if u.in_antimagic_field or _get_t4_attr(u, "in_antimagic_field", False):
        return True
    for src in units:
        if not src.alive:
            continue
        if src.in_antimagic_field or _get_t4_attr(src, "in_antimagic_field", False):
            if unit_dist_3d(u, src) <= 2:
                return True
    return False


def _is_pos_in_amf(pos: Tuple[int, int], fp: int, z: int, units: Sequence[UnitV2]) -> bool:
    """Return True if footprint at `pos` is within 2 squares (10 ft) of any active AMF source."""
    for src in units:
        if not src.alive:
            continue
        if src.in_antimagic_field or _get_t4_attr(src, "in_antimagic_field", False):
            dx = max(0, src.x - (pos[0] + fp - 1), pos[0] - (src.x + src.spec.footprint - 1))
            dy = max(0, src.y - (pos[1] + fp - 1), pos[1] - (src.y + src.spec.footprint - 1))
            dz = abs(z - src.z)
            if math.sqrt(dx * dx + dy * dy + dz * dz) <= 2.0 + 1e-9:
                return True
    return False


def _is_underwater(attacker: UnitV2, target: Optional[UnitV2] = None, bmap: Optional[BattleMap] = None) -> bool:
    """Return True when combat occurs underwater via creature tags or BattleMap terrain."""
    if "underwater" in attacker.spec.tags or "aquatic_combat" in attacker.spec.tags:
        return True
    if target is not None and ("underwater" in target.spec.tags or "aquatic_combat" in target.spec.tags):
        return True
    if bmap is not None and bmap.modifiers:
        for t in attacker.footprint_tiles():
            mod = bmap.modifiers.get(t)
            if mod is not None and "underwater" in mod.kind.lower():
                return True
    return False


def _is_positive_energy_heal(hspec: Any) -> bool:
    nm = str(getattr(hspec, "name", "")).lower()
    return not any(k in nm for k in ("negative", "inflict", "harm", "unholy"))


def _is_purely_mental_psychic(unit: UnitV2) -> bool:
    """OA p. 144: Psychic spells lack V/S components and can be cast while paralyzed if purely mental."""
    if not _get_t4_attr(unit, "is_psychic_caster", False):
        return False
    return bool(
        unit.spec.aoes
        or unit.spec.controls
        or unit.spec.heals
        or unit.spec.buffs
        or unit.spec.terrains
        or unit.spec.summons
        or any(a.is_spell for a in unit.spec.ranged_full)
    )


def _infer_casting_tradition(caster: UnitV2, spell_name: str = "") -> str:
    """Infer 'spell_psychic', 'spell_divine', or 'spell_arcane' for ASF & silence gating."""
    if _get_t4_attr(caster, "is_psychic_caster", False):
        return "spell_psychic"
    explicit = str(_get_t4_attr(caster, "casting_tradition", "") or "").strip().lower()
    if explicit in ("divine", "spell_divine"):
        return "spell_divine"
    if explicit in ("arcane", "spell_arcane"):
        return "spell_arcane"
    if explicit in ("psychic", "spell_psychic"):
        return "spell_psychic"
    cname = caster.spec.name.lower()
    tags_l = {str(t).lower() for t in caster.spec.tags}
    divine_classes = ("cleric", "druid", "paladin", "oracle", "ranger", "inquisitor", "shaman", "hunter", "warpriest")
    if any(dc in cname for dc in divine_classes) or any(dc in tags_l for dc in divine_classes) or "divine" in tags_l:
        return "spell_divine"
    sn = (spell_name or "").lower()
    if any(k in sn for k in ("cure ", "heal", "bless", "prayer", "shield of faith", "righteous might", "breath of life", "restoration")):
        if not any(ac in cname for ac in ("bard", "witch", "wizard", "sorcerer", "magus", "alchemist")):
            return "spell_divine"
    return "spell_arcane"


def attach_tier4_config(unit: UnitV2, cfg: Optional[Tier4CombatConfig]) -> UnitV2:
    """Attach opt-in Tier 4 config and initialize live mutable state trackers on a UnitV2."""
    if cfg is None:
        return unit
    unit.tier4 = cfg
    unit.shadow_spell_spec = cfg.shadow_spell_spec
    unit.is_psychic_caster = cfg.is_psychic_caster
    unit.casting_tradition = cfg.casting_tradition
    unit.psychic_center_self = cfg.psychic_center_self
    unit.psychic_has_thought_component = cfg.psychic_has_thought_component
    unit.psychic_has_emotion_component = cfg.psychic_has_emotion_component
    unit.psychic_has_logical_spell = cfg.psychic_has_logical_spell
    unit.psychic_has_intuitive_spell = cfg.psychic_has_intuitive_spell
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
    unit.use_elephant_in_the_room = bool(cfg.use_elephant_in_the_room)
    unit.has_savage_charge = bool(cfg.has_savage_charge)
    unit.uses_risky_strike = bool(cfg.uses_risky_strike)
    unit.uses_defensive_stance = bool(cfg.uses_defensive_stance)
    unit.risky_strike_grip = cfg.risky_strike_grip
    unit.risky_strike_is_offhand = bool(cfg.risky_strike_is_offhand)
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
        mp_cap = mythic_power_max(mprof.tier)
        unit.mythic_power_remaining = (
            mp_cap
            if mprof.mythic_power_remaining is None
            else max(0, min(mp_cap, int(mprof.mythic_power_remaining)))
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
    active_actor_uid: Optional[int] = None,
) -> Tuple[bool, int, int]:
    """Attempt Mythic Reactive Surge when a d20 roll misses by 1..surge_die_sides (MA p. 15).

    Enforces alive, can_act(), not flat-footed, not nauseated, d20_roll >= 2, and 1/round swift/immediate budget.
    """
    mprof: Optional[MythicProfile] = _get_t4_attr(unit, "mythic_profile", None)
    if mprof is None or d20_roll < 2:
        return False, 0, total_before_surge
    act_conds = unit.conditions.active_set()
    if not unit.alive or not unit.conditions.can_act() or unit.conditions.flat_footed or ("nauseated" in act_conds):
        return False, 0, total_before_surge
    _init_unit_tier4_state(unit)
    if unit.__dict__.get("mythic_surge_used_round", -1) == round_num:
        return False, 0, total_before_surge

    # Determine turn ownership: on-turn uses swift_left; off-turn uses immediate_debt_next_turn.
    # When active_actor_uid is omitted outside a battle turn, prevent same-turn swift+immediate double-dip
    # and enforce next-turn swift consumption on off-turn immediate actions.
    standalone_mode = False
    if active_actor_uid is not None:
        is_own_turn = active_actor_uid == unit.uid
    elif unit.__dict__.get("_in_own_turn", False):
        is_own_turn = True
    else:
        standalone_mode = True
        is_own_turn = False

    if standalone_mode:
        if unit.action_budget.immediate_debt_next_turn or not unit.action_budget.can_spend_swift():
            return False, 0, total_before_surge
    elif is_own_turn:
        if not unit.action_budget.can_spend_swift():
            return False, 0, total_before_surge
    else:
        if unit.action_budget.immediate_debt_next_turn:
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

    if standalone_mode:
        if not unit.action_budget.spend_off_turn_immediate():
            return False, 0, total_before_surge
        unit.action_budget.spend_swift()
    elif is_own_turn:
        if not unit.action_budget.spend_swift():
            return False, 0, total_before_surge
    else:
        if not unit.action_budget.spend_off_turn_immediate():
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
                target, d20, total, dc, rng, round_num, boards, stats,
                context_label="shadow_disbelief", active_actor_uid=caster.uid,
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


def _resolve_grappler_cmd(
    caster: UnitV2,
    units: Optional[List[UnitV2]] = None,
    grappler_cmd: Optional[int] = None,
) -> int:
    """Resolve the active grappler's CMD for grappled concentration DC (CRB p. 206: 10 + grappler's CMB/CMD + SL)."""
    if grappler_cmd is not None:
        return int(grappler_cmd)
    if caster.grappler_uid >= 0 and units is not None:
        for u in units:
            if u.uid == caster.grappler_uid:
                return int(u.spec.cmd) + int(u.conditions.combat_penalties()["ac"])
    override_cmd = caster.__dict__.get("grappler_cmd")
    if override_cmd is not None:
        return int(override_cmd)
    return 18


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
    units: Optional[List[UnitV2]] = None,
    grappler_cmd: Optional[int] = None,
) -> PsychicCastResolution:
    """Resolve live Psychic spellcasting (ignores ASF/Silence, Emotion fear block, Thought +10/Center Self)."""
    wants_center = bool(_get_t4_attr(caster, "psychic_center_self", True))
    has_thought = bool(_get_t4_attr(caster, "psychic_has_thought_component", True))
    has_emotion = bool(_get_t4_attr(caster, "psychic_has_emotion_component", True))
    has_logical = bool(_get_t4_attr(caster, "psychic_has_logical_spell", False))
    has_intuitive = bool(_get_t4_attr(caster, "psychic_has_intuitive_spell", False))
    has_emotion_imm = bool(_get_t4_attr(caster, "psychic_has_emotion_immunity", False))
    armor_asf_pct = float(_get_t4_attr(caster, "armor_asf_pct", 0.0) or 0.0)
    in_silence = (
        bool(_get_t4_attr(caster, "in_silence", False))
        or ("silenced" in caster.conditions.active_set())
        or ("silence" in caster.conditions.active_set())
    )

    centered = False
    if has_thought and not has_intuitive and wants_center and not moved_this_turn:
        if caster.action_budget.can_spend_move():
            centered = caster.action_budget.spend_move()
    caster._psychic_centered_this_turn = centered

    conds = set(caster.conditions.active_set())
    if _get_t4_attr(caster, "emotion_negative", False):
        conds.add("emotion_negative")

    cl = max(1, int(round(caster.spec.cr)))
    stat_mod = max(0, (max(caster.spec.int_val or 10, caster.spec.wis_val or 10) - 10) // 2)
    grappled = caster.grappled_turns > 0 or ("grappled" in conds) or ("pinned" in conds)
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
        grappler_cmd=_resolve_grappler_cmd(caster, units=units, grappler_cmd=grappler_cmd),
        active_conditions=tuple(sorted(conds)),
        disruption_dc_override=disruption_dc,
        has_logical_spell=has_logical,
        has_intuitive_spell=has_intuitive,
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
    units: Optional[List[UnitV2]] = None,
    grappler_cmd: Optional[int] = None,
) -> Tuple[bool, int, Optional[PsychicCastResolution]]:
    """Pre-cast check for Psychic, Divine, and Arcane casting (AMF, Silence, ASF, Grappled/Pinned concentration).

    Returns `(can_proceed, thought_dc_penalty, resolution)`.
    """
    tradition = _infer_casting_tradition(caster, spell_name)
    is_psychic = tradition == "spell_psychic"
    if not resolve_ability_amf_check(tradition, caster, None, stats=stats, boards=boards, round_num=round_num):
        return False, 0, None
    conds = caster.conditions.active_set()
    is_pinned = "pinned" in conds
    is_grappled_or_pinned = caster.grappled_turns > 0 or ("grappled" in conds) or is_pinned
    armor_asf_pct = float(_get_t4_attr(caster, "armor_asf_pct", 0.0) or 0.0)
    if tradition == "spell_divine":
        if not bool(resolve_ability_interaction(AbilityKind.SPELL_DIVINE, "subject_to_asf").value):
            armor_asf_pct = 0.0
    in_silence = (
        bool(_get_t4_attr(caster, "in_silence", False))
        or ("silenced" in conds)
        or ("silence" in conds)
    )
    if not is_psychic and is_pinned:
        # CRB p. 568: Pinned non-psychic casters cannot cast spells with somatic/material components
        return False, 0, None
    if not is_psychic and armor_asf_pct <= 0.0 and not in_silence and not is_grappled_or_pinned and not cast_defensively:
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
            units=units,
            grappler_cmd=grappler_cmd,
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

    # Standard Arcane / Divine Silence, ASF, and Grappled Concentration path
    cl = max(1, int(round(caster.spec.cr)))
    stat_mod = max(0, (max(caster.spec.int_val or 10, caster.spec.wis_val or 10) - 10) // 2)
    arc_ctx = PsychicCastContext(
        spell_level=max(1, spell_level),
        caster_level=cl,
        casting_stat_mod=stat_mod,
        armor_asf_pct=armor_asf_pct,
        in_silence=in_silence,
        cast_defensively=cast_defensively,
        grappled=is_grappled_or_pinned,
        grappler_cmd=_resolve_grappler_cmd(caster, units=units, grappler_cmd=grappler_cmd),
    )
    arc_res = resolve_arcane_cast(arc_ctx, override_engine=OCCULT_OVERRIDE_ENGINE)
    if not arc_res.can_cast:
        stats["silence_spell_blocks"] = stats.get("silence_spell_blocks", 0) + 1
        return False, 0, arc_res
    if arc_res.concentration_check_needed:
        d20 = int(rng.integers(1, 21))
        total = d20 + arc_res.concentration_bonus
        if total < arc_res.concentration_dc:
            stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
            if boards:
                _broadcast_event(
                    CombatEvent(
                        round_num=round_num,
                        kind="cast_spell",
                        actor_uid=caster.uid,
                        roll_total=total,
                        dc=arc_res.concentration_dc,
                        passed=False,
                        detail=f"conc_fail:{spell_name}",
                    ),
                    boards,
                )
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

    # Occult Adventures p. 10: cannot complete wild talent if burn nonlethal >= current HP
    nl_added = eff_state.level * kres.net_burn
    cur_nl = int(attacker.__dict__.get("kineticist_unhealable_nl", 0))
    if nl_added > 0 and (cur_nl + nl_added) > attacker.hp:
        attacker.kineticist_current_burn = kres.total_burn_after
        attacker.kineticist_unhealable_nl = cur_nl + nl_added
        stats["kinetic_burn_taken"] = stats.get("kinetic_burn_taken", 0) + kres.net_burn
        stats["kinetic_nonlethal_taken"] = stats.get("kinetic_nonlethal_taken", 0) + nl_added
        stats["kinetic_burn_blocked"] = stats.get("kinetic_burn_blocked", 0) + 1
        _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
        return {
            "fired": False,
            "damage": 0,
            "blocked_reason": "burn_exceeds_hp",
            "knocked_unconscious": True,
            "unhealable_nl_total": attacker.__dict__.get("kineticist_unhealable_nl", 0),
            "resolution": kres,
        }

    # Apply live burn and unhealable nonlethal damage
    attacker.kineticist_current_burn = kres.total_burn_after
    if nl_added > 0:
        attacker.kineticist_unhealable_nl = cur_nl + nl_added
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

    # Concealment & hidden check (CRB p. 565: blinded attacker suffers 50% miss chance)
    atk_see_invis = ("see_invisibility" in attacker.active_wards) and not attacker.in_antimagic_field
    tgt_see_invis = ("see_invisibility" in target.active_wards) and not target.in_antimagic_field
    conc = total_concealment(bmap, attacker, target)
    if target.hidden and not atk_see_invis:
        conc = max(conc, 0.50)
    if "blinded" in attacker.conditions.active_set():
        conc = max(conc, 0.50)
    if conc > 0.0 and float(rng.random()) < conc:
        stats["concealment_misses"] = stats.get("concealment_misses", 0) + 1
        _apply_kineticist_unconsciousness(attacker, round_num, boards, stats)
        return {"fired": True, "damage": 0, "concealment_miss": True, "resolution": kres}

    has_uncanny = ("uncanny_dodge" in target.spec.tags) or any("uncanny" in f.lower() for f in target.spec.feats)
    hidden_denies_dex = attacker.hidden and not tgt_see_invis and not has_uncanny
    denied_dex = target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny) or hidden_denies_dex
    if kres.targets_touch_ac:
        dex_dodge_lost = max(0, target.spec.ac - target.spec.effective_flat_ac)
        base_ac = target.spec.touch_ac if not denied_dex else (target.spec.touch_ac - dex_dodge_lost)
        buff_ac = target.buff_touch_bonus(exclude_dodge=denied_dex)
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
        buff_ac = target.buff_ac_bonus(exclude_dodge=denied_dex)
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
            attacker, d20, total, eff_ac, rng, round_num, boards, stats,
            context_label="kinetic_blast", active_actor_uid=attacker.uid,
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


def _firearm_has_free_hand(unit: UnitV2) -> bool:
    """UC p. 138: Check both occupied_limbs and distinct hand limb_ids across ranged_full."""
    if not unit.action_budget.free_hand_available:
        return False
    occ = set(unit.spec.occupied_limbs)
    for a in unit.spec.ranged_full:
        lid = getattr(a, "limb_id", "")
        if lid in ("right_hand", "left_hand", "both_hands"):
            occ.add(lid)
    if "both_hands" in occ:
        return False
    hand_count = sum(1 for lid in occ if "hand" in lid)
    return hand_count < 2 and len(occ) < 2


def _effective_firearm_reload_action(fspec: FirearmSpec, unit: UnitV2) -> str:
    """UC pp. 136-138: Enforce 2H & 1H early firearm reload floors without cartridges/Musket Master."""
    raw_act = str(getattr(fspec, "reload_action", "standard")).lower().strip()
    ftype = str(getattr(fspec, "firearm_type", "early")).lower().strip()
    if ftype != "early":
        return raw_act
    has_cartridges = bool(getattr(fspec, "alchemical_cartridge", False))
    nm = str(getattr(fspec, "name", "")).lower()
    is_2h = bool(getattr(fspec, "is_two_handed", False)) or any(
        k in nm for k in ("musket", "rifle", "culverin", "blunderbuss", "shotgun", "2h", "two-handed")
    )
    has_musket_master = any("musket master" in f.lower() for f in unit.spec.feats) or ("musket_master" in unit.spec.tags)
    if is_2h and not has_cartridges and not has_musket_master:
        if raw_act in ("free", "move"):
            return "standard"
    elif (not is_2h) and (not has_cartridges):
        if raw_act == "free":
            return "move"
    return raw_act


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
    if (target.hidden and not atk_see_invis) or ("blinded" in attacker.conditions.active_set()):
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
    denied_dex = target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny) or (
        attacker.hidden and not tgt_see_invis and not has_uncanny
    )
    if targets_touch:
        if denied_dex:
            dex_dodge_loss = max(0, target.spec.ac - target.spec.effective_flat_ac)
            base_ac = target.spec.touch_ac - dex_dodge_loss
        else:
            base_ac = target.spec.touch_ac
        buff_ac = target.buff_touch_bonus(exclude_dodge=denied_dex)
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
        buff_ac = target.buff_ac_bonus(exclude_dodge=denied_dex)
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
            attacker, d20, eff_atk_total, eff_ac, rng, round_num, boards, stats,
            context_label="firearm_attack", active_actor_uid=attacker.uid,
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
            r_act = _effective_firearm_reload_action(fspec_ai, unit)
            cap_ai = max(1, int(getattr(fspec_ai, "capacity", 1)))
            has_free_hand = _firearm_has_free_hand(unit)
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
    if hasattr(caster, "bab") and getattr(caster, "bab", None) is not None:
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
    racial_natural_armor: int = 0,
    continuous_natural_is_enhancement: bool = True,
    size_ac_mod: int = 0,
    melds_gear: bool = True,
    polymorph_active: bool = True,
) -> Dict[str, Any]:
    """Compute exact PF1e Polymorph AC (CRB pp. 208, 211-212): melded armor/shield cease functioning,
    continuous deflection/resistance items stay active, polymorph form natural armor REPLACES racial
    natural armor (even when form_natural_armor == 0, e.g., Cave Druid Ooze Form), and Amulet of
    Natural Armor (enhancement to natural armor) DOES stack with form natural armor."""
    active_armor = 0 if melds_gear else int(melded_armor_bonus)
    active_shield = 0 if melds_gear else int(melded_shield_bonus)
    disabled_armor = int(melded_armor_bonus) if melds_gear else 0
    disabled_shield = int(melded_shield_bonus) if melds_gear else 0
    active_deflection = int(continuous_deflection_bonus)
    # CRB p. 212: While polymorphed, the form's natural armor replaces racial natural armor (including 0 NA).
    base_form_nat = int(form_natural_armor) if polymorph_active else int(racial_natural_armor)
    if continuous_natural_is_enhancement:
        # CRB pp. 208, 211: Enhancement bonus to natural armor (Amulet of Natural Armor / Barkskin)
        # stacks with the polymorph form's natural armor bonus!
        active_natural = base_form_nat + int(continuous_natural_bonus)
    else:
        active_natural = max(base_form_nat, int(continuous_natural_bonus))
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
    scroll_type: Optional[str] = None,
    user_casting_type: Optional[str] = None,
    user_wis_mod: int = 0,
    rng: Optional[np.random.Generator] = None,
) -> Dict[str, Any]:
    """Compute PF1e Scroll vs Wand vs Staff legality, AoO provocation, CL/DC, CL mishap check, and save failure rate.

    - Scroll (spell completion, CRB p. 490): provokes AoO, pinned at item_cl and min DC (10 + SL + SL//2),
      requires matching arcane/divine type when supplied, and requires CL check (DC item_cl + 1) + Wis DC 5
      mishap check when `user_cl < item_cl` without UMD.
    - Wand (spell trigger): no AoO, usable without spell slots (e.g. L1-3 Paladin), pinned at item_cl & min DC.
    - Staff (spell trigger): no AoO, uses max(item_cl, user_cl) and wielder stat mod for DC.
    """
    kind = item_kind.strip().lower()
    sl = max(0, int(spell_level))
    min_stat_mod = sl // 2
    min_dc = 10 + sl + min_stat_mod
    type_mismatch = False
    requires_cl_check = False
    cl_check_dc: Optional[int] = None
    cl_check_success_prob: Optional[float] = None
    mishap_prob: Optional[float] = None
    cl_check_passed: Optional[bool] = None
    mishap_occurred: Optional[bool] = None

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
        if scroll_type and user_casting_type:
            type_mismatch = scroll_type.strip().lower() != user_casting_type.strip().lower()
        usable = bool(
            (
                user_has_spell_on_list
                and (not type_mismatch)
                and (user_has_slots or int(user_cl) > 0)
                and int(user_stat_mod) >= min_stat_mod
            )
            or umd_check_succeeded
        )
        activation = "spell_completion"
        if usable and (not umd_check_succeeded) and int(user_cl) < int(item_cl):
            requires_cl_check = True
            cl_check_dc = int(item_cl) + 1
            # CL checks do not auto-fail on 1 / auto-succeed on 20 (CRB p. 490)
            cl_check_success_prob = round(
                max(0.0, min(1.0, (21 - (cl_check_dc - int(user_cl))) / 20.0)),
                6,
            )
            wis_fail_prob = max(0.0, min(1.0, (5 - int(user_wis_mod) - 1) / 20.0))
            mishap_prob = round((1.0 - cl_check_success_prob) * wis_fail_prob, 6)
            if rng is not None:
                cl_roll = int(rng.integers(1, 21)) + int(user_cl)
                cl_check_passed = cl_roll >= cl_check_dc
                if not cl_check_passed:
                    wis_roll = int(rng.integers(1, 21)) + int(user_wis_mod)
                    mishap_occurred = wis_roll < 5
                else:
                    mishap_occurred = False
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
        "type_mismatch": type_mismatch,
        "requires_cl_check": requires_cl_check,
        "cl_check_dc": cl_check_dc,
        "cl_check_success_prob": cl_check_success_prob,
        "mishap_prob": mishap_prob,
        "cl_check_passed": cl_check_passed,
        "mishap_occurred": mishap_occurred,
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


def compute_vital_strike_extra_dice(weapon_dice_dmg: float, vital_strike_mult: int) -> float:
    """CRB p. 136: Vital Strike adds extra weapon damage dice ONLY (never static Str/enhancement/Power Attack, never multiplied on crit)."""
    mult = max(1, int(vital_strike_mult))
    if mult <= 1:
        return 0.0
    return max(0.0, float(weapon_dice_dmg)) * float(mult - 1)


def compute_hit_damage(
    base_weapon_dmg: float,
    multipliers: List[int],
    precision_dmg: float = 0.0,
    bonus_dice_dmg: float = 0.0,
    is_manyshot: bool = False,
    vital_strike_mult: int = 1,
    weapon_dice_dmg: Optional[float] = None,
) -> Tuple[float, float]:
    """CRB pp. 136, 184 & Lean `precision_and_bonus_dice_never_multiply`:
    Only base weapon/Str damage multiplies on crit/charge; bonus dice, precision dice, and Vital Strike
    extra weapon dice NEVER multiply. Vital Strike multiplies weapon dice only (never static bonuses).
    When `is_manyshot=True`, the second arrow adds unmultiplied base+bonus damage and NO extra precision.
    Returns `(non_precision_dmg, precision_dmg)` so precision stays subject to DR/incorporeal."""
    mult = resolve_additive_multiplier(multipliers)
    vs_dice_base = float(weapon_dice_dmg) if weapon_dice_dmg is not None else float(base_weapon_dmg)
    vs_extra = compute_vital_strike_extra_dice(vs_dice_base, vital_strike_mult)
    arrow1_non_prec = max(1.0, base_weapon_dmg) * mult + max(0.0, bonus_dice_dmg) + vs_extra
    if is_manyshot:
        arrow2_non_prec = max(1.0, base_weapon_dmg) + max(0.0, bonus_dice_dmg)
        return (arrow1_non_prec + arrow2_non_prec, max(0.0, precision_dmg))
    return (arrow1_non_prec, max(0.0, precision_dmg))


def is_vital_strike_legal(action_kind: str) -> bool:
    """Paizo Vital Strike FAQ & Lean `vital_strike_action_restrictions`:
    Legal ONLY as a standard single attack action; forbidden on charge, full attack, AoO, Cleave, Spring Attack."""
    return action_kind in ("attack", "standard_attack", "move_melee")


EITR_2021_OVERRIDE_ENGINE = build_eitr_2021_override_engine()


def resolve_eitr_risky_strike(
    bab: int,
    grip: str = "2h",
    is_offhand: bool = False,
) -> Tuple[int, int]:
    """EitR 2021 (PDF p. 34) Risky Strike universal BAB +1 option.

    Returns `(atk_penalty, dmg_bonus)`:
    - BAB < 1: `(0, 0)`
    - BAB >= 1: `step = 1 + bab // 4`, `-step` attack/CMB, `+2*step` base damage,
      `+3*step` for 2H or 1.5x primary natural, `+step` for off-hand or secondary natural.
    """
    if bab < 1:
        return (0, 0)
    step = 1 + (int(bab) // 4)
    atk_pen = -step
    g = (grip or "1h").strip().lower()
    if is_offhand or g in ("offhand", "off_hand", "off-hand", "secondary", "0.5x"):
        dmg_bonus = step
    elif g in ("2h", "two_handed", "two-handed", "1.5x", "primary_1_5x"):
        dmg_bonus = 3 * step
    else:
        dmg_bonus = 2 * step
    return (atk_pen, dmg_bonus)


def resolve_eitr_defensive_stance(bab: int) -> Tuple[int, int]:
    """EitR 2021 (PDF p. 34) Defensive Stance universal BAB +1 option.

    Returns `(melee_atk_penalty, dodge_ac_bonus)`: `(-step, +step)` for `bab >= 1`, `(0, 0)` for `bab < 1`.
    """
    if bab < 1:
        return (0, 0)
    step = 1 + (int(bab) // 4)
    return (-step, step)


def resolve_eitr_vital_strike_legality(
    use_eitr: bool,
    has_savage_charge: bool,
    action_kind: str,
) -> bool:
    """Resolve Vital Strike legality with optional EitR 2021 Savage Charge override (PDF p. 26)."""
    act = (action_kind or "").strip().lower()
    if act in ("attack", "standard_attack", "move_melee"):
        return True
    if act in ("charge", "spring_attack"):
        return bool(use_eitr and has_savage_charge)
    return False


def resolve_eitr_dodge_aoo_ac(
    use_eitr: bool,
    has_dodge: bool,
    has_mobility: bool,
    is_movement_aoo: bool,
) -> int:
    """Resolve Dodge/Mobility AC bonus under EitR 2021 (pp. 8, 15) vs 1PP CRB.

    - EitR with `has_dodge`: `+5` on movement AoOs, `+1` otherwise (`has_mobility` is absorbed).
    - 1PP: `+1` if `has_dodge`, plus `+4` if `has_mobility` on movement AoOs.
    """
    if use_eitr:
        if not has_dodge:
            return 0
        return 5 if is_movement_aoo else 1
    bonus = 1 if has_dodge else 0
    if has_mobility and is_movement_aoo:
        bonus += 4
    return bonus


def _resolve_eitr_unit_bab(unit: UnitV2) -> int:
    bab_val = getattr(unit.spec, "bab", None)
    if bab_val is not None:
        return max(0, int(bab_val))
    hd_val = getattr(unit.spec, "hit_dice", 0)
    if hd_val > 0:
        return max(0, int(hd_val))
    return max(1, int(round(unit.spec.cr)))


def _resolve_eitr_shield_focus_ranged_ac(
    target: UnitV2,
    atk_spec: AttackSpec,
    is_ranged_atk: bool,
) -> int:
    """EitR 2021 (pp. 10, 26): Shield Focus adds +4 additional (+5 total) AC vs ranged attacks
    (excluding spells/natural attacks), and Greater Shield Focus extends this to ranged touch attacks."""
    if not is_ranged_atk:
        return 0
    tgt_feats_l = [str(f).lower() for f in target.spec.feats]
    tgt_tags_l = {str(t).lower() for t in target.spec.tags}
    has_sf = ("shield_focus" in tgt_tags_l) or any("shield focus" in f for f in tgt_feats_l)
    if not has_sf:
        return 0
    has_gsf = ("greater_shield_focus" in tgt_tags_l) or any("greater shield focus" in f for f in tgt_feats_l)
    if atk_spec.is_touch or atk_spec.is_spell:
        return 4 if (atk_spec.is_touch and has_gsf) else 0
    if atk_spec.attack_kind == "natural":
        return 0
    return 4


def _resolve_eitr_vital_strike_mult(unit: UnitV2, action_kind: str) -> Optional[int]:
    """Return Vital Strike multiplier (2/3/4) when EitR Savage Charge or standard-attack legality holds."""
    use_eitr = bool(_get_t4_attr(unit, "use_elephant_in_the_room", False))
    if not use_eitr:
        return None
    feats_l = [str(f).lower() for f in unit.spec.feats]
    tags_l = {str(t).lower() for t in unit.spec.tags}
    has_vs = bool(unit.spec.has_vital_strike) or any("vital strike" in f for f in feats_l)
    if not has_vs:
        return None
    has_savage = (
        bool(_get_t4_attr(unit, "has_savage_charge", False))
        or ("savage_charge" in tags_l)
        or any("savage charge" in f for f in feats_l)
    )
    if not resolve_eitr_vital_strike_legality(use_eitr, has_savage, action_kind):
        return None
    if any("greater vital strike" in f for f in feats_l):
        return 4
    if any("improved vital strike" in f for f in feats_l):
        return 3
    return 2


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
    1. Pinned units cannot attack; grappled units cannot wield two-handed weapons.
    2. Occupied weapon/shield limbs cannot also make natural attacks (`occupied_limbs`),
       and natural attacks never get BAB iteratives on the same limb.
    3. Mixing manufactured weapons with natural attacks demotes ALL natural attacks to secondary
       (-5 attack, or -2 with Multiattack; 0.5x Str damage when `str_mod > 0`).
    4. Off-hand manufactured attacks cap Str at 0.5x without Double Slice and take -2 extra with non-light weapons.
    5. A sole primary natural attack gets 1.5x Str damage (`str_mod > 0`).
    6. Haste appends 1 extra attack ONLY for manufactured or primary natural attacks (NEVER secondary!)."""
    active_conds = attacker.conditions.active_set()
    if "pinned" in active_conds:
        return ()
    is_grappled = ("grappled" in active_conds) or (attacker.grappled_turns > 0)

    def _is_two_handed_manufactured(a: AttackSpec) -> bool:
        if a.attack_kind != "manufactured":
            return False
        if a.limb_id == "both_hands":
            return True
        nm_l = a.name.lower()
        return any(
            kw in nm_l
            for kw in (
                "two-handed", "two handed", "(2h)", "greatsword", "greataxe", "earth breaker",
                "falchion", "nodachi", "glaive", "guisarme", "halberd", "ranseur", "longspear",
                "quarterstaff", "greatclub", "scythe", "elven curve", "lucerne", "fauchard",
                "bardiche", "longbow", "composite longbow", "heavy crossbow",
            )
        )

    occupied = set(attacker.spec.occupied_limbs)
    for a in routine:
        if a.attack_kind == "manufactured" and a.limb_id:
            if is_grappled and _is_two_handed_manufactured(a):
                continue
            occupied.add(a.limb_id)

    filtered: List[AttackSpec] = []
    seen_nat_limbs: set = set()
    for a in routine:
        if is_grappled and _is_two_handed_manufactured(a):
            continue
        if a.attack_kind == "natural" and a.limb_id:
            if a.limb_id in occupied:
                continue  # Blocked: limb already holds a weapon or shield!
            if is_full_attack and a.limb_id in seen_nat_limbs:
                continue  # CRB p. 182 / Bestiary p. 301: Natural weapons do NOT gain iterative attacks on the same limb!
            seen_nat_limbs.add(a.limb_id)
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
    has_double_slice = any("double slice" in f.lower() for f in attacker.spec.feats) or (
        "double_slice" in attacker.spec.tags
    )
    def _is_offhand_mfg(a: AttackSpec) -> bool:
        if a.attack_kind != "manufactured":
            return False
        nm_l = a.name.lower()
        return a.limb_id == "left_hand" or "offhand" in nm_l or "off-hand" in nm_l or "off hand" in nm_l

    has_main_mfg = any(a.attack_kind == "manufactured" and not _is_offhand_mfg(a) for a in filtered)
    has_nonlight_offhand = False
    for a in filtered:
        if has_main_mfg and _is_offhand_mfg(a):
            nm_l = a.name.lower()
            if (
                any(
                    w in nm_l
                    for w in (
                        "longsword", "battleaxe", "warhammer", "flail", "morningstar",
                        "rapier", "scimitar", "trident", "bastard", "non-light", "nonlight",
                    )
                )
                and "light" not in nm_l.replace("non-light", "").replace("nonlight", "")
            ):
                has_nonlight_offhand = True
                break

    normalized: List[AttackSpec] = []

    for a in filtered:
        if a.attack_kind == "natural":
            # Bestiary 1 p. 302: A sole natural attack (no manufactured weapons, single natural attack)
            # ALWAYS promotes to primary with full BAB and 1.5x Str damage, even if marked is_primary=False!
            promoted_sole = is_sole_natural and (not a.is_primary)
            demoted = has_manufactured and a.is_primary
            eff_primary = (a.is_primary or is_sole_natural) and not has_manufactured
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
            elif eff_primary and is_sole_natural:
                if promoted_sole:
                    atk_adj = 2 if attacker.spec.has_multiattack else 5
                if a.str_mod > 0:
                    base_mult = float(explicit_mult) if explicit_mult is not None else (0.5 if promoted_sole else 1.0)
                    if base_mult < 1.5:
                        dmg_adj = float((a.str_mod * 3) // 2 - int(math.floor(a.str_mod * base_mult)))
            elif eff_primary and not is_sole_natural and a.str_mod > 0:
                # Multiple natural attacks: primary gets at most 1.0x Str (CRB p. 302)
                if explicit_mult is not None and float(explicit_mult) > 1.0:
                    dmg_adj = -float(int(math.floor(a.str_mod * float(explicit_mult))) - a.str_mod)
            normalized.append(replace(a, is_primary=eff_primary, atk=a.atk + atk_adj, dmg=max(1.0, a.dmg + dmg_adj)))
        else:
            atk_adj = -2 if (has_nonlight_offhand and "-4" not in a.name.lower()) else 0
            dmg_adj = 0.0
            if _is_offhand_mfg(a) and has_main_mfg and not has_double_slice and a.str_mod > 0:
                explicit_mult = getattr(a, "str_mult", None)
                if explicit_mult is None or float(explicit_mult) > 0.5:
                    if "0.5x" not in a.name.lower():
                        dmg_adj = -float(a.str_mod - (a.str_mod // 2))
            if atk_adj != 0 or dmg_adj != 0.0:
                normalized.append(replace(a, atk=a.atk + atk_adj, dmg=max(1.0, a.dmg + dmg_adj)))
            else:
                normalized.append(a)

    # Optional EitR 2021: Greater TWF automatically adds 2nd (-5) at BAB +6 and 3rd (-10) at BAB +11
    if is_full_attack and bool(_get_t4_attr(attacker, "use_elephant_in_the_room", False)) and normalized:
        atk_feats_l = [str(f).lower() for f in attacker.spec.feats]
        if any("greater two-weapon fighting" in f or "greater twf" in f for f in atk_feats_l):
            bab_val = _resolve_eitr_unit_bab(attacker)
            offhands = [a for a in normalized if _is_offhand_mfg(a)]
            if offhands and bab_val >= 6:
                lead_off = offhands[0]
                if len(offhands) == 1:
                    normalized.append(replace(lead_off, atk=lead_off.atk - 5))
                if bab_val >= 11 and len([a for a in normalized if _is_offhand_mfg(a)]) < 3:
                    normalized.append(replace(lead_off, atk=lead_off.atk - 10))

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
                # CRB p. 294: Haste extra attack never inherits Manyshot
                normalized.append(replace(cand, is_manyshot=False) if getattr(cand, "is_manyshot", False) else cand)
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
            aoo_left=effective_aoos_per_round(spec),
            is_summon=True, summon_turns_left=sspec.duration, summoner_uid=caster.uid,
            dependent_link=DependentLink(kind="summon", owner_uid=caster.uid, banish_on_owner_ko=False),
        )
        if _is_unit_in_amf(su, units):
            stats["amf_ability_blocks"] = stats.get("amf_ability_blocks", 0) + 1
            stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
            continue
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


def end_polymorph_on_unit(unit: UnitV2) -> int:
    """End an active polymorph on `unit`, restoring base spec and subtracting gained Con HP (CRB pp. 16, 212)."""
    hp_lost = max(0, int(getattr(unit, "polymorph_hp_bonus", 0) or 0))
    if unit.original_spec is not None:
        unit.spec = unit.original_spec
        n_orig_aoe = len(unit.original_spec.aoes)
        unit.aoe_uses = unit.aoe_uses[:n_orig_aoe]
        unit.aoe_cds = unit.aoe_cds[:n_orig_aoe]
        unit.original_spec = None
    if hp_lost > 0:
        unit.hp = min(unit.hp - hp_lost, unit.spec.hp)
    else:
        unit.hp = min(unit.hp, unit.spec.hp)
    unit.polymorphed_turns = 0
    unit.polymorph_form = ""
    unit.polymorph_hp_bonus = 0
    unit.size_ledger.clear_polymorph()
    return hp_lost


def apply_reflex_evasion_multiplier(target: UnitV2, save_passed: bool, half_on_save: bool = True) -> float:
    """CRB p. 68: Evasion takes 0 on passed Reflex half; Improved Evasion takes 0 on pass and 0.5 on fail."""
    if not half_on_save:
        return 0.0 if save_passed else 1.0
    act = target.conditions.active_set()
    helpless = bool(act & {"helpless", "paralyzed", "unconscious"})
    feats_l = {str(f).strip().lower() for f in getattr(target.spec, "feats", ())}
    tags_l = {str(t).strip().lower() for t in getattr(target.spec, "tags", ())}
    has_imp_evasion = (not helpless) and (
        "improved evasion" in feats_l or "improved_evasion" in tags_l
    )
    has_evasion = (not helpless) and (
        has_imp_evasion or "evasion" in feats_l or "evasion" in tags_l
    )
    if save_passed:
        return 0.0 if has_evasion else 0.5
    return 0.5 if has_imp_evasion else 1.0


def resolve_targeted_dispel(
    caster: UnitV2,
    target: UnitV2,
    rng: np.random.Generator,
    *,
    is_greater: bool = False,
    caster_cl: Optional[int] = None,
    round_num: int = 1,
    boards: Optional[Dict[int, BeliefBoardV2]] = None,
    stats: Optional[Dict[str, Any]] = None,
    per_unit_stats: Optional[Dict[int, Dict[str, Any]]] = None,
) -> List[str]:
    """CRB pp. 221, 272: Targeted Dispel Magic / Greater Dispel Magic.

    - Skips (Ex), (Na), and (Su) buffs (only spells & SLAs are subject to Dispel Magic).
    - Checks active spell/SLA buffs AND magical `active_wards` sorted highest CL first.
    - Strips up to 1 effect (Dispel Magic) or `max(1, CL // 4)` effects (Greater Dispel Magic).
    """
    eff_cl = max(1, int(caster_cl if caster_cl is not None else round(caster.spec.cr)))
    max_strip = max(1, eff_cl // 4) if is_greater else 1
    if stats is not None:
        stats["dispels_cast"] = stats.get("dispels_cast", 0) + 1

    dispellable_kinds = {"spell", "spell_arcane", "spell_divine", "spell_psychic", "sp", ""}
    non_dispellable_buffs: List[ActiveBuff] = []
    # Pool entries: (cl, kind_tag, payload)
    pool: List[Tuple[int, str, Any]] = []
    for ab in list(target.active_buffs):
        ak = str(getattr(ab, "ability_kind", "spell") or "spell").strip().lower()
        if ak not in dispellable_kinds:
            non_dispellable_buffs.append(ab)
        else:
            pool.append((max(1, int(ab.caster_level)), "buff", ab))

    ward_cl_map = target.__dict__.get("ward_caster_levels", {}) or {}
    default_ward_cl = max(1, int(round(target.spec.cr)))
    for w_name in sorted(target.active_wards):
        w_cl = max(1, int(ward_cl_map.get(w_name, default_ward_cl)))
        pool.append((w_cl, "ward", w_name))

    # CRB p. 272: Roll dispel checks starting with the highest caster level first!
    pool.sort(key=lambda item: item[0], reverse=True)

    stripped_names: List[str] = []
    kept_buffs: List[ActiveBuff] = list(non_dispellable_buffs)
    kept_wards: Set[str] = set()

    for eff_item_cl, kind_tag, payload in pool:
        if len(stripped_names) < max_strip:
            dc_disp = 11 + eff_item_cl
            roll_disp = int(rng.integers(1, 21)) + eff_cl
            if roll_disp >= dc_disp:
                disp_label = payload.name if kind_tag == "buff" else str(payload)
                stripped_names.append(disp_label)
                if stats is not None:
                    stats["dispels_landed"] = stats.get("dispels_landed", 0) + 1
                if per_unit_stats is not None and caster.uid in per_unit_stats:
                    per_unit_stats[caster.uid]["dispels_landed"] = (
                        per_unit_stats[caster.uid].get("dispels_landed", 0) + 1
                    )
                if boards:
                    _broadcast_event(
                        CombatEvent(
                            round_num=round_num,
                            kind="dispel",
                            actor_uid=caster.uid,
                            target_uid=target.uid,
                            roll_total=roll_disp,
                            dc=dc_disp,
                            passed=True,
                            detail=disp_label,
                        ),
                        boards,
                    )
                continue
        if kind_tag == "buff":
            kept_buffs.append(payload)
        else:
            kept_wards.add(str(payload))

    target.active_buffs = kept_buffs
    target.active_wards = kept_wards
    if stripped_names and not any("invisibility" in ab.name.lower() for ab in target.active_buffs):
        if target.hidden:
            target.hidden = False
            if boards:
                _broadcast_event(
                    CombatEvent(
                        round_num=round_num,
                        kind="stealth_reveal",
                        actor_uid=target.uid,
                        detail=f"{target.x},{target.y},{target.z}",
                    ),
                    boards,
                )
    return stripped_names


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
        if caster.original_spec is not None:
            orig = caster.original_spec
            caster.hp = min(caster.hp, orig.hp)
            caster.spec = orig
    else:
        if caster.polymorphed_turns > 0 and caster.original_spec is not None:
            # Replace active polymorph cleanly: restore base spec & subtract prior Con HP (no double-poly HP stacking!)
            end_polymorph_on_unit(caster)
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

    if pspec.is_size_only:
        new_aoes = base.aoes
        if pspec.breath_weapon is not None:
            new_aoes = base.aoes + (pspec.breath_weapon,)
            caster.aoe_uses.append(pspec.breath_weapon.uses)
            caster.aoe_cds.append(0)
    else:
        # CRB p. 212: True polymorph loses form-dependent Ex/Su abilities (e.g. breath weapons)
        kept_aoes: List[AoESpec] = []
        kept_uses: List[int] = []
        kept_cds: List[int] = []
        for idx_a, a in enumerate(base.aoes):
            if a.is_spell:
                kept_aoes.append(a)
                kept_uses.append(caster.aoe_uses[idx_a] if idx_a < len(caster.aoe_uses) else a.uses)
                kept_cds.append(caster.aoe_cds[idx_a] if idx_a < len(caster.aoe_cds) else 0)
        if pspec.breath_weapon is not None:
            kept_aoes.append(pspec.breath_weapon)
            kept_uses.append(pspec.breath_weapon.uses)
            kept_cds.append(0)
        new_aoes = tuple(kept_aoes)
        caster.aoe_uses = kept_uses
        caster.aoe_cds = kept_cds

    caster.x, caster.y = new_x, new_y
    is_humanoid_poly = ("alter self" in pspec.name.lower()) or ("humanoid" in pspec.form_name.lower())
    use_meld = bool(_get_t4_attr(caster, "polymorph_melds_gear", True)) and (not pspec.is_size_only) and (not is_humanoid_poly)
    melded_arm = int(_get_t4_attr(caster, "melded_armor_bonus", 0) or 0)
    melded_shd = int(_get_t4_attr(caster, "melded_shield_bonus", 0) or 0)
    cont_nat = int(_get_t4_attr(caster, "continuous_natural_bonus", 0) or 0)
    if use_meld and (melded_arm > 0 or melded_shd > 0):
        cont_defl = int(_get_t4_attr(caster, "continuous_deflection_bonus", 0) or 0)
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
    elif use_meld:
        # Strip worn armor/shield/racial natural armor; Amulet of Natural Armor (enhancement) stacks with form natural armor!
        new_poly_ac = max(5, base.touch_ac + d_dex + cont_nat + pspec.nac_bonus + sz_ac_pen)
    else:
        new_poly_ac = max(5, base.ac + d_ac)
    eff_fly = base.fly_sq if pspec.is_size_only else pspec.fly_sq
    eff_reach = max(base.reach_sq, pspec.reach_sq) if pspec.is_size_only else pspec.reach_sq
    eff_pounce = base.has_pounce if pspec.is_size_only else pspec.grant_pounce
    eff_grab = base.has_grab if pspec.is_size_only else pspec.grant_grab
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
        fly_sq=eff_fly,
        reach_sq=eff_reach,
        melee_full=new_melee,
        melee_single=new_melee[0] if new_melee else base.melee_single,
        aoes=new_aoes,
        has_pounce=eff_pounce,
        has_grab=eff_grab,
        appearance=replace(base.appearance, size=pspec.target_size, footprint=eff_fp, has_visible_wings=eff_fly > 0),
    )
    caster.hp = min(caster.spec.hp, caster.hp + hp_add)
    caster.polymorphed_turns = pspec.duration
    caster.polymorph_form = pspec.form_name
    caster.polymorph_hp_bonus = hp_add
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


def expand_enhancement_materials(materials: frozenset, weapon_enhancement_bonus: int = 0) -> frozenset:
    """CRB p. 562 / Bestiary 1 p. 299: Expand weapon enhancement bonus into DR-bypassing materials.

    +1 -> magic; +3 -> cold_iron & silver; +4 -> adamantine; +5 -> good, evil, lawful, chaotic.
    """
    enh = int(weapon_enhancement_bonus)
    if enh <= 0:
        return frozenset(materials)
    eff = set(materials)
    if enh >= 1:
        eff.add("magic")
    if enh >= 3:
        eff.add("cold_iron")
        eff.add("silver")
    if enh >= 4:
        eff.add("adamantine")
    if enh >= 5:
        eff.update(("good", "evil", "lawful", "chaotic"))
    return frozenset(eff)


def _swarm_weapon_multiplier(size: str, dmg_type: str) -> float:
    """Bestiary 1 p. 315: Fine/Diminutive swarms are weapon-immune; Tiny swarms halve slashing/piercing and take full bludgeoning."""
    sz = (size or "Medium").strip().lower()
    if sz in ("fine", "diminutive"):
        return 0.0
    if sz == "tiny":
        return 1.0 if dmg_type == "bludgeoning" else 0.5
    return 1.0


def is_crit_immune(target: UnitV2, materials: frozenset = frozenset()) -> bool:
    """Bestiary 1 pp. 301, 307-308, 315: Oozes, Elementals, Swarms, and Incorporeal (without Ghost Touch) are immune to critical hits."""
    if target.spec.is_swarm:
        return True
    if target.spec.is_incorporeal and ("ghost_touch" not in materials):
        return True
    ctype_l = target.spec.ctype.strip().lower()
    if ctype_l in ("ooze", "elemental") or ("elemental" in ctype_l):
        return True
    tags_l = {str(t).strip().lower() for t in target.spec.tags}
    if tags_l & {"crit_immune", "ooze", "elemental"}:
        return True
    if target.conditions.immunities & {"critical_hits", "crit_immune"}:
        return True
    return False


def resolve_crit_confirmation(
    threat_d20: int,
    crit_range_min: int,
    confirm_d20: int,
    confirm_bonus: int,
    target_ac: int,
    target_crit_immune: bool = False,
) -> bool:
    """CRB p. 184: Crit confirmation respects crit immunity, nat 1 auto-fail, and nat 20 auto-confirm."""
    if target_crit_immune or int(threat_d20) < int(crit_range_min):
        return False
    if int(confirm_d20) == 1:
        return False
    if int(confirm_d20) == 20:
        return True
    return (int(confirm_d20) + int(confirm_bonus)) >= int(target_ac)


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
    is_spell: bool = False,
    weapon_enhancement_bonus: int = 0,
    is_channel: bool = False,
) -> int:
    """Applies exact PF1e Swarm traits, Incorporeal, DR (with enhancement bypass), ER/Vulnerability, undead polarity, precision-before-DR, and regeneration suppression."""
    if not target.alive:
        return 0
    was_alive = True
    raw_i = max(1, int(round(raw_dmg)))
    blocked = 0
    dealt = raw_i
    eff_materials = expand_enhancement_materials(materials, weapon_enhancement_bonus)

    # Bestiary p. 316: Negative energy heals undead instead of harming them
    is_undead = target.spec.ctype.strip().lower() == "undead"
    if is_undead and dmg_type == "negative":
        healed = min(raw_i, max(0, target.spec.hp - target.hp))
        target.hp += healed
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                target_uid=target.uid, dmg_dealt=0, dmg_blocked=raw_i,
                dmg_type=dmg_type, detail="negative_energy_heals_undead",
            ),
            boards,
        )
        return 0

    # Energy immunity, vulnerability (+50% BEFORE resistance; Bestiary p. 305, CRB p. 12 floor), and resistance (non-stacking max)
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
        vuln_set = {str(e).strip().lower() for e in getattr(target.spec, "energy_vulnerable", ())}
        if dmg_type in vuln_set and dealt > 0:
            dealt = int(math.floor(dealt * 1.5))
        res_map: Dict[str, int] = {}
        for et, val in target.spec.energy_resist:
            et_l = str(et).strip().lower()
            if val > res_map.get(et_l, 0):
                res_map[et_l] = int(val)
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

    # Incorporeal defenses (Bestiary 1 p. 301):
    # - Incorporeal attacker vs incorporeal target -> 100%
    # - Force / Ghost Touch / Channel energy (or non-spell positive channel) -> 100%
    # - Non-magical physical weapons -> 0%
    # - Magic weapons, physical-damage spells, and non-force energy/spells -> floor(dmg / 2) (CRB p. 12)
    attacker_incorp = bool(getattr(attacker.spec, "is_incorporeal", False))
    if target.spec.is_incorporeal and not attacker_incorp and dealt > 0:
        full_vs_incorp = (
            dmg_type == "force"
            or "ghost_touch" in eff_materials
            or "force" in eff_materials
            or is_channel
            or (dmg_type == "positive" and not is_spell)
        )
        if not full_vs_incorp:
            if dmg_type in PHYSICAL_TYPES and (not is_spell) and ("magic" not in eff_materials):
                blocked += dealt
                dealt = 0
            else:
                halved = math.floor(dealt * 0.5)
                blocked += dealt - halved
                dealt = halved

    # Bestiary 1 p. 315 Swarm weapon immunity / Tiny swarm slashing-piercing halving
    if target.spec.is_swarm and dealt > 0:
        if dmg_type in PHYSICAL_TYPES and not is_aoe and not is_spell and "force" not in eff_materials:
            sw_mult = _swarm_weapon_multiplier(target.spec.size, dmg_type)
            if sw_mult <= 0.0:
                _broadcast_event(
                    CombatEvent(
                        round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                        target_uid=target.uid, dmg_dealt=0, dmg_blocked=dealt,
                        dmg_type=dmg_type, detail="swarm_weapon_immune",
                    ),
                    boards,
                )
                return 0
            if sw_mult < 1.0:
                halved = math.floor(dealt * sw_mult)
                blocked += dealt - halved
                dealt = halved

    # Physical Damage Reduction (CRB p. 562: spells and AoEs ignore DR!)
    if dmg_type in PHYSICAL_TYPES and dealt > 0 and (not is_aoe) and (not is_spell):
        dr_list = list(getattr(target.spec, "dr_entries", ()) or ())
        if target.spec.dr_amount > 0:
            dr_list.append((target.spec.dr_amount, target.spec.dr_bypass, target.spec.dr_bypass_all))
        if dr_list:
            best_unbypassed_dr = 0
            any_bypassed = False
            for dr_amt, dr_byp, dr_all in dr_list:
                if dr_amt <= 0:
                    continue
                if dr_all and dr_byp:
                    bypassed = dr_byp.issubset(eff_materials)
                else:
                    bypassed = bool(dr_byp and (eff_materials & dr_byp))
                if bypassed:
                    any_bypassed = True
                elif dr_amt > best_unbypassed_dr:
                    best_unbypassed_dr = dr_amt
            if best_unbypassed_dr > 0:
                dr_blk = min(dealt, best_unbypassed_dr)
                blocked += dr_blk
                dealt -= dr_blk
            elif any_bypassed:
                stats["dr_bypasses"] += 1

    # Bestiary 1 p. 315 & CRB p. 12: Swarms take +50% damage (rounded down via floor) from AoE effects after mitigation
    if target.spec.is_swarm and is_aoe and dealt > 0:
        dealt = int(math.floor(dealt * 1.5))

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

    # Check Regeneration Suppression BEFORE evaluating death/negative HP (Bestiary 1 p. 303: 1 round following attack)
    if dealt > 0 and target.spec.regen_amount > 0 and (
        dmg_type in target.spec.regen_suppress or (eff_materials & target.spec.regen_suppress)
    ):
        target.regen_suppressed_turns = 1
        stats["regen_suppressions"] += 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="regen", actor_uid=attacker.uid,
                target_uid=target.uid, dmg_dealt=0, dmg_type=dmg_type, detail="suppressed",
            ),
            boards,
        )

    mprof_tgt: Optional[MythicProfile] = _get_t4_attr(target, "mythic_profile", None)
    if mprof_tgt is not None:
        _init_unit_tier4_state(target)
        death_hp = hard_to_kill_death_hp(mprof_tgt.con_score, is_mythic=mprof_tgt.has_hard_to_kill)
        target.death_hp_threshold = death_hp
        raw_hp = target.hp - hp_dmg
        if raw_hp <= death_hp and not (target.spec.regen_amount > 0 and target.regen_suppressed_turns == 0):
            target.hp = death_hp
            target.is_dead = True
        else:
            target.hp = raw_hp
            target.is_dead = False
            if mprof_tgt.has_hard_to_kill and hp_dmg > 0 and raw_hp <= -mprof_tgt.con_score:
                stats["mythic_hard_to_kill_saves"] = stats.get("mythic_hard_to_kill_saves", 0) + 1
    elif target.spec.regen_amount > 0:
        # Bestiary 1 p. 303: Regenerating creatures drop into unconscious negative HP instead of bouncing to 1 HP.
        # While regeneration functions (unsuppressed), they cannot die from HP damage.
        target.hp = target.hp - hp_dmg
        if target.regen_suppressed_turns == 0:
            target.is_dead = False
        else:
            con_score = int(target.spec.con_val) if getattr(target.spec, "con_val", None) is not None else 10
            target.is_dead = target.hp <= -con_score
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

    _broadcast_event(
        CombatEvent(
            round_num=round_num, kind="damage", actor_uid=attacker.uid,
            target_uid=target.uid, dmg_dealt=dealt, dmg_blocked=blocked,
            dmg_type=dmg_type, materials=eff_materials,
            detail="melee" if unit_dist_3d(attacker, target) <= max(1, attacker.spec.reach_sq) else "ranged",
        ),
        boards,
    )
    per_u = stats.get("_per_unit")
    if isinstance(per_u, dict):
        if attacker.uid in per_u:
            per_u[attacker.uid]["damage_dealt"] += dealt
        if target.uid in per_u:
            per_u[target.uid]["damage_taken"] += dealt
        if was_alive and not target.alive:
            if attacker.uid in per_u and attacker.uid != target.uid:
                per_u[attacker.uid]["kills"] += 1
            if target.uid in per_u:
                per_u[target.uid]["ko_count"] += 1
    if was_alive and not target.alive and units is not None:
        # Release any unit grappled by the KO'd grappler!
        for other in units:
            if other.grappler_uid == target.uid:
                other.grappler_uid = -1
                other.grappled_turns = 0
                other.conditions.durations.pop("grappled", None)
                other.conditions.durations.pop("pinned", None)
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
    ability_kind: str = "spell",
) -> bool:
    """Returns True if spell/SLA penetrates Antimagic Field, Spell Immunity, and SR; emits CombatEvents."""
    if not is_spell:
        return True
    # Tier 0 Override: Antimagic Field suppresses spells & SLAs cast from or into an AMF (CRB p. 244)
    if not resolve_ability_amf_check(ability_kind, caster, target, stats=stats, boards=boards, round_num=round_num):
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
    manyshot_secondary: bool = False,
    is_movement_aoo: bool = False,
    vital_strike_mult: int = 1,
) -> int:
    if not target.alive:
        return 0
    if attacker.is_summon and _is_unit_in_amf(attacker, units):
        stats["amf_ability_blocks"] = stats.get("amf_ability_blocks", 0) + 1
        stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
        return 0
    if atk_spec.is_spell:
        ab_kind = _infer_casting_tradition(attacker, atk_spec.name)
        if not _check_spell_defenses(attacker, target, True, True, round_num, boards, rng, stats, ability_kind=ab_kind):
            return 0
        if _is_underwater(attacker, target, bmap) and (atk_spec.dmg_type == "fire" or "fire" in atk_spec.name.lower()):
            cl = max(1, int(round(attacker.spec.cr)))
            if int(rng.integers(1, 21)) + cl < 21:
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
    if (target.hidden and not atk_see_invis) or ("blinded" in attacker.conditions.active_set()):
        conc = max(conc, 0.50)
    if conc > 0.0 and float(rng.random()) < conc:
        stats["concealment_misses"] += 1
        return 0

    has_uncanny = ("uncanny_dodge" in target.spec.tags) or any("uncanny" in f.lower() for f in target.spec.feats)
    feinted_by_atk = (not is_ranged_atk) and (target.__dict__.get("feinted_by_uid", -1) == attacker.uid)
    if feinted_by_atk:
        target.__dict__["feinted_by_uid"] = -1
    denied_dex = (
        target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny)
        or feinted_by_atk
        or (attacker.hidden and not tgt_see_invis and not has_uncanny)
    )
    if atk_spec.is_touch:
        if denied_dex:
            dex_dodge_loss = max(0, target.spec.ac - target.spec.effective_flat_ac)
            base_ac = target.spec.touch_ac - dex_dodge_loss
        else:
            base_ac = target.spec.touch_ac
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
    buff_ac = target.buff_touch_bonus(exclude_dodge=denied_dex) if atk_spec.is_touch else target.buff_ac_bonus(exclude_dodge=denied_dex)
    pfe_ac_bonus = 2 if (tgt_pfe_active and attacker.spec.is_evil) else 0
    tgt_active = target.conditions.active_set()
    is_helpless_or_para = bool(tgt_active & {"helpless", "paralyzed"})
    if is_ranged_atk:
        prone_ac_mod = 4 if target.prone else 0
        helpless_ac_mod = 0
    else:
        # CRB p. 567: Helpless -4 melee AC is equivalent to prone and does not double-stack
        prone_ac_mod = -4 if (target.prone and not is_helpless_or_para) else 0
        helpless_ac_mod = -4 if is_helpless_or_para else 0
    tgt_cond_pens = target.conditions.combat_penalties()
    atk_cond_pens = attacker.conditions.combat_penalties()
    eitr_ac_bonus = 0
    if bool(_get_t4_attr(target, "use_elephant_in_the_room", False)):
        if is_movement_aoo and not denied_dex:
            has_tgt_dodge = ("dodge" in {str(t).lower() for t in target.spec.tags}) or any(
                "dodge" in str(f).lower() for f in target.spec.feats
            )
            if has_tgt_dodge:
                # Spec AC already includes Dodge's +1 baseline; EitR adds +4 (+5 total) vs movement AoOs.
                eitr_ac_bonus += resolve_eitr_dodge_aoo_ac(True, True, False, True) - 1
        eitr_ac_bonus += _resolve_eitr_shield_focus_ranged_ac(target, atk_spec, is_ranged_atk)
        if bool(_get_t4_attr(target, "uses_defensive_stance", False)) and not denied_dex:
            _, ds_ac = resolve_eitr_defensive_stance(_resolve_eitr_unit_bab(target))
            eitr_ac_bonus += ds_ac
    eff_ac = base_ac + buff_ac + pfe_ac_bonus + eitr_ac_bonus - target.charge_ac_pen + target.total_def + (4 if cover else 0) + prone_ac_mod + helpless_ac_mod + tgt_cond_pens["ac"]

    uw_active = _is_underwater(attacker, target, bmap)
    uw_has_fom = ("freedom_of_movement" in attacker.active_wards) and not attacker.in_antimagic_field
    uw_slashing_bludgeon = uw_active and (not uw_has_fom) and (not atk_spec.is_spell) and atk_spec.dmg_type in ("slashing", "bludgeoning")
    uw_atk_pen = -2 if uw_slashing_bludgeon else 0

    eitr_atk_pen = 0
    eitr_dmg_bonus = 0
    if bool(_get_t4_attr(attacker, "use_elephant_in_the_room", False)):
        atk_bab = _resolve_eitr_unit_bab(attacker)
        if bool(_get_t4_attr(attacker, "uses_risky_strike", False)) and not atk_spec.is_touch:
            explicit_grip = _get_t4_attr(attacker, "risky_strike_grip", None)
            rs_offhand = bool(_get_t4_attr(attacker, "risky_strike_is_offhand", False)) or (
                atk_spec.limb_id == "left_hand"
            ) or (atk_spec.attack_kind == "natural" and not atk_spec.is_primary)
            if explicit_grip is not None:
                rs_grip = str(explicit_grip)
            else:
                nm_l = atk_spec.name.lower()
                is_2h = atk_spec.limb_id == "both_hands" or any(
                    kw in nm_l
                    for kw in (
                        "two-handed", "two handed", "(2h)", "greatsword", "greataxe",
                        "earth breaker", "falchion", "nodachi", "glaive", "guisarme",
                        "halberd", "ranseur", "longspear", "quarterstaff", "greatclub",
                        "scythe", "lucerne", "fauchard", "bardiche",
                    )
                )
                rs_grip = "2h" if is_2h else "1h"
            rs_atk, rs_dmg = resolve_eitr_risky_strike(atk_bab, grip=rs_grip, is_offhand=rs_offhand)
            eitr_atk_pen += rs_atk
            eitr_dmg_bonus += rs_dmg
        if bool(_get_t4_attr(attacker, "uses_defensive_stance", False)) and not is_ranged_atk:
            ds_atk, _ = resolve_eitr_defensive_stance(atk_bab)
            eitr_atk_pen += ds_atk

    d20 = int(rng.integers(1, 21))
    is_nat1 = d20 == 1
    is_nat20 = d20 == 20
    prone_atk_pen = -4 if (attacker.prone and not is_ranged_atk) else 0
    grap_atk_pen = -2 if (attacker.grappled_turns > 0 and "grappled" not in attacker.conditions.active_set()) else 0
    disarm_atk_pen = -4 if (attacker.disarmed_turns > 0 and atk_spec.attack_kind == "manufactured") else 0
    # Tier 2.1: Hunter Tactics / Teamwork Feats (Pack Flanking + Outflank + Precise Strike)
    flank_bonus, outflank_crit_aoo, precise_strike_dmg = resolve_teamwork_flank_bonus(
        attacker, target, units, bmap, flanking
    )
    bonus = atk_spec.atk + attacker.buff_atk_bonus() + flank_bonus + (2 if charge else 0) + prone_atk_pen + grap_atk_pen + disarm_atk_pen + uw_atk_pen + eitr_atk_pen + atk_cond_pens["attack"]
    total = d20 + bonus
    hit = is_nat20 or ((not is_nat1) and total >= eff_ac)
    if (not hit) and (not is_nat1) and (_get_t4_attr(attacker, "mythic_profile", None) is not None):
        converted, _, surged_total = try_mythic_reactive_surge(
            attacker, d20, total, eff_ac, rng, round_num, boards, stats,
            context_label="attack", active_actor_uid=attacker.uid,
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
    dmg_spec = atk_spec.dmg
    eff_bonus_dice = atk_spec.bonus_dice_dmg
    if (not atk_spec.is_spell) and ("bomb" in atk_spec.name.lower()) and eff_bonus_dice == 0.0:
        int_mod = ((attacker.spec.int_val or 10) - 10) // 2 if attacker.spec.int_val is not None else max(0, int(round(attacker.spec.cr)) // 2)
        base_bomb_part = min(dmg_spec, 3.5 + max(0, int_mod))
        if dmg_spec > base_bomb_part:
            eff_bonus_dice = dmg_spec - base_bomb_part
            dmg_spec = base_bomb_part
    dmg_cond_pen = atk_cond_pens.get("damage", 0) if not atk_spec.is_spell else 0
    dmg_jitter = float(rng.uniform(0.78, 1.22))
    base_roll = max(1.0, (dmg_spec + dmg_cond_pen) * dmg_jitter + eitr_dmg_bonus)
    if attacker.disarmed_turns > 0 and atk_spec.attack_kind == "manufactured":
        base_roll = max(1.0, base_roll * 0.45)
    if uw_slashing_bludgeon:
        base_roll = max(1.0, base_roll * 0.5)

    # CRB p. 136: Vital Strike multiplies weapon dice ONLY (never static Str/enhancement/Power Attack/Risky Strike)
    explicit_dice = float(getattr(atk_spec, "weapon_dice_avg", 0.0) or 0.0)
    if explicit_dice > 0.0:
        weapon_dice_roll = max(1.0, explicit_dice * dmg_jitter)
    else:
        static_known = max(0, int(getattr(atk_spec, "str_mod", 0))) + max(
            0, int(getattr(atk_spec, "weapon_enhancement_bonus", 0))
        )
        raw_dice_est = max(1.0, dmg_spec - static_known) if dmg_spec > static_known else max(1.0, dmg_spec * 0.5)
        weapon_dice_roll = max(1.0, raw_dice_est * dmg_jitter)
    if attacker.disarmed_turns > 0 and atk_spec.attack_kind == "manufactured":
        weapon_dice_roll = max(1.0, weapon_dice_roll * 0.45)
    if uw_slashing_bludgeon:
        weapon_dice_roll = max(1.0, weapon_dice_roll * 0.5)

    eff_atk_mats = expand_enhancement_materials(
        atk_spec.materials, int(getattr(atk_spec, "weapon_enhancement_bonus", 0))
    )
    mults: List[int] = [] if manyshot_secondary else (list(extra_multipliers) if extra_multipliers else [])
    confirmed_crit = False
    if (not manyshot_secondary) and d20 >= atk_spec.crit_range_min:
        confirm_d20 = int(rng.integers(1, 21))
        if resolve_crit_confirmation(
            d20,
            atk_spec.crit_range_min,
            confirm_d20,
            bonus,
            eff_ac,
            target_crit_immune=is_crit_immune(target, eff_atk_mats),
        ):
            confirmed_crit = True
            mults.append(max(2, int(round(atk_spec.crit_mult))))

    sneak_extra = 0.0 if manyshot_secondary else (atk_spec.precision_dmg + precise_strike_dmg)
    has_snipers_goggles = (
        ("snipers_goggles" in attacker.spec.tags)
        or ("sniper's_goggles" in attacker.spec.tags)
        or any("sniper" in s.lower() and "goggle" in s.lower() for s in (set(attacker.spec.tags) | set(attacker.spec.feats)))
    )
    has_shadow_strike = (
        ("shadow_strike" in attacker.spec.tags)
        or any("shadow strike" in f.lower() for f in attacker.spec.feats)
    )
    sneak_range_ok = (not is_ranged_atk) or has_snipers_goggles or (unit_dist_3d(attacker, target) <= 6)
    sneak_conc_ok = (conc <= 0.0) or has_shadow_strike
    if (not manyshot_secondary) and (flank_bonus > 0 or denied_dex) and attacker.spec.has_sneak and attacker.spec.sneak_dice > 0 and sneak_range_ok and sneak_conc_ok:
        sneak_extra += float(sum(int(rng.integers(1, 7)) for _ in range(attacker.spec.sneak_dice)))

    use_paired_manyshot = bool(getattr(atk_spec, "is_manyshot", False)) and not manyshot_secondary
    eff_vs_mult = 1 if manyshot_secondary else max(1, int(vital_strike_mult))
    non_prec_dmg, prec_dmg = compute_hit_damage(
        base_roll,
        mults,
        precision_dmg=sneak_extra,
        bonus_dice_dmg=eff_bonus_dice,
        is_manyshot=use_paired_manyshot,
        vital_strike_mult=eff_vs_mult,
        weapon_dice_dmg=weapon_dice_roll,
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
        outflank_partner = None
        for ally in units:
            if (
                ally.alive
                and ally.team == attacker.team
                and ally.uid != attacker.uid
                and ally.aoo_left > 0
                and ally.conditions.can_take_aoo(
                    has_combat_reflexes=("combat_reflexes" in ally.spec.tags or any("combat reflexes" in f.lower() for f in ally.spec.feats)),
                    has_uncanny_dodge=("uncanny_dodge" in ally.spec.tags or any("uncanny" in f.lower() for f in ally.spec.feats)),
                )
                and can_melee_reach(ally, target, bmap)
            ):
                outflank_partner = ally
                break
        if outflank_partner is not None:
            # Outflank (APG p. 165): confirmed crit grants eligible flanking ally an immediate AoO!
            outflank_partner.aoo_left -= 1
            non_prec_dmg += base_roll * 0.65
            stats["outflank_aoos"] = stats.get("outflank_aoos", 0) + 1

    dealt = _apply_damage_and_emit(
        attacker, target, non_prec_dmg, atk_spec.dmg_type, atk_spec.materials,
        prec_dmg, round_num, boards, rng, stats, units=units, is_spell=atk_spec.is_spell,
        weapon_enhancement_bonus=int(getattr(atk_spec, "weapon_enhancement_bonus", 0)),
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
            if (not target.alive) or target.conditions.is_dead_from_negative_levels(target.effective_hit_dice()):
                target.hp = 0
                handle_owner_ko_dependents(target, units, None, stats)
    if dealt > 0 and atk_spec.has_grab and not shadow_disbelieved_atk and target.alive and target.grappled_turns == 0:
        g_out, c_dealt = resolve_umr_grab_and_constrict(attacker, target, rng, constrict_dmg=attacker.spec.constrict_dmg)
        if g_out.success:
            target.grappler_uid = attacker.uid
        if c_dealt > 0:
            stats["constrict_dmg_dealt"] = stats.get("constrict_dmg_dealt", 0) + c_dealt
    if dealt > 0 and atk_spec.has_trip and not shadow_disbelieved_atk and target.alive and not target.prone and target.z == 0:
        tgt_ctype_l = target.spec.ctype.strip().lower()
        is_trip_immune = (
            tgt_ctype_l == "ooze"
            or "trip" in target.conditions.immunities
            or "trip_immune" in target.spec.tags
            or "ooze" in target.spec.tags
            or (target.spec.fly_sq > 0 and target.spec.land_sq == 0)
            or ("winged" in target.spec.tags and target.spec.fly_sq > 0)
        )
        if not is_trip_immune:
            t_out = resolve_combat_maneuver(attacker, target, "trip", rng, bmap=bmap, units=units, free_rider=True)
            if t_out.success:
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
                has_intuitive = bool(_get_t4_attr(caster, "psychic_has_intuitive_spell", False))
                centered = bool(caster.__dict__.get("_psychic_centered_this_turn", False))
                if has_thought and not has_intuitive and not centered:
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
                reactor, reactor.spec.melee_single, provoker, units, bmap, boards, rng, round_num, stats,
                is_movement_aoo=is_movement,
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
    existing_units: Optional[List[UnitV2]] = None,
) -> List[UnitV2]:
    """Deterministic clean multi-square placement on left (team 0) or right (team 1) of map.

    Supports 1..12+ units (including 3-8 PC parties + companions) and optional persistent
    `existing_units` whose HP, spell slots, active buffs, conditions, wards, and consumables
    are preserved verbatim without overwriting `spec.hp`.
    """
    units: List[UnitV2] = []
    occ: set = set()
    if team == 0:
        x_cols = tuple(c for c in (1, 2, 0, 3, 4) if c < bmap.width)
    else:
        x_cols = tuple(c for c in (bmap.width - 2, bmap.width - 3, bmap.width - 1, bmap.width - 4, bmap.width - 5) if c >= 0)
    y_center = bmap.height // 2
    y_offsets: List[int] = [0, -2, 2, -4, 4, -1, 1, -3, 3]
    for step in range(5, bmap.height):
        for sgn in (-1, 1):
            cand = sgn * step
            if 0 <= y_center + cand < bmap.height:
                y_offsets.append(cand)

    src_items: List[Tuple[CreatureV2, Optional[UnitV2]]] = (
        [(eu.spec, eu) for eu in existing_units]
        if existing_units is not None
        else [(sp, None) for sp in specs]
    )

    def _make_placed(idx: int, sp: CreatureV2, old: Optional[UnitV2], ax: int, ay: int) -> UnitV2:
        if old is not None:
            u = old.copy()
            u.uid = start_uid + idx
            u.team = team
            u.x = ax
            u.y = ay
            u.z = 0
            u.aoo_left = effective_aoos_per_round(u.spec)
            u.fled = False
            u.charge_ac_pen = 0
            u.total_def = 0
            u.ready_interrupt = False
            u.pending_cast = None
            u.grappler_uid = -1
            u.grappled_turns = 0
            return u
        return UnitV2(
            uid=start_uid + idx, team=team, spec=sp,
            x=ax, y=ay, z=0, hp=sp.hp, aoo_left=effective_aoos_per_round(sp),
        )

    for idx, (sp, old) in enumerate(src_items):
        fp = sp.footprint
        placed = False
        for xc in x_cols:
            ax = min(max(0, xc - (fp - 1 if team == 1 else 0)), bmap.width - fp)
            for yo in y_offsets:
                ay = min(max(0, y_center + yo - fp // 2), bmap.height - fp)
                tiles = {(ax + dx, ay + dy) for dx in range(fp) for dy in range(fp)}
                if not bmap.footprint_blocked(ax, ay, fp) and not (tiles & occ):
                    occ |= tiles
                    units.append(_make_placed(idx, sp, old, ax, ay))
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
                        units.append(_make_placed(idx, sp, old, ax, ay))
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
    initial_team0_units: Optional[List[UnitV2]] = None,
    initial_team1_units: Optional[List[UnitV2]] = None,
) -> Dict[str, Any]:
    rng = np.random.default_rng(seed)
    bm = bmap.copy() if bmap is not None else BattleMap(12, 12)

    t0_units = _place_team(team0_specs, team=0, start_uid=0, bmap=bm, existing_units=initial_team0_units)
    t1_units = _place_team(team1_specs, team=1, start_uid=100, bmap=bm, existing_units=initial_team1_units)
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
        "maneuvers_attempted": 0,
        "maneuvers_landed": 0,
        "grapple_escapes": 0,
        "dispels_cast": 0,
        "dispels_landed": 0,
        "spring_attacks": 0,
        "consumables_used": 0,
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
    per_unit_stats: Dict[int, Dict[str, Any]] = {
        u.uid: {
            "uid": u.uid,
            "name": u.spec.name,
            "team": u.team,
            "damage_dealt": 0,
            "damage_taken": 0,
            "kills": 0,
            "healing_done": 0,
            "turns_acted": 0,
            "ko_count": 0,
            "maneuvers_landed": 0,
            "dispels_landed": 0,
            "spring_attacks": 0,
            "consumables_used": 0,
        }
        for u in units
    }
    stats["_per_unit"] = per_unit_stats
    receipts: List[Dict[str, Any]] = []
    turn_snapshots: List[Dict[str, Any]] = []

    for rnd in range(1, max_rounds + 1):
        stats["rounds"] = rnd
        bm.tick_modifiers()

        # Reset AoOs & tick buffs/conditions/cooldowns/regen/stealth at round start
        for u in units:
            if not u.alive:
                # Bestiary 1 p. 303: Unconscious (negative HP) regenerating creatures continue to regenerate unless dead
                if u.spec.regen_amount > 0 and not u.__dict__.get("is_dead", False) and not u.fled:
                    if u.regen_suppressed_turns > 0:
                        u.regen_suppressed_turns -= 1
                    else:
                        healed = min(u.spec.regen_amount, u.spec.hp - u.hp)
                        u.hp += healed
                        _broadcast_event(
                            CombatEvent(
                                round_num=rnd, kind="regen", actor_uid=u.uid,
                                target_uid=u.uid, dmg_dealt=healed, detail="regenerated",
                            ),
                            boards,
                        )
                        if u.alive:
                            threat_grid.update_unit(u)
                continue
            if rnd == 1:
                u.conditions.flat_footed = True
            else:
                u.conditions.tick()
            u.aoo_left = effective_aoos_per_round(u.spec)
            u.charge_ac_pen = 0
            u.total_def = 0
            u.ready_interrupt = False
            u._psychic_centered_this_turn = False
            if u.disarmed_turns > 0:
                u.disarmed_turns -= 1
            if u.grappled_turns > 0 and u.grappler_uid >= 0:
                gr = u_by_id.get(u.grappler_uid)
                if gr is None or not gr.alive or not can_melee_reach(gr, u, bm):
                    u.grappled_turns = 0
                    u.grappler_uid = -1
                    u.conditions.durations.pop("grappled", None)
                    u.conditions.durations.pop("pinned", None)
            for i in range(len(u.aoe_cds)):
                if u.aoe_cds[i] > 0:
                    u.aoe_cds[i] -= 1
            for ab in u.active_buffs:
                ab.turns_left -= 1
                if ab.duration_minutes_left > 0.0:
                    ab.duration_minutes_left = max(0.0, round(ab.duration_minutes_left - 0.1, 2))
            u.active_buffs = [ab for ab in u.active_buffs if ab.turns_left > 0 and (ab.mirror_images > 0 or "mirror image" not in ab.name.lower())]
            # Tick Summon duration & Polymorph duration cleanly
            if u.is_summon and u.summon_turns_left > 0:
                u.summon_turns_left -= 1
                if u.summon_turns_left <= 0 or _is_unit_in_amf(u, units):
                    u.hp = 0
                    threat_grid.update_unit(u)
                    continue
            if u.polymorphed_turns > 0:
                u.polymorphed_turns -= 1
                if u.polymorphed_turns <= 0 and u.original_spec is not None:
                    end_polymorph_on_unit(u)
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
            for _tu in units:
                _tu._in_own_turn = False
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
            if u.is_summon and _is_unit_in_amf(u, units):
                u.hp = 0
                threat_grid.update_unit(u)
                stats["amf_ability_blocks"] = stats.get("amf_ability_blocks", 0) + 1
                stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
                continue
            u._in_own_turn = True
            u.conditions.clear_flat_footed()
            u.__dict__.pop("hamstrung_aoo_stop_turn", None)
            if "entangled" not in u.conditions.active_set():
                u.__dict__.pop("hamstrung_blocks_5ft_step", None)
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
                        has_intuitive = bool(_get_t4_attr(u, "psychic_has_intuitive_spell", False))
                        if has_thought and not has_intuitive:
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
                handle_owner_ko_dependents(u, units, threat_grid, stats)
                threat_grid.update_unit(u)
                continue

            if u.debuff_turns > 0:
                u.debuff_turns -= 1
                continue
            is_psychic_paralyzed = (
                _is_purely_mental_psychic(u)
                and ("paralyzed" in u.conditions.active_set())
                and not ({"cowering", "dazed", "helpless", "stunned"} & u.conditions.active_set())
                and not u.__dict__.get("kineticist_unconscious", False)
            )
            if (not u.conditions.can_act()) and (not is_psychic_paralyzed):
                continue
            was_grappled_turn = (u.grappled_turns > 0) or ("grappled" in u.conditions.active_set())
            if u.uid in per_unit_stats:
                per_unit_stats[u.uid]["turns_acted"] += 1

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

            # Execute movement + Path-Level AoOs (validated against speed, conditions, and difficult terrain)
            active_conds = u.conditions.active_set()
            is_nauseated = "nauseated" in active_conds
            is_staggered = "staggered" in active_conds
            is_panicked = "panicked" in active_conds
            charge_blocked_conds = (
                bool({"grappled", "pinned", "entangled", "fatigued", "exhausted", "paralyzed", "panicked", "frightened", "nauseated"} & active_conds)
                or u.prone
                or is_staggered
                or u.grappled_turns > 0
                or is_psychic_paralyzed
            )

            prev_pos = (u.x, u.y)
            prev_z = u.z
            moved = ((act.dest != prev_pos) or (act.dest_z != prev_z)) and (act.kind != "spring_attack")
            moved_action = False
            eff_aoos = 0
            charge_diff_blocked = False
            if act.kind == "charge" and u.z == 0 and act.dest_z == 0:
                if bm.footprint_move_cost(u.x, u.y, u.spec.footprint) > 1:
                    charge_diff_blocked = True
            if moved:
                speed_mult = u.conditions.speed_multiplier()
                eitr_u = bool(_get_t4_attr(u, "use_elephant_in_the_room", False))
                hamstrung_stopped = eitr_u and bool(u.__dict__.get("hamstrung_aoo_stop_turn", False))
                if is_psychic_paralyzed or speed_mult <= 0.0 or u.grappled_turns > 0 or u.max_move_sq <= 0 or (act.kind == "charge" and charge_blocked_conds) or hamstrung_stopped:
                    moved = False
                else:
                    spd_raw = u.spec.fly_sq if (act.dest_z > 0 or u.spec.land_sq == 0) else u.spec.land_sq
                    cap = 12 if act.dest_z > 0 else 14
                    max_budget = min(spd_raw, cap) if speed_mult >= 1.0 else (max(1, int(min(spd_raw, cap) * speed_mult)) if spd_raw > 0 else 0)
                    if act.kind == "charge" and max_budget > 0:
                        max_budget = max_budget * 2
                    valid_dmap = (
                        dijkstra_move_map(u, units, bm, threat_grid=threat_grid, max_cost=max_budget, dest_z=act.dest_z)
                        if max_budget > 0
                        else {}
                    )
                    if act.dest not in valid_dmap:
                        moved = False
                    else:
                        actual_cost, actual_aoos = valid_dmap[act.dest]
                        dest_has_diff = (act.dest_z == 0) and (bm.footprint_move_cost(act.dest[0], act.dest[1], u.spec.footprint) > 1)
                        if act.kind == "charge" and dest_has_diff:
                            charge_diff_blocked = True
                            moved = False
                        else:
                            hamstrung_no_step = (
                                eitr_u
                                and bool(u.__dict__.get("hamstrung_blocks_5ft_step", False))
                                and ("entangled" in active_conds)
                            )
                            is_5ft_step = (
                                max(abs(act.dest[0] - prev_pos[0]), abs(act.dest[1] - prev_pos[1])) == 1
                                and act.dest_z == prev_z
                                and actual_cost == 1
                                and act.move_cost <= 1
                                and act.kind != "charge"
                                and not hamstrung_no_step
                            )
                            eff_aoos = 0 if (is_5ft_step and act.path_aoos == 0) else max(act.path_aoos, actual_aoos)
                            moved_action = False if is_5ft_step else (
                                actual_cost > 1
                                or max(abs(act.dest[0] - prev_pos[0]), abs(act.dest[1] - prev_pos[1])) > 1
                                or act.dest_z != prev_z
                            )
            if moved:
                if eff_aoos > 0:
                    _trigger_aoos(
                        u, prev_pos, prev_z, units, bm, threat_grid, controllers,
                        boards, rng, rnd, stats, max_aoos=eff_aoos
                    )
                if not u.alive:
                    continue
                u.x, u.y, u.z = act.dest[0], act.dest[1], act.dest_z
                if u.is_summon and _is_unit_in_amf(u, units):
                    u.hp = 0
                    threat_grid.update_unit(u)
                    stats["amf_ability_blocks"] = stats.get("amf_ability_blocks", 0) + 1
                    stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
                    continue
                if moved_action and act.kind != "charge":
                    u.action_budget.spend_move()
                if u.z > 0:
                    _broadcast_event(CombatEvent(round_num=rnd, kind="fly", actor_uid=u.uid), boards)
                threat_grid.update_unit(u)

            # Execute Action Payload (strictly enforcing nauseated, panicked, paralyzed, staggered, prone, and action budget)
            standard_blocked = (
                is_nauseated
                or is_panicked
                or (not u.conditions.can_act() and not is_psychic_paralyzed)
                or (is_staggered and moved_action)
                or (not u.action_budget.can_spend_standard())
            )
            physical_blocked = standard_blocked or is_psychic_paralyzed

            if act.kind == "stand_up" and not is_psychic_paralyzed and u.conditions.can_act():
                if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                    _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                if u.alive and u.action_budget.spend_move():
                    u.prone = False
                    if (not is_nauseated) and (not is_panicked) and (not is_staggered) and u.action_budget.can_spend_standard() and act.target_uid >= 0 and u.spec.melee_single is not None:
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
                                for _dep in units:
                                    if not _dep.alive:
                                        threat_grid.update_unit(_dep)

            elif act.kind == "ready_interrupt" and not physical_blocked:
                u.action_budget.spend_standard()
                u.ready_interrupt = True

            elif act.kind == "spring_attack" and not physical_blocked and not was_grappled_turn:
                # Exact PF1e Spring Attack (CRB p. 134) & Spring-Heeled Reaping (up to 2 targets along path).
                # Zero AoOs from struck targets; 1PP blocks Vital Strike, EitR 2021 permits Vital Strike!
                spd_raw = u.spec.land_sq if u.spec.land_sq > 0 else u.spec.fly_sq
                speed_mult = u.conditions.speed_multiplier()
                max_spd = min(spd_raw, 14) if speed_mult >= 1.0 else max(1, int(min(spd_raw, 14) * speed_mult))
                strike_pos = act.aoe_center if act.aoe_center != (-1, -1) else prev_pos
                end_pos = act.dest
                d_in = max(abs(strike_pos[0] - prev_pos[0]), abs(strike_pos[1] - prev_pos[1]))
                d_out = max(abs(end_pos[0] - strike_pos[0]), abs(end_pos[1] - strike_pos[1]))
                if (
                    u.action_budget.can_spend_full_round()
                    and not is_staggered
                    and (d_in + d_out) <= max_spd
                    and not bm.footprint_blocked(strike_pos[0], strike_pos[1], u.spec.footprint)
                    and not bm.footprint_blocked(end_pos[0], end_pos[1], u.spec.footprint)
                ):
                    u.action_budget.spend_full_round()
                    if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                        u.hidden = False
                        _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                    u.x, u.y = strike_pos[0], strike_pos[1]
                    threat_grid.update_unit(u)
                    targets_to_hit: List[UnitV2] = []
                    t1 = u_by_id.get(act.target_uid)
                    if t1 and t1.alive and can_melee_reach(u, t1, bm):
                        targets_to_hit.append(t1)
                    if act.ability_idx > 0:
                        t2 = u_by_id.get(act.ability_idx - 1)
                        if t2 and t2.alive and t2.uid != act.target_uid and can_melee_reach(u, t2, bm):
                            targets_to_hit.append(t2)
                    if targets_to_hit and u.spec.melee_single is not None:
                        stats["spring_attacks"] += 1
                        if u.uid in per_unit_stats:
                            per_unit_stats[u.uid]["spring_attacks"] += 1
                        vs_mult = _resolve_eitr_vital_strike_mult(u, "spring_attack") or 1
                        for t_hit in targets_to_hit:
                            flk = is_flanking_v2(u, t_hit, units, bm)
                            stats["total_melee_attacks"] += 1
                            if flk:
                                stats["flank_attacks"] += 1
                            _resolve_single_attack(
                                u, u.spec.melee_single, t_hit, units, bm, boards, rng, rnd, stats,
                                flanking=flk, vital_strike_mult=vs_mult,
                            )
                            if not t_hit.alive:
                                threat_grid.update_unit(t_hit)
                                for _dep in units:
                                    if not _dep.alive:
                                        threat_grid.update_unit(_dep)
                    # Complete retreat half of Spring Attack (non-struck enemies may provoke if path_aoos > 0)
                    if u.alive and end_pos != (u.x, u.y):
                        occ_end = any(
                            o.alive and o.uid != u.uid and o.z == u.z
                            and (set(o.footprint_tiles()) & set(u.footprint_tiles(end_pos[0], end_pos[1])))
                            for o in units
                        )
                        if not occ_end:
                            if act.path_aoos > 0:
                                _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=act.path_aoos)
                            if u.alive:
                                u.x, u.y = end_pos[0], end_pos[1]
                                threat_grid.update_unit(u)

            elif act.kind == "maneuver" and not physical_blocked:
                m_idx = int(act.ability_idx)
                if 0 <= m_idx < len(MANEUVER_ACTION_ORDER):
                    m_name = MANEUVER_ACTION_ORDER[m_idx]
                    eitr_u = bool(_get_t4_attr(u, "use_elephant_in_the_room", False))
                    u.action_budget.spend_standard()
                    stats["maneuvers_attempted"] += 1
                    if m_name == "escape_grapple":
                        gr_tgt = u_by_id.get(u.grappler_uid)
                        if gr_tgt is None or not gr_tgt.alive:
                            enemies_adj = [e for e in units if e.alive and e.team != u.team and can_melee_reach(e, u, bm)]
                            gr_tgt = enemies_adj[0] if enemies_adj else None
                        if gr_tgt is None:
                            u.grappled_turns = 0
                            u.grappler_uid = -1
                            u.conditions.durations.pop("grappled", None)
                            u.conditions.durations.pop("pinned", None)
                            stats["grapple_escapes"] += 1
                        else:
                            m_out = resolve_combat_maneuver(u, gr_tgt, "escape_grapple", rng, bmap=bm, units=units, use_elephant_in_the_room=eitr_u)
                            if m_out.success:
                                u.grappler_uid = -1
                                stats["maneuvers_landed"] += 1
                                stats["grapple_escapes"] += 1
                                if u.uid in per_unit_stats:
                                    per_unit_stats[u.uid]["maneuvers_landed"] += 1
                    else:
                        tgt = u_by_id.get(act.target_uid)
                        if tgt and tgt.alive and can_melee_reach(u, tgt, bm):
                            aoo_pen = 0
                            if not attacker_has_improved_maneuver(u, m_name, free_rider=False, use_elephant_in_the_room=eitr_u):
                                if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                                    aoo_pen = _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                            if u.alive:
                                primary_wpn = u.spec.melee_single or (u.spec.melee_full[0] if u.spec.melee_full else None)
                                wpn_bonus = 0
                                wpn_traits: Optional[List[str]] = None
                                if primary_wpn is not None and primary_wpn.attack_kind == "manufactured":
                                    if int(getattr(primary_wpn, "weapon_enhancement_bonus", 0)) > 0:
                                        wpn_bonus = int(primary_wpn.weapon_enhancement_bonus)
                                    else:
                                        m_enh_w = re.match(r"^\s*\+(\d+)\b", primary_wpn.name or "")
                                        if m_enh_w:
                                            wpn_bonus = min(5, int(m_enh_w.group(1)))
                                    raw_mt = list(getattr(primary_wpn, "maneuver_traits", ()) or ())
                                    for tg_w in getattr(u.spec, "tags", ()):
                                        tg_l = str(tg_w).strip().lower()
                                        if tg_l.startswith("weapon_maneuver_"):
                                            raw_mt.append(tg_l.split("weapon_maneuver_", 1)[1])
                                    if raw_mt:
                                        wpn_traits = raw_mt
                                m_out = resolve_combat_maneuver(
                                    u, tgt, m_name, rng, bmap=bm, units=units,
                                    cmb_bonus=u.buff_atk_bonus() - aoo_pen - wpn_bonus,
                                    weapon_specific_bonus=wpn_bonus,
                                    weapon_maneuver_traits=wpn_traits,
                                    use_elephant_in_the_room=eitr_u,
                                )
                                if m_out.success:
                                    stats["maneuvers_landed"] += 1
                                    if u.uid in per_unit_stats:
                                        per_unit_stats[u.uid]["maneuvers_landed"] += 1
                                    if m_name == "trip":
                                        stats["trips_landed"] += 1
                                    elif m_name == "grapple":
                                        tgt.grappler_uid = u.uid
                                        if u.spec.constrict_dmg > 0.0 and tgt.alive:
                                            c_dmg = _apply_damage_and_emit(
                                                u, tgt, u.spec.constrict_dmg, "bludgeoning", frozenset(), 0.0,
                                                rnd, boards, rng, stats, units=units, threat_grid=threat_grid,
                                            )
                                            stats["constrict_dmg_dealt"] = stats.get("constrict_dmg_dealt", 0) + c_dmg
                                    elif m_name == "disarm":
                                        tgt.disarmed_turns = max(tgt.disarmed_turns, 2)
                                    elif m_name == "bull_rush":
                                        threat_grid.update_unit(tgt)
                                    if not tgt.alive:
                                        threat_grid.update_unit(tgt)

            elif act.kind == "consumable" and not is_nauseated and not is_panicked and not is_psychic_paralyzed:
                c_idx = int(act.ability_idx)
                if 0 <= c_idx < len(u.combat_consumables):
                    c_item = u.combat_consumables[c_idx]
                    if int(c_item.get("qty", 0)) > 0:
                        is_actual_potion = bool(c_item.get("is_potion", True)) and not bool(c_item.get("is_extract", False))
                        is_in_hand = bool(c_item.get("in_hand", True))
                        has_accel = any("accelerated drinker" in str(t).lower() for t in (list(u.spec.tags) + list(u.spec.feats)))
                        spent_ok = False
                        if is_actual_potion and is_in_hand and has_accel and u.action_budget.can_spend_move():
                            spent_ok = u.action_budget.spend_move()
                        elif u.action_budget.can_spend_standard():
                            spent_ok = u.action_budget.spend_standard()
                        if spent_ok:
                            if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                                _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                            if u.alive:
                                c_item["qty"] = int(c_item["qty"]) - 1
                                stats["consumables_used"] += 1
                                if u.uid in per_unit_stats:
                                    per_unit_stats[u.uid]["consumables_used"] += 1
                                c_kind = str(c_item.get("kind", "heal")).lower()
                                if c_kind == "heal":
                                    h_avg = float(c_item.get("heal_avg", 10.0))
                                    amt = max(1, int(round(h_avg * float(rng.uniform(0.82, 1.18)))))
                                    before_h = u.hp
                                    u.hp = min(u.spec.hp, u.hp + amt)
                                    _sync_kineticist_consciousness_on_heal(u)
                                    if u.uid in per_unit_stats:
                                        per_unit_stats[u.uid]["healing_done"] += (u.hp - before_h)
                                elif c_kind == "buff":
                                    b_name = str(c_item.get("name", "Potion Buff"))
                                    cl_p = int(c_item.get("cl", 5))
                                    dur_r = int(c_item.get("duration", 10))
                                    dur_m = float(c_item.get("duration_minutes", 0.0)) or infer_buff_duration_minutes(b_name, cl_p, dur_r)
                                    u.active_buffs.append(
                                        ActiveBuff(
                                            name=b_name,
                                            ac_bonus=int(c_item.get("ac_bonus", 0)),
                                            touch_ac_bonus=int(c_item.get("touch_ac_bonus", 0)),
                                            atk_bonus=int(c_item.get("atk_bonus", 0)),
                                            extra_attack=bool(c_item.get("extra_attack", False)),
                                            concealment=float(c_item.get("concealment", 0.0)),
                                            turns_left=dur_r,
                                            bonus_type=str(c_item.get("bonus_type", "")),
                                            duration_minutes_left=dur_m,
                                            caster_level=cl_p,
                                        )
                                    )
                                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_buff", actor_uid=u.uid, target_uid=u.uid, detail=b_name), boards)
                                elif c_kind == "restore":
                                    u.conditions.durations.pop("fatigued", None)
                                    u.conditions.durations.pop("exhausted", None)
                                    if u.conditions.negative_levels > 0:
                                        u.conditions.negative_levels = max(0, u.conditions.negative_levels - 1)

            elif act.kind in ("full_melee", "move_melee", "charge") and not physical_blocked:
                if act.kind == "charge" and (charge_blocked_conds or charge_diff_blocked):
                    pass
                else:
                    if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                        u.hidden = False
                        _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                    tgt = u_by_id.get(act.target_uid)
                    if tgt and tgt.alive and can_melee_reach(u, tgt, bm):
                        if u.is_summon and _is_unit_in_amf(u, units):
                            u.hp = 0
                            threat_grid.update_unit(u)
                            stats["amf_ability_blocks"] = stats.get("amf_ability_blocks", 0) + 1
                            stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
                        else:
                            flk = is_flanking_v2(u, tgt, units, bm)
                            if act.kind == "charge":
                                u.charge_ac_pen = 2
                            # Tier 0 Override: Charge single attack vs Pounce full attack; Tier 1.3 Routine Normalization + Haste check!
                            charge_mode_res = DEFAULT_OVERRIDE_ENGINE.resolve(
                                "charge_attack_mode", {"has_pounce": u.spec.has_pounce}
                            )
                            full_atk_move_ok = (act.kind == "full_melee" and not moved_action) or (
                                act.kind == "charge" and charge_mode_res.value == "full_attack"
                            )
                            is_full_atk = (
                                u.conditions.can_full_attack()
                                and u.action_budget.can_spend_full_round()
                                and full_atk_move_ok
                            )
                            if act.kind == "charge":
                                if u.action_budget.can_spend_full_round():
                                    u.action_budget.spend_full_round()
                                else:
                                    u.action_budget.spend_standard()
                            elif is_full_atk:
                                u.action_budget.spend_full_round()
                            else:
                                u.action_budget.spend_standard()
                            raw_routine = u.spec.melee_full if is_full_atk else ((u.spec.melee_single,) if u.spec.melee_single else ())
                            routine = normalize_attack_routine(u, raw_routine, is_full_attack=is_full_atk)
                            vs_mult = 1 if is_full_atk else (_resolve_eitr_vital_strike_mult(u, act.kind) or 1)
                            for a in routine:
                                if not tgt.alive:
                                    break
                                stats["total_melee_attacks"] += 1
                                if flk:
                                    stats["flank_attacks"] += 1
                                _resolve_single_attack(
                                    u, a, tgt, units, bm, boards, rng, rnd, stats,
                                    flanking=flk, charge=(act.kind == "charge"),
                                    vital_strike_mult=vs_mult,
                                )
                            if not tgt.alive:
                                threat_grid.update_unit(tgt)
                                for _dep in units:
                                    if not _dep.alive:
                                        threat_grid.update_unit(_dep)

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
                        elif _get_t4_attr(u, "firearm_spec", None) is not None and not is_psychic_paralyzed:
                            if not u.prone:
                                fspec_u = _get_t4_attr(u, "firearm_spec", None)
                                cap_u = max(1, int(getattr(fspec_u, "capacity", 1)))
                                reload_act = _effective_firearm_reload_action(fspec_u, u)
                                has_free_hand = _firearm_has_free_hand(u)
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
                                        haste_extra_f = (replace(u.spec.ranged_full[0], is_manyshot=False),) if u.has_haste() else ()
                                        routine = u.spec.ranged_full + haste_extra_f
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
                                (not is_psychic_paralyzed)
                                and u.conditions.can_full_attack()
                                and (not moved)
                                and (not moved_action)
                                and u.action_budget.can_spend_full_round()
                                and len(u.spec.ranged_full) > 1
                                and not u.spec.ranged_full[0].is_spell
                            ):
                                u.action_budget.spend_full_round()
                                haste_extra_r = (replace(u.spec.ranged_full[0], is_manyshot=False),) if u.has_haste() else ()
                                routine = u.spec.ranged_full + haste_extra_r
                            else:
                                u.action_budget.spend_standard()
                                routine = (u.spec.ranged_full[0] if u.spec.ranged_full else u.spec.ranged_single,)
                            has_multi_manyshot = sum(1 for x in routine if x is not None and getattr(x, "is_manyshot", False)) >= 2
                            manyshot_used = False
                            for a in routine:
                                if not tgt.alive or a is None:
                                    break
                                if is_psychic_paralyzed and not a.is_spell:
                                    continue
                                if u.prone and (not a.is_spell) and ("crossbow" not in a.name.lower()):
                                    continue
                                if (not a.is_spell) and ("bomb" in a.name.lower()):
                                    if u.bomb_charges_left == 0:
                                        break
                                    if u.bomb_charges_left > 0:
                                        u.bomb_charges_left -= 1
                                if a.is_spell:
                                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                                        u, 1, rng, rnd, boards, stats,
                                        cast_defensively=False, moved_this_turn=moved_action, spell_name=a.name,
                                        units=units,
                                    )
                                    if not can_cast:
                                        break
                                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=a.name), boards)
                                ms_sec = bool(getattr(a, "is_manyshot", False)) and has_multi_manyshot and manyshot_used
                                _resolve_single_attack(u, a, tgt, units, bm, boards, rng, rnd, stats, cover=cov, manyshot_secondary=ms_sec)
                                if getattr(a, "is_manyshot", False):
                                    manyshot_used = True
                        if not tgt.alive:
                            threat_grid.update_unit(tgt)
                            for _dep in units:
                                if not _dep.alive:
                                    threat_grid.update_unit(_dep)

            elif act.kind == "aoe" and not standard_blocked:
                u.action_budget.spend_standard()
                aspec = u.spec.aoes[act.ability_idx]
                ab_kind = _effective_spec_ability_kind(aspec)
                is_spell_or_sla = (ab_kind in SPELL_ABILITY_KINDS) or (ab_kind == "sp")
                if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                if aspec.uses > 0:
                    u.aoe_uses[act.ability_idx] -= 1
                if aspec.cooldown > 0:
                    u.aoe_cds[act.ability_idx] = aspec.cooldown
                fizzled = False
                if (ab_kind in AMF_SUPPRESSED_ABILITY_KINDS) and not resolve_ability_amf_check(ab_kind, u, None, stats=stats, boards=boards, round_num=rnd):
                    fizzled = True
                elif aspec.is_spell:
                    threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                        u, aspec.spell_level, rng, rnd, boards, stats,
                        cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=aspec.name,
                        units=units,
                    )
                    if not can_cast:
                        fizzled = True
                    else:
                        _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=aspec.name), boards)
                        # CRB p. 206: Passing Cast Defensively prevents AoOs; do NOT also trigger AoOs on success!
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
                            if (ab_kind in ("su", "sp")) and (not aspec.is_spell) and not resolve_ability_amf_check(ab_kind, u, tgt, stats=stats, boards=boards, round_num=rnd):
                                continue
                            eff_sr = aspec.subject_to_sr or (shadow_spec is not None)
                            if not _check_spell_defenses(u, tgt, is_spell_or_sla, eff_sr, rnd, boards, rng, stats, ability_kind=ab_kind):
                                continue
                            if _is_fort_non_object_immune(tgt, aspec.save_type, getattr(aspec, "affects_objects", False)):
                                _broadcast_event(
                                    CombatEvent(
                                        round_num=rnd, kind="immune_resist", actor_uid=u.uid,
                                        target_uid=tgt.uid, detail="fort_immune",
                                    ),
                                    boards,
                                )
                                continue
                            if aspec.is_spell and _is_underwater(u, tgt, bm) and (aspec.dmg_type == "fire" or "fire" in aspec.name.lower()):
                                cl = max(1, int(round(u.spec.cr)))
                                if int(rng.integers(1, 21)) + cl < 20 + max(1, aspec.spell_level):
                                    continue
                            reality_mult = 1.0
                            if shadow_spec is not None:
                                sh_res = resolve_live_shadow_cast(
                                    u, tgt, shadow_spec, base_value=1.0, rng=rng, round_num=rnd, boards=boards, stats=stats
                                )
                                reality_mult = sh_res["reality_multiplier"]
                            tgt_pens_aoe = tgt.conditions.combat_penalties()
                            sv_mod = (
                                (tgt.spec.ref + tgt_pens_aoe["ref"]) if aspec.save_type == "ref"
                                else ((tgt.spec.fort + tgt_pens_aoe["fort"]) if aspec.save_type == "fort" else (tgt.spec.will + tgt_pens_aoe["will"]))
                            )
                            d20 = int(rng.integers(1, 21))
                            passed = (d20 == 20) or ((d20 != 1) and (d20 + sv_mod >= aspec.dc))
                            if not passed and d20 != 1 and _get_t4_attr(tgt, "mythic_profile", None) is not None:
                                converted, _, _ = try_mythic_reactive_surge(
                                    tgt, d20, d20 + sv_mod, aspec.dc, rng, rnd, boards, stats,
                                    context_label="save", active_actor_uid=u.uid,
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
                            if aspec.save_type == "ref":
                                dmg *= apply_reflex_evasion_multiplier(tgt, passed, half_on_save=aspec.half_on_save)
                            elif passed:
                                dmg = dmg * 0.5 if aspec.half_on_save else 0.0
                            if dmg > 0.0:
                                _apply_damage_and_emit(
                                    u, tgt, dmg, aspec.dmg_type, frozenset(), 0.0, rnd, boards, rng, stats,
                                    is_aoe=True, units=units, threat_grid=threat_grid, is_spell=is_spell_or_sla,
                                )
                                if not tgt.alive:
                                    threat_grid.update_unit(tgt)
                                    for _dep in units:
                                        if not _dep.alive:
                                            threat_grid.update_unit(_dep)
                    if e_hits >= 2:
                        stats["aoe_multi_hits"] += 1

            elif act.kind == "control" and not standard_blocked:
                u.action_budget.spend_standard()
                cspec = u.spec.controls[act.ability_idx]
                ab_kind = _effective_spec_ability_kind(cspec)
                is_spell_or_sla = (ab_kind in SPELL_ABILITY_KINDS) or (ab_kind == "sp")
                u.ctrl_uses[act.ability_idx] -= 1
                tgt = u_by_id.get(act.target_uid)
                fizzled = False
                if (ab_kind in AMF_SUPPRESSED_ABILITY_KINDS) and not resolve_ability_amf_check(ab_kind, u, None, stats=stats, boards=boards, round_num=rnd):
                    fizzled = True
                elif cspec.is_spell:
                    threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                        u, cspec.spell_level, rng, rnd, boards, stats,
                        cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=cspec.name,
                        units=units,
                    )
                    if not can_cast:
                        fizzled = True
                    else:
                        _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=cspec.name), boards)
                        fizzled = _check_spell_interrupt(u, cspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled and tgt and tgt.alive:
                    if cspec.effect == "dispel":
                        resolve_targeted_dispel(
                            u,
                            tgt,
                            rng,
                            is_greater=("greater" in cspec.name.lower()),
                            round_num=rnd,
                            boards=boards,
                            stats=stats,
                            per_unit_stats=per_unit_stats,
                        )
                    else:
                        shadow_spec = _should_apply_shadow_magic(u, cspec.name) if cspec.is_spell else None
                        eff_mind_imm = _is_mind_affecting_immune(tgt)
                        eff_sr = cspec.subject_to_sr or (shadow_spec is not None)
                        if cspec.is_mind_affecting and eff_mind_imm:
                            _broadcast_event(
                                CombatEvent(round_num=rnd, kind="immune_resist", actor_uid=u.uid, target_uid=tgt.uid, detail="mind_immune"),
                                boards,
                            )
                        elif _is_fort_non_object_immune(tgt, cspec.save_type, getattr(cspec, "affects_objects", False)):
                            _broadcast_event(
                                CombatEvent(round_num=rnd, kind="immune_resist", actor_uid=u.uid, target_uid=tgt.uid, detail="fort_immune"),
                                boards,
                            )
                        elif (ab_kind in ("su", "sp")) and (not cspec.is_spell) and not resolve_ability_amf_check(ab_kind, u, tgt, stats=stats, boards=boards, round_num=rnd):
                            pass
                        elif _check_spell_defenses(u, tgt, is_spell_or_sla, eff_sr, rnd, boards, rng, stats, ability_kind=ab_kind):
                            shadow_blocks = False
                            if shadow_spec is not None:
                                sh_res = resolve_live_shadow_cast(
                                    u, tgt, shadow_spec, base_value=1.0, rng=rng, round_num=rnd, boards=boards, stats=stats
                                )
                                if sh_res["disbelieved"]:
                                    sk = str(getattr(shadow_spec, "spell_key", "") or getattr(shadow_spec, "school", "")).lower().strip()
                                    if "conjuration" in sk or sk == "shades":
                                        eff_real = float(sh_res["reality_multiplier"])
                                        if eff_real <= 0.0 or float(rng.random()) >= eff_real:
                                            shadow_blocks = True
                                    else:
                                        # CRB pp. 340-341: Disbelieved nondamaging Shadow Evocation / illusion has 0% effect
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
                                        tgt, d20, d20 + sv_mod, cspec.dc, rng, rnd, boards, stats,
                                        context_label="save", active_actor_uid=u.uid,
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
                                        immune_mind=eff_mind_imm,
                                        active_wards=tgt.active_wards,
                                        in_antimagic_field=tgt.in_antimagic_field,
                                        is_magical=is_spell_or_sla,
                                        is_compulsion=_is_mental_control_spec(cspec),
                                    )
                                    if applied_c not in ("immune", "immune_fom", "suppressed_pfe", "suppressed_antimagic"):
                                        if not (applied_c == "shaken" and _get_t4_attr(tgt, "is_psychic_caster", False)):
                                            tgt.debuff_turns = max(tgt.debuff_turns, cspec.duration)

            elif act.kind == "heal" and not standard_blocked:
                u.action_budget.spend_standard()
                hspec = u.spec.heals[act.ability_idx]
                u.heal_uses[act.ability_idx] -= 1
                heal_kind = "su" if "channel" in hspec.name.lower() else "spell"
                is_pos_heal = _is_positive_energy_heal(hspec)
                heal_fizzled = False
                if not resolve_ability_amf_check(heal_kind, u, None, stats=stats, boards=boards, round_num=rnd):
                    heal_fizzled = True
                elif heal_kind == "spell":
                    threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                    heal_sl = max(1, min(9, int(round(u.spec.cr)) // 2))
                    can_cast, _, _ = resolve_live_spell_cast_precheck(
                        u, heal_sl, rng, rnd, boards, stats,
                        cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=hspec.name,
                        units=units,
                    )
                    if not can_cast:
                        heal_fizzled = True
                if not heal_fizzled:
                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=hspec.name), boards)
                    if hspec.is_aoe_allies:
                        healed_any = False
                        for a in units:
                            if a.alive and a.team == u.team and unit_dist_3d(u, a) <= hspec.radius_sq:
                                a_ctype = a.spec.ctype.strip().lower()
                                if a_ctype == "construct":
                                    continue  # Bestiary 1 p. 307: Constructs cannot be healed by normal healing spells
                                if is_pos_heal and a_ctype == "undead":
                                    continue  # Positive-energy healing never heals undead allies
                                if resolve_ability_amf_check(heal_kind, u, a, stats=stats, boards=boards, round_num=rnd):
                                    before_hp_a = a.hp
                                    a.hp = min(a.spec.hp, a.hp + int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15)))))
                                    if u.uid in per_unit_stats:
                                        per_unit_stats[u.uid]["healing_done"] += (a.hp - before_hp_a)
                                    _sync_kineticist_consciousness_on_heal(a)
                                    healed_any = True
                        if healed_any:
                            stats["heals_cast"] += 1
                    else:
                        ally_t = u_by_id.get(act.target_uid)
                        if ally_t and ally_t.alive:
                            t_ctype = ally_t.spec.ctype.strip().lower()
                            if t_ctype == "construct":
                                pass  # Bestiary 1 p. 307: Constructs cannot be healed by normal healing spells
                            elif resolve_ability_amf_check(heal_kind, u, ally_t, stats=stats, boards=boards, round_num=rnd):
                                if is_pos_heal and t_ctype == "undead":
                                    # CRB p. 263: Cure vs undead requires melee touch attack (for spells), SR check,
                                    # and Will half save with nat 1/20 & save penalties.
                                    can_hit_undead = True
                                    if heal_kind == "spell":
                                        touch_atk_mod = (
                                            u.spec.melee_single.atk if u.spec.melee_single is not None
                                            else max(1, int(round(u.spec.cr * 0.75)))
                                        ) + u.conditions.combat_penalties()["attack"]
                                        d20_touch = int(rng.integers(1, 21))
                                        tgt_tac = ally_t.spec.touch_ac + ally_t.buff_touch_bonus() + ally_t.conditions.combat_penalties()["ac"]
                                        touch_hit = (d20_touch == 20) or ((d20_touch != 1) and (d20_touch + touch_atk_mod >= tgt_tac))
                                        if not touch_hit:
                                            can_hit_undead = False
                                        elif not _check_spell_defenses(u, ally_t, True, True, rnd, boards, rng, stats, ability_kind="spell_divine"):
                                            can_hit_undead = False
                                    if can_hit_undead:
                                        dc_pos = 10 + max(1, int(round(u.spec.cr)) // 2) + max(0, ((u.spec.wis_val or 10) - 10) // 2)
                                        pos_dmg = float(max(1, int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15))))))
                                        d20_will = int(rng.integers(1, 21))
                                        will_mod = ally_t.spec.will + ally_t.conditions.combat_penalties()["will"]
                                        will_passed = (d20_will == 20) or ((d20_will != 1) and (d20_will + will_mod >= dc_pos))
                                        if will_passed:
                                            pos_dmg = float(math.floor(pos_dmg * 0.5))
                                        if pos_dmg > 0.0:
                                            _apply_damage_and_emit(
                                                u, ally_t, pos_dmg, "positive", frozenset(), 0.0, rnd, boards, rng, stats,
                                                units=units, threat_grid=threat_grid, is_spell=(heal_kind == "spell"),
                                                is_channel=(heal_kind == "su" and "channel" in hspec.name.lower()),
                                            )
                                        if not ally_t.alive:
                                            threat_grid.update_unit(ally_t)
                                else:
                                    stats["heals_cast"] += 1
                                    before_hp_t = ally_t.hp
                                    ally_t.hp = min(ally_t.spec.hp, ally_t.hp + int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15)))))
                                    if u.uid in per_unit_stats:
                                        per_unit_stats[u.uid]["healing_done"] += (ally_t.hp - before_hp_t)
                                    _sync_kineticist_consciousness_on_heal(ally_t)

            elif act.kind == "buff" and not standard_blocked:
                u.action_budget.spend_standard()
                bspec = u.spec.buffs[act.ability_idx]
                u.buff_uses[act.ability_idx] -= 1
                threatened_now = threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True)
                can_cast, _, _ = resolve_live_spell_cast_precheck(
                    u, bspec.spell_level, rng, rnd, boards, stats,
                    cast_defensively=threatened_now, moved_this_turn=moved_action, spell_name=bspec.name,
                    units=units,
                )
                fizzled = (not can_cast) or _check_spell_interrupt(u, bspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    stats["buffs_cast"] += 1
                    if bspec.target_scope == "allies" and not is_personal_range_buff(bspec):
                        targets = [a for a in units if a.alive and a.team == u.team]
                    else:
                        # Tier 2.1 Share Spells (CRB p. 50): extend Personal/self buffs ONLY to self & eligible dependents!
                        targets = [u] + [
                            a for a in units
                            if a.alive and a.team == u.team and a.uid != u.uid and can_share_self_spell(u, a, bm)
                        ]
                    for a in targets:
                        caster_cl_b = max(1, int(round(u.spec.cr)))
                        dur_m_b = (
                            float(bspec.duration_minutes)
                            if getattr(bspec, "duration_minutes", 0.0) > 0.0
                            else infer_buff_duration_minutes(bspec.name, caster_cl_b, bspec.duration)
                        )
                        a.active_buffs.append(
                            ActiveBuff(
                                name=bspec.name, ac_bonus=bspec.ac_bonus, touch_ac_bonus=bspec.touch_ac_bonus,
                                atk_bonus=bspec.atk_bonus, extra_attack=bspec.extra_attack,
                                concealment=bspec.concealment, mirror_images=bspec.mirror_images,
                                turns_left=bspec.duration, bonus_type=getattr(bspec, "bonus_type", ""),
                                duration_minutes_left=dur_m_b, caster_level=caster_cl_b,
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
                        units=units,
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
                    units=units,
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
                    units=units,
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

            elif act.kind == "defend" and not physical_blocked:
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

            # Decay grapple timer at end of grappled turn if still grappled
            if was_grappled_turn and u.grappled_turns > 0:
                u.grappled_turns = max(0, u.grappled_turns - 1)
                if u.grappled_turns == 0:
                    u.grappler_uid = -1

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

        for _tu in units:
            _tu._in_own_turn = False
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
    stats.pop("_per_unit", None)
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
        "team0_final_units": [u.copy() for u in t0_core],
        "team1_final_units": [u.copy() for u in t1_core],
        "per_unit_stats": per_unit_stats,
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
