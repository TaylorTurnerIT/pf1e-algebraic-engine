"""Tier 0: Specific-Overrides-General Defeasible Rule Precedence Engine (`engine/overrides.py`).

Exact Python runtime mirror of `formal/PF1e/RuleOverride.lean`.
Implements PF1e's exception-based rule interpretation law:
  CoreGeneral (0) < SubsystemDefault (1) < ClassFeature (2) < ArchetypeOverride (3)
  < FeatOrSpellException (4) < SpecificItemOrTrait (5) < ExplicitProhibitionOrErrata (6)

Key invariants:
- Scoped override: a higher-specificity rule replaces a lower-specificity rule ONLY when
  its `scope_fn(context)` predicate evaluates True.
- Order independence: rule registration order never alters the resolved winner across distinct tiers.
- Explicit ambiguity detection: two conflicting rules tied at the highest applicable tier return
  `status="AMBIGUOUS_GM_RULING"` instead of silently picking by insertion order.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Callable, Dict, Generic, List, Optional, Tuple, TypeVar

T = TypeVar("T")


class SpecificityTier(IntEnum):
    CORE_GENERAL = 0
    SUBSYSTEM_DEFAULT = 1
    CLASS_FEATURE = 2
    ARCHETYPE_OVERRIDE = 3
    FEAT_OR_SPELL_EXCEPTION = 4
    SPECIFIC_ITEM_OR_TRAIT = 5
    EXPLICIT_PROHIBITION_OR_ERRATA = 6


@dataclass(frozen=True)
class ScopedRule(Generic[T]):
    rule_id: str
    domain: str
    tier: SpecificityTier
    scope_fn: Callable[[Dict[str, Any]], bool]
    value: T
    citation: str = ""
    note: str = ""
    source: str = ""
    is_third_party_optional: bool = False


@dataclass(frozen=True)
class OverrideResolution(Generic[T]):
    status: str  # "RESOLVED" | "AMBIGUOUS_GM_RULING" | "NO_APPLICABLE_RULE"
    domain: str
    value: Optional[T] = None
    winning_tier: Optional[SpecificityTier] = None
    winning_rule_ids: Tuple[str, ...] = ()
    overridden_rule_ids: Tuple[str, ...] = ()
    citations: Tuple[str, ...] = ()


class RuleOverrideEngine:
    """Priority-ordered defeasible rule resolver mirroring `PF1e.resolveRules`."""

    def __init__(self) -> None:
        self._rules_by_domain: Dict[str, List[ScopedRule[Any]]] = {}

    def register(self, rule: ScopedRule[Any]) -> None:
        self._rules_by_domain.setdefault(rule.domain, []).append(rule)

    def resolve(
        self,
        domain: str,
        context: Dict[str, Any],
        extra_rules: Optional[List[ScopedRule[Any]]] = None,
    ) -> OverrideResolution[Any]:
        candidates = list(self._rules_by_domain.get(domain, ()))
        if extra_rules:
            candidates.extend(r for r in extra_rules if r.domain == domain)

        active = [r for r in candidates if r.scope_fn(context)]
        if not active:
            return OverrideResolution(status="NO_APPLICABLE_RULE", domain=domain)

        top_rank = max(int(r.tier) for r in active)
        top_rules = [r for r in active if int(r.tier) == top_rank]
        overridden = tuple(r.rule_id for r in active if int(r.tier) < top_rank)

        first_val = top_rules[0].value
        if all(r.value == first_val for r in top_rules[1:]):
            return OverrideResolution(
                status="RESOLVED",
                domain=domain,
                value=first_val,
                winning_tier=top_rules[0].tier,
                winning_rule_ids=tuple(r.rule_id for r in top_rules),
                overridden_rule_ids=overridden,
                citations=tuple(r.citation for r in top_rules if r.citation),
            )

        return OverrideResolution(
            status="AMBIGUOUS_GM_RULING",
            domain=domain,
            value=None,
            winning_tier=top_rules[0].tier,
            winning_rule_ids=tuple(r.rule_id for r in top_rules),
            overridden_rule_ids=overridden,
            citations=tuple(r.citation for r in top_rules if r.citation),
        )


def build_pf1e_default_override_engine() -> RuleOverrideEngine:
    """Construct the canonical PF1e Tier-0 precedence ruleset covering core combat, summoning,
    action economy, metamagic, multi-body, and immunity overrides."""
    eng = RuleOverrideEngine()

    # 1. Charge attack routine (CRB p. 198 -> Pounce exception)
    eng.register(ScopedRule(
        rule_id="CRB_CHARGE_SINGLE_ATTACK",
        domain="charge_attack_mode",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value="single_attack",
        citation="CRB p. 198",
    ))
    eng.register(ScopedRule(
        rule_id="POUNCE_FULL_ATTACK_ON_CHARGE",
        domain="charge_attack_mode",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("has_pounce", False)),
        value="full_attack",
        citation="Bestiary 1 p. 302 (Pounce)",
    ))

    # 2. Summon Monster / SNA casting time (CRB p. 323 -> Summoner SLA / Sacred Summons / Acadamae Graduate)
    eng.register(ScopedRule(
        rule_id="CRB_SUMMON_CAST_1_ROUND",
        domain="summon_casting_time",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value="1_round",
        citation="CRB pp. 316, 323",
    ))
    eng.register(ScopedRule(
        rule_id="APG_SUMMONER_SLA_STANDARD",
        domain="summon_casting_time",
        tier=SpecificityTier.CLASS_FEATURE,
        scope_fn=lambda ctx: bool(ctx.get("is_summoner_sla", False)),
        value="standard",
        citation="APG p. 57",
    ))
    eng.register(ScopedRule(
        rule_id="SACRED_SUMMONS_STANDARD",
        domain="summon_casting_time",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("has_sacred_summons", False) and ctx.get("alignment_subtype_match", False)),
        value="standard",
        citation="UM p. 155 (Sacred Summons)",
    ))
    eng.register(ScopedRule(
        rule_id="ACADAMAE_GRADUATE_STANDARD",
        domain="summon_casting_time",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("has_acadamae_graduate", False) and ctx.get("is_summon_monster_spell", False)),
        value="standard",
        citation="CotCT / Guide to Korvosa (Acadamae Graduate)",
    ))

    # 3. Spontaneous caster metamagic casting time (CRB p. 113 -> Quicken Spell Special p. 131)
    eng.register(ScopedRule(
        rule_id="CRB_CAST_NORMAL_STANDARD",
        domain="metamagic_cast_action",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value="standard",
        citation="CRB p. 183",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_SPONTANEOUS_METAMAGIC_FULL_ROUND",
        domain="metamagic_cast_action",
        tier=SpecificityTier.SUBSYSTEM_DEFAULT,
        scope_fn=lambda ctx: bool(ctx.get("is_spontaneous", False) and ctx.get("has_metamagic", False)),
        value="full_round",
        citation="CRB p. 113",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_QUICKEN_SPELL_SPECIAL_SWIFT",
        domain="metamagic_cast_action",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("is_quicken_spell", False)),
        value="swift",
        citation="CRB p. 131 (Quicken Spell Special)",
    ))

    # 4. Protection from Evil summoned-melee hedging (CRB p. 327 -> Eidolon bypass PZO1131 p. 25)
    eng.register(ScopedRule(
        rule_id="CRB_MELEE_ALLOWED_DEFAULT",
        domain="pfe_hedges_melee",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="CRB p. 182",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_PFE_HEDGES_SUMMONED_MELEE",
        domain="pfe_hedges_melee",
        tier=SpecificityTier.SUBSYSTEM_DEFAULT,
        scope_fn=lambda ctx: bool(ctx.get("target_has_pfe", False) and ctx.get("attacker_is_summon", False) and not ctx.get("attacker_beat_sr", False)),
        value=True,
        citation="CRB p. 327",
    ))
    eng.register(ScopedRule(
        rule_id="PZO1131_EIDOLON_BYPASSES_PFE",
        domain="pfe_hedges_melee",
        tier=SpecificityTier.CLASS_FEATURE,
        scope_fn=lambda ctx: bool(ctx.get("attacker_is_eidolon", False)),
        value=False,
        citation="PZO1131 p. 25 (Unchained Eidolon)",
    ))

    # 5. Summoner Eidolon + SLA concurrency cap (APG p. 57 -> Master Summoner UM p. 80)
    eng.register(ScopedRule(
        rule_id="APG_SUMMONER_EIDOLON_BLOCKS_SLA",
        domain="summoner_active_sla_cap_with_eidolon",
        tier=SpecificityTier.CLASS_FEATURE,
        scope_fn=lambda ctx: bool(ctx.get("eidolon_active", False)),
        value=0,
        citation="APG p. 57",
    ))
    eng.register(ScopedRule(
        rule_id="UM_MASTER_SUMMONER_ONE_SLA_WITH_EIDOLON",
        domain="summoner_active_sla_cap_with_eidolon",
        tier=SpecificityTier.ARCHETYPE_OVERRIDE,
        scope_fn=lambda ctx: bool(ctx.get("eidolon_active", False) and ctx.get("is_master_summoner", False)),
        value=1,
        citation="UM p. 80 (Master Summoner)",
    ))

    # 6. Freedom of Movement overriding Grapple / Paralyze / Web / Entangled (CRB p. 286)
    eng.register(ScopedRule(
        rule_id="CRB_CONDITION_APPLIES_DEFAULT",
        domain="movement_impediment_applies",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=True,
        citation="CRB pp. 565-569",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_FREEDOM_OF_MOVEMENT_IMMUNITY",
        domain="movement_impediment_applies",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(
            ctx.get("target_has_fom", False)
            and ctx.get("effect_tag", "") in ("grappled", "pinned", "paralyzed", "web", "entangled", "solid_fog")
        ),
        value=False,
        citation="CRB p. 286 (Freedom of Movement)",
    ))

    # 7. Death Ward overriding Energy Drain / Death / Negative Energy (CRB p. 265)
    eng.register(ScopedRule(
        rule_id="CRB_DEATH_EFFECT_APPLIES_DEFAULT",
        domain="negative_energy_or_death_applies",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=True,
        citation="CRB p. 562",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_DEATH_WARD_IMMUNITY",
        domain="negative_energy_or_death_applies",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(
            ctx.get("target_has_death_ward", False)
            and ctx.get("effect_tag", "") in ("energy_drain", "negative_level", "death_effect", "negative_energy")
        ),
        value=False,
        citation="CRB p. 265 (Death Ward)",
    ))

    # 8. Antimagic Field overriding magical buffs/spells (CRB p. 244)
    eng.register(ScopedRule(
        rule_id="CRB_MAGIC_ACTIVE_DEFAULT",
        domain="magic_effect_active",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=True,
        citation="CRB p. 206",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_ANTIMAGIC_FIELD_SUPPRESSES_MAGIC",
        domain="magic_effect_active",
        tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
        scope_fn=lambda ctx: bool(ctx.get("in_antimagic_field", False) and ctx.get("is_magical", False) and not ctx.get("is_artifact_or_deity", False)),
        value=False,
        citation="CRB p. 244 (Antimagic Field)",
    ))

    # 9. Haste extra attack restriction (CRB p. 294 -> explicit non-secondary-natural prohibition)
    eng.register(ScopedRule(
        rule_id="CRB_HASTE_ADDS_PRIMARY_ATTACK",
        domain="haste_extra_attack_allowed",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("is_full_attack", False) and ctx.get("has_haste", False)),
        value=True,
        citation="CRB p. 294",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_HASTE_BLOCKS_SECONDARY_NATURAL",
        domain="haste_extra_attack_allowed",
        tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
        scope_fn=lambda ctx: bool(ctx.get("attack_kind", "") == "natural" and not ctx.get("is_primary", True)),
        value=False,
        citation="CRB p. 294 & Natural Attack FAQ",
    ))

    # 10. Keen + Improved Critical explicit non-stacking prohibition (CRB pp. 127, 469)
    eng.register(ScopedRule(
        rule_id="CRB_KEEN_IMPCRIT_NEVER_STACK",
        domain="keen_improved_crit_stacks",
        tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
        scope_fn=lambda ctx: True,
        value=False,
        citation="CRB pp. 127, 469",
    ))

    return eng


DEFAULT_OVERRIDE_ENGINE = build_pf1e_default_override_engine()


EITR_WEAPON_GROUP_FEATS = frozenset({
    "weapon proficiency",
    "weapon focus",
    "greater weapon focus",
    "weapon specialization",
    "greater weapon specialization",
    "improved critical",
    "dazzling display",
    "shatter defenses",
    "deadly stroke",
    "penetrating strike",
    "greater penetrating strike",
    "point-blank master",
    "rapid reload",
})


def build_eitr_2021_override_engine() -> RuleOverrideEngine:
    """Construct an optional Tier-4 third-party override engine extending the canonical 1PP
    ruleset with Elephant in the Room (2021, v2.2) house rules.

    1PP `build_pf1e_default_override_engine()` and `DEFAULT_OVERRIDE_ENGINE` remain untouched.
    """
    eng = build_pf1e_default_override_engine()
    src = "Elephant in the Room (2021)"

    # 1. Vital Strike on Spring Attack or Charge via Savage Charge (EitR pp. 11, 26)
    eng.register(ScopedRule(
        rule_id="EITR_VITAL_STRIKE_PROHIBITED_NONSTANDARD",
        domain="vital_strike_on_spring_attack_or_charge",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="CRB p. 136 / Paizo Vital Strike FAQ",
        note="Baseline prohibits Vital Strike on charge or Spring Attack without Savage Charge.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_SAVAGE_CHARGE_VITAL_STRIKE",
        domain="vital_strike_on_spring_attack_or_charge",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: (
            bool(ctx.get("has_savage_charge", False))
            and str(ctx.get("action_kind", "charge")).strip().lower() in ("charge", "spring_attack")
        ),
        value=True,
        citation="EitR (2021) pp. 11, 26 (Savage Charge)",
        note="Savage Charge overrides 1PP standard-attack-only restriction for charge and Spring Attack.",
        source=src,
        is_third_party_optional=True,
    ))

    # 2. Risky Strike universal BAB +1 combat option (replaces Power Attack & Deadly Aim, p. 34)
    eng.register(ScopedRule(
        rule_id="EITR_RISKY_STRIKE_REQUIRES_BAB1",
        domain="risky_strike_universal_bab1",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="EitR (2021) p. 34 (Risky Strike)",
        note="Risky Strike requires BAB >= +1.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_RISKY_STRIKE_UNIVERSAL_BAB1",
        domain="risky_strike_universal_bab1",
        tier=SpecificityTier.SUBSYSTEM_DEFAULT,
        scope_fn=lambda ctx: int(ctx.get("bab", 0)) >= 1,
        value=True,
        citation="EitR (2021) p. 34 (Risky Strike)",
        note="Any combatant with BAB +1 may use Risky Strike without a feat.",
        source=src,
        is_third_party_optional=True,
    ))

    # 3. Defensive Stance universal BAB +1 combat option (replaces Combat Expertise & Fighting Defensively, p. 34)
    eng.register(ScopedRule(
        rule_id="EITR_DEFENSIVE_STANCE_REQUIRES_BAB1",
        domain="defensive_stance_universal_bab1",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="EitR (2021) p. 34 (Defensive Stance)",
        note="Defensive Stance requires BAB >= +1.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_DEFENSIVE_STANCE_UNIVERSAL_BAB1",
        domain="defensive_stance_universal_bab1",
        tier=SpecificityTier.SUBSYSTEM_DEFAULT,
        scope_fn=lambda ctx: int(ctx.get("bab", 0)) >= 1,
        value=True,
        citation="EitR (2021) p. 34 (Defensive Stance)",
        note="Any combatant with BAB +1 may use Defensive Stance without a feat.",
        source=src,
        is_third_party_optional=True,
    ))

    # 4. Dodge absorbs Mobility (+1 dodge AC, +5 vs movement AoOs, pp. 8, 15, 33)
    eng.register(ScopedRule(
        rule_id="EITR_DODGE_NO_FEAT_DEFAULT",
        domain="dodge_absorbs_mobility_aoo_ac",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=0,
        citation="EitR (2021) pp. 8, 15",
        note="No Dodge bonus without Dodge feat.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_DODGE_BASE_AC",
        domain="dodge_absorbs_mobility_aoo_ac",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("has_dodge", False)) and not bool(ctx.get("is_movement_aoo", False)),
        value=1,
        citation="EitR (2021) pp. 8, 15 (Dodge)",
        note="Dodge grants +1 dodge AC outside movement AoOs.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_DODGE_MOVEMENT_AOO_AC",
        domain="dodge_absorbs_mobility_aoo_ac",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("has_dodge", False)) and bool(ctx.get("is_movement_aoo", False)),
        value=5,
        citation="EitR (2021) pp. 8, 15 (Dodge)",
        note="Dodge absorbs Mobility and grants +5 dodge AC (+1 base +4 additional) vs movement AoOs.",
        source=src,
        is_third_party_optional=True,
    ))

    # 5. Finesse weapons Dex-to-CMB (disarm/sunder/trip) & Agile Combatant (all maneuvers, p. 5)
    eng.register(ScopedRule(
        rule_id="EITR_CMB_STR_DEFAULT",
        domain="finesse_weapons_dex_to_cmb",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="CRB p. 198",
        note="CMB uses Str by default unless wielding a finesse weapon (disarm/sunder/trip) or Agile Combatant.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_FINESSE_WEAPON_DEX_TO_CMB",
        domain="finesse_weapons_dex_to_cmb",
        tier=SpecificityTier.SUBSYSTEM_DEFAULT,
        scope_fn=lambda ctx: (
            bool(ctx.get("is_finesse_weapon", False))
            and str(ctx.get("maneuver", "")).strip().lower() in ("disarm", "sunder", "trip")
        ),
        value=True,
        citation="EitR (2021) p. 5 (Finesse Melee Weapons)",
        note="Finesse weapons allow Dex-to-CMB on disarm, sunder, and trip without Agile Combatant.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_AGILE_COMBATANT_DEX_TO_CMB",
        domain="finesse_weapons_dex_to_cmb",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: (
            bool(ctx.get("has_agile_combatant", False))
            and str(ctx.get("maneuver", "grapple")).strip().lower()
            in (
                "bull_rush", "grapple", "hamstring", "overrun",
                "disarm", "sunder", "trip", "dirty_trick", "steal", "reposition",
            )
        ),
        value=True,
        citation="EitR (2021) pp. 5, 7 (Agile Combatant)",
        note="Agile Combatant extends Dex-to-CMB to bull rush, grapple, hamstring, overrun, and all other maneuvers.",
        source=src,
        is_third_party_optional=True,
    ))

    # 6. Hamstring universal combat maneuver (p. 34, Powerful Maneuvers / Greater Hamstring)
    eng.register(ScopedRule(
        rule_id="EITR_HAMSTRING_UNIVERSAL_ALLOWED",
        domain="hamstring_maneuver",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=True,
        citation="EitR (2021) pp. 18, 24, 34 (Hamstring)",
        note="Universal maneuver; Powerful Maneuvers removes AoO and grants +2 CMB/CMD; Greater Hamstring adds +2 CMB and stops movement on AoO.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_HAMSTRING_IMMUNE_CRIT_OR_MAGICAL_FLIGHT",
        domain="hamstring_maneuver",
        tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
        scope_fn=lambda ctx: bool(ctx.get("target_crit_immune", False)) or bool(ctx.get("target_magical_flight", False)),
        value=False,
        citation="EitR (2021) p. 34 (Hamstring immunities)",
        note="Cannot hamstring creatures immune to critical hits or flying via magical flight.",
        source=src,
        is_third_party_optional=True,
    ))

    # 7. Weapon-group feat scoping (Fighter Weapon Training groups govern 13 combat feats)
    eng.register(ScopedRule(
        rule_id="EITR_SINGLE_WEAPON_FEAT_FALLBACK",
        domain="weapon_group_feat_scoping",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value="single_weapon",
        citation="CRB pp. 127, 136",
        note="Non-weapon-group feats remain scoped to a single weapon.",
        source=src,
        is_third_party_optional=True,
    ))
    eng.register(ScopedRule(
        rule_id="EITR_WEAPON_GROUP_FEAT_SCOPING",
        domain="weapon_group_feat_scoping",
        tier=SpecificityTier.SUBSYSTEM_DEFAULT,
        scope_fn=lambda ctx: (
            not ctx.get("feat_name")
            or str(ctx.get("feat_name", "")).strip().lower() in EITR_WEAPON_GROUP_FEATS
            or bool(ctx.get("is_weapon_group_feat", False))
        ),
        value="fighter_weapon_group",
        citation="EitR (2021) pp. 30, 35 (Weapon Groups)",
        note="Weapon Focus, Weapon Specialization, Improved Critical, and 10 related feats apply to Fighter Weapon Groups.",
        source=src,
        is_third_party_optional=True,
    ))

    return eng
