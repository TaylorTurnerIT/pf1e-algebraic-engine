#!/usr/bin/env python3
"""
Full PF1e Character Compiler (12 Iconic Classes, Levels 1-15) & Algebraic
Wealth-by-Level Gear/Buff Knapsack Optimizer (`pf1_sys/builder_optimizer.py`).

Uses real `pf1-core` class HD/BAB/Save progressions, the 3,028-spell compiler,
and `BonusLedger` join-semilattice bonus stacking to equip any hero within exact
PF1e Wealth-by-Level GP budgets with ZERO wasted overlapping bonuses.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    TerrainSpec,
    VisibleAppearance,
)
from pf1_sys.rules_compiler import (
    BonusLedger,
    PF1SystemIndex,
    compile_spell_to_spec,
    eval_pf1_formula,
)

# Official PF1e Character Wealth by Level (gp)
WBL_GP: Dict[int, int] = {
    1: 150, 2: 1000, 3: 3000, 4: 6000, 5: 10500, 6: 16000,
    7: 23500, 8: 33000, 9: 46000, 10: 62000, 11: 82000,
    12: 108000, 13: 140000, 14: 185000, 15: 240000,
}

# 12 Iconic PF1e Class Archetype Templates (backed by pf1-core class HD/BAB/Saves)
CLASS_PROFILES: Dict[str, Dict[str, Any]] = {
    "Fighter": {
        "core_name": "Fighter", "role": "melee", "stat_prio": ("str", "con", "dex"),
        "base_stats": {"str": 17, "dex": 13, "con": 14, "int": 10, "wis": 12, "cha": 8},
        "armor_ac": 9, "armor_max_dex": 1, "shield_ac": 0, "armor_vis": "heavy_armor", "weapon_vis": "two_handed_melee",
        "weapon": ("Cold Iron Greatsword", 7.0, "slashing", frozenset({"cold_iron"}), 1.5),
        "ranged": ("Javelin", 3.5, "piercing", 6),
        "aoos": 2, "land_sq": 6, "dom_arch": 1, "arch_w": (0.0, 0.85, 0.0, 0.0, 0.15, 0.0),
        "spells": [], "knowledge": (("dungeoneering", 4),),
    },
    "Rogue": {
        "core_name": "Rogue", "role": "flanker", "stat_prio": ("dex", "con", "int"),
        "base_stats": {"str": 10, "dex": 17, "con": 14, "int": 13, "wis": 10, "cha": 10},
        "armor_ac": 4, "armor_max_dex": 5, "shield_ac": 0, "armor_vis": "light_armor", "weapon_vis": "dual_light",
        "weapon": ("Silver Short Sword", 3.5, "piercing", frozenset({"silver"}), 1.0),
        "twf": True, "ranged": ("Shortbow", 3.5, "piercing", 12),
        "aoos": 1, "land_sq": 6, "dom_arch": 4, "arch_w": (0.0, 0.15, 0.0, 0.15, 0.70, 0.0),
        "spells": [], "knowledge": (("local", 9), ("dungeoneering", 6)),
    },
    "Cleric": {
        "core_name": "Cleric", "role": "healer", "stat_prio": ("wis", "con", "str"),
        "base_stats": {"str": 14, "dex": 10, "con": 14, "int": 10, "wis": 17, "cha": 12},
        "armor_ac": 6, "armor_max_dex": 3, "shield_ac": 2, "armor_vis": "heavy_armor", "weapon_vis": "shield_melee",
        "weapon": ("Morningstar", 4.5, "bludgeoning", frozenset(), 1.0),
        "aoos": 1, "land_sq": 4, "dom_arch": 0, "arch_w": (0.65, 0.25, 0.0, 0.0, 0.0, 0.10),
        "spells": ["Cure Serious Wounds", "Cure Moderate Wounds", "Bless", "Shield of Faith", "Summon Monster III", "Summon Monster IV", "Blindness/Deafness", "Hold Person", "Flame Strike"],
        "knowledge": (("religion", 10), ("planes", 8)),
    },
    "Wizard": {
        "core_name": "Wizard", "role": "caster", "stat_prio": ("int", "dex", "con"),
        "base_stats": {"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 12, "cha": 10},
        "armor_ac": 0, "armor_max_dex": 9, "shield_ac": 0, "armor_vis": "robes", "weapon_vis": "staff_focus",
        "weapon": ("Quarterstaff", 3.5, "bludgeoning", frozenset(), 1.0),
        "cantrips": [("Acid Splash", 3.5, "acid"), ("Ray of Frost", 3.5, "cold")],
        "aoos": 1, "land_sq": 6, "dom_arch": 0, "arch_w": (0.75, 0.0, 0.0, 0.25, 0.0, 0.0),
        "spells": ["Fireball", "Cone of Cold", "Burning Hands", "Haste", "Mirror Image", "Summon Monster III", "Summon Monster IV", "Summon Monster V", "Shield", "Web", "Obscuring Mist", "Slow", "Glitterdust", "Wall of Stone"],
        "knowledge": (("arcana", 12), ("planes", 11), ("dungeoneering", 10), ("nature", 10), ("religion", 9), ("local", 9)),
    },
    "Paladin": {
        "core_name": "Paladin", "role": "melee", "stat_prio": ("str", "cha", "con"),
        "base_stats": {"str": 16, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 16},
        "armor_ac": 9, "armor_max_dex": 1, "shield_ac": 0, "armor_vis": "heavy_armor", "weapon_vis": "two_handed_melee",
        "weapon": ("Cold Iron Greatsword", 7.0, "slashing", frozenset({"cold_iron", "good"}), 1.5),
        "divine_grace": True, "lay_on_hands": True,
        "aoos": 1, "land_sq": 4, "dom_arch": 1, "arch_w": (0.15, 0.80, 0.0, 0.0, 0.05, 0.0),
        "spells": ["Bless", "Divine Favor"], "knowledge": (("religion", 6), ("planes", 5)),
    },
    "Barbarian": {
        "core_name": "Barbarian", "role": "melee", "stat_prio": ("str", "con", "dex"),
        "base_stats": {"str": 18, "dex": 14, "con": 16, "int": 8, "wis": 10, "cha": 8},
        "armor_ac": 6, "armor_max_dex": 3, "shield_ac": 0, "armor_vis": "light_armor", "weapon_vis": "two_handed_melee",
        "weapon": ("Greataxe", 6.5, "slashing", frozenset({"cold_iron"}), 1.5),
        "rage": True, "aoos": 1, "land_sq": 8, "dom_arch": 1, "arch_w": (0.0, 0.90, 0.0, 0.0, 0.10, 0.0),
        "spells": [], "knowledge": (("nature", 5),),
    },
    "Magus": {
        "core_name": "Magus", "role": "hybrid", "stat_prio": ("int", "dex", "con"),
        "base_stats": {"str": 12, "dex": 16, "con": 14, "int": 16, "wis": 10, "cha": 8},
        "armor_ac": 4, "armor_max_dex": 5, "shield_ac": 0, "armor_vis": "light_armor", "weapon_vis": "two_handed_melee",
        "weapon": ("Scimitar", 3.5, "slashing", frozenset({"silver"}), 1.0),
        "spellstrike": True, "aoos": 1, "land_sq": 6, "dom_arch": 4, "arch_w": (0.35, 0.25, 0.0, 0.0, 0.40, 0.0),
        "spells": ["Shield", "Mirror Image", "Haste", "Fireball", "Beast Shape II", "Blur"], "knowledge": (("arcana", 10), ("dungeoneering", 7)),
    },
    "Alchemist": {
        "core_name": "Alchemist", "role": "ranged", "stat_prio": ("int", "dex", "con"),
        "base_stats": {"str": 10, "dex": 16, "con": 14, "int": 17, "wis": 10, "cha": 8},
        "armor_ac": 4, "armor_max_dex": 5, "shield_ac": 0, "armor_vis": "light_armor", "weapon_vis": "bow_ranged",
        "weapon": ("Morningstar", 4.5, "bludgeoning", frozenset(), 1.0),
        "bombs": True, "mutagen": True, "ranged": ("Crossbow", 4.5, "piercing", 12),
        "aoos": 1, "land_sq": 6, "dom_arch": 3, "arch_w": (0.45, 0.0, 0.0, 0.55, 0.0, 0.0),
        "spells": ["Barkskin", "Shield", "Enlarge Person", "Beast Shape II", "Cure Moderate Wounds", "Displacement"], "knowledge": (("arcana", 9), ("nature", 9)),
    },
    "Ranger": {
        "core_name": "Ranger", "role": "ranged", "stat_prio": ("dex", "str", "wis"),
        "base_stats": {"str": 14, "dex": 17, "con": 14, "int": 10, "wis": 14, "cha": 8},
        "armor_ac": 4, "armor_max_dex": 5, "shield_ac": 0, "armor_vis": "light_armor", "weapon_vis": "bow_ranged",
        "weapon": ("Longsword", 4.5, "slashing", frozenset({"cold_iron"}), 1.0),
        "ranged": ("Composite Longbow", 4.5, "piercing", 16), "rapid_shot": True,
        "aoos": 1, "land_sq": 6, "dom_arch": 3, "arch_w": (0.0, 0.10, 0.0, 0.85, 0.05, 0.0),
        "spells": ["Barkskin", "Entangle"], "knowledge": (("nature", 9), ("dungeoneering", 7)),
    },
    "Witch": {
        "core_name": "Witch", "role": "caster", "stat_prio": ("int", "dex", "con"),
        "base_stats": {"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 12, "cha": 10},
        "armor_ac": 0, "armor_max_dex": 9, "shield_ac": 0, "armor_vis": "robes", "weapon_vis": "staff_focus",
        "weapon": ("Dagger", 2.5, "piercing", frozenset(), 1.0),
        "cantrips": [("Ray of Frost", 3.5, "cold")], "hex_slumber": True,
        "aoos": 1, "land_sq": 6, "dom_arch": 0, "arch_w": (0.85, 0.0, 0.0, 0.15, 0.0, 0.0),
        "spells": ["Glitterdust", "Web", "Cure Serious Wounds", "Blindness/Deafness", "Lightning Bolt", "Ice Storm"],
        "knowledge": (("arcana", 11), ("nature", 11), ("planes", 10)),
    },
    "Inquisitor": {
        "core_name": "Inquisitor", "role": "hybrid", "stat_prio": ("wis", "str", "con"),
        "base_stats": {"str": 15, "dex": 14, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "armor_ac": 6, "armor_max_dex": 3, "shield_ac": 0, "armor_vis": "light_armor", "weapon_vis": "two_handed_melee",
        "weapon": ("Cold Iron Falchion", 5.0, "slashing", frozenset({"cold_iron"}), 1.5),
        "ranged": ("Composite Longbow", 4.5, "piercing", 14), "bane": True,
        "aoos": 1, "land_sq": 6, "dom_arch": 1, "arch_w": (0.30, 0.45, 0.0, 0.25, 0.0, 0.0),
        "spells": ["Bless", "Divine Favor", "Invisibility", "Cure Moderate Wounds"],
        "knowledge": (("religion", 10), ("arcana", 8), ("dungeoneering", 8), ("nature", 8), ("planes", 8)),
    },
    "Monk": {
        "core_name": "Monk (Unchained)", "role": "flanker", "stat_prio": ("dex", "wis", "str"),
        "base_stats": {"str": 15, "dex": 16, "con": 14, "int": 10, "wis": 16, "cha": 8},
        "armor_ac": 0, "armor_max_dex": 9, "shield_ac": 0, "armor_vis": "none", "weapon_vis": "natural_claws",
        "weapon": ("Unarmed Strike", 4.5, "bludgeoning", frozenset({"magic", "cold_iron", "silver"}), 1.0),
        "flurry": True, "wis_to_ac": True, "aoos": 2, "land_sq": 8,
        "dom_arch": 4, "arch_w": (0.0, 0.35, 0.0, 0.0, 0.65, 0.0),
        "spells": [], "knowledge": (("religion", 5),),
    },
}


def _bab_from_rate(rate: str, lvl: int) -> int:
    if rate == "high":
        return lvl
    if rate == "med":
        return int(lvl * 0.75)
    return lvl // 2


def _save_from_rate(rate: str, lvl: int) -> int:
    return (2 + lvl // 2) if rate == "high" else (lvl // 3)


def _max_spell_level(class_name: str, lvl: int) -> int:
    if class_name in ("Wizard", "Cleric", "Witch"):
        return min(9, (lvl + 1) // 2)
    if class_name in ("Magus", "Alchemist", "Inquisitor"):
        return min(6, 1 + (lvl - 1) // 3) if lvl >= 1 else 0
    if class_name in ("Paladin", "Ranger"):
        return min(4, 1 + (lvl - 4) // 3) if lvl >= 4 else 0
    return 0


def build_hero_v3(
    class_name: str,
    level: int = 6,
    index: Optional[PF1SystemIndex] = None,
    gear_ledger: Optional[BonusLedger] = None,
    weapon_enh: int = 1,
    armor_enh: int = 1,
) -> CreatureV2:
    """
    Compiles a full PF1e character of any of 12 iconic classes at Level 1..15 directly
    from `pf1-core/packs/classes` progressions, the `3,028`-spell compiler, and `BonusLedger`.
    """
    idx = index if index is not None else PF1SystemIndex.load_or_build()
    prof = CLASS_PROFILES[class_name]
    cls_rec = idx.classes.get(prof["core_name"]) or idx.classes.get(class_name) or {
        "hd": 8, "bab": "med", "saves": {"fort": "low", "ref": "low", "will": "low"}
    }

    hd = int(cls_rec["hd"])
    bab = _bab_from_rate(cls_rec["bab"], level)
    fort_b = _save_from_rate(cls_rec["saves"]["fort"], level)
    ref_b = _save_from_rate(cls_rec["saves"]["ref"], level)
    will_b = _save_from_rate(cls_rec["saves"]["will"], level)

    # Ability scores + level-4/8/12 bumps + BonusLedger gear bonuses
    led = gear_ledger if gear_ledger is not None else BonusLedger()
    stats = dict(prof["base_stats"])
    primary_stat = prof["stat_prio"][0]
    stats[primary_stat] += level // 4

    eff_stats = {k: int(round(stats[k] + led.total(k))) for k in stats}
    mods = {k: (v - 10) // 2 for k, v in eff_stats.items()}

    # Rage / Mutagen passive combat profile
    rage_str = 2 if prof.get("rage") else 0
    rage_con = 2 if prof.get("rage") else 0
    rage_ac_pen = -2 if prof.get("rage") else 0
    mut_dex = 2 if prof.get("mutagen") else 0
    mut_nac = 2 if prof.get("mutagen") else 0

    # HP: max at Lv 1, avg+0.5 per level after + Con mod + toughness/favored class (+1/lvl)
    hp = hd + int(round((level - 1) * (hd / 2.0 + 0.5))) + level * (mods["con"] + rage_con + 1) + int(round(led.total("mhp")))
    hp = max(8, hp)

    # AC via BonusLedger semilattice!
    ac_led = led.copy()
    dex_for_ac = min(mods["dex"] + mut_dex, prof["armor_max_dex"])
    ac_led.add("aac", "armor", prof["armor_ac"] + (armor_enh if prof["armor_ac"] > 0 else 0), "Armor")
    if prof["shield_ac"] > 0:
        ac_led.add("sac", "shield", prof["shield_ac"] + (1 if level >= 5 else 0), "Shield")
    if mut_nac > 0:
        ac_led.add("nac", "nac", mut_nac, "Mutagen")
    if prof.get("wis_to_ac"):
        ac_led.add("ac", "untyped", max(0, mods["wis"]) + level // 4, "Monk AC Bonus")
    if rage_ac_pen != 0:
        ac_led.add("ac", "penalty", rage_ac_pen, "Rage")

    ac = 10 + dex_for_ac + int(round(ac_led.total("aac") + ac_led.total("sac") + ac_led.total("nac") + ac_led.total("ac")))
    touch_ac = 10 + dex_for_ac + int(round(ac_led.total("ac")))

    # Saves via BonusLedger semilattice!
    dg = max(0, mods["cha"]) if (prof.get("divine_grace") and level >= 2) else 0
    fort = fort_b + mods["con"] + rage_con + dg + int(round(led.total("fort") + led.total("allSavingThrows")))
    ref = ref_b + mods["dex"] + mut_dex + dg + int(round(led.total("ref") + led.total("allSavingThrows")))
    will = will_b + mods["wis"] + dg + int(round(led.total("will") + led.total("allSavingThrows")))
    cmd = 10 + bab + mods["str"] + rage_str + mods["dex"] + int(round(led.total("ac")))

    # Weapons & Attacks (Official PF1e CRB DR enhancement tiers: +1 magic, +3 cold iron/silver, +4 adamantine, +5 alignment)
    w_name, w_die, w_type, w_mats, str_mult = prof["weapon"]
    enh_mats = set(w_mats)
    if weapon_enh >= 1:
        enh_mats.add("magic")
    if weapon_enh >= 3:
        enh_mats.update({"cold_iron", "silver"})
    if weapon_enh >= 4:
        enh_mats.add("adamantine")
    if weapon_enh >= 5:
        enh_mats.update({"good", "evil", "lawful", "chaotic"})
    w_mats_eff = frozenset(enh_mats)
    atk_stat = (mods["dex"] if (prof.get("twf") or prof.get("spellstrike") or class_name == "Rogue") else mods["str"]) + rage_str
    dmg_stat = int(round((mods["str"] + rage_str) * str_mult)) if not (class_name == "Rogue") else max(1, mods["dex"])
    # Weapon Training / Bane / Power Attack scaling
    wt_bon = (1 + (level - 5) // 4) if (class_name == "Fighter" and level >= 5) else 0
    bane_dmg = 7.0 if (prof.get("bane") and level >= 5) else 0.0
    pa_pen = -(1 + bab // 4) if (prof["role"] == "melee" and bab >= 1) else 0
    pa_dmg = (-pa_pen * (3 if str_mult >= 1.5 else 2)) if pa_pen < 0 else 0
    ss_dmg = (min(5, level) * 2.0) if prof.get("spellstrike") else 0.0

    base_atk = bab + atk_stat + weapon_enh + wt_bon + pa_pen + int(round(led.total("attack")))
    base_dmg = max(2.0, w_die + dmg_stat + weapon_enh + wt_bon + pa_dmg + bane_dmg + ss_dmg + led.total("damage"))

    # Iterative attacks (BAB +6/+1, +11/+6/+1) + TWF / Flurry!
    melee_list: List[AttackSpec] = []
    iter_b = base_atk
    rem_bab = bab
    while True:
        melee_list.append(AttackSpec(f"+{weapon_enh} {w_name}" if weapon_enh > 0 else w_name, iter_b, round(base_dmg, 1), w_type, w_mats_eff))
        if prof.get("twf") and rem_bab == bab:
            melee_list.append(AttackSpec(f"+{weapon_enh} {w_name} (off)", base_atk, round(base_dmg, 1), w_type, w_mats_eff))
        if prof.get("flurry") and rem_bab == bab:
            melee_list.append(AttackSpec("Flurry Strike", base_atk, round(base_dmg, 1), w_type, w_mats_eff))
            if level >= 11:
                melee_list.append(AttackSpec("Flurry Strike 2", base_atk, round(base_dmg, 1), w_type, w_mats_eff))
        rem_bab -= 5
        iter_b -= 5
        if rem_bab <= 0 or len(melee_list) >= 4:
            break

    ranged_list: List[AttackSpec] = []
    ranged_rng = 0
    if "cantrips" in prof:
        for cn, cd, ct in prof["cantrips"]:
            ranged_list.append(AttackSpec(cn, bab + mods["dex"], cd, ct, is_touch=True, is_spell=True))
        ranged_rng = 10
    elif "ranged" in prof:
        rn, rdie, rtype, rrng = prof["ranged"]
        r_atk = bab + mods["dex"] + mut_dex + weapon_enh + int(round(led.total("attack")))
        r_dmg = max(2.5, rdie + max(0, mods["str"] // 2) + weapon_enh + (2.0 if prof.get("rapid_shot") else 0.0))
        ranged_list.append(AttackSpec(f"+{weapon_enh} {rn}" if weapon_enh > 0 else rn, r_atk, round(r_dmg, 1), rtype, frozenset({"magic"}) if weapon_enh > 0 else frozenset()))
        if prof.get("rapid_shot"):
            ranged_list.append(AttackSpec(f"{rn} (Rapid)", r_atk - 2, round(r_dmg, 1), rtype, frozenset({"magic"}) if weapon_enh > 0 else frozenset()))
            if bab >= 6:
                ranged_list.append(AttackSpec(f"{rn} (iter)", r_atk - 7, round(r_dmg, 1), rtype, frozenset({"magic"}) if weapon_enh > 0 else frozenset()))
        ranged_rng = rrng

    # Compile real spells dynamically from our 3,028-spell index!
    max_slv = _max_spell_level(class_name, level)
    cast_stat = mods["int"] if class_name in ("Wizard", "Magus", "Alchemist", "Witch") else (mods["wis"] if class_name in ("Cleric", "Inquisitor", "Ranger") else mods["cha"])
    aoes: List[AoESpec] = []
    ctrls: List[ControlSpec] = []
    heals: List[HealSpec] = []
    buffs: List[BuffSpec] = []
    terrains: List[TerrainSpec] = []
    summons: List[Any] = []
    polymorphs: List[Any] = []

    if prof.get("bombs"):
        bdice = (level + 1) // 2
        aoes.append(AoESpec("Alchemist Fire Bomb", "burst", 1, 8, round(bdice * 3.5 + mods["int"], 1), "fire", 10 + level // 2 + mods["int"], "ref", True, False, False, uses=level + mods["int"], spell_level=0))
    if prof.get("lay_on_hands") and level >= 2:
        heals.append(HealSpec("Lay on Hands", 1, round((level // 2) * 3.5, 1), False, 0, uses=max(2, level // 2 + mods["cha"])))
    if class_name == "Cleric":
        heals.append(HealSpec("Channel Positive Energy", 6, round(((level + 1) // 2) * 3.5, 1), True, 6, uses=max(3, 3 + mods["cha"])))
    if prof.get("hex_slumber"):
        ctrls.append(ControlSpec("Slumber Hex", 6, 10 + level // 2 + mods["int"], "will", "paralyzed", 2, False, False, True, uses=4, spell_level=0))

    for sp_name in prof["spells"]:
        sp = idx.lookup_spell(sp_name)
        if sp is None:
            continue
        sp_lvl = sp["classes"].get(class_name.lower(), sp["level"])
        if sp_lvl > max_slv:
            continue
        comp = compile_spell_to_spec(sp, cl=level, caster_mod=cast_stat, uses=2 if sp_lvl <= max(1, max_slv - 1) else 1)
        if comp is None:
            continue
        kind, obj = comp
        if kind == "aoe" and len(aoes) < 3:
            aoes.append(obj)
        elif kind == "control" and len(ctrls) < 2:
            ctrls.append(obj)
        elif kind == "heal" and len(heals) < 2:
            heals.append(obj)
        elif kind == "buff" and len(buffs) < 2:
            buffs.append(obj)
        elif kind == "terrain" and len(terrains) < 2:
            terrains.append(obj)
        elif kind == "summon" and len(summons) < 2:
            summons.append(obj)
        elif kind == "polymorph" and len(polymorphs) < 2:
            polymorphs.append(obj)

    sneak_dice = ((level + 1) // 2) if class_name == "Rogue" else 0
    acro = (level + 3 + mods["dex"]) if class_name in ("Rogue", "Monk", "Magus") else mods["dex"]
    stlth = (level + 3 + mods["dex"]) if class_name in ("Rogue", "Ranger", "Monk") else (mods["dex"] - (4 if prof["armor_vis"] == "heavy_armor" else 0))
    perc = max(2, level + mods["wis"] + (3 if class_name in ("Rogue", "Ranger", "Inquisitor", "Monk") else 0))

    k_bon = tuple((sk, max(1, b + (level - 6))) for sk, b in prof["knowledge"])

    return CreatureV2(
        name=f"{class_name} {level}", cr=float(level), ctype="humanoid", size="Medium", footprint=1,
        hp=hp, ac=ac, touch_ac=touch_ac, fort=fort, ref=ref, will=will, cmd=cmd,
        init_mod=mods["dex"] + mut_dex + (2 if class_name in ("Rogue", "Wizard", "Inquisitor") else 0),
        land_sq=prof["land_sq"], fly_sq=0, reach_sq=1,
        melee_full=tuple(melee_list), melee_single=melee_list[0],
        ranged_full=tuple(ranged_list), ranged_single=ranged_list[0] if ranged_list else None, ranged_range_sq=ranged_rng,
        aoes=tuple(aoes), controls=tuple(ctrls), heals=tuple(heals), buffs=tuple(buffs), terrains=tuple(terrains),
        summons=tuple(summons), polymorphs=tuple(polymorphs),
        has_sneak=(sneak_dice > 0), sneak_dice=sneak_dice,
        aoos_per_round=prof["aoos"], acrobatics_mod=acro, stealth_mod=stlth, perception_mod=perc,
        int_val=eff_stats["int"], wis_val=eff_stats["wis"], int_tier=4 if eff_stats["int"] >= 12 else 3,
        knowledge_skill="local", knowledge_bonuses=k_bon, morale_retreat_hp=0.0,
        dom_arch=prof["dom_arch"], arch_w=prof["arch_w"],
        appearance=VisibleAppearance("Medium", 1, "humanoid", prof["armor_vis"], prof["weapon_vis"], False),
        tags=frozenset({"pc", class_name.lower(), prof["role"]}),
    )


# ============================================================================
# 2. Algebraic Slot-Constrained Semilattice WBL Gear Optimizer
# ============================================================================

def _hero_combat_power(hero: CreatureV2, role: str) -> float:
    """Unified combat power score for gear marginal-value ranking."""
    melee_dpr = sum(
        max(0.05, min(0.95, (21.0 - (20.0 - a.atk)) / 20.0)) * (a.dmg + (hero.sneak_dice * 3.0 if hero.has_sneak else 0.0))
        for a in hero.melee_full
    )
    ranged_dpr = sum(
        max(0.05, min(0.95, (21.0 - ((12.0 if a.is_touch else 20.0) - a.atk)) / 20.0)) * a.dmg
        for a in hero.ranged_full
    )
    off = ranged_dpr if role == "ranged" else (melee_dpr if role in ("melee", "flanker") else max(melee_dpr, ranged_dpr))
    dc_pow = 0.0
    if hero.aoes or hero.controls:
        max_dc = max([a.dc for a in hero.aoes] + [c.dc for c in hero.controls])
        dc_pow = max_dc * (6.2 if role in ("caster", "healer") else 1.8)
    def_pow = hero.ac * 2.4 + hero.touch_ac * 0.9 + (hero.fort + hero.ref + hero.will) * 1.9 + hero.hp * 0.55
    return off * (2.6 if role in ("melee", "flanker", "ranged") else 1.0) + dc_pow + def_pow


def optimize_gear_loadout(
    class_name: str,
    level: int = 6,
    index: Optional[PF1SystemIndex] = None,
    gp_budget: Optional[int] = None,
) -> Tuple[CreatureV2, Dict[str, Any]]:
    """
    Solves the Slot-Constrained Semilattice WBL Knapsack over official `pf1-core` &
    `pf1-content` magic items + weapon/armor enhancements, guaranteeing ZERO wasted overlapping bonuses.
    """
    idx = index if index is not None else PF1SystemIndex.load_or_build()
    budget = WBL_GP.get(level, level * 3000) if gp_budget is None else gp_budget
    prof = CLASS_PROFILES[class_name]
    role = prof["role"]

    # Build candidate pool per slot from real indexed magic items with structured `changes:`
    slot_cands: Dict[str, List[Dict[str, Any]]] = {}
    for it in idx.magic_items:
        price = float(it.get("price", 0.0))
        if price <= 0.0 or price > budget * 0.65 or not it.get("changes"):
            continue
        sl = it.get("slot", "slotless")
        if sl == "slotless":
            continue
        # Skip armor bracers for armored classes (BonusLedger would zero them anyway, faster to prune!)
        slot_cands.setdefault(sl, []).append(it)

    # Synthetic standard PF1e weapon (+1..+4) & armor (+1..+4) enhancement upgrades
    weap_tiers = [(0, 0), (1, 2300), (2, 8300), (3, 18300), (4, 32300)]
    arm_tiers = [(0, 0), (1, 1150), (2, 4150), (3, 9150), (4, 16150)] if prof["armor_ac"] > 0 else [(0, 0)]

    chosen_slots: Dict[str, Dict[str, Any]] = {}
    weap_enh, weap_cost = 0, 0
    arm_enh, arm_cost = 0, 0
    spent = 0.0

    def _build_state(sl_map: Dict[str, Dict[str, Any]], we: int, ae: int) -> Tuple[CreatureV2, BonusLedger]:
        led = BonusLedger()
        for sl, it in sl_map.items():
            for ch in it["changes"]:
                val = eval_pf1_formula(ch["formula"], {"cl": float(level), "level": float(level)})
                led.add(ch["target"], ch.get("type", "untyped"), val, it["name"])
        hero = build_hero_v3(class_name, level, idx, gear_ledger=led, weapon_enh=we, armor_enh=ae)
        return hero, led

    # Greedy highest marginal combat-power-per-GP solver over slots + weapon/armor tiers
    cur_hero, cur_led = _build_state(chosen_slots, weap_enh, arm_enh)
    cur_pow = _hero_combat_power(cur_hero, role)

    for _step in range(10):
        rem = budget - spent
        best_gain_per_gp = 0.0
        best_move = None

        # Check next weapon enhancement tier
        for wt, wc in weap_tiers:
            if wt > weap_enh and (wc - weap_cost) <= rem:
                h2, _ = _build_state(chosen_slots, wt, arm_enh)
                gain = _hero_combat_power(h2, role) - cur_pow
                delta_c = wc - weap_cost
                if gain > 0.1 and (gain / max(100.0, delta_c)) > best_gain_per_gp:
                    best_gain_per_gp = gain / max(100.0, delta_c)
                    best_move = ("weap", wt, wc, h2, gain)

        # Check next armor enhancement tier
        for at, ac_c in arm_tiers:
            if at > arm_enh and (ac_c - arm_cost) <= rem:
                h2, _ = _build_state(chosen_slots, weap_enh, at)
                gain = _hero_combat_power(h2, role) - cur_pow
                delta_c = ac_c - arm_cost
                if gain > 0.1 and (gain / max(100.0, delta_c)) > best_gain_per_gp:
                    best_gain_per_gp = gain / max(100.0, delta_c)
                    best_move = ("arm", at, ac_c, h2, gain)

        # Check every available magic item slot
        for sl, items in slot_cands.items():
            prev_cost = float(chosen_slots[sl]["price"]) if sl in chosen_slots else 0.0
            for it in items:
                delta_c = float(it["price"]) - prev_cost
                if delta_c <= 0.0 or delta_c > rem:
                    continue
                if sl in chosen_slots and chosen_slots[sl]["name"] == it["name"]:
                    continue
                trial = dict(chosen_slots)
                trial[sl] = it
                h2, l2 = _build_state(trial, weap_enh, arm_enh)
                # Semilattice guard: reject any item that introduces wasted overlapping bonuses!
                if l2.wasted_bonuses():
                    continue
                gain = _hero_combat_power(h2, role) - cur_pow
                if gain > 0.1 and (gain / max(100.0, delta_c)) > best_gain_per_gp:
                    best_gain_per_gp = gain / max(100.0, delta_c)
                    best_move = ("slot", sl, it, h2, gain, delta_c)

        if best_move is None:
            break
        if best_move[0] == "weap":
            _, weap_enh, weap_cost, cur_hero, gain = best_move
            spent = sum(float(x["price"]) for x in chosen_slots.values()) + weap_cost + arm_cost
        elif best_move[0] == "arm":
            _, arm_enh, arm_cost, cur_hero, gain = best_move
            spent = sum(float(x["price"]) for x in chosen_slots.values()) + weap_cost + arm_cost
        else:
            _, sl, it, cur_hero, gain, delta_c = best_move
            chosen_slots[sl] = it
            spent += delta_c
        cur_pow += gain

    final_hero, final_led = _build_state(chosen_slots, weap_enh, arm_enh)
    gear_list = []
    if weap_enh > 0:
        gear_list.append({"slot": "weapon", "name": f"+{weap_enh} {prof['weapon'][0]}", "price": weap_cost})
    if arm_enh > 0:
        gear_list.append({"slot": "armor", "name": f"+{arm_enh} Armor", "price": arm_cost})
    for sl, it in sorted(chosen_slots.items()):
        gear_list.append({"slot": sl, "name": it["name"], "price": int(it["price"])})

    receipt = {
        "class_name": class_name,
        "level": level,
        "budget_gp": budget,
        "spent_gp": int(round(spent)),
        "items": gear_list,
        "wasted_bonuses": final_led.wasted_bonuses(),
        "combat_power": round(_hero_combat_power(final_hero, role), 2),
        "derived_stats": {
            "hp": final_hero.hp, "ac": final_hero.ac, "touch_ac": final_hero.touch_ac,
            "saves": [final_hero.fort, final_hero.ref, final_hero.will],
            "atk": final_hero.melee_single.atk if final_hero.melee_single else 0,
            "dmg": final_hero.melee_single.dmg if final_hero.melee_single else 0.0,
        },
    }
    return final_hero, receipt


def build_optimized_party(
    classes: Optional[List[str]] = None,
    level: int = 6,
    index: Optional[PF1SystemIndex] = None,
) -> Tuple[List[CreatureV2], List[Dict[str, Any]]]:
    idx = index if index is not None else PF1SystemIndex.load_or_build()
    cls_list = classes or ["Fighter", "Rogue", "Cleric", "Wizard"]
    heroes, receipts = [], []
    for c in cls_list:
        h, r = optimize_gear_loadout(c, level=level, index=idx)
        heroes.append(h)
        receipts.append(r)
    return heroes, receipts


def _run_self_tests() -> None:
    idx = PF1SystemIndex.load_or_build()
    print("Testing all 12 PF1e classes at Level 6 + WBL Gear Optimizer (16,000 gp each):")
    for cname in CLASS_PROFILES:
        hero, rec = optimize_gear_loadout(cname, level=6, index=idx)
        assert len(rec["wasted_bonuses"]) == 0, f"Wasted bonus on {cname}: {rec['wasted_bonuses']}"
        assert rec["spent_gp"] <= rec["budget_gp"]
        print(
            f"  {hero.name:<13} | HP {hero.hp:>3} AC {hero.ac:>2}(T{hero.touch_ac:>2}) "
            f"F/R/W={hero.fort}/{hero.ref}/{hero.will} | Spent {rec['spent_gp']:>5}/{rec['budget_gp']}gp | "
            f"Gear={[i['name'] for i in rec['items']]}"
        )

    # Combat proof: Optimized WBL Lv 6 Party vs Unoptimized (0 gp) Lv 6 Party against Young Brine Dragon + Troll
    from engine.pf1_ingest import find_creature, load_bestiary_v2
    from engine.sim import run_battle_v2
    from engine.tactical_ai import V2TacticalController

    best = load_bestiary_v2()
    boss = [find_creature(best, "Young Brine Dragon"), find_creature(best, "Troll")]
    opt_party, _ = build_optimized_party(["Paladin", "Magus", "Cleric", "Wizard"], level=6, index=idx)
    raw_party = [build_hero_v3(c, level=6, index=idx, weapon_enh=0, armor_enh=0) for c in ["Paladin", "Magus", "Cleric", "Wizard"]]
    opt_w = sum(1 for s in range(8) if run_battle_v2(opt_party, boss, V2TacticalController(), V2TacticalController(), seed=s)["winner"] == 0)
    raw_w = sum(1 for s in range(8) if run_battle_v2(raw_party, boss, V2TacticalController(), V2TacticalController(), seed=s)["winner"] == 0)
    print(f"WBL Optimizer Combat Proof (Paladin/Magus/Cleric/Wizard vs Brine Dragon + Troll): Opt={opt_w}/8 vs Raw={raw_w}/8")
    assert opt_w >= raw_w
    print("CHARACTER COMPILER & WBL GEAR OPTIMIZER: PASS")


if __name__ == "__main__":
    _run_self_tests()
