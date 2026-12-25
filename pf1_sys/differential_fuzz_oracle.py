"""Track 2A: Continuous Multi-Family Algebraic Oracle Generator.

Streams deterministic, seed-reproducible NDJSON test vectors conforming to
`pf1e-next/tools/differential-fuzzer/protocol.ts`. Every ground-truth value
is computed by Track B's audited formal/combat engines rather than toy rules:

- `pf1_sys.z3_legality_prover` (`verify_build_z3`, `_compute_bab`, `_compute_saves`, `PF1Catalog`)
- `pf1_sys.export_foundry_oracle` (`_ability_mod`, `_extract_cloak_resistance`, `_extract_ring_deflection`, `_extract_amulet_na`)
- `engine.ability_types` (`AbilityKind`, `resolve_ability_interaction`)
- `engine.sim` (`_apply_damage_and_emit`)
- `engine.shadow_magic` (`SHADOW_SPELLS`, `evaluate_shadow_cast`, `effective_slot_level`)
- `engine.illusion_runtime` (`IllusionBoard`, `SensoryProfile`)
- `engine.maneuvers` (`resolve_combat_maneuver`)
- `engine.conditions` (`escalate_fear`, `escalate_fatigue`, `CONDITION_EFFECTS`)

Usage:
  PYTHONPATH=. .venv/bin/python pf1_sys/differential_fuzz_oracle.py --seed 42 --count 100
  PYTHONPATH=. .venv/bin/python pf1_sys/differential_fuzz_oracle.py --seed 42 --count 1000 --worker-id 0 --num-workers 4
  PYTHONPATH=. .venv/bin/python pf1_sys/differential_fuzz_oracle.py --seed 42 --minutes 0.5 --families derived_sheet,combat_spell
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import random
import sys
import time
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np

from engine.ability_types import AbilityKind, resolve_ability_interaction
from engine.conditions import escalate_fatigue, escalate_fear
from engine.illusion_runtime import IllusionBoard, SensoryProfile
from engine.maneuvers import resolve_combat_maneuver
from engine.occult_kineticist import (
    EMOTION_BLOCKING_CONDITIONS,
    KineticistState,
    PsychicCastContext,
    apply_nonlethal_healing,
    daily_burn_cap,
    elemental_overflow,
    infusion_specialization,
    internal_buffer_cap,
    max_burn_per_round,
    resolve_arcane_cast,
    resolve_kinetic_blast,
    resolve_psychic_cast,
    unhealable_burn_floor,
)
from engine.shadow_magic import (
    SHADOW_SPELLS,
    effective_slot_level,
    evaluate_shadow_cast,
)
from engine.sim import (
    _apply_damage_and_emit,
    compute_hit_damage,
    compute_vital_strike_extra_dice,
    is_crit_immune,
    resolve_crit_confirmation,
    resolve_live_polymorph_ac,
)
from engine.types import AttackSpec, BuffSpec, CreatureV2, SizeStackingLedger, UnitV2
from pf1_sys.export_foundry_oracle import (
    ABILITIES,
    _ability_mod as _raw_ability_mod,
    _extract_amulet_na,
    _extract_cloak_resistance,
    _extract_ring_deflection,
)


def _is_non_ability_score(score: Any) -> bool:
    """CRB p. 17 / Bestiary p. 298: Non-abilities are None, '-', '—', '–', or empty."""
    if score is None:
        return True
    if isinstance(score, str):
        return score.strip().lower() in ("", "-", "—", "–", "none", "null", "n/a")
    return False


def _ability_mod(score: Any) -> int:
    """CRB p. 17 / Bestiary p. 298: Non-abilities have a +0 modifier."""
    if _is_non_ability_score(score):
        return 0
    return _raw_ability_mod(int(score))
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    EquipmentClaim,
    MetamagicClaim,
    PF1Catalog,
    verify_build_z3,
)
from pf1_sys.z3_legality_prover import _compute_bab as _z3_compute_bab
from pf1_sys.z3_legality_prover import _compute_saves as _z3_compute_saves

SCHEMA_VERSION = "1.0.0"

ALL_CAPABILITY_PROFILES: Tuple[str, ...] = (
    "core_stats",
    "feats_dag",
    "archetypes",
    "amf_stacking",
    "combat_dr_er",
    "spells_metamagic",
    "swarms_regen",
    "arts_traits",
    "eitr_2021",
    "illusions_senses",
    "stateful_mutations",
    "wave_c7_unimplemented",
)

ALL_FAMILIES: Tuple[str, ...] = (
    "legality",
    "derived_sheet",
    "combat_spell",
    "stateful_mutation",
)

# Wave-18 opt-in extended RAW oracle families (kept separate from ALL_FAMILIES so default
# CLI calls and protocol.ts ORACLE_FAMILIES remain 100% backward compatible).
EXTENDED_FAMILIES: Tuple[str, ...] = (
    "concentration_psychic",
    "crit_and_immune",
    "polymorph_size_ladder",
    "kineticist_burn_overflow",
)

SUPPORTED_FAMILIES: Tuple[str, ...] = ALL_FAMILIES + EXTENDED_FAMILIES

# Exact capability profiles each family can emit (used by O7 --profiles pre-filtering).
FAMILY_POSSIBLE_PROFILES: Dict[str, Set[str]] = {
    "legality": {"core_stats", "feats_dag", "archetypes", "arts_traits", "eitr_2021", "spells_metamagic"},
    "derived_sheet": {"core_stats", "amf_stacking", "arts_traits"},
    "combat_spell": {"combat_dr_er", "swarms_regen", "spells_metamagic", "illusions_senses", "eitr_2021"},
    "stateful_mutation": {"amf_stacking", "stateful_mutations"},
    "concentration_psychic": {"spells_metamagic"},
    "crit_and_immune": {"combat_dr_er", "swarms_regen"},
    "polymorph_size_ladder": {"core_stats", "combat_dr_er", "amf_stacking"},
    "kineticist_burn_overflow": {"spells_metamagic", "stateful_mutations"},
}

# PF1e CRB p. 179 Table: Size Modifiers (AC/attack = sizeAcMod; CMB/CMD = sizeCmbMod)
SIZE_MODS: Dict[str, Tuple[int, int]] = {
    "Fine": (8, -8),
    "Diminutive": (4, -4),
    "Tiny": (2, -2),
    "Small": (1, -1),
    "Medium": (0, 0),
    "Large": (-1, 1),
    "Huge": (-2, 2),
    "Gargantuan": (-4, 4),
    "Colossal": (-8, 8),
}

# Stacking-exempt bonus types in PF1e (CRB p. 208).
# Note: Same-source non-stacking still applies, and "untyped" with the same abilitySource obeys Paizo FAQ 2015.
STACKING_BONUS_TYPES: Set[str] = {"dodge", "untyped", "circumstance", "racial"}

# CRB p. 179: Touch AC ignores armor, shield, and natural armor bonuses (and enhancement bonuses thereto).
TOUCH_AC_EXCLUDED_TYPES: Set[str] = {
    "armor",
    "armorenhancement",
    "armor_enhancement",
    "shield",
    "shieldenhancement",
    "shield_enhancement",
    "natural",
    "naturalarmor",
    "natural_armor",
    "naturalarmorenhancement",
    "natural_armor_enhancement",
}

# CRB p. 199: Exact 8 positive AC bonus types that apply to CMD (plus AC penalties, excluding size AC penalties).
CMD_POSITIVE_AC_TYPES: Set[str] = {
    "circumstance",
    "deflection",
    "dodge",
    "insight",
    "luck",
    "morale",
    "profane",
    "sacred",
}

# Base classes guaranteed to exist in PF1Catalog with clean progression
BASE_CLASSES: Tuple[str, ...] = (
    "class:fighter",
    "class:wizard",
    "class:druid",
    "class:cleric",
    "class:paladin",
    "class:barbarian",
    "class:rogue",
    "class:monk",
    "class:ranger",
    "class:bard",
    "class:alchemist",
    "class:sorcerer",
    "class:magus",
    "class:inquisitor",
    "class:swashbuckler",
    "class:oracle",
    "class:gunslinger",
    "class:summoner",
)

CLASS_ALIGNMENT_LEGAL: Dict[str, Tuple[str, ...]] = {
    "class:paladin": ("LG",),
    "class:antipaladin": ("CE",),
    "class:monk": ("LG", "LN", "LE"),
    "class:druid": ("LN", "NG", "N", "NE", "CN"),
    "class:barbarian": ("NG", "CG", "N", "CN", "NE", "CE"),
    "class:unchained_barbarian": ("NG", "CG", "N", "CN", "NE", "CE"),
    "class:unchained_monk": ("LG", "LN", "LE"),
}

CLASS_ALIGNMENT_ILLEGAL: Dict[str, Tuple[str, ...]] = {
    "class:paladin": ("CE", "CN", "NE", "CG", "N", "LN"),
    "class:monk": ("CG", "CN", "CE", "NG", "N", "NE"),
    "class:druid": ("LG", "LE", "CG", "CE"),
    "class:barbarian": ("LG", "LN", "LE"),
}

ABILITY_KIND_MAP: Dict[str, AbilityKind] = {
    "spell_arcane": AbilityKind.SPELL_ARCANE,
    "spell_divine": AbilityKind.SPELL_DIVINE,
    "spell_psychic": AbilityKind.SPELL_PSYCHIC,
    "sp": AbilityKind.SPELL_LIKE,
    "su": AbilityKind.SUPERNATURAL,
    "ex": AbilityKind.EXTRAORDINARY,
    "na": AbilityKind.NATURAL,
}

# Verified non-conflicting single archetypes in PF1Catalog (class_id, arch_name, min_safe_level)
SAFE_SINGLE_ARCHETYPES: Tuple[Tuple[str, str, int], ...] = (
    ("class:druid", "Cave Druid", 6),
    ("class:fighter", "Two-Handed Fighter", 1),
    ("class:fighter", "Mutation Warrior", 1),
    ("class:fighter", "Lore Warden", 1),
    ("class:fighter", "Archer", 1),
    ("class:barbarian", "Invulnerable Rager", 1),
    ("class:barbarian", "Urban Barbarian", 1),
    ("class:alchemist", "Grenadier", 1),
    ("class:alchemist", "Beastmorph", 1),
    ("class:alchemist", "Vivisectionist", 1),
    ("class:magus", "Kensai", 1),
    ("class:monk", "Zen Archer", 1),
    ("class:rogue", "Knife Master", 1),
    ("class:bard", "Archaeologist", 1),
    ("class:paladin", "Hospitaler", 1),
)

# Verified conflicting archetype pairs sharing replaces_features or alters_features in PF1Catalog
CONFLICTING_ARCHETYPE_PAIRS: Tuple[Tuple[str, str, str], ...] = (
    ("class:alchemist", "Grenadier", "Beastmorph"),
    ("class:bard", "Archaeologist", "Dirge Bard"),
    ("class:cleric", "Evangelist", "Ecclesitheurge"),
    ("class:fighter", "Mutation Warrior", "Two-Handed Fighter"),
    ("class:gunslinger", "Mysterious Stranger", "Pistolero"),
    ("class:inquisitor", "Sacred Huntsmaster", "Sanctified Slayer"),
    ("class:magus", "Kensai", "Bladebound"),
    ("class:monk", "Zen Archer", "Scaled Fist"),
    ("class:oracle", "Dual-Cursed Oracle", "Pei Zin Practitioner"),
    ("class:paladin", "Oath of Vengeance", "Hospitaler"),
    ("class:sorcerer", "Crossblooded", "Tattooed Sorcerer"),
    ("class:summoner", "Master Summoner", "Synthesist"),
)

# Core + non-core races verified in PF1Catalog
CORE_RACES: Tuple[str, ...] = ("Human", "Dwarf", "Elf", "Gnome", "Half-Elf", "Half-Orc", "Halfling")

SAFE_GENERAL_FEATS: Tuple[str, ...] = (
    "Toughness",
    "Improved Initiative",
    "Iron Will",
    "Lightning Reflexes",
    "Great Fortitude",
    "Alertness",
    "Skill Focus",
)

CORE_ALIGNMENTS: Tuple[str, ...] = ("LG", "NG", "CG", "LN", "N", "CN", "LE", "NE", "CE")

# Weapon materials and enchantment rules (CRB p. 154, Bestiary p. 299)
PHYSICAL_DAMAGE_TYPES: Tuple[str, ...] = ("slashing", "piercing", "bludgeoning")
ENERGY_DAMAGE_TYPES: Tuple[str, ...] = ("fire", "cold", "acid", "electricity", "sonic")
ALL_MATERIALS: Tuple[str, ...] = ("adamantine", "cold_iron", "silver", "mithral")
ALIGNMENT_MATERIALS: Tuple[str, ...] = ("good", "evil", "lawful", "chaotic")
# DR-bypass enchantments actually modeled in `_derive_effective_materials` (O4).
ENCHANTMENTS: Tuple[str, ...] = ("ghost_touch", "holy", "unholy", "axiomatic", "anarchic")
ENCHANTMENT_DR_BYPASS: Dict[str, Set[str]] = {
    "ghost_touch": {"ghost_touch", "magic"},
    "holy": {"good", "magic"},
    "unholy": {"evil", "magic"},
    "axiomatic": {"lawful", "magic"},
    "anarchic": {"chaotic", "magic"},
}


@dataclass
class OracleContext:
    """Cached catalog and pre-indexed lookup tables shared across all emitted cases."""

    catalog: PF1Catalog
    races_list: List[Dict[str, Any]]
    traits_by_cat: Dict[str, List[str]]
    arts_by_race: Dict[str, List[str]]
    available_base_classes: List[str]
    resolved_classes: Dict[str, Dict[str, Any]]

    @classmethod
    def build(cls) -> "OracleContext":
        cat = PF1Catalog()
        races_list: List[Dict[str, Any]] = []
        seen_races: Set[str] = set()
        for r in cat.races.values():
            nm = str(r.get("name") or "").strip()
            if nm and nm.lower() not in seen_races:
                seen_races.add(nm.lower())
                races_list.append(r)
        races_list.sort(key=lambda x: str(x.get("name") or ""))

        traits_by_cat: Dict[str, List[str]] = {}
        seen_traits: Set[str] = set()
        # Exclude hyphen/space slug-colliding pair ("Secret-Keeper" social vs "Secret Keeper" faith)
        # from random legal sampling so cross-repo differential fuzzing never emits a slug collision.
        ambiguous_trait_names = {"secret-keeper", "secret keeper"}
        for t in cat.traits.values():
            c = str(t.get("trait_category") or "").strip().lower()
            nm = str(t.get("name") or "").strip()
            if not c or not nm or "(" in nm or nm.lower() in ambiguous_trait_names:
                continue
            key = (c, nm.lower())
            if key in seen_traits:
                continue
            seen_traits.add(key)
            traits_by_cat.setdefault(c, []).append(nm)
        for lst in traits_by_cat.values():
            lst.sort()

        arts_by_race: Dict[str, List[str]] = {}
        seen_arts: Set[Tuple[str, str]] = set()
        for a in cat.alternate_racial_traits.values():
            r_nm = str(a.get("race") or "").strip().lower()
            nm = str(a.get("name") or "").strip()
            if not r_nm or not nm or nm.startswith("+2"):
                continue
            if (r_nm, nm.lower()) in seen_arts:
                continue
            seen_arts.add((r_nm, nm.lower()))
            arts_by_race.setdefault(r_nm, []).append(nm)
        for lst in arts_by_race.values():
            lst.sort()

        avail_classes = [c for c in BASE_CLASSES if c in cat.classes]
        return cls(
            catalog=cat,
            races_list=races_list,
            traits_by_cat=traits_by_cat,
            arts_by_race=arts_by_race,
            available_base_classes=avail_classes,
            resolved_classes=cat.classes,
        )


def _format_unsat_core(raw_core: Iterable[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    entries: List[Dict[str, Any]] = []
    axiom_ids: List[str] = []
    for entry in raw_core:
        ax = str(entry.get("axiom_id") or "")
        axiom_ids.append(ax)
        entries.append(
            {
                "axiom_id": ax,
                "detail": str(entry.get("detail") or ""),
                "source_book": entry.get("source_book"),
                "page_ref": entry.get("page_ref"),
                "lean_theorem": entry.get("lean_theorem"),
                "original_book_verified": False,
            }
        )
    return entries, axiom_ids


def _base_abilities_point_buy_safe(rng: random.Random, *, high_str: bool = False, high_dex: bool = False, high_wis: bool = False, high_int: bool = False) -> Dict[str, int]:
    """Generate a modest legal 20-point-buy-safe ability array before racial mods."""
    base = {ab: 10 for ab in ABILITIES}
    primary = rng.choice(ABILITIES)
    if high_str:
        primary = "str"
    elif high_dex:
        primary = "dex"
    elif high_wis:
        primary = "wis"
    elif high_int:
        primary = "int"
    # Valid 20-pt-buy shapes (cost <= 20)
    # 16 (10) + 14 (5) + 14 (5) + 10 + 10 + 10 = 20
    # 15 (7) + 14 (5) + 14 (5) + 12 (2) + 10 + 10 = 19
    # 14 (5) + 14 (5) + 14 (5) + 13 (3) + 12 (2) + 10 = 20
    pattern = rng.choice([(16, 14, 14, 10, 10, 10), (15, 14, 14, 12, 10, 10), (14, 14, 14, 13, 12, 10)])
    others = [ab for ab in ABILITIES if ab != primary]
    rng.shuffle(others)
    ordered = [primary] + others
    for ab, val in zip(ordered, pattern):
        base[ab] = val
    return base


def _expand_class_progression(class_levels: Dict[str, int], rng: random.Random) -> List[str]:
    prog: List[str] = []
    for cid, cnt in sorted(class_levels.items()):
        prog.extend([cid] * cnt)
    rng.shuffle(prog)
    return prog


def _pick_legal_alignment(class_levels: Dict[str, int], rng: random.Random) -> str:
    allowed: Set[str] = set(CORE_ALIGNMENTS)
    for cid, cnt in class_levels.items():
        if cnt > 0 and cid in CLASS_ALIGNMENT_LEGAL:
            allowed &= set(CLASS_ALIGNMENT_LEGAL[cid])
    if not allowed:
        return "N"
    return rng.choice(sorted(allowed))


def _pick_valid_traits(ctx: OracleContext, rng: random.Random, count: int = 2) -> List[str]:
    cats = [c for c in ("combat", "magic", "faith", "social") if ctx.traits_by_cat.get(c)]
    rng.shuffle(cats)
    picked: List[str] = []
    for c in cats[:count]:
        picked.append(rng.choice(ctx.traits_by_cat[c]))
    return picked


def _build_legality_wire_record(
    *,
    seed: int,
    case_id: str,
    subfamily: str,
    profiles: Sequence[str],
    spec: BuildSpec,
    z3_res: Dict[str, Any],
    mutation_kind: Optional[str] = None,
    mutation_description: Optional[str] = None,
    eitr_delta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    raw_core = z3_res.get("unsat_core") or []
    unsat_entries, unsat_ids = _format_unsat_core(raw_core)
    computed_saves = z3_res.get("computed_saves")
    saves_wire = (
        {sv: int(computed_saves[sv]) for sv in ("fort", "ref", "will")}
        if isinstance(computed_saves, dict)
        else None
    )
    computed_bab = z3_res.get("computed_bab")
    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "legality",
        "subfamily": subfamily,
        "profiles": list(profiles),
        "original_book_verified": False,
        "input": {
            "name": spec.name,
            "level": int(spec.level),
            "ruleset": "eitr_2021" if spec.use_elephant_in_the_room else "paizo_1pp",
            "useElephantInTheRoom": bool(spec.use_elephant_in_the_room),
            "useFractionalBonuses": bool(spec.use_fractional_bonuses),
            "classLevels": dict(sorted(spec.class_levels.items())),
            "classProgression": list(spec.class_progression or []),
            "race": spec.race,
            "alignment": spec.alignment or "N",
            "baseAbilities": {ab: int(spec.base_abilities.get(ab, 10)) for ab in ABILITIES},
            "archetypes": list(spec.archetypes),
            "traits": list(spec.traits),
            "alternateRacialTraits": list(spec.alternate_racial_traits),
            "feats": list(spec.feats),
            "pinnedFeatLevels": dict(sorted(spec.pinned_feat_levels.items())),
            "items": [
                {
                    "name": it.name,
                    "slot": it.slot,
                    "costGp": int(it.cost_gp),
                    "material": it.material,
                    "baseEnhancement": int(it.base_enhancement),
                }
                for it in spec.items
            ],
            "metamagicClaims": [
                {
                    "classId": mc.class_id,
                    "spellName": mc.spell_name,
                    "originalLevel": int(mc.original_level),
                    "metamagicFeats": list(mc.metamagic_feats),
                    "metamagicAdjustments": list(mc.metamagic_adjustments or []),
                    "reducerTotal": int(mc.reducer_total),
                    "claimedEffectiveSlot": int(mc.claimed_effective_slot or mc.original_level),
                    "rodUsed": mc.rod_used,
                }
                for mc in spec.metamagic_claims
            ],
            "mutationKind": mutation_kind,
            "mutationDescription": mutation_description,
        },
        "expected": {
            "z3Status": str(z3_res["status"]),
            "solver": str(z3_res.get("solver") or "z3"),
            "unsatCore": unsat_entries,
            "unsatAxiomIds": unsat_ids,
            "computedBab": int(computed_bab) if computed_bab is not None else None,
            "computedSaves": saves_wire,
            "eitrDelta": eitr_delta,
            "original_book_verified": False,
        },
    }


def _gen_legal_build_spec(ctx: OracleContext, rng: random.Random, case_id: str) -> Tuple[BuildSpec, str, List[str]]:
    """Construct a randomized candidate legal BuildSpec (verified downstream by Z3)."""
    mode = rng.choice(["single", "multiclass", "archetype", "eitr_legal", "cave_druid_l6_plus", "fighter_gwf"])
    use_eitr = (mode == "eitr_legal") or rng.random() < 0.25
    use_frac = rng.random() < 0.30
    archetypes: List[str] = []
    feats: List[str] = []
    pinned: Dict[str, int] = {}
    profiles: Set[str] = {"core_stats", "feats_dag"}
    if use_eitr:
        profiles.add("eitr_2021")

    if mode == "cave_druid_l6_plus":
        level = rng.randint(6, 16)
        class_levels = {"class:druid": level}
        archetypes = ["Cave Druid"]
        profiles.add("archetypes")
        base_ab = _base_abilities_point_buy_safe(rng, high_wis=True)
        feats = ["Natural Spell"]
        pinned = {"Natural Spell": 6 if level == 6 else rng.choice([7, 9, 11][: max(1, (level - 5) // 2)])}
        if pinned["Natural Spell"] > level:
            pinned["Natural Spell"] = 7 if level >= 7 else level
        # Only pin at odd general feat level <= level; Natural Spell at L7+ always legal
        if level == 6:
            feats = ["Toughness"]
            pinned = {}
        subfamily = "legal_archetype_cave_druid"
    elif mode == "fighter_gwf":
        level = rng.randint(8, 20)
        class_levels = {"class:fighter": level}
        base_ab = _base_abilities_point_buy_safe(rng, high_str=True)
        feats = ["Weapon Focus", "Greater Weapon Focus"]
        pinned = {"Weapon Focus": 1, "Greater Weapon Focus": 8}
        subfamily = "legal_fighter_gwf"
    elif mode == "archetype":
        cid, arch_nm, min_lvl = rng.choice(SAFE_SINGLE_ARCHETYPES)
        level = rng.randint(max(1, min_lvl), 16)
        class_levels = {cid: level}
        archetypes = [arch_nm]
        profiles.add("archetypes")
        base_ab = _base_abilities_point_buy_safe(rng, high_str=True)
        feats = [rng.choice(SAFE_GENERAL_FEATS)]
        subfamily = "legal_archetype"
    elif mode == "eitr_legal":
        level = rng.randint(1, 12)
        class_levels = {"class:fighter": level}
        base_ab = _base_abilities_point_buy_safe(rng, high_dex=True)
        # Legal in EitR 2021 without Point-Blank Shot!
        feats = ["Precise Shot"]
        pinned = {"Precise Shot": 1}
        subfamily = "legal_eitr_precise_shot"
    elif mode == "multiclass":
        c1, c2 = rng.sample(ctx.available_base_classes, 2)
        l1 = rng.randint(1, 10)
        l2 = rng.randint(1, min(10, 20 - l1))
        class_levels = {c1: l1, c2: l2}
        level = l1 + l2
        base_ab = _base_abilities_point_buy_safe(rng)
        feats = [rng.choice(SAFE_GENERAL_FEATS)]
        subfamily = "legal_multiclass"
    else:
        cid = rng.choice(ctx.available_base_classes)
        level = rng.randint(1, 20)
        class_levels = {cid: level}
        base_ab = _base_abilities_point_buy_safe(rng)
        n_feats = min(2, max(1, (level + 1) // 2))
        feats = rng.sample(SAFE_GENERAL_FEATS, n_feats)
        subfamily = "legal_single_class"

    alignment = _pick_legal_alignment(class_levels, rng)
    race = "Human" if rng.random() < 0.6 else rng.choice(CORE_RACES)
    traits = _pick_valid_traits(ctx, rng, count=rng.choice([0, 1, 2]))
    if traits:
        profiles.add("arts_traits")
    arts: List[str] = []
    if race.lower() in ctx.arts_by_race and rng.random() < 0.25:
        arts = [rng.choice(ctx.arts_by_race[race.lower()])]
        profiles.add("arts_traits")

    prog = _expand_class_progression(class_levels, rng)
    spec = BuildSpec(
        name=f"Legal_{case_id}",
        level=level,
        class_levels=class_levels,
        class_progression=prog,
        alignment=alignment,
        race=race,
        base_abilities=base_ab,
        archetypes=archetypes,
        traits=traits,
        alternate_racial_traits=arts,
        feats=feats,
        pinned_feat_levels=pinned,
        use_fractional_bonuses=use_frac,
        use_elephant_in_the_room=use_eitr,
    )
    return spec, subfamily, sorted(profiles)


def _gen_illegal_mutation(ctx: OracleContext, rng: random.Random, case_id: str) -> Tuple[BuildSpec, str, str, List[str], Optional[Dict[str, Any]]]:
    """Generate a targeted 1-step RAW-illegal BuildSpec mutation verified by Z3."""
    mut = rng.choice(
        [
            "missing_bab_power_attack",
            "missing_stat_prereq",
            "missing_feat_prereq_1pp_eitr_delta",
            "missing_class_level_gwf",
            "cave_druid_l5_wild_shape",
            "alchemist_extract_spell_prereq",
            "alignment_restriction",
            "double_same_category_trait",
            "conflicting_archetypes",
            "metamagic_over_9th",
            "metamagic_below_original",
            "missing_feat_prereq_rapid_shot",
        ]
    )
    profiles: Set[str] = {"core_stats", "feats_dag"}
    eitr_delta: Optional[Dict[str, Any]] = None

    if mut == "missing_bab_power_attack":
        cid = rng.choice(["class:wizard", "class:sorcerer"])
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=1,
            class_levels={cid: 1},
            class_progression=[cid],
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 12, "int": 16, "wis": 10, "cha": 10},
            feats=["Power Attack"],
            pinned_feat_levels={"Power Attack": 1},
        )
        desc = "Power Attack requires BAB +1, but Wizard/Sorcerer 1 has BAB +0."
    elif mut == "missing_stat_prereq":
        choice = rng.choice(["pa_str", "ce_int", "twf_dex"])
        if choice == "pa_str":
            spec = BuildSpec(
                name=f"Trap_{case_id}",
                level=1,
                class_levels={"class:fighter": 1},
                class_progression=["class:fighter"],
                alignment="N",
                race="Human",
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Power Attack"],
                pinned_feat_levels={"Power Attack": 1},
            )
            desc = "Power Attack requires Str 13, mutated to Str 10."
        elif choice == "ce_int":
            spec = BuildSpec(
                name=f"Trap_{case_id}",
                level=1,
                class_levels={"class:fighter": 1},
                class_progression=["class:fighter"],
                alignment="N",
                race="Human",
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Combat Expertise"],
                pinned_feat_levels={"Combat Expertise": 1},
                use_elephant_in_the_room=False,
            )
            desc = "Combat Expertise requires Int 13 in Paizo 1PP, mutated to Int 10."
        else:
            spec = BuildSpec(
                name=f"Trap_{case_id}",
                level=1,
                class_levels={"class:fighter": 1},
                class_progression=["class:fighter"],
                alignment="N",
                race="Human",
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Two-Weapon Fighting"],
                pinned_feat_levels={"Two-Weapon Fighting": 1},
            )
            desc = "Two-Weapon Fighting requires Dex 15, mutated to Dex 12."
    elif mut == "missing_feat_prereq_1pp_eitr_delta":
        profiles.add("eitr_2021")
        lvl = rng.randint(1, 6)
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=lvl,
            class_levels={"class:fighter": lvl},
            class_progression=["class:fighter"] * lvl,
            alignment="N",
            race="Human",
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Precise Shot"],
            pinned_feat_levels={"Precise Shot": 1},
            use_elephant_in_the_room=False,
        )
        eitr_spec = copy.deepcopy(spec)
        eitr_spec.use_elephant_in_the_room = True
        eitr_res = verify_build_z3(eitr_spec, ctx.catalog, check_lean=False)
        eitr_delta = {
            "eitrStatus": str(eitr_res["status"]),
            "paizo1ppStatus": "PROVEN_ILLEGAL_UNSAT",
            "differs": eitr_res["status"] == "PROVEN_LEGAL",
        }
        desc = "Precise Shot without Point-Blank Shot is illegal in Paizo 1PP (legal in EitR 2021)."
    elif mut == "missing_class_level_gwf":
        cid = rng.choice(["class:wizard", "class:rogue", "class:cleric"])
        lvl = rng.randint(8, 14)
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=lvl,
            class_levels={cid: lvl},
            class_progression=[cid] * lvl,
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 14, "wis": 14, "cha": 10},
            feats=["Weapon Focus", "Greater Weapon Focus"],
            pinned_feat_levels={"Weapon Focus": 3, "Greater Weapon Focus": 7},
        )
        desc = f"Greater Weapon Focus requires Fighter level 8th, mutated to {cid} {lvl}."
    elif mut == "cave_druid_l5_wild_shape":
        profiles.add("archetypes")
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=5,
            class_levels={"class:druid": 5},
            class_progression=["class:druid"] * 5,
            archetypes=["Cave Druid"],
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 8},
            feats=["Natural Spell"],
            pinned_feat_levels={"Natural Spell": 5},
        )
        desc = "Cave Druid delays Wild Shape from L4 to L6; Natural Spell at L5 is illegal."
    elif mut == "alchemist_extract_spell_prereq":
        profiles.add("spells_metamagic")
        lvl = rng.randint(3, 10)
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=lvl,
            class_levels={"class:alchemist": lvl},
            class_progression=["class:alchemist"] * lvl,
            alignment="N",
            race="Human",
            base_abilities={"str": 12, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
            feats=["Arcane Armor Training"],
            pinned_feat_levels={"Arcane Armor Training": 3},
        )
        desc = "Alchemist extracts do not satisfy caster-level / spellcasting prerequisites (Paizo FAQ 2013)."
    elif mut == "alignment_restriction":
        cid = rng.choice(sorted(CLASS_ALIGNMENT_ILLEGAL.keys()))
        bad_align = rng.choice(CLASS_ALIGNMENT_ILLEGAL[cid])
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=1,
            class_levels={cid: 1},
            class_progression=[cid],
            alignment=bad_align,
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 12, "cha": 14},
            feats=[],
        )
        desc = f"{cid} forbids alignment {bad_align}."
    elif mut == "double_same_category_trait":
        profiles.add("arts_traits")
        cat_name = rng.choice(["combat", "magic"])
        pool = ctx.traits_by_cat.get(cat_name, [])
        t1, t2 = rng.sample(pool, 2)
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=1,
            class_levels={"class:fighter": 1},
            class_progression=["class:fighter"],
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
            traits=[t1, t2],
        )
        desc = f"Two traits from the same category '{cat_name}': {t1}, {t2}."
    elif mut == "conflicting_archetypes":
        profiles.add("archetypes")
        cid, a1, a2 = rng.choice(CONFLICTING_ARCHETYPE_PAIRS)
        lvl = rng.randint(4, 12)
        align = _pick_legal_alignment({cid: lvl}, rng)
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=lvl,
            class_levels={cid: lvl},
            class_progression=[cid] * lvl,
            archetypes=[a1, a2],
            alignment=align,
            race="Human",
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 12, "wis": 12, "cha": 14},
        )
        desc = f"Archetypes '{a1}' and '{a2}' conflict on {cid} class features."
    elif mut == "metamagic_over_9th":
        profiles.add("spells_metamagic")
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=12,
            class_levels={"class:wizard": 12},
            class_progression=["class:wizard"] * 12,
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
                    metamagic_adjustments=[2, 3, 4],
                    reducer_total=0,
                    claimed_effective_slot=12,
                )
            ],
        )
        desc = "Fireball + Empower + Maximize + Quicken = 12th slot exceeds 9th-level cap."
    elif mut == "metamagic_below_original":
        profiles.add("spells_metamagic")
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=12,
            class_levels={"class:wizard": 12},
            class_progression=["class:wizard"] * 12,
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            traits=["Magical Lineage", "Wayang Spellhunter"],
            feats=["Still Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Still Spell"],
                    metamagic_adjustments=[1],
                    reducer_total=2,
                    claimed_effective_slot=2,
                )
            ],
        )
        desc = "Metamagic reducers cannot drop Fireball below its original 3rd-level slot."
    else:
        spec = BuildSpec(
            name=f"Trap_{case_id}",
            level=3,
            class_levels={"class:fighter": 3},
            class_progression=["class:fighter"] * 3,
            alignment="N",
            race="Human",
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Rapid Shot"],
            pinned_feat_levels={"Rapid Shot": 1},
            use_elephant_in_the_room=False,
        )
        desc = "Rapid Shot requires Point-Blank Shot, which is missing."

    return spec, mut, desc, sorted(profiles), eitr_delta


def generate_legality_case(ctx: OracleContext, seed: int, case_id: str, rng: random.Random) -> Dict[str, Any]:
    want_illegal = rng.random() < 0.50
    for attempt in range(16):
        if want_illegal:
            spec, mut, desc, profiles, eitr_delta = _gen_illegal_mutation(ctx, rng, case_id)
            res = verify_build_z3(spec, ctx.catalog, check_lean=False)
            if res.get("status") == "PROVEN_ILLEGAL_UNSAT" and (res.get("unsat_core") or []):
                return _build_legality_wire_record(
                    seed=seed,
                    case_id=case_id,
                    subfamily=mut,
                    profiles=profiles,
                    spec=spec,
                    z3_res=res,
                    mutation_kind=mut,
                    mutation_description=desc,
                    eitr_delta=eitr_delta,
                )
        else:
            spec, subfamily, profiles = _gen_legal_build_spec(ctx, rng, case_id)
            res = verify_build_z3(spec, ctx.catalog, check_lean=False)
            if res.get("status") == "PROVEN_LEGAL":
                return _build_legality_wire_record(
                    seed=seed,
                    case_id=case_id,
                    subfamily=subfamily,
                    profiles=profiles,
                    spec=spec,
                    z3_res=res,
                )
    # Deterministic guaranteed legal fallback (Fighter 1 Human)
    fallback = BuildSpec(
        name=f"LegalFallback_{case_id}",
        level=1,
        class_levels={"class:fighter": 1},
        class_progression=["class:fighter"],
        alignment="N",
        race="Human",
        base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 8},
        feats=["Toughness"],
    )
    res = verify_build_z3(fallback, ctx.catalog, check_lean=False)
    return _build_legality_wire_record(
        seed=seed,
        case_id=case_id,
        subfamily="legal_single_class",
        profiles=["core_stats", "feats_dag"],
        spec=fallback,
        z3_res=res,
    )


def _resolve_bonus_ledger(
    entries: Sequence[Dict[str, Any]],
    *,
    non_abilities: Optional[Set[str]] = None,
) -> Dict[str, int]:
    """Resolve PF1e typed bonus non-stacking, same-source non-stacking across ALL bonus types (CRB p. 208),
    +5 inherent bonus cap (CRB p. 208), non-ability zeroing (Bestiary p. 298), and Paizo FAQ 2013/2015
    same-ability untyped rule."""
    # Per target:
    # - Non-ability entries (value None/'—', explicit non-ability abilityScore, or target/abilitySource in non_abilities) -> 0
    # - CRB p. 208: bonuses or penalties from the SAME source never stack across ANY bonus types
    #   (keep best positive / worst penalty per source)
    # - CRB p. 208: inherent bonuses cap at +5
    # - penalties from distinct sources sum
    # - dodge/circumstance/racial/untyped (distinct sources, without duplicate abilitySource) sum
    # - FAQ 2013/2015: untyped bonuses with the same abilitySource take max
    # - all other typed bonuses take max per bonusType
    non_ab_set = {str(a).strip().lower() for a in (non_abilities or ())}
    by_target: Dict[str, List[Dict[str, Any]]] = {}
    for e in entries:
        by_target.setdefault(str(e["target"]), []).append(e)

    totals: Dict[str, int] = {}
    for target, items in by_target.items():
        if target.strip().lower() in non_ab_set:
            totals[target] = 0
            continue
        dedup_pos: Dict[str, Dict[str, Any]] = {}
        dedup_pen: Dict[str, int] = {}
        for idx, e in enumerate(items):
            raw_val = e.get("value")
            if _is_non_ability_score(raw_val):
                continue
            if "abilityScore" in e and _is_non_ability_score(e.get("abilityScore")):
                continue
            ab_src_raw = e.get("abilitySource")
            if ab_src_raw and str(ab_src_raw).strip().lower() in non_ab_set:
                continue
            val = int(raw_val)
            btype = str(e["bonusType"]).strip().lower()
            if btype == "inherent" and val > 5:
                val = 5
            raw_src = e.get("source")
            src_key = str(raw_src).strip().lower() if raw_src else f"__anon_{idx}"
            if btype == "penalty" or val < 0:
                if src_key not in dedup_pen or val < dedup_pen[src_key]:
                    dedup_pen[src_key] = val
                continue
            # Same-source collapse across ALL bonus types (CRB p. 208)
            norm_e = e if val == int(raw_val) else {**e, "value": val}
            prev = dedup_pos.get(src_key)
            if prev is None:
                dedup_pos[src_key] = norm_e
            else:
                prev_val = int(prev["value"])
                prev_bt = str(prev["bonusType"]).strip().lower()
                if val > prev_val or (
                    val == prev_val
                    and btype in STACKING_BONUS_TYPES
                    and prev_bt not in STACKING_BONUS_TYPES
                ):
                    dedup_pos[src_key] = norm_e

        typed_max: Dict[str, int] = {}
        ability_untyped_max: Dict[str, int] = {}
        free_sum = 0
        for e in dedup_pos.values():
            val = int(e["value"])
            btype = str(e["bonusType"]).strip().lower()
            ab_src = e.get("abilitySource")
            if ab_src and btype == "untyped":
                ab_key = str(ab_src).strip().lower()
                if val > ability_untyped_max.get(ab_key, 0):
                    ability_untyped_max[ab_key] = val
            elif btype in STACKING_BONUS_TYPES:
                free_sum += val
            else:
                if btype == "inherent":
                    val = min(5, val)
                if val > typed_max.get(btype, 0):
                    typed_max[btype] = val
        totals[target] = sum(typed_max.values()) + sum(ability_untyped_max.values()) + free_sum + sum(dedup_pen.values())
    return totals


def _filter_touch_ac_entries(entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """CRB p. 179: Touch AC excludes armor, shield, natural armor, and armor/shield/natural armor enhancements."""
    out: List[Dict[str, Any]] = []
    for e in entries:
        if e["target"] != "ac":
            continue
        bt = str(e["bonusType"]).strip().lower()
        if bt in TOUCH_AC_EXCLUDED_TYPES:
            continue
        if bt == "enhancement":
            # Exclude enhancement bonuses specifically tied to armor, shield, or natural armor; keep generic enhancement.
            src_l = str(e.get("source") or "").strip().lower()
            sub_l = str(e.get("subtarget") or e.get("appliesTo") or "").strip().lower()
            if any(k in src_l or k in sub_l for k in ("armor", "shield", "natural", "amulet", "barkskin")):
                continue
        out.append(e)
    return out


def _filter_cmd_ac_entries(entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """CRB p. 199: CMD adds strict 8 AC bonus types + AC penalties, EXCLUDING size AC penalties."""
    return [
        e
        for e in entries
        if e["target"] == "ac"
        and str(e["bonusType"]).strip().lower() != "size"
        and (
            (not _is_non_ability_score(e.get("value")) and int(e["value"]) < 0)
            or str(e["bonusType"]).strip().lower() == "penalty"
            or str(e["bonusType"]).strip().lower() in CMD_POSITIVE_AC_TYPES
        )
    ]


def _is_suppressed_in_amf(ability_kind_wire: str) -> bool:
    kind = ABILITY_KIND_MAP[ability_kind_wire]
    return bool(resolve_ability_interaction(kind, "suppressed_by_amf").value)


def generate_derived_sheet_case(ctx: OracleContext, seed: int, case_id: str, rng: random.Random) -> Dict[str, Any]:
    level = rng.randint(1, 20)
    n_classes = 1 if rng.random() < 0.55 else rng.randint(2, 3)
    n_classes = min(n_classes, level, len(ctx.available_base_classes))
    chosen_classes = rng.sample(ctx.available_base_classes, n_classes)
    class_levels: Dict[str, int] = {}
    remaining = level
    for i, cid in enumerate(chosen_classes):
        if i == n_classes - 1:
            class_levels[cid] = remaining
        else:
            take = rng.randint(1, remaining - (n_classes - i - 1))
            class_levels[cid] = take
            remaining -= take
    use_fractional = rng.random() < 0.45

    race_doc = rng.choice(ctx.races_list)
    race_name = str(race_doc.get("name") or "Human")
    size = str(race_doc.get("size") or "Medium")
    # Sample Tiny/Diminutive/Fine sizes (15%) to fuzz-test CRB p. 198 Dex-for-CMB on small creatures
    if rng.random() < 0.15:
        size = rng.choice(["Tiny", "Diminutive", "Fine"])
    if size not in SIZE_MODS:
        size = "Medium"
    size_ac_mod, size_cmb_mod = SIZE_MODS[size]

    base_abilities = _base_abilities_point_buy_safe(rng)
    racial_mods: Dict[str, int] = {
        str(k).lower(): int(v)
        for k, v in (race_doc.get("ability_mods") or {}).items()
        if str(k).lower() in ABILITIES
    }
    if race_doc.get("flexible_ability_plus2"):
        flex_ab = rng.choice(ABILITIES)
        racial_mods[flex_ab] = racial_mods.get(flex_ab, 0) + 2

    in_amf = rng.random() < 0.40

    level_up_bumps: Dict[str, str] = {}
    for bump_lvl in range(4, level + 1, 4):
        level_up_bumps[str(bump_lvl)] = rng.choice(ABILITIES)

    gear_ab: Dict[str, int] = {}
    if level >= 4 and rng.random() < 0.75:
        belt_ab = rng.choice(("str", "dex", "con"))
        gear_ab[belt_ab] = rng.choice((2, 4, 6)) if level >= 12 else (rng.choice((2, 4)) if level >= 8 else 2)
    if level >= 4 and rng.random() < 0.65:
        head_ab = rng.choice(("int", "wis", "cha"))
        gear_ab[head_ab] = rng.choice((2, 4, 6)) if level >= 12 else (rng.choice((2, 4)) if level >= 8 else 2)

    inherent: Dict[str, int] = {}
    if level >= 14 and rng.random() < 0.4:
        inherent[rng.choice(ABILITIES)] = rng.randint(1, 5)

    # Pre-gear and final ability scores.
    # Under AMF (O2), magical enhancement gear (belts/headbands) is suppressed; inherent bonuses are instantaneous and remain active.
    pre_gear = dict(base_abilities)
    for ab, val in racial_mods.items():
        pre_gear[ab] += val
    for ab in level_up_bumps.values():
        pre_gear[ab] += 1

    final_ab = dict(pre_gear)
    if not in_amf:
        for ab, val in gear_ab.items():
            final_ab[ab] += val
    for ab, val in inherent.items():
        final_ab[ab] += val

    ab_mods = {ab: _ability_mod(final_ab[ab]) for ab in ABILITIES}

    # Gear items parsed via export_foundry_oracle audited extractors
    items: List[Dict[str, Any]] = []
    cloak_val = rng.choice((0, 1, 2, 3, 4, 5)) if level >= 3 else 0
    if cloak_val > 0:
        items.append({"name": f"Cloak of Resistance +{cloak_val}", "slot": "shoulders", "enhancementBonus": cloak_val})
    ring_val = rng.choice((0, 1, 2, 3, 4, 5)) if level >= 3 else 0
    if ring_val > 0:
        items.append({"name": f"Ring of Protection +{ring_val}", "slot": "ring", "enhancementBonus": ring_val})
    amulet_val = rng.choice((0, 1, 2, 3, 4, 5)) if level >= 3 else 0
    if amulet_val > 0:
        items.append({"name": f"Amulet of Natural Armor +{amulet_val}", "slot": "neck", "enhancementBonus": amulet_val})

    # Optional armor/shield
    armor_bonus, armor_max_dex = rng.choice([(0, None), (4, 4), (6, 3), (9, 1)])
    shield_bonus = rng.choice([0, 2, 4])
    if armor_bonus > 0:
        items.append({"name": f"Armor +{armor_bonus}", "slot": "armor", "armorBonus": armor_bonus, "maxDex": armor_max_dex})
    if shield_bonus > 0:
        items.append({"name": f"Shield +{shield_bonus}", "slot": "shield", "shieldBonus": shield_bonus})

    # Delegate BAB & base saves to z3_legality_prover audited calculators
    bab = int(_z3_compute_bab(class_levels, ctx.resolved_classes, use_fractional, ctx.catalog.fractional_rule))
    base_saves_raw = _z3_compute_saves(class_levels, ctx.resolved_classes, use_fractional, ctx.catalog.fractional_rule)
    base_saves = {sv: int(base_saves_raw[sv]) for sv in ("fort", "ref", "will")}

    # Cloak / Ring / Amulet extraction via export_foundry_oracle helpers
    cloak_res = _extract_cloak_resistance(items)
    ring_def = _extract_ring_deflection(items)
    amulet_na = _extract_amulet_na(items)

    traits = _pick_valid_traits(ctx, rng, count=rng.choice([0, 1, 2]))
    if rng.random() < 0.2 and "Indomitable Faith" not in traits:
        traits.append("Indomitable Faith")
    arts: List[str] = []
    if rng.random() < 0.15:
        arts.append("Sacred Tattoo")
    traits_l = {t.lower() for t in traits}
    arts_l = {a.lower() for a in arts}

    paladin_lvl = int(class_levels.get("class:paladin", 0))
    # Paladin Divine Grace is (Su) -> suppressed inside AMF (O2).
    divine_grace = 0 if in_amf else (max(0, ab_mods["cha"]) if paladin_lvl >= 2 else 0)
    indomitable_faith = 1 if "indomitable faith" in traits_l else 0
    luck_saves = (2 if "fate's favored" in traits_l else 1) if "sacred tattoo" in arts_l else 0

    # Conflicting same-type bonuses + stacking dodge + FAQ 2015 duplicate ability untyped
    bonuses: List[Dict[str, Any]] = []
    if ring_def > 0 and rng.random() < 0.7:
        bonuses.append({"target": "ac", "source": "gear:ring", "bonusType": "deflection", "value": ring_def, "abilitySource": None, "abilityDerivation": None, "abilityKind": "su"})
        bonuses.append({"target": "ac", "source": "spell:shield_of_faith", "bonusType": "deflection", "value": rng.randint(2, 5), "abilitySource": None, "abilityDerivation": None, "abilityKind": "spell_divine"})
    if rng.random() < 0.6:
        bonuses.append({"target": "ac", "source": "feat:dodge", "bonusType": "dodge", "value": 1, "abilitySource": None, "abilityDerivation": None, "abilityKind": "ex"})
        bonuses.append({"target": "ac", "source": "spell:haste", "bonusType": "dodge", "value": 1, "abilitySource": None, "abilityDerivation": None, "abilityKind": "spell_arcane"})
    if rng.random() < 0.5:
        ab_dup = rng.choice(["cha", "wis"])
        v = max(1, ab_mods[ab_dup])
        bonuses.append({"target": "ac", "source": "class:ability_a", "bonusType": "untyped", "value": v, "abilitySource": ab_dup, "abilityDerivation": "untypedAbilityMod", "abilityKind": "su"})
        bonuses.append({"target": "ac", "source": "class:ability_b", "bonusType": "untyped", "value": v, "abilitySource": ab_dup, "abilityDerivation": "untypedAbilityMod", "abilityKind": "su"})

    # Active (Ex)/(Su)/(Sp)/spell buffs tested against engine.ability_types AMF matrix
    buff_pool = [
        ("Rage (Ex)", "ex", "will", "morale", 2),
        ("Defensive Stance (Ex)", "ex", "ac", "dodge", 2),
        ("Natural Toughness (Na)", "na", "ac", "natural", 2),
        ("Barkskin (Su)", "su", "ac", "naturalArmorEnhancement", 3),
        ("Mage Armor (Spell)", "spell_arcane", "ac", "armor", 4),
        ("Heroism (Sp)", "sp", "will", "morale", 2),
        ("Shield of Faith (Divine)", "spell_divine", "ac", "deflection", 3),
        ("Intellect Fortress (Psychic)", "spell_psychic", "will", "resistance", 2),
    ]
    chosen_buffs = rng.sample(buff_pool, rng.randint(2, 4))
    active_buffs: List[Dict[str, Any]] = []
    active_buff_statuses: List[Dict[str, Any]] = []
    suppressed_count = 0
    survived_count = 0
    effective_entries: List[Dict[str, Any]] = []

    for e in bonuses:
        ak = str(e.get("abilityKind") or "ex")
        if in_amf and _is_suppressed_in_amf(ak):
            continue
        effective_entries.append(e)

    for nm, ak, tgt, bt, val in chosen_buffs:
        sup = _is_suppressed_in_amf(ak)
        is_active = not (in_amf and sup)
        if in_amf:
            if sup:
                suppressed_count += 1
            else:
                survived_count += 1
        active_buffs.append(
            {"name": nm, "abilityKind": ak, "target": tgt, "bonusType": bt, "value": val, "abilitySource": None}
        )
        active_buff_statuses.append(
            {"name": nm, "abilityKind": ak, "suppressedByAmf": sup, "active": is_active}
        )
        if is_active:
            effective_entries.append(
                {"target": tgt, "source": f"buff:{nm}", "bonusType": bt, "value": val, "abilitySource": None}
            )

    # Fold baseline gear bonuses into ledger so conflicts resolve strictly via max
    if amulet_na > 0 and not (in_amf and _is_suppressed_in_amf("su")):
        effective_entries.append({"target": "ac", "source": "gear:amulet", "bonusType": "naturalArmorEnhancement", "value": amulet_na, "abilitySource": None})
    if armor_bonus > 0:
        effective_entries.append({"target": "ac", "source": "gear:armor", "bonusType": "armor", "value": armor_bonus, "abilitySource": None})
    if shield_bonus > 0:
        effective_entries.append({"target": "ac", "source": "gear:shield", "bonusType": "shield", "value": shield_bonus, "abilitySource": None})
    if ring_def > 0 and not (in_amf and _is_suppressed_in_amf("su")):
        effective_entries.append({"target": "ac", "source": "gear:ring_base", "bonusType": "deflection", "value": ring_def, "abilitySource": None})
    if cloak_res > 0 and not (in_amf and _is_suppressed_in_amf("su")):
        for sv in ("fort", "ref", "will"):
            effective_entries.append({"target": sv, "source": "gear:cloak", "bonusType": "resistance", "value": cloak_res, "abilitySource": None})
    if luck_saves > 0:
        for sv in ("fort", "ref", "will"):
            effective_entries.append({"target": sv, "source": "art:sacred_tattoo", "bonusType": "luck", "value": luck_saves, "abilitySource": None})
    if indomitable_faith > 0:
        effective_entries.append({"target": "will", "source": "trait:indomitable_faith", "bonusType": "trait", "value": indomitable_faith, "abilitySource": None})
    if divine_grace > 0:
        for sv in ("fort", "ref", "will"):
            effective_entries.append({"target": sv, "source": "class:paladin:divine_grace", "bonusType": "untyped", "value": divine_grace, "abilitySource": "cha"})

    resolved = _resolve_bonus_ledger(effective_entries)

    eff_dex = min(ab_mods["dex"], armor_max_dex) if armor_max_dex is not None else ab_mods["dex"]
    # Touch AC excludes armor, shield, natural armor, and armor/shield/natural armor enhancements (CRB p. 179).
    touch_ac_entries = _filter_touch_ac_entries(effective_entries)
    touch_ac_bonus = _resolve_bonus_ledger(touch_ac_entries).get("ac", 0)
    # CRB p. 199: CMD adds strict 8 AC bonus types + AC penalties (excluding negative size AC penalties).
    cmd_ac_entries = _filter_cmd_ac_entries(effective_entries)
    cmd_ac_bonus = _resolve_bonus_ledger(cmd_ac_entries).get("ac", 0)
    dodge_entries = [
        e
        for e in effective_entries
        if e["target"] == "ac" and str(e["bonusType"]).lower() == "dodge" and int(e["value"]) > 0
    ]
    dodge_total = _resolve_bonus_ledger(dodge_entries).get("ac", 0)
    ac_total = 10 + eff_dex + size_ac_mod + resolved.get("ac", 0)
    touch_ac = 10 + eff_dex + size_ac_mod + touch_ac_bonus
    ff_ac = 10 + min(0, eff_dex) + size_ac_mod + (resolved.get("ac", 0) - dodge_total)

    cmb_ab = ab_mods["dex"] if size in ("Fine", "Diminutive", "Tiny") else ab_mods["str"]
    cmb = bab + cmb_ab + size_cmb_mod
    cmd = 10 + bab + ab_mods["str"] + ab_mods["dex"] + size_cmb_mod + cmd_ac_bonus

    total_saves = {
        "fort": base_saves["fort"] + ab_mods["con"] + resolved.get("fort", 0),
        "ref": base_saves["ref"] + ab_mods["dex"] + resolved.get("ref", 0),
        "will": base_saves["will"] + ab_mods["wis"] + resolved.get("will", 0),
    }

    profiles = ["core_stats", "amf_stacking"]
    if traits or arts:
        profiles.append("arts_traits")

    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "derived_sheet",
        "subfamily": "amf_active" if in_amf else ("fractional_multiclass" if use_fractional and n_classes > 1 else "standard_sheet"),
        "profiles": sorted(set(profiles)),
        "original_book_verified": False,
        "input": {
            "name": f"Sheet_{case_id}",
            "level": level,
            "classLevels": dict(sorted(class_levels.items())),
            "useFractionalBonuses": use_fractional,
            "race": race_name,
            "size": size,
            "sizeAcMod": size_ac_mod,
            "sizeCmbMod": size_cmb_mod,
            "baseAbilities": base_abilities,
            "racialAbilityBonuses": racial_mods,
            "levelUpBumps": level_up_bumps,
            "gearAbilityBonuses": gear_ab,
            "inherentBonuses": inherent,
            "items": items,
            "armorBonus": armor_bonus,
            "shieldBonus": shield_bonus,
            "armorMaxDex": armor_max_dex,
            "bonuses": bonuses,
            "activeBuffs": active_buffs,
            "inAmf": in_amf,
            "traits": traits,
            "alternateRacialTraits": arts,
        },
        "expected": {
            "preGearAbilities": pre_gear,
            "finalAbilities": final_ab,
            "abilityMods": ab_mods,
            "bab": bab,
            "baseSaves": base_saves,
            "totalSaves": total_saves,
            "cloakResistance": cloak_res,
            "ringDeflection": ring_def,
            "amuletNaturalArmor": amulet_na,
            "divineGrace": divine_grace,
            "indomitableFaith": indomitable_faith,
            "luckSaves": luck_saves,
            "ac": ac_total,
            "touchAc": touch_ac,
            "flatFootedAc": ff_ac,
            "effectiveDexToAc": eff_dex,
            "cmb": cmb,
            "cmd": cmd,
            "resolvedBonuses": dict(sorted(resolved.items())),
            "activeBuffStatuses": active_buff_statuses,
            "amfSuppressedCount": suppressed_count,
            "amfSurvivedCount": survived_count,
            "original_book_verified": False,
        },
    }


def _make_unit(
    uid: int,
    team: int,
    name: str,
    *,
    cr: float = 5,
    hp: int = 100,
    ac: int = 16,
    ctype: str = "humanoid",
    size: str = "Medium",
    bab: int = 5,
    str_val: int = 14,
    dex_val: int = 14,
    con_val: Optional[int] = None,
    wis_val: int = 10,
    cmd: int = 20,
    melee_single: Optional[AttackSpec] = None,
    dr_entries: Tuple[Tuple[int, frozenset, bool], ...] = (),
    energy_resist: Tuple[Tuple[str, int], ...] = (),
    energy_immune: frozenset = frozenset(),
    energy_vulnerable: Tuple[str, ...] = (),
    is_swarm: bool = False,
    is_incorporeal: bool = False,
    precision_immune: bool = False,
    regen_amount: int = 0,
    regen_suppress: frozenset = frozenset(),
    feats: Tuple[str, ...] = (),
    fly_sq: int = 0,
) -> UnitV2:
    spec = CreatureV2(
        name=name,
        cr=cr,
        ctype=ctype,
        size=size,
        footprint=1,
        hp=hp,
        ac=ac,
        touch_ac=max(10, ac - 4),
        fort=5,
        ref=5,
        will=5,
        cmd=cmd,
        init_mod=2,
        land_sq=6,
        fly_sq=fly_sq,
        reach_sq=1,
        melee_single=melee_single,
        dr_entries=dr_entries,
        energy_resist=energy_resist,
        energy_immune=energy_immune,
        energy_vulnerable=energy_vulnerable,
        is_swarm=is_swarm,
        is_incorporeal=is_incorporeal,
        precision_immune=precision_immune,
        regen_amount=regen_amount,
        regen_suppress=regen_suppress,
        feats=feats,
        bab=bab,
        str_val=str_val,
        dex_val=dex_val,
        con_val=con_val,
        wis_val=wis_val,
    )
    return UnitV2(uid=uid, team=team, x=0 if team == 0 else 1, y=0, spec=spec)


def _derive_effective_materials(enhancement: int, base_materials: Sequence[str], enchantments: Sequence[str]) -> Set[str]:
    """CRB p. 154 enhancement-equivalent and enchantment DR bypasses."""
    eff = set(base_materials)
    if enhancement >= 1:
        eff.add("magic")
    if enhancement >= 3:
        eff.add("cold_iron")
        eff.add("silver")
    if enhancement >= 4:
        eff.add("adamantine")
    if enhancement >= 5:
        eff.update(ALIGNMENT_MATERIALS)
    for ench in enchantments:
        if ench in ENCHANTMENT_DR_BYPASS:
            eff.update(ENCHANTMENT_DR_BYPASS[ench])
    return eff


def generate_combat_spell_case(ctx: OracleContext, seed: int, case_id: str, rng: random.Random) -> Dict[str, Any]:
    sub = rng.choice(
        [
            "dr_hardness_material",
            "energy_resist_vuln",
            "swarm_incorporeal",
            "regeneration_suppression",
            "miss_chance_mirror_image",
            "metamagic_slot_rod",
            "shadow_magic_reality",
            "illusion_senses_belief",
            "combat_maneuver",
        ]
    )
    np_rng = np.random.default_rng(rng.randrange(1, 2**31 - 1))

    if sub == "dr_hardness_material":
        raw_dmg = rng.randint(6, 45)
        dmg_type = rng.choice(PHYSICAL_DAMAGE_TYPES)
        enh = rng.randint(0, 5)
        mats = rng.sample(ALL_MATERIALS, rng.randint(0, 2))
        if rng.random() < 0.35:
            mats.append(rng.choice(ALIGNMENT_MATERIALS))
        enchants = rng.sample(ENCHANTMENTS, rng.randint(0, 2))
        is_spell = rng.random() < 0.15
        # CRB p. 562: AoE spells/SLAs ignore DR; non-spell physical weapon attacks are not magical AoEs.
        is_aoe = is_spell and rng.random() < 0.5
        prec = rng.choice([0, 7, 14])
        prec_imm = rng.random() < 0.25
        n_dr = rng.randint(1, 2)
        dr_entries_wire: List[Dict[str, Any]] = []
        dr_entries_sim: List[Tuple[int, frozenset, bool]] = []
        for _ in range(n_dr):
            amt = rng.choice((5, 10, 15))
            byp = rng.sample(["magic", "cold_iron", "silver", "adamantine", "good", "evil"], rng.randint(1, 2))
            byp_all = len(byp) > 1 and rng.random() < 0.5
            dr_entries_wire.append({"amount": amt, "bypass": sorted(byp), "bypassAll": byp_all})
            dr_entries_sim.append((amt, frozenset(byp), byp_all))

        eff_mats = _derive_effective_materials(enh, mats, enchants)
        atk = _make_unit(1, 0, "Atk")
        tgt = _make_unit(2, 1, "Tgt", hp=200, dr_entries=tuple(dr_entries_sim), precision_immune=prec_imm)
        stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
        # PF1e CRB p. 562: "Spells, spell-like abilities, and energy attacks ignore damage reduction."
        # engine/sim.py:2707 enforces this via `(not is_aoe) and (not is_spell)`.
        # Cross-repo audit note: pf1e-next/module/engine/resistance-dr.ts:720 only bypasses DR on
        # `attack.ignoresDR`, while line 298 only maps `isSpellOrSupernatural` to the `"magic"` trait.
        dealt = _apply_damage_and_emit(
            atk, tgt, raw_dmg, dmg_type, frozenset(eff_mats), float(prec), 1, {}, np_rng, stats, is_aoe=is_aoe, is_spell=is_spell
        )
        total_in = raw_dmg + (0 if prec_imm else prec)
        blocked = max(0, total_in - dealt)

        # CRB p. 173: hardness < 20 ignored ONLY by actual adamantine material, NOT +4 weapon enhancement!
        obj_hardness = rng.choice([5, 10, 15, 20, 25])
        actual_adam = "adamantine" in mats
        bypassed_hardness = actual_adam and obj_hardness < 20
        hardness_applied = 0 if bypassed_hardness else obj_hardness
        hardness_dealt = max(0, raw_dmg - hardness_applied)

        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["combat_dr_er"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "rawDamage": raw_dmg,
                "damageType": dmg_type,
                "weaponEnhancement": enh,
                "weaponMaterials": sorted(mats),
                "weaponEnchantments": sorted(enchants),
                "isSpell": is_spell,
                "isAoe": is_aoe,
                "precisionExtra": prec,
                "targetPrecisionImmune": prec_imm,
                "drEntries": dr_entries_wire,
                "objectHardness": obj_hardness,
            },
            "expected": {
                "kind": sub,
                "effectiveMaterials": sorted(eff_mats),
                "damageDealt": int(dealt),
                "damageBlocked": int(blocked),
                "drBypassedCount": int(stats["dr_bypasses"]),
                "hardnessApplied": int(hardness_applied),
                "hardnessDamageDealt": int(hardness_dealt),
                "adamantineBypassedHardness": bypassed_hardness,
                "original_book_verified": False,
            },
        }

    if sub == "energy_resist_vuln":
        raw_dmg = rng.randint(5, 60)
        dmg_type = rng.choice(["fire", "cold", "acid", "electricity", "sonic", "force", "negative"])
        n_res = rng.randint(0, 3)
        resist_pairs = [[rng.choice(ENERGY_DAMAGE_TYPES), rng.choice((5, 10, 15, 20, 30))] for _ in range(n_res)]
        immune = [rng.choice(ENERGY_DAMAGE_TYPES)] if rng.random() < 0.2 else []
        vuln = [rng.choice(ENERGY_DAMAGE_TYPES)] if rng.random() < 0.45 else []
        is_undead = rng.random() < 0.25
        max_hp = 100
        start_hp = rng.randint(40, 95)

        atk = _make_unit(1, 0, "Caster")
        tgt = _make_unit(
            2,
            1,
            "Defender",
            hp=max_hp,
            ctype="undead" if is_undead else "humanoid",
            energy_resist=tuple((k, int(v)) for k, v in resist_pairs),
            energy_immune=frozenset(immune),
            energy_vulnerable=tuple(vuln),
        )
        tgt.hp = start_hp
        stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
        dealt = _apply_damage_and_emit(
            atk, tgt, raw_dmg, dmg_type, frozenset(), 0.0, 1, {}, np_rng, stats, is_spell=True
        )
        eff_res = max([0] + [int(v) for k, v in resist_pairs if k == dmg_type])
        healed_undead = is_undead and dmg_type == "negative"
        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["combat_dr_er"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "rawDamage": raw_dmg,
                "damageType": dmg_type,
                "energyResist": resist_pairs,
                "energyImmune": immune,
                "energyVulnerable": vuln,
                "targetType": "undead" if is_undead else "humanoid",
                "targetMaxHp": max_hp,
                "targetStartHp": start_hp,
            },
            "expected": {
                "kind": sub,
                "damageDealt": int(dealt),
                "targetEndHp": int(tgt.hp),
                "healedUndead": healed_undead,
                "effectiveResistance": eff_res,
                "original_book_verified": False,
            },
        }

    if sub == "swarm_incorporeal":
        is_swarm = rng.random() < 0.5
        is_incorp = (not is_swarm) or rng.random() < 0.2
        # Bestiary p. 315: Fine/Diminutive swarms are weapon-immune; Tiny swarms halve slashing/piercing & take full bludgeoning.
        swarm_size = rng.choice(["Fine", "Diminutive", "Tiny"]) if is_swarm else None
        raw_dmg = rng.randint(1, 40)
        dmg_type = rng.choice(["slashing", "piercing", "bludgeoning", "fire", "force"])
        is_spell = dmg_type in ("fire", "force") or rng.random() < 0.3
        is_aoe = is_spell and rng.random() < 0.5
        # Emit RAW-coherent material/trait combinations (never attach "force" to a fire spell or mundane weapon).
        mats: List[str] = []
        if dmg_type == "force":
            mats = []
        elif dmg_type == "fire":
            if rng.random() < 0.35:
                mats.append("magic")
        elif is_spell:
            if rng.random() < 0.5:
                mats.append(rng.choice(["magic", "force"]))
        else:
            if rng.random() < 0.5:
                mats.append(rng.choice(["magic", "ghost_touch"]))

        atk = _make_unit(1, 0, "Atk")
        tgt = _make_unit(2, 1, "Tgt", hp=100, size=swarm_size or "Medium", is_swarm=is_swarm, is_incorporeal=is_incorp)
        tgt.hp = 100
        stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
        dealt = _apply_damage_and_emit(
            atk, tgt, raw_dmg, dmg_type, frozenset(mats), 0.0, 1, {}, np_rng, stats, is_aoe=is_aoe, is_spell=is_spell
        )
        swarm_immune = (
            is_swarm
            and swarm_size in ("Fine", "Diminutive")
            and dmg_type in PHYSICAL_DAMAGE_TYPES
            and not is_aoe
            and not is_spell
            and "force" not in mats
        )
        if not is_incorp:
            incorp_mult = 1
        elif dmg_type == "force" or "ghost_touch" in mats or "force" in mats:
            incorp_mult = 1
        elif dmg_type in PHYSICAL_DAMAGE_TYPES and not is_spell:
            incorp_mult = 0.5 if "magic" in mats else 0
        else:
            incorp_mult = 0.5
        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["swarms_regen", "combat_dr_er"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "rawDamage": raw_dmg,
                "damageType": dmg_type,
                "weaponMaterials": sorted(mats),
                "isSpell": is_spell,
                "isAoe": is_aoe,
                "targetIsSwarm": is_swarm,
                "swarmSize": swarm_size,
                "targetIsIncorporeal": is_incorp,
            },
            "expected": {
                "kind": sub,
                "damageDealt": int(dealt),
                "targetEndHp": int(tgt.hp),
                "swarmWeaponImmune": swarm_immune,
                "incorporealMultiplier": incorp_mult,
                "original_book_verified": False,
            },
        }

    if sub == "regeneration_suppression":
        regen_amt = rng.choice((5, 10, 15))
        suppress_set = sorted(rng.sample(["fire", "acid", "cold_iron", "good", "silver"], rng.randint(1, 2)))
        dmg_type = rng.choice(["slashing", "fire", "acid", "cold"])
        mats = rng.sample(["cold_iron", "good", "silver", "magic"], rng.randint(0, 1))
        start_hp = rng.randint(5, 25)
        raw_dmg = rng.randint(10, 40)
        is_spell = dmg_type in ("fire", "acid", "cold")

        atk = _make_unit(1, 0, "Atk")
        tgt = _make_unit(2, 1, "Troll", hp=60, con_val=16, regen_amount=regen_amt, regen_suppress=frozenset(suppress_set))
        tgt.hp = start_hp
        stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
        dealt = _apply_damage_and_emit(
            atk, tgt, raw_dmg, dmg_type, frozenset(mats), 0.0, 1, {}, np_rng, stats, is_spell=is_spell
        )
        suppressed = tgt.regen_suppressed_turns > 0
        is_dead = bool(tgt.__dict__.get("is_dead", False))
        hp_after_tick = int(tgt.hp if suppressed else min(60, tgt.hp + regen_amt))
        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["swarms_regen"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "rawDamage": raw_dmg,
                "damageType": dmg_type,
                "weaponMaterials": sorted(mats),
                "targetStartHp": start_hp,
                "regenAmount": regen_amt,
                "regenSuppress": suppress_set,
                "isSpell": is_spell,
            },
            "expected": {
                "kind": sub,
                "damageDealt": int(dealt),
                "targetEndHp": int(tgt.hp),
                "hpAfterTick": hp_after_tick,
                "regenSuppressedTurns": int(tgt.regen_suppressed_turns),
                "regenSuppressed": suppressed,
                "isDead": is_dead,
                "isUnconscious": bool(tgt.hp < 0 and not is_dead),
                "survivedAtOneHp": False,
                "original_book_verified": False,
            },
        }

    if sub == "miss_chance_mirror_image":
        src_pool = [("Blur", 20), ("Displacement", 50), ("Blink", 50)]
        chosen_srcs = rng.sample(src_pool, rng.randint(0, 2))
        conceal_wire = [{"name": n, "missPct": p} for n, p in chosen_srcs]
        n_images = rng.randint(0, 8)
        atk_roll = rng.randint(10, 30)
        tgt_ac = rng.randint(15, 25)
        true_seeing = rng.random() < 0.2
        blindsight = rng.random() < 0.2
        tgt_hidden = rng.random() < 0.25
        tgt_invisible = False
        see_invis = rng.random() < 0.3

        tgt = _make_unit(2, 1, "MirrorMage", ac=tgt_ac)
        if n_images > 0:
            tgt.active_buffs.append(BuffSpec(name="Mirror Image", target_scope="self", duration=10, mirror_images=n_images))
        # Use UnitV2.mirror_images_count() from engine.types
        raw_images = tgt.mirror_images_count()
        # CRB p. 314: See Invisibility pierces invisibility ONLY — never mundane Stealth (`targetHidden`)!
        target_unseen = tgt_hidden or (tgt_invisible and not see_invis)
        active_imgs = 0 if (true_seeing or blindsight or target_unseen) else raw_images
        # CRB p. 249 / Bestiary 1 p. 298:
        # - Blink splits into an independent 20% ethereal phase miss chance and a visual concealment
        #   component (37.5% when uncountered so 1 - (1 - 0.375) * (1 - 0.20) = 50% alone).
        # - Visual concealment overlaps (takes max, never double-counts):
        #   * Blink + Blur (20%) = max(37.5%, 20%) + 20% ethereal = 50% (NOT 60%!).
        #   * Blink + Displacement (50%) = max(37.5%, 50%) + 20% ethereal = 60% (NOT 75%!).
        # - True Seeing & See Invisibility negate Blink's visual component (leaving 20% ethereal);
        #   True Seeing & Blindsight negate Blur/Displacement; Blindsight does NOT pierce Blink!
        blink_visual_pct = 0.0
        blink_ethereal_pct = 0.0
        conc_pcts: List[float] = []
        for src_name, pct in chosen_srcs:
            if src_name == "Blink":
                eth = float(min(pct, 20))
                if true_seeing or see_invis:
                    vis = 0.0
                elif pct > eth and eth < 100.0:
                    vis = ((pct / 100.0 - eth / 100.0) / (1.0 - eth / 100.0)) * 100.0
                else:
                    vis = 0.0
                blink_ethereal_pct = max(blink_ethereal_pct, eth)
                blink_visual_pct = max(blink_visual_pct, vis)
            elif true_seeing or blindsight:
                conc_pcts.append(0.0)
            else:
                conc_pcts.append(float(pct))
        p_vis = max([0.0, blink_visual_pct] + conc_pcts) / 100.0
        p_eth = blink_ethereal_pct / 100.0
        eff_miss = int(round((1.0 - (1.0 - p_vis) * (1.0 - p_eth)) * 100))
        prob_real = 1.0 / (active_imgs + 1)
        prob_img = active_imgs / (active_imgs + 1)
        near_miss_pops = active_imgs > 0 and (atk_roll < tgt_ac) and (atk_roll >= tgt_ac - 5)

        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["spells_metamagic", "illusions_senses"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "concealmentSources": conceal_wire,
                "mirrorImages": n_images,
                "attackRollTotal": atk_roll,
                "targetAc": tgt_ac,
                "attackerTrueSeeing": true_seeing,
                "attackerBlindsight": blindsight,
                "targetHidden": tgt_hidden,
                "targetInvisible": tgt_invisible,
                "attackerSeeInvisibility": see_invis,
            },
            "expected": {
                "kind": sub,
                "effectiveMissChancePct": eff_miss,
                "activeMirrorImages": active_imgs,
                "probHitRealTarget": round(prob_real, 6),
                "probHitMirrorImage": round(prob_img, 6),
                "nearMissPopsImage": near_miss_pops,
                "original_book_verified": False,
            },
        }

    if sub == "metamagic_slot_rod":
        # Coherent single Solid Shadows metamagic/rod evaluation across BOTH
        # engine.shadow_magic.effective_slot_level() AND z3_legality_prover.verify_build_z3() (O5).
        spell_key = rng.choice(sorted(SHADOW_SPELLS.keys()))
        spec_sm = SHADOW_SPELLS[spell_key]
        solid = rng.random() < 0.75
        reducer = rng.choice((0, 1, 2))
        use_rod = solid and (rng.random() < 0.5)
        rod_tier = rng.choice(("lesser", "normal", "greater")) if use_rod else None
        rod_charges = rng.choice((0, 1, 2, 3)) if use_rod else 0
        rods_attempted = 2 if (use_rod and rng.random() < 0.25) else (1 if use_rod else 0)
        eff_slot = effective_slot_level(
            spell_key,
            solid_shadows=solid,
            metamagic_reducer=reducer,
            metamagic_rod=(rods_attempted == 1),
            metamagic_rod_tier=rod_tier,
            metamagic_rod_charges=rod_charges,
            strict_rod=False,
        )
        tier_cap = {"lesser": 3, "normal": 6, "greater": 9}.get(rod_tier or "", 0)
        rod_applies = solid and (rods_attempted == 1) and (rod_charges >= 1) and (spec_sm.spell_level <= tier_cap)
        mm_feats = ["Solid Shadows"] if solid else []
        mm_adjs = [1] if solid else []
        # Never silently grant Solid Shadows when a rod attempt failed (rodsAttempted > 1, charges <= 0, or tier too low)!
        owned_feats = ["Spell Focus", "Solid Shadows"] if (solid and not use_rod) else ["Spell Focus"]
        items_claim: List[EquipmentClaim] = []
        rod_used_name: Optional[str] = None
        z3_items_claim: List[EquipmentClaim] = []
        z3_mm_feats = list(mm_feats)
        z3_rod_used_name: Optional[str] = None
        z3_reducer_total = reducer
        if use_rod and rod_tier is not None:
            rod_used_name = f"{rod_tier.title()} Solid Shadows Metamagic Rod"
            z3_rod_used_name = f"{rod_tier.title()} Extend Metamagic Rod"
            z3_mm_feats = ["Extend Spell"]
            if rod_applies:
                items_claim.append(EquipmentClaim(name=rod_used_name, slot="slotless", cost_gp=14000))
                # z3_legality_prover.METAMAGIC_ADJUSTMENTS omits "solid shadows" (UM p. 156);
                # verify rod tier cap, ownership, and reducer backing via canonical +1 surrogate "Extend Spell"
                # and include the rod's +1 adjustment in z3_reducer_total per z3_legality_prover A_METAMAGIC_03.
                z3_items_claim.append(EquipmentClaim(name=z3_rod_used_name, slot="slotless", cost_gp=14000))
                z3_reducer_total = reducer + 1
            elif rods_attempted == 1 and rod_charges >= 1:
                # Tier too low for spell level: include the low-tier rod so Z3 rejects via A_METAMAGIC_04.
                z3_items_claim.append(EquipmentClaim(name=z3_rod_used_name, slot="slotless", cost_gp=14000))
            # Else (rods_attempted > 1 or rod_charges <= 0): omit eligible rod so Z3 proves illegal (A_METAMAGIC_04).
        claimed_slot = int(eff_slot)
        z_spec = BuildSpec(
            name=f"MM_{case_id}",
            level=17,
            class_levels={"class:wizard": 17},
            class_progression=["class:wizard"] * 17,
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
            traits=["Magical Lineage", "Wayang Spellhunter"][:reducer],
            feats=owned_feats,
            items=z3_items_claim if use_rod else items_claim,
            wbl_override_gp=500000,
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name=spec_sm.name,
                    original_level=spec_sm.spell_level,
                    metamagic_feats=z3_mm_feats,
                    metamagic_adjustments=mm_adjs,
                    reducer_total=z3_reducer_total,
                    claimed_effective_slot=claimed_slot,
                    rod_used=z3_rod_used_name,
                )
            ],
        )
        z_res = verify_build_z3(z_spec, ctx.catalog, check_lean=False)
        _, unsat_ids = _format_unsat_core(z_res.get("unsat_core") or [])
        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["spells_metamagic"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "spellKey": spell_key,
                "originalSpellLevel": spec_sm.spell_level,
                "solidShadows": solid,
                "metamagicReducer": reducer,
                "metamagicRod": use_rod,
                "metamagicRodTier": rod_tier,
                "metamagicRodCharges": rod_charges,
                "rodsAttemptedCount": rods_attempted,
                "rodUsed": rod_used_name,
                "claimedEffectiveSlot": claimed_slot,
                "metamagicFeats": mm_feats,
                "metamagicAdjustments": mm_adjs,
            },
            "expected": {
                "kind": sub,
                "effectiveSlotLevel": int(eff_slot),
                "rodApplies": rod_applies,
                "multipleRodsBlocked": rods_attempted > 1,
                "z3Status": str(z_res["status"]),
                "unsatAxiomIds": unsat_ids,
                "original_book_verified": False,
            },
        }

    if sub == "shadow_magic_reality":
        spell_key = rng.choice(sorted(SHADOW_SPELLS.keys()))
        spec_sm = SHADOW_SPELLS[spell_key]
        target_will = rng.randint(0, 16)
        base_val = float(rng.choice((20, 28, 35, 50)))
        stat_mod = rng.randint(4, 10)
        sf_bonus = rng.choice((0, 1, 2))
        solid = rng.random() < 0.55
        mimicked = rng.randint(1, spec_sm.max_mimicked_level + 1) if rng.random() < 0.5 else None
        reducer = rng.choice((0, 1, 2))
        use_rod = rng.random() < 0.35
        rod_tier = rng.choice(("lesser", "normal", "greater"))
        rod_charges = rng.choice((0, 1, 3))
        out = evaluate_shadow_cast(
            spell_key,
            target_will,
            base_value=base_val,
            caster_stat_mod=stat_mod,
            spell_focus_bonus=sf_bonus,
            solid_shadows=solid,
            mimicked_spell_level=mimicked,
            metamagic_reducer=reducer,
            metamagic_rod=use_rod,
            metamagic_rod_tier=rod_tier,
            metamagic_rod_charges=rod_charges,
        )
        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["spells_metamagic", "illusions_senses"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "spellKey": spell_key,
                "targetWillMod": target_will,
                "baseValue": base_val,
                "casterStatMod": stat_mod,
                "spellFocusBonus": sf_bonus,
                "solidShadows": solid,
                "mimickedSpellLevel": mimicked,
                "metamagicReducer": reducer,
                "metamagicRod": use_rod,
                "metamagicRodTier": rod_tier,
                "metamagicRodCharges": rod_charges,
            },
            "expected": {
                "kind": sub,
                "legal": bool(out["legal"]),
                "blockedReason": out["blocked_reason"],
                "baseReality": float(out["base_reality"]),
                "effectiveReality": float(out["effective_reality"]),
                "effectiveSlotLevel": int(out["effective_slot_level"]),
                "dc": int(out["dc"]),
                "pDisbelieve": round(float(out["p_disbelieve"]), 6),
                "expectedValue": round(float(out["expected_value"]), 6),
                "disbelievedFloorValue": round(float(out["disbelieved_floor_value"]), 6),
                "original_book_verified": False,
            },
        }

    if sub == "illusion_senses_belief":
        spell_name = rng.choice(["Silent Image", "Major Image", "Mirror Image"])
        dc = rng.randint(15, 26)
        obs_will = rng.randint(1, 12)
        dist_sq = rng.randint(1, 12)
        true_seeing = rng.random() < 0.25
        see_invis = rng.random() < 0.25
        blindsight_sq = rng.choice((0, 6, 12))
        blindsense_sq = rng.choice((0, 6))
        tremorsense_sq = rng.choice((0, 6))
        scent = rng.random() < 0.3
        mindless = rng.random() < 0.2
        comm_proof = rng.random() < 0.5
        roll_seed = rng.randrange(1, 2**31 - 1)

        caster = _make_unit(1, 0, "Illusionist")
        obs = _make_unit(2, 1, "Observer")
        obs.x = dist_sq
        ally = _make_unit(3, 1, "Ally")
        ally.x = max(0, dist_sq - 1)
        board = IllusionBoard()
        # Place illusion at (0, 0) so Chebyshev distance to obs at (dist_sq, 0) equals observerDistanceSq exactly
        eff = board.add_illusion(caster, spell_name, [(0, 0)], dc=dc, blocks_los=(spell_name != "Mirror Image"))
        sp = SensoryProfile(
            true_seeing=true_seeing,
            see_invisibility=see_invis,
            blindsight_sq=blindsight_sq,
            blindsense_sq=blindsense_sq,
            tremorsense_sq=tremorsense_sq,
            scent=scent,
            is_mindless=mindless,
        )
        sense_res = board.evaluate_senses(obs, eff, sp)
        comm_disbelieved: Optional[bool] = None
        comm_bonus: Optional[int] = None
        comm_rolled: Optional[bool] = None
        if comm_proof:
            # Give observer proof, then communicate to ally with deterministic numpy RNG
            r_np = np.random.default_rng(roll_seed)
            obs_spec = replace(obs.spec, will=obs_will)
            obs.spec = obs_spec
            ally.spec = obs_spec
            board.interact_with_illusion(obs, eff.effect_id, "auto_proof", r_np)
            cp = board.communicate_proof(eff.effect_id, obs, [ally], r_np)
            ar = cp.get(str(ally.uid))
            if ar is not None:
                comm_disbelieved = bool(ar.disbelieved)
                comm_bonus = int(ar.proof_bonus)
                comm_rolled = bool(ar.rolled)
        return {
            "schemaVersion": SCHEMA_VERSION,
            "seed": seed,
            "caseId": case_id,
            "family": "combat_spell",
            "subfamily": sub,
            "profiles": ["illusions_senses"],
            "original_book_verified": False,
            "input": {
                "kind": sub,
                "spellName": spell_name,
                "dc": dc,
                "observerWillMod": obs_will,
                "observerDistanceSq": dist_sq,
                "trueSeeing": true_seeing,
                "seeInvisibility": see_invis,
                "blindsightSq": blindsight_sq,
                "blindsenseSq": blindsense_sq,
                "tremorsenseSq": tremorsense_sq,
                "scent": scent,
                "isMindless": mindless,
                "communicatedProof": comm_proof,
                "rollSeed": roll_seed,
            },
            "expected": {
                "kind": sub,
                "senseBypassed": bool(sense_res.bypassed),
                "pinpointedOnly": bool(sense_res.pinpointed_only),
                "senseTriggered": str(sense_res.sense_triggered),
                "senseReason": str(sense_res.reason),
                "communicatedDisbelieved": comm_disbelieved,
                "communicatedProofBonus": comm_bonus,
                "communicatedRolled": comm_rolled,
                "original_book_verified": False,
            },
        }

    # combat_maneuver (O1: populate exact AttackSpec.atk from BAB + Str mod + size, plus explicit feint stats)
    maneuver = rng.choice(["trip", "bull_rush", "disarm", "grapple", "sunder", "dirty_trick", "feint", "overrun", "steal"])
    use_eitr = rng.random() < 0.45
    atk_bab = rng.randint(1, 16)
    atk_str = rng.randint(10, 22)
    atk_dex = rng.randint(10, 22)
    atk_size = rng.choice(["Tiny", "Small", "Medium", "Large"])
    atk_str_mod = _ability_mod(atk_str)
    atk_dex_mod = _ability_mod(atk_dex)
    atk_size_cmb = SIZE_MODS[atk_size][1]
    atk_cmb_ab = atk_dex_mod if atk_size in ("Fine", "Diminutive", "Tiny") else atk_str_mod
    raw_cmb = atk_bab + atk_cmb_ab + atk_size_cmb
    atk_feats: List[str] = []
    if rng.random() < 0.5:
        atk_feats.append(
            rng.choice(
                [
                    "Improved Trip",
                    "Improved Disarm",
                    "Improved Grapple",
                    "Improved Sunder",
                    "Improved Overrun",
                    "Improved Bull Rush",
                    "Improved Dirty Trick",
                    "Improved Steal",
                    "Deft Maneuvers",
                    "Powerful Maneuvers",
                ]
            )
        )
    tgt_cmd = rng.randint(14, 30)
    tgt_ac = rng.randint(14, 28)
    tgt_size = rng.choice(["Small", "Medium", "Large"])
    tgt_flying = rng.random() < 0.2
    tgt_incorp = rng.random() < 0.15
    roll_seed = rng.randrange(1, 2**31 - 1)

    bluff_mod: Optional[int] = None
    tgt_bab: Optional[int] = None
    tgt_wis_mod: Optional[int] = None
    sense_motive_mod: Optional[int] = None
    tgt_cr = 5.0
    tgt_wis_val = 10
    if maneuver == "feint":
        bluff_mod = rng.randint(4, 20)
        tgt_cr = float(rng.randint(2, 20))
        tgt_bab = max(1, int(round(tgt_cr * 0.75)))
        tgt_wis_mod = rng.randint(-1, 5)
        tgt_wis_val = 10 + 2 * tgt_wis_mod
        sense_motive_mod = rng.randint(0, 16)

    atk = _make_unit(
        1,
        0,
        "ManeuverAtk",
        bab=atk_bab,
        str_val=atk_str,
        dex_val=atk_dex,
        size=atk_size,
        feats=tuple(atk_feats),
        melee_single=AttackSpec(name="cmb_probe", atk=raw_cmb, dmg=5.0, str_mod=atk_str_mod),
    )
    tgt = _make_unit(
        2,
        1,
        "ManeuverTgt",
        cr=tgt_cr,
        bab=(tgt_bab if tgt_bab is not None else 5),
        cmd=tgt_cmd,
        ac=tgt_ac,
        size=tgt_size,
        wis_val=tgt_wis_val,
        fly_sq=(8 if tgt_flying else 0),
        is_incorporeal=tgt_incorp,
    )
    outcome = resolve_combat_maneuver(
        atk,
        tgt,
        maneuver,
        np.random.default_rng(roll_seed),
        bluff_mod=bluff_mod,
        sense_motive_mod=(sense_motive_mod or 0),
        use_elephant_in_the_room=use_eitr,
    )
    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "combat_spell",
        "subfamily": sub,
        "profiles": ["combat_dr_er", "eitr_2021"] if use_eitr else ["combat_dr_er"],
        "original_book_verified": False,
        "input": {
            "kind": sub,
            "maneuver": maneuver,
            "useElephantInTheRoom": use_eitr,
            "attackerBab": atk_bab,
            "attackerStrMod": atk_str_mod,
            "attackerDexMod": atk_dex_mod,
            "attackerSize": atk_size,
            "attackerBluffMod": bluff_mod,
            "attackerFeats": atk_feats,
            "targetCmd": tgt_cmd,
            "targetAc": tgt_ac,
            "targetSize": tgt_size,
            "targetBab": tgt_bab,
            "targetWisMod": tgt_wis_mod,
            "targetSenseMotiveMod": sense_motive_mod,
            "targetIsFlying": tgt_flying,
            "targetIsIncorporeal": tgt_incorp,
            "rollSeed": roll_seed,
        },
        "expected": {
            "kind": sub,
            "success": bool(outcome.success),
            "provokedAoo": bool(outcome.provoked_aoo),
            "rollTotal": int(outcome.roll_total),
            "targetDc": int(outcome.target_dc),
            "note": str(getattr(outcome, "detail", "") or getattr(outcome, "note", "") or ""),
            "original_book_verified": False,
        },
    }


def _effective_con_mod_for_state(st: Dict[str, Any]) -> int:
    """Compute effective Con modifier in stateful_mutation (respecting AMF suppression and non-ability Con)."""
    raw_con = st["base_abilities"].get("con")
    if _is_non_ability_score(raw_con):
        return 0
    con_val = int(raw_con)
    if not bool(st["in_amf"]):
        best_enh = 0
        for it in st["items"].values():
            if it["target"] == "con" and str(it["bonusType"]).lower() == "enhancement":
                best_enh = max(best_enh, int(it["value"]))
        con_val += best_enh
    return _ability_mod(con_val)


def _sync_con_hp_delta(st: Dict[str, Any], old_con_mod: int) -> None:
    """CRB p. 16: Changes in Constitution modifier adjust both max HP and current HP by delta * HD (living only)."""
    if st.get("is_undead"):
        return
    hd = int(st.get("hit_dice", 0))
    if hd <= 0:
        return
    new_con_mod = _effective_con_mod_for_state(st)
    delta = (new_con_mod - old_con_mod) * hd
    if delta != 0:
        st["max_hp"] = max(1, int(st["max_hp"]) + delta)
        st["current_hp"] = int(st["current_hp"]) + delta


def _snapshot_state(step_idx: int, op: str, st: Dict[str, Any]) -> Dict[str, Any]:
    abilities = dict(st["base_abilities"])
    in_amf = bool(st["in_amf"])
    # Under AMF (O6), magical worn items (cloak_*, ring_*, belt_*, headband_*, amulet_*) are suppressed.
    suppressed_items: List[str] = []
    ab_enh: Dict[str, int] = {}
    for iid in sorted(st["items"].keys()):
        it = st["items"][iid]
        is_magic_item = it["slot"] in ("shoulders", "ring", "neck", "belt", "headband")
        if in_amf and is_magic_item:
            suppressed_items.append(iid)
            continue
        tgt = it["target"]
        if tgt in ABILITIES and str(it["bonusType"]).lower() == "enhancement":
            if int(it["value"]) > ab_enh.get(tgt, 0):
                ab_enh[tgt] = int(it["value"])
    for ab, val in ab_enh.items():
        if not _is_non_ability_score(abilities.get(ab)):
            abilities[ab] += val

    # CRB pp. 566-567: Fatigued imposes -2 Str/-2 Dex; Exhausted imposes -6 Str/-6 Dex (penalties min score 1).
    fatigue_st = str(st.get("fatigue_state") or "none").lower()
    if fatigue_st == "fatigued":
        if not _is_non_ability_score(abilities.get("str")):
            abilities["str"] = max(1, abilities["str"] - 2)
        if not _is_non_ability_score(abilities.get("dex")):
            abilities["dex"] = max(1, abilities["dex"] - 2)
    elif fatigue_st == "exhausted":
        if not _is_non_ability_score(abilities.get("str")):
            abilities["str"] = max(1, abilities["str"] - 6)
        if not _is_non_ability_score(abilities.get("dex")):
            abilities["dex"] = max(1, abilities["dex"] - 6)

    mods = {ab: _ability_mod(abilities[ab]) for ab in ABILITIES}

    entries: List[Dict[str, Any]] = []
    if st["armor_bonus"] > 0:
        entries.append({"target": "ac", "source": "base:armor", "bonusType": "armor", "value": st["armor_bonus"]})
    if st["shield_bonus"] > 0:
        entries.append({"target": "ac", "source": "base:shield", "bonusType": "shield", "value": st["shield_bonus"]})

    # CRB p. 568: Shaken / Frightened / Panicked impose -2 penalty on all saving throws.
    fear_st = str(st.get("fear_state") or "none").lower()
    if fear_st in ("shaken", "frightened", "panicked"):
        for sv in ("fort", "ref", "will"):
            entries.append({"target": sv, "source": "condition:fear", "bonusType": "penalty", "value": -2})

    suppressed_item_set = set(suppressed_items)
    for iid, it in st["items"].items():
        if iid in suppressed_item_set:
            continue
        tgt = it["target"]
        if tgt == "all-saves":
            for sv in ("fort", "ref", "will"):
                entries.append({"target": sv, "source": f"item:{it['id']}", "bonusType": it["bonusType"], "value": it["value"]})
        elif tgt in ("ac", "fort", "ref", "will"):
            entries.append({"target": tgt, "source": f"item:{it['id']}", "bonusType": it["bonusType"], "value": it["value"]})

    suppressed_buffs: List[str] = []
    active_buff_ids = sorted(st["buffs"].keys())
    for bid in active_buff_ids:
        b = st["buffs"][bid]
        if in_amf and _is_suppressed_in_amf(b["abilityKind"]):
            suppressed_buffs.append(bid)
            continue
        tgt = b["target"]
        if tgt == "all-saves":
            for sv in ("fort", "ref", "will"):
                entries.append({"target": sv, "source": f"buff:{bid}", "bonusType": b["bonusType"], "value": b["value"]})
        elif tgt in ("ac", "fort", "ref", "will"):
            entries.append({"target": tgt, "source": f"buff:{bid}", "bonusType": b["bonusType"], "value": b["value"]})

    resolved = _resolve_bonus_ledger(entries)
    ac = st["base_ac"] + mods["dex"] + resolved.get("ac", 0)
    saves = {
        "fort": st["base_saves"]["fort"] + mods["con"] + resolved.get("fort", 0),
        "ref": st["base_saves"]["ref"] + mods["dex"] + resolved.get("ref", 0),
        "will": st["base_saves"]["will"] + mods["wis"] + resolved.get("will", 0),
    }

    hp = st["current_hp"]
    nl = st["nonlethal"]
    temp_hp = max(0, int(st.get("temp_hp", 0)))
    eff_hp_for_nl = hp + temp_hp
    con = 0 if _is_non_ability_score(abilities.get("con")) else int(abilities["con"])
    if st["is_undead"]:
        # Bestiary p. 316: undead are destroyed at 0 HP or below (never dying/disabled/unconscious/staggered from nonlethal) (O6).
        dead = hp <= 0
        dying = False
        disabled = False
        unconscious = False
        staggered = False
    else:
        dead = hp <= -con
        dying = (not dead) and (hp < 0)
        disabled = (not dead) and (hp == 0) and (nl == 0)
        # CRB pp. 190-191: Living creature is unconscious when dying OR when nonlethal exceeds current HP + Temp HP
        # (including hp + temp_hp == 0 with nl > 0); staggered when nonlethal == current HP + Temp HP (> 0).
        unconscious = dying or ((not dead) and nl > eff_hp_for_nl)
        staggered = (not unconscious) and (not dead) and (nl == eff_hp_for_nl and eff_hp_for_nl > 0)

    return {
        "stepIndex": step_idx,
        "op": op,
        "currentHp": int(hp),
        "maxHp": int(st["max_hp"]),
        "nonlethal": int(nl),
        "tempHp": int(st["temp_hp"]),
        "bleed": int(st["bleed"]),
        "staggered": staggered,
        "unconscious": unconscious,
        "disabled": disabled,
        "dying": dying,
        "dead": dead,
        "inAmf": in_amf,
        "fearState": st["fear_state"],
        "fatigueState": st["fatigue_state"],
        "abilities": abilities,
        "ac": int(ac),
        "totalSaves": saves,
        "activeBuffIds": active_buff_ids,
        "amfSuppressedBuffIds": suppressed_buffs,
        "amfSuppressedItemIds": suppressed_items,
        "equippedItemIds": sorted(st["items"].keys()),
    }


def generate_stateful_mutation_case(ctx: OracleContext, seed: int, case_id: str, rng: random.Random) -> Dict[str, Any]:
    del ctx
    hit_dice = rng.randint(4, 12)
    max_hp = rng.randint(24, 90)
    base_ab = _base_abilities_point_buy_safe(rng)
    base_saves = {"fort": rng.randint(2, 10), "ref": rng.randint(2, 10), "will": rng.randint(2, 10)}
    armor_bonus = rng.choice((0, 4, 6))
    shield_bonus = rng.choice((0, 2))
    is_undead = rng.random() < 0.15

    initial_items = [
        {"id": "cloak_1", "name": "Cloak of Resistance +2", "slot": "shoulders", "bonusType": "resistance", "target": "all-saves", "value": 2},
    ]
    initial_buffs = [
        {"id": "buff_ex", "name": "Rage (Ex)", "abilityKind": "ex", "target": "will", "bonusType": "morale", "value": 2},
    ]

    state: Dict[str, Any] = {
        "hit_dice": hit_dice,
        "max_hp": max_hp,
        "current_hp": max_hp,
        "nonlethal": 0,
        "temp_hp": 0,
        "bleed": 0,
        "in_amf": False,
        "fear_state": "none",
        "fatigue_state": "none",
        "base_abilities": dict(base_ab),
        "base_saves": dict(base_saves),
        "base_ac": 10,
        "armor_bonus": armor_bonus,
        "shield_bonus": shield_bonus,
        "is_undead": is_undead,
        "items": {it["id"]: dict(it) for it in initial_items},
        "buffs": {b["id"]: dict(b) for b in initial_buffs},
    }

    extra_items = [
        {"id": "ring_def_2", "name": "Ring of Protection +2", "slot": "ring", "bonusType": "deflection", "target": "ac", "value": 2},
        {"id": "belt_con_4", "name": "Belt of Mighty Constitution +4", "slot": "belt", "bonusType": "enhancement", "target": "con", "value": 4},
        {"id": "cloak_4", "name": "Cloak of Resistance +4", "slot": "shoulders", "bonusType": "resistance", "target": "all-saves", "value": 4},
    ]
    extra_buffs = [
        {"id": "buff_sp", "name": "Shield of Faith (Divine)", "abilityKind": "spell_divine", "target": "ac", "bonusType": "deflection", "value": 3},
        {"id": "buff_su", "name": "Barkskin (Spell)", "abilityKind": "spell_divine", "target": "ac", "bonusType": "naturalArmorEnhancement", "value": 3},
        {"id": "buff_sla", "name": "Heroism (Sp)", "abilityKind": "sp", "target": "all-saves", "bonusType": "morale", "value": 2},
    ]

    # Build a diverse 6–9 step sequence guaranteeing nonlethal==hp / >hp boundary AND undo_last
    steps: List[Dict[str, Any]] = []
    n_random = rng.randint(4, 6)
    for _ in range(n_random):
        op = rng.choice(
            [
                "equip_item",
                "unequip_item",
                "apply_buff",
                "expire_buff",
                "deal_lethal_damage",
                "deal_nonlethal_damage",
                "apply_bleed",
                "tick_bleed",
                "magical_heal",
                "toggle_amf",
                "escalate_fear",
                "escalate_fatigue",
            ]
        )
        if op == "equip_item":
            steps.append({"op": op, "item": rng.choice(extra_items)})
        elif op == "unequip_item":
            steps.append({"op": op, "itemId": rng.choice(["cloak_1", "ring_def_2", "belt_con_4", "cloak_4"])})
        elif op == "apply_buff":
            steps.append({"op": op, "buff": rng.choice(extra_buffs)})
        elif op == "expire_buff":
            steps.append({"op": op, "buffId": rng.choice(["buff_ex", "buff_sp", "buff_su", "buff_sla"])})
        elif op == "deal_lethal_damage":
            steps.append({"op": op, "amount": rng.randint(4, max(8, max_hp // 2)), "damageType": "slashing"})
        elif op == "deal_nonlethal_damage":
            steps.append({"op": op, "amount": rng.randint(4, max(8, max_hp // 2))})
        elif op == "apply_bleed":
            steps.append({"op": op, "amount": rng.randint(2, 6)})
        elif op == "tick_bleed":
            steps.append({"op": op})
        elif op == "magical_heal":
            steps.append({"op": op, "amount": rng.randint(5, 20)})
        elif op == "toggle_amf":
            steps.append({"op": op, "inAmf": rng.random() < 0.6})
        elif op == "escalate_fear":
            steps.append({"op": op, "incoming": rng.choice(["shaken", "frightened", "panicked"])})
        else:
            steps.append({"op": op, "incoming": rng.choice(["fatigued", "exhausted"])})

    # Always exercise exact staggered/unconscious nonlethal boundary + undo restoration
    steps.append({"op": "deal_nonlethal_damage", "amount": max_hp})
    steps.append({"op": "undo_last"})
    steps.append({"op": "toggle_amf", "inAmf": True})
    steps.append({"op": "undo_last"})

    history: List[Dict[str, Any]] = []
    snapshots: List[Dict[str, Any]] = []
    undo_count = 0
    undo_restored_exact = True

    for idx, step in enumerate(steps):
        op = step["op"]
        if op == "undo_last":
            undo_count += 1
            if history:
                prev_state, prev_snap = history.pop()
                state = copy.deepcopy(prev_state)
                restored_snap = _snapshot_state(idx, op, state)
                # Compare every semantic field except stepIndex & op
                for k, v in prev_snap.items():
                    if k in ("stepIndex", "op"):
                        continue
                    if restored_snap[k] != v:
                        undo_restored_exact = False
                snapshots.append(restored_snap)
            else:
                snapshots.append(_snapshot_state(idx, op, state))
            continue

        pre_state = copy.deepcopy(state)
        pre_snap = _snapshot_state(idx, op, state)
        history.append((pre_state, pre_snap))

        if op == "equip_item":
            old_con_mod = _effective_con_mod_for_state(state)
            it = step["item"]
            state["items"][it["id"]] = dict(it)
            _sync_con_hp_delta(state, old_con_mod)
        elif op == "unequip_item":
            old_con_mod = _effective_con_mod_for_state(state)
            state["items"].pop(step["itemId"], None)
            _sync_con_hp_delta(state, old_con_mod)
        elif op == "apply_buff":
            b = step["buff"]
            state["buffs"][b["id"]] = dict(b)
        elif op == "expire_buff":
            state["buffs"].pop(step["buffId"], None)
        elif op == "deal_lethal_damage":
            dmg = max(0, int(step["amount"]))
            if state["temp_hp"] > 0:
                absorbed = min(state["temp_hp"], dmg)
                state["temp_hp"] -= absorbed
                dmg -= absorbed
            state["current_hp"] -= dmg
        elif op == "deal_nonlethal_damage":
            if not state["is_undead"]:
                new_nl = state["nonlethal"] + max(0, int(step["amount"]))
                # CRB p. 191: Nonlethal damage in excess of current max HP converts to lethal damage
                if new_nl > state["max_hp"]:
                    overflow = new_nl - state["max_hp"]
                    state["nonlethal"] = state["max_hp"]
                    if state["temp_hp"] > 0:
                        absorbed = min(state["temp_hp"], overflow)
                        state["temp_hp"] -= absorbed
                        overflow -= absorbed
                    state["current_hp"] -= overflow
                else:
                    state["nonlethal"] = new_nl
        elif op == "apply_bleed":
            if not state["is_undead"]:
                state["bleed"] = max(state["bleed"], int(step["amount"]))
        elif op == "tick_bleed":
            if not state["is_undead"] and state["bleed"] > 0:
                dmg = int(state["bleed"])
                if state["temp_hp"] > 0:
                    absorbed = min(state["temp_hp"], dmg)
                    state["temp_hp"] -= absorbed
                    dmg -= absorbed
                state["current_hp"] -= dmg
        elif op == "magical_heal":
            # CRB pp. 191, 244, 262; OA p. 10: Magical positive healing is blocked inside AMF, on dead targets,
            # and on undead; Kineticist Burn nonlethal (`burn_points * char_level`) cannot be healed until 8h rest.
            raw_eff_con = pre_snap["abilities"].get("con")
            eff_con = 0 if _is_non_ability_score(raw_eff_con) else int(raw_eff_con)
            is_dead_now = (state["current_hp"] <= 0) if state["is_undead"] else (state["current_hp"] <= -eff_con)
            if (not state["in_amf"]) and (not state["is_undead"]) and (not is_dead_now):
                amt = max(0, int(step["amount"]))
                state["current_hp"] = min(state["max_hp"], state["current_hp"] + amt)
                burn_pts = max(0, int(state.get("burn_points", 0)))
                char_lvl = max(1, int(state.get("character_level", state.get("hit_dice", 1))))
                state["nonlethal"] = apply_nonlethal_healing(
                    state["nonlethal"],
                    amt,
                    burn_points=burn_pts,
                    character_level=char_lvl,
                    is_full_8h_rest=False,
                )
                state["bleed"] = 0
        elif op == "toggle_amf":
            old_con_mod = _effective_con_mod_for_state(state)
            state["in_amf"] = bool(step["inAmf"])
            _sync_con_hp_delta(state, old_con_mod)
        elif op == "escalate_fear":
            if not state["is_undead"]:
                state["fear_state"] = escalate_fear(state["fear_state"], str(step["incoming"]))
        elif op == "escalate_fatigue":
            if not state["is_undead"]:
                state["fatigue_state"] = escalate_fatigue(state["fatigue_state"], str(step["incoming"]))

        snapshots.append(_snapshot_state(idx, op, state))

    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "stateful_mutation",
        "subfamily": "nonlethal_amf_undo_sequence",
        "profiles": ["amf_stacking", "stateful_mutations"],
        "original_book_verified": False,
        "input": {
            "hitDice": hit_dice,
            "maxHp": max_hp,
            "baseAbilities": base_ab,
            "baseSaves": base_saves,
            "baseAc": 10,
            "armorBonus": armor_bonus,
            "shieldBonus": shield_bonus,
            "isUndead": is_undead,
            "initialItems": initial_items,
            "initialBuffs": initial_buffs,
            "steps": steps,
        },
        "expected": {
            "stepSnapshots": snapshots,
            "finalState": snapshots[-1],
            "undoStepsCount": undo_count,
            "undoRestoredExact": undo_restored_exact,
            "original_book_verified": False,
        },
    }


# ---------------------------------------------------------------------------
# Wave-18 Extended RAW Oracle Families (100% Opt-In & Backward Compatible)
# ---------------------------------------------------------------------------

PF1_DAMAGE_DIE_LADDER: Tuple[str, ...] = (
    "1",
    "1d2",
    "1d3",
    "1d4",
    "1d6",
    "1d8",
    "1d10",
    "2d6",
    "2d8",
    "3d6",
    "3d8",
    "4d6",
    "4d8",
    "6d6",
    "6d8",
    "8d6",
    "8d8",
    "12d6",
    "12d8",
    "16d6",
    "16d8",
)

SIZE_INDEX_ORDER: Dict[str, int] = {
    "Fine": 0,
    "Diminutive": 1,
    "Tiny": 2,
    "Small": 3,
    "Medium": 4,
    "Large": 5,
    "Huge": 6,
    "Gargantuan": 7,
    "Colossal": 8,
}
SIZE_NAMES_BY_INDEX: Tuple[str, ...] = (
    "Fine",
    "Diminutive",
    "Tiny",
    "Small",
    "Medium",
    "Large",
    "Huge",
    "Gargantuan",
    "Colossal",
)

# CRB p. 212 pre-polymorph ability score adjustments to Medium (Small & Medium = 0/0/0)
PRE_POLYMORPH_SIZE_ADJUSTMENTS: Dict[str, Dict[str, int]] = {
    "Fine": {"str": 10, "dex": -8, "con": 0},
    "Diminutive": {"str": 8, "dex": -6, "con": 0},
    "Tiny": {"str": 4, "dex": -4, "con": 0},
    "Small": {"str": 0, "dex": 0, "con": 0},
    "Medium": {"str": 0, "dex": 0, "con": 0},
    "Large": {"str": -4, "dex": 2, "con": -2},
    "Huge": {"str": -8, "dex": 4, "con": -4},
    "Gargantuan": {"str": -12, "dex": 4, "con": -6},
    "Colossal": {"str": -16, "dex": 4, "con": -8},
}


def _parse_die_parts(expr: str) -> Optional[Tuple[int, int]]:
    norm = str(expr or "").strip().lower()
    if norm.startswith("d") and norm[1:].isdigit():
        norm = "1" + norm
    if "d" not in norm:
        return None
    left, right = norm.split("d", 1)
    if left.isdigit() and right.isdigit():
        c, s = int(left), int(right)
        if c > 0 and s > 0:
            return (c, s)
    return None


def _step_chart_offset(die: str, chart_steps: int) -> str:
    norm = str(die or "").strip().lower()
    if norm.startswith("d") and norm[1:].isdigit():
        norm = "1" + norm
    if chart_steps == 0:
        return norm
    max_idx = len(PF1_DAMAGE_DIE_LADDER) - 1
    if norm in PF1_DAMAGE_DIE_LADDER:
        idx = PF1_DAMAGE_DIE_LADDER.index(norm)
        return PF1_DAMAGE_DIE_LADDER[max(0, min(max_idx, idx + chart_steps))]

    parts = _parse_die_parts(norm)
    if parts is None:
        return norm
    count, sides = parts

    # Paizo May 2015 Size FAQ (#v5748eaic9t3f) non-ladder conversions:
    # 1d12 -> 2d6; Nd12 -> (2N)d6
    if sides == 12:
        return _step_chart_offset(f"{count * 2}d6", chart_steps)
    # 2d4 -> 1d8; even Nd4 -> (N/2)d8; 3d4 -> 2d6
    if sides == 4 and count >= 2:
        if count % 2 == 0:
            return _step_chart_offset(f"{count // 2}d8", chart_steps)
        if count == 3:
            return _step_chart_offset("2d6", chart_steps)
        equiv_sixes = max(2, int(round((count * 2.5) / 3.5)))
        return _step_chart_offset(f"{equiv_sixes}d6", chart_steps)
    # 2d10 -> scale 1d10 on chart and multiply die count by N (FAQ: 2d10 up +2 -> 4d8, down -1 -> 2d8, down -2 -> 2d6)
    if sides == 10 and count >= 2:
        idx_1d10 = PF1_DAMAGE_DIE_LADDER.index("1d10")
        base_stepped = PF1_DAMAGE_DIE_LADDER[max(0, min(max_idx, idx_1d10 + chart_steps))]
        sp = _parse_die_parts(base_stepped)
        if sp is not None:
            return f"{sp[0] * count}d{sp[1]}"
        return base_stepped
    # Non-ladder Nd6 / Nd8 (e.g. Carnivorous Crystal 7d8): bracket adjacent same-die entries
    if sides in (6, 8):
        same_die = [
            (i, p[0])
            for i, entry in enumerate(PF1_DAMAGE_DIE_LADDER)
            for p in (_parse_die_parts(entry),)
            if p is not None and p[1] == sides
        ]
        lower_idx = same_die[0][0]
        upper_idx = same_die[-1][0]
        for i in range(len(same_die) - 1):
            lo_idx, lo_cnt = same_die[i]
            hi_idx, hi_cnt = same_die[i + 1]
            if lo_cnt < count < hi_cnt:
                lower_idx, upper_idx = lo_idx, hi_idx
                break
        if count > same_die[-1][1]:
            factor = (2 ** ((abs(chart_steps) + 1) // 2))
            scaled = int(round(count * factor)) if chart_steps > 0 else max(1, int(round(count / factor)))
            return f"{scaled}d{sides}"
        if chart_steps > 0:
            if chart_steps == 1:
                return PF1_DAMAGE_DIE_LADDER[upper_idx]
            if chart_steps == 2:
                return PF1_DAMAGE_DIE_LADDER[min(max_idx, upper_idx + 2)]
            return PF1_DAMAGE_DIE_LADDER[min(max_idx, upper_idx + 4)]
        down = abs(chart_steps)
        if down == 1:
            return PF1_DAMAGE_DIE_LADDER[lower_idx]
        return PF1_DAMAGE_DIE_LADDER[max(0, lower_idx - (down - 1) * 2)]
    return norm


def _threshold_ladder_idx(die: str) -> int:
    norm = str(die or "").strip().lower()
    if norm.startswith("d") and norm[1:].isdigit():
        norm = "1" + norm
    if norm in PF1_DAMAGE_DIE_LADDER:
        return PF1_DAMAGE_DIE_LADDER.index(norm)
    if norm == "1d12":
        return PF1_DAMAGE_DIE_LADDER.index("2d6")
    if norm == "2d4":
        return PF1_DAMAGE_DIE_LADDER.index("1d8")
    parts = _parse_die_parts(norm)
    if parts is None:
        return PF1_DAMAGE_DIE_LADDER.index("1d8")
    avg = parts[0] * (parts[1] + 1) / 2.0
    if avg <= 3.5:
        return PF1_DAMAGE_DIE_LADDER.index("1d6")
    if avg <= 4.5:
        return PF1_DAMAGE_DIE_LADDER.index("1d8")
    return PF1_DAMAGE_DIE_LADDER.index("2d6")


def scale_damage_die_by_size(
    base_die: str,
    initial_size: str = "Medium",
    size_delta: int = 0,
    *,
    is_strong_jaw: bool = False,
) -> str:
    """Exact CRB Table 6-5 & Paizo May 2015 Size FAQ (#v5748eaic9t3f) damage die scaling.

    - Increasing 1 size category: +1 chart step if current size <= Small OR die <= 1d6; else +2 steps.
    - Decreasing 1 size category: -1 chart step if current size <= Medium OR die <= 1d8; else -2 steps.
    - APG p. 247 Strong Jaw on Gargantuan/Colossal creatures doubles natural attack damage dice.
    """
    norm = str(base_die or "").strip().lower()
    if norm.startswith("d") and norm[1:].isdigit():
        norm = "1" + norm
    delta = int(size_delta)
    if delta == 0:
        return norm
    if is_strong_jaw and delta > 0 and initial_size in ("Gargantuan", "Colossal"):
        parts = _parse_die_parts(norm)
        if parts is not None:
            return f"{parts[0] * 2}d{parts[1]}"
        return "2" if norm == "1" else norm

    direction = 1 if delta > 0 else -1
    cur_die = norm
    cur_size_idx = SIZE_INDEX_ORDER.get(initial_size, 4)
    idx_1d6 = PF1_DAMAGE_DIE_LADDER.index("1d6")
    idx_1d8 = PF1_DAMAGE_DIE_LADDER.index("1d8")

    for _ in range(abs(delta)):
        t_idx = _threshold_ladder_idx(cur_die)
        if direction > 0:
            chart_steps = 1 if (cur_size_idx <= SIZE_INDEX_ORDER["Small"] or t_idx <= idx_1d6) else 2
            cur_die = _step_chart_offset(cur_die, chart_steps)
            cur_size_idx = min(SIZE_INDEX_ORDER["Colossal"], cur_size_idx + 1)
        else:
            chart_steps = -1 if (cur_size_idx <= SIZE_INDEX_ORDER["Medium"] or t_idx <= idx_1d8) else -2
            cur_die = _step_chart_offset(cur_die, chart_steps)
            cur_size_idx = max(SIZE_INDEX_ORDER["Fine"], cur_size_idx - 1)
    return cur_die


def _crb_table_9_1_concentration_dc(
    trigger: str,
    spell_level: int,
    *,
    damage_taken: int = 0,
    grappler_cmb: int = 0,
    distracting_spell_save_dc: int = 0,
) -> int:
    """Exact PF1e CRB p. 206 Table 9-1 base Concentration DC before Psychic Thought +10."""
    sl = int(spell_level)
    if trigger == "cast_defensively":
        return 15 + 2 * sl
    if trigger == "injury":
        return 10 + int(damage_taken) + sl
    if trigger == "continuous_damage":
        return 10 + (int(damage_taken) // 2) + sl
    if trigger == "grappled":
        return 10 + int(grappler_cmb) + sl
    if trigger == "violent_motion":
        return 15 + sl
    if trigger == "distracting_spell":
        return int(distracting_spell_save_dc) + sl
    raise ValueError(f"Unknown CRB Table 9-1 concentration trigger: {trigger!r}")


def generate_concentration_psychic_case(
    ctx: OracleContext, seed: int, case_id: str, rng: random.Random
) -> Dict[str, Any]:
    """Wave-18 Oracle Family: CRB Table 9-1 Concentration + Occult Adventures Psychic Thought/Emotion."""
    del ctx
    tradition = rng.choice(["psychic", "psychic", "psychic", "arcane"])
    trigger = rng.choice(
        [
            "cast_defensively",
            "injury",
            "continuous_damage",
            "grappled",
            "violent_motion",
            "distracting_spell",
        ]
    )
    spell_level = rng.randint(1, 9)
    caster_level = rng.randint(max(1, spell_level * 2 - 1), 20)
    casting_stat_mod = rng.randint(2, 10)
    extra_conc_bonus = rng.choice((0, 0, 2, 4))
    damage_taken = rng.randint(3, 45) if trigger in ("injury", "continuous_damage") else 0
    grappler_cmb = rng.randint(6, 28) if trigger == "grappled" else 0
    distracting_dc = rng.randint(14, 26) if trigger == "distracting_spell" else 0

    has_thought = rng.random() < 0.85
    has_emotion = rng.random() < 0.85
    centered = rng.random() < 0.30
    # Exercise all 4 combinations of (Logical Spell, Intuitive Spell) explicitly
    has_logical_spell = rng.random() < 0.40
    has_intuitive_spell = rng.random() < 0.40
    has_emotion_immunity = rng.random() < 0.15
    in_silence = rng.random() < 0.25
    armor_asf_pct = float(rng.choice((0, 15, 25, 35)))

    cond_pool = ["none", "shaken", "frightened", "panicked", "cowering"]
    picked_cond = rng.choice(cond_pool)
    active_conditions: Tuple[str, ...] = () if picked_cond == "none" else (picked_cond,)

    base_dc = _crb_table_9_1_concentration_dc(
        trigger,
        spell_level,
        damage_taken=damage_taken,
        grappler_cmb=grappler_cmb,
        distracting_spell_save_dc=distracting_dc,
    )

    p_ctx = PsychicCastContext(
        spell_level=spell_level,
        caster_level=caster_level,
        casting_stat_mod=casting_stat_mod,
        centered=centered,
        has_thought_component=has_thought,
        has_emotion_component=has_emotion,
        armor_asf_pct=armor_asf_pct,
        in_silence=in_silence,
        cast_defensively=(trigger == "cast_defensively"),
        grappled=(trigger == "grappled"),
        grappler_cmd=grappler_cmb,
        active_conditions=active_conditions,
        extra_concentration_bonus=extra_conc_bonus,
        disruption_dc_override=base_dc,
        has_logical_spell=has_logical_spell,
        has_intuitive_spell=has_intuitive_spell,
        has_emotion_immunity=has_emotion_immunity,
    )
    if tradition == "psychic":
        res = resolve_psychic_cast(p_ctx)
    else:
        res = resolve_arcane_cast(p_ctx, has_verbal=True, has_somatic=True)

    d20_roll = rng.choice([1, 20, rng.randint(2, 19), rng.randint(2, 19)])
    conc_passed = bool(
        res.can_cast
        and (
            (not res.concentration_check_needed)
            or ((d20_roll + res.concentration_bonus) >= res.concentration_dc)
        )
    )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "concentration_psychic",
        "subfamily": f"{tradition}_{trigger}",
        "profiles": ["spells_metamagic"],
        "original_book_verified": False,
        "input": {
            "tradition": tradition,
            "trigger": trigger,
            "spellLevel": spell_level,
            "casterLevel": caster_level,
            "castingStatMod": casting_stat_mod,
            "extraConcentrationBonus": extra_conc_bonus,
            "damageTaken": damage_taken,
            "grapplerCmb": grappler_cmb,
            "distractingSpellSaveDc": distracting_dc,
            "hasThoughtComponent": has_thought,
            "hasEmotionComponent": has_emotion,
            "centered": centered,
            "hasLogicalSpell": has_logical_spell,
            "hasIntuitiveSpell": has_intuitive_spell,
            "hasEmotionImmunity": has_emotion_immunity,
            "inSilence": in_silence,
            "armorAsfPct": armor_asf_pct,
            "activeConditions": list(active_conditions),
            "d20Roll": d20_roll,
        },
        "expected": {
            "canCast": bool(res.can_cast),
            "blockedReason": res.blocked_reason,
            "ignoresAsf": bool(res.ignores_asf),
            "ignoresSilence": bool(res.ignores_silence),
            "effectiveAsfPct": float(res.effective_asf_pct),
            "baseConcentrationDc": int(base_dc),
            "thoughtDcPenalty": int(res.thought_dc_penalty),
            "concentrationCheckNeeded": bool(res.concentration_check_needed),
            "concentrationDc": int(res.concentration_dc),
            "concentrationBonus": int(res.concentration_bonus),
            "concentrationPassed": conc_passed,
            "concentrationPassProb": float(res.concentration_pass_prob),
            "overallCastSuccessProb": float(res.overall_cast_success_prob),
            "original_book_verified": False,
        },
    }


def generate_crit_and_immune_case(
    ctx: OracleContext, seed: int, case_id: str, rng: random.Random
) -> Dict[str, Any]:
    """Wave-18 Oracle Family: Nat 1/20, Crit Threat/Confirm, Critical Focus +4, Crit Immunity, Vital Strike."""
    del ctx
    target_kind = rng.choice(
        ["humanoid", "humanoid", "elemental", "ooze", "swarm", "incorporeal_no_gt", "incorporeal_gt"]
    )
    attack_bonus = rng.randint(4, 24)
    target_ac = rng.randint(14, 34)
    crit_range_min = rng.choice((15, 18, 19, 20))
    crit_mult = rng.choice((2, 3, 4))
    has_critical_focus = rng.random() < 0.50
    confirm_misc_bonus = rng.choice((0, 0, 2))

    # Deliberately oversample nat 1, nat 20, and exact crit_range_min boundaries
    attack_d20 = rng.choice([1, 20, crit_range_min, max(2, crit_range_min - 1), rng.randint(2, 19)])
    confirm_d20 = rng.choice([1, 20, rng.randint(2, 19), rng.randint(2, 19)])

    weapon_dice_roll = rng.randint(3, 18)
    static_bonus = rng.randint(2, 18)
    bonus_dice_dmg = rng.choice((0, 4, 7))
    precision_dmg = rng.choice((0, 7, 14, 21))
    vital_strike_mult = rng.choice((1, 2, 3, 4))

    mats: Set[str] = {"magic"}
    if target_kind == "incorporeal_gt":
        mats.add("ghost_touch")

    is_swarm = target_kind == "swarm"
    is_incorp = target_kind in ("incorporeal_no_gt", "incorporeal_gt")
    ctype = "elemental" if target_kind == "elemental" else ("ooze" if target_kind == "ooze" else "humanoid")
    tgt = _make_unit(
        2,
        1,
        f"CritTgt_{target_kind}",
        ac=target_ac,
        ctype=ctype,
        is_swarm=is_swarm,
        is_incorporeal=is_incorp,
        precision_immune=(target_kind in ("elemental", "ooze", "swarm", "incorporeal_no_gt")),
    )

    # CRB p. 184: Natural 1 always misses; Natural 20 always hits
    is_nat1_miss = attack_d20 == 1
    is_nat20_hit = attack_d20 == 20
    hits = is_nat20_hit or ((not is_nat1_miss) and (attack_d20 + attack_bonus >= target_ac))
    threatens_crit = bool(hits and (attack_d20 >= crit_range_min))
    target_crit_immune = bool(is_crit_immune(tgt, frozenset(mats)))
    confirm_bonus = attack_bonus + (4 if has_critical_focus else 0) + confirm_misc_bonus
    confirmed_crit = bool(
        threatens_crit
        and resolve_crit_confirmation(
            threat_d20=attack_d20,
            crit_range_min=crit_range_min,
            confirm_d20=confirm_d20,
            confirm_bonus=confirm_bonus,
            target_ac=target_ac,
            target_crit_immune=target_crit_immune,
        )
    )

    if hits:
        eff_prec = 0.0 if tgt.spec.precision_immune else float(precision_dmg)
        non_prec_f, prec_f = compute_hit_damage(
            base_weapon_dmg=float(weapon_dice_roll + static_bonus),
            multipliers=[crit_mult] if confirmed_crit else [1],
            precision_dmg=eff_prec,
            bonus_dice_dmg=float(bonus_dice_dmg),
            vital_strike_mult=vital_strike_mult,
            weapon_dice_dmg=float(weapon_dice_roll),
        )
        vs_extra = int(round(compute_vital_strike_extra_dice(float(weapon_dice_roll), vital_strike_mult)))
        non_prec_dmg = int(round(non_prec_f))
        prec_dmg_out = int(round(prec_f))
    else:
        vs_extra = 0
        non_prec_dmg = 0
        prec_dmg_out = 0

    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "crit_and_immune",
        "subfamily": target_kind,
        "profiles": ["combat_dr_er", "swarms_regen"] if is_swarm or is_incorp else ["combat_dr_er"],
        "original_book_verified": False,
        "input": {
            "targetKind": target_kind,
            "targetType": ctype,
            "targetIsSwarm": is_swarm,
            "targetIsIncorporeal": is_incorp,
            "weaponMaterials": sorted(mats),
            "attackBonus": attack_bonus,
            "targetAc": target_ac,
            "critRangeMin": crit_range_min,
            "critMult": crit_mult,
            "hasCriticalFocus": has_critical_focus,
            "confirmMiscBonus": confirm_misc_bonus,
            "attackD20": attack_d20,
            "confirmD20": confirm_d20,
            "weaponDiceRoll": weapon_dice_roll,
            "staticBonus": static_bonus,
            "bonusDiceDamage": bonus_dice_dmg,
            "precisionDamage": precision_dmg,
            "vitalStrikeMult": vital_strike_mult,
        },
        "expected": {
            "hits": hits,
            "isNat1AutoMiss": is_nat1_miss,
            "isNat20AutoHit": is_nat20_hit,
            "threatensCrit": threatens_crit,
            "targetCritImmune": target_crit_immune,
            "confirmBonus": confirm_bonus,
            "confirmedCrit": confirmed_crit,
            "vitalStrikeExtraDamage": vs_extra,
            "nonPrecisionDamage": non_prec_dmg,
            "precisionDamage": prec_dmg_out,
            "totalDamage": non_prec_dmg + prec_dmg_out,
            "original_book_verified": False,
        },
    }


def generate_polymorph_size_ladder_case(
    ctx: OracleContext, seed: int, case_id: str, rng: random.Random
) -> Dict[str, Any]:
    """Wave-18 Oracle Family: CRB Table 6-5 / May 2015 Size FAQ dice + CRB p.212 pre-polymorph shifts + Cave Druid Ooze 0 NA."""
    del ctx
    base_die = rng.choice(
        [
            "1d2", "1d3", "1d4", "1d6", "1d8", "1d10", "1d12",
            "2d4", "2d6", "2d8", "2d10", "3d6", "3d8", "4d6", "4d8", "6d6", "7d8", "12d6",
        ]
    )
    base_size = rng.choice(list(SIZE_NAMES_BY_INDEX))
    form_preset = rng.choice(
        [
            ("none", base_size, 0, False),
            ("beast_shape_2_large", "Large", 4, True),
            ("beast_shape_3_huge", "Huge", 6, True),
            ("cave_druid_ooze_carnivorous_crystal", "Medium", 0, True),
            ("cave_druid_ooze_gelatinous_cube", "Large", 0, True),
        ]
    )
    form_id, form_target_size, form_na, poly_active = form_preset
    enlarge_person_active = rng.random() < 0.50
    strong_jaw_active = rng.random() < 0.55
    lead_blades_active = (not strong_jaw_active) and (rng.random() < 0.35)

    # SizeStackingLedger (formal/PF1e/CombatRules.lean `resolveSizeIncreaseSteps`)
    ledger = SizeStackingLedger()
    if enlarge_person_active:
        ledger.apply_actual_size(1)
    poly_size_delta = (SIZE_INDEX_ORDER[form_target_size] - SIZE_INDEX_ORDER[base_size]) if poly_active else 0
    if poly_active:
        ledger.apply_polymorph(poly_size_delta)
    if strong_jaw_active:
        ledger.apply_effective_size(2)
    elif lead_blades_active:
        ledger.apply_effective_size(1)

    actual_steps = ledger.active_actual_steps()
    effective_steps = ledger.effective_size_delta
    total_size_steps = actual_steps + effective_steps
    # Polymorph forms already define their form's base natural attack die at form_target_size,
    # whereas non-polymorph actual size shifts scale from base_size.
    # APG p. 247: Apply actual size shifts first, then Strong Jaw (+2 effective or 2x dice at Gargantuan/Colossal)
    # even when actual_steps > 0!
    die_after_actual = scale_damage_die_by_size(
        base_die,
        initial_size=base_size,
        size_delta=actual_steps,
        is_strong_jaw=False,
    )
    size_after_actual = SIZE_NAMES_BY_INDEX[max(0, min(8, SIZE_INDEX_ORDER[base_size] + actual_steps))]
    scaled_from_base = scale_damage_die_by_size(
        die_after_actual,
        initial_size=size_after_actual,
        size_delta=effective_steps,
        is_strong_jaw=strong_jaw_active,
    )
    strong_jaw_only_die = scale_damage_die_by_size(
        base_die,
        initial_size=form_target_size if poly_active else base_size,
        size_delta=(2 if strong_jaw_active else 0),
        is_strong_jaw=strong_jaw_active,
    )

    pre_poly_adj = dict(PRE_POLYMORPH_SIZE_ADJUSTMENTS[base_size]) if poly_active else {"str": 0, "dex": 0, "con": 0}

    # Polymorph AC & exact NA replacement via engine.sim.resolve_live_polymorph_ac (CRB p. 212)
    racial_na = rng.choice((0, 2, 4))
    amulet_na_enh = rng.choice((0, 2, 4))
    armor_bonus = rng.choice((0, 6, 9))
    shield_bonus = rng.choice((0, 2))
    ring_deflect = rng.choice((0, 2, 3))
    effective_size_name = (
        form_target_size
        if poly_active
        else SIZE_NAMES_BY_INDEX[max(0, min(8, SIZE_INDEX_ORDER[base_size] + actual_steps))]
    )
    size_ac_mod = SIZE_MODS[effective_size_name][0]
    poly_ac = resolve_live_polymorph_ac(
        base_ac=10,
        melded_armor_bonus=armor_bonus,
        melded_shield_bonus=shield_bonus,
        continuous_deflection_bonus=ring_deflect,
        continuous_natural_bonus=amulet_na_enh,
        form_natural_armor=form_na,
        racial_natural_armor=racial_na,
        continuous_natural_is_enhancement=True,
        size_ac_mod=size_ac_mod,
        melds_gear=poly_active,
        polymorph_active=poly_active,
    )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "polymorph_size_ladder",
        "subfamily": form_id,
        "profiles": ["core_stats", "combat_dr_er"],
        "original_book_verified": False,
        "input": {
            "baseDie": base_die,
            "baseSize": base_size,
            "formId": form_id,
            "polymorphActive": poly_active,
            "formTargetSize": form_target_size,
            "formNaturalArmor": form_na,
            "enlargePersonActive": enlarge_person_active,
            "strongJawActive": strong_jaw_active,
            "leadBladesActive": lead_blades_active,
            "racialNaturalArmor": racial_na,
            "amuletNaturalArmorEnhancement": amulet_na_enh,
            "armorBonus": armor_bonus,
            "shieldBonus": shield_bonus,
            "ringDeflection": ring_deflect,
        },
        "expected": {
            "enlargePersonSuppressedByPolymorph": bool(poly_active and enlarge_person_active),
            "actualSizeSteps": int(actual_steps),
            "effectiveSizeSteps": int(effective_steps),
            "totalSizeSteps": int(total_size_steps),
            "effectiveSize": effective_size_name,
            "scaledDieFromBase": scaled_from_base,
            "strongJawOnlyDie": strong_jaw_only_die,
            "prePolymorphAdjustment": pre_poly_adj,
            "isCaveDruidOozeZeroNa": bool(form_id.startswith("cave_druid_ooze") and form_na == 0),
            "baseNaturalArmorNonStacking": int(form_na) if poly_active else int(racial_na),
            "activeNaturalArmor": int(poly_ac["active_natural_armor"]),
            "activeArmorBonus": int(poly_ac["active_armor_bonus"]),
            "activeShieldBonus": int(poly_ac["active_shield_bonus"]),
            "effectiveAc": int(poly_ac["effective_ac"]),
            "touchAc": int(poly_ac["touch_ac"]),
            "original_book_verified": False,
        },
    }


def generate_kineticist_burn_overflow_case(
    ctx: OracleContext, seed: int, case_id: str, rng: random.Random
) -> Dict[str, Any]:
    """Wave-18 Oracle Family: Kineticist Elemental Overflow tiers, 5%*burn fortification, Internal Buffer <=1/talent, immune_nonlethal."""
    del ctx
    level = rng.choice([2, 3, 5, 6, 8, 10, 11, 12, 15, 16, 18, 20])
    extra_other_levels = rng.choice((0, 0, 0, 2, 4))
    character_level = min(20, level + extra_other_levels)
    con_mod = rng.choice([-4, -2, 0, 2, 4, 5, 6, 8])
    dex_mod = rng.randint(1, 7)
    current_burn = rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 8])
    is_composite = rng.random() < 0.40
    blast_kind = rng.choice(["physical", "energy"])
    raw_infusion_burn = rng.randint(0, 4)
    raw_metakinesis_burn = rng.randint(0, 2)
    gather_mode = rng.choice(["none", "move", "full_round", "full_plus_move"])
    free_hands = rng.choice((2, 2, 2, 1, 0))
    used_move = rng.random() < 0.20
    internal_buffer_spent = rng.choice((0, 0, 1, 1, 2, 3))
    immune_nonlethal = rng.random() < 0.25

    k_state = KineticistState(
        level=level,
        con_mod=con_mod,
        dex_mod=dex_mod,
        current_burn=current_burn,
        is_composite=is_composite,
        blast_kind=blast_kind,
        raw_infusion_burn=raw_infusion_burn,
        raw_metakinesis_burn=raw_metakinesis_burn,
        gather_mode=gather_mode,
        hands_free=(free_hands >= 2),
        free_hands=free_hands,
        used_move_action_this_turn=used_move,
        character_level=character_level,
        internal_buffer_spent=internal_buffer_spent,
        immune_nonlethal=immune_nonlethal,
    )
    res = resolve_kinetic_blast(k_state, target_full_ac=20, target_touch_ac=12, target_sr=0)
    ov_before = elemental_overflow(level, current_burn)
    ov_after = elemental_overflow(level, res.total_burn_after)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "seed": seed,
        "caseId": case_id,
        "family": "kineticist_burn_overflow",
        "subfamily": (
            "immune_nonlethal"
            if immune_nonlethal
            else ("buffer_over_per_talent" if internal_buffer_spent > 1 else f"overflow_l{level}")
        ),
        "profiles": ["spells_metamagic", "stateful_mutations"],
        "original_book_verified": False,
        "input": {
            "kineticistLevel": level,
            "characterLevel": character_level,
            "conMod": con_mod,
            "dexMod": dex_mod,
            "currentBurn": current_burn,
            "isComposite": is_composite,
            "blastKind": blast_kind,
            "rawInfusionBurn": raw_infusion_burn,
            "rawMetakinesisBurn": raw_metakinesis_burn,
            "gatherMode": gather_mode,
            "freeHands": free_hands,
            "usedMoveActionThisTurn": used_move,
            "internalBufferSpent": internal_buffer_spent,
            "immuneNonlethal": immune_nonlethal,
        },
        "expected": {
            "canUseBlast": bool(res.can_use_blast),
            "blockedReason": res.blocked_reason,
            "maxBurnPerRound": int(max_burn_per_round(level)),
            "dailyBurnCap": int(daily_burn_cap(con_mod)),
            "infusionSpecialization": int(infusion_specialization(level)),
            "internalBufferCap": int(internal_buffer_cap(level)),
            "gatherPowerReduction": int(res.gather_power_reduction),
            "netBurn": int(res.net_burn),
            "totalBurnAfter": int(res.total_burn_after),
            "unhealableNonlethalDamage": int(res.unhealable_nonlethal_damage),
            "unhealableBurnFloor": int(unhealable_burn_floor(res.total_burn_after, character_level)),
            "nonlethalAfterMagicHeal": int(
                apply_nonlethal_healing(
                    res.unhealable_nonlethal_damage + 10,
                    20,
                    burn_points=res.total_burn_after,
                    character_level=character_level,
                    is_full_8h_rest=False,
                )
            ),
            "overflowAttackBonus": int(res.overflow_attack_bonus),
            "overflowDamageBonus": int(res.overflow_damage_bonus),
            "overflowStatBonusesBefore": list(ov_before["stat_bonuses_sorted"]),
            "overflowStatBonusesAfter": list(ov_after["stat_bonuses_sorted"]),
            "overflowFortificationChancePct": int(res.overflow_fortification_chance_pct),
            "original_book_verified": False,
        },
    }


def generate_case(
    ctx: OracleContext,
    *,
    seed: int,
    global_idx: int,
    families: Sequence[str],
    allowed_profiles: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Generate a single deterministic case indexed by `(seed, global_idx)`.

    Never emits a record whose `profiles` do not intersect `allowed_profiles` (O7).
    """
    if allowed_profiles is not None:
        eligible = [f for f in families if FAMILY_POSSIBLE_PROFILES.get(f, set()) & allowed_profiles]
        if not eligible:
            raise ValueError(
                f"No requested families {list(families)} can emit profiles {sorted(allowed_profiles)}."
            )
    else:
        eligible = list(families)

    rng = random.Random(f"{seed}:{global_idx}")
    family = eligible[global_idx % len(eligible)]
    case_id = f"{family}_{seed}_{global_idx:07d}"

    max_attempts = 256 if allowed_profiles is not None else 1
    for _ in range(max_attempts):
        if family == "legality":
            rec = generate_legality_case(ctx, seed, case_id, rng)
        elif family == "derived_sheet":
            rec = generate_derived_sheet_case(ctx, seed, case_id, rng)
        elif family == "combat_spell":
            rec = generate_combat_spell_case(ctx, seed, case_id, rng)
        elif family == "stateful_mutation":
            rec = generate_stateful_mutation_case(ctx, seed, case_id, rng)
        elif family == "concentration_psychic":
            rec = generate_concentration_psychic_case(ctx, seed, case_id, rng)
        elif family == "crit_and_immune":
            rec = generate_crit_and_immune_case(ctx, seed, case_id, rng)
        elif family == "polymorph_size_ladder":
            rec = generate_polymorph_size_ladder_case(ctx, seed, case_id, rng)
        elif family == "kineticist_burn_overflow":
            rec = generate_kineticist_burn_overflow_case(ctx, seed, case_id, rng)
        else:
            raise ValueError(f"Unknown oracle family: {family!r}")

        if allowed_profiles is None or (set(rec["profiles"]) & allowed_profiles):
            return rec
    raise ValueError(
        f"Failed to generate a case in family {family!r} matching profiles {sorted(allowed_profiles or ())} within {max_attempts} attempts."
    )


def iter_cases(
    ctx: OracleContext,
    *,
    seed: int,
    count: int = 0,
    minutes: Optional[float] = None,
    families: Sequence[str] = ALL_FAMILIES,
    allowed_profiles: Optional[Set[str]] = None,
    worker_id: int = 0,
    num_workers: int = 1,
) -> Iterable[Dict[str, Any]]:
    deadline = (time.monotonic() + minutes * 60.0) if (minutes is not None and minutes > 0) else None
    k = 0
    emitted = 0
    while True:
        if count > 0 and emitted >= count:
            break
        if deadline is not None and time.monotonic() >= deadline:
            break
        global_idx = worker_id + k * num_workers
        k += 1
        yield generate_case(
            ctx,
            seed=seed,
            global_idx=global_idx,
            families=families,
            allowed_profiles=allowed_profiles,
        )
        emitted += 1


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="PF1e multi-family algebraic differential fuzz oracle (NDJSON streamer)")
    p.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    p.add_argument("--count", type=int, default=100, help="Number of cases to emit (0 = unlimited when --minutes is set)")
    p.add_argument("--minutes", type=float, default=None, help="Optional time limit in minutes")
    p.add_argument(
        "--families",
        type=str,
        default=",".join(ALL_FAMILIES),
        help=(
            "Comma-separated families (default: core 4 = legality,derived_sheet,combat_spell,stateful_mutation; "
            "extended opt-in = concentration_psychic,crit_and_immune,polymorph_size_ladder,kineticist_burn_overflow)"
        ),
    )
    p.add_argument(
        "--include-extended",
        action="store_true",
        help="Append Wave-18 extended RAW oracle families to the selected families",
    )
    p.add_argument(
        "--profiles",
        type=str,
        default="",
        help="Optional comma-separated capability profiles filter",
    )
    p.add_argument("--worker-id", type=int, default=0, help="Zero-based shard worker id")
    p.add_argument("--num-workers", type=int, default=1, help="Total number of sharded workers")
    p.add_argument("--flush-every", type=int, default=64, help="Flush stdout after this many NDJSON lines")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    families = [f.strip() for f in args.families.split(",") if f.strip()]
    if args.include_extended:
        for ef in EXTENDED_FAMILIES:
            if ef not in families:
                families.append(ef)
    for f in families:
        if f not in SUPPORTED_FAMILIES:
            sys.stderr.write(f"Unknown family: {f!r}. Expected one of {SUPPORTED_FAMILIES}\n")
            return 2
    if not families:
        sys.stderr.write("At least one family is required.\n")
        return 2
    if args.num_workers < 1 or not (0 <= args.worker_id < args.num_workers):
        sys.stderr.write(f"Invalid shard args: worker_id={args.worker_id}, num_workers={args.num_workers}\n")
        return 2

    allowed_profiles: Optional[Set[str]] = None
    if args.profiles.strip():
        allowed_profiles = {x.strip() for x in args.profiles.split(",") if x.strip()}
        unknown = allowed_profiles - set(ALL_CAPABILITY_PROFILES)
        if unknown:
            sys.stderr.write(f"Unknown capability profile(s): {sorted(unknown)}\n")
            return 2
        eligible_families = [f for f in families if FAMILY_POSSIBLE_PROFILES.get(f, set()) & allowed_profiles]
        if not eligible_families:
            sys.stderr.write(
                f"Impossible filter: families={families} cannot emit any of profiles={sorted(allowed_profiles)}\n"
            )
            return 2
        families = eligible_families

    ctx = OracleContext.build()
    buf: List[str] = []
    flush_every = max(1, int(args.flush_every))
    out = sys.stdout
    for rec in iter_cases(
        ctx,
        seed=int(args.seed),
        count=int(args.count),
        minutes=args.minutes,
        families=families,
        allowed_profiles=allowed_profiles,
        worker_id=int(args.worker_id),
        num_workers=int(args.num_workers),
    ):
        buf.append(json.dumps(rec, separators=(",", ":"), sort_keys=False))
        if len(buf) >= flush_every:
            out.write("\n".join(buf) + "\n")
            out.flush()
            buf.clear()
    if buf:
        out.write("\n".join(buf) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
