"""Universal PF1e Inherited-Rules Engine (`X inherits from Y, EXCEPT Z`).

Models PF1e's six core partial-inheritance subsystems using Tier 0
Specific-Overrides-General precedence (`engine/overrides.py`: `SpecificityTier`,
`RuleOverrideEngine`):

1. Alchemist Extracts vs. Spells vs. Potions (`resolve_extract_rule`)
2. Rays & Weapon-Like Spells vs. Ranged Weapons (`resolve_ray_volley_precision`)
3. Monk vs. Non-Monk Unarmed Strike (`resolve_unarmed_strike_rule`)
4. Combat Maneuvers vs. Attack Rolls (`resolve_maneuver_weapon_bonus`)
5. Scroll (Spell Completion) vs. Wand vs. Staff (Spell Trigger) (`resolve_magic_item_activation`)
6. Polymorph Subschool vs. Target Creature (`resolve_polymorph_inheritance`)

Note: `original_book_verified: false` (modeled from PRD/AoN-aligned PF1e rules).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from engine.overrides import (
    OverrideResolution,
    RuleOverrideEngine,
    ScopedRule,
    SpecificityTier,
    build_pf1e_default_override_engine,
)

ORIGINAL_BOOK_VERIFIED: bool = False

GENERAL_ATTACK_BONUS_TYPES: Tuple[str, ...] = (
    "morale",
    "competence",
    "haste",
    "flanking",
    "invisible_attacker",
)

WEAPON_SPECIFIC_BONUS_TYPES: Tuple[str, ...] = (
    "enhancement",
    "masterwork",
    "weapon_focus",
    "weapon_training",
)

WEAPON_EXECUTED_MANEUVERS: Tuple[str, ...] = ("trip", "disarm", "sunder")

VALID_MANEUVERS: Tuple[str, ...] = (
    "trip",
    "disarm",
    "sunder",
    "grapple",
    "bull_rush",
    "overrun",
    "steal",
    "dirty_trick",
    "reposition",
    "drag",
)

HUMANOID_POLYMORPH_SPELLS: Tuple[str, ...] = (
    "alter_self",
    "giant_form",
    "monstrous_physique",
)


def _ir_domain(subsystem: str, field_name: str) -> str:
    return f"inherited_rule:{subsystem}:{field_name}"


def _serialize_resolution(res: OverrideResolution[Any]) -> Dict[str, Any]:
    return {
        "domain": res.domain,
        "status": res.status,
        "value": res.value,
        "winning_tier": res.winning_tier.name if res.winning_tier is not None else None,
        "winning_tier_rank": int(res.winning_tier) if res.winning_tier is not None else None,
        "winning_rule_ids": list(res.winning_rule_ids),
        "overridden_rule_ids": list(res.overridden_rule_ids),
        "citations": list(res.citations),
    }


def _resolve_bool_field(
    engine: RuleOverrideEngine,
    subsystem: str,
    field_name: str,
    context: Dict[str, Any],
    extra_rules: Optional[List[ScopedRule[Any]]] = None,
) -> Tuple[bool, Dict[str, Any]]:
    res = engine.resolve(_ir_domain(subsystem, field_name), context, extra_rules=extra_rules)
    if res.status != "RESOLVED" or res.value is None:
        raise RuntimeError(
            f"Unexpected Tier 0 state {res.status!r} for {subsystem}/{field_name}"
        )
    return bool(res.value), _serialize_resolution(res)


def _resolve_str_field(
    engine: RuleOverrideEngine,
    subsystem: str,
    field_name: str,
    context: Dict[str, Any],
    extra_rules: Optional[List[ScopedRule[Any]]] = None,
) -> Tuple[str, Dict[str, Any]]:
    res = engine.resolve(_ir_domain(subsystem, field_name), context, extra_rules=extra_rules)
    if res.status != "RESOLVED" or res.value is None:
        raise RuntimeError(
            f"Unexpected Tier 0 state {res.status!r} for {subsystem}/{field_name}"
        )
    return str(res.value), _serialize_resolution(res)


def build_inherited_rules_override_engine(
    base_engine: Optional[RuleOverrideEngine] = None,
) -> RuleOverrideEngine:
    """Register all 6 PF1e inherited-rule subsystems in a Tier 0 RuleOverrideEngine."""
    eng = base_engine if base_engine is not None else build_pf1e_default_override_engine()

    # ------------------------------------------------------------------
    # 1. Alchemist Extracts vs. Spells vs. Potions
    # ------------------------------------------------------------------
    spell_base_bools: Tuple[Tuple[str, bool, str], ...] = (
        ("is_spell", True, "CRB p. 206 (Spell baseline)"),
        ("is_potion", False, "CRB p. 477 (Spell != Potion)"),
        ("provokes_aoo", True, "CRB p. 183 / APG p. 31"),
        ("dispellable", True, "CRB p. 206 / APG p. 31"),
        ("suppressed_by_amf", True, "CRB p. 244 / APG p. 31"),
        ("satisfies_item_creation_cl_prereq", True, "CRB p. 113 / Item Creation"),
        ("qualifies_for_craft_wondrous_item", True, "CRB p. 120"),
        ("qualifies_for_craft_magic_arms_and_armor", True, "CRB p. 120"),
        ("qualifies_for_brew_potion_bonus_feat", True, "CRB p. 118"),
        ("accepts_standard_metamagic", True, "CRB p. 113"),
        ("counterspellable", True, "CRB p. 219"),
        ("works_with_alchemical_allocation", True, "APG p. 202 (Potion/Elixir baseline)"),
        ("ally_can_drink", True, "CRB p. 477 (Potion sharing baseline)"),
    )
    for field_name, val, citation in spell_base_bools:
        eng.register(
            ScopedRule(
                rule_id=f"BASE_EXTRACT_INHERITS_{field_name.upper()}",
                domain=_ir_domain("extract", field_name),
                tier=SpecificityTier.CORE_GENERAL,
                scope_fn=lambda ctx: True,
                value=val,
                citation=citation,
            )
        )

    extract_divergences: Tuple[Tuple[str, bool, SpecificityTier, str], ...] = (
        ("is_spell", False, SpecificityTier.SUBSYSTEM_DEFAULT, "APG p. 31 & Alchemy/CL FAQ (Extracts are not spells)"),
        ("is_potion", False, SpecificityTier.SUBSYSTEM_DEFAULT, "APG p. 31 (Extracts are not potions)"),
        ("satisfies_item_creation_cl_prereq", False, SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA, "Paizo Alchemist Caster Level FAQ"),
        ("qualifies_for_craft_wondrous_item", False, SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA, "Paizo Alchemist Caster Level FAQ"),
        ("qualifies_for_craft_magic_arms_and_armor", False, SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA, "Paizo Alchemist Caster Level FAQ"),
        ("accepts_standard_metamagic", False, SpecificityTier.SUBSYSTEM_DEFAULT, "APG p. 31 (Metamagic feats do not apply to extracts)"),
        ("counterspellable", False, SpecificityTier.SUBSYSTEM_DEFAULT, "APG p. 31 (Extracts cannot be counterspelled)"),
        ("works_with_alchemical_allocation", False, SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA, "APG p. 202 & FAQ (Potions/elixirs only, not extracts)"),
        ("ally_can_drink", False, SpecificityTier.SUBSYSTEM_DEFAULT, "APG p. 31 (Extracts function only for the alchemist)"),
    )
    for field_name, val, tier, citation in extract_divergences:
        eng.register(
            ScopedRule(
                rule_id=f"APG_EXTRACT_DIVERGES_{field_name.upper()}",
                domain=_ir_domain("extract", field_name),
                tier=tier,
                scope_fn=lambda ctx: bool(ctx.get("is_extract", True)),
                value=val,
                citation=citation,
            )
        )
    eng.register(
        ScopedRule(
            rule_id="APG_ALCHEMIST_BREW_POTION_BONUS_FEAT",
            domain=_ir_domain("extract", "qualifies_for_brew_potion_bonus_feat"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: bool(ctx.get("is_extract", True)),
            value=True,
            citation="APG p. 26 (Alchemist Brew Potion class feature)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="APG_INFUSION_DISCOVERY_ALLOWS_ALLY_DRINK",
            domain=_ir_domain("extract", "ally_can_drink"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: bool(ctx.get("is_extract", True) and ctx.get("has_infusion_discovery", False)),
            value=True,
            citation="APG p. 30 (Infusion Alchemist Discovery)",
        )
    )

    # ------------------------------------------------------------------
    # 2. Rays & Weapon-Like Spells vs. Ranged Weapons
    # ------------------------------------------------------------------
    for field_name, val, citation in (
        ("weapon_focus_ray_applies", True, "CRB pp. 136, 214 (Weapon Focus [ray])"),
        ("point_blank_shot_applies", True, "CRB p. 131 (Point-Blank Shot)"),
        ("deadly_aim_legal", True, "CRB p. 121 (Ranged attack Deadly Aim baseline)"),
        ("firearms_deadly_aim_legal", True, "UC p. 138 (Firearms resolve Deadly Aim against touch AC)"),
        ("precision_once_per_volley", False, "CRB p. 183 (Iterative ranged attacks apply precision per attack)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"BASE_RANGED_{field_name.upper()}",
                domain=_ir_domain("ray_volley", field_name),
                tier=SpecificityTier.CORE_GENERAL,
                scope_fn=lambda ctx: True,
                value=val,
                citation=citation,
            )
        )
    eng.register(
        ScopedRule(
            rule_id="CRB_DEADLY_AIM_BLOCKS_TOUCH_ATTACKS",
            domain=_ir_domain("ray_volley", "deadly_aim_legal"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(ctx.get("is_touch_attack", False)),
            value=False,
            citation="CRB p. 121 (Deadly Aim does not apply to touch attacks)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UC_FIREARMS_DEADLY_AIM_OVERRIDE",
            domain=_ir_domain("ray_volley", "deadly_aim_legal"),
            tier=SpecificityTier.SPECIFIC_ITEM_OR_TRAIT,
            scope_fn=lambda ctx: bool(ctx.get("is_firearm", False)),
            value=True,
            citation="Ultimate Combat p. 138 (Deadly Aim applies to firearm touch attacks)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="FAQ_SIMULTANEOUS_VOLLEY_SINGLE_PRECISION",
            domain=_ir_domain("ray_volley", "precision_once_per_volley"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: bool(ctx.get("simultaneous_volley", False)),
            value=True,
            citation="Paizo Precision Damage / Simultaneous Volley FAQ (Scorching Ray, Hellfire Ray)",
        )
    )

    # ------------------------------------------------------------------
    # 3. Monk vs. Non-Monk Unarmed Strike
    # ------------------------------------------------------------------
    for field_name, val, citation in (
        ("counts_as_manufactured", True, "CRB p. 142 (Unarmed Strike as light weapon)"),
        ("counts_as_natural", False, "CRB p. 142 / Magic Fang FAQ (Non-monk unarmed != natural)"),
        ("magic_weapon_legal", True, "CRB p. 308 (Magic Weapon targets manufactured/unarmed)"),
        ("magic_fang_legal", False, "CRB p. 307 (Magic Fang requires natural weapon)"),
        ("uses_iterative_bab_or_flurry", True, "CRB p. 187 (Unarmed strike uses iterative BAB)"),
        ("stacks_as_secondary_natural_attack", False, "CRB p. 182 & Unarmed/Natural Attack FAQ"),
        ("provokes_aoo", True, "CRB p. 139 (Unarmed strike provokes AoO by default)"),
        ("lethal_without_penalty", False, "CRB p. 139 (-4 penalty for lethal unarmed strike)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"BASE_UNARMED_{field_name.upper()}",
                domain=_ir_domain("unarmed_strike", field_name),
                tier=SpecificityTier.CORE_GENERAL,
                scope_fn=lambda ctx: True,
                value=val,
                citation=citation,
            )
        )

    for field_name, val, citation in (
        ("counts_as_natural", True, "CRB p. 57 (Monk Unarmed Strike counts as both manufactured and natural)"),
        ("magic_fang_legal", True, "CRB p. 57 (Magic Fang legal on Monk unarmed strike)"),
        ("provokes_aoo", False, "CRB p. 57 (Monk bonus Improved Unarmed Strike)"),
        ("lethal_without_penalty", True, "CRB p. 57 (Monk deals lethal unarmed damage without penalty)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"MONK_UNARMED_{field_name.upper()}",
                domain=_ir_domain("unarmed_strike", field_name),
                tier=SpecificityTier.CLASS_FEATURE,
                scope_fn=lambda ctx: bool(ctx.get("is_monk", False)),
                value=val,
                citation=citation,
            )
        )

    for field_name, val, citation in (
        ("provokes_aoo", False, "CRB p. 128 (Improved Unarmed Strike)"),
        ("lethal_without_penalty", True, "CRB p. 128 (Improved Unarmed Strike)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"IUS_FEAT_{field_name.upper()}",
                domain=_ir_domain("unarmed_strike", field_name),
                tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
                scope_fn=lambda ctx: bool(ctx.get("has_improved_unarmed_strike", False)),
                value=val,
                citation=citation,
            )
        )

    # ------------------------------------------------------------------
    # 4. Combat Maneuvers vs. Attack Rolls
    # ------------------------------------------------------------------
    eng.register(
        ScopedRule(
            rule_id="BASE_MANEUVER_INHERITS_GENERAL_ATTACK_BONUSES",
            domain=_ir_domain("maneuver", "general_attack_bonuses_apply"),
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=True,
            citation="CRB p. 198 (CMB is an attack roll inheriting morale/competence/haste/flanking/invisibility)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="BASE_MANEUVER_NO_WEAPON_BONUSES",
            domain=_ir_domain("maneuver", "weapon_specific_bonuses_apply"),
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 198 & Paizo CMB/Weapon Bonus FAQ",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_TRIP_DISARM_SUNDER_WEAPON_BONUSES",
            domain=_ir_domain("maneuver", "weapon_specific_bonuses_apply"),
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("maneuver") in WEAPON_EXECUTED_MANEUVERS,
            value=True,
            citation="CRB p. 198 & Paizo CMB FAQ (Trip, Disarm, Sunder use weapon bonuses)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UE_WEAPON_MANEUVER_QUALITY_BONUS",
            domain=_ir_domain("maneuver", "weapon_specific_bonuses_apply"),
            tier=SpecificityTier.SPECIFIC_ITEM_OR_TRAIT,
            scope_fn=lambda ctx: bool(ctx.get("weapon_has_matching_maneuver_quality", False)),
            value=True,
            citation="Ultimate Equipment / Bestiary (Matching weapon maneuver quality adds weapon bonuses)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="FEAT_WEAPON_BONUS_MANEUVER_OVERRIDE",
            domain=_ir_domain("maneuver", "weapon_specific_bonuses_apply"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(ctx.get("has_weapon_bonus_feat_override", False)),
            value=True,
            citation="Specific feat override granting weapon bonuses on maneuver checks",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="BASE_MANEUVER_STR_FOR_CMB",
            domain=_ir_domain("maneuver", "dex_to_cmb_applies"),
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=False,
            citation="CRB p. 198 (CMB uses Strength modifier by default)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="FEAT_WEAPON_FINESSE_WEAPON_MANEUVER_DEX",
            domain=_ir_domain("maneuver", "dex_to_cmb_applies"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(
                ctx.get("has_weapon_finesse", False)
                and (
                    ctx.get("maneuver") in WEAPON_EXECUTED_MANEUVERS
                    or ctx.get("weapon_has_matching_maneuver_quality", False)
                )
            ),
            value=True,
            citation="Paizo Weapon Finesse + Combat Maneuvers FAQ",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="FEAT_AGILE_MANEUVERS_ALL_DEX",
            domain=_ir_domain("maneuver", "dex_to_cmb_applies"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: bool(ctx.get("has_agile_maneuvers", False)),
            value=True,
            citation="CRB p. 116 (Agile Maneuvers)",
        )
    )

    # ------------------------------------------------------------------
    # 5. Scroll (Spell Completion) vs. Wand vs. Staff (Spell Trigger)
    # ------------------------------------------------------------------
    eng.register(
        ScopedRule(
            rule_id="CRB_SCROLL_SPELL_COMPLETION",
            domain=_ir_domain("magic_item", "activation_type"),
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("item_type") == "scroll",
            value="spell_completion",
            citation="CRB pp. 458, 490 (Scrolls use Spell Completion)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_WAND_STAFF_SPELL_TRIGGER",
            domain=_ir_domain("magic_item", "activation_type"),
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("item_type") in ("wand", "staff"),
            value="spell_trigger",
            citation="CRB pp. 458, 492, 496 (Wands and Staves use Spell Trigger)",
        )
    )
    for field_name, val, citation in (
        ("provokes_aoo", True, "CRB p. 458 (Default spell-like activation provokes)"),
        ("usable_before_class_gets_slots", False, "CRB p. 490 (Scrolls require caster readiness)"),
        ("uses_wielder_cl_if_higher", False, "CRB pp. 459, 490, 496 (Default item CL)"),
        ("uses_wielder_stat_dc_if_higher", False, "CRB pp. 459, 490, 496 (Default min stat DC)"),
        ("requires_cl_check_when_underleveled", False, "CRB p. 458 (Spell Trigger never needs CL check)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"BASE_MAGIC_ITEM_{field_name.upper()}",
                domain=_ir_domain("magic_item", field_name),
                tier=SpecificityTier.CORE_GENERAL,
                scope_fn=lambda ctx: True,
                value=val,
                citation=citation,
            )
        )
    eng.register(
        ScopedRule(
            rule_id="CRB_SCROLL_REQUIRES_CL_CHECK",
            domain=_ir_domain("magic_item", "requires_cl_check_when_underleveled"),
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("item_type") == "scroll",
            value=True,
            citation="CRB p. 490 (Scroll requires CL check if user_cl < item_cl)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_SPELL_TRIGGER_NO_AOO",
            domain=_ir_domain("magic_item", "provokes_aoo"),
            tier=SpecificityTier.SUBSYSTEM_DEFAULT,
            scope_fn=lambda ctx: ctx.get("item_type") in ("wand", "staff"),
            value=False,
            citation="CRB p. 458 (Spell Trigger does not provoke AoO)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_SPELL_TRIGGER_BEFORE_SLOTS",
            domain=_ir_domain("magic_item", "usable_before_class_gets_slots"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: ctx.get("item_type") in ("wand", "staff"),
            value=True,
            citation="CRB pp. 62, 66, 458 (Level 1-3 Paladin/Ranger can trigger class-list wands/staves)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_STAFF_INHERITS_WIELDER_CL",
            domain=_ir_domain("magic_item", "uses_wielder_cl_if_higher"),
            tier=SpecificityTier.SPECIFIC_ITEM_OR_TRAIT,
            scope_fn=lambda ctx: ctx.get("item_type") == "staff",
            value=True,
            citation="CRB p. 492 (Staves use wielder CL if higher than staff CL)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_STAFF_INHERITS_WIELDER_STAT_DC",
            domain=_ir_domain("magic_item", "uses_wielder_stat_dc_if_higher"),
            tier=SpecificityTier.SPECIFIC_ITEM_OR_TRAIT,
            scope_fn=lambda ctx: ctx.get("item_type") == "staff",
            value=True,
            citation="CRB p. 492 (Staves use wielder ability modifier for save DC if higher)",
        )
    )

    # ------------------------------------------------------------------
    # 6. Polymorph Subschool vs. Target Creature
    # ------------------------------------------------------------------
    for field_name, val, citation in (
        ("inherits_unlisted_ex_su_sp", True, "Full creature mimicry baseline"),
        ("inherits_spell_listed_abilities_only", False, "Full creature mimicry baseline"),
        ("melded_armor_ac_active", True, "CRB p. 151 (Worn armor AC active by default)"),
        ("melded_shield_ac_active", True, "CRB p. 151 (Worn shield AC active by default)"),
        ("continuous_non_armor_items_active", True, "CRB p. 212 (Continuous magic items active)"),
        ("stacks_with_enlarge_person", True, "No size-stacking restriction by default"),
        ("stacks_with_other_polymorph", True, "No polymorph-stacking restriction by default"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"BASE_CREATURE_{field_name.upper()}",
                domain=_ir_domain("polymorph", field_name),
                tier=SpecificityTier.CORE_GENERAL,
                scope_fn=lambda ctx: True,
                value=val,
                citation=citation,
            )
        )

    for field_name, val, tier, citation in (
        ("inherits_unlisted_ex_su_sp", False, SpecificityTier.SUBSYSTEM_DEFAULT, "CRB p. 211 (Polymorph grants only abilities listed in spell)"),
        ("inherits_spell_listed_abilities_only", True, SpecificityTier.SUBSYSTEM_DEFAULT, "CRB p. 211 (Polymorph grants only spell-listed abilities)"),
        ("stacks_with_enlarge_person", False, SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA, "CRB p. 211 (Multiple polymorph/size effects do not stack)"),
        ("stacks_with_other_polymorph", False, SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA, "CRB p. 211 (Only one polymorph effect at a time)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"CRB_POLYMORPH_{field_name.upper()}",
                domain=_ir_domain("polymorph", field_name),
                tier=tier,
                scope_fn=lambda ctx: bool(ctx.get("is_polymorph", True)),
                value=val,
                citation=citation,
            )
        )

    for field_name, val, citation in (
        ("melded_armor_ac_active", False, "CRB p. 212 (Melded armor AC bonus ceases functioning)"),
        ("melded_shield_ac_active", False, "CRB p. 212 (Melded shield AC bonus ceases functioning)"),
    ):
        eng.register(
            ScopedRule(
                rule_id=f"CRB_POLYMORPH_MELD_{field_name.upper()}",
                domain=_ir_domain("polymorph", field_name),
                tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
                scope_fn=lambda ctx: bool(ctx.get("is_polymorph", True) and ctx.get("melds_gear", True)),
                value=val,
                citation=citation,
            )
        )

    return eng


INHERITED_RULES_OVERRIDE_ENGINE: RuleOverrideEngine = build_inherited_rules_override_engine()


# ----------------------------------------------------------------------
# Resolution Dataclasses & 6 Canonical Resolvers
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractRuleResolution:
    """Alchemist Extract inheritance vs. Spells and Potions."""

    inherits_from: Tuple[str, ...]
    diverges_from: Tuple[str, ...]
    action_type: str
    provokes_aoo: bool
    dispellable: bool
    suppressed_by_amf: bool
    is_spell: bool
    is_potion: bool
    satisfies_item_creation_cl_prereq: bool
    qualifies_for_craft_wondrous_item: bool
    qualifies_for_craft_magic_arms_and_armor: bool
    qualifies_for_brew_potion_bonus_feat: bool
    accepts_standard_metamagic: bool
    counterspellable: bool
    works_with_alchemical_allocation: bool
    has_infusion_discovery: bool
    ally_can_drink: bool
    tier0_resolutions: Dict[str, Any]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def resolve_extract_rule(
    has_infusion_discovery: bool = False,
    spell_cast_time: str = "standard",
    *,
    extra_rules: Optional[List[ScopedRule[Any]]] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> ExtractRuleResolution:
    """Resolve Alchemist Extract rules (inherits from Spells, diverges from Spells & Potions)."""
    eng = override_engine if override_engine is not None else INHERITED_RULES_OVERRIDE_ENGINE
    ctx: Dict[str, Any] = {
        "is_extract": True,
        "has_infusion_discovery": bool(has_infusion_discovery),
    }

    fields = (
        "is_spell",
        "is_potion",
        "provokes_aoo",
        "dispellable",
        "suppressed_by_amf",
        "satisfies_item_creation_cl_prereq",
        "qualifies_for_craft_wondrous_item",
        "qualifies_for_craft_magic_arms_and_armor",
        "qualifies_for_brew_potion_bonus_feat",
        "accepts_standard_metamagic",
        "counterspellable",
        "works_with_alchemical_allocation",
        "ally_can_drink",
    )
    resolved: Dict[str, bool] = {}
    traces: Dict[str, Any] = {}
    for f in fields:
        val, trace = _resolve_bool_field(eng, "extract", f, ctx, extra_rules=extra_rules)
        resolved[f] = val
        traces[f] = trace

    return ExtractRuleResolution(
        inherits_from=("spell",),
        diverges_from=("spell", "potion"),
        action_type=spell_cast_time,
        provokes_aoo=resolved["provokes_aoo"],
        dispellable=resolved["dispellable"],
        suppressed_by_amf=resolved["suppressed_by_amf"],
        is_spell=resolved["is_spell"],
        is_potion=resolved["is_potion"],
        satisfies_item_creation_cl_prereq=resolved["satisfies_item_creation_cl_prereq"],
        qualifies_for_craft_wondrous_item=resolved["qualifies_for_craft_wondrous_item"],
        qualifies_for_craft_magic_arms_and_armor=resolved["qualifies_for_craft_magic_arms_and_armor"],
        qualifies_for_brew_potion_bonus_feat=resolved["qualifies_for_brew_potion_bonus_feat"],
        accepts_standard_metamagic=resolved["accepts_standard_metamagic"],
        counterspellable=resolved["counterspellable"],
        works_with_alchemical_allocation=resolved["works_with_alchemical_allocation"],
        has_infusion_discovery=bool(has_infusion_discovery),
        ally_can_drink=resolved["ally_can_drink"],
        tier0_resolutions=traces,
    )


@dataclass(frozen=True)
class RayVolleyPrecisionResolution:
    """Rays & Weapon-Like Spells vs. Ranged Weapons & Firearms."""

    attack_kind: str
    inherits_from: str
    is_touch_attack: bool
    weapon_focus_ray_applies: bool
    point_blank_shot_applies: bool
    crit_threat: Optional[int]
    crit_mult: int
    deadly_aim_legal: bool
    firearms_deadly_aim_legal: bool
    num_rays: int
    num_attacks: int
    simultaneous_volley: bool
    precision_dice_applications: int
    tier0_resolutions: Dict[str, Any]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def resolve_ray_volley_precision(
    attack_kind: str = "ray",
    num_rays: int = 1,
    num_attacks: int = 1,
    deals_damage: bool = True,
    *,
    is_touch_attack: Optional[bool] = None,
    simultaneous_volley: Optional[bool] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> RayVolleyPrecisionResolution:
    """Resolve Ray / Weapon-Like Spell rules vs. Ranged Weapons & Firearms."""
    norm_kind = attack_kind.strip().lower()
    valid_kinds = ("ray", "weapon_like_spell", "ranged_weapon", "firearm")
    if norm_kind not in valid_kinds:
        raise ValueError(f"Unknown attack_kind {attack_kind!r}. Valid: {valid_kinds}")
    if num_rays < 0 or num_attacks < 0:
        raise ValueError("num_rays and num_attacks must be non-negative")

    is_spell_ray = norm_kind in ("ray", "weapon_like_spell")
    is_firearm = norm_kind == "firearm"
    eff_touch = is_touch_attack if is_touch_attack is not None else (is_spell_ray or is_firearm)
    eff_volley = simultaneous_volley if simultaneous_volley is not None else is_spell_ray

    eng = override_engine if override_engine is not None else INHERITED_RULES_OVERRIDE_ENGINE
    ctx: Dict[str, Any] = {
        "attack_kind": norm_kind,
        "is_touch_attack": eff_touch,
        "is_firearm": is_firearm,
        "simultaneous_volley": eff_volley,
    }

    wf_ray, wf_trace = _resolve_bool_field(eng, "ray_volley", "weapon_focus_ray_applies", ctx)
    pbs, pbs_trace = _resolve_bool_field(eng, "ray_volley", "point_blank_shot_applies", ctx)
    da_legal, da_trace = _resolve_bool_field(eng, "ray_volley", "deadly_aim_legal", ctx)
    fa_da, fa_trace = _resolve_bool_field(
        eng,
        "ray_volley",
        "deadly_aim_legal",
        {"attack_kind": "firearm", "is_touch_attack": True, "is_firearm": True},
    )
    once_volley, pv_trace = _resolve_bool_field(eng, "ray_volley", "precision_once_per_volley", ctx)

    if once_volley:
        precision_apps = 1 if (num_rays if is_spell_ray else num_attacks) >= 1 else 0
    else:
        precision_apps = num_attacks

    return RayVolleyPrecisionResolution(
        attack_kind=norm_kind,
        inherits_from="ranged_weapon",
        is_touch_attack=eff_touch,
        weapon_focus_ray_applies=wf_ray,
        point_blank_shot_applies=pbs,
        crit_threat=20 if deals_damage else None,
        crit_mult=2 if deals_damage else 1,
        deadly_aim_legal=da_legal,
        firearms_deadly_aim_legal=fa_da,
        num_rays=num_rays,
        num_attacks=num_attacks,
        simultaneous_volley=eff_volley,
        precision_dice_applications=precision_apps,
        tier0_resolutions={
            "weapon_focus_ray_applies": wf_trace,
            "point_blank_shot_applies": pbs_trace,
            "deadly_aim_legal": da_trace,
            "firearms_deadly_aim_legal": fa_trace,
            "precision_once_per_volley": pv_trace,
        },
    )


@dataclass(frozen=True)
class UnarmedStrikeRuleResolution:
    """Monk vs. Non-Monk Unarmed Strike classification and enhancement legality."""

    is_monk: bool
    has_improved_unarmed_strike: bool
    inherits_from: str
    counts_as_manufactured: bool
    counts_as_natural: bool
    magic_weapon_legal: bool
    magic_fang_legal: bool
    uses_iterative_bab_or_flurry: bool
    stacks_as_secondary_natural_attack: bool
    provokes_aoo: bool
    lethal_without_penalty: bool
    tier0_resolutions: Dict[str, Any]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def resolve_unarmed_strike_rule(
    is_monk: bool = False,
    has_improved_unarmed_strike: bool = False,
    *,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> UnarmedStrikeRuleResolution:
    """Resolve Monk vs. Non-Monk Unarmed Strike rules via Tier 0 precedence."""
    eng = override_engine if override_engine is not None else INHERITED_RULES_OVERRIDE_ENGINE
    ctx: Dict[str, Any] = {
        "is_monk": bool(is_monk),
        "has_improved_unarmed_strike": bool(has_improved_unarmed_strike),
    }

    fields = (
        "counts_as_manufactured",
        "counts_as_natural",
        "magic_weapon_legal",
        "magic_fang_legal",
        "uses_iterative_bab_or_flurry",
        "stacks_as_secondary_natural_attack",
        "provokes_aoo",
        "lethal_without_penalty",
    )
    resolved: Dict[str, bool] = {}
    traces: Dict[str, Any] = {}
    for f in fields:
        val, trace = _resolve_bool_field(eng, "unarmed_strike", f, ctx)
        resolved[f] = val
        traces[f] = trace

    return UnarmedStrikeRuleResolution(
        is_monk=bool(is_monk),
        has_improved_unarmed_strike=bool(has_improved_unarmed_strike),
        inherits_from="manufactured_weapon",
        counts_as_manufactured=resolved["counts_as_manufactured"],
        counts_as_natural=resolved["counts_as_natural"],
        magic_weapon_legal=resolved["magic_weapon_legal"],
        magic_fang_legal=resolved["magic_fang_legal"],
        uses_iterative_bab_or_flurry=resolved["uses_iterative_bab_or_flurry"],
        stacks_as_secondary_natural_attack=resolved["stacks_as_secondary_natural_attack"],
        provokes_aoo=resolved["provokes_aoo"],
        lethal_without_penalty=resolved["lethal_without_penalty"],
        tier0_resolutions=traces,
    )


@dataclass(frozen=True)
class ManeuverWeaponBonusResolution:
    """Combat Maneuvers vs. Attack Rolls bonus inheritance."""

    maneuver: str
    inherits_from: str
    general_attack_bonuses_apply: bool
    applicable_general_bonuses: Tuple[str, ...]
    weapon_has_matching_maneuver_quality: bool
    weapon_specific_bonuses_apply: bool
    applicable_weapon_bonuses: Tuple[str, ...]
    dex_to_cmb_applies: bool
    tier0_resolutions: Dict[str, Any]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def resolve_maneuver_weapon_bonus(
    maneuver: str,
    weapon_has_matching_maneuver_quality: bool = False,
    *,
    has_weapon_finesse: bool = False,
    has_agile_maneuvers: bool = False,
    has_weapon_bonus_feat_override: bool = False,
    extra_rules: Optional[List[ScopedRule[Any]]] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> ManeuverWeaponBonusResolution:
    """Resolve general attack bonus and weapon-specific bonus inheritance for a maneuver."""
    norm_maneuver = maneuver.strip().lower().replace(" ", "_")
    if norm_maneuver not in VALID_MANEUVERS:
        raise ValueError(f"Unknown maneuver {maneuver!r}. Valid: {VALID_MANEUVERS}")

    eng = override_engine if override_engine is not None else INHERITED_RULES_OVERRIDE_ENGINE
    ctx: Dict[str, Any] = {
        "maneuver": norm_maneuver,
        "weapon_has_matching_maneuver_quality": bool(weapon_has_matching_maneuver_quality),
        "has_weapon_finesse": bool(has_weapon_finesse),
        "has_agile_maneuvers": bool(has_agile_maneuvers),
        "has_weapon_bonus_feat_override": bool(has_weapon_bonus_feat_override),
    }

    gen_ok, gen_trace = _resolve_bool_field(
        eng, "maneuver", "general_attack_bonuses_apply", ctx, extra_rules=extra_rules
    )
    wpn_ok, wpn_trace = _resolve_bool_field(
        eng, "maneuver", "weapon_specific_bonuses_apply", ctx, extra_rules=extra_rules
    )
    dex_ok, dex_trace = _resolve_bool_field(
        eng, "maneuver", "dex_to_cmb_applies", ctx, extra_rules=extra_rules
    )

    return ManeuverWeaponBonusResolution(
        maneuver=norm_maneuver,
        inherits_from="attack_roll",
        general_attack_bonuses_apply=gen_ok,
        applicable_general_bonuses=GENERAL_ATTACK_BONUS_TYPES if gen_ok else (),
        weapon_has_matching_maneuver_quality=bool(weapon_has_matching_maneuver_quality),
        weapon_specific_bonuses_apply=wpn_ok,
        applicable_weapon_bonuses=WEAPON_SPECIFIC_BONUS_TYPES if wpn_ok else (),
        dex_to_cmb_applies=dex_ok,
        tier0_resolutions={
            "general_attack_bonuses_apply": gen_trace,
            "weapon_specific_bonuses_apply": wpn_trace,
            "dex_to_cmb_applies": dex_trace,
        },
    )


@dataclass(frozen=True)
class MagicItemActivationResolution:
    """Scroll (Spell Completion) vs. Wand vs. Staff (Spell Trigger)."""

    item_type: str
    activation_type: str
    inherits_from: str
    provokes_aoo: bool
    usable_before_class_gets_slots: bool
    spell_level: int
    item_cl: int
    user_cl: int
    min_stat_mod: int
    user_stat_mod: int
    effective_cl: int
    effective_dc: int
    requires_cl_check: bool
    tier0_resolutions: Dict[str, Any]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def resolve_magic_item_activation(
    item_type: str,
    spell_level: int = 1,
    item_cl: int = 1,
    user_cl: int = 0,
    user_stat_mod: int = 0,
    *,
    min_stat_mod: Optional[int] = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> MagicItemActivationResolution:
    """Resolve activation rules, CL, DC, and CL-check requirements for Scroll, Wand, and Staff."""
    norm_type = item_type.strip().lower()
    if norm_type not in ("scroll", "wand", "staff"):
        raise ValueError(f"Unknown magic item_type {item_type!r}. Valid: ('scroll', 'wand', 'staff')")
    if spell_level < 0 or item_cl < 1 or user_cl < 0:
        raise ValueError("spell_level >= 0, item_cl >= 1, and user_cl >= 0 are required")

    eff_min_stat_mod = min_stat_mod if min_stat_mod is not None else (spell_level // 2)
    eng = override_engine if override_engine is not None else INHERITED_RULES_OVERRIDE_ENGINE
    ctx: Dict[str, Any] = {"item_type": norm_type}

    act_type, act_trace = _resolve_str_field(eng, "magic_item", "activation_type", ctx)
    provokes, prov_trace = _resolve_bool_field(eng, "magic_item", "provokes_aoo", ctx)
    before_slots, slots_trace = _resolve_bool_field(
        eng, "magic_item", "usable_before_class_gets_slots", ctx
    )
    use_wielder_cl, cl_trace = _resolve_bool_field(
        eng, "magic_item", "uses_wielder_cl_if_higher", ctx
    )
    use_wielder_dc, dc_trace = _resolve_bool_field(
        eng, "magic_item", "uses_wielder_stat_dc_if_higher", ctx
    )
    cl_check_rule, clchk_trace = _resolve_bool_field(
        eng, "magic_item", "requires_cl_check_when_underleveled", ctx
    )

    base_dc = 10 + spell_level + eff_min_stat_mod
    effective_cl = max(item_cl, user_cl) if use_wielder_cl else item_cl
    effective_dc = (
        max(base_dc, 10 + spell_level + user_stat_mod) if use_wielder_dc else base_dc
    )
    requires_cl_check = bool(cl_check_rule and user_cl < item_cl)

    return MagicItemActivationResolution(
        item_type=norm_type,
        activation_type=act_type,
        inherits_from="spell_activation",
        provokes_aoo=provokes,
        usable_before_class_gets_slots=before_slots,
        spell_level=spell_level,
        item_cl=item_cl,
        user_cl=user_cl,
        min_stat_mod=eff_min_stat_mod,
        user_stat_mod=user_stat_mod,
        effective_cl=effective_cl,
        effective_dc=effective_dc,
        requires_cl_check=requires_cl_check,
        tier0_resolutions={
            "activation_type": act_trace,
            "provokes_aoo": prov_trace,
            "usable_before_class_gets_slots": slots_trace,
            "uses_wielder_cl_if_higher": cl_trace,
            "uses_wielder_stat_dc_if_higher": dc_trace,
            "requires_cl_check_when_underleveled": clchk_trace,
        },
    )


@dataclass(frozen=True)
class PolymorphInheritanceResolution:
    """Polymorph Subschool vs. Target Creature ability, gear melding, and stacking rules."""

    spell_name: str
    target_form_type: str
    inherits_from: str
    melds_gear: bool
    inherits_unlisted_ex_su_sp: bool
    inherits_spell_listed_abilities_only: bool
    melded_armor_ac_active: bool
    melded_shield_ac_active: bool
    continuous_non_armor_items_active: bool
    stacks_with_enlarge_person: bool
    stacks_with_other_polymorph: bool
    tier0_resolutions: Dict[str, Any]
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def resolve_polymorph_inheritance(
    spell_name: str = "beast_shape",
    melds_gear: Optional[bool] = None,
    *,
    target_form_type: str = "non_humanoid",
    override_engine: Optional[RuleOverrideEngine] = None,
) -> PolymorphInheritanceResolution:
    """Resolve Polymorph ability inheritance, gear melding, and size/polymorph non-stacking."""
    norm_spell = spell_name.strip().lower().replace(" ", "_")
    norm_form = target_form_type.strip().lower().replace(" ", "_")
    if melds_gear is None:
        is_humanoid_spell = any(
            norm_spell == p or norm_spell.startswith(f"{p}_")
            for p in HUMANOID_POLYMORPH_SPELLS
        )
        eff_melds = not (norm_form == "humanoid" or is_humanoid_spell)
    else:
        eff_melds = bool(melds_gear)

    eng = override_engine if override_engine is not None else INHERITED_RULES_OVERRIDE_ENGINE
    ctx: Dict[str, Any] = {
        "is_polymorph": True,
        "spell_name": norm_spell,
        "target_form_type": norm_form,
        "melds_gear": eff_melds,
    }

    fields = (
        "inherits_unlisted_ex_su_sp",
        "inherits_spell_listed_abilities_only",
        "melded_armor_ac_active",
        "melded_shield_ac_active",
        "continuous_non_armor_items_active",
        "stacks_with_enlarge_person",
        "stacks_with_other_polymorph",
    )
    resolved: Dict[str, bool] = {}
    traces: Dict[str, Any] = {}
    for f in fields:
        val, trace = _resolve_bool_field(eng, "polymorph", f, ctx)
        resolved[f] = val
        traces[f] = trace

    return PolymorphInheritanceResolution(
        spell_name=norm_spell,
        target_form_type=norm_form,
        inherits_from="target_creature",
        melds_gear=eff_melds,
        inherits_unlisted_ex_su_sp=resolved["inherits_unlisted_ex_su_sp"],
        inherits_spell_listed_abilities_only=resolved["inherits_spell_listed_abilities_only"],
        melded_armor_ac_active=resolved["melded_armor_ac_active"],
        melded_shield_ac_active=resolved["melded_shield_ac_active"],
        continuous_non_armor_items_active=resolved["continuous_non_armor_items_active"],
        stacks_with_enlarge_person=resolved["stacks_with_enlarge_person"],
        stacks_with_other_polymorph=resolved["stacks_with_other_polymorph"],
        tier0_resolutions=traces,
    )


# ----------------------------------------------------------------------
# Matrix Export & Canonical Assertions
# ----------------------------------------------------------------------


def build_inherited_rules_matrix_payload() -> Dict[str, Any]:
    """Build the full JSON-serializable PF1e inherited-rules matrix payload."""
    extracts = {
        "standard_extract": resolve_extract_rule(has_infusion_discovery=False).to_dict(),
        "infusion_extract": resolve_extract_rule(has_infusion_discovery=True).to_dict(),
    }
    ray_volley = {
        "scorching_ray_3_rays": resolve_ray_volley_precision(
            attack_kind="ray", num_rays=3, deals_damage=True
        ).to_dict(),
        "ranged_weapon_3_iterative_attacks": resolve_ray_volley_precision(
            attack_kind="ranged_weapon", num_attacks=3, deals_damage=True
        ).to_dict(),
        "firearm_3_iterative_touch_attacks": resolve_ray_volley_precision(
            attack_kind="firearm", num_attacks=3, deals_damage=True
        ).to_dict(),
    }
    unarmed_strike = {
        "monk": resolve_unarmed_strike_rule(is_monk=True).to_dict(),
        "non_monk_without_ius": resolve_unarmed_strike_rule(
            is_monk=False, has_improved_unarmed_strike=False
        ).to_dict(),
        "non_monk_with_ius": resolve_unarmed_strike_rule(
            is_monk=False, has_improved_unarmed_strike=True
        ).to_dict(),
    }
    combat_maneuvers = {
        m: resolve_maneuver_weapon_bonus(m).to_dict() for m in VALID_MANEUVERS
    }
    combat_maneuvers["grapple_with_grapple_weapon"] = resolve_maneuver_weapon_bonus(
        "grapple", weapon_has_matching_maneuver_quality=True
    ).to_dict()
    combat_maneuvers["trip_with_weapon_finesse"] = resolve_maneuver_weapon_bonus(
        "trip", has_weapon_finesse=True
    ).to_dict()
    combat_maneuvers["bull_rush_with_agile_maneuvers"] = resolve_maneuver_weapon_bonus(
        "bull_rush", has_agile_maneuvers=True
    ).to_dict()

    magic_item_activation = {
        "scroll_underleveled_cl": resolve_magic_item_activation(
            "scroll", spell_level=3, item_cl=5, user_cl=3, user_stat_mod=4
        ).to_dict(),
        "scroll_sufficient_cl": resolve_magic_item_activation(
            "scroll", spell_level=3, item_cl=5, user_cl=5, user_stat_mod=4
        ).to_dict(),
        "wand_level_1_paladin": resolve_magic_item_activation(
            "wand", spell_level=1, item_cl=1, user_cl=0, user_stat_mod=1
        ).to_dict(),
        "staff_wielder_higher_cl_and_stat": resolve_magic_item_activation(
            "staff", spell_level=3, item_cl=8, user_cl=12, user_stat_mod=5
        ).to_dict(),
    }
    polymorph_subschool = {
        "beast_shape_melds_gear": resolve_polymorph_inheritance(
            spell_name="beast_shape", melds_gear=True
        ).to_dict(),
        "form_of_the_dragon_melds_gear": resolve_polymorph_inheritance(
            spell_name="form_of_the_dragon", melds_gear=True
        ).to_dict(),
        "alter_self_unmelded_gear": resolve_polymorph_inheritance(
            spell_name="alter_self", melds_gear=False, target_form_type="humanoid"
        ).to_dict(),
    }

    return {
        "schema_version": "pf1_ir_v1.inherited_rules_matrix.1.0",
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        "sources": [
            "Core Rulebook pp. 57, 116-142, 182-221, 307-308, 458-496",
            "Advanced Player's Guide pp. 26-31, 202 (Alchemist Extracts, Infusion, Alchemical Allocation)",
            "Ultimate Combat p. 138 (Firearms & Deadly Aim)",
            "Ultimate Equipment (Weapon Maneuver Qualities)",
            "Paizo FAQs (Alchemist CL, Simultaneous Ray Volley Precision, Weapon Finesse CMB, Unarmed/Natural)",
        ],
        "subsystems": {
            "extracts_vs_spells_and_potions": extracts,
            "rays_and_weapon_like_spells_vs_ranged_weapons": ray_volley,
            "monk_vs_non_monk_unarmed_strike": unarmed_strike,
            "combat_maneuvers_vs_attack_rolls": combat_maneuvers,
            "scroll_vs_wand_vs_staff": magic_item_activation,
            "polymorph_subschool_vs_target_creature": polymorph_subschool,
        },
    }


def export_inherited_rules_matrix(
    output_path: Optional[Union[str, Path]] = None,
) -> Path:
    """Write `inherited_rules_matrix.json` and return its `Path`."""
    target = (
        Path(output_path)
        if output_path is not None
        else Path(__file__).resolve().parent.parent
        / "dataset"
        / "pf1_ir_v1"
        / "inherited_rules_matrix.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_inherited_rules_matrix_payload()
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target


def verify_canonical_assertions() -> None:
    """Verify all 6 inherited-rule resolvers and Tier 0 Specific-Overrides-General invariants."""
    # 1. Alchemist Extracts vs. Spells vs. Potions
    ex_plain = resolve_extract_rule(has_infusion_discovery=False)
    ex_inf = resolve_extract_rule(has_infusion_discovery=True)
    assert ex_plain.original_book_verified is False
    assert ex_plain.action_type == "standard"
    assert ex_plain.provokes_aoo is True
    assert ex_plain.dispellable is True
    assert ex_plain.suppressed_by_amf is True
    assert ex_plain.is_spell is False
    assert ex_plain.qualifies_for_craft_wondrous_item is False
    assert ex_plain.qualifies_for_craft_magic_arms_and_armor is False
    assert ex_plain.qualifies_for_brew_potion_bonus_feat is True
    assert ex_plain.accepts_standard_metamagic is False
    assert ex_plain.counterspellable is False
    assert ex_plain.is_potion is False
    assert ex_plain.works_with_alchemical_allocation is False
    assert ex_plain.ally_can_drink is False
    assert ex_inf.ally_can_drink is True

    # 2. Rays & Weapon-Like Spells vs. Ranged Weapons & Firearms
    ray3 = resolve_ray_volley_precision("ray", num_rays=3, deals_damage=True)
    assert ray3.weapon_focus_ray_applies is True
    assert ray3.point_blank_shot_applies is True
    assert ray3.crit_threat == 20 and ray3.crit_mult == 2
    assert ray3.is_touch_attack is True
    assert ray3.deadly_aim_legal is False
    assert ray3.firearms_deadly_aim_legal is True
    assert ray3.precision_dice_applications == 1

    bow3 = resolve_ray_volley_precision("ranged_weapon", num_attacks=3, deals_damage=True)
    assert bow3.deadly_aim_legal is True
    assert bow3.precision_dice_applications == 3

    gun3 = resolve_ray_volley_precision("firearm", num_attacks=3, deals_damage=True)
    assert gun3.is_touch_attack is True
    assert gun3.deadly_aim_legal is True
    assert gun3.precision_dice_applications == 3

    # 3. Monk vs. Non-Monk Unarmed Strike
    monk_uas = resolve_unarmed_strike_rule(is_monk=True)
    assert monk_uas.counts_as_manufactured is True
    assert monk_uas.counts_as_natural is True
    assert monk_uas.magic_weapon_legal is True
    assert monk_uas.magic_fang_legal is True
    assert monk_uas.uses_iterative_bab_or_flurry is True
    assert monk_uas.stacks_as_secondary_natural_attack is False
    assert monk_uas.provokes_aoo is False

    non_monk_raw = resolve_unarmed_strike_rule(is_monk=False, has_improved_unarmed_strike=False)
    assert non_monk_raw.counts_as_manufactured is True
    assert non_monk_raw.counts_as_natural is False
    assert non_monk_raw.magic_weapon_legal is True
    assert non_monk_raw.magic_fang_legal is False
    assert non_monk_raw.provokes_aoo is True
    assert non_monk_raw.lethal_without_penalty is False

    non_monk_ius = resolve_unarmed_strike_rule(is_monk=False, has_improved_unarmed_strike=True)
    assert non_monk_ius.counts_as_natural is False
    assert non_monk_ius.provokes_aoo is False
    assert non_monk_ius.lethal_without_penalty is True

    # 4. Combat Maneuvers vs. Attack Rolls
    for wpn_man in ("trip", "disarm", "sunder"):
        res = resolve_maneuver_weapon_bonus(wpn_man)
        assert res.general_attack_bonuses_apply is True
        assert res.weapon_specific_bonuses_apply is True
    for non_wpn_man in ("bull_rush", "overrun", "steal", "dirty_trick", "reposition", "grapple"):
        res = resolve_maneuver_weapon_bonus(non_wpn_man)
        assert res.general_attack_bonuses_apply is True
        assert res.weapon_specific_bonuses_apply is False
    grapple_q = resolve_maneuver_weapon_bonus("grapple", weapon_has_matching_maneuver_quality=True)
    assert grapple_q.weapon_specific_bonuses_apply is True
    assert resolve_maneuver_weapon_bonus("trip", has_weapon_finesse=True).dex_to_cmb_applies is True
    assert resolve_maneuver_weapon_bonus("bull_rush", has_agile_maneuvers=True).dex_to_cmb_applies is True

    # 5. Scroll vs. Wand vs. Staff
    scr_low = resolve_magic_item_activation("scroll", spell_level=3, item_cl=5, user_cl=3, user_stat_mod=4)
    assert scr_low.activation_type == "spell_completion"
    assert scr_low.provokes_aoo is True
    assert scr_low.usable_before_class_gets_slots is False
    assert scr_low.effective_cl == 5
    assert scr_low.effective_dc == 14
    assert scr_low.requires_cl_check is True

    scr_ok = resolve_magic_item_activation("scroll", spell_level=3, item_cl=5, user_cl=5, user_stat_mod=4)
    assert scr_ok.requires_cl_check is False

    wand = resolve_magic_item_activation("wand", spell_level=1, item_cl=1, user_cl=0, user_stat_mod=1)
    assert wand.activation_type == "spell_trigger"
    assert wand.provokes_aoo is False
    assert wand.usable_before_class_gets_slots is True
    assert wand.effective_cl == 1
    assert wand.effective_dc == 11
    assert wand.requires_cl_check is False

    staff = resolve_magic_item_activation("staff", spell_level=3, item_cl=8, user_cl=12, user_stat_mod=5)
    assert staff.activation_type == "spell_trigger"
    assert staff.provokes_aoo is False
    assert staff.usable_before_class_gets_slots is True
    assert staff.effective_cl == 12
    assert staff.effective_dc == 18
    assert staff.requires_cl_check is False

    # 6. Polymorph Subschool vs. Target Creature
    poly_meld = resolve_polymorph_inheritance(spell_name="beast_shape", melds_gear=True)
    assert poly_meld.inherits_unlisted_ex_su_sp is False
    assert poly_meld.inherits_spell_listed_abilities_only is True
    assert poly_meld.melded_armor_ac_active is False
    assert poly_meld.melded_shield_ac_active is False
    assert poly_meld.continuous_non_armor_items_active is True
    assert poly_meld.stacks_with_enlarge_person is False
    assert poly_meld.stacks_with_other_polymorph is False

    poly_human = resolve_polymorph_inheritance(spell_name="alter_self", melds_gear=False)
    assert poly_human.melded_armor_ac_active is True
    assert poly_human.melded_shield_ac_active is True
    assert poly_human.continuous_non_armor_items_active is True
    assert poly_human.stacks_with_enlarge_person is False
    assert poly_human.stacks_with_other_polymorph is False


def main() -> int:
    verify_canonical_assertions()
    out_path = export_inherited_rules_matrix()
    data = json.loads(out_path.read_text(encoding="utf-8"))
    assert data["original_book_verified"] is False
    assert len(data["subsystems"]) == 6
    print(
        f"Verified PF1e Inherited-Rules Engine ({len(data['subsystems'])} subsystems) -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
