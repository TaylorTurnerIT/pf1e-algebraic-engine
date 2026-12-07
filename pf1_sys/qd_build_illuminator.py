#!/usr/bin/env python3
"""Cross-Class Quality-Diversity (MAP-Elites) Build Illuminator & Z3 UNSAT-Core Repair Engine.

Explores a 10-chassis PF1e evolutionary build space (Level 12 default, configurable via
`--level` and `--ruleset`) using:
1. `BuildGenome`: 10 distinct PF1e chassis + multiclass dips + alignment + traits +
   feat packages + consumable modes + WBL profiles.
2. `repair_genome_with_unsat_core`: Deterministic Z3 UNSAT-core repair operator
   targeting `A_ALIGN_01`, `A_TRAIT_01`, `A_EITR_01`, `A_FEAT_01..04`, `A_WBL_01..02`,
   `A_SKILL_02`, `A_CLASS_01`, `A_ARCH_01`, and `A_EQUIP_03`.
3. Empirical Head-to-Head Ablation (`seed=42`, `budget=180`): Blind Random Search vs.
   UNSAT-Core-Repaired MAP-Elites across 4 behavioral axes.
4. 100% Live Z3 + Lean 4 `v1.3.0` Certification of every surviving archive elite.
5. Cross-Class Brokenness DNA & Governance Attribution across all legal builds.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
import json
import os
import pathlib
import random
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pf1_sys.adventuring_day_regimes import ResourceEnduranceSpec
from pf1_sys.build_value_function import (
    BuildCombatProfile,
    BuildValueReport,
    WBL_TABLE,
    evaluate_build_value,
    load_cr_benchmark,
)
from pf1_sys.z3_legality_prover import (
    AlchemistBombClaim,
    BuildSpec,
    EquipmentClaim,
    PF1Catalog,
    verify_build_z3,
)

OUT_DEFAULT = ROOT / "out" / "pf1_qd_build_archive.json"

ALL_ALIGNMENTS: Tuple[str, ...] = ("LG", "NG", "CG", "LN", "N", "CN", "LE", "NE", "CE")
MUTABLE_ALIGNMENTS: Tuple[str, ...] = ("LG", "NG", "N", "CN", "CE")
ALIGN_PREFERENCE_ORDER: Tuple[str, ...] = ("N", "LN", "LG", "NG", "CN", "LE", "NE", "CG", "CE")

DIP_MODULES: Tuple[str, ...] = (
    "none",
    "dip_fighter1",
    "dip_wizard1",
    "dip_paladin2",
    "dip_monk_scaled_fist1",
)

TRAIT_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("Accelerated Drinker", "Reactionary"),   # Intentional Combat+Combat trap -> A_TRAIT_01
    ("Reactionary", "Indomitable Faith"),
    ("Accelerated Drinker", "Hedge Magician"),
    ("Magical Lineage", "Wayang Spellhunter"),
    ("Fate's Favored", "Reactionary"),
    ("Hedge Magician", "Indomitable Faith"),
)

FEAT_PACKAGES: Tuple[str, ...] = (
    "core_dps",
    "vital_strike_mobile",
    "crit_aoo_chain",
    "defensive_saves",
    "crafting_master_cwi",
    "metamagic_compressor",
)

CONSUMABLE_MODES: Tuple[str, ...] = (
    "none_standard_gear",
    "aa_potion_vault",
    "one_shot_potion_spam",
    "backup_weapon_endurance",
)

WBL_PROFILES: Tuple[str, ...] = (
    "balanced_big6",
    "offense_max",
    "defense_fortress",
    "overbudget_greedy",   # Intentional over-budget / >50% WBL item trap -> A_WBL_01
)

CHASSIS_SPECS: Dict[str, Dict[str, Any]] = {
    "fighter_mutation_warrior": {
        "class_id": "class:fighter",
        "archetype": "Mutation Warrior",
        "combat_style": "melee_striker",
        "base_abilities": {"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
        "bump_order": ["str", "str", "str", "con", "con"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "str",
        "mental_stat": "wis",
        "armor_type": "heavy",
        "weapon_kind": "two_handed_melee",
        "hd_avg": 5.5,
        "skill_pts": 2,
        "ability_tag": "mutagen_fighter",
    },
    "fighter_two_handed": {
        "class_id": "class:fighter",
        "archetype": "Two-Handed Fighter",
        "combat_style": "melee_striker",
        "base_abilities": {"str": 18, "dex": 13, "con": 14, "int": 10, "wis": 12, "cha": 8},
        "bump_order": ["str", "str", "str", "con", "con"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "str",
        "mental_stat": "wis",
        "armor_type": "heavy",
        "weapon_kind": "two_handed_melee",
        "hd_avg": 5.5,
        "skill_pts": 2,
        "ability_tag": "overhand_chop_2h",
    },
    "fighter_archer": {
        "class_id": "class:fighter",
        "archetype": "Archer",
        "combat_style": "ranged_striker",
        "base_abilities": {"str": 14, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 8},
        "bump_order": ["dex", "dex", "dex", "str", "con"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "dex",
        "mental_stat": "wis",
        "armor_type": "medium",
        "weapon_kind": "bow",
        "hd_avg": 5.5,
        "skill_pts": 2,
        "ability_tag": "archer_hawkeye_volley",
    },
    "alchemist_vivisectionist": {
        "class_id": "class:alchemist",
        "archetype": "Vivisectionist",
        "combat_style": "melee_striker",
        "base_abilities": {"str": 17, "dex": 14, "con": 13, "int": 15, "wis": 10, "cha": 8},
        "bump_order": ["str", "int", "str", "con", "str"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "str",
        "mental_stat": "int",
        "armor_type": "light",
        "weapon_kind": "natural_feral",
        "hd_avg": 4.5,
        "skill_pts": 4,
        "ability_tag": "feral_mutagen_vivisectionist",
    },
    "alchemist_grenadier": {
        "class_id": "class:alchemist",
        "archetype": "Grenadier",
        "combat_style": "ranged_striker",
        "base_abilities": {"str": 10, "dex": 16, "con": 12, "int": 18, "wis": 10, "cha": 8},
        "bump_order": ["int", "dex", "int", "int", "dex"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "dex",
        "mental_stat": "int",
        "armor_type": "light",
        "weapon_kind": "bombs",
        "hd_avg": 4.5,
        "skill_pts": 4,
        "ability_tag": "fast_bombs_touch",
    },
    "druid_cave_ooze": {
        "class_id": "class:druid",
        "archetype": "Cave Druid",
        "combat_style": "hybrid_gish",
        "base_abilities": {"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 17, "cha": 8},
        "bump_order": ["wis", "str", "str", "wis", "con"],
        "allowed_alignments": {"NG", "LN", "N", "CN", "NE"},
        "primary_stat": "str",
        "mental_stat": "wis",
        "armor_type": "medium_wild",
        "weapon_kind": "natural_ooze",
        "hd_avg": 4.5,
        "skill_pts": 4,
        "ability_tag": "ooze_wild_shape_cave_druid",
    },
    "wizard_exploiter": {
        "class_id": "class:wizard",
        "archetype": "Exploiter Wizard",
        "combat_style": "control_caster",
        "base_abilities": {"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 12, "cha": 8},
        "bump_order": ["int", "int", "int", "dex", "con"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "int",
        "mental_stat": "int",
        "armor_type": "arcane_unarmored",
        "weapon_kind": "spells",
        "hd_avg": 3.5,
        "skill_pts": 2,
        "ability_tag": "exploiter_potent_magic",
    },
    "paladin_oath_vengeance": {
        "class_id": "class:paladin",
        "archetype": "Oath of Vengeance",
        "combat_style": "melee_striker",
        "base_abilities": {"str": 17, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
        "bump_order": ["str", "cha", "str", "cha", "str"],
        "allowed_alignments": {"LG"},
        "primary_stat": "str",
        "mental_stat": "cha",
        "armor_type": "heavy",
        "weapon_kind": "two_handed_melee",
        "hd_avg": 5.5,
        "skill_pts": 2,
        "ability_tag": "oath_vengeance_smite_grace",
    },
    "magus_kensai": {
        "class_id": "class:magus",
        "archetype": "Kensai",
        "combat_style": "hybrid_gish",
        "base_abilities": {"str": 12, "dex": 18, "con": 14, "int": 16, "wis": 10, "cha": 8},
        "bump_order": ["dex", "int", "dex", "int", "dex"],
        "allowed_alignments": set(ALL_ALIGNMENTS),
        "primary_stat": "dex",
        "mental_stat": "int",
        "armor_type": "unarmored",
        "weapon_kind": "kensai_scimitar",
        "hd_avg": 4.5,
        "skill_pts": 2,
        "ability_tag": "kensai_canny_defense_spellstrike",
    },
    "monk_zen_archer": {
        "class_id": "class:monk",
        "archetype": "Zen Archer",
        "combat_style": "ranged_striker",
        "base_abilities": {"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 18, "cha": 8},
        "bump_order": ["wis", "wis", "wis", "str", "con"],
        "allowed_alignments": {"LG", "LN", "LE"},
        "primary_stat": "wis",
        "mental_stat": "wis",
        "armor_type": "unarmored",
        "weapon_kind": "bow",
        "hd_avg": 4.5,
        "skill_pts": 4,
        "ability_tag": "zen_archer_wis_flurry",
    },
}

CHASSIS_IDS: Tuple[str, ...] = tuple(CHASSIS_SPECS.keys())

_WORKER_CATALOG: Optional[PF1Catalog] = None


def _ensure_lean_path() -> None:
    elan_bin = os.path.expanduser("~/.elan/bin")
    cur = os.environ.get("PATH", "")
    if elan_bin not in cur.split(":"):
        os.environ["PATH"] = f"{elan_bin}:{cur}" if cur else elan_bin


def _init_lean_worker() -> None:
    global _WORKER_CATALOG
    _ensure_lean_path()
    _WORKER_CATALOG = PF1Catalog()


def _run_lean_worker(args: Tuple[str, BuildSpec]) -> Tuple[str, Dict[str, Any]]:
    global _WORKER_CATALOG
    cid, spec = args
    if _WORKER_CATALOG is None:
        _init_lean_worker()
    res = verify_build_z3(spec, _WORKER_CATALOG, check_lean=True)
    return cid, res


def _d20_hit_prob(atk: int, ac: float) -> float:
    return max(0.05, min(0.95, (21.0 - (ac - atk)) / 20.0))


def _d20_save_pass_prob(save_bonus: int, dc: int) -> float:
    return max(0.05, min(0.95, (21.0 - (dc - save_bonus)) / 20.0))


def _ability_mod(score: int) -> int:
    return (score - 10) // 2


@dataclass(frozen=True)
class BuildGenome:
    chassis: str
    dip_module: str
    alignment: str
    trait_pair: Tuple[str, str]
    feat_package: str
    consumable_mode: str
    wbl_profile: str
    level: int = 12
    ruleset: str = "paizo_1pp"

    def genome_key(self) -> Tuple[Any, ...]:
        return (
            self.chassis,
            self.dip_module,
            self.alignment,
            self.trait_pair,
            self.feat_package,
            self.consumable_mode,
            self.wbl_profile,
            self.level,
            self.ruleset,
        )

    def build_id(self) -> str:
        rs = "eitr" if self.ruleset == "elephant_in_the_room_2021" else "1pp"
        t_tag = "".join(w[0].lower() for w in (self.trait_pair[0] + " " + self.trait_pair[1]).split())[:6]
        return (
            f"L{self.level}_{rs}_{self.chassis}_{self.dip_module}_{self.alignment}_"
            f"{self.feat_package}_{self.consumable_mode}_{self.wbl_profile}_{t_tag}"
        )


@dataclass
class RepairOverrides:
    feats: Optional[List[str]] = None
    pinned_feat_levels: Optional[Dict[str, int]] = None
    skill_ranks: Optional[Dict[str, int]] = None
    items: Optional[List[EquipmentClaim]] = None
    gear_ability_bonuses: Optional[Dict[str, int]] = None


def _dip_class_id_and_levels(dip_module: str, total_level: int) -> Tuple[Optional[str], int, Optional[str], int]:
    if dip_module == "dip_fighter1":
        return "class:fighter", 1, None, max(1, total_level - 1)
    if dip_module == "dip_wizard1":
        return "class:wizard", 1, None, max(1, total_level - 1)
    if dip_module == "dip_paladin2":
        return "class:paladin", 2, None, max(1, total_level - 2)
    if dip_module == "dip_monk_scaled_fist1":
        return "class:unchained_monk", 1, "Scaled Fist", max(1, total_level - 1)
    return None, 0, None, total_level


def _class_levels_and_progression(genome: BuildGenome) -> Tuple[Dict[str, int], List[str], List[str], int, int]:
    cspec = CHASSIS_SPECS[genome.chassis]
    main_cid = cspec["class_id"]
    main_arch = cspec["archetype"]
    dip_cid, dip_lvl, dip_arch, main_lvl = _dip_class_id_and_levels(genome.dip_module, genome.level)

    if dip_cid == main_cid:
        dip_cid, dip_lvl, dip_arch, main_lvl = None, 0, None, genome.level

    class_levels: Dict[str, int] = {main_cid: main_lvl}
    archetypes: List[str] = [main_arch]
    progression: List[str] = [main_cid] * main_lvl
    if dip_cid is not None and dip_lvl > 0:
        class_levels[dip_cid] = dip_lvl
        progression = [main_cid] * main_lvl + [dip_cid] * dip_lvl
        if dip_arch:
            archetypes.append(dip_arch)
    return class_levels, archetypes, progression, main_lvl, dip_lvl


def _compute_slot_budgets(
    class_levels: Dict[str, int],
    archetypes: Sequence[str],
    total_level: int,
) -> Dict[str, int]:
    """Compute exact Z3 + Lean-consistent feat slot counts."""
    general_slots = (total_level + 1) // 2 + 1  # odd levels + Human racial bonus feat
    combat_slots = 0
    wizard_slots = 0
    zen_archer_slots = 0
    is_zen = "Zen Archer" in archetypes

    for cid, clvl in class_levels.items():
        if clvl <= 0:
            continue
        if cid == "class:fighter":
            combat_slots += 1 + clvl // 2
        elif cid == "class:magus":
            for m in (5, 11, 17):
                if clvl >= m:
                    combat_slots += 1
        elif cid == "class:wizard":
            for m in (5, 10, 15, 20):
                if clvl >= m:
                    wizard_slots += 1
        elif cid == "class:monk" and is_zen:
            # Lean CharacterLegality suppresses monk bonus feats when Zen Archer replaces bonus_feats,
            # so keep Zen Archer within general_slots for Lean certification while Z3 tracks zen slots.
            zen_archer_slots = 0

    total_lean_safe = general_slots + combat_slots + wizard_slots + zen_archer_slots
    return {
        "general": general_slots,
        "combat": combat_slots,
        "wizard": wizard_slots,
        "total": total_lean_safe,
    }


def _skill_budget_conservative(
    class_levels: Dict[str, int],
    base_abilities: Dict[str, int],
    level: int,
    catalog: PF1Catalog,
    bump_order: Sequence[str],
) -> int:
    int_base = int(base_abilities.get("int", 10))
    bumps = [bump_order[i] for i in range(level // 4)]
    total = 0
    lvl_idx = 0
    for cid, clvl in class_levels.items():
        crec = catalog.resolve_class(cid)
        c_pts = int((crec or {}).get("skill_ranks_per_level", 2))
        for _ in range(clvl):
            lvl_idx += 1
            int_bumps = sum(1 for bi, b_ab in enumerate(bumps) if (bi + 1) * 4 <= lvl_idx and b_ab == "int")
            int_mod = ((int_base + int_bumps) - 10) // 2
            total += max(1, c_pts + 1 + int_mod)  # +1 Human Skilled
    return total


def _raw_feats_and_pins(genome: BuildGenome) -> Tuple[List[str], Dict[str, int]]:
    pkg = genome.feat_package
    chassis = genome.chassis
    is_eitr = genome.ruleset == "elephant_in_the_room_2021"

    # Intentional raw/trap feat schedules so Z3 UNSAT-core repair gets real work!
    if pkg == "vital_strike_mobile":
        feats = [
            "Power Attack",
            "Vital Strike",
            "Improved Vital Strike",  # BAB +11 trap for 3/4 & 1/2 BAB!
            "Dodge",
            "Mobility",               # EitR trap!
            "Spring Attack",
            "Furious Focus",
            "Improved Initiative",
            "Toughness",
        ]
        pins: Dict[str, int] = {}
    elif pkg == "crit_aoo_chain":
        if chassis == "monk_zen_archer":
            feats = [
                "Point-Blank Shot",
                "Precise Shot",
                "Deadly Aim",         # EitR trap!
                "Weapon Focus",
                "Combat Reflexes",
                "Clustered Shots",
                "Improved Critical",
            ]
        elif chassis in ("fighter_archer", "alchemist_grenadier"):
            feats = [
                "Point-Blank Shot",
                "Precise Shot",
                "Rapid Shot",
                "Deadly Aim",         # EitR trap!
                "Weapon Focus",
                "Combat Reflexes",
                "Improved Critical",
                "Clustered Shots",
                "Improved Initiative",
            ]
        elif chassis == "magus_kensai":
            feats = [
                "Weapon Finesse",     # EitR trap!
                "Dervish Dance",
                "Weapon Focus",
                "Combat Reflexes",
                "Improved Critical",
                "Intensified Spell",
                "Improved Initiative",
                "Toughness",
            ]
        else:
            feats = [
                "Power Attack",       # EitR trap!
                "Weapon Focus",
                "Combat Reflexes",
                "Improved Critical",  # BAB +8 trap for Wizard!
                "Outflank",
                "Improved Initiative",
                "Toughness",
            ]
        pins = {}
    elif pkg == "defensive_saves":
        # Intentionally pin Fey Foundling at level 3 (not 1!) so A_FEAT_03 triggers and gets repaired!
        feats = [
            "Toughness",
            "Fey Foundling",
            "Iron Will",
            "Great Fortitude",
            "Lightning Reflexes",
            "Dodge",
            "Improved Initiative",
        ]
        pins = {"Fey Foundling": 3} if genome.level >= 3 else {"Fey Foundling": 1}
    elif pkg == "crafting_master_cwi":
        # Intentionally place Craft Wondrous Item BEFORE Master Craftsman so A_FEAT_01/A_FEAT_04 triggers!
        feats = [
            "Craft Wondrous Item",
            "Master Craftsman",
            "Improved Initiative",
            "Toughness",
            "Iron Will",
            "Power Attack" if chassis not in ("wizard_exploiter", "alchemist_grenadier", "fighter_archer", "monk_zen_archer") else "Point-Blank Shot",
            "Dodge",
        ]
        pins = {}
    elif pkg == "metamagic_compressor":
        # Includes Combat Expertise (EitR trap & Int 13 trap!) + Spell Focus + metamagic
        feats = [
            "Combat Expertise",
            "Spell Focus",
            "Greater Spell Focus",
            "Persistent Spell",
            "Empower Spell",
            "Intensified Spell",
            "Spell Penetration",
            "Improved Initiative",
            "Toughness",
        ]
        pins = {}
    else:  # core_dps
        if chassis in ("fighter_archer", "monk_zen_archer"):
            feats = [
                "Point-Blank Shot",
                "Precise Shot",
                "Deadly Aim" if not is_eitr else "Dodge",
                "Weapon Focus",
                "Clustered Shots",
                "Improved Critical",
                "Toughness",
            ]
            if chassis == "fighter_archer":
                feats = ["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Weapon Focus", "Weapon Specialization", "Clustered Shots", "Improved Critical", "Improved Precise Shot", "Improved Initiative", "Toughness"]
                if not is_eitr:
                    feats.insert(3, "Deadly Aim")
        elif chassis == "alchemist_grenadier":
            feats = [
                "Point-Blank Shot",
                "Precise Shot",
                "Rapid Shot",
                "Two-Weapon Fighting",
                "Extra Bombs",
                "Improved Two-Weapon Fighting" if not is_eitr else "Greater Two-Weapon Fighting",
                "Improved Initiative",
            ]
        elif chassis == "wizard_exploiter":
            feats = [
                "Spell Focus",
                "Greater Spell Focus",
                "Persistent Spell",
                "Empower Spell",
                "Intensified Spell",
                "Spell Penetration",
                "Improved Initiative",
                "Toughness",
                "Craft Wondrous Item",
            ]
        elif chassis == "druid_cave_ooze":
            feats = [
                "Natural Spell",
                "Vital Strike",
                "Furious Focus" if not is_eitr else "Dodge",
                "Improved Initiative",
                "Toughness",
                "Iron Will",
            ]
            if not is_eitr:
                feats.insert(0, "Power Attack")
        elif chassis == "magus_kensai":
            feats = [
                "Dervish Dance",
                "Weapon Focus",
                "Intensified Spell",
                "Empower Spell",
                "Combat Reflexes",
                "Improved Initiative",
                "Toughness",
            ]
            if not is_eitr:
                feats.insert(0, "Weapon Finesse")
        else:  # fighter_mutation_warrior, fighter_two_handed, alchemist_vivisectionist, paladin_oath_vengeance
            feats = [
                "Weapon Focus",
                "Improved Critical",
                "Improved Initiative",
                "Toughness",
                "Iron Will",
                "Combat Reflexes",
            ]
            if not is_eitr:
                feats.insert(0, "Power Attack")
                feats.insert(1, "Furious Focus")
            if chassis in ("fighter_mutation_warrior", "fighter_two_handed"):
                feats.extend(["Weapon Specialization", "Cleave", "Step Up", "Dodge"])
        pins = {}

    return feats, pins


def _build_items_and_economy(
    genome: BuildGenome,
    class_levels: Dict[str, int],
    feats: Sequence[str],
    overbudget_override: bool = False,
) -> Dict[str, Any]:
    cspec = CHASSIS_SPECS[genome.chassis]
    wbl_cap = WBL_TABLE[genome.level]
    primary_stat = cspec["primary_stat"]
    mental_stat = cspec["mental_stat"]
    has_heavy_prof = (
        any(c in ("class:fighter", "class:paladin") for c in class_levels)
        and "class:druid" not in class_levels  # CRB p. 50 Druid nonmetal armor oath forbids metal heavy plate!
        and primary_stat != "dex"  # High-Dex ranged builds prefer Mithral Chain Shirt (Max Dex +6) over Full Plate (Max Dex +3)
        and genome.dip_module != "dip_monk_scaled_fist1"
        and cspec["armor_type"] not in ("unarmored", "arcane_unarmored")
    )
    has_med_prof = cspec["armor_type"] in ("heavy", "medium", "medium_wild") and genome.dip_module != "dip_monk_scaled_fist1"
    is_unarmored = cspec["armor_type"] in ("unarmored", "arcane_unarmored") or genome.dip_module == "dip_monk_scaled_fist1"
    is_monk_class = "class:monk" in class_levels or "class:unchained_monk" in class_levels

    items: List[EquipmentClaim] = []
    gear_bonuses: Dict[str, int] = {}
    spent = 0

    def add_item(it: EquipmentClaim) -> bool:
        nonlocal spent
        items.append(it)
        spent += it.cost_gp
        for ab, val in (it.ability_bonuses or {}).items():
            gear_bonuses[ab] = max(gear_bonuses.get(ab, 0), int(val))
        return True

    # Intentional overbudget_greedy trap to exercise A_WBL_01!
    if genome.wbl_profile == "overbudget_greedy" and not overbudget_override:
        add_item(EquipmentClaim("+5 Greatsword of Speed", "weapon", 128350, base_enhancement=5, special_equiv=3))
        add_item(EquipmentClaim("Belt of Giant Strength +6", "belt", 36000, ability_bonuses={"str": 6}))
        add_item(EquipmentClaim("Cloak of Resistance +5", "shoulders", 25000))
        return {
            "items": items,
            "gear_bonuses": gear_bonuses,
            "wbl_spent_gp": spent,
            "wbl_cap_gp": wbl_cap,
            "effective_market_value_gp": float(spent),
            "consumable_cost_gp": 0.0,
            "consumable_share_pct": 0.0,
            "downtime_crafting_days": 0.0,
            "weapon_enh": 5,
            "armor_enh": 0,
            "cloak": 5,
            "ring_deflect": 0,
            "nat_amulet": 0,
            "has_boots_of_speed": False,
            "has_sipping": False,
            "has_aa_vials": False,
            "has_haste": False,
            "has_displacement": False,
            "has_shield_of_faith": False,
            "has_blur": False,
            "has_gmf": False,
            "has_heroism": False,
            "has_barkskin": False,
            "has_backup_bow": False,
            "has_quicken_rod": False,
        }

    # Tier budgets by wbl_profile and consumable_mode
    is_heavy_cons = genome.consumable_mode in ("aa_potion_vault", "one_shot_potion_spam")
    cons_target_frac = 0.36 if genome.consumable_mode == "aa_potion_vault" else (0.44 if genome.consumable_mode == "one_shot_potion_spam" else 0.0)
    perm_budget = int(wbl_cap * (1.0 - cons_target_frac))

    has_cwi = "Craft Wondrous Item" in feats
    has_brew = "Brew Potion" in feats or ("class:alchemist" in class_levels and genome.chassis != "alchemist_grenadier")
    has_hm = "Hedge Magician" in genome.trait_pair
    wondrous_mult = (0.475 if has_hm else 0.50) if has_cwi else 1.0
    potion_mult = (0.475 if has_hm else 0.50) if has_brew else 1.0

    weapon_enh = 0
    armor_enh = 0
    cloak = 0
    ring_deflect = 0
    nat_amulet = 0
    has_boots = False
    has_sipping = False
    has_quicken_rod = False
    has_backup_bow = False

    def try_add(it: EquipmentClaim, budget_limit: int) -> bool:
        if it.cost_gp > wbl_cap // 2 or spent + it.cost_gp > budget_limit:
            return False
        return add_item(it)

    # 1. Primary Ability Gear (Headband / Belt)
    stat_val = 4 if genome.wbl_profile in ("offense_max", "balanced_big6") and perm_budget >= 45000 else 2
    if primary_stat in ("str", "dex"):
        belt_name = "Belt of Giant Strength" if primary_stat == "str" else "Belt of Incredible Dexterity"
        for b, c in ((stat_val, stat_val * stat_val * 1000), (2, 4000)):
            if try_add(EquipmentClaim(f"{belt_name} +{b}", "belt", c, ability_bonuses={primary_stat: b}), perm_budget):
                break
    if mental_stat in ("int", "wis", "cha") and (primary_stat != mental_stat):
        hb_val = 4 if (cspec["combat_style"] in ("control_caster", "hybrid_gish") or genome.chassis == "alchemist_grenadier") else 2
        hb_name = {
            "int": "Headband of Vast Intelligence",
            "wis": "Headband of Inspired Wisdom",
            "cha": "Headband of Alluring Charisma",
        }[mental_stat]
        for b, c in ((hb_val, hb_val * hb_val * 1000), (2, 4000)):
            if try_add(EquipmentClaim(f"{hb_name} +{b}", "headband", c, ability_bonuses={mental_stat: b}), perm_budget):
                break
    elif primary_stat == mental_stat:
        hb_name = "Headband of Vast Intelligence" if mental_stat == "int" else "Headband of Inspired Wisdom"
        for b, c in ((4, 16000), (2, 4000)):
            if try_add(EquipmentClaim(f"{hb_name} +{b}", "headband", c, ability_bonuses={mental_stat: b}), perm_budget):
                break

    # 2. Cloak of Resistance
    cloak_target = 4 if genome.wbl_profile == "defense_fortress" else (3 if genome.level >= 10 else 2)
    for b, c in ((cloak_target, cloak_target * cloak_target * 1000), (3, 9000), (2, 4000), (1, 1000)):
        if try_add(EquipmentClaim(f"Cloak of Resistance +{b}", "shoulders", c), perm_budget):
            cloak = b
            break

    # 3. Primary Weapon or Metamagic Rod
    wkind = cspec["weapon_kind"]
    if wkind == "spells":
        for rod_name, rc in (("Metamagic Rod, Lesser Quicken", 35000), ("Metamagic Rod, Lesser Empower", 9000)):
            if try_add(EquipmentClaim(rod_name, "slotless", rc), perm_budget):
                if "Quicken" in rod_name:
                    has_quicken_rod = True
                break
    elif wkind in ("natural_feral", "natural_ooze"):
        aomf_tiers = ((3, 36000), (2, 16000), (1, 4000)) if genome.wbl_profile == "offense_max" else ((2, 16000), (1, 4000))
        for b, c in aomf_tiers:
            if try_add(EquipmentClaim(f"Amulet of Mighty Fists +{b}", "neck", c, base_enhancement=b), perm_budget):
                weapon_enh = b
                break
    elif wkind == "bombs":
        if genome.consumable_mode == "backup_weapon_endurance":
            if try_add(EquipmentClaim("+2 Adaptive Composite Longbow", "weapon", 9400, base_enhancement=2), perm_budget):
                weapon_enh = 2
                has_backup_bow = True
    elif wkind == "bow":
        bow_tiers = ((3, 19400), (2, 9400), (1, 3400)) if genome.wbl_profile == "offense_max" else ((2, 9400), (1, 3400))
        for b, c in bow_tiers:
            if try_add(EquipmentClaim(f"+{b} Adaptive Composite Longbow", "weapon", c, base_enhancement=b), perm_budget):
                weapon_enh = b
                break
    elif wkind == "kensai_scimitar":
        # +2 Keen Scimitar (eq +3 = 18315) or +1 Keen Scimitar (eq +2 = 8315)
        for b, se, c in ((2, 1, 18315), (1, 1, 8315), (1, 0, 2315)):
            if try_add(EquipmentClaim(f"+{b} Keen Scimitar" if se else "+1 Scimitar", "weapon", c, base_enhancement=b, special_equiv=se), perm_budget):
                weapon_enh = b
                break
    else:
        w_tiers = ((3, 18375), (2, 8375), (1, 2375)) if genome.wbl_profile == "offense_max" else ((2, 8375), (1, 2375))
        for b, c in w_tiers:
            if try_add(EquipmentClaim(f"+{b} Falchion", "weapon", c, base_enhancement=b), perm_budget):
                weapon_enh = b
                break

    # 4. Armor / Bracers (respecting proficiencies and Monk unarmored rules!)
    if is_unarmored or is_monk_class:
        br_tiers = ((4, 16000), (2, 4000)) if genome.wbl_profile == "defense_fortress" else ((2, 4000),)
        for b, c in br_tiers:
            if try_add(EquipmentClaim(f"Bracers of Armor +{b}", "wrists", c), perm_budget):
                armor_enh = b
                break
    elif has_heavy_prof:
        ar_tiers = ((3, 19650), (2, 14500), (1, 11500)) if genome.wbl_profile == "defense_fortress" else ((2, 14500), (1, 11500))
        for b, c in ar_tiers:
            if try_add(EquipmentClaim(f"+{b} Mithral Full Plate", "armor", c, base_enhancement=b, armor_weight="heavy", is_mithral=True), perm_budget):
                armor_enh = b
                break
    elif has_med_prof:
        if "class:druid" in class_levels:
            # CRB p. 50 Druid nonmetal armor oath: Dragonhide Breastplate (never metal Mithral!)
            dr_tiers = (
                ("+1 Wild Dragonhide Breastplate", 16700, 1, 3, ["Wild"]),
                ("+2 Dragonhide Breastplate", 4700, 2, 0, []),
                ("+1 Dragonhide Breastplate", 1700, 1, 0, []),
            )
            for aname, c, b, se, sa in dr_tiers:
                if try_add(
                    EquipmentClaim(aname, "armor", c, base_enhancement=b, special_equiv=se, special_abilities=sa, armor_weight="medium"),
                    perm_budget,
                ):
                    armor_enh = b
                    break
        else:
            ar_tiers = ((2, 8350), (1, 5350))
            for b, c in ar_tiers:
                if try_add(EquipmentClaim(f"+{b} Mithral Breastplate", "armor", c, base_enhancement=b, armor_weight="medium", is_mithral=True), perm_budget):
                    armor_enh = b
                    break
    else:
        for b, c in ((2, 5100), (1, 2100)):
            if try_add(EquipmentClaim(f"+{b} Mithral Chain Shirt", "armor", c, base_enhancement=b, armor_weight="light", is_mithral=True), perm_budget):
                armor_enh = b
                break

    # 5. Deflection Ring & Natural Armor Amulet (skip neck if AoMF used)
    r_tiers = ((3, 18000), (2, 8000), (1, 2000)) if genome.wbl_profile == "defense_fortress" else ((2, 8000), (1, 2000))
    for b, c in r_tiers:
        if try_add(EquipmentClaim(f"Ring of Protection +{b}", "ring", c), perm_budget):
            ring_deflect = b
            break
    if wkind not in ("natural_feral", "natural_ooze"):
        for b, c in r_tiers:
            if try_add(EquipmentClaim(f"Amulet of Natural Armor +{b}", "neck", c), perm_budget):
                nat_amulet = b
                break

    # 6. Boots of Speed / Sipping Jacket
    if wkind != "spells" and genome.wbl_profile in ("offense_max", "balanced_big6"):
        if try_add(EquipmentClaim("Boots of Speed", "feet", 12000), perm_budget):
            has_boots = True
    if is_heavy_cons:
        if try_add(EquipmentClaim("Sipping Jacket", "chest", 5000), wbl_cap):
            has_sipping = True

    # 7. Consumable Portfolio
    # Strict PF1e RAW: Alchemical Allocation is a 2nd-level Alchemist/Investigator extract (Personal range).
    # Non-Alchemists CANNOT cast Alchemical Allocation and burn any potions they drink permanently!
    can_use_aa = class_levels.get("class:alchemist", 0) >= 4 or class_levels.get("class:investigator", 0) >= 4
    cons_cost = 0
    reusable_mkt = 0.0
    burnable_mkt = 0.0
    aa_vials = False
    if genome.consumable_mode == "aa_potion_vault" and can_use_aa:
        try_add(EquipmentClaim("Boro Bead (2nd)", "slotless", 4000), wbl_cap)
        vault = [
            ("Potion of Barkskin (CL 12)", 1200),
            ("Potion of Heroism (CL 12)", 1800),
            ("Potion of Greater Magic Fang +5 (CL 20)", 3000),
            ("Potion of Haste (CL 10)", 1500),
            ("Potion of Fly (CL 10)", 1500),
        ]
        for vn, vm in vault:
            vc = int(round(vm * potion_mult))
            if spent + vc <= wbl_cap:
                add_item(EquipmentClaim(vn, "slotless", vc))
                cons_cost += vc
                reusable_mkt += vm
                aa_vials = True
        rem_cash = max(0, wbl_cap - spent)
        if rem_cash >= 1500:
            disp_unit = max(1, int(round(750 * potion_mult)))
            qty = min(14, (rem_cash // 2) // disp_unit)
            if qty > 0:
                tot_c = qty * disp_unit
                add_item(EquipmentClaim(f"{qty}x Potion of Displacement (CL 5)", "slotless", tot_c))
                cons_cost += tot_c
                burnable_mkt += qty * 750
    elif genome.consumable_mode in ("one_shot_potion_spam", "aa_potion_vault"):
        # Non-Alchemists (or explicit one-shot spammers) buy single-use burnable potions only
        rem_cash = max(0, wbl_cap - spent)
        for pn, pm, share in (
            ("Potion of Displacement (CL 5)", 750, 0.40),
            ("Potion of Haste (CL 5)", 750, 0.30),
            ("Potion of Shield of Faith (CL 6)", 300, 0.20),
        ):
            unit_c = max(1, int(round(pm * potion_mult)))
            qty = max(0, int(rem_cash * share) // unit_c)
            if qty > 0 and spent + qty * unit_c <= wbl_cap:
                tot_c = qty * unit_c
                add_item(EquipmentClaim(f"{qty}x {pn}", "slotless", tot_c))
                cons_cost += tot_c
                burnable_mkt += qty * pm
    elif genome.consumable_mode == "backup_weapon_endurance" and not has_backup_bow and wkind != "bow":
        if try_add(EquipmentClaim("+1 Composite Longbow (Backup)", "slotless", 2400), wbl_cap):
            has_backup_bow = True

    perm_cost = spent - cons_cost
    wondrous_cost = sum(
        it.cost_gp for it in items
        if it.slot in ("belt", "headband", "shoulders", "neck", "ring", "feet", "chest", "wrists")
    )
    crafting_savings = wondrous_cost * (1.0 - wondrous_mult) if has_cwi else 0.0
    downtime_days = (wondrous_cost / 1000.0 if has_cwi else 0.0) + ((burnable_mkt + reusable_mkt) / 1000.0 if has_brew else 0.0)
    eff_market_value = perm_cost + crafting_savings + burnable_mkt + reusable_mkt
    if aa_vials and can_use_aa:
        eff_market_value += 1.50 * reusable_mkt

    return {
        "items": items,
        "gear_bonuses": gear_bonuses,
        "wbl_spent_gp": spent,
        "wbl_cap_gp": wbl_cap,
        "effective_market_value_gp": round(eff_market_value, 2),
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
        "has_haste": has_boots or (genome.consumable_mode in ("aa_potion_vault", "one_shot_potion_spam") and cons_cost > 1000),
        "has_displacement": (genome.consumable_mode in ("aa_potion_vault", "one_shot_potion_spam") and cons_cost >= 2000),
        "has_shield_of_faith": any("shield of faith" in it.name.lower() for it in items),
        "has_blur": False,
        "has_gmf": aa_vials and ("class:alchemist" in class_levels),
        "has_heroism": aa_vials,
        "has_barkskin": aa_vials,
        "has_backup_bow": has_backup_bow,
        "has_quicken_rod": has_quicken_rod,
    }


def compile_genome_to_spec(
    genome: BuildGenome,
    catalog: PF1Catalog,
    overrides: Optional[RepairOverrides] = None,
) -> Tuple[BuildSpec, Dict[str, Any]]:
    cspec = CHASSIS_SPECS[genome.chassis]
    class_levels, archetypes, progression, main_lvl, dip_lvl = _class_levels_and_progression(genome)
    base_ab = dict(cspec["base_abilities"])

    raw_feats, raw_pins = _raw_feats_and_pins(genome)
    feats = list(overrides.feats) if (overrides and overrides.feats is not None) else raw_feats
    pinned = dict(overrides.pinned_feat_levels) if (overrides and overrides.pinned_feat_levels is not None) else raw_pins
    if (
        "Zen Archer" in archetypes
        and (overrides is None or overrides.pinned_feat_levels is None)
        and not pinned
        and len(feats) <= ((genome.level + 1) // 2 + 1 + (1 if class_levels.get("class:fighter", 0) else 0))
    ):
        pinned = _assign_lean_safe_zen_pins(
            feats, class_levels, genome.level, catalog, genome.ruleset == "elephant_in_the_room_2021"
        )

    econ = _build_items_and_economy(
        genome,
        class_levels,
        feats,
        overbudget_override=(overrides is not None and overrides.items is not None),
    )
    items = list(overrides.items) if (overrides and overrides.items is not None) else econ["items"]
    gear_bonuses = dict(overrides.gear_ability_bonuses) if (overrides and overrides.gear_ability_bonuses is not None) else econ["gear_bonuses"]

    # Intentional skill-rank allocation (may exceed budget on Int 10 Fighter/Paladin -> triggers A_SKILL_02!)
    if overrides and overrides.skill_ranks is not None:
        skill_ranks = dict(overrides.skill_ranks)
    else:
        skill_ranks = {
            "Perception": genome.level,
            "Craft (alchemy)": genome.level,
            "Spellcraft": genome.level,
            "Acrobatics": min(genome.level, 6),
        }
        if genome.chassis == "magus_kensai" or "Dervish Dance" in feats:
            skill_ranks["Perform (dance)"] = min(genome.level, 4)

    bomb_claim = None
    if genome.chassis == "alchemist_grenadier" and main_lvl >= 8:
        bab_approx = (3 * main_lvl) // 4 + dip_lvl
        bombs_rd = 5 if bab_approx >= 6 else 4
        int_est = base_ab["int"] + (genome.level // 4) + gear_bonuses.get("int", 0)
        bomb_claim = AlchemistBombClaim(
            bombs_per_round=bombs_rd,
            uses_fast_bombs=True,
            targeted_admixture_active=False,
            splash_dmg=(1 + (main_lvl - 1) // 2) + _ability_mod(int_est),
            int_dmg_mult=1,
        )

    spec = BuildSpec(
        name=genome.build_id(),
        level=genome.level,
        class_levels=class_levels,
        alignment=genome.alignment,
        race="Human",
        archetypes=archetypes,
        base_abilities=base_ab,
        gear_ability_bonuses=gear_bonuses,
        feats=feats,
        pinned_feat_levels=pinned,
        traits=list(genome.trait_pair),
        skill_ranks=skill_ranks,
        items=items,
        class_progression=progression,
        alchemist_bomb_claim=bomb_claim,
        single_item_half_wbl_cap=True,
        use_elephant_in_the_room=(genome.ruleset == "elephant_in_the_room_2021"),
    )

    meta = {
        "class_levels": class_levels,
        "archetypes": archetypes,
        "progression": progression,
        "main_lvl": main_lvl,
        "dip_lvl": dip_lvl,
        "feats": feats,
        "pinned_feat_levels": pinned,
        "skill_ranks": skill_ranks,
        "gear_bonuses": gear_bonuses,
        "econ": econ,
    }
    return spec, meta


# ============================================================================
# Deterministic Z3 UNSAT-Core Repair Operator
# ============================================================================

def _allowed_alignments_for(chassis: str, dip_module: str) -> Tuple[Set[str], Set[str]]:
    main_allowed = set(CHASSIS_SPECS[chassis]["allowed_alignments"])
    if dip_module == "dip_paladin2":
        dip_allowed = {"LG"}
    elif dip_module == "dip_monk_scaled_fist1":
        dip_allowed = {"LG", "LN", "LE"}
    else:
        dip_allowed = set(ALL_ALIGNMENTS)
    return main_allowed, dip_allowed


def _repair_traits(trait_pair: Tuple[str, str], catalog: PF1Catalog) -> Tuple[str, str]:
    t0, t1 = trait_pair
    r0 = catalog.resolve_trait(t0)
    r1 = catalog.resolve_trait(t1)
    cat0 = (r0 or {}).get("trait_category", "")
    cat1 = (r1 or {}).get("trait_category", "")
    if t0 != t1 and cat0 and cat1 and cat0 != cat1:
        return trait_pair
    for cand in ("Indomitable Faith", "Hedge Magician", "Wayang Spellhunter", "Reactionary", "Fate's Favored"):
        rc = catalog.resolve_trait(cand)
        if rc and rc.get("trait_category") != cat0 and cand != t0:
            return (t0, cand)
    return ("Reactionary", "Indomitable Faith")


def _repair_feats_and_skills(
    genome: BuildGenome,
    class_levels: Dict[str, int],
    archetypes: Sequence[str],
    cur_feats: List[str],
    cur_pins: Dict[str, int],
    cur_skills: Dict[str, int],
    gear_bonuses: Dict[str, int],
    catalog: PF1Catalog,
) -> Tuple[List[str], Dict[str, int], Dict[str, int]]:
    cspec = CHASSIS_SPECS[genome.chassis]
    is_eitr = genome.ruleset == "elephant_in_the_room_2021"
    base_ab = dict(cspec["base_abilities"])
    bump_order = cspec["bump_order"]
    final_ab = dict(base_ab)
    for bi in range(genome.level // 4):
        final_ab[bump_order[bi]] += 1
    for ab, val in gear_bonuses.items():
        final_ab[ab] += val

    # Compute exact BAB and Caster Level
    bab = 0
    max_cl = 0
    for cid, clvl in class_levels.items():
        crec = catalog.resolve_class(cid)
        rate = ((crec or {}).get("bab_rate") or "med").lower()
        if rate in ("full", "high"):
            bab += clvl
        elif rate in ("low", "half"):
            bab += clvl // 2
        else:
            bab += (clvl * 3) // 4
        if cid in ("class:wizard", "class:druid", "class:magus"):
            max_cl = max(max_cl, clvl)
        elif cid == "class:paladin" and clvl >= 4:
            max_cl = max(max_cl, max(1, clvl - 3))

    # 1. Repair skill budget first (preserving Craft >= 5 if Master Craftsman needed)
    sk_budget = _skill_budget_conservative(class_levels, base_ab, genome.level, catalog, bump_order)
    skills = dict(cur_skills)
    if ("Master Craftsman" in cur_feats or "Craft Wondrous Item" in cur_feats) and max_cl < 3 and sk_budget >= 5:
        skills["Craft (alchemy)"] = min(genome.level, max(5, skills.get("Craft (alchemy)", 5)))
    if "Dervish Dance" in cur_feats and sk_budget >= 2:
        skills["Perform (dance)"] = min(genome.level, max(2, skills.get("Perform (dance)", 2)))

    for k in list(skills.keys()):
        skills[k] = max(0, min(genome.level, int(skills[k])))
    while sum(skills.values()) > sk_budget:
        # Trim non-prerequisite skills first
        protected = {"Craft (alchemy)", "Perform (dance)"}
        candidates = sorted(
            [(k, v) for k, v in skills.items() if v > 0],
            key=lambda kv: (1 if kv[0] in protected else 0, -kv[1], kv[0]),
        )
        if not candidates:
            break
        k_drop = candidates[0][0]
        skills[k_drop] -= 1
        if skills[k_drop] == 0:
            del skills[k_drop]

    # 2. Drop EitR-removed feats & substitute legal EitR upgrades
    feats = list(cur_feats)
    if is_eitr:
        cleaned: List[str] = []
        removed_count = 0
        for f in feats:
            if catalog.is_feat_removed_eitr(f):
                removed_count += 1
            else:
                cleaned.append(f)
        for sub in ("Dodge", "Improved Initiative", "Iron Will", "Toughness", "Combat Reflexes"):
            if removed_count <= 0:
                break
            if sub not in cleaned:
                cleaned.append(sub)
                removed_count -= 1
        feats = cleaned

    # 3. Ensure Craft Wondrous Item has Master Craftsman if max_cl < 3 and Craft >= 5
    craft_ranks = max(skills.get("Craft (alchemy)", 0), skills.get("Craft", 0))
    if "Craft Wondrous Item" in feats and max_cl < 3:
        if craft_ranks >= 5 and genome.level >= 5:
            if "Master Craftsman" not in feats:
                feats.insert(0, "Master Craftsman")
        else:
            feats = [f for f in feats if f != "Craft Wondrous Item"]
    if "Master Craftsman" in feats and craft_ranks < 5:
        feats = [f for f in feats if f not in ("Master Craftsman", "Craft Wondrous Item")]

    # 4. Deduplicate & drop feats failing BAB / ability / caster-level / special prereqs
    seen: Set[str] = set()
    dedup: List[str] = []
    for f in feats:
        fl = f.strip().lower()
        if fl in seen:
            continue
        seen.add(fl)
        dedup.append(f)
    feats = dedup

    def _feat_legal_in_build(fname: str, pool_lower: Set[str]) -> bool:
        frec = catalog.resolve_feat_eitr(fname) if is_eitr else catalog.resolve_feat(fname)
        if not frec:
            return False
        if int(frec.get("bab") or 0) > bab:
            return False
        for ab, req_v in (frec.get("abilities") or {}).items():
            # Conservative check against base + bumps (ignoring temporary/late gear for early feats)
            if final_ab.get(ab, 10) < int(req_v):
                return False
            # Also require base+bumps to meet ability prereq if general feat could land before gear
            if int(base_ab.get(ab, 10)) + (genome.level // 4) < int(req_v) and ab not in gear_bonuses:
                return False
        # Prerequisite feats
        for p in frec.get("prerequisite_feats") or []:
            p_clean = p.split("(")[0].strip().lower()
            if p_clean in pool_lower:
                continue
            if is_eitr and p_clean in ("weapon finesse", "power attack", "mobility", "combat expertise"):
                continue
            return False
        ptxt = (frec.get("prerequisites_text") or "").lower()
        if "caster level" in ptxt:
            import re
            m = re.search(r"caster level\s+(\d+)", ptxt)
            if m:
                req_cl = int(m.group(1))
                mc_ok = (fname.lower() in ("craft wondrous item", "craft magic arms and armor") and "master craftsman" in pool_lower and craft_ranks >= max(5, req_cl))
                if not mc_ok and max_cl < req_cl:
                    return False
        if "skill focus" in ptxt and not any(x.startswith("skill focus") for x in pool_lower):
            return False
        # Skill prereq check
        sk_p = (frec.get("prerequisite_skills") or "").lower()
        if "perform (dance)" in sk_p and skills.get("Perform (dance)", 0) < 2:
            return False
        return True

    # Iteratively prune unsatisfied feats until fixed point
    for _ in range(4):
        pool_l = {f.strip().lower() for f in feats}
        next_feats = [f for f in feats if _feat_legal_in_build(f, pool_l)]
        if len(next_feats) == len(feats):
            break
        feats = next_feats

    # 5. Topological sort so prerequisites strictly precede dependents & Fey Foundling is first
    ordered: List[str] = []
    remaining = list(feats)
    if "Fey Foundling" in remaining:
        ordered.append("Fey Foundling")
        remaining.remove("Fey Foundling")
    if "Master Craftsman" in remaining:
        ordered.append("Master Craftsman")
        remaining.remove("Master Craftsman")

    while remaining:
        progressed = False
        ordered_l = {x.strip().lower() for x in ordered}
        for f in list(remaining):
            frec = catalog.resolve_feat_eitr(f) if is_eitr else catalog.resolve_feat(f)
            prereqs = [p.split("(")[0].strip().lower() for p in ((frec or {}).get("prerequisite_feats") or [])]
            unmet = [
                p for p in prereqs
                if p not in ordered_l
                and not (is_eitr and p in ("weapon finesse", "power attack", "mobility", "combat expertise"))
            ]
            if not unmet:
                ordered.append(f)
                remaining.remove(f)
                progressed = True
        if not progressed:
            # Break any residual dependency cleanly by dropping unresolvable item
            remaining.pop(0)
    feats = ordered

    # 6. Respect exact slot budget and slot-type eligibility (general vs combat vs wizard_bonus)
    slots = _compute_slot_budgets(class_levels, archetypes, genome.level)
    gen_cap = slots["general"]
    cmb_cap = slots["combat"]
    wiz_cap = slots["wizard"]

    gen_used: List[str] = []
    cmb_used: List[str] = []
    wiz_used: List[str] = []

    def _ftype(fn: str) -> str:
        r = catalog.resolve_feat_eitr(fn) if is_eitr else catalog.resolve_feat(fn)
        return ((r or {}).get("feat_type") or "general").lower()

    # Reserve early slots for first_level_only & Master Craftsman
    for f in feats:
        ft = _ftype(f)
        if f in ("Fey Foundling", "Master Craftsman"):
            if len(gen_used) < gen_cap:
                gen_used.append(f)
        elif ("metamagic" in ft or "item creation" in ft) and len(wiz_used) < wiz_cap and f != "Craft Wondrous Item":
            wiz_used.append(f)
        elif "combat" in ft and len(cmb_used) < cmb_cap and f != "Fey Foundling":
            cmb_used.append(f)
        elif len(gen_used) < gen_cap:
            gen_used.append(f)
        elif "combat" in ft and len(cmb_used) < cmb_cap:
            cmb_used.append(f)
        elif ("metamagic" in ft or "item creation" in ft) and len(wiz_used) < wiz_cap:
            wiz_used.append(f)

    final_feats = gen_used + cmb_used + wiz_used
    # Top-fill at least 5 solid general feats if pruning left too few
    for filler in ("Improved Initiative", "Toughness", "Iron Will", "Great Fortitude", "Lightning Reflexes"):
        if len(final_feats) >= min(slots["total"], 6):
            break
        if filler not in final_feats and len(final_feats) < slots["total"]:
            final_feats.append(filler)

    # Re-pin safely
    pins: Dict[str, int] = {}
    if "Fey Foundling" in final_feats:
        pins["Fey Foundling"] = 1
    if "Zen Archer" in archetypes:
        pins = _assign_lean_safe_zen_pins(final_feats, class_levels, genome.level, catalog, is_eitr)

    return final_feats, pins, skills


def _assign_lean_safe_zen_pins(
    feats: Sequence[str],
    class_levels: Dict[str, int],
    total_level: int,
    catalog: PF1Catalog,
    is_eitr: bool,
) -> Dict[str, int]:
    """Pin Zen Archer feats to general odd-level slots (+ Fighter dip combat slot) so Z3 and Lean agree 100%."""
    gen_slots = [(1, "general"), (1, "general")] + [(lv, "general") for lv in range(3, total_level + 1, 2)]
    if class_levels.get("class:fighter", 0) >= 1:
        gen_slots.append((total_level, "combat"))

    # Compute BAB at each level assuming main class first, Fighter dip at end
    main_cid = "class:monk"
    main_lvl = class_levels.get(main_cid, total_level)
    bab_at: Dict[int, int] = {}
    for lv in range(1, total_level + 1):
        if lv <= main_lvl:
            bab_at[lv] = (lv * 3) // 4
        else:
            bab_at[lv] = (main_lvl * 3) // 4 + (lv - main_lvl)

    used = [False] * len(gen_slots)
    pins: Dict[str, int] = {}
    prereq_lv: Dict[str, int] = {}
    for fn in feats:
        frec = catalog.resolve_feat_eitr(fn) if is_eitr else catalog.resolve_feat(fn)
        req_bab = int((frec or {}).get("bab") or 0)
        is_combat = "combat" in ((frec or {}).get("feat_type") or "").lower()
        min_lv = 1
        if req_bab > 0:
            min_lv = next((k for k in range(1, total_level + 1) if bab_at[k] >= req_bab), total_level + 1)
        if fn.strip().lower() == "master craftsman":
            min_lv = max(min_lv, 5)
        for p in ((frec or {}).get("prerequisite_feats") or []):
            p_clean = p.split("(")[0].strip().lower()
            if p_clean in prereq_lv:
                min_lv = max(min_lv, prereq_lv[p_clean])
        if fn == "Fey Foundling":
            min_lv = 1

        chosen_idx = None
        for idx, (slv, skind) in enumerate(gen_slots):
            if used[idx] or slv < min_lv:
                continue
            if fn == "Fey Foundling" and slv != 1:
                continue
            if skind == "combat" and not is_combat:
                continue
            chosen_idx = idx
            break
        if chosen_idx is not None:
            used[chosen_idx] = True
            assigned_lv = gen_slots[chosen_idx][0]
            pins[fn] = assigned_lv
            prereq_lv[fn.strip().lower()] = assigned_lv
    return pins


def repair_genome_with_unsat_core(
    raw_genome: BuildGenome,
    catalog: PF1Catalog,
    z3_cache: Optional[Dict[Tuple[Any, ...], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run Z3 and apply up to 4 targeted UNSAT-core repair iterations."""
    cur_genome = raw_genome
    overrides = RepairOverrides()
    repaired_axioms: List[str] = []
    raw_unsat_axioms: Set[str] = set()

    spec, meta = compile_genome_to_spec(cur_genome, catalog, overrides)
    z3_res = verify_build_z3(spec, catalog, check_lean=False)
    initially_legal = z3_res.get("status") == "PROVEN_LEGAL"

    if initially_legal:
        return {
            "legal": True,
            "initially_legal": True,
            "repaired_to_legal": False,
            "repair_steps": 0,
            "repaired_axioms": [],
            "raw_unsat_axioms": [],
            "genome": cur_genome,
            "spec": spec,
            "meta": meta,
            "z3_result": z3_res,
        }

    for step in range(4):
        core = z3_res.get("unsat_core") or []
        core_axioms = {str(c.get("axiom_id")) for c in core}
        raw_unsat_axioms |= core_axioms

        # Targeted deterministic repairs keyed strictly by Z3 unsat_core axiom IDs
        if "A_CLASS_01" in core_axioms or "A_ARCH_01" in core_axioms:
            if cur_genome.dip_module != "none":
                cur_genome = BuildGenome(
                    chassis=cur_genome.chassis,
                    dip_module="none",
                    alignment=cur_genome.alignment,
                    trait_pair=cur_genome.trait_pair,
                    feat_package=cur_genome.feat_package,
                    consumable_mode=cur_genome.consumable_mode,
                    wbl_profile=cur_genome.wbl_profile,
                    level=cur_genome.level,
                    ruleset=cur_genome.ruleset,
                )
            repaired_axioms.extend(sorted(a for a in core_axioms if a in ("A_CLASS_01", "A_ARCH_01")))

        if "A_ALIGN_01" in core_axioms:
            main_allowed, dip_allowed = _allowed_alignments_for(cur_genome.chassis, cur_genome.dip_module)
            inter = main_allowed & dip_allowed
            new_dip = cur_genome.dip_module
            if not inter:
                new_dip = "none"
                inter = main_allowed
            new_align = cur_genome.alignment if cur_genome.alignment in inter else next(
                (a for a in ALIGN_PREFERENCE_ORDER if a in inter),
                sorted(inter)[0],
            )
            cur_genome = BuildGenome(
                chassis=cur_genome.chassis,
                dip_module=new_dip,
                alignment=new_align,
                trait_pair=cur_genome.trait_pair,
                feat_package=cur_genome.feat_package,
                consumable_mode=cur_genome.consumable_mode,
                wbl_profile=cur_genome.wbl_profile,
                level=cur_genome.level,
                ruleset=cur_genome.ruleset,
            )
            repaired_axioms.append("A_ALIGN_01")

        if "A_TRAIT_01" in core_axioms:
            fixed_traits = _repair_traits(cur_genome.trait_pair, catalog)
            cur_genome = BuildGenome(
                chassis=cur_genome.chassis,
                dip_module=cur_genome.dip_module,
                alignment=cur_genome.alignment,
                trait_pair=fixed_traits,
                feat_package=cur_genome.feat_package,
                consumable_mode=cur_genome.consumable_mode,
                wbl_profile=cur_genome.wbl_profile,
                level=cur_genome.level,
                ruleset=cur_genome.ruleset,
            )
            repaired_axioms.append("A_TRAIT_01")

        if "A_WBL_01" in core_axioms or "A_WBL_02" in core_axioms or "A_EQUIP_03" in core_axioms:
            new_wbl = "offense_max" if cur_genome.wbl_profile == "overbudget_greedy" else cur_genome.wbl_profile
            cur_genome = BuildGenome(
                chassis=cur_genome.chassis,
                dip_module=cur_genome.dip_module,
                alignment=cur_genome.alignment,
                trait_pair=cur_genome.trait_pair,
                feat_package=cur_genome.feat_package,
                consumable_mode=cur_genome.consumable_mode,
                wbl_profile=new_wbl,
                level=cur_genome.level,
                ruleset=cur_genome.ruleset,
            )
            cls_lvls, _, _, _, _ = _class_levels_and_progression(cur_genome)
            cur_feats = overrides.feats if overrides.feats is not None else meta["feats"]
            econ_fix = _build_items_and_economy(cur_genome, cls_lvls, cur_feats, overbudget_override=True)
            wbl_cap = WBL_TABLE[cur_genome.level]
            fixed_items = [it for it in econ_fix["items"] if 0 < it.cost_gp <= wbl_cap // 2]
            while sum(it.cost_gp for it in fixed_items) > wbl_cap and fixed_items:
                fixed_items.pop()
            fixed_gear: Dict[str, int] = {}
            for it in fixed_items:
                for ab, v in (it.ability_bonuses or {}).items():
                    fixed_gear[ab] = max(fixed_gear.get(ab, 0), int(v))
            overrides.items = fixed_items
            overrides.gear_ability_bonuses = fixed_gear
            for a in ("A_WBL_01", "A_WBL_02", "A_EQUIP_03"):
                if a in core_axioms:
                    repaired_axioms.append(a)

        feat_skill_axioms = {"A_EITR_01", "A_FEAT_01", "A_FEAT_02", "A_FEAT_03", "A_FEAT_04", "A_FEAT_05", "A_SKILL_01", "A_SKILL_02"}
        if core_axioms & feat_skill_axioms:
            cls_lvls, archs, _, _, _ = _class_levels_and_progression(cur_genome)
            cur_f = overrides.feats if overrides.feats is not None else meta["feats"]
            cur_p = overrides.pinned_feat_levels if overrides.pinned_feat_levels is not None else meta["pinned_feat_levels"]
            cur_s = overrides.skill_ranks if overrides.skill_ranks is not None else meta["skill_ranks"]
            cur_g = overrides.gear_ability_bonuses if overrides.gear_ability_bonuses is not None else meta["gear_bonuses"]
            new_f, new_p, new_s = _repair_feats_and_skills(
                cur_genome, cls_lvls, archs, cur_f, cur_p, cur_s, cur_g, catalog
            )
            overrides.feats = new_f
            overrides.pinned_feat_levels = new_p
            overrides.skill_ranks = new_s
            for a in sorted(core_axioms & feat_skill_axioms):
                repaired_axioms.append(a)

        spec, meta = compile_genome_to_spec(cur_genome, catalog, overrides)
        z3_res = verify_build_z3(spec, catalog, check_lean=False)
        if z3_res.get("status") == "PROVEN_LEGAL":
            return {
                "legal": True,
                "initially_legal": False,
                "repaired_to_legal": True,
                "repair_steps": step + 1,
                "repaired_axioms": sorted(set(repaired_axioms)),
                "raw_unsat_axioms": sorted(raw_unsat_axioms),
                "genome": cur_genome,
                "spec": spec,
                "meta": meta,
                "z3_result": z3_res,
            }

    return {
        "legal": False,
        "initially_legal": False,
        "repaired_to_legal": False,
        "repair_steps": 4,
        "repaired_axioms": sorted(set(repaired_axioms)),
        "raw_unsat_axioms": sorted(raw_unsat_axioms),
        "genome": cur_genome,
        "spec": spec,
        "meta": meta,
        "z3_result": z3_res,
    }


# ============================================================================
# Combat Profile & Behavioral Descriptor Evaluator
# ============================================================================

def evaluate_combat_and_behavior(
    genome: BuildGenome,
    spec: BuildSpec,
    meta: Dict[str, Any],
    z3_res: Dict[str, Any],
) -> Dict[str, Any]:
    bm = load_cr_benchmark(genome.level)
    cspec = CHASSIS_SPECS[genome.chassis]
    is_eitr = genome.ruleset == "elephant_in_the_room_2021"
    class_levels = meta["class_levels"]
    main_lvl = meta["main_lvl"]
    dip_lvl = meta["dip_lvl"]
    feats = set(meta["feats"])
    traits = set(genome.trait_pair)
    econ = meta["econ"]

    final_ab = dict(spec.base_abilities)
    for bi in range(genome.level // 4):
        final_ab[cspec["bump_order"][bi]] += 1
    for ab, val in (spec.gear_ability_bonuses or {}).items():
        final_ab[ab] += val
    mods = {k: _ability_mod(v) for k, v in final_ab.items()}
    bab = int(z3_res.get("computed_bab") or round(0.75 * genome.level))
    z3_saves = z3_res.get("computed_saves") or {"fort": 6, "ref": 4, "will": 4}

    # HP
    tough_hp = genome.level if "Toughness" in feats else 0
    dip_hd = 5.5 if genome.dip_module in ("dip_fighter1", "dip_paladin2") else (3.5 if genome.dip_module == "dip_wizard1" else 4.5)
    hp = 10.0 + max(0, main_lvl - 1) * cspec["hd_avg"] + dip_lvl * dip_hd + genome.level * mods["con"] + tough_hp + genome.level
    if "Fey Foundling" in feats:
        hp += 8.0  # Effective self-heal EHP cushion
    if genome.chassis == "alchemist_vivisectionist" and main_lvl >= 12:
        hp += 1.5 * genome.level

    # Saves
    cloak = econ["cloak"]
    heroism_sv = 2 if econ["has_heroism"] else 0
    divine_grace = max(0, mods["cha"]) if (genome.chassis == "paladin_oath_vengeance" or genome.dip_module == "dip_paladin2") else 0
    fort = int(z3_saves["fort"]) + mods["con"] + cloak + divine_grace + heroism_sv + (2 if "Great Fortitude" in feats else 0)
    ref = int(z3_saves["ref"]) + mods["dex"] + cloak + divine_grace + heroism_sv + (2 if "Lightning Reflexes" in feats else 0)
    will = int(z3_saves["will"]) + mods["wis"] + cloak + divine_grace + heroism_sv + (2 if "Iron Will" in feats else 0) + (1 if "Indomitable Faith" in traits else 0)

    # AC & Miss Chance — derive armor base and Max Dex directly from ACTUAL equipped items!
    armor_item = next((it for it in spec.items if it.slot == "armor"), None)
    if armor_item is not None and genome.dip_module != "dip_monk_scaled_fist1":
        aname_l = armor_item.name.lower()
        if "full plate" in aname_l:
            armor_base = 9
            dex_cap = 3 if armor_item.is_mithral else 1
        elif "breastplate" in aname_l:
            armor_base = 6
            dex_cap = 5 if armor_item.is_mithral else 3
        elif "chain shirt" in aname_l:
            armor_base = 4
            dex_cap = 6 if armor_item.is_mithral else 4
        else:
            armor_base = 4
            dex_cap = 6
        armor_ac = armor_base + int(armor_item.base_enhancement or econ["armor_enh"])
    else:
        armor_base = 0
        dex_cap = 99
        armor_ac = econ["armor_enh"]  # Bracers of Armor
    if cspec["armor_type"] == "arcane_unarmored":
        armor_ac = max(4, econ["armor_enh"]) + 4  # Mage Armor + Shield
        dex_cap = 99
    dex_to_ac = min(dex_cap, mods["dex"])
    canny_int_ac = min(main_lvl, max(0, mods["int"])) if genome.chassis == "magus_kensai" else 0
    monk_wis_ac = (max(0, mods["wis"]) + max(0, main_lvl // 4)) if genome.chassis == "monk_zen_archer" else 0
    scaled_cha_ac = max(0, mods["cha"]) if genome.dip_module == "dip_monk_scaled_fist1" else 0
    # Strict PF1e A_STACKING_01: Amulet of Natural Armor and Barkskin are BOTH enhancement bonuses
    # to natural armor (max(), never +); Mutagen natural armor is untyped (Greater Mutagen requires Alchemist 12!).
    barkskin_enh = 5 if (econ["has_barkskin"] or (genome.chassis == "druid_cave_ooze" and main_lvl >= 10)) else 0
    mutagen_nat = (
        4 if (genome.chassis == "alchemist_vivisectionist" and main_lvl >= 12)
        else (2 if genome.chassis in ("alchemist_vivisectionist", "alchemist_grenadier", "fighter_mutation_warrior") else 0)
    )
    nat_ac = max(econ["nat_amulet"], barkskin_enh) + mutagen_nat
    deflect_ac = max(econ["ring_deflect"], 3 if econ.get("has_shield_of_faith") else 0)
    dodge_ac = 1 if "Dodge" in feats else 0
    haste_ac = 1 if econ["has_haste"] else 0
    ac = 10 + armor_ac + dex_to_ac + canny_int_ac + monk_wis_ac + scaled_cha_ac + nat_ac + deflect_ac + dodge_ac + haste_ac
    touch_ac = 10 + dex_to_ac + canny_int_ac + monk_wis_ac + scaled_cha_ac + deflect_ac + dodge_ac + haste_ac
    flat_ac = ac - max(0, dex_to_ac) - dodge_ac

    miss_chance = 0.50 if econ["has_displacement"] else (0.20 if genome.chassis in ("wizard_exploiter", "magus_kensai") else 0.0)

    # Initiative
    init_bonus = (
        mods["dex"]
        + (4 if "Improved Initiative" in feats else 0)
        + (2 if "Reactionary" in traits else 0)
        + (4 if genome.dip_module == "dip_wizard1" or genome.chassis == "wizard_exploiter" else 0)
    )

    # Offense & Endurance by chassis
    w_enh = econ["weapon_enh"]
    pa_pen = 1 + (bab // 4)
    has_pa_or_eitr = is_eitr or ("Power Attack" in feats)
    has_da_or_eitr = is_eitr or ("Deadly Aim" in feats)
    wf = 1 if "Weapon Focus" in feats else 0
    ws = 2 if "Weapon Specialization" in feats else 0
    haste_atk = 1 if econ["has_haste"] else 0
    heroism_atk = 2 if econ["has_heroism"] else 0
    targets_touch = False
    bypasses_dr = w_enh >= 3
    bypasses_sr = True
    control_lockdown = 0.0
    kiting_denial = 0.0
    amf_resilient = True
    sustainable_rounds = 24.0
    expected_dpr = 0.0
    nova_dpr = 0.0
    rspec: Optional[ResourceEnduranceSpec] = None

    if genome.chassis in ("fighter_mutation_warrior", "fighter_two_handed"):
        wt = 2 if main_lvl >= 9 else 1
        mut_str = 4 if genome.chassis == "fighter_mutation_warrior" else 0
        str_mod = _ability_mod(final_ab["str"] + mut_str)
        str_mult = 2.0 if genome.chassis == "fighter_two_handed" else 1.5
        pa_d = (3 * pa_pen) if has_pa_or_eitr else 0
        pa_p = pa_pen if has_pa_or_eitr else 0
        base_atk = bab + str_mod + w_enh + wt + wf + haste_atk + heroism_atk - pa_p
        it_atks = [base_atk] + ([base_atk] if econ["has_haste"] else []) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_mult = 0.25 if "Improved Critical" in feats else 0.10
        per_hit_dmg = 7.0 + int(str_mult * str_mod) + w_enh + wt + ws + pa_d
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit_dmg * (1.0 + crit_mult) for a in it_atks)
        if "Vital Strike" in feats and genome.feat_package == "vital_strike_mobile":
            vs_dice = 3 if "Improved Vital Strike" in feats else 2
            vs_dmg = vs_dice * 7.0 + int(str_mult * str_mod) + w_enh + wt + ws + pa_d
            vs_atk = base_atk + (pa_p if "Furious Focus" in feats else 0)
            expected_dpr = max(expected_dpr * 0.85, _d20_hit_prob(vs_atk, bm.mean_ac) * vs_dmg * (1.0 + crit_mult))
            kiting_denial = 0.28 if "Spring Attack" in feats else 0.12
        nova_dpr = expected_dpr * 1.12
        bypasses_dr = w_enh >= 3 or "Clustered Shots" in feats
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.90, 2),
            haste_rounds_per_day=10.0 if econ["has_haste"] else 0.0,
            haste_dpr_bonus_fraction=0.14 if econ["has_haste"] else 0.0,
            amf_resilient=True,
        )

    elif genome.chassis == "fighter_archer":
        wt = 2 if main_lvl >= 9 else 1
        da_p = pa_pen if has_da_or_eitr else 0
        da_d = 2 * da_p
        rs_pen = -2 if "Rapid Shot" in feats else 0
        base_atk = bab + mods["dex"] + w_enh + wt + wf + 1 + haste_atk + heroism_atk - da_p + rs_pen
        atks = [base_atk, base_atk] if "Rapid Shot" in feats else [base_atk]
        if econ["has_haste"]:
            atks.append(base_atk)
        for i in range(1, 1 + max(0, (bab - 1) // 5)):
            atks.append(base_atk - 5 * i)
        per_arrow = 4.5 + max(0, mods["str"]) + w_enh + wt + ws + da_d
        crit_m = 0.15 if "Improved Critical" in feats else 0.05
        first_mult = 2.0 if "Manyshot" in feats else 1.0
        expected_dpr = 0.0
        for idx_a, a in enumerate(atks):
            m = first_mult if idx_a == 0 else 1.0
            expected_dpr += m * _d20_hit_prob(a, bm.mean_ac) * per_arrow * (1.0 + crit_m)
        nova_dpr = expected_dpr * 1.10
        bypasses_dr = "Clustered Shots" in feats or w_enh >= 3
        kiting_denial = 0.18
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.90, 2),
            haste_rounds_per_day=10.0 if econ["has_haste"] else 0.0,
            haste_dpr_bonus_fraction=0.14 if econ["has_haste"] else 0.0,
            amf_resilient=True,
        )

    elif genome.chassis == "monk_zen_archer":
        flurry_bab = main_lvl + dip_lvl
        da_p = 1 + (flurry_bab // 4) if has_da_or_eitr else 0
        da_d = 2 * da_p
        base_atk = flurry_bab + mods["wis"] + w_enh + wf + 1 + haste_atk + heroism_atk - da_p - 2
        atks = [base_atk, base_atk, base_atk - 5, base_atk - 5, base_atk - 10]
        if econ["has_haste"]:
            atks.append(base_atk)
        per_arrow = 4.5 + max(0, mods["str"]) + w_enh + da_d
        crit_m = 0.15 if "Improved Critical" in feats else 0.05
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_arrow * (1.0 + crit_m) for a in atks)
        nova_dpr = expected_dpr * 1.12
        bypasses_dr = "Clustered Shots" in feats or w_enh >= 3
        kiting_denial = 0.22
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.92, 2),
            haste_rounds_per_day=10.0 if econ["has_haste"] else 0.0,
            haste_dpr_bonus_fraction=0.12 if econ["has_haste"] else 0.0,
            amf_resilient=True,
        )

    elif genome.chassis == "alchemist_vivisectionist":
        # APG p. 30: Greater Mutagen (+6 Str) requires Alchemist 12; Alchemist < 12 uses standard Mutagen (+4 Str)
        str_mod_b = _ability_mod(final_ab["str"] + (6 if main_lvl >= 12 else 4))
        pa_d = (2 * pa_pen) if has_pa_or_eitr else 0
        pa_p = pa_pen if has_pa_or_eitr else 0
        gmf = 5 if econ["has_gmf"] else max(1, w_enh)
        bypasses_dr = gmf >= 3
        atk = bab + str_mod_b + gmf + heroism_atk + haste_atk + wf - pa_p
        hit_p = _d20_hit_prob(atk, bm.mean_ac)
        sa_dice = (main_lvl + 1) // 2
        base_hit = 4.5 + str_mod_b + gmf + pa_d
        crit_b = (0.10 if "Improved Critical" in feats else 0.05) * hit_p * base_hit
        n_atks = 4.0 if econ["has_haste"] else 3.0
        expected_dpr = n_atks * (hit_p * (base_hit + 0.45 * 3.5 * sa_dice) + crit_b)
        nova_dpr = n_atks * (hit_p * (base_hit + 0.85 * 3.5 * sa_dice) + crit_b)
        sustainable_rounds = 18.0
        has_aa = econ["has_aa_vials"]
        pot_mult = 0.475 if "Hedge Magician" in traits else 0.50
        base_burn = 220.0 if has_aa else (1250.0 if genome.consumable_mode == "one_shot_potion_spam" else 160.0)
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="consumable_martial",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.48, 2),
            haste_rounds_per_day=16.0 if has_aa else 10.0,
            haste_dpr_bonus_fraction=0.20,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0 if has_aa else 1.0,
            hour_buff_breather_bonus=1.0,
            hour_buff_dpr_fraction=0.35,
            hour_buff_ac_bonus=5.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_paid_charges=4.0,
            encounter_ac_bonus=4.0,
            encounter_ac_paid_gp=25.0 * pot_mult,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=5.0 if econ["has_sipping"] else 0.0,
            miss_chance_paid_potions=3.0 if miss_chance > 0 else 0.0,
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=750.0 * pot_mult,
            mandatory_gp_burn_per_encounter=round(base_burn * pot_mult, 2),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.70,
            amf_resilient=True,
        )

    elif genome.chassis == "alchemist_grenadier":
        targets_touch = True
        bypasses_dr = True
        dice = 1 + (max(1, main_lvl) - 1) // 2
        pbs = 1 if "Point-Blank Shot" in feats else 0
        avg_bomb = 3.5 * dice + mods["int"] + pbs
        daily_bombs = main_lvl + mods["int"] + (2 if "Extra Bombs" in feats else 0)
        bombs_rd = 5 if (main_lvl >= 8 and bab >= 6) else (3 if main_lvl >= 8 else 1)
        base_atk = bab + mods["dex"] + pbs + heroism_atk - 4
        atks = [base_atk, base_atk, base_atk, base_atk - 5, base_atk - 5][:bombs_rd]
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_touch_ac) * avg_bomb for a in atks)
        nova_dpr = expected_dpr * (1.20 if econ["has_haste"] else 1.0)
        avg_hit_b = sum(_d20_hit_prob(a, bm.mean_touch_ac) for a in atks) / max(1, len(atks))
        dmg_per_bomb = avg_hit_b * avg_bomb
        if econ["has_backup_bow"]:
            bow_atk = bab + mods["dex"] + w_enh + pbs - 2
            fb_dpr = 3.0 * _d20_hit_prob(bow_atk, bm.mean_ac) * (4.5 + max(0, mods["str"]) + w_enh + 2)
        else:
            fb_dpr = _d20_hit_prob(bab + mods["dex"] + pbs, bm.mean_touch_ac) * (3.5 + mods["int"] + pbs)
        sustainable_rounds = round(daily_bombs / float(max(1, bombs_rd)), 2)
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(fb_dpr, 2),
            daily_ammo_pool=float(daily_bombs),
            routine_ammo_per_round=float(bombs_rd),
            nova_ammo_per_round=float(bombs_rd + (1 if econ["has_haste"] else 0)),
            dmg_per_ammo=round(dmg_per_bomb, 3),
            haste_rounds_per_day=10.0 if econ["has_haste"] else 0.0,
            haste_dpr_bonus_fraction=0.18 if econ["has_haste"] else 0.0,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0 if econ["has_aa_vials"] else 1.0,
            hour_buff_ac_bonus=2.0,
            encounter_ac_free_charges=5.0,
            mandatory_gp_burn_per_encounter=150.0 if genome.consumable_mode == "one_shot_potion_spam" else 20.0,
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.35,
            amf_resilient=True,
        )

    elif genome.chassis == "druid_cave_ooze":
        str_ooze = final_ab["str"] + 4
        str_mod_o = _ability_mod(str_ooze)
        gmf = max(w_enh, main_lvl // 4)
        bypasses_dr = gmf >= 3
        pa_d = (3 * pa_pen) if has_pa_or_eitr else 0
        pa_p = 0 if ("Furious Focus" in feats or not has_pa_or_eitr) else pa_pen
        hit_p = _d20_hit_prob(bab + str_mod_o + gmf + heroism_atk - pa_p, bm.mean_ac)
        vs_mult = 2.0 if "Vital Strike" in feats else 1.0
        sj_base = 63.0  # Strong Jaw 14d8 base
        static_d = int(1.5 * str_mod_o) + pa_d + gmf
        expected_dpr = hit_p * (sj_base * vs_mult + static_d) + 0.05 * hit_p * (sj_base + static_d)
        nova_dpr = expected_dpr
        control_lockdown = 0.30 if "Natural Spell" in feats else 0.15
        kiting_denial = 0.18
        sustainable_rounds = 32.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.59, 2),
            control_lockdown_peak=control_lockdown,
            haste_rounds_per_day=16.0,
            haste_dpr_bonus_fraction=0.40,
            amf_resilient=True,
        )

    elif genome.chassis == "wizard_exploiter":
        amf_resilient = False
        bypasses_sr = ("Spell Penetration" in feats)
        max_sl = min(9, (main_lvl + 1) // 2)
        sf_b = 2 if "Greater Spell Focus" in feats else (1 if "Spell Focus" in feats else 0)
        potent = 2  # Exploiter Potent Magic
        top_dc = 10 + max_sl + mods["int"] + sf_b + potent
        mean_save = (bm.mean_ref + bm.mean_will) / 2.0
        sp_pass = _d20_save_pass_prob(int(round(mean_save)), top_dc - 1)
        if "Persistent Spell" in feats:
            control_lockdown = (1.0 - sp_pass ** 2) * 0.85
        else:
            control_lockdown = (1.0 - sp_pass) * 0.80
        fb_dc = 10 + 3 + mods["int"] + sf_b + potent
        ref_pass = _d20_save_pass_prob(int(round(bm.mean_ref)), fb_dc)
        save_mult = (1.0 - ref_pass) + 0.5 * ref_pass
        has_emp = "Empower Spell" in feats
        has_int = "Intensified Spell" in feats
        fb_base = (52.5 if has_int else 35.0) * (1.5 if has_emp else 1.0)
        expected_dpr = fb_base * save_mult * 0.90
        nova_dpr = fb_base * save_mult + (35.0 * save_mult if econ["has_quicken_rod"] else 0.0)
        sustainable_rounds = 12.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="spell_slots",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=14.0,
            high_tier_slots=5,
            mid_tier_slots=8,
            low_tier_slots=7,
            quicken_charges=3 if econ["has_quicken_rod"] else 0,
            control_lockdown_peak=control_lockdown,
            hour_buff_duration_hours=12.0,
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=4.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_bonus=4.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=12.0 if miss_chance > 0 else 0.0,
            mandatory_gp_burn_per_encounter=25.0,
            buff_dependent_fraction=0.80,
            amf_resilient=False,
        )

    elif genome.chassis == "paladin_oath_vengeance":
        str_mod = mods["str"]
        cha_mod = max(0, mods["cha"])
        pa_d = (3 * pa_pen) if has_pa_or_eitr else 0
        pa_p = pa_pen if has_pa_or_eitr else 0
        # Routine amortizes ~50% Smite Evil uptime via Oath of Vengeance Channel Wrath
        smite_atk = round(0.55 * cha_mod)
        smite_dmg = round(0.55 * main_lvl)
        base_atk = bab + str_mod + w_enh + wf + haste_atk + heroism_atk + smite_atk - pa_p
        it_atks = [base_atk] + ([base_atk] if econ["has_haste"] else []) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        crit_m = 0.25 if "Improved Critical" in feats else 0.10
        per_hit = 7.0 + int(1.5 * str_mod) + w_enh + pa_d + smite_dmg
        expected_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * per_hit * (1.0 + crit_m) for a in it_atks)
        nova_hit = 7.0 + int(1.5 * str_mod) + w_enh + pa_d + main_lvl
        nova_dpr = sum(_d20_hit_prob(a + cha_mod - smite_atk, bm.mean_ac) * nova_hit * (1.0 + crit_m) for a in it_atks)
        bypasses_dr = True  # Smite Evil bypasses all DR!
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.78, 2),
            haste_rounds_per_day=10.0 if econ["has_haste"] else 0.0,
            haste_dpr_bonus_fraction=0.14 if econ["has_haste"] else 0.0,
            amf_resilient=True,
        )

    else:  # magus_kensai
        dex_mod = mods["dex"]
        dmg_mod = dex_mod if "Dervish Dance" in feats else mods["str"]
        pool_enh = min(5, w_enh + 3)
        bypasses_dr = pool_enh >= 3
        base_atk = bab + dex_mod + pool_enh + wf + haste_atk + heroism_atk - 2  # -2 Spell Combat
        it_atks = [base_atk, base_atk] + ([base_atk] if econ["has_haste"] else []) + [base_atk - 5 * i for i in range(1, 1 + max(0, (bab - 1) // 5))]
        phys_hit = 3.5 + dmg_mod + pool_enh
        crit_r = 0.30 if "Improved Critical" in feats else 0.30  # Keen Scimitar 15-20/x2
        phys_dpr = sum(_d20_hit_prob(a, bm.mean_ac) * phys_hit * (1.0 + crit_r) for a in it_atks)
        sg_dice = min(10, main_lvl) if "Intensified Spell" in feats else min(5, main_lvl)
        sg_mult = 1.5 if "Empower Spell" in feats else 1.0
        sg_dmg = sg_dice * 3.5 * sg_mult
        spellstrike_bonus = _d20_hit_prob(base_atk, bm.mean_ac) * sg_dmg * (1.0 + crit_r)
        expected_dpr = phys_dpr + 0.70 * spellstrike_bonus
        nova_dpr = phys_dpr + spellstrike_bonus
        control_lockdown = 0.15
        sustainable_rounds = 14.0
        rspec = ResourceEnduranceSpec(
            offense_pool_kind="spell_slots",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(phys_dpr, 2),
            high_tier_slots=4,
            mid_tier_slots=7,
            low_tier_slots=6,
            quicken_charges=0,
            control_lockdown_peak=control_lockdown,
            hour_buff_duration_hours=8.0,
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=2.0,
            encounter_ac_free_charges=6.0,
            encounter_ac_bonus=4.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=10.0 if miss_chance > 0 else 0.0,
            mandatory_gp_burn_per_encounter=15.0,
            buff_dependent_fraction=0.50,
            amf_resilient=True,
        )

    # Enforce finite potion rounds and honest GP burn for ALL single-use potion users
    # (including non-Alchemists who cannot cast Alchemical Allocation — NEVER grant free permanent 50% Displacement!).
    is_non_aa_potion_user = (
        genome.consumable_mode == "one_shot_potion_spam"
        or (genome.consumable_mode == "aa_potion_vault" and not econ["has_aa_vials"])
    )
    if rspec is not None and is_non_aa_potion_user:
        hm_mult = 0.475 if ("Hedge Magician" in traits and ("Brew Potion" in feats or "class:alchemist" in class_levels)) else 1.0
        if rspec.mandatory_gp_burn_per_encounter < 500.0:
            rspec.mandatory_gp_burn_per_encounter = round(1150.0 * hm_mult, 2)
        rspec.carried_consumable_pool_gp = float(econ["consumable_cost_gp"])
        if miss_chance > 0.0:
            rspec.miss_chance_peak = miss_chance
            rspec.miss_chance_free_rounds = 5.0 if econ["has_sipping"] else 0.0
            rspec.miss_chance_paid_potions = 3.0
            rspec.miss_chance_rounds_per_potion = 5.0
            rspec.miss_chance_potion_gp = round(750.0 * hm_mult, 2)
    elif rspec is not None and miss_chance > 0.0 and rspec.miss_chance_peak == 0.0:
        # Guard against accidental permanent miss chance when displacement comes from potions/Sipping Jacket
        hm_mult = 0.475 if "Hedge Magician" in traits else 0.50
        rspec.miss_chance_peak = miss_chance
        rspec.miss_chance_free_rounds = 5.0 if econ["has_sipping"] else 0.0
        rspec.miss_chance_paid_potions = 3.0
        rspec.miss_chance_rounds_per_potion = 5.0
        rspec.miss_chance_potion_gp = round(750.0 * hm_mult, 2)

    # Behavioral combat_style
    combat_style = cspec["combat_style"]
    if genome.dip_module == "dip_wizard1" and genome.feat_package == "metamagic_compressor" and combat_style == "melee_striker":
        combat_style = "hybrid_gish"
    if genome.chassis == "druid_cave_ooze" and genome.feat_package == "metamagic_compressor":
        combat_style = "control_caster"

    # Economy mode
    if econ["consumable_share_pct"] >= 25.0:
        economy_mode = "consumable_heavy"
    elif "Craft Wondrous Item" in feats or "Brew Potion" in feats or econ["downtime_crafting_days"] > 0.0:
        economy_mode = "crafter_leveraged"
    else:
        economy_mode = "standard_gear"

    # Actions per round equiv
    actions_per_round = 2.0
    if "Accelerated Drinker" in traits:
        actions_per_round += 0.35
    if econ["has_sipping"]:
        actions_per_round += 0.45
    if econ["has_haste"]:
        actions_per_round += 0.35
    if "Combat Reflexes" in feats or econ["has_quicken_rod"]:
        actions_per_round += 0.35
    actions_per_round = min(3.5, round(actions_per_round, 2))

    # Ability DNA tags
    abilities_used: List[str] = [cspec["ability_tag"]]
    if genome.dip_module != "none" and len(class_levels) > 1:
        dip_tag_map = {
            "dip_fighter1": "dip_fighter1",
            "dip_wizard1": "dip_wizard1_familiar",
            "dip_paladin2": "dip_paladin2_divine_grace",
            "dip_monk_scaled_fist1": "dip_scaled_fist1_cha_ac",
        }
        abilities_used.append(dip_tag_map[genome.dip_module])
    if econ["has_aa_vials"]:
        abilities_used.append("alchemical_allocation")
    elif genome.consumable_mode in ("one_shot_potion_spam", "aa_potion_vault"):
        abilities_used.append("one_shot_potion_spam")
    elif genome.consumable_mode == "backup_weapon_endurance":
        abilities_used.append("backup_weapon_endurance")
    if "Craft Wondrous Item" in feats:
        abilities_used.append("craft_wondrous_item")
    if "Master Craftsman" in feats:
        abilities_used.append("master_craftsman")
    if "Vital Strike" in feats:
        abilities_used.append("vital_strike_chain")
    if "Combat Reflexes" in feats or "Improved Critical" in feats:
        abilities_used.append("crit_aoo_chain")
    if "Persistent Spell" in feats or "Intensified Spell" in feats:
        abilities_used.append("metamagic_compression")
    if "Fey Foundling" in feats:
        abilities_used.append("fey_foundling_sustain")
    if "Hedge Magician" in traits:
        abilities_used.append("hedge_magician")
    if "Accelerated Drinker" in traits:
        abilities_used.append("accelerated_drinker")
    if "Magical Lineage" in traits and "Wayang Spellhunter" in traits:
        abilities_used.append("magical_lineage_wayang")
    if "Fate's Favored" in traits:
        abilities_used.append("fates_favored")

    profile = BuildCombatProfile(
        build_id=genome.build_id(),
        name=genome.build_id(),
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
        miss_chance=miss_chance,
        kiting_damage_denial=kiting_denial,
        fort=fort,
        ref=ref,
        will=will,
        initiative=init_bonus,
        actions_per_round_equiv=actions_per_round,
        sustainable_rounds_per_day=sustainable_rounds,
        amf_resilient=amf_resilient,
        wbl_spent_gp=float(econ["wbl_spent_gp"]),
        wbl_cap_gp=float(econ["wbl_cap_gp"]),
        effective_market_value_gp=float(econ["effective_market_value_gp"]),
        consumable_share_pct=float(econ["consumable_share_pct"]),
        downtime_crafting_days=float(econ["downtime_crafting_days"]),
        abilities_used=sorted(set(abilities_used)),
        resource_spec=rspec,
    )
    report = evaluate_build_value(profile)
    fitness = round(report.normal_day_power_index + 0.35 * report.grueling_crawl_power_index, 3)
    cell_key = (combat_style, report.endurance_archetype, economy_mode, report.balance_band)
    return {
        "profile": profile,
        "report": report,
        "fitness": fitness,
        "cell_key": cell_key,
        "combat_style": combat_style,
        "economy_mode": economy_mode,
    }


# ============================================================================
# Evolutionary Sampling, Mutation, Crossover & MAP-Elites Engine
# ============================================================================

def _valid_dips_for(chassis: str) -> Tuple[str, ...]:
    main_cid = CHASSIS_SPECS[chassis]["class_id"]
    out: List[str] = []
    for d in DIP_MODULES:
        dcid, _, _, _ = _dip_class_id_and_levels(d, 12)
        if dcid is not None and dcid == main_cid:
            continue
        out.append(d)
    return tuple(out)


def _sample_random_genome(rng: random.Random, level: int, ruleset: str, chassis: Optional[str] = None) -> BuildGenome:
    ch = chassis or rng.choice(CHASSIS_IDS)
    return BuildGenome(
        chassis=ch,
        dip_module=rng.choice(_valid_dips_for(ch)),
        alignment=rng.choice(MUTABLE_ALIGNMENTS),
        trait_pair=rng.choice(TRAIT_PAIRS),
        feat_package=rng.choice(FEAT_PACKAGES),
        consumable_mode=rng.choice(CONSUMABLE_MODES),
        wbl_profile=rng.choice(WBL_PROFILES),
        level=level,
        ruleset=ruleset,
    )


def _mutate_genome(rng: random.Random, parent: BuildGenome) -> BuildGenome:
    vals = {
        "chassis": parent.chassis,
        "dip_module": parent.dip_module,
        "alignment": parent.alignment,
        "trait_pair": parent.trait_pair,
        "feat_package": parent.feat_package,
        "consumable_mode": parent.consumable_mode,
        "wbl_profile": parent.wbl_profile,
    }
    loci = list(vals.keys())
    n_mut = 1 if rng.random() < 0.65 else 2
    for locus in rng.sample(loci, k=n_mut):
        if locus == "chassis":
            vals[locus] = rng.choice(CHASSIS_IDS)
        elif locus == "dip_module":
            vals[locus] = rng.choice(_valid_dips_for(vals["chassis"]))
        elif locus == "alignment":
            vals[locus] = rng.choice(MUTABLE_ALIGNMENTS)
        elif locus == "trait_pair":
            vals[locus] = rng.choice(TRAIT_PAIRS)
        elif locus == "feat_package":
            vals[locus] = rng.choice(FEAT_PACKAGES)
        elif locus == "consumable_mode":
            vals[locus] = rng.choice(CONSUMABLE_MODES)
        elif locus == "wbl_profile":
            vals[locus] = rng.choice(WBL_PROFILES)
    if vals["dip_module"] not in _valid_dips_for(vals["chassis"]):
        vals["dip_module"] = "none"
    return BuildGenome(level=parent.level, ruleset=parent.ruleset, **vals)


def _crossover_and_mutate(rng: random.Random, p1: BuildGenome, p2: BuildGenome) -> BuildGenome:
    child = BuildGenome(
        chassis=p1.chassis if rng.random() < 0.5 else p2.chassis,
        dip_module=p1.dip_module if rng.random() < 0.5 else p2.dip_module,
        alignment=p1.alignment if rng.random() < 0.5 else p2.alignment,
        trait_pair=p1.trait_pair if rng.random() < 0.5 else p2.trait_pair,
        feat_package=p1.feat_package if rng.random() < 0.5 else p2.feat_package,
        consumable_mode=p1.consumable_mode if rng.random() < 0.5 else p2.consumable_mode,
        wbl_profile=p1.wbl_profile if rng.random() < 0.5 else p2.wbl_profile,
        level=p1.level,
        ruleset=p1.ruleset,
    )
    return _mutate_genome(rng, child)


def run_blind_random_baseline(
    *,
    budget: int,
    seed: int,
    level: int,
    ruleset: str,
    catalog: PF1Catalog,
) -> Dict[str, Any]:
    rng = random.Random(seed)
    archive: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    legal_count = 0
    rejected_count = 0
    rejection_axioms: Counter = Counter()
    legal_chassis: Set[str] = set()
    seen_keys: Set[Tuple[Any, ...]] = set()

    for idx in range(budget):
        genome = _sample_random_genome(rng, level, ruleset, chassis=CHASSIS_IDS[idx % len(CHASSIS_IDS)] if idx < 20 else None)
        for _ in range(6):
            if genome.genome_key() not in seen_keys:
                break
            genome = _sample_random_genome(rng, level, ruleset)
        seen_keys.add(genome.genome_key())

        spec, meta = compile_genome_to_spec(genome, catalog)
        z3_res = verify_build_z3(spec, catalog, check_lean=False)
        if z3_res.get("status") != "PROVEN_LEGAL":
            rejected_count += 1
            for item in z3_res.get("unsat_core") or []:
                rejection_axioms[str(item.get("axiom_id"))] += 1
            continue

        legal_count += 1
        legal_chassis.add(genome.chassis)
        ev = evaluate_combat_and_behavior(genome, spec, meta, z3_res)
        ck = ev["cell_key"]
        if ck not in archive or ev["fitness"] > archive[ck]["fitness"]:
            archive[ck] = {
                "genome": genome,
                "spec": spec,
                "meta": meta,
                "z3_result": z3_res,
                **ev,
            }

    elites = list(archive.values())
    healthy_count = sum(1 for e in elites if e["report"].balance_band == "HEALTHY_TABLE_VIABLE")
    outlier_count = sum(1 for e in elites if e["report"].balance_band in ("HIGH_OP_BORDERLINE", "COMICALLY_OP_OUTLIER"))
    return {
        "method": "blind_random_search",
        "budget": budget,
        "legal_count": legal_count,
        "rejected_count": rejected_count,
        "legal_yield_pct": round(100.0 * legal_count / max(1, budget), 2),
        "archive_cells_filled": len(archive),
        "distinct_chassis_discovered": len(sorted({e["genome"].chassis for e in elites})),
        "distinct_chassis_list": sorted({e["genome"].chassis for e in elites}),
        "healthy_viable_count": healthy_count,
        "outlier_discoveries": outlier_count,
        "rejection_axioms_histogram": dict(rejection_axioms.most_common()),
        "archive": archive,
    }


def run_unsat_repaired_map_elites(
    *,
    budget: int,
    seed: int,
    level: int,
    ruleset: str,
    catalog: PF1Catalog,
) -> Dict[str, Any]:
    rng = random.Random(seed)
    archive: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    all_legal: List[Dict[str, Any]] = []
    seen_raw_keys: Set[Tuple[Any, ...]] = set()

    initially_legal = 0
    initially_illegal = 0
    repaired_to_legal = 0
    unrepairable = 0
    repaired_axioms_hist: Counter = Counter()
    raw_unsat_axioms_hist: Counter = Counter()

    seed_phase = min(40, budget)
    for idx in range(budget):
        if idx < seed_phase or not archive:
            chassis = CHASSIS_IDS[idx % len(CHASSIS_IDS)]
            raw_genome = _sample_random_genome(rng, level, ruleset, chassis=chassis)
        else:
            elites_pool = list(archive.values())
            if rng.random() < 0.78 and len(elites_pool) >= 2:
                if rng.random() < 0.30:
                    t1 = rng.sample(elites_pool, k=min(3, len(elites_pool)))
                    t2 = rng.sample(elites_pool, k=min(3, len(elites_pool)))
                    p1 = max(t1, key=lambda e: e["fitness"])["genome"]
                    p2 = max(t2, key=lambda e: e["fitness"])["genome"]
                    raw_genome = _crossover_and_mutate(rng, p1, p2)
                else:
                    t1 = rng.sample(elites_pool, k=min(3, len(elites_pool)))
                    p1 = max(t1, key=lambda e: e["fitness"])["genome"]
                    raw_genome = _mutate_genome(rng, p1)
            else:
                raw_genome = _sample_random_genome(rng, level, ruleset)

        for _ in range(8):
            if raw_genome.genome_key() not in seen_raw_keys:
                break
            raw_genome = _sample_random_genome(rng, level, ruleset)
        seen_raw_keys.add(raw_genome.genome_key())

        rep = repair_genome_with_unsat_core(raw_genome, catalog)
        for ax in rep["raw_unsat_axioms"]:
            raw_unsat_axioms_hist[ax] += 1

        if rep["initially_legal"]:
            initially_legal += 1
        else:
            initially_illegal += 1
            if rep["repaired_to_legal"]:
                repaired_to_legal += 1
                for ax in rep["repaired_axioms"]:
                    repaired_axioms_hist[ax] += 1
            else:
                unrepairable += 1

        if not rep["legal"]:
            continue

        ev = evaluate_combat_and_behavior(rep["genome"], rep["spec"], rep["meta"], rep["z3_result"])
        cand = {
            "genome": rep["genome"],
            "raw_genome": raw_genome,
            "spec": rep["spec"],
            "meta": rep["meta"],
            "z3_result": rep["z3_result"],
            "repair_steps": rep["repair_steps"],
            "repaired_axioms": rep["repaired_axioms"],
            "lean_verified": False,
            "lean_message": "",
            **ev,
        }
        all_legal.append(cand)

        ck = ev["cell_key"]
        if ck not in archive or ev["fitness"] > archive[ck]["fitness"]:
            archive[ck] = cand

    legal_total = initially_legal + repaired_to_legal
    repair_rate = round(100.0 * repaired_to_legal / max(1, initially_illegal), 2)
    return {
        "method": "unsat_repaired_map_elites",
        "budget": budget,
        "raw_evaluated": budget,
        "initially_legal": initially_legal,
        "initially_illegal": initially_illegal,
        "repaired_to_legal": repaired_to_legal,
        "unrepairable": unrepairable,
        "legal_yield_pct": round(100.0 * legal_total / max(1, budget), 2),
        "repair_success_rate_pct": repair_rate,
        "repaired_axioms_histogram": dict(repaired_axioms_hist.most_common()),
        "raw_unsat_axioms_histogram": dict(raw_unsat_axioms_hist.most_common()),
        "archive": archive,
        "all_legal": all_legal,
    }


# ============================================================================
# Cross-Class Brokenness DNA & Governance Attribution
# ============================================================================

def compute_cross_class_dna_attribution(
    all_legal: Sequence[Dict[str, Any]],
    archive_elites: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    all_tags = sorted({tag for c in all_legal for tag in c["profile"].abilities_used})
    n_elites = max(1, len(archive_elites))
    rows: List[Dict[str, Any]] = []

    for tag in all_tags:
        with_tag = [c for c in all_legal if tag in c["profile"].abilities_used]
        without_tag = [c for c in all_legal if tag not in c["profile"].abilities_used]
        if not with_tag:
            continue
        in_elites = [c for c in archive_elites if tag in c["profile"].abilities_used]

        mean_norm = sum(c["report"].normal_day_power_index for c in with_tag) / len(with_tag)
        mean_crawl = sum(c["report"].grueling_crawl_power_index for c in with_tag) / len(with_tag)
        if without_tag:
            mean_wo = sum(c["report"].normal_day_power_index for c in without_tag) / len(without_tag)
            delta_pwr = mean_norm - mean_wo
        else:
            delta_pwr = 0.0

        breakout_cnt = sum(
            1 for c in with_tag
            if c["report"].balance_band in ("HIGH_OP_BORDERLINE", "COMICALLY_OP_OUTLIER")
            or bool(c["report"].ceiling_breakouts)
        )
        trap_cnt = sum(
            1 for c in with_tag
            if c["report"].balance_band in ("UNDERPOWERED_TRAP", "SKEWED_SPECIALIST")
            or c["report"].endurance_archetype in ("FIFTEEN_MINUTE_NOVA", "GOLD_BLEED_BURNER")
        )
        breakout_rate = breakout_cnt / len(with_tag)
        trap_rate = trap_cnt / len(with_tag)

        if (breakout_rate >= 0.40 and delta_pwr >= 2.5) or (breakout_rate >= 0.60 and mean_norm >= 70.0):
            tier = "TWEAK_OR_BAN_CANDIDATE"
        elif trap_rate >= 0.55 and delta_pwr < 0.0:
            tier = "TRAP_WARNING"
        elif breakout_rate >= 0.25 or delta_pwr >= 2.0:
            tier = "FORCE_MULTIPLIER_WATCH"
        else:
            tier = "CORE_ENABLER"

        rows.append({
            "ability": tag,
            "presence_in_elites_pct": round(100.0 * len(in_elites) / n_elites, 1),
            "elite_count": len(in_elites),
            "legal_count": len(with_tag),
            "mean_normal_power_index": round(mean_norm, 2),
            "mean_grueling_crawl_index": round(mean_crawl, 2),
            "mean_delta_power_index": round(delta_pwr, 2),
            "breakout_rate": round(breakout_rate, 3),
            "trap_rate": round(trap_rate, 3),
            "governance_tier": tier,
        })

    tier_order = {
        "TWEAK_OR_BAN_CANDIDATE": 0,
        "FORCE_MULTIPLIER_WATCH": 1,
        "TRAP_WARNING": 2,
        "CORE_ENABLER": 3,
    }
    rows.sort(
        key=lambda r: (
            tier_order[r["governance_tier"]],
            -r["presence_in_elites_pct"],
            -r["mean_delta_power_index"],
        )
    )
    return rows


def _serialize_elite(c: Dict[str, Any]) -> Dict[str, Any]:
    g: BuildGenome = c["genome"]
    r: BuildValueReport = c["report"]
    p: BuildCombatProfile = c["profile"]
    return {
        "build_id": g.build_id(),
        "cell_key": {
            "combat_style": c["combat_style"],
            "endurance_archetype": r.endurance_archetype,
            "economy_mode": c["economy_mode"],
            "balance_band": r.balance_band,
        },
        "fitness": c["fitness"],
        "genome": {
            "chassis": g.chassis,
            "dip_module": g.dip_module,
            "alignment": g.alignment,
            "trait_pair": list(g.trait_pair),
            "feat_package": g.feat_package,
            "consumable_mode": g.consumable_mode,
            "wbl_profile": g.wbl_profile,
            "level": g.level,
            "ruleset": g.ruleset,
        },
        "class_levels": c["meta"]["class_levels"],
        "archetypes": c["meta"]["archetypes"],
        "feats": c["meta"]["feats"],
        "skill_ranks": c["meta"]["skill_ranks"],
        "abilities_used": p.abilities_used,
        "scores": {
            "overall_power_index": r.overall_power_index,
            "short_day_power_index": r.short_day_power_index,
            "normal_day_power_index": r.normal_day_power_index,
            "grueling_crawl_power_index": r.grueling_crawl_power_index,
            "regime_volatility": r.regime_volatility,
            "balance_band": r.balance_band,
            "endurance_archetype": r.endurance_archetype,
        },
        "combat_stats": {
            "expected_dpr_vs_ac": p.expected_dpr_vs_ac,
            "nova_dpr": p.nova_dpr,
            "control_lockdown_rate": p.control_lockdown_rate,
            "hp": p.hp,
            "ac": p.ac,
            "touch_ac": p.touch_ac,
            "fort": p.fort,
            "ref": p.ref,
            "will": p.will,
            "initiative": p.initiative,
            "wbl_spent_gp": p.wbl_spent_gp,
            "wbl_cap_gp": p.wbl_cap_gp,
            "effective_market_value_gp": p.effective_market_value_gp,
            "consumable_share_pct": p.consumable_share_pct,
        },
        "axis_scores": {
            "offense": r.offense_axis.score,
            "defense": r.defense_axis.score,
            "saves": r.save_axis.score,
            "action_sustainability": r.action_sustainability_axis.score,
            "economy_leverage": r.economy_leverage_axis.score,
            "versatility_resilience": r.versatility_resilience_axis.score,
        },
        "repair_telemetry": {
            "repair_steps": c["repair_steps"],
            "repaired_axioms": c["repaired_axioms"],
        },
        "z3_status": c["z3_result"].get("status"),
        "lean_kernel_verified": c["lean_verified"],
        "lean_kernel_message": c["lean_message"],
        "original_book_verified": False,
    }


def _select_top_diverse(
    pool: Sequence[Dict[str, Any]],
    limit: int = 5,
    diversify_key: str = "chassis_dip",
) -> List[Dict[str, Any]]:
    ranked = sorted(pool, key=lambda c: (-c["fitness"], -c["report"].normal_day_power_index))
    selected: List[Dict[str, Any]] = []
    seen_div: Set[Tuple[str, ...]] = set()
    for c in ranked:
        g: BuildGenome = c["genome"]
        dk = (g.chassis, g.dip_module) if diversify_key == "chassis_dip" else (g.chassis,)
        if dk in seen_div:
            continue
        seen_div.add(dk)
        selected.append(c)
        if len(selected) >= limit:
            return selected
    for c in ranked:
        if c not in selected:
            selected.append(c)
            if len(selected) >= limit:
                break
    return selected


def run_qd_illumination(
    *,
    level: int = 12,
    ruleset: str = "paizo_1pp",
    budget: int = 180,
    seed: int = 42,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    _ensure_lean_path()
    catalog = PF1Catalog()

    blind_res = run_blind_random_baseline(
        budget=budget,
        seed=seed,
        level=level,
        ruleset=ruleset,
        catalog=catalog,
    )
    qd_res = run_unsat_repaired_map_elites(
        budget=budget,
        seed=seed,
        level=level,
        ruleset=ruleset,
        catalog=catalog,
    )

    archive_elites: List[Dict[str, Any]] = sorted(
        qd_res["archive"].values(),
        key=lambda c: (-c["fitness"], c["genome"].build_id()),
    )

    # Top 5 Surprising New Discoveries (non-Alchemist OR cross-class/multiclass discoveries!)
    surprising_pool = [
        c for c in archive_elites
        if (not c["genome"].chassis.startswith("alchemist_")) or c["genome"].dip_module != "none"
    ]
    top_5_surprising_cands = _select_top_diverse(surprising_pool, limit=5, diversify_key="chassis_dip")

    # Top 5 Healthy All-Day Workhorses (prefer archive elites, supplement from all_legal if < 5)
    workhorse_elites = [
        c for c in archive_elites
        if c["report"].balance_band == "HEALTHY_TABLE_VIABLE"
        and c["report"].endurance_archetype == "ALL_DAY_WORKHORSE"
    ]
    workhorse_all = [
        c for c in qd_res["all_legal"]
        if c["report"].balance_band == "HEALTHY_TABLE_VIABLE"
        and c["report"].endurance_archetype == "ALL_DAY_WORKHORSE"
    ]
    top_5_workhorse_cands = _select_top_diverse(workhorse_elites, limit=5, diversify_key="chassis_dip")
    if len(top_5_workhorse_cands) < 5:
        seen_ids = {c["genome"].build_id() for c in top_5_workhorse_cands}
        supp = _select_top_diverse(
            [c for c in workhorse_all if c["genome"].build_id() not in seen_ids],
            limit=5 - len(top_5_workhorse_cands),
            diversify_key="chassis_dip",
        )
        top_5_workhorse_cands.extend(supp)
        top_5_workhorse_cands.sort(key=lambda c: (-c["fitness"], -c["report"].normal_day_power_index))

    # 100% Live Z3 + Lean 4 certification for EVERY surviving archive elite (+ any supplemented Top-5)!
    cert_targets: Dict[str, Dict[str, Any]] = {}
    for c in list(archive_elites) + top_5_surprising_cands + top_5_workhorse_cands:
        cert_targets[c["genome"].build_id()] = c
    work_items: List[Tuple[str, BuildSpec]] = [
        (bid, c["spec"]) for bid, c in cert_targets.items()
    ]
    lean_results: Dict[str, Dict[str, Any]] = {}
    if work_items:
        with ProcessPoolExecutor(max_workers=12, initializer=_init_lean_worker) as pool:
            lean_results = dict(pool.map(_run_lean_worker, work_items))

    for bid, c in cert_targets.items():
        lr = lean_results.get(bid, {})
        c["z3_result"] = lr if lr else c["z3_result"]
        c["lean_verified"] = bool(lr.get("lean_kernel_verified"))
        c["lean_message"] = str(lr.get("lean_kernel_message") or "")

    all_z3_verified = len(archive_elites) > 0 and all(
        c["z3_result"].get("status") == "PROVEN_LEGAL" for c in cert_targets.values()
    )
    all_lean_verified = len(archive_elites) > 0 and all(
        c["lean_verified"] is True for c in cert_targets.values()
    )
    if not (all_z3_verified and all_lean_verified):
        failed = [
            (c["genome"].build_id(), c["z3_result"].get("status"), c["lean_verified"], c["lean_message"])
            for c in cert_targets.values()
            if not (c["z3_result"].get("status") == "PROVEN_LEGAL" and c["lean_verified"])
        ]
        raise RuntimeError(f"Lean 4 / Z3 certification failed for archive elites: {failed[:3]}")

    # Cross-Class DNA & Governance Attribution across ALL legal builds
    dna_rows = compute_cross_class_dna_attribution(qd_res["all_legal"], archive_elites)

    top_5_surprising = [_serialize_elite(c) for c in top_5_surprising_cands]
    top_5_workhorses = [_serialize_elite(c) for c in top_5_workhorse_cands]

    qd_healthy = sum(1 for c in archive_elites if c["report"].balance_band == "HEALTHY_TABLE_VIABLE")
    qd_outliers = sum(1 for c in archive_elites if c["report"].balance_band in ("HIGH_OP_BORDERLINE", "COMICALLY_OP_OUTLIER"))
    qd_chassis = sorted({c["genome"].chassis for c in archive_elites})

    elapsed = round(time.perf_counter() - t0, 3)

    return {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "level": level,
        "ruleset": ruleset,
        "seed": seed,
        "budget_per_method": budget,
        "runtime_seconds": elapsed,
        "repair_telemetry": {
            "raw_evaluated": qd_res["raw_evaluated"],
            "initially_legal": qd_res["initially_legal"],
            "initially_illegal": qd_res["initially_illegal"],
            "repaired_to_legal": qd_res["repaired_to_legal"],
            "unrepairable": qd_res["unrepairable"],
            "legal_yield_pct": qd_res["legal_yield_pct"],
            "repair_success_rate_pct": qd_res["repair_success_rate_pct"],
            "repaired_axioms_histogram": qd_res["repaired_axioms_histogram"],
            "raw_unsat_axioms_histogram": qd_res["raw_unsat_axioms_histogram"],
        },
        "ablation_comparison": {
            "blind_random_search": {
                "legal_count": blind_res["legal_count"],
                "rejected_count": blind_res["rejected_count"],
                "legal_yield_pct": blind_res["legal_yield_pct"],
                "archive_cells_filled": blind_res["archive_cells_filled"],
                "distinct_chassis_discovered": blind_res["distinct_chassis_discovered"],
                "distinct_chassis_list": blind_res["distinct_chassis_list"],
                "healthy_viable_count": blind_res["healthy_viable_count"],
                "outlier_discoveries": blind_res["outlier_discoveries"],
                "rejection_axioms_histogram": blind_res["rejection_axioms_histogram"],
            },
            "unsat_repaired_map_elites": {
                "legal_count": qd_res["initially_legal"] + qd_res["repaired_to_legal"],
                "rejected_count": qd_res["unrepairable"],
                "legal_yield_pct": qd_res["legal_yield_pct"],
                "archive_cells_filled": len(archive_elites),
                "distinct_chassis_discovered": len(qd_chassis),
                "distinct_chassis_list": qd_chassis,
                "healthy_viable_count": qd_healthy,
                "outlier_discoveries": qd_outliers,
            },
            "deltas_repaired_minus_blind": {
                "legal_yield_pct_gain": round(qd_res["legal_yield_pct"] - blind_res["legal_yield_pct"], 2),
                "archive_cells_gain": len(archive_elites) - blind_res["archive_cells_filled"],
                "distinct_chassis_gain": len(qd_chassis) - blind_res["distinct_chassis_discovered"],
                "healthy_viable_gain": qd_healthy - blind_res["healthy_viable_count"],
                "outlier_discoveries_gain": qd_outliers - blind_res["outlier_discoveries"],
            },
        },
        "lean_certification": {
            "archive_elites_count": len(archive_elites),
            "z3_proven_legal_count": sum(1 for c in archive_elites if c["z3_result"].get("status") == "PROVEN_LEGAL"),
            "lean_kernel_verified_count": sum(1 for c in archive_elites if c["lean_verified"]),
            "all_elites_z3_verified": all_z3_verified,
            "all_elites_lean_verified": all_lean_verified,
        },
        "cross_class_brokenness_dna": dna_rows,
        "top_5_surprising_discoveries": top_5_surprising,
        "top_5_healthy_all_day_workhorses": top_5_workhorses,
        "map_elites_archive": [_serialize_elite(c) for c in archive_elites],
    }


def _print_summary(payload: Dict[str, Any]) -> None:
    ab = payload["ablation_comparison"]
    b = ab["blind_random_search"]
    q = ab["unsat_repaired_map_elites"]
    rt = payload["repair_telemetry"]
    lc = payload["lean_certification"]

    print(
        f"=== Cross-Class QD Build Illuminator (L{payload['level']} | {payload['ruleset']} | "
        f"seed={payload['seed']} | elapsed={payload['runtime_seconds']:.2f}s) ==="
    )
    print("\n1. Z3 UNSAT-Core Repair Telemetry:")
    print(
        f"   raw_evaluated={rt['raw_evaluated']}, initially_legal={rt['initially_legal']}, "
        f"initially_illegal={rt['initially_illegal']}, repaired_to_legal={rt['repaired_to_legal']}, "
        f"unrepairable={rt['unrepairable']}, repair_success_rate={rt['repair_success_rate_pct']:.1f}%"
    )
    print(f"   repaired_axioms_histogram: {rt['repaired_axioms_histogram']}")

    print("\n2. Head-to-Head Ablation (Blind Random Search vs. UNSAT-Repaired MAP-Elites):")
    print(
        f"   {'Method':<28} | {'Yield%':>6} | {'Cells':>5} | {'Chassis':>7} | {'Healthy':>7} | {'Outliers':>8}"
    )
    print("   " + "-" * 76)
    print(
        f"   {'blind_random_search':<28} | {b['legal_yield_pct']:>6.1f} | {b['archive_cells_filled']:>5} | "
        f"{b['distinct_chassis_discovered']:>7} | {b['healthy_viable_count']:>7} | {b['outlier_discoveries']:>8}"
    )
    print(
        f"   {'unsat_repaired_map_elites':<28} | {q['legal_yield_pct']:>6.1f} | {q['archive_cells_filled']:>5} | "
        f"{q['distinct_chassis_discovered']:>7} | {q['healthy_viable_count']:>7} | {q['outlier_discoveries']:>8}"
    )
    print(
        f"\n3. 100% Live Z3 + Lean 4 Certification: {lc['lean_kernel_verified_count']}/{lc['archive_elites_count']} "
        f"archive elites certified (Z3={lc['all_elites_z3_verified']}, Lean={lc['all_elites_lean_verified']})"
    )

    print("\n4. Top 5 Surprising Cross-Class / Non-Alchemist Discoveries:")
    for i, row in enumerate(payload["top_5_surprising_discoveries"], 1):
        sc = row["scores"]
        g = row["genome"]
        print(
            f"   {i}. {g['chassis']} + {g['dip_module']} ({g['alignment']}) | "
            f"fit={row['fitness']:.2f} | Norm={sc['normal_day_power_index']:.1f}, "
            f"Crawl={sc['grueling_crawl_power_index']:.1f} | {sc['balance_band']} / {sc['endurance_archetype']} | "
            f"Z3={row['z3_status']} Lean={row['lean_kernel_verified']}"
        )

    print("\n5. Top 5 Healthy All-Day Workhorses:")
    for i, row in enumerate(payload["top_5_healthy_all_day_workhorses"], 1):
        sc = row["scores"]
        g = row["genome"]
        print(
            f"   {i}. {g['chassis']} + {g['dip_module']} ({g['alignment']}) | "
            f"fit={row['fitness']:.2f} | Norm={sc['normal_day_power_index']:.1f}, "
            f"Crawl={sc['grueling_crawl_power_index']:.1f} | DPR={row['combat_stats']['expected_dpr_vs_ac']:.1f} | "
            f"Z3={row['z3_status']} Lean={row['lean_kernel_verified']}"
        )

    print("\n6. Cross-Class Brokenness DNA (Top 10):")
    print(
        f"   {'Ability':<34} | {'Elite%':>6} | {'Norm':>5} | {'Crawl':>5} | {'dIdx':>6} | {'Brk%':>5} | {'Trap%':>5} | {'Tier'}"
    )
    print("   " + "-" * 104)
    for r in payload["cross_class_brokenness_dna"][:10]:
        print(
            f"   {r['ability']:<34} | {r['presence_in_elites_pct']:>6.1f} | {r['mean_normal_power_index']:>5.1f} | "
            f"{r['mean_grueling_crawl_index']:>5.1f} | {r['mean_delta_power_index']:>+6.2f} | "
            f"{r['breakout_rate']*100:>5.1f} | {r['trap_rate']*100:>5.1f} | {r['governance_tier']}"
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PF1e Cross-Class QD Build Illuminator")
    parser.add_argument("--level", type=int, default=12, help="Character level (5..18, default 12)")
    parser.add_argument(
        "--ruleset",
        choices=("paizo_1pp", "elephant_in_the_room_2021"),
        default="paizo_1pp",
        help="Ruleset to illuminate",
    )
    parser.add_argument("--budget", type=int, default=180, help="Candidate evaluations per method (default 180)")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default 42)")
    parser.add_argument("--out", type=pathlib.Path, default=OUT_DEFAULT, help="Output JSON path")
    args = parser.parse_args(argv)

    if not (5 <= args.level <= 18):
        raise SystemExit(f"--level must be in 5..18 (got {args.level})")

    payload = run_qd_illumination(
        level=args.level,
        ruleset=args.ruleset,
        budget=args.budget,
        seed=args.seed,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    _print_summary(payload)
    try:
        out_disp = args.out.relative_to(ROOT)
    except ValueError:
        out_disp = args.out
    print(f"\nWrote {out_disp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
