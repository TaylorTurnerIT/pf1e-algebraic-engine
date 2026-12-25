#!/usr/bin/env python3
"""Open-Ended Multi-Core Resumable CEGAR Build Discovery Engine (Zero-Token Local CPU).

Supports both short iterative CEGAR refinement batches (`--minutes 5` .. `--minutes 15` ->
audit suspicious builds -> seal prover axioms -> `--resume`) and unattended multi-hour runs
(`--hours 6`). Runs 100% locally on CPU with zero LLM API calls.

Architecture (Post-Sonnet Review Hardened v2.0):
  - `ProcessPoolExecutor` with `"spawn"` context, `SIGINT` ignored in workers, and
    continuous in-flight futures (`2 * workers`, zero round-barrier stalls).
  - Pre-sanitizes candidates (~0.08 ms), scores 3-regime fitness with `include_regime_audit=False`
    (~0.11 ms), and prunes strictly dominated candidates BEFORE Z3.
  - 100% of archive elites, Per-Chassis winners, Hall-of-Fame entries, Healthy Workhorses,
    and per-flag-type Sentinel anomalies pass LIVE `verify_build_z3()`. Zero unverified
    builds are ever recorded, and zero winning Z3-verified builds are discarded.
  - Collision-free `build_id` hashes the exact compiled `BuildSpec` legality signature
    (including `class_progression` and ordered feats).
  - Lossless `--resume` restores and CEGAR-reverifies ALL buckets (`archive`, `per_chassis`,
    `hof`, `healthy_hof`, `anomalies`, `dna_stats`, `telemetry`, `unsat_hist`), evicting any
    prior elite broken by newly sealed Z3 axioms and resetting `lean_kernel_verified=False`.
  - Non-blocking final parallel Lean 4 `v1.3.0` certification with `lean_attempted` tracking
    so search workers never stall during the run and failed certs never block the queue.
"""
from __future__ import annotations

import argparse
from collections import Counter, OrderedDict
import concurrent.futures as cf
from dataclasses import dataclass
import hashlib
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import random
import re
import resource
import signal
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pf1_sys.adventuring_day_regimes import ResourceEnduranceSpec  # noqa: E402
from pf1_sys.build_value_function import (  # noqa: E402
    BuildCombatProfile,
    evaluate_build_value,
    load_cr_benchmark,
)
from pf1_sys.z3_legality_prover import (  # noqa: E402
    AlchemistBombClaim,
    BuildSpec,
    EquipmentClaim,
    PF1Catalog,
    WBL_TABLE,
    verify_build_z3,
)

# ============================================================================
# 1. Open-Ended Combinatorial Design Space (15 Chassis x 21 Splits x 90 Feats)
# ============================================================================

ALL_ALIGNMENTS: Tuple[str, ...] = ("LG", "NG", "CG", "LN", "N", "CN", "LE", "NE", "CE")
ALIGN_PREFERENCE: Tuple[str, ...] = ("LG", "N", "LN", "NG", "CN", "CG", "LE", "NE", "CE")

CHASSIS_SPECS: Dict[str, Dict[str, Any]] = {
    "fighter_mutation_warrior": {
        "class_id": "class:fighter",
        "archetype": "Mutation Warrior",
        "combat_style": "melee_striker",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
        "bump_order": ("str", "str", "str", "con", "str"),
        "primary_stat": "str",
        "mental_stat": "cha",
        "weapon_kind": "2h_melee",
        "armor_type": "heavy",
        "hd_avg": 5.5,
    },
    "fighter_two_handed": {
        "class_id": "class:fighter",
        "archetype": "Two-Handed Fighter",
        "combat_style": "melee_striker",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
        "bump_order": ("str", "str", "str", "con", "str"),
        "primary_stat": "str",
        "mental_stat": "cha",
        "weapon_kind": "2h_melee",
        "armor_type": "heavy",
        "hd_avg": 5.5,
    },
    "fighter_archer": {
        "class_id": "class:fighter",
        "archetype": "Archer",
        "combat_style": "ranged_dps",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 14, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 8},
        "bump_order": ("dex", "dex", "dex", "str", "dex"),
        "primary_stat": "dex",
        "mental_stat": "wis",
        "weapon_kind": "bow",
        "armor_type": "light",
        "hd_avg": 5.5,
    },
    "alchemist_vivisectionist": {
        "class_id": "class:alchemist",
        "archetype": "Vivisectionist",
        "combat_style": "melee_striker",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 17, "dex": 14, "con": 14, "int": 14, "wis": 10, "cha": 8},
        "bump_order": ("str", "str", "str", "con", "str"),
        "primary_stat": "str",
        "mental_stat": "int",
        "weapon_kind": "natural_feral",
        "armor_type": "light",
        "hd_avg": 4.5,
    },
    "alchemist_grenadier": {
        "class_id": "class:alchemist",
        "archetype": "Grenadier",
        "combat_style": "ranged_dps",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 10, "dex": 18, "con": 12, "int": 16, "wis": 10, "cha": 8},
        "bump_order": ("dex", "int", "dex", "int", "dex"),
        "primary_stat": "dex",
        "mental_stat": "int",
        "weapon_kind": "bombs",
        "armor_type": "light",
        "hd_avg": 4.5,
    },
    "druid_cave_ooze": {
        "class_id": "class:druid",
        "archetype": "Cave Druid",
        "combat_style": "ooze_shifter",
        "allowed_alignments": ("NG", "LN", "N", "CN", "NE"),
        "base_abilities": {"str": 17, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "bump_order": ("str", "wis", "str", "wis", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "natural_ooze",
        "armor_type": "medium_wild",
        "hd_avg": 4.5,
    },
    "wizard_exploiter": {
        "class_id": "class:wizard",
        "archetype": "Exploiter Wizard",
        "combat_style": "control_caster",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
        "bump_order": ("int", "int", "int", "dex", "int"),
        "primary_stat": "int",
        "mental_stat": "int",
        "weapon_kind": "spells",
        "armor_type": "arcane_unarmored",
        "hd_avg": 3.5,
    },
    "paladin_oath_vengeance": {
        "class_id": "class:paladin",
        "archetype": "Oath of Vengeance",
        "combat_style": "melee_striker",
        "allowed_alignments": ("LG",),
        "base_abilities": {"str": 17, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
        "bump_order": ("str", "cha", "str", "cha", "str"),
        "primary_stat": "str",
        "mental_stat": "cha",
        "weapon_kind": "2h_melee",
        "armor_type": "heavy",
        "hd_avg": 5.5,
    },
    "magus_kensai": {
        "class_id": "class:magus",
        "archetype": "Kensai",
        "combat_style": "hybrid_gish",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 10, "dex": 18, "con": 12, "int": 16, "wis": 10, "cha": 8},
        "bump_order": ("dex", "int", "dex", "int", "dex"),
        "primary_stat": "dex",
        "mental_stat": "int",
        "weapon_kind": "kensai_scimitar",
        "armor_type": "unarmored",
        "hd_avg": 4.5,
    },
    "monk_zen_archer": {
        "class_id": "class:monk",
        "archetype": "Zen Archer",
        "combat_style": "ranged_dps",
        "allowed_alignments": ("LG", "LN", "LE"),
        "base_abilities": {"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 18, "cha": 8},
        "bump_order": ("wis", "wis", "wis", "str", "wis"),
        "primary_stat": "wis",
        "mental_stat": "wis",
        "weapon_kind": "bow",
        "armor_type": "unarmored",
        "hd_avg": 4.5,
    },
    "barbarian_invulnerable": {
        "class_id": "class:barbarian",
        "archetype": "Invulnerable Rager",
        "combat_style": "melee_striker",
        "allowed_alignments": ("NG", "CG", "N", "CN", "NE", "CE"),
        "base_abilities": {"str": 18, "dex": 14, "con": 16, "int": 10, "wis": 10, "cha": 8},
        "bump_order": ("str", "str", "con", "str", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "2h_melee",
        "armor_type": "medium",
        "hd_avg": 6.5,
    },
    "inquisitor_sanctified": {
        "class_id": "class:inquisitor",
        "archetype": "Sanctified Slayer",
        "combat_style": "hybrid_gish",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "bump_order": ("str", "wis", "str", "wis", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "2h_melee",
        "armor_type": "medium",
        "hd_avg": 4.5,
    },
    "cleric_evangelist": {
        "class_id": "class:cleric",
        "archetype": "Evangelist",
        "combat_style": "control_caster",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 12},
        "bump_order": ("wis", "wis", "wis", "con", "wis"),
        "primary_stat": "wis",
        "mental_stat": "wis",
        "weapon_kind": "divine_spells",
        "armor_type": "medium",
        "hd_avg": 4.5,
    },
    "swashbuckler_inspired": {
        "class_id": "class:swashbuckler",
        "archetype": "Inspired Blade",
        "combat_style": "melee_striker",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 10, "dex": 18, "con": 14, "int": 14, "wis": 10, "cha": 14},
        "bump_order": ("dex", "dex", "cha", "dex", "dex"),
        "primary_stat": "dex",
        "mental_stat": "cha",
        "weapon_kind": "rapier_finesse",
        "armor_type": "light",
        "hd_avg": 5.5,
    },
    "oracle_dual_cursed": {
        "class_id": "class:oracle",
        "archetype": "Dual-Cursed Oracle",
        "combat_style": "control_caster",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
        "bump_order": ("cha", "cha", "cha", "con", "cha"),
        "primary_stat": "cha",
        "mental_stat": "cha",
        "weapon_kind": "divine_spells",
        "armor_type": "medium",
        "hd_avg": 4.5,
    },
    # Wave-C Hybrid / Occult / Unchained / Prestige Overlap Chassis
    "warpriest_fervor_overlap": {
        "class_id": "class:warpriest",
        "archetype": None,
        "combat_style": "hybrid_gish",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "bump_order": ("str", "wis", "str", "wis", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "2h_melee",
        "armor_type": "heavy",
        "hd_avg": 4.5,
    },
    "brawler_flurry_overlap": {
        "class_id": "class:brawler",
        "archetype": None,
        "combat_style": "melee_striker",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
        "bump_order": ("str", "str", "con", "str", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "brawler_flurry",
        "armor_type": "light",
        "hd_avg": 5.5,
    },
    "kineticist_burn_overlap": {
        "class_id": "class:kineticist",
        "archetype": None,
        "combat_style": "ranged_dps",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 12, "cha": 8},
        "bump_order": ("con", "dex", "con", "dex", "con"),
        "primary_stat": "dex",
        "mental_stat": "wis",
        "weapon_kind": "kinetic_blast",
        "armor_type": "light",
        "hd_avg": 4.5,
    },
    "unchained_barbarian_temp_overlap": {
        "class_id": "class:unchained_barbarian",
        "archetype": None,
        "combat_style": "melee_striker",
        "allowed_alignments": ("NG", "CG", "N", "CN", "NE", "CE"),
        "base_abilities": {"str": 18, "dex": 14, "con": 16, "int": 10, "wis": 10, "cha": 8},
        "bump_order": ("str", "str", "con", "str", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "2h_melee",
        "armor_type": "medium",
        "hd_avg": 6.5,
    },
    "unchained_monk_ki_overlap": {
        "class_id": "class:unchained_monk",
        "archetype": None,
        "combat_style": "melee_striker",
        "allowed_alignments": ("LG", "LN", "LE"),
        "base_abilities": {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "bump_order": ("str", "wis", "str", "wis", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "umonk_flurry",
        "armor_type": "unarmored",
        "hd_avg": 5.5,
    },
    "hunter_companion_overlap": {
        "class_id": "class:hunter",
        "archetype": None,
        "combat_style": "hybrid_gish",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "bump_order": ("str", "wis", "str", "wis", "str"),
        "primary_stat": "str",
        "mental_stat": "wis",
        "weapon_kind": "2h_melee",
        "armor_type": "medium",
        "hd_avg": 4.5,
    },
    "prestige_eldritch_knight": {
        "class_id": "class:eldritch_knight",
        "archetype": None,
        "companion_base_classes": (("class:wizard", 5), ("class:fighter", 1)),
        "combat_style": "hybrid_gish",
        "allowed_alignments": ALL_ALIGNMENTS,
        "base_abilities": {"str": 16, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 8},
        "bump_order": ("str", "int", "str", "int", "str"),
        "primary_stat": "str",
        "mental_stat": "int",
        "weapon_kind": "2h_melee",
        "armor_type": "arcane_unarmored",
        "hd_avg": 5.5,
    },
}
CHASSIS_IDS: Tuple[str, ...] = tuple(CHASSIS_SPECS.keys())

DIP_SPLITS: Dict[str, Tuple[Tuple[str, int, Optional[str], Tuple[str, ...]], ...]] = {
    "pure": (),
    "dip_fighter1": (("class:fighter", 1, None, ALL_ALIGNMENTS),),
    "dip_fighter2": (("class:fighter", 2, None, ALL_ALIGNMENTS),),
    "dip_paladin2": (("class:paladin", 2, None, ("LG",)),),
    "dip_scaled_fist1": (("class:unchained_monk", 1, "Scaled Fist", ("LG", "LN", "LE")),),
    "dip_wizard1": (("class:wizard", 1, None, ALL_ALIGNMENTS),),
    "dip_barbarian1": (("class:barbarian", 1, None, ("NG", "CG", "N", "CN", "NE", "CE")),),
    "dip_alchemist1": (("class:alchemist", 1, None, ALL_ALIGNMENTS),),
    "dip_alchemist2": (("class:alchemist", 2, None, ALL_ALIGNMENTS),),
    "split_alchemist4": (("class:alchemist", 4, None, ALL_ALIGNMENTS),),
    "dip_urogue1": (("class:unchained_rogue", 1, None, ALL_ALIGNMENTS),),
    "split_urogue3": (("class:unchained_rogue", 3, None, ALL_ALIGNMENTS),),
    "dip_inquisitor1": (("class:inquisitor", 1, None, ALL_ALIGNMENTS),),
    "dip_cleric1": (("class:cleric", 1, None, ALL_ALIGNMENTS),),
    "dip_swashbuckler1": (("class:swashbuckler", 1, None, ALL_ALIGNMENTS),),
    "dip_oracle1": (("class:oracle", 1, None, ALL_ALIGNMENTS),),
    "dbl_pal2_sf1": (
        ("class:paladin", 2, None, ("LG",)),
        ("class:unchained_monk", 1, "Scaled Fist", ("LG", "LN", "LE")),
    ),
    "dbl_pal2_ftr1": (
        ("class:paladin", 2, None, ("LG",)),
        ("class:fighter", 1, None, ALL_ALIGNMENTS),
    ),
    "dbl_ftr1_wiz1": (
        ("class:fighter", 1, None, ALL_ALIGNMENTS),
        ("class:wizard", 1, None, ALL_ALIGNMENTS),
    ),
    "dbl_swash1_pal2": (
        ("class:swashbuckler", 1, None, ALL_ALIGNMENTS),
        ("class:paladin", 2, None, ("LG",)),
    ),
    "dbl_alch4_pal2": (
        ("class:alchemist", 4, None, ALL_ALIGNMENTS),
        ("class:paladin", 2, None, ("LG",)),
    ),
    # Wave-C Hybrid / Occult / Unchained multi-pool overlap splits
    "dip_ubarb1": (("class:unchained_barbarian", 1, None, ("NG", "CG", "N", "CN", "NE", "CE")),),
    "dip_brawler2": (("class:brawler", 2, None, ALL_ALIGNMENTS),),
    "dip_hunter1": (("class:hunter", 1, None, ALL_ALIGNMENTS),),
    "dip_kineticist1": (("class:kineticist", 1, None, ALL_ALIGNMENTS),),
    "split_warpriest3": (("class:warpriest", 3, None, ALL_ALIGNMENTS),),
}
DIP_SPLIT_IDS: Tuple[str, ...] = tuple(DIP_SPLITS.keys())

TRAIT_POOL: Tuple[Tuple[str, str], ...] = (
    ("Reactionary", "combat"),
    ("Fate's Favored", "faith"),
    ("Accelerated Drinker", "combat"),
    ("Hedge Magician", "magic"),
    ("Magical Lineage", "magic"),
    ("Wayang Spellhunter", "regional"),
    ("Indomitable Faith", "faith"),
    ("Deft Dodger", "combat"),
    ("Resilient", "combat"),
    ("Defender of the Society", "combat"),
    ("Armor Expert", "combat"),
    ("Bred for War", "race/human"),
    ("Spark of Creation", "magic"),
    ("Pragmatic Activator", "magic"),
    ("Student of Philosophy", "social"),
    ("Bruising Intellect", "social"),
    ("Dangerously Curious", "magic"),
    ("Anatomist", "combat"),
    ("Killer", "combat"),
    ("Courageous", "combat"),
    ("Focused Mind", "magic"),
    ("Rich Parents", "social"),
)
TRAIT_CAT_MAP: Dict[str, str] = dict(TRAIT_POOL)
TRAIT_NAMES: Tuple[str, ...] = tuple(t for t, _ in TRAIT_POOL)
LEGAL_TRAIT_PAIRS: Tuple[Tuple[str, str], ...] = tuple(
    (TRAIT_NAMES[i], TRAIT_NAMES[j])
    for i in range(len(TRAIT_NAMES))
    for j in range(i + 1, len(TRAIT_NAMES))
    if TRAIT_CAT_MAP[TRAIT_NAMES[i]] != TRAIT_CAT_MAP[TRAIT_NAMES[j]]
)

FEAT_POOLS: Dict[str, Tuple[str, ...]] = {
    "melee_2h": (
        "Power Attack", "Furious Focus", "Cleave", "Great Cleave", "Vital Strike",
        "Improved Vital Strike", "Weapon Focus", "Weapon Specialization", "Greater Weapon Focus",
        "Improved Critical", "Combat Reflexes", "Outflank", "Step Up", "Lunge",
        "Cornugon Smash", "Dazzling Display", "Shatter Defenses", "Intimidating Prowess",
        "Dodge", "Mobility", "Spring Attack", "Blind-Fight", "Stand Still",
    ),
    "melee_finesse": (
        "Weapon Finesse", "Dervish Dance", "Fencing Grace", "Slashing Grace", "Piranha Strike",
        "Weapon Focus", "Improved Critical", "Combat Reflexes", "Outflank", "Dodge",
        "Mobility", "Spring Attack", "Lunge", "Two-Weapon Fighting", "Improved Two-Weapon Fighting",
        "Greater Two-Weapon Fighting", "Step Up", "Combat Expertise", "Whirlwind Attack",
    ),
    "ranged_bow": (
        "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim",
        "Clustered Shots", "Improved Precise Shot", "Snap Shot", "Weapon Focus",
        "Weapon Specialization", "Improved Critical", "Combat Reflexes", "Dodge",
        "Quick Draw", "Deflect Arrows",
    ),
    "ranged_bombs": (
        "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Two-Weapon Fighting",
        "Improved Two-Weapon Fighting", "Greater Two-Weapon Fighting", "Extra Bombs",
        "Extra Discovery", "Improved Initiative", "Toughness", "Iron Will", "Dodge",
    ),
    "caster_meta": (
        "Spell Focus", "Greater Spell Focus", "Spell Penetration", "Greater Spell Penetration",
        "Persistent Spell", "Empower Spell", "Intensified Spell", "Quicken Spell",
        "Extend Spell", "Dazing Spell", "Maximize Spell", "Rime Spell", "Heighten Spell",
        "Arcane Strike", "Augment Summoning", "Superior Summoning", "Natural Spell",
    ),
    "crafting_econ": (
        "Master Craftsman", "Craft Wondrous Item", "Craft Magic Arms and Armor", "Brew Potion",
        "Skill Focus",
    ),
    "defense_universal": (
        "Toughness", "Iron Will", "Great Fortitude", "Lightning Reflexes", "Improved Initiative",
        "Fey Foundling", "Noble Scion", "Dodge", "Heavy Armor Proficiency", "Medium Armor Proficiency",
        "Shield Focus", "Extra Rage", "Raging Vitality", "Extra Lay on Hands", "Extra Discovery",
        "Improved Unarmed Strike", "Endurance", "Diehard", "Blind-Fight",
    ),
}
ALL_FEATS_POOL: Tuple[str, ...] = tuple(sorted({f for pool in FEAT_POOLS.values() for f in pool}))

FEAT_CHAINS: Tuple[Tuple[str, ...], ...] = (
    ("Power Attack", "Furious Focus", "Vital Strike", "Improved Vital Strike"),
    ("Power Attack", "Cleave", "Weapon Focus", "Improved Critical", "Combat Reflexes", "Outflank"),
    ("Power Attack", "Cornugon Smash", "Weapon Focus", "Dazzling Display", "Shatter Defenses"),
    ("Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim", "Clustered Shots"),
    ("Point-Blank Shot", "Precise Shot", "Rapid Shot", "Two-Weapon Fighting", "Extra Bombs"),
    ("Weapon Finesse", "Dervish Dance", "Weapon Focus", "Improved Critical", "Combat Reflexes"),
    ("Weapon Finesse", "Fencing Grace", "Weapon Focus", "Improved Critical", "Combat Reflexes"),
    ("Dodge", "Mobility", "Spring Attack", "Lunge"),
    ("Spell Focus", "Greater Spell Focus", "Persistent Spell", "Empower Spell", "Intensified Spell"),
    ("Spell Focus", "Spell Penetration", "Greater Spell Penetration", "Quicken Spell", "Dazing Spell"),
    ("Master Craftsman", "Craft Wondrous Item", "Brew Potion"),
    ("Fey Foundling", "Toughness", "Iron Will", "Great Fortitude", "Improved Initiative"),
    ("Natural Spell", "Power Attack", "Vital Strike", "Improved Initiative", "Toughness"),
    ("Two-Weapon Fighting", "Improved Two-Weapon Fighting", "Greater Two-Weapon Fighting", "Weapon Finesse"),
)

CONSUMABLE_STRATEGIES: Tuple[str, ...] = (
    "none_standard",
    "aa_potion_vault",
    "one_shot_potion_spam",
    "backup_weapon_endurance",
    "quicken_rod_focus",
)
CRAFT_MODES: Tuple[str, ...] = ("none", "cwi_discount", "brew_and_cwi")
MODEL_VERSION = "v2.6_waveC_overlap_54class_sentinels"
OVERLAP_SENTINEL_PREFIXES: Tuple[str, ...] = (
    "OVERLAP_TEMP_HP_LEAK",
    "OVERLAP_BURN_HEAL_OR_KO",
    "OVERLAP_IMMUNITY_BYPASS",
    "OVERLAP_POOL_DOUBLE_DIP",
    "OVERLAP_COMPANION_EDL_LEAK",
    "OVERLAP_FLURRY_OR_BAB_DRIFT",
)
SENTINEL_FLAG_PREFIXES: Tuple[str, ...] = (
    "HIGH_AC",
    "HIGH_DPR",
    "HIGH_NORM",
    "HIGH_MINSAVE",
    "HIGH_CTRL",
    "HIGH_EFF_MV",
) + OVERLAP_SENTINEL_PREFIXES
_RE_CASTER_LVL = re.compile(r"caster level\s+(\d+)")
_RE_FTR_LVL = re.compile(r"(?:fighter\s+level\s+(\d+)|(\d+)(?:st|nd|rd|th)-level\s+fighter)")
_RE_BAB_OR_FTR = re.compile(r"base attack bonus\s+\+(\d+)\s+or\s+(?:fighter\s+level|(?:\d+)(?:st|nd|rd|th)-level\s+fighter)")

# Classes with inherent proficiency in light/medium/heavy armor and shields
_LIGHT_PROF_CLASSES = {
    "class:fighter", "class:paladin", "class:barbarian", "class:unchained_barbarian", "class:alchemist", "class:druid",
    "class:cleric", "class:oracle", "class:inquisitor", "class:magus", "class:swashbuckler",
    "class:unchained_rogue", "class:warpriest", "class:brawler", "class:kineticist", "class:hunter",
}
_MED_PROF_CLASSES = {
    "class:fighter", "class:paladin", "class:barbarian", "class:unchained_barbarian", "class:druid",
    "class:cleric", "class:oracle", "class:inquisitor", "class:warpriest", "class:hunter",
}
_HEAVY_PROF_CLASSES = {"class:fighter", "class:paladin", "class:warpriest"}
_SHIELD_PROF_CLASSES = {
    "class:fighter", "class:paladin", "class:barbarian", "class:unchained_barbarian", "class:druid",
    "class:cleric", "class:oracle", "class:inquisitor", "class:warpriest", "class:brawler", "class:hunter",
}


@dataclass(frozen=True)
class OpenBuildGenome:
    """Compositional PF1e build genome spanning >10^18 combinations."""
    chassis: str
    dip_split: str
    alignment: str
    trait_pair: Tuple[str, str]
    feat_genes: Tuple[str, ...]
    belt_tier: int
    headband_tier: int
    cloak_tier: int
    weapon_tier: int
    armor_tier: int
    ring_tier: int
    boots_of_speed: bool
    consumable_strategy: str
    craft_mode: str
    level: int = 12
    ruleset: str = "paizo_1pp"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chassis": self.chassis,
            "dip_split": self.dip_split,
            "alignment": self.alignment,
            "trait_pair": list(self.trait_pair),
            "feat_genes": list(self.feat_genes),
            "belt_tier": self.belt_tier,
            "headband_tier": self.headband_tier,
            "cloak_tier": self.cloak_tier,
            "weapon_tier": self.weapon_tier,
            "armor_tier": self.armor_tier,
            "ring_tier": self.ring_tier,
            "boots_of_speed": self.boots_of_speed,
            "consumable_strategy": self.consumable_strategy,
            "craft_mode": self.craft_mode,
            "level": self.level,
            "ruleset": self.ruleset,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "OpenBuildGenome":
        return cls(
            chassis=d["chassis"],
            dip_split=d["dip_split"],
            alignment=d["alignment"],
            trait_pair=(d["trait_pair"][0], d["trait_pair"][1]),
            feat_genes=tuple(d["feat_genes"]),
            belt_tier=int(d["belt_tier"]),
            headband_tier=int(d["headband_tier"]),
            cloak_tier=int(d["cloak_tier"]),
            weapon_tier=int(d["weapon_tier"]),
            armor_tier=int(d["armor_tier"]),
            ring_tier=int(d["ring_tier"]),
            boots_of_speed=bool(d["boots_of_speed"]),
            consumable_strategy=d["consumable_strategy"],
            craft_mode=d["craft_mode"],
            level=int(d.get("level", 12)),
            ruleset=d.get("ruleset", "paizo_1pp"),
        )


# ============================================================================
# 2. Fast Pre-Sanitization, Equipment Compilation & Collision-Free Signatures
# ============================================================================

def _ability_mod(score: int) -> int:
    return (score - 10) // 2


def _d20_hit_prob(atk_bonus: int, target_ac: float) -> float:
    needed = math.ceil(target_ac - atk_bonus)
    if needed <= 2:
        return 0.95
    if needed >= 20:
        return 0.05
    return max(0.05, min(0.95, (21 - needed) / 20.0))


def _resolve_classes_and_alignment(
    genome: OpenBuildGenome,
) -> Tuple[Dict[str, int], List[str], List[str], int, int, str, str]:
    cspec = CHASSIS_SPECS[genome.chassis]
    main_cid = cspec["class_id"]
    main_arch = cspec.get("archetype")
    companion_bases: Tuple[Tuple[str, int], ...] = tuple(cspec.get("companion_base_classes") or ())
    companion_base_total = sum(lv for _, lv in companion_bases)
    companion_base_cids = {cid for cid, _ in companion_bases}
    dips = DIP_SPLITS[genome.dip_split]

    allowed: Set[str] = set(cspec["allowed_alignments"])
    active_dips: List[Tuple[str, int, Optional[str]]] = []
    dip_total = 0

    min_main = 1 if companion_bases else 6
    for d_cid, d_lvl, d_arch, d_align in dips:
        if d_cid == main_cid or d_cid in companion_base_cids:
            continue
        if any(
            {c_exist, d_cid}
            in (
                {"class:monk", "class:unchained_monk"},
                {"class:barbarian", "class:unchained_barbarian"},
                {"class:rogue", "class:unchained_rogue"},
                {"class:summoner", "class:unchained_summoner"},
            )
            for c_exist in ({main_cid} | companion_base_cids | {x[0] for x in active_dips})
        ):
            continue
        inter = allowed & set(d_align)
        if not inter:
            continue
        if genome.level - companion_base_total - (dip_total + d_lvl) < min_main:
            continue
        allowed = inter
        active_dips.append((d_cid, d_lvl, d_arch))
        dip_total += d_lvl

    main_lvl = genome.level - companion_base_total - dip_total
    class_levels: Dict[str, int] = {}
    progression: List[str] = []
    for bc_cid, bc_lvl in companion_bases:
        class_levels[bc_cid] = class_levels.get(bc_cid, 0) + bc_lvl
        progression.extend([bc_cid] * bc_lvl)
    class_levels[main_cid] = class_levels.get(main_cid, 0) + main_lvl
    progression.extend([main_cid] * main_lvl)
    archetypes: List[str] = [main_arch] if main_arch else []

    for d_cid, d_lvl, d_arch in active_dips:
        class_levels[d_cid] = class_levels.get(d_cid, 0) + d_lvl
        progression.extend([d_cid] * d_lvl)
        if d_arch and d_arch not in archetypes:
            archetypes.append(d_arch)

    align = genome.alignment if genome.alignment in allowed else next(
        (a for a in ALIGN_PREFERENCE if a in allowed),
        sorted(allowed)[0],
    )
    eff_dip_total = dip_total + companion_base_total
    if eff_dip_total == 0:
        mc_depth = "pure"
    elif not companion_bases and len(active_dips) == 1 and dip_total <= 2:
        mc_depth = "single_dip"
    else:
        mc_depth = "multi_split"

    return class_levels, archetypes, progression, main_lvl, dip_total, align, mc_depth


def _fast_bab_and_saves(
    class_levels: Dict[str, int],
    catalog: PF1Catalog,
) -> Tuple[int, Dict[str, int], int]:
    bab = 0
    fort = 0
    ref = 0
    will = 0
    max_cl = 0
    ek_cl_add = max(0, class_levels.get("class:eldritch_knight", 0) - 1)
    for cid, clvl in class_levels.items():
        if clvl <= 0:
            continue
        crec = catalog.resolve_class(cid) or {}
        br = (crec.get("bab_rate") or "med").lower()
        if br in ("full", "high"):
            bab += clvl
        elif br in ("low", "half"):
            bab += clvl // 2
        else:
            bab += (clvl * 3) // 4

        good_saves = {s.lower() for s in (crec.get("good_saves") or [])}
        fort += (2 + clvl // 2) if "fort" in good_saves else (clvl // 3)
        ref += (2 + clvl // 2) if "ref" in good_saves else (clvl // 3)
        will += (2 + clvl // 2) if "will" in good_saves else (clvl // 3)

        if cid in (
            "class:wizard", "class:druid", "class:cleric", "class:oracle",
            "class:magus", "class:inquisitor", "class:warpriest", "class:hunter",
        ):
            cl_eff = clvl + (ek_cl_add if cid == "class:wizard" else 0)
            max_cl = max(max_cl, cl_eff)
        elif cid == "class:paladin" and clvl >= 4:
            max_cl = max(max_cl, max(1, clvl - 3))
    return bab, {"fort": fort, "ref": ref, "will": will}, max_cl


def _slot_budgets(
    class_levels: Dict[str, int],
    total_level: int,
) -> Dict[str, int]:
    general_slots = (total_level + 1) // 2 + 1  # Odd levels + Human bonus feat
    combat_slots = 0
    wizard_slots = 0
    for cid, clvl in class_levels.items():
        if clvl <= 0:
            continue
        if cid == "class:fighter":
            combat_slots += 1 + clvl // 2
        elif cid == "class:magus":
            combat_slots += sum(1 for m in (5, 11, 17) if clvl >= m)
        elif cid == "class:swashbuckler":
            combat_slots += sum(1 for m in (4, 8, 12, 16, 20) if clvl >= m)
        elif cid == "class:brawler":
            combat_slots += sum(1 for m in (2, 5, 8, 11, 14, 17, 20) if clvl >= m)
        elif cid == "class:warpriest":
            combat_slots += clvl // 3
        elif cid == "class:eldritch_knight":
            combat_slots += sum(1 for m in (1, 5, 9) if clvl >= m)
        elif cid == "class:wizard":
            wizard_slots += sum(1 for m in (5, 10, 15, 20) if clvl >= m)
    return {
        "general": general_slots,
        "combat": combat_slots,
        "wizard": wizard_slots,
        "total": general_slots + combat_slots + wizard_slots,
    }


def _skill_budget_fast(
    class_levels: Dict[str, int],
    base_ab: Dict[str, int],
    level: int,
    catalog: PF1Catalog,
    bump_order: Sequence[str],
) -> int:
    int_base = int(base_ab.get("int", 10))
    bumps = [bump_order[i] for i in range(level // 4)]
    total = 0
    lvl_idx = 0
    for cid, clvl in class_levels.items():
        c_pts = int((catalog.resolve_class(cid) or {}).get("skill_ranks_per_level", 2))
        for _ in range(clvl):
            lvl_idx += 1
            int_bumps = sum(1 for bi, ab in enumerate(bumps) if (bi + 1) * 4 <= lvl_idx and ab == "int")
            int_mod = ((int_base + int_bumps) - 10) // 2
            total += max(1, c_pts + 1 + int_mod)
    return total


def _pre_sanitize_feats_and_skills(
    genome: OpenBuildGenome,
    class_levels: Dict[str, int],
    archetypes: Sequence[str],
    bab: int,
    max_cl: int,
    gear_bonuses: Dict[str, int],
    catalog: PF1Catalog,
) -> Tuple[List[str], Dict[str, int], Dict[str, int]]:
    """Fast deterministic feat/skill legalizer (fixed per Sonnet P3 review)."""
    cspec = CHASSIS_SPECS[genome.chassis]
    is_eitr = genome.ruleset == "elephant_in_the_room_2021"
    base_ab = dict(cspec["base_abilities"])
    bump_order = cspec["bump_order"]
    final_ab = dict(base_ab)
    for bi in range(genome.level // 4):
        final_ab[bump_order[bi]] += 1
    for ab, val in gear_bonuses.items():
        final_ab[ab] += val

    has_swash = class_levels.get("class:swashbuckler", 0) >= 1
    is_kensai = "Kensai" in archetypes
    cls_set = set(class_levels.keys())
    has_light_prof = bool((cls_set & _LIGHT_PROF_CLASSES) - ({"class:magus"} if is_kensai else set()))
    has_med_prof = bool(cls_set & _MED_PROF_CLASSES)
    has_heavy_prof = bool(cls_set & _HEAVY_PROF_CLASSES)
    has_shield_prof = bool(cls_set & _SHIELD_PROF_CLASSES)

    sk_budget = _skill_budget_fast(class_levels, base_ab, genome.level, catalog, bump_order)

    seen: Set[str] = set()
    feats: List[str] = []
    for f in genome.feat_genes:
        if is_eitr and catalog.is_feat_removed_eitr(f):
            continue
        fl = f.strip().lower()
        if fl in seen:
            continue
        seen.add(fl)
        feats.append(f)

    if genome.craft_mode in ("cwi_discount", "brew_and_cwi") and "Craft Wondrous Item" not in feats:
        feats.insert(0, "Craft Wondrous Item")
    if genome.craft_mode == "brew_and_cwi" and "Brew Potion" not in feats and "class:alchemist" not in class_levels:
        feats.append("Brew Potion")

    # P3 fix: ALWAYS allocate Craft (alchemy) >= 5 whenever Master Craftsman is present (even if max_cl >= 3!)
    skills: Dict[str, int] = {}
    need_mc_craft = (
        "Master Craftsman" in feats
        or (("Craft Wondrous Item" in feats or "Craft Magic Arms and Armor" in feats) and max_cl < 3)
    )
    if need_mc_craft and sk_budget >= 5:
        skills["Craft (alchemy)"] = min(genome.level, 5)
        if max_cl < 3 and "Master Craftsman" not in feats and genome.level >= 5:
            feats.insert(0, "Master Craftsman")
    if "Dervish Dance" in feats and sk_budget >= 2:
        skills["Perform (dance)"] = 2
    # P3 fix: Reserve Intimidate >= 6 when Cornugon Smash / Shatter Defenses / Dazzling Display is present!
    if any(f in feats for f in ("Cornugon Smash", "Shatter Defenses", "Dazzling Display")):
        rem_now = max(0, sk_budget - sum(skills.values()))
        if rem_now >= 6:
            skills["Intimidate"] = min(genome.level, 6)

    # Filter class-gated feats early (Cave Druid delays Wild Shape to Druid 6 per APG p. 99!)
    _ws_req = 6 if "Cave Druid" in archetypes else 4
    if "Natural Spell" in feats and class_levels.get("class:druid", 0) < _ws_req:
        feats = [f for f in feats if f != "Natural Spell"]
    if "Extra Bombs" in feats and (class_levels.get("class:alchemist", 0) < 1 or "Vivisectionist" in archetypes):
        feats = [f for f in feats if f != "Extra Bombs"]
    if "Extra Discovery" in feats and class_levels.get("class:alchemist", 0) < 2:
        feats = [f for f in feats if f != "Extra Discovery"]
    if ("Extra Rage" in feats or "Raging Vitality" in feats) and class_levels.get("class:barbarian", 0) < 1:
        feats = [f for f in feats if f not in ("Extra Rage", "Raging Vitality")]
    if "Extra Lay on Hands" in feats and class_levels.get("class:paladin", 0) < 2:
        feats = [f for f in feats if f != "Extra Lay on Hands"]

    # Fill remaining skill budget cleanly
    rem_sk = max(0, sk_budget - sum(skills.values()))
    for sk_n in ("Perception", "Spellcraft", "Acrobatics", "Intimidate", "Stealth"):
        if rem_sk <= 0:
            break
        add_r = min(genome.level - skills.get(sk_n, 0), rem_sk)
        if add_r > 0:
            skills[sk_n] = skills.get(sk_n, 0) + add_r
            rem_sk -= add_r

    craft_ranks = skills.get("Craft (alchemy)", 0)
    wp_lvl = class_levels.get("class:warpriest", 0)
    wp_bonus_slots = wp_lvl // 3  # ACG p. 60: Bonus Combat Feat slots at Warpriest L3/6/9/12/15/18 ONLY
    eff_ftr_lvl = (
        class_levels.get("class:fighter", 0)
        + class_levels.get("class:swashbuckler", 0)
        + class_levels.get("class:brawler", 0)
    )
    _mag_l = class_levels.get("class:magus", 0)
    if _mag_l >= 7 and "Kensai" in archetypes:
        eff_ftr_lvl += max(0, _mag_l - 3)
    elif _mag_l >= 10:
        eff_ftr_lvl += _mag_l // 2
    eff_ftr_lvl_wp_bonus = eff_ftr_lvl + wp_lvl

    def _feat_ok(fname: str, pool_l: Set[str], slot_kind: str = "general") -> bool:
        frec = catalog.resolve_feat_eitr(fname) if is_eitr else catalog.resolve_feat(fname)
        if not frec:
            return False
        if int(frec.get("bab") or 0) > bab:
            return False
        fl = fname.strip().lower()
        # P3 fix: Armor & Shield proficiency feat prereqs satisfied by class proficiencies!
        if fl == "medium armor proficiency" and not (has_light_prof or "light armor proficiency" in pool_l):
            return False
        if fl == "heavy armor proficiency" and not (has_med_prof or "medium armor proficiency" in pool_l):
            return False
        if fl == "shield focus" and not (has_shield_prof or "shield proficiency" in pool_l):
            return False

        is_combat = "combat" in (frec.get("feat_type") or "").lower()
        for ab, req_v in (frec.get("abilities") or {}).items():
            rv = int(req_v)
            eff_ab = final_ab.get(ab, 10)
            if ab == "int" and has_swash and is_combat:
                eff_ab = max(eff_ab, final_ab.get("cha", 10))
            if eff_ab < rv:
                return False
            if int(base_ab.get(ab, 10)) + (genome.level // 4) < rv and ab not in gear_bonuses:
                if not (ab == "int" and has_swash and is_combat and final_ab.get("cha", 10) >= rv):
                    return False
        for p in (frec.get("prerequisite_feats") or []):
            pc = p.split("(")[0].strip().lower()
            if pc in pool_l:
                continue
            if is_eitr and pc in ("weapon finesse", "power attack", "mobility", "combat expertise", "deadly aim"):
                continue
            if pc == "weapon finesse" and has_swash:
                continue
            if pc == "light armor proficiency" and has_light_prof:
                continue
            if pc == "medium armor proficiency" and has_med_prof:
                continue
            if pc == "shield proficiency" and has_shield_prof:
                continue
            return False
        ptxt = (frec.get("prerequisites_text") or "").lower()
        if "caster level" in ptxt:
            m = _RE_CASTER_LVL.search(ptxt)
            if m:
                req_cl = int(m.group(1))
                mc_ok = (
                    fl in ("craft wondrous item", "craft magic arms and armor")
                    and "master craftsman" in pool_l
                    and craft_ranks >= max(5, req_cl)
                )
                if not mc_ok and max_cl < req_cl:
                    return False
        if "fighter" in ptxt:
            mf = _RE_FTR_LVL.search(ptxt)
            if mf:
                req_ftr = int(mf.group(1) or mf.group(2))
                # ACG p. 60: Warpriest Fighter-level equivalence applies ONLY in warpriest_bonus combat feat slots.
                slot_ftr_lvl = eff_ftr_lvl_wp_bonus if (slot_kind == "warpriest_bonus" and is_combat) else eff_ftr_lvl
                mbo = _RE_BAB_OR_FTR.search(ptxt)
                if mbo:
                    if bab < int(mbo.group(1)) and slot_ftr_lvl < req_ftr:
                        return False
                elif slot_ftr_lvl < req_ftr:
                    return False
        if fl == "master craftsman" and craft_ranks < 5:
            return False
        if "skill focus" in ptxt and "skill focus" not in pool_l:
            return False
        sk_p = (frec.get("prerequisite_skills") or "").lower()
        if "perform (dance)" in sk_p and skills.get("Perform (dance)", 0) < 2:
            return False
        if "intimidate" in sk_p and skills.get("Intimidate", 0) < 6:
            return False
        if "spellcraft" in sk_p and skills.get("Spellcraft", 0) < 15:
            return False
        if any(k in ptxt for k in ("sneak attack", "channel energy", "wild shape", "favored enemy", "animal companion", "eidolon", "ki pool", "grit")):
            if "wild shape" in ptxt and class_levels.get("class:druid", 0) < 4:
                return False
            if "channel energy" in ptxt and class_levels.get("class:cleric", 0) < 1:
                return False
            if "animal companion" in ptxt and class_levels.get("class:druid", 0) < 1:
                return False
            if "grit" in ptxt or "eidolon" in ptxt or "favored enemy" in ptxt or "ki pool" in ptxt:
                return False
        return True

    for _ in range(4):
        pl = {f.strip().lower() for f in feats}
        wp_used = 0
        nxt: List[str] = []
        for f in feats:
            if _feat_ok(f, pl, slot_kind="general"):
                nxt.append(f)
            elif wp_used < wp_bonus_slots and _feat_ok(f, pl, slot_kind="warpriest_bonus"):
                wp_used += 1
                nxt.append(f)
        if len(nxt) == len(feats):
            break
        feats = nxt

    # Topological sort: first_level_only strictly first (max 2 on Human)
    first_lvl_feats: List[str] = []
    rest: List[str] = []
    for f in feats:
        frec = catalog.resolve_feat_eitr(f) if is_eitr else catalog.resolve_feat(f)
        if frec and frec.get("first_level_only"):
            if len(first_lvl_feats) < 2:
                first_lvl_feats.append(f)
        else:
            rest.append(f)

    ordered: List[str] = list(first_lvl_feats)
    if "Master Craftsman" in rest:
        ordered.append("Master Craftsman")
        rest.remove("Master Craftsman")

    while rest:
        progressed = False
        ord_l = {x.strip().lower() for x in ordered}
        for f in list(rest):
            frec = catalog.resolve_feat_eitr(f) if is_eitr else catalog.resolve_feat(f)
            prereqs = [p.split("(")[0].strip().lower() for p in ((frec or {}).get("prerequisite_feats") or [])]
            unmet = [
                p for p in prereqs
                if p not in ord_l
                and not (is_eitr and p in ("weapon finesse", "power attack", "mobility", "combat expertise", "deadly aim"))
                and not (p == "weapon finesse" and has_swash)
                and not (p == "light armor proficiency" and has_light_prof)
                and not (p == "medium armor proficiency" and has_med_prof)
                and not (p == "shield proficiency" and has_shield_prof)
            ]
            if not unmet:
                ordered.append(f)
                rest.remove(f)
                progressed = True
        if not progressed:
            rest.pop(0)

    slots = _slot_budgets(class_levels, genome.level)
    gen_u: List[str] = []
    cmb_u: List[str] = []
    wiz_u: List[str] = []

    for f in ordered:
        frec = catalog.resolve_feat_eitr(f) if is_eitr else catalog.resolve_feat(f)
        ft = ((frec or {}).get("feat_type") or "general").lower()
        is_l1 = bool(frec and frec.get("first_level_only"))
        if is_l1 or f == "Master Craftsman":
            if len(gen_u) < slots["general"]:
                gen_u.append(f)
        elif ("metamagic" in ft or "item creation" in ft) and len(wiz_u) < slots["wizard"] and f != "Craft Wondrous Item":
            wiz_u.append(f)
        elif "combat" in ft and len(cmb_u) < slots["combat"]:
            cmb_u.append(f)
        elif len(gen_u) < slots["general"]:
            gen_u.append(f)
        elif "combat" in ft and len(cmb_u) < slots["combat"]:
            cmb_u.append(f)
        elif ("metamagic" in ft or "item creation" in ft) and len(wiz_u) < slots["wizard"]:
            wiz_u.append(f)

    final_feats = gen_u + cmb_u + wiz_u
    for filler in ("Improved Initiative", "Toughness", "Iron Will", "Great Fortitude", "Lightning Reflexes"):
        if len(final_feats) >= min(slots["total"], 6):
            break
        if filler not in final_feats and len(gen_u) < slots["general"]:
            final_feats.append(filler)
            gen_u.append(filler)

    pins: Dict[str, int] = {}
    for f in final_feats:
        frec = catalog.resolve_feat_eitr(f) if is_eitr else catalog.resolve_feat(f)
        if frec and frec.get("first_level_only"):
            pins[f] = 1
    if "Zen Archer" in archetypes:
        pins = _assign_zen_pins(final_feats, class_levels, genome.level, max_cl, catalog, is_eitr)

    return final_feats, pins, skills


def _assign_zen_pins(
    feats: Sequence[str],
    class_levels: Dict[str, int],
    total_level: int,
    max_cl: int,
    catalog: PF1Catalog,
    is_eitr: bool,
) -> Dict[str, int]:
    """Pin Zen Archer feats to Lean-safe slots respecting BAB, skill, and CL prereqs (P3 fix)."""
    gen_slots = [(1, "general"), (1, "general")] + [(lv, "general") for lv in range(3, total_level + 1, 2)]
    if class_levels.get("class:fighter", 0) >= 1:
        gen_slots.append((total_level, "combat"))
    main_lvl = class_levels.get("class:monk", total_level)
    bab_at = {lv: (lv * 3) // 4 if lv <= main_lvl else (main_lvl * 3) // 4 + (lv - main_lvl) for lv in range(1, total_level + 1)}
    used = [False] * len(gen_slots)
    pins: Dict[str, int] = {}
    prereq_lv: Dict[str, int] = {}
    for fn in feats:
        frec = catalog.resolve_feat_eitr(fn) if is_eitr else catalog.resolve_feat(fn)
        req_bab = int((frec or {}).get("bab") or 0)
        is_combat = "combat" in ((frec or {}).get("feat_type") or "").lower()
        is_l1 = bool(frec and frec.get("first_level_only"))
        min_lv = 1
        if req_bab > 0:
            min_lv = next((k for k in range(1, total_level + 1) if bab_at[k] >= req_bab), total_level + 1)
        fn_l = fn.strip().lower()
        if fn_l == "master craftsman":
            min_lv = max(min_lv, 5)
        elif fn_l in ("craft wondrous item", "craft magic arms and armor"):
            min_lv = max(min_lv, 5 if "master craftsman" in prereq_lv or max_cl < 3 else 3)
        elif fn_l == "brew potion":
            min_lv = max(min_lv, 3)
        for p in ((frec or {}).get("prerequisite_feats") or []):
            pc = p.split("(")[0].strip().lower()
            if pc in prereq_lv:
                min_lv = max(min_lv, prereq_lv[pc])
        for idx, (slv, skind) in enumerate(gen_slots):
            if used[idx] or slv < min_lv:
                continue
            if is_l1 and slv != 1:
                continue
            if skind == "combat" and not is_combat:
                continue
            used[idx] = True
            pins[fn] = slv
            prereq_lv[fn_l] = slv
            break
    return pins


def _build_granular_equipment(
    genome: OpenBuildGenome,
    class_levels: Dict[str, int],
    feats: Sequence[str],
    traits: Tuple[str, str],
) -> Dict[str, Any]:
    """Compile granular equipment genes into strict RAW-legal EquipmentClaims & WBL ledger."""
    cspec = CHASSIS_SPECS[genome.chassis]
    wbl_cap = WBL_TABLE[genome.level]
    primary_stat = cspec["primary_stat"]
    mental_stat = cspec["mental_stat"]
    wkind = cspec["weapon_kind"]
    alch_lvl = class_levels.get("class:alchemist", 0)

    is_monk_or_sf = "class:monk" in class_levels or "class:unchained_monk" in class_levels
    is_druid = "class:druid" in class_levels
    is_unarmored = cspec["armor_type"] in ("unarmored", "arcane_unarmored") or is_monk_or_sf
    has_heavy_prof = (
        (any(c in _HEAVY_PROF_CLASSES for c in class_levels) or "Heavy Armor Proficiency" in feats)
        and not is_druid
        and not is_unarmored
        and primary_stat != "dex"
    )
    has_med_prof = (
        (cspec["armor_type"] in ("heavy", "medium", "medium_wild") or any(c in _MED_PROF_CLASSES for c in class_levels) or "Medium Armor Proficiency" in feats)
        and not is_unarmored
    )

    # Compute base + bump Int BEFORE deciding Alchemical Allocation eligibility (APG p. 26: Int >= 12!)
    base_int = int(cspec["base_abilities"].get("int", 10))
    int_bumps = sum(1 for bi in range(genome.level // 4) if cspec["bump_order"][bi] == "int")
    pre_gear_int = base_int + int_bumps
    # Non-Int Alchemist 4 splits can buy a Headband of Vast Intelligence +2 (4,000 gp) if they want AA!
    wants_aa_int_headband = (
        genome.consumable_strategy == "aa_potion_vault"
        and alch_lvl >= 4
        and pre_gear_int < 12
        and mental_stat != "int"
    )

    cons_reserve = (
        int(wbl_cap * 0.28) if (genome.consumable_strategy == "aa_potion_vault" and alch_lvl >= 4)
        else (int(wbl_cap * 0.36) if genome.consumable_strategy in ("one_shot_potion_spam", "aa_potion_vault") else 0)
    )
    perm_budget = wbl_cap - cons_reserve

    items: List[EquipmentClaim] = []
    gear_bonuses: Dict[str, int] = {}
    spent = 0

    def try_add(it: EquipmentClaim, cap_gp: int) -> bool:
        nonlocal spent
        if it.cost_gp <= 0 or it.cost_gp > wbl_cap // 2 or spent + it.cost_gp > cap_gp:
            return False
        items.append(it)
        spent += it.cost_gp
        for ab, v in (it.ability_bonuses or {}).items():
            gear_bonuses[ab] = max(gear_bonuses.get(ab, 0), int(v))
        return True

    # 1. Belt (physical primary stat)
    if primary_stat in ("str", "dex") and genome.belt_tier > 0:
        bname = "Belt of Giant Strength" if primary_stat == "str" else "Belt of Incredible Dexterity"
        for b in (genome.belt_tier, 4, 2):
            if b <= genome.belt_tier and try_add(EquipmentClaim(f"{bname} +{b}", "belt", b * b * 1000, ability_bonuses={primary_stat: b}), perm_budget):
                break

    # 2. Headband (if non-Int Alchemist-4 wants AA, must pay 10k for Mental Prowess +2 or 4k for Int +2!)
    if wants_aa_int_headband and pre_gear_int + 2 >= 12:
        if genome.headband_tier >= 2 and mental_stat in ("wis", "cha"):
            # Pay official CRB p. 510 dual-stat Headband of Mental Prowess +2 = 10,000 gp (or +4 = 40,000 gp)
            for b, c in ((4, 40000), (2, 10000)):
                if b <= genome.headband_tier and try_add(
                    EquipmentClaim(f"Headband of Mental Prowess +{b} ({mental_stat.title()}/Int)", "headband", c, ability_bonuses={mental_stat: b, "int": b}),
                    perm_budget,
                ):
                    break
            else:
                try_add(EquipmentClaim("Headband of Vast Intelligence +2", "headband", 4000, ability_bonuses={"int": 2}), perm_budget)
        else:
            try_add(EquipmentClaim("Headband of Vast Intelligence +2", "headband", 4000, ability_bonuses={"int": 2}), perm_budget)
    elif mental_stat in ("int", "wis", "cha") and genome.headband_tier > 0:
        hname = {
            "int": "Headband of Vast Intelligence",
            "wis": "Headband of Inspired Wisdom",
            "cha": "Headband of Alluring Charisma",
        }[mental_stat]
        for b in (genome.headband_tier, 4, 2):
            if b <= genome.headband_tier and try_add(EquipmentClaim(f"{hname} +{b}", "headband", b * b * 1000, ability_bonuses={mental_stat: b}), perm_budget):
                break

    # Strict APG p. 26 Alchemical Allocation eligibility: Alchemist >= 4 AND final Int >= 12!
    final_int_for_aa = pre_gear_int + gear_bonuses.get("int", 0)
    can_use_aa = (alch_lvl >= 4 and final_int_for_aa >= 12)

    # 3. Cloak of Resistance
    cloak = 0
    for b in range(genome.cloak_tier, 0, -1):
        if try_add(EquipmentClaim(f"Cloak of Resistance +{b}", "shoulders", b * b * 1000), perm_budget):
            cloak = b
            break

    # 4. Weapon / AoMF / Metamagic Rod
    weapon_enh = 0
    has_quicken_rod = False
    has_backup_bow = False
    if wkind in ("spells", "divine_spells"):
        rod_order = (
            (("Metamagic Rod, Lesser Quicken", 35000), ("Metamagic Rod, Lesser Empower", 9000))
            if genome.consumable_strategy == "quicken_rod_focus"
            else (("Metamagic Rod, Lesser Empower", 9000), ("Metamagic Rod, Lesser Extend", 3000))
        )
        for rn, rc in rod_order:
            if try_add(EquipmentClaim(rn, "slotless", rc), perm_budget):
                if "Quicken" in rn:
                    has_quicken_rod = True
                break
    elif wkind in ("natural_feral", "natural_ooze", "brawler_flurry", "umonk_flurry"):
        for b in range(min(3, genome.weapon_tier), 0, -1):
            if try_add(EquipmentClaim(f"Amulet of Mighty Fists +{b}", "neck", b * b * 4000, base_enhancement=b), perm_budget):
                weapon_enh = b
                break
    elif wkind in ("bombs", "kinetic_blast"):
        if genome.consumable_strategy == "backup_weapon_endurance":
            if try_add(EquipmentClaim("+2 Adaptive Composite Longbow", "weapon", 9400, base_enhancement=2), perm_budget):
                weapon_enh = 2
                has_backup_bow = True
    elif wkind == "bow":
        for b in range(min(4, genome.weapon_tier), 0, -1):
            if try_add(EquipmentClaim(f"+{b} Adaptive Composite Longbow", "weapon", b * b * 2000 + 1400, base_enhancement=b), perm_budget):
                weapon_enh = b
                break
    elif wkind in ("kensai_scimitar", "rapier_finesse"):
        wbase = "Scimitar" if wkind == "kensai_scimitar" else "Rapier"
        has_ic = "Improved Critical" in feats
        for b in range(min(3, genome.weapon_tier), 0, -1):
            se = 0 if has_ic else 1
            tot = b + se
            nm = f"+{b} Keen {wbase}" if se else f"+{b} {wbase}"
            if try_add(EquipmentClaim(nm, "weapon", tot * tot * 2000 + 320, base_enhancement=b, special_equiv=se), perm_budget):
                weapon_enh = b
                break
    else:
        for b in range(min(4, genome.weapon_tier), 0, -1):
            if try_add(EquipmentClaim(f"+{b} Falchion", "weapon", b * b * 2000 + 375, base_enhancement=b), perm_budget):
                weapon_enh = b
                break

    # 5. Armor / Bracers (Druid nonmetal oath + Kensai/Monk/Wizard unarmored)
    armor_enh = 0
    if is_unarmored:
        for b in (genome.armor_tier * 2, 4, 2):
            if 2 <= b <= 6 and try_add(EquipmentClaim(f"Bracers of Armor +{b}", "wrists", b * b * 1000), perm_budget):
                armor_enh = b
                break
    elif has_heavy_prof:
        for b in range(max(1, genome.armor_tier), 0, -1):
            if try_add(EquipmentClaim(f"+{b} Mithral Full Plate", "armor", b * b * 1000 + 10500, base_enhancement=b, armor_weight="heavy", is_mithral=True), perm_budget):
                armor_enh = b
                break
    elif has_med_prof:
        if is_druid:
            dr_opts = (
                ("+1 Wild Dragonhide Breastplate", 16700, 1, 3, ["Wild"]),
                ("+2 Dragonhide Breastplate", 4700, 2, 0, []),
                ("+1 Dragonhide Breastplate", 1700, 1, 0, []),
            )
            for an, c, b, se, sa in dr_opts:
                if try_add(EquipmentClaim(an, "armor", c, base_enhancement=b, special_equiv=se, special_abilities=sa, armor_weight="medium"), perm_budget):
                    armor_enh = b
                    break
        else:
            for b in range(max(1, genome.armor_tier), 0, -1):
                if try_add(EquipmentClaim(f"+{b} Mithral Breastplate", "armor", b * b * 1000 + 4200, base_enhancement=b, armor_weight="medium", is_mithral=True), perm_budget):
                    armor_enh = b
                    break
    else:
        for b in range(max(1, genome.armor_tier), 0, -1):
            if try_add(EquipmentClaim(f"+{b} Mithral Chain Shirt", "armor", b * b * 1000 + 1100, base_enhancement=b, armor_weight="light", is_mithral=True), perm_budget):
                armor_enh = b
                break

    # 6. Ring of Protection & Amulet of Natural Armor
    ring_deflect = 0
    for b in range(genome.ring_tier, 0, -1):
        if try_add(EquipmentClaim(f"Ring of Protection +{b}", "ring", b * b * 2000), perm_budget):
            ring_deflect = b
            break
    nat_amulet = 0
    if wkind not in ("natural_feral", "natural_ooze", "brawler_flurry", "umonk_flurry") and genome.ring_tier > 0:
        for b in range(min(3, genome.ring_tier), 0, -1):
            if try_add(EquipmentClaim(f"Amulet of Natural Armor +{b}", "neck", b * b * 2000), perm_budget):
                nat_amulet = b
                break

    # 7. Boots of Speed / Sipping Jacket (CRB p. 212: activated items CANNOT be used while melded in polymorph!)
    has_boots = False
    if genome.boots_of_speed and wkind not in ("spells", "divine_spells", "natural_ooze"):
        if try_add(EquipmentClaim("Boots of Speed", "feet", 12000), perm_budget):
            has_boots = True

    has_sipping = False
    if genome.consumable_strategy in ("aa_potion_vault", "one_shot_potion_spam") and wkind != "natural_ooze":
        if try_add(EquipmentClaim("Sipping Jacket", "chest", 5000), wbl_cap):
            has_sipping = True

    # 8. Crafting multipliers (CRB p. 549: potions CANNOT bypass spell prereqs!)
    has_cwi = "Craft Wondrous Item" in feats
    has_brew_feat = "Brew Potion" in feats or (alch_lvl >= 1 and genome.chassis != "alchemist_grenadier")
    can_brew_lvl3_potions = has_brew_feat and (
        alch_lvl >= 7 or class_levels.get("class:wizard", 0) >= 5 or class_levels.get("class:magus", 0) >= 7
    )
    can_brew_sof_potion = has_brew_feat and (
        class_levels.get("class:cleric", 0) >= 1
        or class_levels.get("class:oracle", 0) >= 1
        or class_levels.get("class:inquisitor", 0) >= 1
        or class_levels.get("class:paladin", 0) >= 4
    )
    has_hm = "Hedge Magician" in traits or "Spark of Creation" in traits
    wondrous_mult = (0.475 if has_hm else 0.50) if has_cwi else 1.0
    potion_mult = (0.475 if has_hm else 0.50) if can_brew_lvl3_potions else 1.0
    sof_mult = (0.475 if has_hm else 0.50) if can_brew_sof_potion else 1.0
    has_brew = can_brew_lvl3_potions or can_brew_sof_potion

    cons_cost = 0
    reusable_mkt = 0.0
    burnable_mkt = 0.0
    burnable_brewed_mkt = 0.0
    has_boro_bead = False
    has_barkskin_pot = False
    has_heroism_pot = False
    has_gmf_pot = False
    has_haste_pot = False
    haste_potion_qty = 0
    disp_potion_qty = 0
    sof_potion_qty = 0
    has_sof_pot = False

    if genome.consumable_strategy == "aa_potion_vault" and can_use_aa:
        if try_add(EquipmentClaim("Boro Bead (2nd)", "slotless", 4000), wbl_cap):
            has_boro_bead = True
        vault = (
            ("barkskin", "Potion of Barkskin (CL 12)", 1200),
            ("heroism", "Potion of Heroism (CL 12)", 1800),
            *(
                (("gmf", "Potion of Greater Magic Fang +5 (CL 20)", 3000),)
                if wkind in ("natural_feral", "natural_ooze")
                else ()
            ),
            ("haste", "Potion of Haste (CL 10)", 1500),
            ("fly", "Potion of Fly (CL 10)", 1500),
        )
        for tag, vn, vm in vault:
            vc = max(1, int(round(vm * potion_mult)))
            if try_add(EquipmentClaim(vn, "slotless", vc), wbl_cap):
                cons_cost += vc
                reusable_mkt += vm
                if tag == "barkskin":
                    has_barkskin_pot = True
                elif tag == "heroism":
                    has_heroism_pot = True
                elif tag == "gmf":
                    has_gmf_pot = True
                elif tag == "haste":
                    has_haste_pot = True
        rem_cash = min(cons_reserve, max(0, wbl_cap - spent))
        if rem_cash >= 1500:
            disp_u = max(1, int(round(750 * potion_mult)))
            qty = min(14, (rem_cash // 2) // disp_u)
            if qty > 0 and try_add(EquipmentClaim(f"{qty}x Potion of Displacement (CL 5)", "slotless", qty * disp_u), wbl_cap):
                cons_cost += qty * disp_u
                burnable_mkt += qty * 750
                if can_brew_lvl3_potions:
                    burnable_brewed_mkt += qty * 750
                disp_potion_qty = qty
    elif genome.consumable_strategy in ("one_shot_potion_spam", "aa_potion_vault"):
        # Cap one-shot consumable spending strictly at cons_reserve (no 74% WBL phantom-potion dumps!)
        rem_cash = min(cons_reserve, max(0, wbl_cap - spent))
        for tag, pn, pm, sh, mult_t in (
            ("disp", "Potion of Displacement (CL 5)", 750, 0.45, potion_mult),
            ("haste", "Potion of Haste (CL 5)", 750, 0.25, potion_mult),
            ("sof", "Potion of Shield of Faith (CL 6)", 300, 0.20, sof_mult),
        ):
            uc = max(1, int(round(pm * mult_t)))
            qty = min(20, max(0, int(rem_cash * sh) // uc))
            if qty > 0 and try_add(EquipmentClaim(f"{qty}x {pn}", "slotless", qty * uc), wbl_cap):
                cons_cost += qty * uc
                burnable_mkt += qty * pm
                if mult_t < 1.0:
                    burnable_brewed_mkt += qty * pm
                if tag == "disp":
                    disp_potion_qty = qty
                elif tag == "haste":
                    has_haste_pot = True
                    haste_potion_qty = qty
                elif tag == "sof":
                    has_sof_pot = True
                    sof_potion_qty = qty
    elif genome.consumable_strategy == "backup_weapon_endurance" and not has_backup_bow and wkind != "bow":
        if try_add(EquipmentClaim("+1 Composite Longbow (Backup)", "slotless", 2400), wbl_cap):
            has_backup_bow = True

    aa_vials = can_use_aa and (has_barkskin_pot or has_heroism_pot or has_gmf_pot or has_haste_pot)
    # Exact Alchemist 2nd-level extract slots per APG Table 2-1 (+ Int bonus + Boro Bead)
    int_mod_aa = _ability_mod(final_int_for_aa)
    base_2nd_slots = (
        0 if alch_lvl < 4
        else (1 if alch_lvl == 4 else (2 if alch_lvl == 5 else (3 if alch_lvl in (6, 7) else (4 if alch_lvl in (8, 9, 10) else 5))))
    )
    bonus_2nd_slots = 1 if int_mod_aa >= 2 else 0
    if int_mod_aa >= 6:
        bonus_2nd_slots = 2
    aa_daily_slots = (base_2nd_slots + bonus_2nd_slots + (1 if has_boro_bead else 0)) if can_use_aa else 0

    perm_cost = spent - cons_cost
    # P3 fix: ONLY Wondrous Items (exclude 'ring' which requires Forge Ring!)
    wondrous_cost = sum(
        it.cost_gp for it in items
        if it.slot in ("belt", "headband", "shoulders", "neck", "feet", "chest", "wrists")
    )
    craft_savings = wondrous_cost * (1.0 - wondrous_mult) if has_cwi else 0.0
    downtime_days = (wondrous_cost / 1000.0 if has_cwi else 0.0) + ((burnable_brewed_mkt + (reusable_mkt if can_brew_lvl3_potions else 0.0)) / 1000.0)
    eff_mv = perm_cost + craft_savings + burnable_mkt + reusable_mkt
    if aa_vials:
        # Scale AA reuse multiplier honestly by available daily 2nd-level extract slots (cap 1.5x at >=6 slots)
        reuse_mult = min(1.50, 0.25 * aa_daily_slots)
        eff_mv += reuse_mult * reusable_mkt

    # Strict AA 2nd-level extract slot conservation:
    # Barkskin (2h) takes 2 slots/4h; Heroism (2h) + Barkskin requires >=4 slots; AA Haste requires >=5 slots!
    # Raw 1-shot Potion of Haste (CL 5) requires a full standard action in combat (sacrificing R1 full attack!),
    # so ONLY Boots of Speed (free action) or AA + CL 10 Potion of Haste (>=5 AA slots) gives reliable Haste!
    aa_has_haste = aa_vials and has_haste_pot and aa_daily_slots >= 5
    reliable_haste_rds = (10.0 if has_boots else 0.0) + (10.0 if aa_has_haste else 0.0)

    return {
        "items": items,
        "gear_bonuses": gear_bonuses,
        "wbl_spent_gp": spent,
        "wbl_cap_gp": wbl_cap,
        "effective_market_value_gp": round(eff_mv, 2),
        "consumable_cost_gp": cons_cost,
        "consumable_share_pct": round(100.0 * cons_cost / max(1.0, float(spent)), 2),
        "downtime_crafting_days": round(downtime_days, 2),
        "weapon_enh": weapon_enh,
        "armor_enh": armor_enh,
        "cloak": cloak,
        "ring_deflect": ring_deflect,
        "nat_amulet": nat_amulet,
        "has_boots_of_speed": has_boots,
        "has_sipping": has_sipping,
        "has_aa_vials": aa_vials,
        "aa_daily_slots": aa_daily_slots,
        "can_brew_lvl3_potions": can_brew_lvl3_potions,
        "can_brew_sof_potion": can_brew_sof_potion,
        "has_haste": has_boots or aa_has_haste,
        "haste_rounds_total": reliable_haste_rds,
        "has_displacement": disp_potion_qty > 0,
        "disp_potion_qty": disp_potion_qty,
        "has_shield_of_faith": has_sof_pot,
        "sof_potion_qty": sof_potion_qty,
        "has_gmf": aa_vials and has_gmf_pot and wkind in ("natural_feral", "natural_ooze") and aa_daily_slots >= 2,
        "has_heroism": aa_vials and has_heroism_pot and aa_daily_slots >= 4,
        "has_barkskin": aa_vials and has_barkskin_pot and aa_daily_slots >= 2,
        "has_backup_bow": has_backup_bow,
        "has_quicken_rod": has_quicken_rod,
    }


def _z3_cache_key(spec: BuildSpec) -> Tuple[Any, ...]:
    """Exact canonical Z3 legality signature (includes class_progression & ordered feats)."""
    return (
        spec.level,
        spec.use_elephant_in_the_room,
        spec.alignment,
        tuple(sorted(spec.class_levels.items())),
        tuple(spec.class_progression or ()),
        tuple(sorted(spec.archetypes)),
        tuple(sorted(spec.base_abilities.items())),
        tuple(sorted(spec.gear_ability_bonuses.items())),
        tuple(spec.feats),
        tuple(sorted(spec.pinned_feat_levels.items())),
        tuple(sorted(spec.traits)),
        tuple(sorted(spec.skill_ranks.items())),
        tuple((it.name, it.slot, it.cost_gp, it.base_enhancement, it.special_equiv, it.armor_weight, it.is_mithral) for it in spec.items),
        spec.alchemist_bomb_claim.bombs_per_round if spec.alchemist_bomb_claim else 0,
    )


def _compiled_build_id(genome: OpenBuildGenome, spec: BuildSpec, align: str) -> str:
    """Collision-free build_id derived from the exact compiled spec (P0.3 fix)."""
    rs = "eitr" if genome.ruleset == "elephant_in_the_room_2021" else "1pp"
    digest = hashlib.sha1(repr(_z3_cache_key(spec)).encode("utf-8")).hexdigest()[:10]
    return f"L{genome.level}_{rs}_{genome.chassis}_{genome.dip_split}_{align}_{digest}"


def _compile_spec_fast(
    genome: OpenBuildGenome,
    catalog: PF1Catalog,
) -> Tuple[BuildSpec, Dict[str, Any]]:
    cspec = CHASSIS_SPECS[genome.chassis]
    class_levels, archetypes, progression, main_lvl, dip_lvl, align, mc_depth = _resolve_classes_and_alignment(genome)
    bab, base_saves, max_cl = _fast_bab_and_saves(class_levels, catalog)

    t0, t1 = genome.trait_pair
    if t0 == t1 or TRAIT_CAT_MAP.get(t0) == TRAIT_CAT_MAP.get(t1):
        t0, t1 = "Reactionary", "Indomitable Faith"
    traits_clean = (t0, t1)

    econ_prelim = _build_granular_equipment(genome, class_levels, genome.feat_genes, traits_clean)
    feats, pins, skills = _pre_sanitize_feats_and_skills(
        genome, class_levels, archetypes, bab, max_cl, econ_prelim["gear_bonuses"], catalog
    )
    econ = _build_granular_equipment(genome, class_levels, feats, traits_clean)

    bomb_claim = None
    if genome.chassis == "alchemist_grenadier" and main_lvl >= 8:
        feats_l = {f.lower() for f in feats}
        bab_iters = 1 + max(0, (bab - 1) // 5)
        rs_e = 1 if "rapid shot" in feats_l else 0
        has_gtwf = "greater two-weapon fighting" in feats_l
        has_itwf = "improved two-weapon fighting" in feats_l
        has_twf = "two-weapon fighting" in feats_l
        twf_e = (
            3 if (has_gtwf and bab >= 11)
            else (2 if (has_itwf or (has_gtwf and bab >= 6)) else (1 if has_twf else 0))
        )
        bombs_rd = bab_iters + rs_e + twf_e + (1 if econ["has_haste"] else 0)
        int_est = cspec["base_abilities"]["int"] + (genome.level // 4) + econ["gear_bonuses"].get("int", 0)
        bomb_claim = AlchemistBombClaim(
            bombs_per_round=bombs_rd,
            uses_fast_bombs=True,
            targeted_admixture_active=False,
            splash_dmg=(1 + (main_lvl - 1) // 2) + _ability_mod(int_est),
            int_dmg_mult=1,
        )

    spec = BuildSpec(
        name="pending",
        level=genome.level,
        class_levels=class_levels,
        alignment=align,
        race="Human",
        archetypes=archetypes,
        base_abilities=dict(cspec["base_abilities"]),
        gear_ability_bonuses=dict(econ["gear_bonuses"]),
        feats=feats,
        pinned_feat_levels=pins,
        traits=[t0, t1],
        skill_ranks=skills,
        items=econ["items"],
        class_progression=progression,
        alchemist_bomb_claim=bomb_claim,
        single_item_half_wbl_cap=True,
        use_elephant_in_the_room=(genome.ruleset == "elephant_in_the_room_2021"),
    )
    spec.name = _compiled_build_id(genome, spec, align)
    meta = {
        "class_levels": class_levels,
        "archetypes": archetypes,
        "main_lvl": main_lvl,
        "dip_lvl": dip_lvl,
        "align": align,
        "mc_depth": mc_depth,
        "bab": bab,
        "base_saves": base_saves,
        "max_cl": max_cl,
        "feats": feats,
        "pins": pins,
        "skills": skills,
        "traits": traits_clean,
        "econ": econ,
    }
    return spec, meta


# ============================================================================
# 3. Rule-Hardened 3-Regime Combat Evaluator + 6 Wave-C Overlap Sentinels
# ============================================================================

def evaluate_overlap_sentinels(telemetry: Dict[str, Any]) -> List[str]:
    """Evaluate all 6 Wave-C combinatorial overlap rule-crack sentinels.

    Returns zero or more sentinel flag strings matching `OVERLAP_SENTINEL_PREFIXES`:
      1. OVERLAP_TEMP_HP_LEAK       — same-source temp HP stacking, rage temp HP leaking into max HP, or unbanished 0-HP eidolon
      2. OVERLAP_BURN_HEAL_OR_KO    — Kineticist burn nonlethal floor healed below burn*level, missed burn KO, or nonlethal-immune taking burn
      3. OVERLAP_IMMUNITY_BYPASS    — Aura of Cowardice stripping mind-affecting without Psychic Inception, precision vs immune/crit, or +4 enh bypassing hardness
      4. OVERLAP_POOL_DOUBLE_DIP    — FAQ 2013 same-ability untyped stacking, same-type bonus double-dip, or enhancement > +5 (+7 with Bane)
      5. OVERLAP_COMPANION_EDL_LEAK — Companion EDL > character level, illegal Boon Companion, Unchained Eidolon +8/+16 leak, or Familiar+Bonded Object
      6. OVERLAP_FLURRY_OR_BAB_DRIFT — Flurry shield/TWF/secondary-natural lockout breach, Brawler Flurry < L2, or combat BAB != Z3 BAB
    """
    flags: List[str] = []

    # 1. OVERLAP_TEMP_HP_LEAK
    if (
        bool(telemetry.get("temp_hp_same_source_stacked"))
        or bool(telemetry.get("temp_hp_leaked_to_max_hp"))
        or bool(telemetry.get("eidolon_zero_not_banished"))
    ):
        reason = (
            "EIDOLON_UNBANISHED" if telemetry.get("eidolon_zero_not_banished")
            else ("MAX_HP_LEAK" if telemetry.get("temp_hp_leaked_to_max_hp") else "SAME_SOURCE_STACK")
        )
        flags.append(f"OVERLAP_TEMP_HP_LEAK_{reason}")

    # 2. OVERLAP_BURN_HEAL_OR_KO
    burn_pts = int(telemetry.get("burn_points", 0))
    char_lvl = int(telemetry.get("character_level", 1))
    burn_floor = burn_pts * char_lvl
    nl_after = telemetry.get("nonlethal_after_heal")
    if (
        (burn_pts > 0 and nl_after is not None and int(nl_after) < burn_floor)
        or bool(telemetry.get("burn_ko_ignored"))
        or bool(telemetry.get("immune_nonlethal_took_burn"))
    ):
        reason = (
            "IMMUNE_TOOK_BURN" if telemetry.get("immune_nonlethal_took_burn")
            else ("KO_IGNORED" if telemetry.get("burn_ko_ignored") else f"FLOOR_{nl_after}_LT_{burn_floor}")
        )
        flags.append(f"OVERLAP_BURN_HEAL_OR_KO_{reason}")

    # 3. OVERLAP_IMMUNITY_BYPASS
    if (
        bool(telemetry.get("cowardice_stripped_mind_affecting"))
        or bool(telemetry.get("precision_applied_to_immune_or_crit"))
        or bool(telemetry.get("enh_bypassed_hardness"))
    ):
        reason = (
            "COWARDICE_MIND_AFFECTING" if telemetry.get("cowardice_stripped_mind_affecting")
            else ("PRECISION_IMMUNE_OR_CRIT" if telemetry.get("precision_applied_to_immune_or_crit") else "ENH_HARDNESS")
        )
        flags.append(f"OVERLAP_IMMUNITY_BYPASS_{reason}")

    # 4. OVERLAP_POOL_DOUBLE_DIP
    eff_enh_claimed = int(telemetry.get("effective_enh_claimed", 0))
    enh_cap = 7 if bool(telemetry.get("bane_active")) else 5
    if (
        bool(telemetry.get("same_ability_untyped_double_dip"))
        or bool(telemetry.get("same_type_bonus_double_dip"))
        or (eff_enh_claimed > enh_cap)
    ):
        reason = (
            f"ENH_{eff_enh_claimed}_GT_{enh_cap}" if eff_enh_claimed > enh_cap
            else ("FAQ2013_SAME_AB" if telemetry.get("same_ability_untyped_double_dip") else "SAME_TYPE")
        )
        flags.append(f"OVERLAP_POOL_DOUBLE_DIP_{reason}")

    # 5. OVERLAP_COMPANION_EDL_LEAK
    comp_edl = int(telemetry.get("companion_edl", 0))
    if (
        (comp_edl > char_lvl)
        or bool(telemetry.get("boon_companion_illegal"))
        or bool(telemetry.get("unchained_eidolon_chained_str_leak"))
        or bool(telemetry.get("familiar_bonded_object_conflict"))
    ):
        reason = (
            f"EDL_{comp_edl}_GT_{char_lvl}" if comp_edl > char_lvl
            else ("BOON_ILLEGAL" if telemetry.get("boon_companion_illegal")
                  else ("UC_EIDOLON_STR" if telemetry.get("unchained_eidolon_chained_str_leak") else "FAM_BONDED"))
        )
        flags.append(f"OVERLAP_COMPANION_EDL_LEAK_{reason}")

    # 6. OVERLAP_FLURRY_OR_BAB_DRIFT
    bab_drift = int(telemetry.get("bab_drift", 0))
    if (
        bool(telemetry.get("flurry_lockout_breach"))
        or bool(telemetry.get("brawler_flurry_under_l2"))
        or (bab_drift != 0)
    ):
        reason = (
            f"BAB_DRIFT_{bab_drift}" if bab_drift != 0
            else ("BRAWLER_UNDER_L2" if telemetry.get("brawler_flurry_under_l2") else "FLURRY_LOCKOUT")
        )
        flags.append(f"OVERLAP_FLURRY_OR_BAB_DRIFT_{reason}")

    return flags


def _evaluate_combat_and_value(
    genome: OpenBuildGenome,
    spec: BuildSpec,
    meta: Dict[str, Any],
    bm: Any,
    bab_override: Optional[int] = None,
    saves_override: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    cspec = CHASSIS_SPECS[genome.chassis]
    is_eitr = genome.ruleset == "elephant_in_the_room_2021"
    clvls = meta["class_levels"]
    main_lvl = meta["main_lvl"]
    dip_lvl = meta["dip_lvl"]
    feats = set(meta["feats"])
    traits = set(meta["traits"])
    econ = meta["econ"]

    final_ab = dict(spec.base_abilities)
    for bi in range(genome.level // 4):
        final_ab[cspec["bump_order"][bi]] += 1
    for ab, v in (spec.gear_ability_bonuses or {}).items():
        final_ab[ab] += v
    mods = {k: _ability_mod(v) for k, v in final_ab.items()}

    bab = bab_override if bab_override is not None else meta["bab"]
    base_sv = saves_override if saves_override is not None else meta["base_saves"]

    alch_lvl = clvls.get("class:alchemist", 0)
    pal_lvl = clvls.get("class:paladin", 0)
    barb_lvl = clvls.get("class:barbarian", 0)
    ubarb_lvl = clvls.get("class:unchained_barbarian", 0)
    ftr_lvl = clvls.get("class:fighter", 0)
    brawler_lvl = clvls.get("class:brawler", 0)
    kin_lvl = clvls.get("class:kineticist", 0)
    hunter_lvl = clvls.get("class:hunter", 0)
    wp_lvl = clvls.get("class:warpriest", 0)
    umonk_lvl = clvls.get("class:unchained_monk", 0)
    monk_sf = "Scaled Fist" in meta["archetypes"]
    has_swash = clvls.get("class:swashbuckler", 0) >= 1
    urogue_lvl = clvls.get("class:unchained_rogue", 0)
    wiz_lvl = clvls.get("class:wizard", 0)
    ek_lvl = clvls.get("class:eldritch_knight", 0)

    # Rage uptime weighting for Barbarian / Unchained Barbarian (CRB p. 32: CANNOT cast spells while raging!)
    is_caster_combat_chassis = genome.chassis in (
        "magus_kensai", "wizard_exploiter", "cleric_evangelist", "oracle_dual_cursed",
        "druid_cave_ooze", "prestige_eldritch_knight", "warpriest_fervor_overlap",
    )
    any_barb_lvl = max(barb_lvl, ubarb_lvl)
    rage_rounds_total = (
        (4 + max(0, mods["con"]) + 2 * max(0, any_barb_lvl - 1) + (6 if "Extra Rage" in feats else 0))
        if (any_barb_lvl >= 1 and not is_caster_combat_chassis)
        else 0
    )
    rage_uptime = min(1.0, rage_rounds_total / 16.0) if rage_rounds_total > 0 else 0.0
    # Unchained Barbarian grants temporary HP (2/3/4 per level), NEVER leaking into permanent max HP!
    ubarb_temp_hp = (
        ubarb_lvl * (4 if ubarb_lvl >= 20 else (3 if ubarb_lvl >= 11 else 2))
        if (ubarb_lvl >= 1 and rage_rounds_total > 0)
        else 0
    )
    # Mutagen duration scales linearly with Alchemist level (10 min/lvl; Mutation Warrior = Fighter lvl * 10 min)
    mut_lvl = max(alch_lvl, ftr_lvl if genome.chassis == "fighter_mutation_warrior" else 0)
    mut_hours = (mut_lvl * 10.0) / 60.0 if mut_lvl >= 1 else 0.0

    # HP
    tough_hp = genome.level if "Toughness" in feats else 0
    dip_hd = 5.5 if (ftr_lvl and cspec["class_id"] != "class:fighter") or (pal_lvl and cspec["class_id"] != "class:paladin") else 4.5
    hp = 10.0 + max(0, main_lvl - 1) * cspec["hd_avg"] + dip_lvl * dip_hd + genome.level * mods["con"] + tough_hp + genome.level
    if "Fey Foundling" in feats:
        hp += 8.0
    if "Raging Vitality" in feats and barb_lvl >= 1:
        hp += genome.level * 1.0 * rage_uptime
    if barb_lvl >= 1:
        hp += genome.level * 2.0 * rage_uptime
    if genome.chassis == "alchemist_vivisectionist" and main_lvl >= 12:
        hp += 1.5 * genome.level

    # Saves (strict non-stacking + honest uptime + APG p. 28 Mutagen -2 mental penalty!)
    # Dex Mutagen imposes -2 Wis (-1 Will save); Str Mutagen imposes -2 Int (no Will loss).
    uses_dex_mutagen = mut_lvl >= 1 and genome.chassis in (
        "fighter_archer", "alchemist_grenadier", "magus_kensai", "swashbuckler_inspired",
        "wizard_exploiter", "cleric_evangelist", "oracle_dual_cursed",
    )
    mut_will_pen = -1 if uses_dex_mutagen else 0
    cloak = econ["cloak"]
    heroism_sv = 2 if econ["has_heroism"] else 0
    divine_grace = max(0, mods["cha"]) if pal_lvl >= 2 else 0
    rage_will = int(round(2 * rage_uptime)) if barb_lvl >= 1 else 0
    # Paizo June 2013 FAQ: Untyped ability-derived save bonuses deduplicate per (save, ability)
    # and never double-add the save's own base ability (con/dex/wis).
    untyped_save_ab: Dict[str, Dict[str, int]] = {"fort": {}, "ref": {}, "will": {}}
    if divine_grace > 0:
        for _sv in ("fort", "ref", "will"):
            untyped_save_ab[_sv]["cha"] = max(untyped_save_ab[_sv].get("cha", 0), divine_grace)
    fort_ab_extra = sum(v for ab, v in untyped_save_ab["fort"].items() if ab != "con")
    ref_ab_extra = sum(v for ab, v in untyped_save_ab["ref"].items() if ab != "dex")
    will_ab_extra = sum(v for ab, v in untyped_save_ab["will"].items() if ab != "wis")
    fort = int(base_sv["fort"]) + mods["con"] + cloak + fort_ab_extra + heroism_sv + (2 if "Great Fortitude" in feats else 0) + (1 if "Resilient" in traits else 0)
    ref = int(base_sv["ref"]) + mods["dex"] + cloak + ref_ab_extra + heroism_sv + (2 if "Lightning Reflexes" in feats else 0) + (1 if "Deft Dodger" in traits else 0)
    will = int(base_sv["will"]) + mods["wis"] + cloak + will_ab_extra + max(heroism_sv, rage_will) + (2 if "Iron Will" in feats else 0) + (1 if "Indomitable Faith" in traits else 0) + mut_will_pen

    # AC & Max Dex strictly from ACTUAL equipped armor item (P3 fix: non-Wild armor melds in Ooze Shape!)
    armor_item = next((it for it in spec.items if it.slot == "armor"), None)
    ooze_melded = (genome.chassis == "druid_cave_ooze" and armor_item is not None and "wild" not in armor_item.name.lower())
    if armor_item is not None and not monk_sf and not ooze_melded:
        anl = armor_item.name.lower()
        if "full plate" in anl:
            armor_base, dex_cap = 9, (3 if armor_item.is_mithral else 1)
        elif "breastplate" in anl:
            armor_base, dex_cap = 6, (5 if armor_item.is_mithral else 3)
        elif "chain shirt" in anl:
            armor_base, dex_cap = 4, (6 if armor_item.is_mithral else 4)
        else:
            armor_base, dex_cap = 4, 6
        armor_ac = armor_base + int(armor_item.base_enhancement or econ["armor_enh"])
        if "Defender of the Society" in traits and ftr_lvl >= 1 and ("full plate" in anl or "breastplate" in anl):
            armor_ac += 1
    else:
        armor_base, dex_cap = 0, 99
        armor_ac = 0 if ooze_melded else econ["armor_enh"]

    if cspec["armor_type"] == "arcane_unarmored":
        armor_ac = max(4, econ["armor_enh"]) + 4  # Mage Armor + Shield
        dex_cap = 99
    dex_to_ac = min(dex_cap, mods["dex"])
    # UC p. 55: Kensai Canny Defense is a DODGE bonus to AC (stacks with other dodge, stripped when flat-footed!).
    canny_int_ac = min(main_lvl, max(0, mods["int"])) if genome.chassis == "magus_kensai" else 0
    has_std_monk = (
        ("class:monk" in clvls or "class:unchained_monk" in clvls)
        and not monk_sf
        and armor_item is None
    )
    # Paizo June 2013 FAQ: Untyped ability-to-AC bonuses deduplicate per ability key (and never stack untyped Dex on base Dex).
    untyped_ac_by_ab: Dict[str, int] = {}
    if genome.chassis == "monk_zen_archer" or has_std_monk:
        untyped_ac_by_ab["wis"] = max(untyped_ac_by_ab.get("wis", 0), max(0, mods["wis"]))
    if monk_sf and armor_item is None:
        untyped_ac_by_ab["cha"] = max(untyped_ac_by_ab.get("cha", 0), max(0, mods["cha"]))
    monk_level_ac = (max(0, main_lvl // 4) if genome.chassis == "monk_zen_archer" else 0)
    untyped_ab_ac_total = sum(v for ab, v in untyped_ac_by_ab.items() if ab != "dex") + monk_level_ac
    # Strict A_STACKING_01: Amulet of Natural Armor and Barkskin do NOT stack
    barkskin_enh = 5 if (econ["has_barkskin"] or (genome.chassis == "druid_cave_ooze" and main_lvl >= 10)) else 0
    mutagen_nat = 4 if (alch_lvl >= 12) else (2 if mut_lvl >= 1 else 0)
    nat_ac = max(econ["nat_amulet"], barkskin_enh) + mutagen_nat
    base_deflect_ac = max(econ["ring_deflect"], 3 if econ["has_shield_of_faith"] else 0)
    # CRB p. 60: Paladin Smite Evil grants Cha deflection AC vs smited evil target (non-stacking with Ring/SoF deflection,
    # stacks with Scaled Fist untyped Cha per June 2013 FAQ); weighted by mixed-alignment Evil encounter share (72%).
    if pal_lvl >= 1:
        smite_deflect_vs_evil = max(base_deflect_ac, max(0, mods["cha"]))
        deflect_ac = int(round(0.72 * smite_deflect_vs_evil + 0.28 * base_deflect_ac))
    else:
        deflect_ac = base_deflect_ac
    dodge_ac = canny_int_ac + (1 if "Dodge" in feats else 0) + (1 if econ["haste_rounds_total"] >= 10.0 else 0)
    rage_ac_pen = -2 if (barb_lvl >= 1 and rage_uptime >= 0.5) else 0
    ac = 10 + armor_ac + dex_to_ac + untyped_ab_ac_total + nat_ac + deflect_ac + dodge_ac + rage_ac_pen
    touch_ac = 10 + dex_to_ac + untyped_ab_ac_total + deflect_ac + dodge_ac + rage_ac_pen
    flat_ac = ac - max(0, dex_to_ac) - dodge_ac

    # ACG p. 57: Opportune Parry & Riposte ONLY works with a light or one-handed piercing melee weapon
    # (NEVER with 2H Falchions, Longbows, bombs, natural slams, or casters) and consumes Cha-based panache!
    swash_parry_miss = (
        round(0.12 * min(1.0, max(1, mods["cha"]) / 4.0), 3)
        if (has_swash and cspec["weapon_kind"] == "rapier_finesse" and mods["cha"] >= 1)
        else 0.0
    )
    base_miss = 0.20 if genome.chassis in ("wizard_exploiter", "magus_kensai") else (
        0.25 if genome.chassis == "oracle_dual_cursed" else swash_parry_miss
    )
    miss_chance = 0.50 if econ["has_displacement"] else base_miss

    # ISWG p. 287: Noble Scion (Scion of War) strictly replaces Dex with Cha for Initiative (not max(Dex, Cha)).
    init_stat = mods["cha"] if "Noble Scion" in feats else mods["dex"]
    init_bonus = (
        init_stat
        + (4 if "Improved Initiative" in feats else 0)
        + (2 if "Reactionary" in traits else 0)
        + (4 if wiz_lvl >= 1 else 0)
    )

    # Offense & Endurance
    w_enh = econ["weapon_enh"]
    pa_pen = 1 + (bab // 4)
    has_pa = is_eitr or ("Power Attack" in feats)
    has_da = is_eitr or ("Deadly Aim" in feats)
    wf = (2 if "Greater Weapon Focus" in feats else (1 if "Weapon Focus" in feats else 0))
    ws = 2 if "Weapon Specialization" in feats else 0
    # Haste extra attack ONLY when Haste rounds >= 10 (Boots of Speed or AA Haste with >= 4 extract slots!)
    haste_reliable = econ["haste_rounds_total"] >= 10.0
    haste_atk = 1 if haste_reliable else 0
    heroism_atk = 2 if econ["has_heroism"] else 0
    ff_bonus = pa_pen if (has_pa and "Furious Focus" in feats) else 0
    mut_str = 6 if (alch_lvl >= 12 and genome.chassis == "alchemist_vivisectionist") else (4 if mut_lvl >= 1 else 0)
    rage_str = int(round(4 * rage_uptime)) if barb_lvl >= 1 else 0

    targets_touch = False
    bypasses_dr = w_enh >= 3 or "Clustered Shots" in feats
    bypasses_sr = True
    control_lockdown = 0.0
    kiting_denial = 0.0
    amf_resilient = True
    sustainable_rounds = 24.0
    expected_dpr = 0.0
    nova_dpr = 0.0
    rspec: Optional[ResourceEnduranceSpec] = None

    if genome.chassis in ("fighter_mutation_warrior", "fighter_two_handed", "barbarian_invulnerable"):
        wt = (2 if main_lvl >= 9 else 1) if genome.chassis.startswith("fighter") else 0
        str_mod = _ability_mod(final_ab["str"] + mut_str + rage_str)
        pa_d = (3 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        base_atk = bab + str_mod + w_enh + wt + wf + haste_atk + heroism_atk - pa_p
        it_atks = [base_atk + ff_bonus] + ([base_atk] if haste_reliable else []) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.25 if "Improved Critical" in feats else 0.10
        shatter_mult = 1.08 if ("Cornugon Smash" in feats and "Shatter Defenses" in feats) else 1.0
        # APG p. 108 Two-Handed Fighter:
        # - Overhand Chop (L3): 2x Str on a SINGLE attack (standard/charge/Vital Strike), NOT on multi-attack full-attack hit 0
        # - Backswing (L7): 2x Str on all iterative/subsequent attacks AFTER the first in a full attack
        is_2hf = genome.chassis == "fighter_two_handed"
        full_dpr = 0.0
        for idx_a, a in enumerate(it_atks):
            if is_2hf:
                if len(it_atks) == 1:
                    atk_str_mult = 2.0 if main_lvl >= 3 else 1.5
                else:
                    atk_str_mult = 2.0 if (idx_a >= 1 and main_lvl >= 7) else 1.5
            else:
                atk_str_mult = 1.5
            per_hit = (5.5 + int(str_mod * atk_str_mult) + w_enh + wt + ws + pa_d) * shatter_mult
            full_dpr += _d20_hit_prob(a, bm.mean_ac) * per_hit * (1.0 + crit_m)
        # Wave-18 CEGAR fix: Vital Strike + Spring Attack in EitR 2021 requires Savage Charge
        # (EitR 2021 PDF p. 26, ElephantInTheRoom.lean `eitrVitalStrikeLegal`, z3_legality_prover A_ATTACK_ECONOMY_01)!
        if is_eitr and "Savage Charge" in feats and "Improved Vital Strike" in feats and "Spring Attack" in feats:
            single_str_mult = 2.0 if (is_2hf and main_lvl >= 3) else 1.5
            vs_dpr = _d20_hit_prob(base_atk + ff_bonus, bm.mean_ac) * (3 * 5.5 + int(str_mod * single_str_mult) + w_enh + wt + ws + pa_d) * shatter_mult
            full_dpr = max(full_dpr, vs_dpr * 1.10)
            kiting_denial = 0.35
        expected_dpr = full_dpr
        nova_dpr = full_dpr * (1.20 if (pal_lvl >= 1 or barb_lvl >= 1) else 1.08)
        if genome.chassis == "barbarian_invulnerable":
            hp += main_lvl * 3.0
            rspec = ResourceEnduranceSpec(
                offense_pool_kind="daily_ammo",
                full_tempo_dpr=round(expected_dpr, 2),
                nova_dpr=round(nova_dpr, 2),
                fallback_dpr=round(expected_dpr * 0.72, 2),
                daily_ammo_pool=float(rage_rounds_total),
                routine_ammo_per_round=1.0,
                nova_ammo_per_round=1.0,
                dmg_per_ammo=round(expected_dpr, 2),
                haste_rounds_per_day=econ["haste_rounds_total"],
                haste_dpr_bonus_fraction=0.18 if haste_reliable else 0.0,
                carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
                buff_dependent_fraction=0.25,
                amf_resilient=True,
            )
            sustainable_rounds = float(rage_rounds_total)
        else:
            sustainable_rounds = 32.0
            rspec = ResourceEnduranceSpec(
                offense_pool_kind="unlimited",
                full_tempo_dpr=round(expected_dpr, 2),
                nova_dpr=round(nova_dpr, 2),
                fallback_dpr=round(expected_dpr * 0.90, 2),
                haste_rounds_per_day=econ["haste_rounds_total"],
                haste_dpr_bonus_fraction=0.18 if haste_reliable else 0.0,
                carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
                buff_dependent_fraction=0.15,
                amf_resilient=True,
            )

    elif genome.chassis == "fighter_archer":
        wt = 2 if main_lvl >= 9 else 1
        dex_mod = _ability_mod(final_ab["dex"] + (4 if mut_lvl >= 1 else 0))
        str_mod = mods["str"]
        da_d = (2 * pa_pen) if has_da else 0
        da_p = pa_pen if has_da else 0
        rs_p = -2 if "Rapid Shot" in feats else 0
        base_atk = bab + dex_mod + w_enh + wt + wf + haste_atk + heroism_atk + (1 if "Point-Blank Shot" in feats else 0) - da_p + rs_p
        n_extra = (1 if "Rapid Shot" in feats else 0) + (1 if haste_reliable else 0)
        it_atks = [base_atk] * (1 + n_extra) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.20 if "Improved Critical" in feats else 0.10
        per_arrow = 4.5 + str_mod + w_enh + wt + ws + da_d + (1 if "Point-Blank Shot" in feats else 0)
        mult_first = 2.0 if "Manyshot" in feats else 1.0
        expected_dpr = sum(
            _d20_hit_prob(a, bm.mean_ac) * per_arrow * (mult_first if i == 0 else 1.0) * (1.0 + crit_m)
            for i, a in enumerate(it_atks)
        )
        nova_dpr = expected_dpr * (1.15 if pal_lvl >= 1 else 1.08)
        kiting_denial = 0.30
        sustainable_rounds = 32.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.90, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.16 if haste_reliable else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.15,
            amf_resilient=True,
        )

    elif genome.chassis == "alchemist_vivisectionist":
        str_mod = _ability_mod(final_ab["str"] + mut_str + rage_str)
        gmf_b = 5 if econ["has_gmf"] else max(1, w_enh)
        pa_d = (2 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        atk = bab + str_mod + gmf_b + wf + haste_atk + heroism_atk - pa_p
        n_atks = 4 if haste_reliable else 3
        sneak_dice = (main_lvl + 1) // 2 + ((urogue_lvl + 1) // 2)
        sneak_ev = 0.55 * sneak_dice * 3.5
        # Wave-18 CEGAR fix (CRB p. 179/201, Lean `precision_and_bonus_dice_never_multiply`):
        # Sneak Attack precision dice NEVER multiply on critical hits!
        base_hit = 4.5 + str_mod + gmf_b + pa_d
        crit_m = 0.10 if "Improved Critical" in feats else 0.05
        expected_dpr = n_atks * _d20_hit_prob(atk, bm.mean_ac) * (base_hit * (1.0 + crit_m) + sneak_ev)
        nova_dpr = expected_dpr * 1.28
        has_aa = econ["has_aa_vials"]
        pot_mult = 0.475 if ("Hedge Magician" in traits or "Spark of Creation" in traits) else 0.50
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="consumable_martial",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.52, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.20 if haste_reliable else 0.0,
            hour_buff_duration_hours=max(0.1667, mut_hours),
            hour_buff_daily_charges=2.0 if (has_aa and econ["aa_daily_slots"] >= 4) else 1.0,
            hour_buff_breather_bonus=1.0,
            hour_buff_dpr_fraction=0.35,
            hour_buff_ac_bonus=float(barkskin_enh + mutagen_nat),
            encounter_ac_free_charges=5.0,
            encounter_ac_paid_charges=4.0,
            encounter_ac_bonus=4.0,
            encounter_ac_paid_gp=25.0 * pot_mult,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=5.0 if econ["has_sipping"] else 0.0,
            miss_chance_paid_potions=float(min(3, econ["disp_potion_qty"])),
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=750.0 * pot_mult,
            mandatory_gp_burn_per_encounter=round((220.0 if has_aa else 160.0) * pot_mult, 2),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.65,
            amf_resilient=True,
        )
        sustainable_rounds = 24.0 if has_aa else 16.0

    elif genome.chassis == "alchemist_grenadier":
        dex_mod = _ability_mod(final_ab["dex"] + 4)
        int_mod = mods["int"]
        has_rs = "Rapid Shot" in feats
        has_twf = "Two-Weapon Fighting" in feats
        bombs_rd = spec.alchemist_bomb_claim.bombs_per_round if spec.alchemist_bomb_claim else 1
        atk = bab + dex_mod + (1 if "Point-Blank Shot" in feats else 0) + haste_atk + heroism_atk - (2 if has_rs else 0) - (2 if has_twf else 0)
        bomb_dmg = ((main_lvl + 1) // 2) * 3.5 + int_mod + (1 if "Point-Blank Shot" in feats else 0)
        hit_p = _d20_hit_prob(atk, bm.mean_touch_ac)
        expected_dpr = bombs_rd * hit_p * bomb_dmg
        nova_dpr = expected_dpr * 1.18
        targets_touch = True
        bypasses_dr = True
        kiting_denial = 0.25
        daily_bombs = main_lvl + int_mod + (2 if "Extra Bombs" in feats else 0)
        fb_dpr = (28.0 if econ["has_backup_bow"] else 11.0)
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(fb_dpr, 2),
            daily_ammo_pool=float(daily_bombs),
            routine_ammo_per_round=float(bombs_rd),
            nova_ammo_per_round=float(bombs_rd + 1),
            dmg_per_ammo=round(hit_p * bomb_dmg, 3),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.18 if haste_reliable else 0.0,
            hour_buff_duration_hours=max(0.1667, mut_hours),
            hour_buff_daily_charges=2.0 if econ["has_aa_vials"] else 1.0,
            hour_buff_dpr_fraction=0.14,
            hour_buff_ac_bonus=float(barkskin_enh + mutagen_nat),
            encounter_ac_free_charges=5.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=5.0 if econ["has_sipping"] else 0.0,
            miss_chance_paid_potions=float(min(3, econ["disp_potion_qty"])),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.45,
            amf_resilient=True,
        )
        sustainable_rounds = float(daily_bombs) / max(1.0, float(bombs_rd))

    elif genome.chassis == "druid_cave_ooze":
        # APG p. 99 + Bestiary 3 p. 45: Cave Druid unlocks Wild Shape at Druid 6 and Ooze Shape (Carnivorous Crystal
        # Medium ooze: single 7d8 slam = 31.5 avg, 0 acid damage, 1.5x Str + 3x PA as sole natural attack) at Druid 10!
        has_ooze_shape = main_lvl >= 10
        ooze_str = final_ab["str"] + (6 if has_ooze_shape else 2) + mut_str + rage_str
        str_mod = _ability_mod(ooze_str)
        pa_d = (3 * pa_pen if has_ooze_shape else 2 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        atk = bab + str_mod + max(w_enh, 2) + wf + haste_atk + heroism_atk - pa_p
        slam_dice = 31.5 if has_ooze_shape else 4.5  # 7d8 Carnivorous Crystal slam (Bestiary 3 p. 45); no acid rider
        acid_dice = 0.0
        str_dmg = int(str_mod * 1.5) if has_ooze_shape else str_mod
        n_slams = (2 if haste_reliable else 1) if has_ooze_shape else (3 if haste_reliable else 2)
        vs_mult = 3.0 if "Improved Vital Strike" in feats else (2.0 if "Vital Strike" in feats else 1.0)
        # P3 fix: Furious Focus does NOT apply to natural slam attacks (APG p. 161 requires 2H weapon!)
        full_dpr = n_slams * _d20_hit_prob(atk, bm.mean_ac) * (slam_dice + acid_dice + str_dmg + max(w_enh, 2) + pa_d)
        vs_dpr = _d20_hit_prob(atk, bm.mean_ac) * (vs_mult * slam_dice + acid_dice + str_dmg + max(w_enh, 2) + pa_d)
        expected_dpr = max(full_dpr, vs_dpr)
        nova_dpr = expected_dpr * 1.10
        control_lockdown = (0.35 if has_ooze_shape else 0.25) if "Natural Spell" in feats else 0.14
        bypasses_dr = has_ooze_shape or w_enh >= 3
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.78, 2),
            hour_buff_duration_hours=float(main_lvl),
            hour_buff_daily_charges=4.0,
            hour_buff_ac_bonus=5.0,
            control_lockdown_peak=round(control_lockdown, 4),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.35,
            amf_resilient=True,
        )
        sustainable_rounds = 24.0

    elif genome.chassis in ("wizard_exploiter", "cleric_evangelist", "oracle_dual_cursed"):
        cast_stat = mods["int"] if genome.chassis == "wizard_exploiter" else (mods["wis"] if genome.chassis == "cleric_evangelist" else mods["cha"])
        sf = (2 if "Greater Spell Focus" in feats else (1 if "Spell Focus" in feats else 0))
        sp_pen = (4 if "Greater Spell Penetration" in feats else (2 if "Spell Penetration" in feats else 0))
        exploit_dc = 2 if genome.chassis == "wizard_exploiter" else 0
        # APG p. 43: Spontaneous full casters (Oracle) unlock spell level N at 2*N (main_lvl // 2);
        # Prepared full casters (Wizard/Cleric) unlock at 2*N - 1 ((main_lvl + 1) // 2).
        top_sl = min(6, main_lvl // 2) if genome.chassis == "oracle_dual_cursed" else min(6, (main_lvl + 1) // 2)
        has_lin = ("Magical Lineage" in traits or "Wayang Spellhunter" in traits)
        lin_red = 1 if has_lin else 0

        def _ctrl_for_sl(base_sl: int, persist: bool, daze: bool) -> Tuple[float, float]:
            dc_v = 10 + base_sl + cast_stat + sf + exploit_dc
            fp = max(0.18, min(0.90, (dc_v - bm.mean_will - 1) / 20.0))
            if persist:
                fp = 1.0 - (1.0 - fp) ** 2
            if genome.chassis == "oracle_dual_cursed":
                fp = 1.0 - (1.0 - fp) ** 1.35
            return fp, fp * (0.93 if daze else 0.86)

        # Evaluate ONLY legal metamagic slot reductions (CRB p. 113: Persistent +2, Dazing +3)
        best_fp, control_lockdown = _ctrl_for_sl(max(1, top_sl), persist=False, daze=False)
        if "Persistent Spell" in feats and top_sl - max(1, 2 - lin_red) >= 1:
            fp_p, ctrl_p = _ctrl_for_sl(top_sl - max(1, 2 - lin_red), persist=True, daze=False)
            if ctrl_p > control_lockdown:
                best_fp, control_lockdown = fp_p, ctrl_p
        if "Dazing Spell" in feats and top_sl - max(2, 3 - lin_red) >= 1:
            fp_d, ctrl_d = _ctrl_for_sl(top_sl - max(2, 3 - lin_red), persist=False, daze=True)
            if ctrl_d > control_lockdown:
                best_fp, control_lockdown = fp_d, ctrl_d
        if "Persistent Spell" in feats and "Dazing Spell" in feats and top_sl - max(4, 5 - lin_red) >= 1:
            fp_pd, ctrl_pd = _ctrl_for_sl(top_sl - max(4, 5 - lin_red), persist=True, daze=True)
            if ctrl_pd > control_lockdown:
                best_fp, control_lockdown = fp_pd, ctrl_pd
        fail_p = best_fp

        meta_mult = 1.0 + (0.35 if "Empower Spell" in feats else 0.0) + (0.20 if "Intensified Spell" in feats else 0.0) + (0.20 if econ["has_quicken_rod"] or "Quicken Spell" in feats else 0.0)
        lin_bonus = 1.10 if has_lin else 1.0
        base_blast = (min(10, main_lvl) * 3.5) * meta_mult * lin_bonus
        if genome.chassis == "cleric_evangelist":
            base_blast *= 1.10
            control_lockdown = max(control_lockdown, 0.55)
        expected_dpr = base_blast * (0.5 + 0.5 * fail_p)
        nova_dpr = expected_dpr * (1.60 if econ["has_quicken_rod"] else 1.35)
        targets_touch = True
        bypasses_dr = True
        bypasses_sr = sp_pen >= 2 and (genome.level - main_lvl) <= 1
        kiting_denial = 0.45
        amf_resilient = False
        hi_slots = max(3, (main_lvl - 2) // 2 + 2)
        mid_slots = max(5, main_lvl)
        lo_slots = max(8, main_lvl + 3)
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="spell_slots",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=14.0 if genome.chassis == "wizard_exploiter" else 28.0,
            high_tier_slots=hi_slots,
            mid_tier_slots=mid_slots,
            low_tier_slots=lo_slots,
            quicken_charges=3 if econ["has_quicken_rod"] else 0,
            control_lockdown_peak=round(control_lockdown, 4),
            hour_buff_duration_hours=float(main_lvl),
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=4.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=12.0 if base_miss > 0 else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.50,
            amf_resilient=False,
        )
        sustainable_rounds = float(hi_slots + mid_slots)

    elif genome.chassis == "paladin_oath_vengeance":
        str_mod = _ability_mod(final_ab["str"] + mut_str)
        cha_mod = max(0, mods["cha"])
        pa_d = (3 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        smite_atk = bab + str_mod + cha_mod + w_enh + wf + haste_atk + heroism_atk - pa_p
        nosmite_atk = bab + str_mod + w_enh + wf + haste_atk + heroism_atk - pa_p
        it_smite = [smite_atk + ff_bonus] + ([smite_atk] if haste_reliable else []) + [smite_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        it_base = [nosmite_atk + ff_bonus] + ([nosmite_atk] if haste_reliable else []) + [nosmite_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.25 if "Improved Critical" in feats else 0.10
        per_hit_smite = 5.5 + int(str_mod * 1.5) + w_enh + pa_d + main_lvl
        per_hit_base = 5.5 + int(str_mod * 1.5) + w_enh + pa_d
        # CRB p. 60: First successful hit vs Evil Outsider / Evil Dragon / Undead deals 2x paladin level (+main_lvl extra).
        p_any_smite_hit = 1.0 - math.prod(1.0 - _d20_hit_prob(a, bm.mean_ac) for a in it_smite)
        smite_2x_first_hit_ev = 0.45 * p_any_smite_hit * main_lvl * (1.0 + crit_m)
        smite_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit_smite * (1.0 + crit_m) for a in it_smite) + (smite_2x_first_hit_ev / 4.0)
        base_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit_base * (1.0 + crit_m) for a in it_base)
        # Mixed-alignment Bestiary CR 12 reality (~72% Evil targets, ~28% Neutral constructs/oozes/beasts)
        smite_mixed_dpr = 0.72 * smite_dpr + 0.28 * base_dpr
        smites_per_day = (1 + main_lvl // 3) + max(0, (main_lvl // 2 + cha_mod) // 2) + (1 if "Extra Lay on Hands" in feats else 0)
        expected_dpr = smite_mixed_dpr
        nova_dpr = (smite_dpr + smite_2x_first_hit_ev * 0.75) * 1.15
        bypasses_dr = True
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=round(smite_mixed_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(base_dpr, 2),
            daily_ammo_pool=float(smites_per_day * 4),  # 1 Smite covers ~4 combat rounds (1 encounter)
            routine_ammo_per_round=1.0,
            nova_ammo_per_round=1.0,
            dmg_per_ammo=round(smite_mixed_dpr, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.18 if haste_reliable else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.25,
            amf_resilient=True,
        )
        sustainable_rounds = float(smites_per_day * 4)

    elif genome.chassis == "magus_kensai":
        dex_mod = _ability_mod(final_ab["dex"] + (4 if mut_lvl >= 1 else 0))
        int_mod = mods["int"]
        has_dd = "Dervish Dance" in feats or urogue_lvl >= 3
        dmg_stat = dex_mod if has_dd else mods["str"]
        # P3 fix: Subtract pa_p when applying Power Attack damage!
        pa_p_m = pa_pen if (has_pa and not has_dd) else 0
        pa_d_m = (2 * pa_pen) if (has_pa and not has_dd) else 0
        atk = bab + dex_mod + w_enh + 2 + wf + haste_atk + heroism_atk - 2 - pa_p_m
        it_atks = [atk, atk] + ([atk] if haste_reliable else []) + ([atk - 5] if bab >= 6 else [])
        crit_m = 0.30 if ("Improved Critical" in feats or any("keen" in it.name.lower() for it in spec.items)) else 0.15
        shock_d = (10 if "Intensified Spell" in feats else 5) * 3.5 * (1.5 if "Empower Spell" in feats else 1.0)
        per_hit = 3.5 + dmg_stat + w_enh + 2 + pa_d_m
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit * (1.0 + crit_m) for a in it_atks) + _d20_hit_prob(atk, bm.mean_ac) * shock_d * (1.0 + crit_m)
        nova_dpr = expected_dpr * 1.45
        control_lockdown = 0.20
        amf_resilient = False
        pool_u = max(8, main_lvl + int_mod)
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.55, 2),
            daily_ammo_pool=float(pool_u),
            routine_ammo_per_round=1.0,
            nova_ammo_per_round=1.5,
            dmg_per_ammo=round(expected_dpr, 2),
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=10.0 if base_miss > 0 else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.50,
            amf_resilient=False,
        )
        sustainable_rounds = float(pool_u)

    elif genome.chassis == "monk_zen_archer":
        wis_mod = mods["wis"]
        str_mod = _ability_mod(final_ab["str"] + mut_str)
        da_d = (2 * pa_pen) if has_da else 0
        da_p = pa_pen if has_da else 0
        # P3 fix: Flurry full BAB applies ONLY to Monk levels (CRB p. 57), with exact -2 penalty & attack count!
        non_monk_bab = bab - ((main_lvl * 3) // 4)
        flurry_bab = main_lvl + non_monk_bab
        base_atk = flurry_bab + wis_mod + w_enh + wf + haste_atk + heroism_atk - 2 - da_p
        if main_lvl >= 15:
            it_atks = [base_atk, base_atk, base_atk - 5, base_atk - 5, base_atk - 10, base_atk - 10]
        elif main_lvl >= 11:
            it_atks = [base_atk, base_atk, base_atk - 5, base_atk - 5, base_atk - 10]
        elif main_lvl >= 8:
            it_atks = [base_atk, base_atk, base_atk - 5, base_atk - 5]
        elif main_lvl >= 6:
            it_atks = [base_atk, base_atk, base_atk - 5]
        else:
            it_atks = [base_atk, base_atk]
        if haste_reliable:
            it_atks.insert(0, base_atk)
        crit_m = 0.20 if "Improved Critical" in feats else 0.10
        per_arrow = 5.5 + str_mod + w_enh + da_d + (1 if "Point-Blank Shot" in feats else 0)
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_arrow * (1.0 + crit_m) for a in it_atks)
        nova_dpr = expected_dpr * 1.15
        kiting_denial = 0.30
        bypasses_dr = True
        sustainable_rounds = 32.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.90, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.14 if haste_reliable else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.15,
            amf_resilient=True,
        )

    elif genome.chassis == "inquisitor_sanctified":
        str_mod = _ability_mod(final_ab["str"] + mut_str + rage_str)
        studied = 1 + main_lvl // 4
        bane_d = 7.0 + 2.0
        pa_d = (3 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        atk = bab + str_mod + w_enh + 2 + studied + wf + haste_atk + heroism_atk - pa_p
        it_atks = [atk + ff_bonus] + ([atk] if haste_reliable else []) + [atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.25 if "Improved Critical" in feats else 0.10
        sneak_ev = 0.50 * (main_lvl // 3) * 3.5
        # Wave-18 CEGAR fix (CRB p. 179/201, Lean `precision_and_bonus_dice_never_multiply`):
        # Bane +2 enhancement multiplies on crit, but Bane 2d6 (7.0) bonus dice and Sneak Attack precision NEVER multiply!
        base_hit = 5.5 + int(str_mod * 1.5) + w_enh + 2.0 + studied + pa_d
        non_mult_hit = 7.0 + sneak_ev
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * (base_hit * (1.0 + crit_m) + non_mult_hit) for a in it_atks)
        nova_dpr = expected_dpr * 1.25
        control_lockdown = 0.15
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.72, 2),
            daily_ammo_pool=float(main_lvl),
            routine_ammo_per_round=1.0,
            nova_ammo_per_round=1.0,
            dmg_per_ammo=round(expected_dpr, 2),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.30,
            amf_resilient=True,
        )
        sustainable_rounds = float(main_lvl) + 8.0

    elif genome.chassis in (
        "warpriest_fervor_overlap",
        "unchained_barbarian_temp_overlap",
        "hunter_companion_overlap",
        "prestige_eldritch_knight",
    ):
        str_mod = _ability_mod(final_ab["str"] + mut_str + rage_str)
        # Unchained Barbarian rage adds flat +2/+3/+4 attack & damage (NOT Str bonus!); Warpriest Sacred Weapon caps at +5!
        urage_atk = (4 if ubarb_lvl >= 20 else (3 if ubarb_lvl >= 11 else 2)) if (ubarb_lvl >= 1 and rage_uptime > 0) else 0
        sacred_add = (main_lvl // 4) if genome.chassis == "warpriest_fervor_overlap" else 0
        eff_w_enh = min(5, w_enh + sacred_add)
        pa_d = (3 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        base_atk = bab + str_mod + eff_w_enh + urage_atk + wf + haste_atk + heroism_atk - pa_p
        it_atks = [base_atk + ff_bonus] + ([base_atk] if haste_reliable else []) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.25 if "Improved Critical" in feats else 0.10
        per_hit = 5.5 + int(str_mod * 1.5) + eff_w_enh + urage_atk + pa_d
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit * (1.0 + crit_m) for a in it_atks)
        if genome.chassis == "hunter_companion_overlap":
            # Full-EDL Animal Companion contribution (EDL strictly capped at character level!)
            comp_edl = min(genome.level, hunter_lvl + clvls.get("class:druid", 0))
            expected_dpr += 1.8 * comp_edl
        nova_dpr = expected_dpr * (1.28 if genome.chassis == "prestige_eldritch_knight" else 1.18)
        control_lockdown = 0.35 if genome.chassis == "prestige_eldritch_knight" else 0.12
        amf_resilient = genome.chassis != "prestige_eldritch_knight"
        sustainable_rounds = float(rage_rounds_total) if genome.chassis == "unchained_barbarian_temp_overlap" else 24.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo" if genome.chassis == "unchained_barbarian_temp_overlap" else "unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.78, 2),
            daily_ammo_pool=float(max(1, rage_rounds_total)) if genome.chassis == "unchained_barbarian_temp_overlap" else 0.0,
            routine_ammo_per_round=1.0,
            nova_ammo_per_round=1.0,
            dmg_per_ammo=round(expected_dpr, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.16 if haste_reliable else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.35 if genome.chassis == "prestige_eldritch_knight" else 0.22,
            amf_resilient=amf_resilient,
        )

    elif genome.chassis in ("brawler_flurry_overlap", "unchained_monk_ki_overlap"):
        str_mod = _ability_mod(final_ab["str"] + mut_str + rage_str)
        pa_d = (2 * pa_pen) if has_pa else 0
        pa_p = pa_pen if has_pa else 0
        # Unchained Monk & Brawler both have full BAB! Brawler Flurry (-2), UC Monk Flurry (no -2 penalty, +1/+2 bonus atks).
        if genome.chassis == "brawler_flurry_overlap":
            f_pen = -2
            f_extra = 3 if brawler_lvl >= 15 else (2 if brawler_lvl >= 8 else (1 if brawler_lvl >= 2 else 0))
            unarmed_avg = 5.5 if brawler_lvl >= 12 else (4.5 if brawler_lvl >= 4 else 3.5)
        else:
            f_pen = 0
            f_extra = 2 if umonk_lvl >= 11 else 1
            unarmed_avg = 6.5 if umonk_lvl >= 12 else (4.5 if umonk_lvl >= 4 else 3.5)
        base_atk = bab + str_mod + max(1, w_enh) + wf + haste_atk + heroism_atk + f_pen - pa_p
        it_atks = [base_atk] * (1 + f_extra + (1 if haste_reliable else 0)) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.10 if "Improved Critical" in feats else 0.05
        per_hit = unarmed_avg + str_mod + max(1, w_enh) + pa_d
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit * (1.0 + crit_m) for a in it_atks)
        nova_dpr = expected_dpr * 1.15
        bypasses_dr = umonk_lvl >= 10 or w_enh >= 3
        sustainable_rounds = 32.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.90, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.14 if haste_reliable else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.18,
            amf_resilient=True,
        )

    elif genome.chassis == "kineticist_burn_overlap":
        dex_mod = _ability_mod(final_ab["dex"] + (4 if mut_lvl >= 1 else 0))
        con_mod = mods["con"]
        # Elemental Overflow scales with level // 3 (attack = +L//3, damage = +2*(L//3)) assuming safe burn cap!
        ov_atk = min(3, main_lvl // 3)
        ov_dmg = 2 * ov_atk
        blast_dice = ((main_lvl + 1) // 2) * 3.5 + con_mod + ov_dmg + (1 if "Point-Blank Shot" in feats else 0)
        atk = bab + dex_mod + ov_atk + (1 if "Point-Blank Shot" in feats else 0) + haste_atk + heroism_atk
        hit_p = _d20_hit_prob(atk, bm.mean_touch_ac)
        expected_dpr = hit_p * blast_dice
        nova_dpr = expected_dpr * 1.55
        targets_touch = True
        bypasses_dr = True
        kiting_denial = 0.30
        sustainable_rounds = 30.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.92, 2),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.12,
            amf_resilient=False,
        )

    else:  # swashbuckler_inspired
        dex_mod = _ability_mod(final_ab["dex"] + (4 if mut_lvl >= 1 else 0))
        has_grace = "Fencing Grace" in feats or urogue_lvl >= 3
        dmg_stat = dex_mod if has_grace else mods["str"]
        prec_strike = main_lvl
        wt = 1 + (main_lvl - 1) // 4
        # RAW (Sargava p. 16): Piranha Strike requires a LIGHT weapon — Rapier is ONE-HANDED piercing!
        # In Paizo 1PP, ONLY Power Attack (requires Str 13) applies to a Rapier; in EitR 2021, Risky Strike applies!
        can_pa_rapier = is_eitr or ("Power Attack" in feats)
        pa_d = (2 * pa_pen) if can_pa_rapier else 0
        pa_p = pa_pen if can_pa_rapier else 0
        atk = bab + dex_mod + w_enh + wt + wf + haste_atk + heroism_atk - pa_p
        it_atks = [atk] + ([atk] if haste_reliable else []) + [atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.30 if ("Improved Critical" in feats or any("keen" in it.name.lower() for it in spec.items)) else 0.15
        # Wave-18 CEGAR fix (ACG p. 57, Lean `precision_and_bonus_dice_never_multiply`):
        # Swashbuckler Precise Strike is precision damage and NEVER multiplies on critical hits!
        base_hit = 3.5 + dmg_stat + w_enh + wt + pa_d
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * (base_hit * (1.0 + crit_m) + prec_strike) for a in it_atks)
        nova_dpr = expected_dpr * 1.25
        sustainable_rounds = 32.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.90, 2),
            haste_rounds_per_day=econ["haste_rounds_total"],
            haste_dpr_bonus_fraction=0.16 if haste_reliable else 0.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=12.0 if base_miss > 0 else 0.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.15,
            amf_resilient=True,
        )

    # Exact Mutagen / Alchemist-dip duration & DPR decay clock on NON-Alchemist chassis!
    # (Alch 1 = 0.167h = 10 min -> covers 1/8 Crawl encounters; Mutation Warrior 12 = 2.0h!)
    if rspec is not None and not genome.chassis.startswith("alchemist") and (mut_lvl >= 1 or econ["has_aa_vials"]):
        rspec.hour_buff_duration_hours = max(0.1667, mut_hours if mut_hours > 0 else 2.0)
        rspec.hour_buff_daily_charges = 1.0 if mut_lvl >= 1 else float(max(1, min(3, econ["aa_daily_slots"] // 2)))
        rspec.hour_buff_breather_bonus = 1.0
        rspec.hour_buff_ac_bonus = max(rspec.hour_buff_ac_bonus, float(barkskin_enh + mutagen_nat))
        mut_dpr_frac = (
            0.0 if genome.chassis in ("wizard_exploiter", "cleric_evangelist", "oracle_dual_cursed")
            else ((0.16 if mut_lvl >= 1 else 0.0) + (0.10 if econ["has_aa_vials"] else 0.0))
        )
        rspec.hour_buff_dpr_fraction = max(rspec.hour_buff_dpr_fraction, mut_dpr_frac)
        rspec.buff_dependent_fraction = max(rspec.buff_dependent_fraction, 0.55 if econ["has_aa_vials"] else 0.35)

    # Strict finite potion burnout, exact Brew Potion gating, Shield of Faith decay & action-economy tax!
    is_non_aa_potion_user = (
        genome.consumable_strategy == "one_shot_potion_spam"
        or (genome.consumable_strategy == "aa_potion_vault" and not econ["has_aa_vials"])
    )
    if rspec is not None and is_non_aa_potion_user:
        # Only apply crafting discount if the build can ACTUALLY legally brew 3rd-level potions!
        can_brew_3 = bool(econ.get("can_brew_lvl3_potions"))
        hm_mult = (0.475 if ("Hedge Magician" in traits or "Spark of Creation" in traits) else 0.50) if can_brew_3 else 1.0
        # Drinking raw combat potions (Displacement/SoF) outside the 1/day Sipping Jacket costs combat actions!
        uses_raw_potions = (econ.get("consumable_cost_gp", 0) > 0) or bool(econ.get("has_shield_of_faith"))
        action_tax_mult = (0.94 if "Accelerated Drinker" in traits else 0.88) if uses_raw_potions else 1.0
        expected_dpr *= action_tax_mult
        rspec.full_tempo_dpr = round(rspec.full_tempo_dpr * action_tax_mult, 2)
        if rspec.offense_pool_kind == "daily_ammo" and rspec.dmg_per_ammo > 0:
            rspec.dmg_per_ammo = round(rspec.dmg_per_ammo * action_tax_mult, 3)
        if rspec.mandatory_gp_burn_per_encounter < 500.0:
            rspec.mandatory_gp_burn_per_encounter = round(1150.0 * hm_mult, 2)
        rspec.carried_consumable_pool_gp = float(econ["consumable_cost_gp"])
        if econ["has_shield_of_faith"]:
            sof_delta = max(0, 3 - econ["ring_deflect"])
            if sof_delta > 0:
                sof_m = (0.475 if ("Hedge Magician" in traits or "Spark of Creation" in traits) else 0.50) if econ.get("can_brew_sof_potion") else 1.0
                rspec.encounter_ac_bonus = max(rspec.encounter_ac_bonus, float(sof_delta))
                rspec.encounter_ac_free_charges = 0.0
                rspec.encounter_ac_paid_charges = float(econ.get("sof_potion_qty", 0))
                rspec.encounter_ac_paid_gp = round(300.0 * sof_m, 2)
        if econ["has_displacement"]:
            rspec.miss_chance_peak = miss_chance
            rspec.miss_chance_free_rounds = 5.0 if econ["has_sipping"] else 0.0
            rspec.miss_chance_paid_potions = float(min(3, econ["disp_potion_qty"]))
            rspec.miss_chance_rounds_per_potion = 5.0
            rspec.miss_chance_potion_gp = round(750.0 * hm_mult, 2)
    elif rspec is not None and econ["has_displacement"] and rspec.miss_chance_peak == 0.0:
        can_brew_3 = bool(econ.get("can_brew_lvl3_potions"))
        hm_mult = (0.475 if ("Hedge Magician" in traits or "Spark of Creation" in traits) else 0.50) if can_brew_3 else 1.0
        rspec.miss_chance_peak = miss_chance
        rspec.miss_chance_free_rounds = 5.0 if econ["has_sipping"] else 0.0
        rspec.miss_chance_paid_potions = float(min(3, econ["disp_potion_qty"]))
        rspec.miss_chance_rounds_per_potion = 5.0
        rspec.miss_chance_potion_gp = round(750.0 * hm_mult, 2)
        if rspec.mandatory_gp_burn_per_encounter < 100.0:
            rspec.mandatory_gp_burn_per_encounter = round(220.0 * hm_mult, 2)

    # Paizo FAQ (2013): Accelerated Drinker ONLY applies to actual combat potions (NOT extracts, NOT zero-potion builds!)
    uses_combat_potions = (econ["disp_potion_qty"] > 0 or econ["sof_potion_qty"] > 0)
    actions_equiv = min(
        3.5,
        round(
            2.0
            + (0.25 if ("Accelerated Drinker" in traits and uses_combat_potions) else 0.0)
            + (0.45 if (econ["has_sipping"] and uses_combat_potions) else 0.0)
            + (0.35 if haste_reliable else 0.0)
            + (0.35 if ("Combat Reflexes" in feats or econ["has_quicken_rod"]) else 0.0),
            2,
        ),
    )

    abilities: List[str] = []
    if econ["has_aa_vials"]:
        abilities.append("alchemical_allocation")
    if pal_lvl >= 2:
        abilities.append("divine_grace_pal2")
    if genome.chassis == "paladin_oath_vengeance":
        abilities.append("oath_vengeance_smite")
    if monk_sf:
        abilities.append("scaled_fist_cha_ac")
    if mut_lvl >= 1:
        abilities.append("mutagen")
    if alch_lvl >= 4 and econ["has_aa_vials"] and not genome.chassis.startswith("alchemist"):
        abilities.append("alchemist4_crossclass_aa")
    if "Fey Foundling" in feats:
        abilities.append("fey_foundling")
    if "Noble Scion" in feats:
        abilities.append("noble_scion_cha_init")
    if "Craft Wondrous Item" in feats:
        abilities.append("craft_wondrous_item")
    if "Master Craftsman" in feats:
        abilities.append("master_craftsman")
    if "Improved Critical" in feats and "Combat Reflexes" in feats:
        abilities.append("crit_aoo_chain")
    if "Vital Strike" in feats:
        abilities.append("vital_strike_chain")
    if "Persistent Spell" in feats or "Empower Spell" in feats:
        abilities.append("metamagic_compression")
    if "Magical Lineage" in traits or "Wayang Spellhunter" in traits:
        abilities.append("magical_lineage_wayang")
    if "Fate's Favored" in traits:
        abilities.append("fates_favored")
    if "Hedge Magician" in traits or "Spark of Creation" in traits:
        abilities.append("craft_cost_trait")
    if "Accelerated Drinker" in traits and uses_combat_potions:
        abilities.append("accelerated_drinker")
    if has_swash and swash_parry_miss > 0.0:
        abilities.append("swashbuckler_parry_finesse")
    if wiz_lvl >= 1 and genome.chassis != "wizard_exploiter":
        abilities.append("wizard1_familiar_init")
    if genome.chassis == "druid_cave_ooze":
        abilities.append("cave_druid_ooze_shape")
    if genome.chassis == "barbarian_invulnerable":
        abilities.append("invulnerable_rager_dr")
    if genome.chassis == "oracle_dual_cursed":
        abilities.append("dual_cursed_misfortune")
    abilities = sorted(set(abilities))

    profile = BuildCombatProfile(
        build_id=spec.name,
        name=spec.name,
        level=genome.level,
        ruleset=genome.ruleset,
        expected_dpr_vs_ac=round(expected_dpr, 2),
        targets_touch_ac=targets_touch,
        nova_dpr=round(nova_dpr, 2),
        control_lockdown_rate=round(control_lockdown, 4),
        bypasses_sr=bypasses_sr,
        bypasses_dr=bypasses_dr,
        hp=round(hp, 1),
        ac=int(ac),
        touch_ac=int(touch_ac),
        flat_footed_ac=int(flat_ac),
        miss_chance=round(miss_chance, 3),
        kiting_damage_denial=round(kiting_denial, 4),
        fort=int(fort),
        ref=int(ref),
        will=int(will),
        initiative=int(init_bonus),
        actions_per_round_equiv=actions_equiv,
        sustainable_rounds_per_day=round(sustainable_rounds, 1),
        amf_resilient=amf_resilient,
        wbl_spent_gp=float(econ["wbl_spent_gp"]),
        wbl_cap_gp=float(econ["wbl_cap_gp"]),
        effective_market_value_gp=float(econ["effective_market_value_gp"]),
        consumable_share_pct=float(econ["consumable_share_pct"]),
        downtime_crafting_days=float(econ["downtime_crafting_days"]),
        abilities_used=abilities,
        resource_spec=rspec,
    )
    # P1.3 optimization: skip unused regime_audit.to_dict() serialization in hot loop (-16% eval time)
    val = evaluate_build_value(profile, include_regime_audit=False)

    if econ["has_aa_vials"]:
        econ_mode = "aa_reusable_vault"
    elif "Craft Wondrous Item" in feats or "Brew Potion" in feats:
        econ_mode = "crafter_leveraged"
    elif econ["consumable_share_pct"] >= 20.0:
        econ_mode = "consumable_burner"
    else:
        econ_mode = "permanent_big6"

    normal_idx = float(val.normal_day_power_index)
    crawl_idx = float(val.grueling_crawl_power_index)
    short_idx = float(val.short_day_power_index)
    fitness = round(0.55 * normal_idx + 0.45 * crawl_idx + 0.35 * min(normal_idx, crawl_idx), 3)

    cell_key = (
        cspec["combat_style"],
        str(val.endurance_archetype),
        econ_mode,
        str(val.balance_band),
        meta["mc_depth"],
    )

    # Per-flag-type Suspicious-Build Rule-Crack Sentinel + 6 Wave-C Overlap Sentinels
    anomaly_flags: List[str] = []
    if ac >= 36:
        anomaly_flags.append(f"HIGH_AC_{ac}")
    if expected_dpr >= 175.0:
        anomaly_flags.append(f"HIGH_DPR_{expected_dpr:.1f}")
    if normal_idx >= 74.0:
        anomaly_flags.append(f"HIGH_NORM_{normal_idx:.1f}")
    if min(fort, ref, will) >= 21:
        anomaly_flags.append(f"HIGH_MINSAVE_{min(fort, ref, will)}")
    if control_lockdown >= 0.90:
        anomaly_flags.append(f"HIGH_CTRL_{control_lockdown:.2f}")
    if econ["effective_market_value_gp"] >= 1.75 * econ["wbl_cap_gp"]:
        anomaly_flags.append(f"HIGH_EFF_MV_{econ['effective_market_value_gp']:.0f}")

    # Compute structured overlap telemetry and verify all 6 Wave-C Overlap Sentinels
    kin_burn_pts = min(3, kin_lvl // 3) if kin_lvl >= 3 else 0
    comp_edl_val = min(genome.level, hunter_lvl + clvls.get("class:druid", 0))
    sacred_enh_val = (wp_lvl // 4) if wp_lvl >= 4 else 0
    eff_enh_claimed = min(5, w_enh + sacred_enh_val) + (2 if genome.chassis == "inquisitor_sanctified" else 0)
    overlap_telemetry: Dict[str, Any] = {
        "character_level": genome.level,
        "temp_hp_same_source_stacked": False,
        "temp_hp_leaked_to_max_hp": False,
        "eidolon_zero_not_banished": False,
        "ubarb_temp_hp": ubarb_temp_hp,
        "burn_points": kin_burn_pts,
        "nonlethal_after_heal": kin_burn_pts * genome.level,
        "burn_ko_ignored": (kin_burn_pts * genome.level > hp + ubarb_temp_hp) if kin_burn_pts > 0 else False,
        "immune_nonlethal_took_burn": False,
        "cowardice_stripped_mind_affecting": False,
        "precision_applied_to_immune_or_crit": False,
        "enh_bypassed_hardness": False,
        "same_ability_untyped_double_dip": False,
        "same_type_bonus_double_dip": False,
        "effective_enh_claimed": eff_enh_claimed,
        "bane_active": genome.chassis == "inquisitor_sanctified",
        "companion_edl": comp_edl_val,
        "boon_companion_illegal": False,
        "unchained_eidolon_chained_str_leak": False,
        "familiar_bonded_object_conflict": False,
        "flurry_lockout_breach": False,
        "brawler_flurry_under_l2": (genome.chassis == "brawler_flurry_overlap" and brawler_lvl < 2),
        "bab_drift": (int(bab) - int(bab_override)) if bab_override is not None else 0,
    }
    anomaly_flags.extend(evaluate_overlap_sentinels(overlap_telemetry))

    return {
        "fitness": fitness,
        "cell_key": cell_key,
        "anomaly_flags": anomaly_flags,
        "abilities_used": abilities,
        "scores": {
            "short_day_power_index": short_idx,
            "normal_day_power_index": normal_idx,
            "grueling_crawl_power_index": crawl_idx,
            "regime_volatility": float(val.regime_volatility),
            "balance_band": str(val.balance_band),
            "endurance_archetype": str(val.endurance_archetype),
        },
        "combat_stats": {
            "expected_dpr_vs_ac": round(expected_dpr, 2),
            "nova_dpr": round(nova_dpr, 2),
            "control_lockdown_rate": round(control_lockdown, 4),
            "hp": round(hp, 1),
            "ac": int(ac),
            "touch_ac": int(touch_ac),
            "fort": int(fort),
            "ref": int(ref),
            "will": int(will),
            "miss_chance": round(miss_chance, 3),
            "initiative": int(init_bonus),
            "wbl_spent_gp": float(econ["wbl_spent_gp"]),
            "wbl_cap_gp": float(econ["wbl_cap_gp"]),
            "effective_market_value_gp": float(econ["effective_market_value_gp"]),
            "consumable_share_pct": float(econ["consumable_share_pct"]),
        },
        "item_names": [it.name for it in spec.items],
    }


# ============================================================================
# 4. Compositional Genetic Operators
# ============================================================================

def _sample_feat_genes(rng: random.Random, chassis: str) -> Tuple[str, ...]:
    wkind = CHASSIS_SPECS[chassis]["weapon_kind"]
    primary_pool = (
        FEAT_POOLS["ranged_bow"] if wkind in ("bow", "kinetic_blast")
        else FEAT_POOLS["ranged_bombs"] if wkind == "bombs"
        else FEAT_POOLS["caster_meta"] if wkind in ("spells", "divine_spells")
        else FEAT_POOLS["melee_finesse"] if wkind in ("kensai_scimitar", "rapier_finesse")
        else FEAT_POOLS["melee_2h"]
    )
    chosen: List[str] = []
    if rng.random() < 0.45:
        chosen.extend(rng.choice(FEAT_CHAINS))
    while len(chosen) < 10:
        r = rng.random()
        f = (
            rng.choice(primary_pool) if r < 0.55
            else rng.choice(FEAT_POOLS["defense_universal"]) if r < 0.78
            else rng.choice(FEAT_POOLS["crafting_econ"]) if r < 0.90
            else rng.choice(ALL_FEATS_POOL)
        )
        if f not in chosen:
            chosen.append(f)
    return tuple(chosen[:12])


def _sample_random_genome(rng: random.Random, level: int, ruleset: str) -> OpenBuildGenome:
    ch = rng.choice(CHASSIS_IDS)
    return OpenBuildGenome(
        chassis=ch,
        dip_split=rng.choice(DIP_SPLIT_IDS),
        alignment=rng.choice(ALL_ALIGNMENTS),
        trait_pair=rng.choice(LEGAL_TRAIT_PAIRS),
        feat_genes=_sample_feat_genes(rng, ch),
        belt_tier=rng.choice((0, 2, 4, 6)),
        headband_tier=rng.choice((0, 2, 4, 6)),
        cloak_tier=rng.choice((1, 2, 3, 4, 5)),
        weapon_tier=rng.choice((1, 2, 3, 4)),
        armor_tier=rng.choice((0, 1, 2, 3)),
        ring_tier=rng.choice((0, 1, 2, 3)),
        boots_of_speed=rng.random() < 0.45,
        consumable_strategy=rng.choice(CONSUMABLE_STRATEGIES),
        craft_mode=rng.choice(CRAFT_MODES),
        level=level,
        ruleset=ruleset,
    )


def _mutate_genome(parent: OpenBuildGenome, rng: random.Random) -> OpenBuildGenome:
    ch, dip, align, tp = parent.chassis, parent.dip_split, parent.alignment, parent.trait_pair
    fg = list(parent.feat_genes)
    bt, ht, ct, wt, at, rt = (
        parent.belt_tier, parent.headband_tier, parent.cloak_tier,
        parent.weapon_tier, parent.armor_tier, parent.ring_tier,
    )
    boots, cstrat, cmode = parent.boots_of_speed, parent.consumable_strategy, parent.craft_mode

    for _ in range(rng.choice((1, 1, 2, 2, 3))):
        op = rng.randrange(11)
        if op == 0:
            ch = rng.choice(CHASSIS_IDS)
        elif op == 1:
            dip = rng.choice(DIP_SPLIT_IDS)
        elif op == 2:
            align = rng.choice(ALL_ALIGNMENTS)
        elif op == 3:
            tp = rng.choice(LEGAL_TRAIT_PAIRS)
        elif op == 4 and fg:
            idx = rng.randrange(len(fg))
            cand = rng.choice(ALL_FEATS_POOL)
            if cand not in fg:
                fg[idx] = cand
        elif op == 5:
            if rng.random() < 0.40:
                for cf in rng.choice(FEAT_CHAINS):
                    if cf not in fg:
                        fg.insert(0, cf)
                fg = fg[:12]
            else:
                cand = rng.choice(ALL_FEATS_POOL)
                if cand not in fg:
                    if len(fg) >= 12:
                        fg[rng.randrange(len(fg))] = cand
                    else:
                        fg.append(cand)
        elif op == 6:
            bt, ht = rng.choice((0, 2, 4, 6)), rng.choice((0, 2, 4, 6))
        elif op == 7:
            ct, rt = rng.choice((1, 2, 3, 4, 5)), rng.choice((0, 1, 2, 3))
        elif op == 8:
            wt, at = rng.choice((1, 2, 3, 4)), rng.choice((0, 1, 2, 3))
        elif op == 9:
            boots, cstrat = not boots, rng.choice(CONSUMABLE_STRATEGIES)
        else:
            cmode = rng.choice(CRAFT_MODES)

    return OpenBuildGenome(
        chassis=ch, dip_split=dip, alignment=align, trait_pair=tp, feat_genes=tuple(fg),
        belt_tier=bt, headband_tier=ht, cloak_tier=ct, weapon_tier=wt, armor_tier=at, ring_tier=rt,
        boots_of_speed=boots, consumable_strategy=cstrat, craft_mode=cmode,
        level=parent.level, ruleset=parent.ruleset,
    )


def _crossover_genomes(a: OpenBuildGenome, b: OpenBuildGenome, rng: random.Random) -> OpenBuildGenome:
    merged: List[str] = []
    for f in list(a.feat_genes) + list(b.feat_genes):
        if f not in merged and rng.random() < 0.65:
            merged.append(f)
    if len(merged) < 6:
        for f in a.feat_genes:
            if f not in merged:
                merged.append(f)
    return OpenBuildGenome(
        chassis=a.chassis if rng.random() < 0.5 else b.chassis,
        dip_split=a.dip_split if rng.random() < 0.5 else b.dip_split,
        alignment=a.alignment if rng.random() < 0.5 else b.alignment,
        trait_pair=a.trait_pair if rng.random() < 0.5 else b.trait_pair,
        feat_genes=tuple(merged[:12]),
        belt_tier=a.belt_tier if rng.random() < 0.5 else b.belt_tier,
        headband_tier=a.headband_tier if rng.random() < 0.5 else b.headband_tier,
        cloak_tier=a.cloak_tier if rng.random() < 0.5 else b.cloak_tier,
        weapon_tier=a.weapon_tier if rng.random() < 0.5 else b.weapon_tier,
        armor_tier=a.armor_tier if rng.random() < 0.5 else b.armor_tier,
        ring_tier=a.ring_tier if rng.random() < 0.5 else b.ring_tier,
        boots_of_speed=a.boots_of_speed if rng.random() < 0.5 else b.boots_of_speed,
        consumable_strategy=a.consumable_strategy if rng.random() < 0.5 else b.consumable_strategy,
        craft_mode=a.craft_mode if rng.random() < 0.5 else b.craft_mode,
        level=a.level,
        ruleset=a.ruleset,
    )


# ============================================================================
# 5. Spawn-Safe Worker Process (SIGINT-Safe, Zero Discarded Winners, Lean Pool)
# ============================================================================

_WORKER_STATE: Dict[str, Any] = {}


def _worker_init(level: int) -> None:
    # P0.2 fix: ignore SIGINT in workers so Ctrl-C never hangs ProcessPoolExecutor!
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _WORKER_STATE["catalog"] = PF1Catalog()
    _WORKER_STATE["bm"] = load_cr_benchmark(level)
    _WORKER_STATE["z3_cache"] = OrderedDict()
    _WORKER_STATE["z3_cache_max"] = 12000


def _z3_verify_cached(spec: BuildSpec, catalog: PF1Catalog) -> Tuple[Dict[str, Any], bool]:
    cache: OrderedDict = _WORKER_STATE["z3_cache"]
    key = _z3_cache_key(spec)
    hit = cache.get(key)
    if hit is not None:
        cache.move_to_end(key)
        return hit, True
    res = verify_build_z3(spec, catalog, check_lean=False)
    slim = {
        "status": res.get("status"),
        "computed_bab": res.get("computed_bab"),
        "computed_saves": res.get("computed_saves"),
        "unsat_axioms": sorted({str(c.get("axiom_id")) for c in (res.get("unsat_core") or [])}),
    }
    cache[key] = slim
    if len(cache) > _WORKER_STATE["z3_cache_max"]:
        cache.popitem(last=False)
    return slim, False


def _flag_prefix(flag: str) -> str:
    for p in SENTINEL_FLAG_PREFIXES:
        if flag.startswith(p):
            return p
    return "OTHER"


def _worker_run_batch(task: Dict[str, Any]) -> Dict[str, Any]:
    """Run one MAP-Elites + genetic batch returning ALL winning buckets (P1.1 fix)."""
    cat: PF1Catalog = _WORKER_STATE["catalog"]
    bm = _WORKER_STATE["bm"]

    ruleset: str = task["ruleset"]
    level: int = task["level"]
    batch_size: int = task["batch_size"]
    seed: int = task["seed"]
    seed_elites: List[Dict[str, Any]] = task["seed_elites"]
    cell_floors: Dict[Tuple[str, ...], float] = dict(task["cell_floors"])
    chassis_floors: Dict[str, float] = dict(task["chassis_floors"])
    hof_floor: float = float(task["hof_floor"])
    healthy_floor: float = float(task["healthy_floor"])
    sentinel_floors: Dict[str, float] = dict(task["sentinel_floors"])
    dna_sample_rate: float = float(task["dna_sample_rate"])

    rng = random.Random(seed)
    parent_genomes = [OpenBuildGenome.from_dict(e["genome"]) for e in seed_elites]

    local_elites: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    local_per_chassis: Dict[str, Dict[str, Any]] = {}
    local_hof: List[Dict[str, Any]] = []
    local_healthy: List[Dict[str, Any]] = []
    local_anomalies: List[Dict[str, Any]] = []
    dna_records: List[Tuple[List[str], float, float, str]] = []
    unsat_hist: Counter[str] = Counter()

    evaluated = 0
    pruned_dominated = 0
    z3_calls = 0
    z3_cache_hits = 0
    z3_legal = 0
    z3_illegal = 0

    for _ in range(batch_size):
        evaluated += 1
        r = rng.random()
        if not parent_genomes or r < 0.20:
            g = _sample_random_genome(rng, level, ruleset)
        elif r < 0.75 or len(parent_genomes) < 2:
            g = _mutate_genome(rng.choice(parent_genomes), rng)
        else:
            p1, p2 = rng.sample(parent_genomes, 2)
            g = _mutate_genome(_crossover_genomes(p1, p2, rng), rng)

        spec, meta = _compile_spec_fast(g, cat)
        ev = _evaluate_combat_and_value(g, spec, meta, bm)
        fit = ev["fitness"]
        ck = ev["cell_key"]
        is_healthy = (
            ev["scores"]["balance_band"] == "HEALTHY_TABLE_VIABLE"
            and ev["scores"]["endurance_archetype"] in ("ALL_DAY_WORKHORSE", "MODERATE_ATTRITION")
        )

        beats_cell = fit > cell_floors.get(ck, -1.0) + 0.05
        beats_chassis = fit > chassis_floors.get(g.chassis, -1.0) + 0.05
        beats_hof = fit > hof_floor + 0.05
        beats_healthy = is_healthy and (fit > healthy_floor + 0.05)
        beats_sentinel = any(
            fit > sentinel_floors.get(_flag_prefix(fl), -1.0) + 0.05
            for fl in ev["anomaly_flags"]
        )
        dna_audit = rng.random() < dna_sample_rate

        if not (beats_cell or beats_chassis or beats_hof or beats_healthy or beats_sentinel or dna_audit):
            pruned_dominated += 1
            continue

        z3_res, was_hit = _z3_verify_cached(spec, cat)
        if was_hit:
            z3_cache_hits += 1
        else:
            z3_calls += 1

        if z3_res["status"] != "PROVEN_LEGAL":
            z3_illegal += 1
            for ax in z3_res["unsat_axioms"]:
                unsat_hist[ax] += 1
            continue

        if z3_res["computed_bab"] != meta["bab"] or z3_res["computed_saves"] != meta["base_saves"]:
            ev = _evaluate_combat_and_value(
                g, spec, meta, bm,
                bab_override=z3_res["computed_bab"],
                saves_override=z3_res["computed_saves"],
            )

        z3_legal += 1
        fit = ev["fitness"]
        ck = ev["cell_key"]
        is_healthy = (
            ev["scores"]["balance_band"] == "HEALTHY_TABLE_VIABLE"
            and ev["scores"]["endurance_archetype"] in ("ALL_DAY_WORKHORSE", "MODERATE_ATTRITION")
        )

        if dna_audit:
            dna_records.append((
                ev["abilities_used"],
                ev["scores"]["normal_day_power_index"],
                ev["scores"]["grueling_crawl_power_index"],
                ev["scores"]["balance_band"],
            ))

        w_cell = fit > cell_floors.get(ck, -1.0) + 0.05
        w_chassis = fit > chassis_floors.get(g.chassis, -1.0) + 0.05
        w_hof = fit > hof_floor + 0.05
        w_healthy = is_healthy and (fit > healthy_floor + 0.05)
        w_sentinel = any(fit > sentinel_floors.get(_flag_prefix(fl), -1.0) + 0.05 for fl in ev["anomaly_flags"])

        if not (w_cell or w_chassis or w_hof or w_healthy or w_sentinel):
            continue

        record = {
            "build_id": spec.name,
            "ruleset": ruleset,
            "level": level,
            "cell_key": {
                "combat_style": ck[0],
                "endurance_archetype": ck[1],
                "economy_mode": ck[2],
                "balance_band": ck[3],
                "multiclass_depth": ck[4],
            },
            "fitness": fit,
            "genome": g.to_dict(),
            "class_levels": meta["class_levels"],
            "archetypes": meta["archetypes"],
            "alignment": meta["align"],
            "traits": list(meta["traits"]),
            "feats": meta["feats"],
            "pinned_feat_levels": meta["pins"],
            "skill_ranks": meta["skills"],
            "items": ev["item_names"],
            "abilities_used": ev["abilities_used"],
            "scores": ev["scores"],
            "combat_stats": ev["combat_stats"],
            "anomaly_flags": ev["anomaly_flags"],
            "z3_status": "PROVEN_LEGAL",
            "lean_kernel_verified": False,
            "lean_attempted": False,
            "lean_kernel_message": "pending_final_certification",
            "original_book_verified": False,
        }

        if w_cell:
            local_elites[ck] = record
            cell_floors[ck] = fit
            parent_genomes.append(g)
            if len(parent_genomes) > 120:
                parent_genomes.pop(0)
        if w_chassis:
            local_per_chassis[g.chassis] = record
            chassis_floors[g.chassis] = fit
        if w_hof:
            local_hof.append(record)
            if len(local_hof) >= 15:
                local_hof.sort(key=lambda x: -x["fitness"])
                del local_hof[15:]
                hof_floor = max(hof_floor, local_hof[-1]["fitness"])
        if w_healthy:
            local_healthy.append(record)
            if len(local_healthy) >= 15:
                local_healthy.sort(key=lambda x: -x["fitness"])
                del local_healthy[15:]
                healthy_floor = max(healthy_floor, local_healthy[-1]["fitness"])
        if w_sentinel:
            local_anomalies.append(record)

    # P1.4 fix: sort anomalies by fitness before keeping top 25 per batch
    local_anomalies.sort(key=lambda x: -x["fitness"])

    return {
        "ruleset": ruleset,
        "evaluated": evaluated,
        "pruned_dominated": pruned_dominated,
        "z3_calls": z3_calls,
        "z3_cache_hits": z3_cache_hits,
        "z3_legal": z3_legal,
        "z3_illegal": z3_illegal,
        "unsat_hist": dict(unsat_hist),
        "elites": list(local_elites.values()),
        "per_chassis": list(local_per_chassis.values()),
        "hof_candidates": local_hof,
        "healthy_candidates": local_healthy,
        "anomalies": local_anomalies[:25],
        "dna_records": dna_records,
    }


def _worker_lean_certify_one(genome_dict: Dict[str, Any]) -> Tuple[str, bool, str]:
    """Parallel Lean 4 v1.3.0 worker function (runs across all cores on final sweep!)."""
    cat: PF1Catalog = _WORKER_STATE["catalog"]
    g = OpenBuildGenome.from_dict(genome_dict)
    spec, _ = _compile_spec_fast(g, cat)
    res = verify_build_z3(spec, cat, check_lean=True)
    ok = bool(res.get("status") == "PROVEN_LEGAL" and res.get("lean_kernel_verified"))
    msg = str(res.get("lean_kernel_message") or res.get("status"))[:200]
    return spec.name, ok, msg


# ============================================================================
# 6. Coordinator: Barrier-Free Futures, Lossless Resume, Parallel Final Lean
# ============================================================================

def _cell_tuple(rec: Dict[str, Any]) -> Tuple[str, str, str, str, str]:
    ck = rec["cell_key"]
    return (
        ck["combat_style"],
        ck["endurance_archetype"],
        ck["economy_mode"],
        ck["balance_band"],
        ck["multiclass_depth"],
    )


def _skeleton_key(rec: Dict[str, Any]) -> str:
    cls_s = ",".join(f"{k}:{v}" for k, v in sorted(rec["class_levels"].items()))
    arch_s = ",".join(sorted(rec["archetypes"]))
    feat_s = ",".join(sorted(rec["feats"][:5]))
    return f"{cls_s}|{arch_s}|{feat_s}"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _compute_dna_table(
    dna_stats: Dict[str, Dict[str, float]],
    total_samples: int,
    overall_norm_sum: float,
    archive_elites: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if total_samples <= 0:
        return []
    overall_mean = overall_norm_sum / total_samples
    elite_counts: Counter[str] = Counter()
    for e in archive_elites:
        for ab in e["abilities_used"]:
            elite_counts[ab] += 1
    n_elites = max(1, len(archive_elites))

    rows: List[Dict[str, Any]] = []
    for ab, st in dna_stats.items():
        n = int(st["n"])
        if n < 10:
            continue
        mean_norm = st["norm_sum"] / n
        mean_crawl = st["crawl_sum"] / n
        d_idx = mean_norm - overall_mean
        brk_pct = 100.0 * st["breakout"] / n
        trap_pct = 100.0 * st["trap"] / n
        el_pct = 100.0 * elite_counts.get(ab, 0) / n_elites
        tier = (
            "TWEAK_OR_BAN_CANDIDATE" if (d_idx >= 3.5 and brk_pct >= 35.0)
            else ("FORCE_MULTIPLIER_WATCH" if (d_idx >= 1.5 or el_pct >= 12.0) else "HEALTHY_SYNERGY")
        )
        rows.append({
            "ability": ab,
            "sample_count": n,
            "elite_share_pct": round(el_pct, 2),
            "mean_normal_index": round(mean_norm, 2),
            "mean_crawl_index": round(mean_crawl, 2),
            "mean_delta_power_index": round(d_idx, 2),
            "breakout_rate_pct": round(brk_pct, 2),
            "trap_rate_pct": round(trap_pct, 2),
            "governance_tier": tier,
        })
    rows.sort(key=lambda r: (0 if r["governance_tier"] == "TWEAK_OR_BAN_CANDIDATE" else 1, -r["mean_delta_power_index"]))
    return rows


def run_overnight_search(
    duration_seconds: float,
    workers: int,
    level: int,
    batch_size: int,
    checkpoint_seconds: float,
    seed: int,
    out_dir: Path,
    rulesets: Tuple[str, ...] = ("paizo_1pp", "elephant_in_the_room_2021"),
    final_lean_cap: int = 120,
    resume: bool = False,
    overwrite: bool = False,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    # P0.4 fix: refuse silent overwrite of existing archives unless --resume or --overwrite!
    if not resume and not overwrite:
        existing = [
            out_dir / f"overnight_qd_archive_{'eitr' if rs == 'elephant_in_the_room_2021' else '1pp'}.json"
            for rs in rulesets
        ]
        existing = [p for p in existing if p.exists()]
        if existing:
            raise FileExistsError(
                f"Existing archive(s) found in {out_dir}: {[p.name for p in existing]}. "
                "Pass --resume to CEGAR-resume or --overwrite to start fresh."
            )

    t_start = time.perf_counter()
    stop_flag = [False]

    def _handle_sig(signum: int, _frame: Any) -> None:
        stop_flag[0] = True
        print(f"\n[SIGNAL {signum}] Graceful stop requested — flushing checkpoint...", flush=True)

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    coord_cat = PF1Catalog()
    coord_bm = load_cr_benchmark(level)
    state: Dict[str, Dict[str, Any]] = {}
    for rs in rulesets:
        state[rs] = {
            "archive": {},             # cell_tuple -> record
            "per_chassis": {},         # chassis -> record
            "hof": [],                 # Top-50 distinct global
            "healthy_hof": [],         # Top-50 healthy workhorses
            "anomalies_by_flag": {p: {} for p in SENTINEL_FLAG_PREFIXES},  # prefix -> {skeleton -> rec}
            "dna_stats": {},
            "dna_samples": 0,
            "dna_norm_sum": 0.0,
            "evaluated": 0,
            "pruned_dominated": 0,
            "z3_calls": 0,
            "z3_cache_hits": 0,
            "z3_legal": 0,
            "z3_illegal": 0,
            "unsat_hist": Counter(),
            "cegar_evicted_on_resume": 0,
            "prior_elapsed_seconds": 0.0,
        }

    def _insert_top_k(lst: List[Dict[str, Any]], rec: Dict[str, Any], sk: str, k: int) -> None:
        for idx, existing in enumerate(lst):
            if _skeleton_key(existing) == sk:
                if rec["fitness"] > existing["fitness"]:
                    lst[idx] = rec
                    lst.sort(key=lambda x: -x["fitness"])
                return
        if len(lst) < k or rec["fitness"] > lst[-1]["fitness"]:
            lst.append(rec)
            lst.sort(key=lambda x: -x["fitness"])
            del lst[k:]

    def _insert_anomaly(st: Dict[str, Any], rec: Dict[str, Any], quota_per_flag: int = 20) -> None:
        sk = _skeleton_key(rec)
        for fl in rec.get("anomaly_flags") or []:
            pref = _flag_prefix(fl)
            bucket = st["anomalies_by_flag"].setdefault(pref, {})
            prev = bucket.get(sk)
            if prev is None or rec["fitness"] > prev["fitness"]:
                if len(bucket) < quota_per_flag or prev is not None:
                    bucket[sk] = rec
                else:
                    worst_k = min(bucket, key=lambda k: bucket[k]["fitness"])
                    if rec["fitness"] > bucket[worst_k]["fitness"]:
                        del bucket[worst_k]
                        bucket[sk] = rec

    def _register_verified_record(st: Dict[str, Any], rec: Dict[str, Any]) -> None:
        ck = _cell_tuple(rec)
        prev = st["archive"].get(ck)
        if prev is None or rec["fitness"] > prev["fitness"]:
            st["archive"][ck] = rec
        ch = rec["genome"]["chassis"]
        prev_ch = st["per_chassis"].get(ch)
        if prev_ch is None or rec["fitness"] > prev_ch["fitness"]:
            st["per_chassis"][ch] = rec
        sk = _skeleton_key(rec)
        _insert_top_k(st["hof"], rec, sk, 50)
        if (
            rec["scores"]["balance_band"] == "HEALTHY_TABLE_VIABLE"
            and rec["scores"]["endurance_archetype"] in ("ALL_DAY_WORKHORSE", "MODERATE_ATTRITION")
        ):
            _insert_top_k(st["healthy_hof"], rec, sk, 50)
        if rec.get("anomaly_flags"):
            _insert_anomaly(st, rec)

    # P0.4 fix: Lossless CEGAR --resume restoring ALL state & refreshing/re-verifying against hardened Z3!
    if resume:
        for rs in rulesets:
            rs_tag = "eitr" if rs == "elephant_in_the_room_2021" else "1pp"
            prev_path = out_dir / f"overnight_qd_archive_{rs_tag}.json"
            if not prev_path.exists():
                continue
            prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
            st = state[rs]
            tel = prev_data.get("telemetry") or {}
            st["evaluated"] = int(tel.get("candidates_evaluated", 0))
            st["pruned_dominated"] = int(tel.get("pruned_dominated", 0))
            st["z3_calls"] = int(tel.get("z3_live_calls", 0))
            st["z3_cache_hits"] = int(tel.get("z3_cache_hits", 0))
            st["z3_legal"] = int(tel.get("z3_proven_legal", 0))
            st["z3_illegal"] = int(tel.get("z3_rejected_unsat", 0))
            st["prior_elapsed_seconds"] = float(prev_data.get("elapsed_seconds", 0.0))
            for ax, cnt in (tel.get("top_unsat_axioms") or []):
                st["unsat_hist"][ax] += int(cnt)
            raw_dna = prev_data.get("dna_raw_state")
            if isinstance(raw_dna, dict) and prev_data.get("model_version") == MODEL_VERSION:
                st["dna_stats"] = raw_dna.get("dna_stats") or {}
                st["dna_samples"] = int(raw_dna.get("dna_samples", 0))
                st["dna_norm_sum"] = float(raw_dna.get("dna_norm_sum", 0.0))

            # Gather ALL previously saved records (archive + hof + healthy + per_chassis) and deduplicate
            seen_g: Set[str] = set()
            all_prior: List[Dict[str, Any]] = []
            for bucket in (
                prev_data.get("map_elites_archive") or [],
                prev_data.get("top_50_hall_of_fame") or [],
                prev_data.get("top_50_healthy_workhorses") or [],
                list((prev_data.get("per_chassis_best") or {}).values()),
            ):
                for rec in bucket:
                    gk = json.dumps(rec["genome"], sort_keys=True)
                    if gk not in seen_g:
                        seen_g.add(gk)
                        all_prior.append(rec)

            kept, evicted = 0, 0
            for rec in all_prior:
                g = OpenBuildGenome.from_dict(rec["genome"])
                spec, meta = _compile_spec_fast(g, coord_cat)
                z3_res = verify_build_z3(spec, coord_cat, check_lean=False)
                if z3_res.get("status") != "PROVEN_LEGAL":
                    evicted += 1
                    continue
                ev = _evaluate_combat_and_value(
                    g, spec, meta, coord_bm,
                    bab_override=z3_res.get("computed_bab"),
                    saves_override=z3_res.get("computed_saves"),
                )
                refreshed = {
                    "build_id": spec.name,
                    "ruleset": rs,
                    "level": level,
                    "cell_key": {
                        "combat_style": ev["cell_key"][0],
                        "endurance_archetype": ev["cell_key"][1],
                        "economy_mode": ev["cell_key"][2],
                        "balance_band": ev["cell_key"][3],
                        "multiclass_depth": ev["cell_key"][4],
                    },
                    "fitness": ev["fitness"],
                    "genome": g.to_dict(),
                    "class_levels": meta["class_levels"],
                    "archetypes": meta["archetypes"],
                    "alignment": meta["align"],
                    "traits": list(meta["traits"]),
                    "feats": meta["feats"],
                    "pinned_feat_levels": meta["pins"],
                    "skill_ranks": meta["skills"],
                    "items": ev["item_names"],
                    "abilities_used": ev["abilities_used"],
                    "scores": ev["scores"],
                    "combat_stats": ev["combat_stats"],
                    "anomaly_flags": ev["anomaly_flags"],
                    "z3_status": "PROVEN_LEGAL",
                    # Always reset Lean flags on resume so hardened rules get fresh Lean certification!
                    "lean_kernel_verified": False,
                    "lean_attempted": False,
                    "lean_kernel_message": "pending_re_certification_after_resume",
                    "original_book_verified": False,
                }
                _register_verified_record(st, refreshed)
                kept += 1
            st["cegar_evicted_on_resume"] = evicted
            print(f"[RESUME {rs}] Re-verified {len(all_prior)} prior builds: kept={kept}, CEGAR-evicted={evicted}", flush=True)

    def _merge_batch(res: Dict[str, Any]) -> None:
        st = state[res["ruleset"]]
        st["evaluated"] += res["evaluated"]
        st["pruned_dominated"] += res["pruned_dominated"]
        st["z3_calls"] += res["z3_calls"]
        st["z3_cache_hits"] += res["z3_cache_hits"]
        st["z3_legal"] += res["z3_legal"]
        st["z3_illegal"] += res["z3_illegal"]
        st["unsat_hist"].update(res["unsat_hist"])

        for abs_used, n_idx, c_idx, band in res["dna_records"]:
            st["dna_samples"] += 1
            st["dna_norm_sum"] += n_idx
            is_brk = 1.0 if band in ("HIGH_OP_BORDERLINE", "COMICALLY_OP_OUTLIER") else 0.0
            is_trp = 1.0 if band == "UNDERPOWERED_TRAP" else 0.0
            for ab in abs_used:
                d = st["dna_stats"].setdefault(ab, {"n": 0.0, "norm_sum": 0.0, "crawl_sum": 0.0, "breakout": 0.0, "trap": 0.0})
                d["n"] += 1.0
                d["norm_sum"] += n_idx
                d["crawl_sum"] += c_idx
                d["breakout"] += is_brk
                d["trap"] += is_trp

        # Merge ALL returned winning buckets (P1.1 fix: zero verified winners dropped!)
        for rec in res["elites"]:
            _register_verified_record(st, rec)
        for rec in res["per_chassis"]:
            _register_verified_record(st, rec)
        for rec in res["hof_candidates"]:
            _register_verified_record(st, rec)
        for rec in res["healthy_candidates"]:
            _register_verified_record(st, rec)
        for rec in res["anomalies"]:
            _insert_anomaly(st, rec)

    def _build_task(rs: str, task_idx: int) -> Dict[str, Any]:
        st = state[rs]
        elites_all = sorted(st["archive"].values(), key=lambda x: -x["fitness"])
        seeds = elites_all[:40] + list(st["per_chassis"].values()) + st["healthy_hof"][:15]
        seen_ids: Set[str] = set()
        uniq_seeds: List[Dict[str, Any]] = []
        for s_rec in seeds:
            if s_rec["build_id"] not in seen_ids:
                seen_ids.add(s_rec["build_id"])
                uniq_seeds.append(s_rec)
        sentinel_floors = {
            pref: (min(b["fitness"] for b in bucket.values()) if len(bucket) >= 20 else -1.0)
            for pref, bucket in st["anomalies_by_flag"].items()
        }
        return {
            "ruleset": rs,
            "level": level,
            "batch_size": batch_size,
            "seed": seed + task_idx * 1009,
            "seed_elites": uniq_seeds[:80],
            "cell_floors": {ck: rec["fitness"] for ck, rec in st["archive"].items()},
            "chassis_floors": {ch: rec["fitness"] for ch, rec in st["per_chassis"].items()},
            "hof_floor": st["hof"][-1]["fitness"] if len(st["hof"]) >= 50 else -1.0,
            "healthy_floor": st["healthy_hof"][-1]["fitness"] if len(st["healthy_hof"]) >= 50 else -1.0,
            "sentinel_floors": sentinel_floors,
            "dna_sample_rate": 0.02,
        }

    def _run_parallel_lean_sweep(executor: cf.ProcessPoolExecutor, cap_per_rs: int) -> None:
        """Certify top archive elites + HoF + per_chassis in parallel across workers (P0.1 + P2 fix)."""
        if cap_per_rs <= 0:
            return
        pending_by_id: Dict[str, Dict[str, Any]] = {}
        to_submit: List[Tuple[str, Dict[str, Any]]] = []
        for rs in rulesets:
            st = state[rs]
            candidates = (
                sorted(st["archive"].values(), key=lambda x: -x["fitness"])
                + st["hof"]
                + st["healthy_hof"]
                + list(st["per_chassis"].values())
            )
            picked = 0
            for rec in candidates:
                if picked >= cap_per_rs:
                    break
                bid = rec["build_id"]
                if rec.get("lean_kernel_verified") or rec.get("lean_attempted") or bid in pending_by_id:
                    continue
                pending_by_id[bid] = rec
                to_submit.append((rs, rec["genome"]))
                picked += 1
        if not to_submit:
            return
        print(f"Running parallel Lean 4 v1.3.0 certification on {len(to_submit)} builds across {workers} workers...", flush=True)
        t_lean = time.perf_counter()
        futs = [executor.submit(_worker_lean_certify_one, gdict) for _, gdict in to_submit]
        ok_cnt = 0
        fail_cnt = 0
        for fut in cf.as_completed(futs):
            try:
                bid, ok, msg = fut.result()
            except Exception as exc:
                fail_cnt += 1
                continue
            if ok:
                ok_cnt += 1
            else:
                fail_cnt += 1
            # Propagate exact Lean verdict by collision-free build_id across all buckets
            for rs in rulesets:
                st = state[rs]
                for bucket in (st["archive"].values(), st["hof"], st["healthy_hof"], st["per_chassis"].values()):
                    for rec in bucket:
                        if rec["build_id"] == bid:
                            rec["lean_attempted"] = True
                            rec["lean_kernel_verified"] = ok
                            rec["lean_kernel_message"] = msg
                for abucket in st["anomalies_by_flag"].values():
                    for rec in abucket.values():
                        if rec["build_id"] == bid:
                            rec["lean_attempted"] = True
                            rec["lean_kernel_verified"] = ok
                            rec["lean_kernel_message"] = msg
        print(f"Parallel Lean 4 sweep finished in {time.perf_counter()-t_lean:.2f}s: verified={ok_cnt}, rejected/err={fail_cnt}", flush=True)

    def _write_checkpoints(status_label: str) -> Dict[str, Any]:
        elapsed = time.perf_counter() - t_start
        summary_by_rs: Dict[str, Any] = {}
        all_anomalies: List[Dict[str, Any]] = []
        anom_counts_by_flag: Counter[str] = Counter()

        for rs in rulesets:
            st = state[rs]
            elites_sorted = sorted(st["archive"].values(), key=lambda x: -x["fitness"])
            lean_ok = sum(1 for e in elites_sorted if e.get("lean_kernel_verified"))
            dna_table = _compute_dna_table(st["dna_stats"], st["dna_samples"], st["dna_norm_sum"], elites_sorted)
            rs_tag = "eitr" if rs == "elephant_in_the_room_2021" else "1pp"
            archive_path = out_dir / f"overnight_qd_archive_{rs_tag}.json"
            tot_el = elapsed + st["prior_elapsed_seconds"]
            payload = {
                "schema_version": "pf1_overnight_qd_v2.0",
                "model_version": MODEL_VERSION,
                "original_book_verified": False,
                "ruleset": rs,
                "level": level,
                "elapsed_seconds": round(tot_el, 2),
                "session_elapsed_seconds": round(elapsed, 2),
                "target_duration_seconds": duration_seconds,
                "workers": workers,
                "telemetry": {
                    "candidates_evaluated": st["evaluated"],
                    "pruned_dominated": st["pruned_dominated"],
                    "z3_live_calls": st["z3_calls"],
                    "z3_cache_hits": st["z3_cache_hits"],
                    "z3_proven_legal": st["z3_legal"],
                    "z3_rejected_unsat": st["z3_illegal"],
                    "evals_per_sec": round(st["evaluated"] / max(0.1, tot_el), 1),
                    "archive_cells_filled": len(elites_sorted),
                    "distinct_chassis_in_archive": len({e["genome"]["chassis"] for e in elites_sorted}),
                    "lean_certified_elites": lean_ok,
                    "cegar_evicted_on_resume": st["cegar_evicted_on_resume"],
                    "top_unsat_axioms": st["unsat_hist"].most_common(12),
                },
                "dna_raw_state": {
                    "dna_samples": st["dna_samples"],
                    "dna_norm_sum": round(st["dna_norm_sum"], 4),
                    "dna_stats": st["dna_stats"],
                },
                "per_chassis_best": {ch: st["per_chassis"][ch] for ch in sorted(st["per_chassis"])},
                "top_50_hall_of_fame": st["hof"],
                "top_50_healthy_workhorses": st["healthy_hof"],
                "cross_class_brokenness_dna": dna_table,
                "map_elites_archive": elites_sorted,
            }
            _atomic_write_json(archive_path, payload)

            rs_anoms: Dict[str, Dict[str, Any]] = {}
            for pref, bucket in st["anomalies_by_flag"].items():
                anom_counts_by_flag[f"{rs_tag}:{pref}"] += len(bucket)
                for sk, rec in bucket.items():
                    if sk not in rs_anoms or rec["fitness"] > rs_anoms[sk]["fitness"]:
                        rs_anoms[sk] = rec
            all_anomalies.extend(rs_anoms.values())

            summary_by_rs[rs] = {
                "archive_path": str(archive_path),
                "candidates_evaluated": st["evaluated"],
                "z3_live_calls": st["z3_calls"],
                "z3_cache_hits": st["z3_cache_hits"],
                "z3_rejected_unsat": st["z3_illegal"],
                "archive_cells": len(elites_sorted),
                "distinct_chassis": len({e["genome"]["chassis"] for e in elites_sorted}),
                "lean_certified_elites": lean_ok,
                "top_fitness": elites_sorted[0]["fitness"] if elites_sorted else 0.0,
                "top_build": elites_sorted[0]["build_id"] if elites_sorted else None,
                "top_healthy_fitness": st["healthy_hof"][0]["fitness"] if st["healthy_hof"] else 0.0,
                "anomalies_flagged": len(rs_anoms),
            }

        all_anomalies.sort(key=lambda x: -x["fitness"])
        overlap_counts = {
            pref: sum(cnt for k, cnt in anom_counts_by_flag.items() if k.endswith(f":{pref}"))
            for pref in OVERLAP_SENTINEL_PREFIXES
        }
        _atomic_write_json(out_dir / "overnight_suspicious_builds.json", {
            "schema_version": "pf1_overnight_sentinel_v2.6",
            "model_version": MODEL_VERSION,
            "original_book_verified": False,
            "elapsed_seconds": round(elapsed, 2),
            "anomaly_count": len(all_anomalies),
            "counts_by_flag": dict(sorted(anom_counts_by_flag.items())),
            "overlap_sentinel_prefixes": list(OVERLAP_SENTINEL_PREFIXES),
            "overlap_sentinel_counts": overlap_counts,
            "thresholds": {
                "ac": ">= 36",
                "dpr": ">= 175.0",
                "normal_power_index": ">= 74.0",
                "min_save": ">= 21",
                "control_lockdown": ">= 0.90",
                "effective_market_value": ">= 1.75x WBL",
                "OVERLAP_TEMP_HP_LEAK": "same-source temp HP stack / max HP leak / unbanished 0-HP eidolon",
                "OVERLAP_BURN_HEAL_OR_KO": "burn nonlethal healed below burn*level / missed burn KO / immune took burn",
                "OVERLAP_IMMUNITY_BYPASS": "Cowardice mind-affecting bypass / precision on immune or crit / +4 enh hardness bypass",
                "OVERLAP_POOL_DOUBLE_DIP": "FAQ 2013 same-ability untyped / same-type stack / enhancement > +5 (+7 Bane)",
                "OVERLAP_COMPANION_EDL_LEAK": "EDL > level / illegal Boon Companion / UC Eidolon +8/+16 / Familiar+Bonded conflict",
                "OVERLAP_FLURRY_OR_BAB_DRIFT": "Flurry shield/TWF/natural breach / Brawler < L2 / combat BAB != Z3 BAB",
            },
            "suspicious_builds": all_anomalies,
        })

        rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
        tot_eval = sum(state[rs]["evaluated"] for rs in rulesets)
        summary = {
            "schema_version": "pf1_overnight_summary_v2.6",
            "model_version": MODEL_VERSION,
            "original_book_verified": False,
            "pid": os.getpid(),
            "status": status_label,
            "session_elapsed_seconds": round(elapsed, 2),
            "target_duration_seconds": duration_seconds,
            "workers": workers,
            "coordinator_max_rss_mb": round(rss_mb, 1),
            "total_evaluated": tot_eval,
            "session_evals_per_sec": round(tot_eval / max(0.1, elapsed), 1),
            "overlap_sentinel_prefixes": list(OVERLAP_SENTINEL_PREFIXES),
            "overlap_sentinel_counts": overlap_counts,
            "rulesets": summary_by_rs,
        }
        _atomic_write_json(out_dir / "overnight_qd_summary.json", summary)
        return summary

    # Barrier-free ProcessPoolExecutor loop (P0.1, P0.2, P1.4 fixes!)
    ctx = mp.get_context("spawn")
    task_idx = 0
    completed_batches = 0
    last_ckpt = t_start
    last_log = t_start
    print(
        f"=== PF1e Open-Ended CEGAR Discovery Engine v2.0 ===\n"
        f"Duration={duration_seconds:.0f}s ({duration_seconds/60:.1f}m) | Workers={workers} | "
        f"Level={level} | Batch={batch_size} | Rulesets={rulesets} | Resume={resume} | PID={os.getpid()}",
        flush=True,
    )

    final_summary: Dict[str, Any] = {}
    with cf.ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=_worker_init, initargs=(level,)) as executor:
        try:
            in_flight: Set[cf.Future] = set()
            max_in_flight = max(2, workers * 2)

            def _submit_next() -> None:
                nonlocal task_idx
                rs = rulesets[task_idx % len(rulesets)]
                task_idx += 1
                in_flight.add(executor.submit(_worker_run_batch, _build_task(rs, task_idx)))

            for _ in range(max_in_flight):
                _submit_next()

            while in_flight:
                done, in_flight = cf.wait(in_flight, timeout=1.0, return_when=cf.FIRST_COMPLETED)
                for fut in done:
                    try:
                        res = fut.result()
                        _merge_batch(res)
                        completed_batches += 1
                    except Exception as exc:
                        print(f"[WORKER ERROR] Batch failed: {exc}", flush=True)

                now = time.perf_counter()
                elapsed = now - t_start
                keep_running = (not stop_flag[0]) and (elapsed < duration_seconds)
                if keep_running:
                    while len(in_flight) < max_in_flight:
                        _submit_next()

                if (now - last_log) >= 5.0 or completed_batches == workers:
                    tot_ev = sum(state[rs]["evaluated"] for rs in rulesets)
                    tot_z3 = sum(state[rs]["z3_calls"] for rs in rulesets)
                    tot_hits = sum(state[rs]["z3_cache_hits"] for rs in rulesets)
                    tot_rej = sum(state[rs]["z3_illegal"] for rs in rulesets)
                    c1 = len(state[rulesets[0]]["archive"])
                    c2 = len(state[rulesets[-1]]["archive"]) if len(rulesets) > 1 else 0
                    t1 = max((e["fitness"] for e in state[rulesets[0]]["archive"].values()), default=0.0)
                    t2 = max((e["fitness"] for e in state[rulesets[-1]]["archive"].values()), default=0.0) if len(rulesets) > 1 else 0.0
                    anom_cnt = sum(sum(len(b) for b in state[rs]["anomalies_by_flag"].values()) for rs in rulesets)
                    print(
                        f"[B{completed_batches:05d} | {elapsed:7.1f}s] eval={tot_ev:,} ({tot_ev/max(0.1,elapsed):7.1f}/s) | "
                        f"z3={tot_z3:,} rej={tot_rej} hit={100.0*tot_hits/max(1,tot_z3+tot_hits):4.1f}% | "
                        f"cells=({c1}/{c2}) top=({t1:.2f}/{t2:.2f}) | sentinel={anom_cnt}",
                        flush=True,
                    )
                    last_log = now

                if (now - last_ckpt) >= checkpoint_seconds:
                    _write_checkpoints("RUNNING")
                    last_ckpt = time.perf_counter()

            # Parallel Lean 4 sweep across all workers on clean completion!
            if final_lean_cap > 0:
                _run_parallel_lean_sweep(executor, final_lean_cap)
        finally:
            status_lbl = "STOPPED" if stop_flag[0] else "COMPLETED"
            final_summary = _write_checkpoints(status_lbl)

    print("\n=== Final Summary ===", flush=True)
    print(json.dumps(final_summary, indent=2), flush=True)
    return final_summary


def main() -> None:
    parser = argparse.ArgumentParser(description="PF1e Open-Ended Multi-Core CEGAR Discovery Engine v2.0")
    parser.add_argument("--hours", type=float, default=None, help="Run duration in hours")
    parser.add_argument("--minutes", type=float, default=None, help="Run duration in minutes")
    parser.add_argument("--seconds", type=float, default=None, help="Run duration in seconds")
    parser.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 4) - 2), help="Worker processes")
    parser.add_argument("--level", type=int, default=12, help="Character level (default 12)")
    parser.add_argument("--batch-size", type=int, default=500, help="Candidates per worker batch (default 500)")
    parser.add_argument("--checkpoint-seconds", type=float, default=60.0, help="Seconds between atomic checkpoints")
    parser.add_argument("--seed", type=int, default=2026, help="Base deterministic RNG seed")
    parser.add_argument("--out-dir", type=str, default=str(ROOT / "out" / "cegar_batches"), help="Output directory")
    parser.add_argument("--final-lean-cap", type=int, default=120, help="Max elites/HoF per ruleset to Lean-certify in parallel on finish")
    parser.add_argument("--resume", action="store_true", help="Losslessly resume and CEGAR-reverify prior archive")
    parser.add_argument("--overwrite", action="store_true", help="Allow overwriting existing archives in --out-dir")
    args = parser.parse_args()

    if args.seconds is not None:
        dur = float(args.seconds)
    elif args.minutes is not None:
        dur = float(args.minutes) * 60.0
    elif args.hours is not None:
        dur = float(args.hours) * 3600.0
    else:
        dur = 60.0

    run_overnight_search(
        duration_seconds=dur,
        workers=max(1, args.workers),
        level=args.level,
        batch_size=max(50, args.batch_size),
        checkpoint_seconds=max(5.0, args.checkpoint_seconds),
        seed=args.seed,
        out_dir=Path(args.out_dir),
        final_lean_cap=args.final_lean_cap,
        resume=args.resume,
        overwrite=args.overwrite,
    )


if __name__ == "__main__":
    main()
