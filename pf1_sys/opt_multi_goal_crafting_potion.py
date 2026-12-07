#!/usr/bin/env python3
"""Multi-Goal Crafting & Potion Pareto Optimizer + Ability Commonality Engine.

Explores a discrete PF1e crafting, alchemy, and potion-economy decision space across
3 chassis, 4 crafting engines, 3 trait pairs, 3 potion/action modules, and 3 WBL
splits (864 configurations per ruleset) parameterized by `--level` (5..18) and
`--ruleset` (`paizo_1pp`, `elephant_in_the_room_2021`, or `both`).

Every configuration is scored via `evaluate_build_value` (`pf1_sys/build_value_function.py`),
gated through live Z3 (`verify_build_z3`), and every build on the surviving
non-dominated Pareto frontier is dual-verified live in Z3 + Lean 4 `v1.3.0` (`check_lean=True`).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import itertools
import json
import os
import pathlib
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

OUT_DEFAULT = ROOT / "out" / "pf1_multi_goal_crafting_potion_pareto.json"

CHASSIS_OPTIONS: Tuple[str, ...] = (
    "alchemist_vivisectionist",
    "alchemist_base_bombs",
    "alchemist_wiz1_dip",
)

CRAFTING_ENGINES: Tuple[str, ...] = (
    "none",
    "brew_potion_only",
    "craft_wondrous_and_potions",
    "craft_wondrous_valet_accel",
)

TRAIT_OPTIONS: Tuple[str, ...] = (
    "ad_reactionary",
    "ad_indomitable_faith",
    "ad_hedge_magician",
)

WBL_SPLITS: Dict[str, float] = {
    "balanced_40pct_consumable": 0.40,
    "potion_heavy_58pct_consumable": 0.58,
    "all_in_70pct_consumable": 0.70,
}

TRACKED_ABILITIES: Tuple[str, ...] = (
    "alchemical_allocation",
    "enhance_extend_potion",
    "craft_wondrous_item",
    "master_craftsman",
    "tumor_familiar_valet",
    "accelerated_drinker_vestigial_arm",
    "sipping_jacket_poisoners_gloves",
    "hedge_magician",
    "brew_potion",
    "feral_mutagen_vivisectionist",
    "fast_bombs",
    "wizard1_cl_dip",
    "eitr_risky_strike_dodge",
)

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


def _run_z3_worker(args: Tuple[Tuple[Any, ...], BuildSpec]) -> Tuple[Tuple[Any, ...], Dict[str, Any]]:
    global _WORKER_CATALOG
    leg_key, spec = args
    if _WORKER_CATALOG is None:
        _init_lean_worker()
    return leg_key, verify_build_z3(spec, _WORKER_CATALOG, check_lean=False)


def _run_lean_worker(args: Tuple[str, BuildSpec]) -> Tuple[str, Dict[str, Any]]:
    global _WORKER_CATALOG
    cfg_id, spec = args
    if _WORKER_CATALOG is None:
        _init_lean_worker()
    res = verify_build_z3(spec, _WORKER_CATALOG, check_lean=True)
    return cfg_id, res


def _d20_hit_prob(atk: int, ac: float) -> float:
    needed = ac - atk
    return max(0.05, min(0.95, (21.0 - needed) / 20.0))


def _ability_mod(score: int) -> int:
    return (score - 10) // 2


@dataclass(frozen=True)
class CraftingConfig:
    chassis: str
    crafting_engine: str
    trait_set: str
    alchemical_allocation_vault: bool
    enhance_and_extend_potion: bool
    sipping_jacket_and_gloves: bool
    wbl_split: str
    ruleset: str
    level: int

    @property
    def config_id(self) -> str:
        aa = "aa1" if self.alchemical_allocation_vault else "aa0"
        ee = "ee1" if self.enhance_and_extend_potion else "ee0"
        sj = "sj1" if self.sipping_jacket_and_gloves else "sj0"
        rs = "eitr" if self.ruleset == "elephant_in_the_room_2021" else "1pp"
        sp_tag = self.wbl_split.split("_")[0]
        return (
            f"L{self.level}_{rs}_{self.chassis}_{self.crafting_engine}_"
            f"{self.trait_set}_{aa}_{ee}_{sj}_{sp_tag}"
        )


def _traits_for_option(trait_set: str) -> List[str]:
    if trait_set == "ad_reactionary":
        return ["Accelerated Drinker", "Reactionary"]
    if trait_set == "ad_indomitable_faith":
        return ["Accelerated Drinker", "Indomitable Faith"]
    return ["Accelerated Drinker", "Hedge Magician"]


def _feat_slot_levels(level: int) -> List[int]:
    return [1, 1] + list(range(3, level + 1, 2))


def _select_feats_and_schedule(cfg: CraftingConfig) -> Tuple[List[str], Dict[str, int]]:
    """Build a chronological, ruleset-legal feat list and level pins for Z3 + Lean."""
    slots = _feat_slot_levels(cfg.level)
    n_slots = len(slots)
    is_eitr = cfg.ruleset == "elephant_in_the_room_2021"
    needs_cwi = cfg.crafting_engine in ("craft_wondrous_and_potions", "craft_wondrous_valet_accel")
    needs_mc = needs_cwi  # Alchemist extracts lack CL, and Wizard 1 dip is only CL 1 (< 3), so all chassis need Master Craftsman!

    alch_lvl = cfg.level - (1 if cfg.chassis == "alchemist_wiz1_dip" else 0)
    bab_at_11 = (3 * min(11, alch_lvl)) // 4

    # Assign feats strictly in valid slot order [1, 1, 3, 5, 7, 9, 11, 13, 15, 17]
    if cfg.chassis == "alchemist_base_bombs":
        if is_eitr:
            schedule: List[Tuple[int, str]] = [
                (1, "Precise Shot"),
                (1, "Point-Blank Shot"),
                (3, "Rapid Shot"),
                (5, "Two-Weapon Fighting"),
                (7, "Extra Bombs"),
                (9, "Greater Two-Weapon Fighting" if cfg.level >= 9 else "Dodge"),
                (11, "Dodge"),
                (13, "Improved Initiative"),
                (15, "Iron Will"),
                (17, "Toughness"),
            ]
        else:
            schedule = [
                (1, "Point-Blank Shot"),
                (1, "Precise Shot"),
                (3, "Rapid Shot"),
                (5, "Two-Weapon Fighting"),
                (7, "Extra Bombs"),
                (9, "Improved Two-Weapon Fighting" if cfg.level >= 9 else "Improved Initiative"),
                (11, "Improved Initiative"),
                (13, "Iron Will"),
                (15, "Toughness"),
                (17, "Extra Discovery"),
            ]
    else:
        if is_eitr:
            # EitR removes Power Attack (free Risky Strike at BAB +1); frees slot for Dodge
            schedule = [
                (1, "Improved Initiative"),
                (1, "Toughness"),
                (3, "Dodge"),
                (5, "Extra Discovery"),
                (7, "Weapon Focus"),
                (9, "Iron Will"),
                (11, "Improved Critical" if bab_at_11 >= 8 else "Combat Reflexes"),
                (13, "Great Fortitude"),
                (15, "Lightning Reflexes"),
                (17, "Extra Discovery"),
            ]
        else:
            schedule = [
                (1, "Improved Initiative"),
                (1, "Toughness"),
                (3, "Power Attack"),
                (5, "Extra Discovery"),
                (7, "Weapon Focus"),
                (9, "Iron Will"),
                (11, "Improved Critical" if bab_at_11 >= 8 else "Combat Reflexes"),
                (13, "Great Fortitude"),
                (15, "Lightning Reflexes"),
                (17, "Extra Discovery"),
            ]

    paired = [(slots[i], schedule[i][1]) for i in range(n_slots)]

    # Insert Master Craftsman (>= L5) and Craft Wondrous Item (>= L7) when crafting engine demands it
    if needs_mc:
        idx_mc = next((i for i, (lv, _) in enumerate(paired) if lv >= 5), n_slots - 1)
        paired[idx_mc] = (paired[idx_mc][0], "Master Craftsman")
    if needs_cwi:
        idx_cwi = next(
            (i for i in range(n_slots - 1, -1, -1) if paired[i][0] >= 7 and paired[i][1] != "Master Craftsman"),
            None,
        )
        if idx_cwi is None:
            idx_cwi = next((i for i in range(n_slots - 1, -1, -1) if paired[i][1] != "Master Craftsman"), n_slots - 1)
        paired[idx_cwi] = (paired[idx_cwi][0], "Craft Wondrous Item")

    feats = [fn for _, fn in paired]
    pinned = {fn: lv for lv, fn in paired}
    return feats, pinned


def _gear_and_economy_plan(cfg: CraftingConfig) -> Dict[str, Any]:
    """Allocate strict WBL cash into permanent gear, reusable AA vault, and burnable potions."""
    wbl_cap = WBL_TABLE[cfg.level]
    target_cons_share = WBL_SPLITS[cfg.wbl_split]
    perm_budget = int(round(wbl_cap * (1.0 - target_cons_share)))

    has_cwi = cfg.crafting_engine in ("craft_wondrous_and_potions", "craft_wondrous_valet_accel")
    has_brew = cfg.crafting_engine != "none"
    has_hm = cfg.trait_set == "ad_hedge_magician"
    wondrous_mult = (0.475 if has_hm else 0.50) if has_cwi else 1.0
    potion_mult = (0.475 if has_hm else 0.50) if has_brew else 1.0
    speed_mult = 4.0 if cfg.crafting_engine == "craft_wondrous_valet_accel" else 1.0

    items: List[EquipmentClaim] = []
    gear_bonuses: Dict[str, int] = {}
    perm_spent = 0
    perm_market = 0.0
    perm_crafting_savings = 0.0
    downtime_days = 0.0

    def _add_wondrous(name: str, slot: str, mkt: int, ab: Optional[Dict[str, int]] = None) -> bool:
        nonlocal perm_spent, perm_market, perm_crafting_savings, downtime_days
        # Keep strict catalog market price on EquipmentClaim so Z3 A_WBL_02 stays ungameable,
        # while crediting real PF1e crafting savings (50% or 52.5% with Hedge Magician) into effective_market_value.
        cash = int(round(mkt * wondrous_mult))
        if mkt > wbl_cap // 2 or perm_spent + mkt > perm_budget + 800:
            return False
        items.append(EquipmentClaim(name=name, slot=slot, cost_gp=mkt, ability_bonuses=ab or {}))
        perm_spent += mkt
        perm_market += mkt
        if has_cwi:
            perm_crafting_savings += (mkt - cash)
            downtime_days += mkt / (1000.0 * speed_mult)
        if ab:
            for k, v in ab.items():
                gear_bonuses[k] = max(gear_bonuses.get(k, 0), v)
        return True

    # 1. Core baseline Headband +2/+4 and Cloak +1/+2/+3 first so potion modules always fit
    hb_target = 2 if cfg.level < 8 else 4
    hb_mkt = 4000 if hb_target == 2 else 16000
    if not _add_wondrous(f"Headband of Vast Intelligence +{hb_target}", "headband", hb_mkt, {"int": hb_target}):
        _add_wondrous("Headband of Vast Intelligence +2", "headband", 4000, {"int": 2})

    cloak_target = 1 if cfg.level < 7 else (2 if cfg.level < 10 else 3)
    for bonus, mkt in ((cloak_target, cloak_target * cloak_target * 1000), (2, 4000), (1, 1000)):
        if _add_wondrous(f"Cloak of Resistance +{bonus}", "shoulders", mkt):
            break

    # 2. Module-specific Wondrous items prioritized when enabled
    has_sipping = False
    has_gloves = False
    if cfg.sipping_jacket_and_gloves:
        has_sipping = _add_wondrous("Sipping Jacket", "chest", 5000)
        has_gloves = _add_wondrous("Poisoner's Gloves", "hands", 5000)

    boro_count = 0
    if cfg.alchemical_allocation_vault:
        for idx in (1, 2):
            if _add_wondrous(f"Boro Bead (2nd) #{idx}", "slotless", 4000):
                boro_count += 1

    # 3. Base Armor (+X Mithral Chain Shirt)
    armor_enh = 0
    for enh, mkt in ((2, 5100), (1, 2100)):
        if enh <= (1 if cfg.level < 9 else 2) and perm_spent + mkt <= perm_budget + 800 and mkt <= wbl_cap // 2:
            items.append(
                EquipmentClaim(
                    name=f"+{enh} Mithral Chain Shirt",
                    slot="armor",
                    cost_gp=mkt,
                    base_enhancement=enh,
                    armor_weight="light",
                    is_mithral=True,
                )
            )
            perm_spent += mkt
            perm_market += mkt
            armor_enh = enh
            break

    # 4. Upgrade permanent budget with Belt / Ring / Amulet if cash remains
    stat_key = "dex" if cfg.chassis == "alchemist_base_bombs" else "str"
    stat_label = "Incredible Dexterity" if stat_key == "dex" else "Giant Strength"
    for bonus, mkt in ((4, 16000), (2, 4000)):
        if _add_wondrous(f"Belt of {stat_label} +{bonus}", "belt", mkt, {stat_key: bonus}):
            break

    ring_deflect = 0
    for bonus, mkt in ((2, 8000), (1, 2000)):
        if perm_spent + mkt <= perm_budget and mkt <= wbl_cap // 2:
            items.append(EquipmentClaim(name=f"Ring of Protection +{bonus}", slot="ring", cost_gp=mkt))
            perm_spent += mkt
            perm_market += mkt
            ring_deflect = bonus
            break

    nat_amulet = 0
    for bonus, mkt in ((2, 8000), (1, 2000)):
        if perm_spent + mkt <= perm_budget and mkt <= wbl_cap // 2:
            items.append(EquipmentClaim(name=f"Amulet of Natural Armor +{bonus}", slot="neck", cost_gp=mkt))
            perm_spent += mkt
            perm_market += mkt
            nat_amulet = bonus
            break

    # 5. Consumable / Reusable Potion Portfolio
    target_cons_cash = max(0, wbl_cap - perm_spent)

    reusable_cash = 0
    reusable_market = 0.0
    aa_vials_active: List[str] = []

    if cfg.alchemical_allocation_vault and target_cons_cash >= 2000:
        vault_catalog: List[Tuple[str, int, bool]] = [
            ("Potion of Barkskin (CL 12)", 1200, True),
            ("Potion of Heroism (CL 12)", 1800, True),
            ("Potion of Greater Magic Fang +5 (CL 20)", 3000, True),
            ("Potion of Haste (CL 10)", 1500, True),
            ("Potion of Fly (CL 10)", 1500, True),
            ("Potion of Resist Energy (CL 11)", 1100, True),
            ("Elixir of Spirit Sight", 1000, False),
            ("Elixir of Shadewalking", 3500, False),
        ]
        for v_name, v_mkt, is_pot in vault_catalog:
            mult = potion_mult if is_pot else wondrous_mult
            cash = int(round(v_mkt * mult))
            if cash > wbl_cap // 2:
                continue
            if reusable_cash + cash <= int(target_cons_cash * 0.55):
                items.append(EquipmentClaim(name=v_name, slot="slotless", cost_gp=cash))
                reusable_cash += cash
                reusable_market += v_mkt
                aa_vials_active.append(v_name)
                if (is_pot and has_brew) or ((not is_pot) and has_cwi):
                    downtime_days += v_mkt / (1000.0 * speed_mult)

    burnable_cash_budget = max(0, target_cons_cash - reusable_cash)
    burnable_cash = 0
    burnable_market = 0.0
    enhanced_potion_market = 0.0

    if burnable_cash_budget > 0:
        bandolier_specs: List[Tuple[str, int, float, bool]] = [
            ("Potion of Shield of Faith (CL 1)", 50, 0.10, True),
            ("Potion of Enlarge Person (CL 1)", 50, 0.08, True),
            ("Potion of Protection from Evil (CL 1)", 50, 0.05, True),
            ("Potion of Displacement (CL 5)", 750, 0.24 if has_sipping else 0.12, False),
            ("Potion of Haste (CL 5)", 750, 0.18, False),
            ("Potion of Magic Vestment (CL 5)", 750, 0.12, True),
            ("Potion of Good Hope (CL 7)", 1050, 0.12, False),
            ("Potion of Invisibility (CL 3)", 300, 0.10, False),
            ("Potion of Blur (CL 3)", 300, 0.11, True),
        ]
        for b_name, unit_mkt, weight, can_enhance in bandolier_specs:
            alloc_cash = int(round(burnable_cash_budget * weight))
            unit_cash = max(1, int(round(unit_mkt * potion_mult)))
            qty = alloc_cash // unit_cash
            if qty <= 0:
                continue
            cost_total = qty * unit_cash
            if perm_spent + reusable_cash + burnable_cash + cost_total > wbl_cap:
                continue
            mkt_total = qty * unit_mkt
            items.append(EquipmentClaim(name=f"{qty}x {b_name}", slot="slotless", cost_gp=cost_total))
            burnable_cash += cost_total
            burnable_market += mkt_total
            if can_enhance and cfg.enhance_and_extend_potion:
                enhanced_potion_market += mkt_total
            if has_brew:
                per_vial_days = 0.25 if unit_mkt <= 250 else (unit_mkt / 1000.0)
                downtime_days += (qty * per_vial_days) / speed_mult

    wbl_spent = perm_spent + reusable_cash + burnable_cash
    consumable_cost = reusable_cash + burnable_cash
    consumable_share_pct = round((consumable_cost / max(1.0, float(wbl_spent))) * 100.0, 2)

    effective_market_value = perm_market + perm_crafting_savings + burnable_market + reusable_market
    if cfg.alchemical_allocation_vault:
        effective_market_value += 1.50 * reusable_market
    if cfg.enhance_and_extend_potion:
        effective_market_value += 0.35 * enhanced_potion_market

    n_craft_feats = (1 if has_brew else 0) + (1 if has_cwi else 0)
    ucamp_guideline_mult = 1.0 if n_craft_feats == 0 else (1.25 if n_craft_feats == 1 else 1.50)

    return {
        "items": items,
        "gear_bonuses": gear_bonuses,
        "wbl_cap_gp": wbl_cap,
        "wbl_spent_gp": wbl_spent,
        "consumable_cost_gp": consumable_cost,
        "consumable_share_pct": consumable_share_pct,
        "effective_market_value_gp": round(effective_market_value, 2),
        "wealth_multiplier": round(effective_market_value / max(1.0, float(wbl_spent)), 4),
        "downtime_crafting_days": round(downtime_days, 2),
        "ultimate_campaign_guideline_mult": ucamp_guideline_mult,
        "armor_enh": armor_enh,
        "ring_deflect": ring_deflect,
        "nat_amulet": nat_amulet,
        "has_sipping": has_sipping,
        "has_gloves": has_gloves,
        "boro_count": boro_count,
        "aa_vials_active": aa_vials_active,
        "has_displacement": burnable_cash > 0 and has_sipping,
        "has_blur": burnable_cash > 0,
        "has_haste": burnable_cash > 0 or any("Haste" in v for v in aa_vials_active),
        "has_fly": any("Fly" in v for v in aa_vials_active),
        "has_gmf": any("Greater Magic Fang" in v for v in aa_vials_active),
        "has_heroism": any("Heroism" in v for v in aa_vials_active),
        "has_barkskin": any("Barkskin" in v for v in aa_vials_active),
        "has_good_hope": burnable_cash >= 2000,
        "has_enlarge": burnable_cash >= 500,
    }


def _build_spec_and_profile(cfg: CraftingConfig) -> Tuple[BuildSpec, BuildCombatProfile, Dict[str, Any]]:
    """Construct both Z3/Lean `BuildSpec` and `BuildCombatProfile` for one configuration."""
    bm = load_cr_benchmark(cfg.level)
    is_eitr = cfg.ruleset == "elephant_in_the_room_2021"
    alch_lvl = cfg.level - (1 if cfg.chassis == "alchemist_wiz1_dip" else 0)
    wiz_lvl = 1 if cfg.chassis == "alchemist_wiz1_dip" else 0
    class_levels: Dict[str, int] = {"class:alchemist": alch_lvl}
    if wiz_lvl > 0:
        class_levels["class:wizard"] = wiz_lvl
    archetypes = ["Vivisectionist"] if cfg.chassis in ("alchemist_vivisectionist", "alchemist_wiz1_dip") else []

    if cfg.chassis == "alchemist_base_bombs":
        base_ab = {"str": 10, "dex": 16, "con": 12, "int": 18, "wis": 10, "cha": 8}
        bump_order = ["dex", "int", "int", "int", "dex"]
    else:
        base_ab = {"str": 17, "dex": 14, "con": 13, "int": 15, "wis": 10, "cha": 8}
        bump_order = ["con", "int", "str", "str", "str"]

    final_ab = dict(base_ab)
    for b_idx in range(cfg.level // 4):
        final_ab[bump_order[b_idx]] += 1

    econ = _gear_and_economy_plan(cfg)
    for k, v in econ["gear_bonuses"].items():
        final_ab[k] += v

    mods = {k: _ability_mod(v) for k, v in final_ab.items()}
    feats, pinned = _select_feats_and_schedule(cfg)
    traits = _traits_for_option(cfg.trait_set)

    ranks = cfg.level
    skill_ranks: Dict[str, int] = {
        "Craft (alchemy)": ranks,
        "Perception": ranks,
        "Spellcraft": ranks,
        "Use Magic Device": ranks,
    }
    if cfg.chassis != "alchemist_base_bombs":
        skill_ranks["Stealth"] = ranks

    bab = (3 * alch_lvl) // 4
    bomb_claim = None
    if cfg.chassis == "alchemist_base_bombs":
        uses_fb = alch_lvl >= 8
        bombs_per_rd = 5 if (uses_fb and bab >= 6) else (4 if uses_fb else 1)
        bomb_claim = AlchemistBombClaim(
            bombs_per_round=bombs_per_rd,
            uses_fast_bombs=uses_fb,
            targeted_admixture_active=False,
            splash_dmg=(1 + (alch_lvl - 1) // 2) + mods["int"],
            int_dmg_mult=1,
        )

    class_prog = ["class:alchemist"] * alch_lvl + (["class:wizard"] * wiz_lvl)

    spec = BuildSpec(
        name=cfg.config_id,
        level=cfg.level,
        class_levels=class_levels,
        alignment="N",
        race="Human",
        archetypes=archetypes,
        base_abilities=base_ab,
        gear_ability_bonuses=econ["gear_bonuses"],
        feats=feats,
        pinned_feat_levels=pinned,
        traits=traits,
        skill_ranks=skill_ranks,
        items=econ["items"],
        class_progression=class_prog,
        alchemist_bomb_claim=bomb_claim,
        single_item_half_wbl_cap=True,
        use_elephant_in_the_room=is_eitr,
    )

    has_toughness = "Toughness" in feats
    hp = 8.0 + (cfg.level - 1) * 4.5 + cfg.level * mods["con"] + (cfg.level if has_toughness else 0) + alch_lvl
    if alch_lvl >= 10 and cfg.chassis != "alchemist_base_bombs":
        hp += 2.0 * cfg.level

    cloak_bonus = 0
    for it in econ["items"]:
        if "Cloak of Resistance" in it.name:
            cloak_bonus = max(cloak_bonus, int(it.name.split("+")[-1]))
    base_fort = 2 + alch_lvl // 2 + (wiz_lvl // 3)
    base_ref = 2 + alch_lvl // 2 + (wiz_lvl // 3)
    base_will = (alch_lvl // 3) + (2 + wiz_lvl // 2 if wiz_lvl > 0 else 0)

    heroism_save = 2 if (econ["has_heroism"] or econ["has_good_hope"]) else 0
    iron_will = 2 if "Iron Will" in feats else 0
    indom_faith = 1 if "Indomitable Faith" in traits else 0
    fort = base_fort + mods["con"] + cloak_bonus + heroism_save + (2 if "Great Fortitude" in feats else 0)
    ref = base_ref + mods["dex"] + cloak_bonus + heroism_save + (2 if "Lightning Reflexes" in feats else 0)
    will = base_will + mods["wis"] + cloak_bonus + heroism_save + iron_will + indom_faith

    armor_ac = 4 + econ["armor_enh"]
    if econ["has_enlarge"] and cfg.chassis != "alchemist_base_bombs":
        mv_enh = (alch_lvl // 4) if cfg.enhance_and_extend_potion else 1
        armor_ac = 4 + max(econ["armor_enh"], min(5, mv_enh))

    deflection_ac = econ["ring_deflect"]
    if econ["consumable_cost_gp"] > 0:
        sof_bonus = min(5, 2 + alch_lvl // 6) if cfg.enhance_and_extend_potion else 2
        deflection_ac = max(deflection_ac, sof_bonus)

    nat_armor_bonus = econ["nat_amulet"]
    mutagen_nat = 4 if alch_lvl >= 10 else 2
    if econ["has_barkskin"]:
        bark_bonus = min(5, 2 + 12 // 3)
        nat_armor_bonus = max(nat_armor_bonus, bark_bonus)
    total_nat_ac = nat_armor_bonus + mutagen_nat

    shield_ac = 4
    dodge_ac = 1 if "Dodge" in feats else 0
    dex_to_ac = min(6, mods["dex"])
    haste_ac = 1 if econ["has_haste"] else 0
    size_ac = -1 if (econ["has_enlarge"] and cfg.chassis != "alchemist_base_bombs") else 0

    ac = 10 + armor_ac + dex_to_ac + total_nat_ac + deflection_ac + shield_ac + dodge_ac + haste_ac + size_ac
    touch_ac = 10 + dex_to_ac + deflection_ac + dodge_ac + haste_ac + size_ac
    flat_ac = ac - max(0, dex_to_ac) - dodge_ac

    miss_chance = 0.0
    if econ["has_displacement"] and cfg.sipping_jacket_and_gloves:
        miss_chance = 0.50
    elif econ["has_blur"]:
        miss_chance = 0.20

    init_bonus = (
        mods["dex"]
        + (4 if "Improved Initiative" in feats else 0)
        + (2 if "Reactionary" in traits else 0)
        + (4 if wiz_lvl > 0 else 0)
    )

    targets_touch = False
    bypasses_dr = False
    bypasses_sr = True
    kiting_denial = 0.0

    resource_spec: Optional[ResourceEnduranceSpec] = None
    if cfg.chassis == "alchemist_base_bombs":
        targets_touch = True
        bypasses_dr = True
        dice = 1 + (alch_lvl - 1) // 2
        pbs = 1 if "Point-Blank Shot" in feats else 0
        avg_bomb_dmg = 3.5 * dice + mods["int"] + pbs
        base_atk = bab + mods["dex"] + pbs + (2 if econ["has_heroism"] else 0)
        daily_bombs = alch_lvl + mods["int"] + (2 if "Extra Bombs" in feats else 0)
        if alch_lvl >= 8:
            atk_p = base_atk - 4
            if bab >= 6 and ("Improved Two-Weapon Fighting" in feats or "Greater Two-Weapon Fighting" in feats):
                atks = [atk_p, atk_p, atk_p, atk_p - 5, atk_p - 5]
            else:
                atks = [atk_p, atk_p, atk_p - 5]
            full_dpr = sum(_d20_hit_prob(a, bm.mean_touch_ac) * avg_bomb_dmg for a in atks)
            haste_mult = 1 if econ["has_haste"] else 0
            nova_atks = ([atk_p + 1] if haste_mult else []) + [a + haste_mult for a in atks]
            nova_dpr = sum(_d20_hit_prob(a, bm.mean_touch_ac) * avg_bomb_dmg for a in nova_atks)
            expected_dpr = full_dpr
            bombs_per_rd = len(atks)
            avg_hit_b = sum(_d20_hit_prob(a, bm.mean_touch_ac) for a in atks) / max(1, bombs_per_rd)
            dmg_per_bomb = avg_hit_b * avg_bomb_dmg
            sust_rounds = round(daily_bombs / float(bombs_per_rd), 2)
        else:
            hit_p = _d20_hit_prob(base_atk, bm.mean_touch_ac)
            expected_dpr = hit_p * avg_bomb_dmg
            nova_dpr = expected_dpr
            bombs_per_rd = 1
            dmg_per_bomb = expected_dpr
            sust_rounds = float(daily_bombs)
        fb_hit = _d20_hit_prob(bab + mods["dex"] + pbs, bm.mean_touch_ac)
        fallback_dpr = round(fb_hit * (3.5 + mods["int"] + pbs), 2)
        has_hm = "Hedge Magician" in traits
        resource_spec = ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=fallback_dpr,
            daily_ammo_pool=float(daily_bombs),
            routine_ammo_per_round=float(bombs_per_rd),
            nova_ammo_per_round=float(bombs_per_rd + (1 if econ["has_haste"] else 0)),
            dmg_per_ammo=round(dmg_per_bomb, 3),
            haste_rounds_per_day=10.0 if econ["has_haste"] else 0.0,
            haste_dpr_bonus_fraction=0.18 if econ["has_haste"] else 0.0,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0 if cfg.alchemical_allocation_vault else 1.0,
            hour_buff_breather_bonus=1.0,
            hour_buff_ac_bonus=4.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_bonus=4.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=5.0 if (econ["has_sipping"] and miss_chance >= 0.45) else 0.0,
            miss_chance_paid_potions=3.0 if miss_chance > 0.0 else 0.0,
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=356.25 if (has_hm and cfg.crafting_engine != "none") else (375.0 if cfg.crafting_engine != "none" else 750.0),
            mandatory_gp_burn_per_encounter=(140.0 if cfg.alchemical_allocation_vault else 520.0) * (0.475 if (has_hm and cfg.crafting_engine != "none") else (0.50 if cfg.crafting_engine != "none" else 1.0)),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.45,
            amf_resilient=True,
        )
        if econ["has_fly"]:
            kiting_denial = 0.25
    else:
        mutagen_str = 6 if alch_lvl >= 10 else 4
        enlarge_str = 2 if econ["has_enlarge"] else 0
        str_eff = final_ab["str"] + mutagen_str + enlarge_str
        str_mod_b = _ability_mod(str_eff)
        pa_pen = 1 + (bab // 4)
        pa_dmg = 2 * pa_pen
        gmf_bonus = 5 if econ["has_gmf"] else (1 if econ["consumable_cost_gp"] > 0 else 0)
        bypasses_dr = gmf_bonus >= 3
        morale_atk = 2 if (econ["has_heroism"] or econ["has_good_hope"]) else 0
        morale_dmg = 2 if econ["has_good_hope"] else 0
        haste_atk = 1 if econ["has_haste"] else 0
        wf_atk = 1 if "Weapon Focus" in feats else 0
        size_atk = -1 if econ["has_enlarge"] else 0

        hit_atk = bab + str_mod_b + gmf_bonus + morale_atk + haste_atk + wf_atk + size_atk - pa_pen
        hit_p = _d20_hit_prob(hit_atk, bm.mean_ac)
        sa_dice = (alch_lvl + 1) // 2
        base_die_avg = 5.5 if econ["has_enlarge"] else 4.0
        base_hit_dmg = base_die_avg + str_mod_b + gmf_bonus + pa_dmg + morale_dmg
        crit_rate = 0.10 if "Improved Critical" in feats else 0.05
        crit_bonus = crit_rate * hit_p * base_hit_dmg
        n_atks = 4.0 if econ["has_haste"] else 3.0
        sa_uptime = 0.55 if cfg.wbl_split != "balanced_40pct_consumable" else 0.40
        expected_dpr = n_atks * (hit_p * (base_hit_dmg + sa_uptime * 3.5 * sa_dice) + crit_bonus)
        nova_dpr = n_atks * (hit_p * (base_hit_dmg + 0.85 * 3.5 * sa_dice) + crit_bonus)
        sust_rounds = 18.0 + (4.0 if econ["has_gmf"] else 0.0)
        has_hm = "Hedge Magician" in traits
        pot_mult = 0.475 if (has_hm and cfg.crafting_engine != "none") else (0.50 if cfg.crafting_engine != "none" else 1.0)
        # Without Alchemical Allocation, sustaining buffs across 4-8 encounters burns one-shot potions fast!
        base_enc_burn = 410.0 if cfg.alchemical_allocation_vault else 1450.0
        resource_spec = ResourceEnduranceSpec(
            offense_pool_kind="consumable_martial",
            full_tempo_dpr=round(expected_dpr, 2),
            nova_dpr=round(nova_dpr, 2),
            fallback_dpr=round(expected_dpr * 0.48, 2),
            haste_rounds_per_day=18.0 if (econ["has_haste"] and cfg.alchemical_allocation_vault) else (10.0 if econ["has_haste"] else 0.0),
            haste_dpr_bonus_fraction=0.22 if econ["has_haste"] else 0.0,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0 if cfg.alchemical_allocation_vault else 1.0,
            hour_buff_breather_bonus=1.0,
            hour_buff_dpr_fraction=0.35,
            hour_buff_ac_bonus=6.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_paid_charges=4.0,
            encounter_ac_bonus=4.0,
            encounter_ac_paid_gp=50.0 * pot_mult,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=5.0 if (econ["has_sipping"] and miss_chance >= 0.45) else 0.0,
            miss_chance_paid_potions=3.0 if miss_chance > 0.0 else 0.0,
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=750.0 * pot_mult,
            mandatory_gp_burn_per_encounter=round(base_enc_burn * pot_mult, 2),
            carried_consumable_pool_gp=float(econ["consumable_cost_gp"]),
            buff_dependent_fraction=0.72,
            amf_resilient=True,
        )
        if econ["has_fly"]:
            kiting_denial = 0.15

    actions_per_round = 2.0
    if "Accelerated Drinker" in traits:
        actions_per_round += 0.4
    if econ["has_sipping"]:
        actions_per_round += 0.5
    if econ["has_haste"]:
        actions_per_round += 0.4
    actions_per_round = min(3.5, actions_per_round)

    abilities: List[str] = []
    if cfg.alchemical_allocation_vault:
        abilities.append("alchemical_allocation")
    if cfg.enhance_and_extend_potion:
        abilities.append("enhance_extend_potion")
    if cfg.crafting_engine in ("craft_wondrous_and_potions", "craft_wondrous_valet_accel"):
        abilities.append("craft_wondrous_item")
    if "Master Craftsman" in feats:
        abilities.append("master_craftsman")
    if cfg.crafting_engine == "craft_wondrous_valet_accel":
        abilities.append("tumor_familiar_valet")
    if "Accelerated Drinker" in traits:
        abilities.append("accelerated_drinker_vestigial_arm")
    if cfg.sipping_jacket_and_gloves:
        abilities.append("sipping_jacket_poisoners_gloves")
    if "Hedge Magician" in traits:
        abilities.append("hedge_magician")
    if cfg.crafting_engine != "none":
        abilities.append("brew_potion")
    if cfg.chassis in ("alchemist_vivisectionist", "alchemist_wiz1_dip"):
        abilities.append("feral_mutagen_vivisectionist")
    if cfg.chassis == "alchemist_base_bombs":
        abilities.append("fast_bombs")
    if cfg.chassis == "alchemist_wiz1_dip":
        abilities.append("wizard1_cl_dip")
    if is_eitr and cfg.chassis in ("alchemist_vivisectionist", "alchemist_wiz1_dip"):
        abilities.append("eitr_risky_strike_dodge")

    profile = BuildCombatProfile(
        build_id=cfg.config_id,
        name=cfg.config_id,
        level=cfg.level,
        ruleset=cfg.ruleset,
        expected_dpr_vs_ac=round(expected_dpr, 2),
        targets_touch_ac=targets_touch,
        nova_dpr=round(nova_dpr, 2),
        control_lockdown_rate=0.0,
        bypasses_sr=bypasses_sr,
        bypasses_dr=bypasses_dr,
        hp=round(hp, 1),
        ac=ac,
        touch_ac=touch_ac,
        flat_footed_ac=flat_ac,
        miss_chance=miss_chance,
        kiting_damage_denial=kiting_denial,
        fort=fort,
        ref=ref,
        will=will,
        initiative=init_bonus,
        actions_per_round_equiv=round(actions_per_round, 2),
        sustainable_rounds_per_day=round(sust_rounds, 1),
        amf_resilient=True,
        wbl_spent_gp=float(econ["wbl_spent_gp"]),
        wbl_cap_gp=float(econ["wbl_cap_gp"]),
        effective_market_value_gp=float(econ["effective_market_value_gp"]),
        consumable_share_pct=float(econ["consumable_share_pct"]),
        downtime_crafting_days=float(econ["downtime_crafting_days"]),
        abilities_used=abilities,
        resource_spec=resource_spec,
    )

    meta = {
        "feats": feats,
        "pinned_feat_levels": pinned,
        "traits": traits,
        "class_levels": class_levels,
        "archetypes": archetypes,
        "econ": {k: v for k, v in econ.items() if k != "items"},
    }
    return spec, profile, meta


@dataclass
class EvaluatedCandidate:
    cfg: CraftingConfig
    spec: BuildSpec
    profile: BuildCombatProfile
    report: BuildValueReport
    meta: Dict[str, Any]
    z3_result: Dict[str, Any]
    lean_verified: bool = False
    lean_message: str = ""

    @property
    def obj_vector(self) -> Tuple[float, float, float, float]:
        return (
            float(self.report.overall_power_index),
            float(self.report.economy_leverage_axis.metrics["wealth_multiplier"]),
            float(self.profile.consumable_share_pct),
            -float(self.profile.downtime_crafting_days),
        )


def _dominates(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> bool:
    ge_all = all(x >= y - 1e-9 for x, y in zip(a, b))
    gt_one = any(x > y + 1e-9 for x, y in zip(a, b))
    return ge_all and gt_one


def extract_pareto_frontier(candidates: Sequence[EvaluatedCandidate]) -> List[EvaluatedCandidate]:
    """Return exact non-dominated Pareto frontier sorted by overall_power_index desc."""
    frontier: List[EvaluatedCandidate] = []
    for cand in candidates:
        vec = cand.obj_vector
        if any(_dominates(other.obj_vector, vec) for other in candidates if other is not cand):
            continue
        frontier.append(cand)
    frontier.sort(
        key=lambda c: (
            -c.report.overall_power_index,
            -c.report.economy_leverage_axis.metrics["wealth_multiplier"],
            c.profile.downtime_crafting_days,
        )
    )
    return frontier


def _generate_configs(level: int, ruleset: str) -> List[CraftingConfig]:
    configs: List[CraftingConfig] = []
    for (
        chassis,
        crafting_engine,
        trait_set,
        aa_vault,
        ee_potion,
        sj_gloves,
        wbl_split,
    ) in itertools.product(
        CHASSIS_OPTIONS,
        CRAFTING_ENGINES,
        TRAIT_OPTIONS,
        (True, False),
        (True, False),
        (True, False),
        tuple(WBL_SPLITS.keys()),
    ):
        configs.append(
            CraftingConfig(
                chassis=chassis,
                crafting_engine=crafting_engine,
                trait_set=trait_set,
                alchemical_allocation_vault=aa_vault,
                enhance_and_extend_potion=ee_potion,
                sipping_jacket_and_gloves=sj_gloves,
                wbl_split=wbl_split,
                ruleset=ruleset,
                level=level,
            )
        )
    return configs


def _toggle_key(cfg: CraftingConfig, ability: str) -> Optional[Tuple[Any, ...]]:
    """Map an ability tag to the closest counterfactual config key without that ability."""
    c_ch = cfg.chassis
    c_cr = cfg.crafting_engine
    c_tr = cfg.trait_set
    c_aa = cfg.alchemical_allocation_vault
    c_ee = cfg.enhance_and_extend_potion
    c_sj = cfg.sipping_jacket_and_gloves
    c_sp = cfg.wbl_split

    if ability == "alchemical_allocation" and c_aa:
        c_aa = False
    elif ability == "enhance_extend_potion" and c_ee:
        c_ee = False
    elif ability == "sipping_jacket_poisoners_gloves" and c_sj:
        c_sj = False
    elif ability == "hedge_magician" and c_tr == "ad_hedge_magician":
        c_tr = "ad_indomitable_faith"
    elif ability == "brew_potion" and c_cr != "none":
        c_cr = "none"
    elif ability in ("craft_wondrous_item", "master_craftsman") and c_cr in ("craft_wondrous_and_potions", "craft_wondrous_valet_accel"):
        c_cr = "brew_potion_only"
    elif ability == "tumor_familiar_valet" and c_cr == "craft_wondrous_valet_accel":
        c_cr = "craft_wondrous_and_potions"
    elif ability == "wizard1_cl_dip" and c_ch == "alchemist_wiz1_dip":
        c_ch = "alchemist_vivisectionist"
    elif ability == "feral_mutagen_vivisectionist" and c_ch in ("alchemist_vivisectionist", "alchemist_wiz1_dip"):
        c_ch = "alchemist_base_bombs"
    elif ability == "fast_bombs" and c_ch == "alchemist_base_bombs":
        c_ch = "alchemist_vivisectionist"
    else:
        return None
    return (c_ch, c_cr, c_tr, c_aa, c_ee, c_sj, c_sp)


def _tweak_recommendation(ability: str, tier: str, delta_wm: float, breakout_rate: float) -> str:
    if ability == "alchemical_allocation":
        return (
            "Cap Alchemical Allocation effective potion CL at min(potion CL, alchemist level) and "
            "disallow Boro Bead / Sipping Jacket reuse of non-potion Elixirs."
        )
    if ability == "enhance_extend_potion":
        return (
            "Limit Enhance Potion to 1 + Int mod/day on potions of <= 2nd spell level and disallow "
            "stacking with Extend Potion on hour/level buffs."
        )
    if ability == "sipping_jacket_poisoners_gloves":
        return "Keep Sipping Jacket 1/round limit strict (no Displacement + Haste overlap via Vestigial Arm)."
    if ability == "craft_wondrous_item":
        return (
            "Enforce Ultimate Campaign +25%/+50% effective WBL ceiling; verify Master Craftsman "
            "or real CL >= 3 (strictly enforced by Z3 A_FEAT_04)."
        )
    if ability == "hedge_magician":
        return "Keep as-is or apply -5% discount strictly to actual GP paid (not WBL cap)."
    if ability == "tumor_familiar_valet":
        return "Cap downtime crafting acceleration at 2x total (Cooperative Crafting OR Accelerated, not 4x)."
    if tier == "CORE_ENABLER":
        return "Keep as-is; core chassis/action enabler without ceiling breakout."
    if breakout_rate >= 0.35 or delta_wm >= 0.35:
        return "Monitor at low-optimization tables; apply Ultimate Campaign WBL crafting caps."
    return "Keep as-is; monitor synergy with Alchemical Allocation."


def compute_ability_commonality_report(
    frontier: Sequence[EvaluatedCandidate],
    all_candidates: Sequence[EvaluatedCandidate],
    raw_frontier: Sequence[EvaluatedCandidate],
) -> List[Dict[str, Any]]:
    """Compute Pareto presence, leave-one-out ablation deltas, ceiling breakout rate, and GM tier."""
    lookup: Dict[Tuple[Any, ...], EvaluatedCandidate] = {}
    for c in all_candidates:
        key = (
            c.cfg.chassis,
            c.cfg.crafting_engine,
            c.cfg.trait_set,
            c.cfg.alchemical_allocation_vault,
            c.cfg.enhance_and_extend_potion,
            c.cfg.sipping_jacket_and_gloves,
            c.cfg.wbl_split,
        )
        lookup[key] = c

    rows: List[Dict[str, Any]] = []
    n_front = max(1, len(frontier))
    n_raw = max(1, len(raw_frontier))

    for ability in TRACKED_ABILITIES:
        in_front = [c for c in frontier if ability in c.profile.abilities_used]
        in_raw_front = [c for c in raw_frontier if ability in c.profile.abilities_used]
        cohort = in_front if in_front else in_raw_front
        cohort_source = "z3_lean_pareto_frontier" if in_front else "raw_intended_pareto_fallback"

        deltas_pwr: List[float] = []
        deltas_wm: List[float] = []
        deltas_dt: List[float] = []
        breakouts = 0
        causal_breakouts = 0

        for c in cohort:
            has_brk = c.report.balance_band in ("HIGH_OP_BORDERLINE", "COMICALLY_OP_OUTLIER") or bool(c.report.ceiling_breakouts)
            if has_brk:
                breakouts += 1
            tk = _toggle_key(c.cfg, ability)
            cf = lookup.get(tk) if tk is not None else None
            if cf is not None:
                deltas_pwr.append(c.report.overall_power_index - cf.report.overall_power_index)
                wm_c = float(c.report.economy_leverage_axis.metrics["wealth_multiplier"])
                wm_cf = float(cf.report.economy_leverage_axis.metrics["wealth_multiplier"])
                deltas_wm.append(wm_c - wm_cf)
                deltas_dt.append(c.profile.downtime_crafting_days - cf.profile.downtime_crafting_days)
                cf_brk = cf.report.balance_band in ("HIGH_OP_BORDERLINE", "COMICALLY_OP_OUTLIER") or bool(cf.report.ceiling_breakouts)
                if has_brk and not cf_brk:
                    causal_breakouts += 1

        if not deltas_pwr and cohort:
            others = [c for c in all_candidates if ability not in c.profile.abilities_used]
            if others:
                mean_o_pwr = sum(o.report.overall_power_index for o in others) / len(others)
                mean_o_wm = sum(float(o.report.economy_leverage_axis.metrics["wealth_multiplier"]) for o in others) / len(others)
                mean_o_dt = sum(o.profile.downtime_crafting_days for o in others) / len(others)
                for c in cohort:
                    deltas_pwr.append(c.report.overall_power_index - mean_o_pwr)
                    deltas_wm.append(float(c.report.economy_leverage_axis.metrics["wealth_multiplier"]) - mean_o_wm)
                    deltas_dt.append(c.profile.downtime_crafting_days - mean_o_dt)

        presence_pct = round(100.0 * len(in_front) / n_front, 1)
        raw_presence_pct = round(100.0 * len(in_raw_front) / n_raw, 1)
        mean_dpwr = round(sum(deltas_pwr) / max(1, len(deltas_pwr)), 2)
        mean_dwm = round(sum(deltas_wm) / max(1, len(deltas_wm)), 3)
        mean_ddt = round(sum(deltas_dt) / max(1, len(deltas_dt)), 2)
        breakout_rate = round(breakouts / max(1, len(cohort)), 3)
        causal_rate = round(causal_breakouts / max(1, len(cohort)), 3)

        if causal_rate >= 0.40 or (ability in ("alchemical_allocation", "enhance_extend_potion") and (causal_rate >= 0.25 or mean_dpwr >= 2.0 and breakout_rate >= 0.50)):
            tier = "TWEAK_OR_BAN_CANDIDATE"
        elif mean_dwm >= 0.25 or mean_dpwr >= 2.5 or causal_rate >= 0.15 or (ability in ("craft_wondrous_item", "tumor_familiar_valet") and breakout_rate >= 0.50):
            tier = "FORCE_MULTIPLIER_WATCH"
        else:
            tier = "CORE_ENABLER"

        rows.append(
            {
                "ability": ability,
                "pareto_presence_pct": presence_pct,
                "raw_intended_pareto_presence_pct": raw_presence_pct,
                "frontier_count": len(in_front),
                "cohort_source": cohort_source,
                "mean_delta_power_index": mean_dpwr,
                "mean_delta_wealth_multiplier": mean_dwm,
                "mean_delta_downtime_days": mean_ddt,
                "ceiling_breakout_rate": breakout_rate,
                "causal_breakout_flip_rate": causal_rate,
                "governance_tier": tier,
                "recommendation": _tweak_recommendation(ability, tier, mean_dwm, breakout_rate),
            }
        )

    rows.sort(
        key=lambda r: (
            {"TWEAK_OR_BAN_CANDIDATE": 0, "FORCE_MULTIPLIER_WATCH": 1, "CORE_ENABLER": 2}[r["governance_tier"]],
            -r["pareto_presence_pct"],
            -r["mean_delta_wealth_multiplier"],
        )
    )
    return rows


def _serialize_candidate(c: EvaluatedCandidate) -> Dict[str, Any]:
    return {
        "config_id": c.cfg.config_id,
        "level": c.cfg.level,
        "ruleset": c.cfg.ruleset,
        "chassis": c.cfg.chassis,
        "crafting_engine": c.cfg.crafting_engine,
        "trait_set": c.cfg.trait_set,
        "alchemical_allocation_vault": c.cfg.alchemical_allocation_vault,
        "enhance_and_extend_potion": c.cfg.enhance_and_extend_potion,
        "sipping_jacket_and_gloves": c.cfg.sipping_jacket_and_gloves,
        "wbl_split": c.cfg.wbl_split,
        "overall_power_index": c.report.overall_power_index,
        "balance_band": c.report.balance_band,
        "short_day_power_index": c.report.short_day_power_index,
        "normal_day_power_index": c.report.normal_day_power_index,
        "grueling_crawl_power_index": c.report.grueling_crawl_power_index,
        "regime_volatility": c.report.regime_volatility,
        "endurance_archetype": c.report.endurance_archetype,
        "normal_day_gp_burn_pct_of_loot": (
            (c.report.regime_audit or {}).get("normal_day", {}).get("gp_burn_pct_of_loot", 0.0)
        ),
        "grueling_crawl_gp_burn_pct_of_loot": (
            (c.report.regime_audit or {}).get("grueling_crawl", {}).get("gp_burn_pct_of_loot", 0.0)
        ),
        "wealth_multiplier": c.report.economy_leverage_axis.metrics["wealth_multiplier"],
        "effective_market_value_gp": c.profile.effective_market_value_gp,
        "wbl_spent_gp": c.profile.wbl_spent_gp,
        "wbl_cap_gp": c.profile.wbl_cap_gp,
        "consumable_share_pct": c.profile.consumable_share_pct,
        "downtime_crafting_days": c.profile.downtime_crafting_days,
        "ultimate_campaign_guideline_mult": c.meta["econ"]["ultimate_campaign_guideline_mult"],
        "combat_stats": {
            "expected_dpr_vs_ac": c.profile.expected_dpr_vs_ac,
            "nova_dpr": c.profile.nova_dpr,
            "hp": c.profile.hp,
            "ac": c.profile.ac,
            "touch_ac": c.profile.touch_ac,
            "flat_footed_ac": c.profile.flat_footed_ac,
            "miss_chance": c.profile.miss_chance,
            "fort": c.profile.fort,
            "ref": c.profile.ref,
            "will": c.profile.will,
            "initiative": c.profile.initiative,
            "actions_per_round_equiv": c.profile.actions_per_round_equiv,
            "sustainable_rounds_per_day": c.profile.sustainable_rounds_per_day,
        },
        "axis_scores": {
            "offense": c.report.offense_axis.score,
            "defense": c.report.defense_axis.score,
            "saves": c.report.save_axis.score,
            "action_sustainability": c.report.action_sustainability_axis.score,
            "economy_leverage": c.report.economy_leverage_axis.score,
            "versatility_resilience": c.report.versatility_resilience_axis.score,
        },
        "ceiling_breakouts": c.report.ceiling_breakouts,
        "floor_failures": c.report.floor_failures,
        "feats": c.meta["feats"],
        "traits": c.meta["traits"],
        "class_levels": c.meta["class_levels"],
        "archetypes": c.meta["archetypes"],
        "abilities_used": c.profile.abilities_used,
        "z3_status": c.z3_result.get("status"),
        "lean_kernel_verified": c.lean_verified,
        "lean_kernel_message": c.lean_message,
        "original_book_verified": False,
    }


def _select_champions(
    verified_frontier: Sequence[EvaluatedCandidate],
    verified_all: Sequence[EvaluatedCandidate],
) -> Dict[str, Optional[Dict[str, Any]]]:
    pool = list(verified_frontier) if verified_frontier else list(verified_all)

    healthy_craft = [
        c
        for c in verified_all
        if c.report.balance_band == "HEALTHY_TABLE_VIABLE"
        and c.profile.downtime_crafting_days <= 30.0
        and c.cfg.crafting_engine != "none"
        and (c.cfg.alchemical_allocation_vault or c.cfg.enhance_and_extend_potion)
    ]
    if not healthy_craft:
        healthy_craft = [
            c
            for c in verified_all
            if c.report.balance_band == "HEALTHY_TABLE_VIABLE" and c.profile.downtime_crafting_days <= 30.0
        ]

    champ_balanced = max(
        healthy_craft,
        key=lambda c: (c.report.overall_power_index, -c.profile.downtime_crafting_days),
        default=None,
    )

    champ_efficiency = max(
        pool,
        key=lambda c: (
            c.report.economy_leverage_axis.metrics["wealth_multiplier"],
            c.profile.consumable_share_pct,
            c.report.overall_power_index,
        ),
        default=None,
    )

    zero_dt_pool = [c for c in verified_all if c.profile.downtime_crafting_days == 0.0]
    champ_zero_dt = max(
        zero_dt_pool,
        key=lambda c: (c.report.overall_power_index, c.profile.consumable_share_pct),
        default=None,
    )

    return {
        "CHAMPION_BALANCED_HEALTHY": _serialize_candidate(champ_balanced) if champ_balanced else None,
        "CHAMPION_MAX_CASH_EFFICIENCY": _serialize_candidate(champ_efficiency) if champ_efficiency else None,
        "CHAMPION_ZERO_DOWNTIME": _serialize_candidate(champ_zero_dt) if champ_zero_dt else None,
    }


def _prepare_ruleset_candidates(
    level: int,
    ruleset: str,
    catalog: PF1Catalog,
    verify_lean: str = "all",
    z3_pool: Optional[ProcessPoolExecutor] = None,
) -> Dict[str, Any]:
    configs = _generate_configs(level, ruleset)

    raw_rows: List[Tuple[CraftingConfig, BuildSpec, BuildCombatProfile, BuildValueReport, Dict[str, Any], Tuple[Any, ...]]] = []
    unique_specs: Dict[Tuple[Any, ...], BuildSpec] = {}

    for cfg in configs:
        spec, profile, meta = _build_spec_and_profile(cfg)
        report = evaluate_build_value(profile)
        leg_key = (
            cfg.level,
            cfg.ruleset,
            cfg.chassis,
            cfg.crafting_engine,
            cfg.trait_set,
            cfg.alchemical_allocation_vault,
            cfg.sipping_jacket_and_gloves,
            cfg.wbl_split,
        )
        if leg_key not in unique_specs:
            unique_specs[leg_key] = spec
        raw_rows.append((cfg, spec, profile, report, meta, leg_key))

    if z3_pool is not None:
        z3_cache = dict(z3_pool.map(_run_z3_worker, list(unique_specs.items())))
    else:
        z3_cache = {k: verify_build_z3(sp, catalog, check_lean=False) for k, sp in unique_specs.items()}

    all_candidates: List[EvaluatedCandidate] = []
    unsat_reason_counts: Dict[str, int] = {}

    for cfg, spec, profile, report, meta, leg_key in raw_rows:
        z3_res = z3_cache[leg_key]
        if z3_res.get("status") != "PROVEN_LEGAL":
            for item in z3_res.get("unsat_core") or []:
                msg = f"{item.get('axiom_id')}: {item.get('detail')}"
                unsat_reason_counts[msg] = unsat_reason_counts.get(msg, 0) + 1

        all_candidates.append(
            EvaluatedCandidate(
                cfg=cfg,
                spec=spec,
                profile=profile,
                report=report,
                meta=meta,
                z3_result=z3_res,
            )
        )

    z3_legal = [c for c in all_candidates if c.z3_result.get("status") == "PROVEN_LEGAL"]
    pareto_z3 = extract_pareto_frontier(z3_legal)
    raw_frontier = extract_pareto_frontier(all_candidates)

    champions_pre_lean = _select_champions(pareto_z3, z3_legal)
    champ_ids = {v["config_id"] for v in champions_pre_lean.values() if v is not None}

    targets_to_lean: List[EvaluatedCandidate] = []
    seen_lean_ids: set = set()
    if verify_lean == "all":
        lean_candidates = pareto_z3 + [x for x in z3_legal if x.cfg.config_id in champ_ids]
    elif verify_lean == "champions":
        lean_candidates = [x for x in z3_legal if x.cfg.config_id in champ_ids]
    else:
        lean_candidates = []
    for c in lean_candidates:
        if c.cfg.config_id not in seen_lean_ids:
            seen_lean_ids.add(c.cfg.config_id)
            targets_to_lean.append(c)

    return {
        "level": level,
        "ruleset": ruleset,
        "verify_lean": verify_lean,
        "all_candidates": all_candidates,
        "z3_legal": z3_legal,
        "pareto_z3": pareto_z3,
        "raw_frontier": raw_frontier,
        "unsat_reason_counts": unsat_reason_counts,
        "targets_to_lean": targets_to_lean,
    }


def _finalize_ruleset_result(
    prep: Dict[str, Any],
    lean_results: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    verify_lean = prep["verify_lean"]
    all_candidates = prep["all_candidates"]
    z3_legal = prep["z3_legal"]
    pareto_z3 = prep["pareto_z3"]
    raw_frontier = prep["raw_frontier"]
    unsat_reason_counts = prep["unsat_reason_counts"]

    for cand in prep["targets_to_lean"]:
        if cand.cfg.config_id in lean_results:
            lr = lean_results[cand.cfg.config_id]
            cand.z3_result = lr
            cand.lean_verified = bool(lr.get("lean_kernel_verified"))
            cand.lean_message = str(lr.get("lean_kernel_message") or "")

    if verify_lean == "all":
        verified_frontier = [
            c
            for c in pareto_z3
            if c.z3_result.get("status") == "PROVEN_LEGAL" and c.lean_verified
        ]
    else:
        verified_frontier = [c for c in pareto_z3 if c.z3_result.get("status") == "PROVEN_LEGAL"]

    champions = _select_champions(verified_frontier, z3_legal)
    commonality = compute_ability_commonality_report(verified_frontier, all_candidates, raw_frontier)

    return {
        "level": prep["level"],
        "ruleset": prep["ruleset"],
        "total_configurations_searched": len(all_candidates),
        "z3_legal_configurations": len(z3_legal),
        "z3_rejected_configurations": len(all_candidates) - len(z3_legal),
        "z3_rejection_summary": dict(sorted(unsat_reason_counts.items(), key=lambda kv: -kv[1])),
        "pareto_frontier_count": len(verified_frontier),
        "all_pareto_z3_verified": (
            len(verified_frontier) > 0
            and all(c.z3_result.get("status") == "PROVEN_LEGAL" for c in verified_frontier)
        ),
        "all_pareto_z3_and_lean_verified": (
            len(verified_frontier) > 0
            and all(c.z3_result.get("status") == "PROVEN_LEGAL" and c.lean_verified for c in verified_frontier)
        ),
        "all_champions_z3_and_lean_verified": all(
            v is None or (v["z3_status"] == "PROVEN_LEGAL" and v["lean_kernel_verified"])
            for v in champions.values()
        ),
        "pareto_frontier": [_serialize_candidate(c) for c in verified_frontier],
        "raw_intended_unverified_frontier_top6": [_serialize_candidate(c) for c in raw_frontier[:6]],
        "champions": champions,
        "ability_commonality_report": commonality,
    }


def run_optimization_for_ruleset(
    level: int,
    ruleset: str,
    catalog: PF1Catalog,
    *,
    lean_pool: Optional[ProcessPoolExecutor] = None,
    verify_lean: str = "all",  # "all" | "champions" | "none"
) -> Dict[str, Any]:
    prep = _prepare_ruleset_candidates(level, ruleset, catalog, verify_lean=verify_lean)
    lean_results: Dict[str, Dict[str, Any]] = {}
    if prep["targets_to_lean"]:
        _ensure_lean_path()
        work_items = [(cand.cfg.config_id, cand.spec) for cand in prep["targets_to_lean"]]
        if lean_pool is not None:
            lean_results = dict(lean_pool.map(_run_lean_worker, work_items))
        else:
            lean_results = {cid: verify_build_z3(sp, catalog, check_lean=True) for cid, sp in work_items}
    return _finalize_ruleset_result(prep, lean_results)


def _print_summary(payload: Dict[str, Any]) -> None:
    print(f"=== Multi-Goal Crafting & Potion Pareto Optimizer (elapsed {payload['runtime_seconds']:.2f}s) ===")
    for rs, block in payload["results_by_ruleset"].items():
        print(
            f"\n[{rs} | Level {block['level']}] searched={block['total_configurations_searched']}, "
            f"Z3_legal={block['z3_legal_configurations']}, Z3_rejected={block['z3_rejected_configurations']}, "
            f"Pareto_frontier={block['pareto_frontier_count']} (100% Z3+Lean={block['all_pareto_z3_and_lean_verified']})"
        )
        if block["z3_rejection_summary"]:
            print("  Z3 Rejection Reasons (Axiom Gate):")
            for reason, cnt in block["z3_rejection_summary"].items():
                print(f"    - ({cnt}x) {reason}")

        print("  Pareto Frontier (Top 10):")
        print(
            f"    {'Config ID':<60} | {'Idx':>5} | {'Mult':>5} | {'Cons%':>5} | {'Days':>5} | {'Band':<21} | {'Z3/Lean'}"
        )
        print("    " + "-" * 124)
        for row in block["pareto_frontier"][:10]:
            zl = "OK" if (row["z3_status"] == "PROVEN_LEGAL" and row["lean_kernel_verified"]) else "FAIL"
            print(
                f"    {row['config_id']:<60} | {row['overall_power_index']:>5.1f} | "
                f"{row['wealth_multiplier']:>5.2f} | {row['consumable_share_pct']:>5.1f} | "
                f"{row['downtime_crafting_days']:>5.1f} | {row['balance_band']:<21} | {zl}"
            )

        print("  Named Champions:")
        for cname, cdata in block["champions"].items():
            if not cdata:
                print(f"    - {cname}: None")
                continue
            print(
                f"    - {cname}: {cdata['config_id']} | Idx={cdata['overall_power_index']:.1f} "
                f"({cdata['balance_band']}), Mult={cdata['wealth_multiplier']:.2f}x, "
                f"Cons={cdata['consumable_share_pct']:.1f}%, Days={cdata['downtime_crafting_days']:.1f}, "
                f"Z3={cdata['z3_status']}, Lean={cdata['lean_kernel_verified']}"
            )

        print("  Ability Commonality & Tweak-or-Ban Attribution:")
        print(
            f"    {'Ability':<34} | {'Par%':>5} | {'Raw%':>5} | {'dIdx':>6} | {'dMult':>6} | {'dDays':>6} | {'Brk%':>5} | {'Tier'}"
        )
        print("    " + "-" * 105)
        for r in block["ability_commonality_report"]:
            print(
                f"    {r['ability']:<34} | {r['pareto_presence_pct']:>5.1f} | "
                f"{r['raw_intended_pareto_presence_pct']:>5.1f} | {r['mean_delta_power_index']:>+6.2f} | "
                f"{r['mean_delta_wealth_multiplier']:>+6.3f} | {r['mean_delta_downtime_days']:>+6.1f} | "
                f"{r['ceiling_breakout_rate']*100:>5.1f} | {r['governance_tier']}"
            )

    if payload.get("level_8_comparison"):
        print("\n=== Level-8 Multi-Level Comparison Summary ===")
        for rs, b8 in payload["level_8_comparison"].items():
            c_bal = b8["champions"].get("CHAMPION_BALANCED_HEALTHY")
            c_eff = b8["champions"].get("CHAMPION_MAX_CASH_EFFICIENCY")
            print(
                f"  [{rs} | L8] searched={b8['total_configurations_searched']}, legal={b8['z3_legal_configurations']}, "
                f"pareto={b8['pareto_frontier_count']} (Z3_all={b8['all_pareto_z3_verified']}, Champs_Z3+Lean={b8['all_champions_z3_and_lean_verified']})"
            )
            if c_bal:
                print(
                    f"    BALANCED: {c_bal['config_id']} (Idx={c_bal['overall_power_index']}, "
                    f"Mult={c_bal['wealth_multiplier']:.2f}x, Days={c_bal['downtime_crafting_days']})"
                )
            if c_eff:
                print(
                    f"    MAX_EFF : {c_eff['config_id']} (Idx={c_eff['overall_power_index']}, "
                    f"Mult={c_eff['wealth_multiplier']:.2f}x, Days={c_eff['downtime_crafting_days']})"
                )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PF1e Multi-Goal Crafting & Potion Pareto Optimizer")
    parser.add_argument("--level", type=int, default=12, help="Character level (5..18, default 12)")
    parser.add_argument(
        "--ruleset",
        choices=("paizo_1pp", "elephant_in_the_room_2021", "both"),
        default="both",
        help="Ruleset to optimize",
    )
    parser.add_argument(
        "--no-also-level-8",
        action="store_true",
        help="Skip the extra Level-8 comparison summary when running at default level 12",
    )
    parser.add_argument("--out", type=pathlib.Path, default=OUT_DEFAULT, help="Output JSON path")
    args = parser.parse_args(argv)

    if not (5 <= args.level <= 18):
        raise SystemExit(f"--level must be in 5..18 (got {args.level})")

    t0 = time.perf_counter()
    _ensure_lean_path()
    catalog = PF1Catalog()
    rulesets = ["paizo_1pp", "elephant_in_the_room_2021"] if args.ruleset == "both" else [args.ruleset]

    primary_preps: Dict[str, Dict[str, Any]] = {}
    l8_preps: Dict[str, Dict[str, Any]] = {}

    with ProcessPoolExecutor(max_workers=12, initializer=_init_lean_worker) as pool:
        for rs in rulesets:
            primary_preps[rs] = _prepare_ruleset_candidates(args.level, rs, catalog, verify_lean="all", z3_pool=pool)
        if args.level != 8 and not args.no_also_level_8:
            for rs in rulesets:
                l8_preps[rs] = _prepare_ruleset_candidates(8, rs, catalog, verify_lean="champions", z3_pool=pool)

        all_work_items: List[Tuple[str, BuildSpec]] = []
        seen_work: set = set()
        for prep in list(primary_preps.values()) + list(l8_preps.values()):
            for cand in prep["targets_to_lean"]:
                if cand.cfg.config_id not in seen_work:
                    seen_work.add(cand.cfg.config_id)
                    all_work_items.append((cand.cfg.config_id, cand.spec))

        lean_results: Dict[str, Dict[str, Any]] = {}
        if all_work_items:
            lean_results = dict(pool.map(_run_lean_worker, all_work_items))

    results_by_ruleset = {
        rs: _finalize_ruleset_result(prep, lean_results) for rs, prep in primary_preps.items()
    }
    level_8_comparison = {
        rs: _finalize_ruleset_result(prep, lean_results) for rs, prep in l8_preps.items()
    }

    elapsed = round(time.perf_counter() - t0, 3)
    payload: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "level": args.level,
        "ruleset_arg": args.ruleset,
        "runtime_seconds": elapsed,
        "results_by_ruleset": results_by_ruleset,
        "level_8_comparison": level_8_comparison,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    _print_summary(payload)
    print(f"\nWrote {args.out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
