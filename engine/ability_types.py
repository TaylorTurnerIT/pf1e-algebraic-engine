"""Universal PF1e Ability-Type Rules Lattice (`engine/ability_types.py`).

Encodes the authoritative Core Rulebook *Table: Special Ability Types* (CRB p. 221)
plus CRB Ch. 8/9 Special Abilities, Paizo 2015 Spell-Like Ability Prerequisite FAQ,
Occult Adventures Psychic Magic & Kineticist rules, and Mythic Adventures
Amazing Initiative policies.

Integrates directly with Tier 0 Specific-Overrides-General precedence
(`engine/overrides.py`: `SpecificityTier`, `RuleOverrideEngine`, `AMBIGUOUS_GM_RULING`).

Note: `original_book_verified: false` (modeled from PRD/AoN-aligned PF1e rules).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import json
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple, Union

from engine.overrides import (
    RuleOverrideEngine,
    ScopedRule,
    SpecificityTier,
    build_pf1e_default_override_engine,
)

ORIGINAL_BOOK_VERIFIED: bool = False


class AbilityKind(str, Enum):
    """Canonical PF1e ability classifications."""

    SPELL_ARCANE = "spell_arcane"
    SPELL_DIVINE = "spell_divine"
    SPELL_PSYCHIC = "spell_psychic"
    SPELL_LIKE = "sp"
    SUPERNATURAL = "su"
    EXTRAORDINARY = "ex"
    NATURAL = "na"


SPELL_KINDS: FrozenSet[AbilityKind] = frozenset(
    {
        AbilityKind.SPELL_ARCANE,
        AbilityKind.SPELL_DIVINE,
        AbilityKind.SPELL_PSYCHIC,
    }
)

VALID_AMAZING_INITIATIVE_POLICIES: FrozenSet[str] = frozenset(
    {
        "block_spells_and_sla",
        "raw_spells_only",
    }
)

PROFILE_FIELDS: Tuple[str, ...] = (
    "is_magical",
    "provokes_aoo",
    "requires_concentration",
    "subject_to_sr",
    "subject_to_dispel",
    "suppressed_by_amf",
    "counterspellable",
    "can_counterspell",
    "has_verbal_somatic_components",
    "has_thought_emotion_components",
    "subject_to_asf",
    "blocked_by_silence",
    "blocked_by_fear_or_emotion",
    "accepts_standard_metamagic",
    "accepts_effect_feats",
    "satisfies_named_spell_prereq",
    "satisfies_category_spell_prereq",
    "legal_for_spell_combat",
)

ALL_INTERACTIONS: FrozenSet[str] = frozenset(PROFILE_FIELDS) | {"amazing_initiative"}


@dataclass(frozen=True)
class AbilityTypeProfile:
    """Authoritative PF1e base interaction matrix for one `AbilityKind`."""

    kind: AbilityKind
    is_magical: bool
    provokes_aoo: bool
    requires_concentration: bool
    subject_to_sr: bool
    subject_to_dispel: bool
    suppressed_by_amf: bool
    counterspellable: bool
    can_counterspell: bool
    has_verbal_somatic_components: bool
    has_thought_emotion_components: bool
    subject_to_asf: bool
    blocked_by_silence: bool
    blocked_by_fear_or_emotion: bool
    accepts_standard_metamagic: bool
    accepts_effect_feats: bool
    satisfies_named_spell_prereq: bool
    satisfies_category_spell_prereq: bool
    legal_for_spell_combat: bool

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["kind"] = self.kind.value
        return data


ABILITY_TYPE_PROFILES: Dict[AbilityKind, AbilityTypeProfile] = {
    AbilityKind.SPELL_ARCANE: AbilityTypeProfile(
        kind=AbilityKind.SPELL_ARCANE,
        is_magical=True,
        provokes_aoo=True,
        requires_concentration=True,
        subject_to_sr=True,
        subject_to_dispel=True,
        suppressed_by_amf=True,
        counterspellable=True,
        can_counterspell=True,
        has_verbal_somatic_components=True,
        has_thought_emotion_components=False,
        subject_to_asf=True,
        blocked_by_silence=True,
        blocked_by_fear_or_emotion=False,
        accepts_standard_metamagic=True,
        accepts_effect_feats=True,
        satisfies_named_spell_prereq=True,
        satisfies_category_spell_prereq=True,
        legal_for_spell_combat=True,
    ),
    AbilityKind.SPELL_DIVINE: AbilityTypeProfile(
        kind=AbilityKind.SPELL_DIVINE,
        is_magical=True,
        provokes_aoo=True,
        requires_concentration=True,
        subject_to_sr=True,
        subject_to_dispel=True,
        suppressed_by_amf=True,
        counterspellable=True,
        can_counterspell=True,
        has_verbal_somatic_components=True,
        has_thought_emotion_components=False,
        subject_to_asf=False,
        blocked_by_silence=True,
        blocked_by_fear_or_emotion=False,
        accepts_standard_metamagic=True,
        accepts_effect_feats=True,
        satisfies_named_spell_prereq=True,
        satisfies_category_spell_prereq=True,
        legal_for_spell_combat=False,
    ),
    AbilityKind.SPELL_PSYCHIC: AbilityTypeProfile(
        kind=AbilityKind.SPELL_PSYCHIC,
        is_magical=True,
        provokes_aoo=True,
        requires_concentration=True,
        subject_to_sr=True,
        subject_to_dispel=True,
        suppressed_by_amf=True,
        counterspellable=True,
        can_counterspell=True,
        has_verbal_somatic_components=False,
        has_thought_emotion_components=True,
        subject_to_asf=False,
        blocked_by_silence=False,
        blocked_by_fear_or_emotion=True,
        accepts_standard_metamagic=True,
        accepts_effect_feats=True,
        satisfies_named_spell_prereq=True,
        satisfies_category_spell_prereq=True,
        legal_for_spell_combat=False,
    ),
    AbilityKind.SPELL_LIKE: AbilityTypeProfile(
        kind=AbilityKind.SPELL_LIKE,
        is_magical=True,
        provokes_aoo=True,
        requires_concentration=True,
        subject_to_sr=True,
        subject_to_dispel=True,
        suppressed_by_amf=True,
        counterspellable=False,
        can_counterspell=False,
        has_verbal_somatic_components=False,
        has_thought_emotion_components=False,
        subject_to_asf=False,
        blocked_by_silence=False,
        blocked_by_fear_or_emotion=False,
        accepts_standard_metamagic=False,
        accepts_effect_feats=False,
        satisfies_named_spell_prereq=True,
        satisfies_category_spell_prereq=False,
        legal_for_spell_combat=False,
    ),
    AbilityKind.SUPERNATURAL: AbilityTypeProfile(
        kind=AbilityKind.SUPERNATURAL,
        is_magical=True,
        provokes_aoo=False,
        requires_concentration=False,
        subject_to_sr=False,
        subject_to_dispel=False,
        suppressed_by_amf=True,
        counterspellable=False,
        can_counterspell=False,
        has_verbal_somatic_components=False,
        has_thought_emotion_components=False,
        subject_to_asf=False,
        blocked_by_silence=False,
        blocked_by_fear_or_emotion=False,
        accepts_standard_metamagic=False,
        accepts_effect_feats=False,
        satisfies_named_spell_prereq=False,
        satisfies_category_spell_prereq=False,
        legal_for_spell_combat=False,
    ),
    AbilityKind.EXTRAORDINARY: AbilityTypeProfile(
        kind=AbilityKind.EXTRAORDINARY,
        is_magical=False,
        provokes_aoo=False,
        requires_concentration=False,
        subject_to_sr=False,
        subject_to_dispel=False,
        suppressed_by_amf=False,
        counterspellable=False,
        can_counterspell=False,
        has_verbal_somatic_components=False,
        has_thought_emotion_components=False,
        subject_to_asf=False,
        blocked_by_silence=False,
        blocked_by_fear_or_emotion=False,
        accepts_standard_metamagic=False,
        accepts_effect_feats=False,
        satisfies_named_spell_prereq=False,
        satisfies_category_spell_prereq=False,
        legal_for_spell_combat=False,
    ),
    AbilityKind.NATURAL: AbilityTypeProfile(
        kind=AbilityKind.NATURAL,
        is_magical=False,
        provokes_aoo=False,
        requires_concentration=False,
        subject_to_sr=False,
        subject_to_dispel=False,
        suppressed_by_amf=False,
        counterspellable=False,
        can_counterspell=False,
        has_verbal_somatic_components=False,
        has_thought_emotion_components=False,
        subject_to_asf=False,
        blocked_by_silence=False,
        blocked_by_fear_or_emotion=False,
        accepts_standard_metamagic=False,
        accepts_effect_feats=False,
        satisfies_named_spell_prereq=False,
        satisfies_category_spell_prereq=False,
        legal_for_spell_combat=False,
    ),
}

_KIND_CITATIONS: Dict[AbilityKind, str] = {
    AbilityKind.SPELL_ARCANE: "CRB pp. 206-221 (Arcane Spells & Table: Special Ability Types)",
    AbilityKind.SPELL_DIVINE: "CRB pp. 206-221 (Divine Spells & Table: Special Ability Types)",
    AbilityKind.SPELL_PSYCHIC: "Occult Adventures pp. 144-145 (Psychic Magic)",
    AbilityKind.SPELL_LIKE: "CRB pp. 221, 554-555; Paizo 2015 SLA Prerequisite FAQ",
    AbilityKind.SUPERNATURAL: "CRB pp. 221, 554-555 (Supernatural Abilities)",
    AbilityKind.EXTRAORDINARY: "CRB pp. 221, 554 (Extraordinary Abilities)",
    AbilityKind.NATURAL: "CRB p. 221 (Natural Abilities)",
}


def get_ability_type_profile(kind: Union[AbilityKind, str]) -> AbilityTypeProfile:
    """Return the immutable base `AbilityTypeProfile` for an `AbilityKind`."""
    coerced = AbilityKind(kind)
    return ABILITY_TYPE_PROFILES[coerced]


def _domain_for(interaction: str) -> str:
    return f"ability_interaction:{interaction}"


def build_ability_type_override_engine(
    base_engine: Optional[RuleOverrideEngine] = None,
) -> RuleOverrideEngine:
    """Register the PF1e ability-type lattice and canonical exceptions in Tier 0."""
    eng = base_engine if base_engine is not None else build_pf1e_default_override_engine()

    # 1. Core general defaults from ABILITY_TYPE_PROFILES
    for kind, profile in ABILITY_TYPE_PROFILES.items():
        base_citation = _KIND_CITATIONS[kind]
        for field_name in PROFILE_FIELDS:
            val = bool(getattr(profile, field_name))
            eng.register(
                ScopedRule(
                    rule_id=f"BASE_{kind.name}_{field_name.upper()}",
                    domain=_domain_for(field_name),
                    tier=SpecificityTier.CORE_GENERAL,
                    scope_fn=lambda ctx, k=kind.value: ctx.get("kind") == k,
                    value=val,
                    citation=base_citation,
                )
            )
        eng.register(
            ScopedRule(
                rule_id=f"CRB_ABILITY_{kind.name}_AMAZING_INITIATIVE",
                domain=_domain_for("amazing_initiative"),
                tier=SpecificityTier.CORE_GENERAL,
                scope_fn=lambda ctx, k=kind.value: ctx.get("kind") == k,
                value=True,
                citation="CRB p. 183 / Mythic Adventures p. 15",
            )
        )

    # 2. Amazing Initiative prohibition rules (Mythic Adventures p. 15)
    eng.register(
        ScopedRule(
            rule_id="MA_AMAZING_INITIATIVE_FORBIDS_SPELLS",
            domain=_domain_for("amazing_initiative"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: bool(ctx.get("is_spell", False)),
            value=False,
            citation="Mythic Adventures p. 15 (Amazing Initiative)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="PF1_POLICY_AMAZING_INITIATIVE_BLOCKS_SLA",
            domain=_domain_for("amazing_initiative"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and ctx.get("policy") == "block_spells_and_sla"
            ),
            value=False,
            citation="Mythic Adventures p. 15 + CRB p. 221 (Tightened SLA=Spell policy)",
        )
    )
    # Under raw_spells_only, register tied opposing rules at EXPLICIT_PROHIBITION_OR_ERRATA
    # so Tier 0 RuleOverrideEngine flags AMBIGUOUS_GM_RULING between RAW and RAI.
    eng.register(
        ScopedRule(
            rule_id="MA_AMAZING_INITIATIVE_RAW_ALLOWS_SLA",
            domain=_domain_for("amazing_initiative"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and ctx.get("policy") == "raw_spells_only"
            ),
            value=True,
            citation="Mythic Adventures p. 15 RAW ('cannot be used to cast a spell')",
            note="Literal RAW reading allows Spell-Like Abilities; flagged AMBIGUOUS_GM_RULING vs RAI.",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="PF1_RAI_AMAZING_INITIATIVE_BLOCKS_SLA",
            domain=_domain_for("amazing_initiative"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and ctx.get("policy") == "raw_spells_only"
            ),
            value=False,
            citation="CRB p. 221 / Paizo RAI (SLAs function like spells)",
            note="RAI conflicts with literal RAW on SLAs under Amazing Initiative.",
        )
    )

    # 3. Canonical PF1e class/archetype/feat exceptions
    eng.register(
        ScopedRule(
            rule_id="OA_PHYSICAL_KINETIC_BLAST_NO_SR",
            domain=_domain_for("subject_to_sr"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and "physical_kinetic_blast" in ctx.get("tags", ())
            ),
            value=False,
            citation="Occult Adventures p. 12 (Kinetic Blast: Physical blasts ignore SR)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_ENERGY_KINETIC_BLAST_ALLOWS_SR",
            domain=_domain_for("subject_to_sr"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and "energy_kinetic_blast" in ctx.get("tags", ())
            ),
            value=True,
            citation="Occult Adventures p. 12 (Kinetic Blast: Energy blasts allow SR)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="APG_SUMMONER_SLA_ACCEPTS_AUGMENT_SUMMONING",
            domain=_domain_for("accepts_effect_feats"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and "summoner_summon_monster_sla" in ctx.get("tags", ())
            ),
            value=True,
            citation="APG p. 57 + Paizo Summoner/Augment Summoning FAQ",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="FAQ_SUMMONER_SLA_NO_CATEGORY_PREREQ",
            domain=_domain_for("satisfies_category_spell_prereq"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_LIKE.value
                and "summoner_summon_monster_sla" in ctx.get("tags", ())
            ),
            value=False,
            citation="Paizo 2015 SLA Prerequisite FAQ",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UM_NON_MAGUS_SPELL_NO_SPELL_COMBAT",
            domain=_domain_for("legal_for_spell_combat"),
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: (
                bool(ctx.get("is_spell", False))
                and (
                    "non_magus_spell" in ctx.get("tags", ())
                    or ctx.get("is_magus_spell") is False
                )
            ),
            value=False,
            citation="Ultimate Magic p. 10 (Magus Spell Combat)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UM_SPELL_COMBAT_REQUIRES_STANDARD_ACTION",
            domain=_domain_for("legal_for_spell_combat"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                bool(ctx.get("is_spell", False))
                and ctx.get("casting_time") is not None
                and str(ctx.get("casting_time")).strip().lower() not in ("standard", "1_standard", "1 standard action")
            ),
            value=False,
            citation="Ultimate Magic p. 10 (Magus Spell Combat requires 1 standard action casting time)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UM_SPELL_COMBAT_REQUIRES_FREE_HAND",
            domain=_domain_for("legal_for_spell_combat"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                bool(ctx.get("is_spell", False))
                and (
                    ctx.get("has_free_hand") is False
                    or ctx.get("free_hand") is False
                    or "no_free_hand" in ctx.get("tags", ())
                )
            ),
            value=False,
            citation="Ultimate Magic p. 10 (Magus Spell Combat requires one free hand)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="UM_BROAD_STUDY_SPELL_COMBAT",
            domain=_domain_for("legal_for_spell_combat"),
            tier=SpecificityTier.ARCHETYPE_OVERRIDE,
            scope_fn=lambda ctx: (
                bool(ctx.get("is_spell", False))
                and bool(
                    {"broad_study", "broad_study_magus_arcana"} & set(ctx.get("tags", ()))
                )
            ),
            value=True,
            citation="Ultimate Magic p. 11 (Broad Study Magus Arcana)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_MINDBLADE_PSYCHIC_SPELL_COMBAT",
            domain=_domain_for("legal_for_spell_combat"),
            tier=SpecificityTier.ARCHETYPE_OVERRIDE,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_PSYCHIC.value
                and bool(
                    {"mindblade", "mindblade_psychic_spell_combat"}
                    & set(ctx.get("tags", ()))
                )
            ),
            value=True,
            citation="Occult Adventures (Mindblade Magus)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_SILENT_SPELL_IGNORES_SILENCE",
            domain=_domain_for("blocked_by_silence"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                bool(ctx.get("is_spell", False))
                and ("silent_spell" in ctx.get("tags", ()) or ctx.get("has_verbal") is False)
            ),
            value=False,
            citation="CRB p. 133 (Silent Spell)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_STILL_SPELL_IGNORES_ASF",
            domain=_domain_for("subject_to_asf"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                bool(ctx.get("is_spell", False))
                and ("still_spell" in ctx.get("tags", ()) or ctx.get("has_somatic") is False)
            ),
            value=False,
            citation="CRB pp. 83, 134 (Still Spell / no somatic component ignores ASF)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_SWIFT_IMMEDIATE_QUICKEN_NO_AOO",
            domain=_domain_for("provokes_aoo"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                (bool(ctx.get("is_spell", False)) or ctx.get("kind") == AbilityKind.SPELL_LIKE.value)
                and (
                    bool({"quicken_spell", "swift_action", "immediate_action"} & set(ctx.get("tags", ())))
                    or str(ctx.get("casting_time", "")).strip().lower() in ("swift", "immediate", "free")
                    or ctx.get("is_quickened") is True
                )
            ),
            value=False,
            citation="CRB p. 206 (Casting a swift, immediate, or quickened spell does not provoke AoO)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_AMF_EXEMPTS_INSTANTANEOUS_CONJURATION",
            domain=_domain_for("suppressed_by_amf"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                "instantaneous_conjuration" in ctx.get("tags", ())
                or ctx.get("is_instantaneous_conjuration") is True
            ),
            value=False,
            citation="CRB p. 244 (Instantaneous conjurations are unaffected by Antimagic Field)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_AMF_EXEMPTS_FORCE_AND_PRISMATIC_WALLS",
            domain=_domain_for("suppressed_by_amf"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                bool({"wall_of_force", "prismatic_wall", "prismatic_sphere"} & set(ctx.get("tags", ())))
                or str(ctx.get("spell_name", "")).strip().lower() in (
                    "wall of force",
                    "prismatic wall",
                    "prismatic sphere",
                )
            ),
            value=False,
            citation="CRB p. 244 (Wall of Force, Prismatic Wall, and Prismatic Sphere ignore Antimagic Field)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="CRB_AMF_EXEMPTS_ARTIFACTS_AND_DEITIES",
            domain=_domain_for("suppressed_by_amf"),
            tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
            scope_fn=lambda ctx: (
                bool({"artifact", "deity"} & set(ctx.get("tags", ())))
                or ctx.get("is_artifact") is True
                or ctx.get("is_artifact_or_deity") is True
            ),
            value=False,
            citation="CRB p. 244 (Artifacts and deities are unaffected by mortal Antimagic Field)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_NO_EMOTION_COMPONENT_IGNORES_FEAR",
            domain=_domain_for("blocked_by_fear_or_emotion"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_PSYCHIC.value
                and (
                    "no_emotion_component" in ctx.get("tags", ())
                    or ctx.get("has_emotion") is False
                )
            ),
            value=False,
            citation="Occult Adventures p. 144",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_HARMLESS_EMOTION_EXEMPTION",
            domain=_domain_for("blocked_by_fear_or_emotion"),
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_PSYCHIC.value
                and (
                    "harmless_emotion_effect" in ctx.get("tags", ())
                    or ctx.get("emotion_effect_harmless") is True
                )
            ),
            value=False,
            citation="Occult Adventures p. 144 (Harmless emotion effects do not block psychic emotion components)",
        )
    )
    # 4. Psychic Thought +10 Concentration DC penalty & Center Self exemption (OA p. 144)
    eng.register(
        ScopedRule(
            rule_id="CRB_DEFAULT_THOUGHT_CONC_PENALTY_0",
            domain="ability_interaction:psychic_thought_concentration_dc_delta",
            tier=SpecificityTier.CORE_GENERAL,
            scope_fn=lambda ctx: True,
            value=0,
            citation="CRB p. 206",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_PSYCHIC_THOUGHT_PLUS_10_CONC_DC",
            domain="ability_interaction:psychic_thought_concentration_dc_delta",
            tier=SpecificityTier.CLASS_FEATURE,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_PSYCHIC.value
                and ctx.get("has_thought", True) is not False
                and "no_thought_component" not in ctx.get("tags", ())
            ),
            value=10,
            citation="Occult Adventures p. 144 (Thought component increases concentration DC by +10)",
        )
    )
    eng.register(
        ScopedRule(
            rule_id="OA_PSYCHIC_CENTER_SELF_NEGATES_THOUGHT_PENALTY",
            domain="ability_interaction:psychic_thought_concentration_dc_delta",
            tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
            scope_fn=lambda ctx: (
                ctx.get("kind") == AbilityKind.SPELL_PSYCHIC.value
                and (
                    ctx.get("centered_self") is True
                    or "center_self" in ctx.get("tags", ())
                )
            ),
            value=0,
            citation="Occult Adventures p. 144 (Move action to center self removes +10 Thought concentration DC)",
        )
    )

    return eng


ABILITY_TYPE_OVERRIDE_ENGINE: RuleOverrideEngine = build_ability_type_override_engine()


@dataclass(frozen=True)
class AbilityInteractionResolution:
    """Resolved interaction outcome with Tier 0 precedence and ambiguity provenance."""

    kind: AbilityKind
    interaction: str
    value: bool
    status: str
    policy: str
    raw_vs_rai_ambiguous: bool
    winning_tier: SpecificityTier
    winning_rule_ids: Tuple[str, ...]
    overridden_rule_ids: Tuple[str, ...]
    citations: Tuple[str, ...]
    note: str = ""
    original_book_verified: bool = ORIGINAL_BOOK_VERIFIED

    def __bool__(self) -> bool:
        return self.value

    @property
    def allowed(self) -> bool:
        return self.value

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind.value,
            "interaction": self.interaction,
            "value": self.value,
            "status": self.status,
            "policy": self.policy,
            "raw_vs_rai_ambiguous": self.raw_vs_rai_ambiguous,
            "winning_tier": self.winning_tier.name,
            "winning_tier_rank": int(self.winning_tier),
            "winning_rule_ids": list(self.winning_rule_ids),
            "overridden_rule_ids": list(self.overridden_rule_ids),
            "citations": list(self.citations),
            "note": self.note,
            "original_book_verified": self.original_book_verified,
        }


SpecificOverridesInput = Union[
    None,
    str,
    ScopedRule[Any],
    Mapping[str, Any],
    Iterable[Union[str, ScopedRule[Any]]],
]


def _normalize_specific_overrides(
    specific_overrides: SpecificOverridesInput,
) -> Tuple[Tuple[str, ...], List[ScopedRule[Any]], Dict[str, Any]]:
    """Convert flexible `specific_overrides` input into `(tags, extra_rules, context_flags)`."""
    if specific_overrides is None:
        return (), [], {}

    tags: List[str] = []
    extra_rules: List[ScopedRule[Any]] = []
    ctx_flags: Dict[str, Any] = {}

    if isinstance(specific_overrides, str):
        tags.append(specific_overrides)
        return tuple(tags), extra_rules, ctx_flags

    if isinstance(specific_overrides, ScopedRule):
        extra_rules.append(specific_overrides)
        return (), extra_rules, ctx_flags

    if isinstance(specific_overrides, Mapping):
        raw_tier = specific_overrides.get("tier", SpecificityTier.SPECIFIC_ITEM_OR_TRAIT)
        override_tier = SpecificityTier(raw_tier)
        raw_citation = str(specific_overrides.get("citation", "Caller specific override"))

        raw_tags = specific_overrides.get("tags")
        if isinstance(raw_tags, str):
            tags.append(raw_tags)
        elif raw_tags is not None:
            tags.extend(str(t) for t in raw_tags)

        raw_rules = specific_overrides.get("extra_rules")
        if raw_rules is not None:
            for r in raw_rules:
                if not isinstance(r, ScopedRule):
                    raise TypeError(f"extra_rules entries must be ScopedRule, got {type(r).__name__}")
                extra_rules.append(r)

        for key, val in specific_overrides.items():
            if key in ("tags", "extra_rules", "tier", "citation"):
                continue
            if key in ALL_INTERACTIONS and isinstance(val, bool):
                extra_rules.append(
                    ScopedRule(
                        rule_id=f"SPECIFIC_OVERRIDE_{key.upper()}",
                        domain=_domain_for(key),
                        tier=override_tier,
                        scope_fn=lambda ctx: True,
                        value=val,
                        citation=raw_citation,
                    )
                )
            else:
                ctx_flags[key] = val
                if val is True and key in {
                    "physical_kinetic_blast",
                    "energy_kinetic_blast",
                    "summoner_summon_monster_sla",
                    "broad_study",
                    "broad_study_magus_arcana",
                    "mindblade",
                    "mindblade_psychic_spell_combat",
                    "non_magus_spell",
                    "no_free_hand",
                    "silent_spell",
                    "still_spell",
                    "quicken_spell",
                    "swift_action",
                    "immediate_action",
                    "instantaneous_conjuration",
                    "wall_of_force",
                    "prismatic_wall",
                    "prismatic_sphere",
                    "artifact",
                    "deity",
                    "no_emotion_component",
                    "harmless_emotion_effect",
                    "no_thought_component",
                    "center_self",
                }:
                    tags.append(key)

        return tuple(dict.fromkeys(tags)), extra_rules, ctx_flags

    if isinstance(specific_overrides, Iterable):
        for item in specific_overrides:
            if isinstance(item, str):
                tags.append(item)
            elif isinstance(item, ScopedRule):
                extra_rules.append(item)
            else:
                raise TypeError(
                    f"specific_overrides elements must be str or ScopedRule, got {type(item).__name__}"
                )
        return tuple(dict.fromkeys(tags)), extra_rules, ctx_flags

    raise TypeError(f"Unsupported specific_overrides type: {type(specific_overrides).__name__}")


def resolve_ability_interaction(
    kind: Union[AbilityKind, str],
    interaction: str,
    *,
    policy: str = "block_spells_and_sla",
    specific_overrides: SpecificOverridesInput = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> AbilityInteractionResolution:
    """Resolve one PF1e ability-type interaction via Tier 0 Specific-Overrides-General rules."""
    coerced_kind = AbilityKind(kind)
    norm_interaction = interaction.strip()
    if norm_interaction not in ALL_INTERACTIONS:
        raise ValueError(
            f"Unknown interaction {interaction!r}. Valid interactions: {sorted(ALL_INTERACTIONS)}"
        )
    if policy not in VALID_AMAZING_INITIATIVE_POLICIES:
        raise ValueError(
            f"Unknown policy {policy!r}. Valid policies: {sorted(VALID_AMAZING_INITIATIVE_POLICIES)}"
        )

    tags, extra_rules, ctx_flags = _normalize_specific_overrides(specific_overrides)
    context: Dict[str, Any] = {
        "kind": coerced_kind.value,
        "is_spell": coerced_kind in SPELL_KINDS,
        "policy": policy,
        "tags": tags,
    }
    context.update(ctx_flags)

    eng = override_engine if override_engine is not None else ABILITY_TYPE_OVERRIDE_ENGINE
    res = eng.resolve(_domain_for(norm_interaction), context, extra_rules=extra_rules or None)

    if res.status == "AMBIGUOUS_GM_RULING":
        if (
            norm_interaction == "amazing_initiative"
            and policy == "raw_spells_only"
            and coerced_kind == AbilityKind.SPELL_LIKE
        ):
            return AbilityInteractionResolution(
                kind=coerced_kind,
                interaction=norm_interaction,
                value=True,
                status="AMBIGUOUS_GM_RULING",
                policy=policy,
                raw_vs_rai_ambiguous=True,
                winning_tier=res.winning_tier or SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
                winning_rule_ids=res.winning_rule_ids,
                overridden_rule_ids=res.overridden_rule_ids,
                citations=res.citations,
                note=(
                    "Tier 0 AMBIGUOUS_GM_RULING: Mythic Adventures p. 15 RAW forbids spells "
                    "but does not explicitly name SLAs; RAI/tightened policy blocks SLAs."
                ),
            )
        return AbilityInteractionResolution(
            kind=coerced_kind,
            interaction=norm_interaction,
            value=False,
            status="AMBIGUOUS_GM_RULING",
            policy=policy,
            raw_vs_rai_ambiguous=False,
            winning_tier=res.winning_tier or SpecificityTier.CORE_GENERAL,
            winning_rule_ids=res.winning_rule_ids,
            overridden_rule_ids=res.overridden_rule_ids,
            citations=res.citations,
            note="Conflicting rules tied at highest SpecificityTier; conservative False fallback.",
        )

    if res.status != "RESOLVED" or res.value is None or res.winning_tier is None:
        raise RuntimeError(
            f"Unexpected Tier 0 resolution state {res.status!r} for {coerced_kind.value}/{norm_interaction}"
        )

    return AbilityInteractionResolution(
        kind=coerced_kind,
        interaction=norm_interaction,
        value=bool(res.value),
        status=res.status,
        policy=policy,
        raw_vs_rai_ambiguous=False,
        winning_tier=res.winning_tier,
        winning_rule_ids=res.winning_rule_ids,
        overridden_rule_ids=res.overridden_rule_ids,
        citations=res.citations,
    )


def resolve_psychic_thought_concentration_dc_delta(
    kind: Union[AbilityKind, str],
    *,
    has_thought: bool = True,
    centered_self: bool = False,
    specific_overrides: SpecificOverridesInput = None,
    override_engine: Optional[RuleOverrideEngine] = None,
) -> int:
    """Resolve Occult Adventures p. 144 Psychic Thought component +10 Concentration DC penalty."""
    coerced_kind = AbilityKind(kind)
    tags, extra_rules, ctx_flags = _normalize_specific_overrides(specific_overrides)
    context: Dict[str, Any] = {
        "kind": coerced_kind.value,
        "is_spell": coerced_kind in SPELL_KINDS,
        "has_thought": bool(has_thought),
        "centered_self": bool(centered_self),
        "tags": tags,
    }
    context.update(ctx_flags)
    eng = override_engine if override_engine is not None else ABILITY_TYPE_OVERRIDE_ENGINE
    res = eng.resolve(
        "ability_interaction:psychic_thought_concentration_dc_delta",
        context,
        extra_rules=extra_rules or None,
    )
    return int(res.value) if res.status == "RESOLVED" and res.value is not None else 0


def build_ability_type_matrix_payload() -> Dict[str, Any]:
    """Build the full JSON-serializable PF1e ability-type rules lattice payload."""
    profiles_out: Dict[str, Any] = {}
    for kind in AbilityKind:
        prof = ABILITY_TYPE_PROFILES[kind].to_dict()
        ai_tight = resolve_ability_interaction(
            kind, "amazing_initiative", policy="block_spells_and_sla"
        )
        ai_raw = resolve_ability_interaction(
            kind, "amazing_initiative", policy="raw_spells_only"
        )
        prof["amazing_initiative"] = {
            "block_spells_and_sla": {
                "value": ai_tight.value,
                "status": ai_tight.status,
                "raw_vs_rai_ambiguous": ai_tight.raw_vs_rai_ambiguous,
            },
            "raw_spells_only": {
                "value": ai_raw.value,
                "status": ai_raw.status,
                "raw_vs_rai_ambiguous": ai_raw.raw_vs_rai_ambiguous,
            },
        }
        prof["citation"] = _KIND_CITATIONS[kind]
        profiles_out[kind.value] = prof

    canonical_specs: Tuple[Tuple[str, AbilityKind, Tuple[str, ...]], ...] = (
        ("physical_kinetic_blast", AbilityKind.SPELL_LIKE, ("physical_kinetic_blast",)),
        ("energy_kinetic_blast", AbilityKind.SPELL_LIKE, ("energy_kinetic_blast",)),
        ("summoner_summon_monster_sla", AbilityKind.SPELL_LIKE, ("summoner_summon_monster_sla",)),
    )
    canonical_exceptions: Dict[str, Any] = {}
    for key, base_kind, tags in canonical_specs:
        resolved_props: Dict[str, Any] = {}
        overridden_props: Dict[str, Any] = {}
        for interaction in sorted(ALL_INTERACTIONS):
            r = resolve_ability_interaction(base_kind, interaction, specific_overrides=tags)
            resolved_props[interaction] = r.value
            if r.overridden_rule_ids:
                overridden_props[interaction] = r.to_dict()
        canonical_exceptions[key] = {
            "base_kind": base_kind.value,
            "tags": list(tags),
            "resolved_interactions": resolved_props,
            "tier0_overrides": overridden_props,
        }

    return {
        "schema_version": "pf1_ir_v1.ability_type_matrix.1.0",
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        "sources": [
            "Core Rulebook pp. 206-221 (Table: Special Ability Types, Ch. 8/9 Special Abilities)",
            "Core Rulebook pp. 554-555 (Special Abilities: Sp, Su, Ex, Na)",
            "Paizo 2015 Spell-Like Ability Prerequisite FAQ",
            "Occult Adventures pp. 12, 144-145 (Psychic Magic & Kineticist Blasts)",
            "Advanced Player's Guide p. 57 (Summoner Summon Monster SLA)",
            "Ultimate Magic pp. 10-11 (Magus Spell Combat & Broad Study)",
            "Mythic Adventures p. 15 (Amazing Initiative)",
        ],
        "policies": sorted(VALID_AMAZING_INITIATIVE_POLICIES),
        "ability_kinds": [k.value for k in AbilityKind],
        "interaction_fields": list(PROFILE_FIELDS) + ["amazing_initiative"],
        "profiles": profiles_out,
        "canonical_exceptions": canonical_exceptions,
    }


def export_ability_type_matrix(
    output_path: Optional[Union[str, Path]] = None,
) -> Path:
    """Write `ability_type_matrix.json` and return its `Path`."""
    target = (
        Path(output_path)
        if output_path is not None
        else Path(__file__).resolve().parent.parent / "dataset" / "pf1_ir_v1" / "ability_type_matrix.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_ability_type_matrix_payload()
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target


def verify_canonical_assertions() -> None:
    """Verify all CRB, Occult, FAQ, Mythic, and Tier 0 override invariants."""
    # 1. Core table invariants across all 7 AbilityKinds
    for kind in AbilityKind:
        prof = get_ability_type_profile(kind)
        is_spell = kind in SPELL_KINDS
        is_spell_or_sla = is_spell or kind == AbilityKind.SPELL_LIKE
        is_magic = is_spell_or_sla or kind == AbilityKind.SUPERNATURAL

        assert prof.is_magical is is_magic
        assert prof.suppressed_by_amf is is_magic
        assert prof.provokes_aoo is is_spell_or_sla
        assert prof.requires_concentration is is_spell_or_sla
        assert prof.subject_to_sr is is_spell_or_sla
        assert prof.subject_to_dispel is is_spell_or_sla
        assert prof.accepts_effect_feats is is_spell
        assert prof.satisfies_named_spell_prereq is is_spell_or_sla

        assert prof.counterspellable is is_spell
        assert prof.can_counterspell is is_spell
        assert prof.accepts_standard_metamagic is is_spell
        assert prof.satisfies_category_spell_prereq is is_spell

        assert prof.has_verbal_somatic_components is (
            kind in (AbilityKind.SPELL_ARCANE, AbilityKind.SPELL_DIVINE)
        )
        assert prof.blocked_by_silence is (
            kind in (AbilityKind.SPELL_ARCANE, AbilityKind.SPELL_DIVINE)
        )
        assert prof.has_thought_emotion_components is (kind == AbilityKind.SPELL_PSYCHIC)
        assert prof.blocked_by_fear_or_emotion is (kind == AbilityKind.SPELL_PSYCHIC)
        assert prof.subject_to_asf is (kind == AbilityKind.SPELL_ARCANE)
        assert prof.legal_for_spell_combat is (kind == AbilityKind.SPELL_ARCANE)

    # 2. Amazing Initiative policies
    for kind in AbilityKind:
        tight = resolve_ability_interaction(
            kind, "amazing_initiative", policy="block_spells_and_sla"
        )
        raw = resolve_ability_interaction(
            kind, "amazing_initiative", policy="raw_spells_only"
        )
        if kind in SPELL_KINDS:
            assert tight.value is False and tight.raw_vs_rai_ambiguous is False
            assert raw.value is False and raw.raw_vs_rai_ambiguous is False
        elif kind == AbilityKind.SPELL_LIKE:
            assert tight.value is False and tight.raw_vs_rai_ambiguous is False
            assert tight.status == "RESOLVED"
            assert raw.value is True and raw.raw_vs_rai_ambiguous is True
            assert raw.status == "AMBIGUOUS_GM_RULING"
        else:
            assert tight.value is True and tight.raw_vs_rai_ambiguous is False
            assert raw.value is True and raw.raw_vs_rai_ambiguous is False

    # 3. Canonical Tier 0 exceptions: Physical Kinetic Blast
    phys_sr = resolve_ability_interaction(
        AbilityKind.SPELL_LIKE, "subject_to_sr", specific_overrides=("physical_kinetic_blast",)
    )
    assert phys_sr.value is False
    assert phys_sr.winning_tier == SpecificityTier.CLASS_FEATURE
    assert "BASE_SPELL_LIKE_SUBJECT_TO_SR" in phys_sr.overridden_rule_ids
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_LIKE, "provokes_aoo", specific_overrides=("physical_kinetic_blast",)
        )
    ) is True
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_LIKE, "requires_concentration", specific_overrides=("physical_kinetic_blast",)
        )
    ) is True
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_LIKE, "suppressed_by_amf", specific_overrides=("physical_kinetic_blast",)
        )
    ) is True
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_LIKE, "counterspellable", specific_overrides=("physical_kinetic_blast",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_LIKE,
            "amazing_initiative",
            policy="block_spells_and_sla",
            specific_overrides=("physical_kinetic_blast",),
        )
    ) is False

    # 4. Energy Kinetic Blast
    energy_sr = resolve_ability_interaction(
        AbilityKind.SPELL_LIKE, "subject_to_sr", specific_overrides=("energy_kinetic_blast",)
    )
    assert energy_sr.value is True
    assert energy_sr.winning_tier == SpecificityTier.CLASS_FEATURE

    # 5. Summoner Summon Monster SLA (base SLA rejects Spell Focus / effect feats; Summoner exception overrides)
    base_sla_feats = resolve_ability_interaction(AbilityKind.SPELL_LIKE, "accepts_effect_feats")
    assert base_sla_feats.value is False
    sum_feats = resolve_ability_interaction(
        AbilityKind.SPELL_LIKE,
        "accepts_effect_feats",
        specific_overrides=("summoner_summon_monster_sla",),
    )
    sum_cat = resolve_ability_interaction(
        AbilityKind.SPELL_LIKE,
        "satisfies_category_spell_prereq",
        specific_overrides=("summoner_summon_monster_sla",),
    )
    sum_named = resolve_ability_interaction(
        AbilityKind.SPELL_LIKE,
        "satisfies_named_spell_prereq",
        specific_overrides=("summoner_summon_monster_sla",),
    )
    assert sum_feats.value is True
    assert "BASE_SPELL_LIKE_ACCEPTS_EFFECT_FEATS" in sum_feats.overridden_rule_ids
    assert sum_cat.value is False
    assert sum_named.value is True

    # 6. Spell Combat, ASF, AoO, AMF & Psychic component overrides
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "legal_for_spell_combat", specific_overrides=("non_magus_spell",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "legal_for_spell_combat", specific_overrides={"casting_time": "1_round"}
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "legal_for_spell_combat", specific_overrides={"has_free_hand": False}
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_DIVINE, "legal_for_spell_combat", specific_overrides=("broad_study",)
        )
    ) is True
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_PSYCHIC, "legal_for_spell_combat", specific_overrides=("mindblade",)
        )
    ) is True
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "blocked_by_silence", specific_overrides=("silent_spell",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "subject_to_asf", specific_overrides=("still_spell",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "subject_to_asf", specific_overrides={"has_somatic": False}
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "provokes_aoo", specific_overrides=("quicken_spell",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "provokes_aoo", specific_overrides={"casting_time": "swift"}
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "suppressed_by_amf", specific_overrides=("instantaneous_conjuration",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "suppressed_by_amf", specific_overrides={"spell_name": "Wall of Force"}
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_ARCANE, "suppressed_by_amf", specific_overrides=("artifact",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_PSYCHIC, "blocked_by_fear_or_emotion", specific_overrides=("no_emotion_component",)
        )
    ) is False
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SPELL_PSYCHIC, "blocked_by_fear_or_emotion", specific_overrides=("harmless_emotion_effect",)
        )
    ) is False
    assert resolve_psychic_thought_concentration_dc_delta(AbilityKind.SPELL_PSYCHIC) == 10
    assert resolve_psychic_thought_concentration_dc_delta(AbilityKind.SPELL_PSYCHIC, centered_self=True) == 0
    assert resolve_psychic_thought_concentration_dc_delta(AbilityKind.SPELL_ARCANE) == 0

    # 7. Dict-style override & custom ScopedRule
    assert bool(
        resolve_ability_interaction(
            AbilityKind.SUPERNATURAL, "subject_to_sr", specific_overrides={"subject_to_sr": True}
        )
    ) is True


def main() -> int:
    verify_canonical_assertions()
    out_path = export_ability_type_matrix()
    data = json.loads(out_path.read_text(encoding="utf-8"))
    assert data["original_book_verified"] is False
    assert len(data["profiles"]) == 7
    print(
        f"Verified PF1e Ability-Type Rules Lattice ({len(data['profiles'])} kinds x "
        f"{len(data['interaction_fields'])} interactions) -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
