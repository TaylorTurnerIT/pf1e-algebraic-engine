#!/usr/bin/env python3
"""Verified PF1e Build Roster Loader (`pf1_sys/roguelike/roster_loader.py`).

Discovers and compiles all 41 Z3+Lean verified character sheets in the repository:
  - 30 Standard Table Builds (`builds/standard_30/entries/*.json`)
  - 10 Verified Benchmark Builds (`builds/entries/*.json`)
  -  1 Custom Tactical Build (`builds/custom/*.json`)

Converts any build JSON into a playable `CreatureV2` (plus linked Animal Companion,
Mount, or Eidolon when applicable) at any roguelike level (4..13+), preserving role,
HP, AC, saves, attack routines, spellbooks, buffs, and metadata under both
`paizo_1pp` and `elephant_in_the_room_2021` rulesets.
"""
from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    PolymorphSpec,
    SummonSpec,
    TerrainSpec,
    VisibleAppearance,
    infer_buff_duration_minutes,
)
from pf1_sys.roguelike.models import PartyMemberConfig
from pf1_sys.roguelike.party_factory import compute_role_coverage
from pf1_sys.rules_compiler import PF1SystemIndex

REPO_ROOT = Path(__file__).resolve().parents[2]

ROSTER_COLLECTIONS: Tuple[Tuple[str, Path], ...] = (
    ("standard_30", REPO_ROOT / "builds" / "standard_30" / "entries"),
    ("verified_benchmarks", REPO_ROOT / "builds" / "entries"),
    ("custom", REPO_ROOT / "builds" / "custom"),
)

_SMALL_RACES = frozenset({"gnome", "halfling", "goblin", "ratfolk", "kobold", "wayang", "svirfneblin", "grippli"})

_FULL_ARCANE = frozenset({"wizard", "sorcerer", "witch", "arcanist"})
_FULL_DIVINE = frozenset({"cleric", "druid", "oracle", "shaman"})
_SIX_LEVEL_CASTERS = frozenset({"magus", "inquisitor", "alchemist", "bard", "warpriest", "unchained_summoner", "summoner", "hunter"})
_FOUR_LEVEL_CASTERS = frozenset({"paladin", "ranger", "bloodrager"})

_BENCHMARK_ROLE_MAP: Dict[str, str] = {
    "druid12_cave_ooze_shaper": "tank",
    "fighter12_spring_heeled_reach_reaper": "frontliner",
    "fighter12_spring_heeled_savage_reaper_eitr": "frontliner",
    "alchemist12_fast_bombs_nova": "ranged",
    "alchemist12_fast_bombs_eitr": "ranged",
    "alchemist12_valet_craft_potion_champion": "flanker",
    "alchemist12_valet_craft_potion_eitr": "flanker",
    "alchemist12_vivisectionist_potion_master": "flanker",
    "wizard12_metamagic_fireball_compressor": "controller",
    "l12_11class_franken_save_dip": "tank",
}

ROSTER_PRESETS: Dict[str, Dict[str, Any]] = {
    "verified_classic_4": {
        "title": "Classic Verified 4-PC Party",
        "desc": "Standard-30 balanced quartet: Greatsword Fighter, TWF Unchained Rogue, Reach Cleric, Conjurer Wizard.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "std_01_fighter_greatsword_2h",
            "std_10_urogue_twf_finesse",
            "std_25_cleric_reach_buffer",
            "std_19_wizard_conjurer_controller",
        ],
    },
    "verified_illusion_tactics_4": {
        "title": "Smoke & Shadow Tactician Squad",
        "desc": "Custom Gnome Illusionist paired with Sword & Board Tank, Rapier Swashbuckler, and Life-Link Oracle.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "std_03_fighter_sword_and_board",
            "std_12_swashbuckler_rapier",
            "std_28_oracle_life_healer",
            "custom_01_gnome_illusionist_tactician",
        ],
    },
    "verified_apex_carries_4": {
        "title": "4 Z3+Lean Verified Carries",
        "desc": "Cave Ooze Druid, Spring-Heeled Reach Reaper, Valet Craft Vivisectionist, and Metamagic Fireball Wizard.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "druid12_cave_ooze_shaper",
            "fighter12_spring_heeled_reach_reaper",
            "alchemist12_valet_craft_potion_champion",
            "wizard12_metamagic_fireball_compressor",
        ],
    },
    "verified_eitr_strike_4": {
        "title": "EitR 2021 Verified Strike Team",
        "desc": "Elephant in the Room 2021 squad: Savage Reaper, Valet EitR Alchemist, Fast Bombs EitR, and Life Oracle.",
        "ruleset": "elephant_in_the_room_2021",
        "build_ids": [
            "fighter12_spring_heeled_savage_reaper_eitr",
            "alchemist12_valet_craft_potion_eitr",
            "alchemist12_fast_bombs_eitr",
            "std_28_oracle_life_healer",
        ],
    },
    "verified_mixed_6": {
        "title": "6-PC Mixed Verified Expedition (APL+1)",
        "desc": "Cave Ooze Druid, 2H Paladin, Pure Archer Ranger, Support Bard, Life Oracle, and Gnome Illusionist.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "druid12_cave_ooze_shaper",
            "std_05_paladin_2h_smiter",
            "std_08_ranger_pure_archer",
            "std_16_bard_support_archer",
            "std_28_oracle_life_healer",
            "custom_01_gnome_illusionist_tactician",
        ],
    },
    "verified_trio_3": {
        "title": "Tight 3-PC Verified Trio (APL-1)",
        "desc": "Paladin Smiter, Wildshape Druid + Companion, and Conjurer Battlefield Controller.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "std_05_paladin_2h_smiter",
            "std_27_druid_wildshape_companion",
            "std_19_wizard_conjurer_controller",
        ],
    },
    "verified_franken_stress_4": {
        "title": "Benchmark Disparity Stress Squad",
        "desc": "Pairs Cave Ooze Druid and Gnome Illusionist with 11-Class Save Dip and Fast Bombs Nova to test spotlight Gini.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "druid12_cave_ooze_shaper",
            "l12_11class_franken_save_dip",
            "alchemist12_fast_bombs_nova",
            "custom_01_gnome_illusionist_tactician",
        ],
    },
    "verified_expedition_8": {
        "title": "Full 8-PC Verified Raid (APL+2)",
        "desc": "8-hero cross-class showcase spanning Tank, Frontline, Flanker, Ranged, Support, Healer, Eidolon, and Illusionist.",
        "ruleset": "paizo_1pp",
        "build_ids": [
            "std_02_fighter_reach_trip",
            "std_04_barbarian_invulnerable_rager",
            "std_09_slayer_twf_kukri",
            "std_14_inquisitor_archer_bane",
            "std_23_usummoner_biped_eidolon",
            "std_24_kineticist_earth_blaster",
            "std_28_oracle_life_healer",
            "custom_01_gnome_illusionist_tactician",
        ],
    },
}

_RAW_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def normalize_ruleset(ruleset: str) -> str:
    """Normalize ruleset strings to canonical `paizo_1pp` or `elephant_in_the_room_2021`."""
    r = (ruleset or "paizo_1pp").strip().lower()
    if r in ("eitr", "eitr_2021", "elephant_in_the_room_2021", "elephant_in_the_room"):
        return "elephant_in_the_room_2021"
    return "paizo_1pp"


def is_eitr_ruleset(ruleset: str) -> bool:
    return normalize_ruleset(ruleset) == "elephant_in_the_room_2021"


def _strip_class_prefix(cls_key: str) -> str:
    s = str(cls_key or "").strip().lower()
    if s.startswith("class:"):
        s = s[6:]
    return s


def _pretty_class_name(cls_key: str) -> str:
    raw = _strip_class_prefix(cls_key)
    return " ".join(tok.capitalize() for tok in raw.split("_") if tok)


def _first_int(text: Any, default: int) -> int:
    if text is None:
        return default
    if isinstance(text, (int, float)):
        return int(round(text))
    m = re.search(r"-?\d+", str(text))
    return int(m.group(0)) if m else default


def _extract_named_int(text: Any, pattern: str, default: Optional[int] = None) -> Optional[int]:
    if not text:
        return default
    m = re.search(pattern, str(text), flags=re.IGNORECASE)
    return int(m.group(1)) if m else default


def _extract_saves(doc: Dict[str, Any], abilities: Dict[str, int]) -> Tuple[int, int, int]:
    cs = doc.get("combat_summary") or {}
    sv_str = cs.get("saves") or cs.get("total_standard_saves") or ""
    fort = _extract_named_int(sv_str, r"Fort\s*\+?(-?\d+)")
    ref = _extract_named_int(sv_str, r"Ref\s*\+?(-?\d+)")
    will = _extract_named_int(sv_str, r"Will\s*\+?(-?\d+)")
    if fort is not None and ref is not None and will is not None:
        return fort, ref, will
    # Fallback to verification computed base saves + ability mods + cloak
    ver_sv = (doc.get("verification") or {}).get("computed_saves") or {}
    cloak = 0
    for it in doc.get("items") or []:
        nm = str(it.get("name", "")).lower()
        if "cloak of resistance" in nm:
            cloak = max(cloak, _extract_named_int(nm, r"\+(\d+)", 0) or 0)
    con_m = (abilities["con"] - 10) // 2
    dex_m = (abilities["dex"] - 10) // 2
    wis_m = (abilities["wis"] - 10) // 2
    return (
        int(ver_sv.get("fort", 6)) + con_m + cloak,
        int(ver_sv.get("ref", 4)) + dex_m + cloak,
        int(ver_sv.get("will", 6)) + wis_m + cloak,
    )


def _compute_abilities(doc: Dict[str, Any], level: int) -> Dict[str, int]:
    base = doc.get("base_abilities") or {}
    racial = doc.get("racial_ability_bonuses") or {}
    bumps = doc.get("level_up_bumps") or {}
    gear = doc.get("gear_ability_bonuses") or {}
    out: Dict[str, int] = {}
    for stat in ("str", "dex", "con", "int", "wis", "cha"):
        val = int(base.get(stat, 10)) + int(racial.get(stat, 0))
        out[stat] = val
    for bk, st in bumps.items():
        m = re.search(r"(\d+)", str(bk))
        bump_lvl = int(m.group(1)) if m else 12
        if bump_lvl <= level and st in out:
            out[st] += 1
    # Scale gear ability bonuses honestly by level (full at Lv 12+)
    for st, bonus in gear.items():
        if st not in out:
            continue
        b_int = int(bonus)
        if level >= 12:
            scaled = b_int
        elif level >= 10:
            scaled = min(b_int, 4) if b_int >= 4 else b_int
        elif level >= 7:
            scaled = min(b_int, 2) if b_int >= 2 else 0
        elif level >= 5:
            scaled = 2 if b_int >= 4 else 0
        else:
            scaled = 0
        out[st] += scaled
    return out


def _infer_tactical_role(doc: Dict[str, Any]) -> str:
    bid = str(doc.get("build_id", ""))
    if bid in _BENCHMARK_ROLE_MAP:
        return _BENCHMARK_ROLE_MAP[bid]
    pc = doc.get("progression_curve") or {}
    tr = str(pc.get("tactical_role", "")).strip().lower()
    if tr in ("tank", "frontliner", "flanker", "ranged", "support", "controller"):
        return tr
    role_txt = str(doc.get("role", "")).lower()
    tags = {str(t).lower() for t in (doc.get("tags") or [])}
    if "tank" in role_txt or "tank" in tags:
        return "tank"
    if "controller" in role_txt or "illusion" in role_txt or "controller" in tags:
        return "controller"
    if "healer" in role_txt or "support" in role_txt or "support" in tags:
        return "support"
    if "ranged" in role_txt or "archer" in role_txt or "blaster" in role_txt or "ranged" in tags:
        return "ranged"
    if "flanker" in role_txt or "sneak" in role_txt or "flanker" in tags:
        return "flanker"
    return "frontliner"


def _discover_raw_builds(force_reload: bool = False) -> Dict[str, Dict[str, Any]]:
    global _RAW_CACHE
    if _RAW_CACHE is not None and not force_reload:
        return _RAW_CACHE
    found: Dict[str, Dict[str, Any]] = {}
    for coll_name, folder in ROSTER_COLLECTIONS:
        if not folder.exists():
            continue
        for p in sorted(folder.glob("*.json")):
            with p.open("r", encoding="utf-8") as fh:
                doc = json.load(fh)
            bid = str(doc.get("build_id") or p.stem)
            entry = dict(doc)
            entry["_source_collection"] = coll_name
            entry["_rel_path"] = str(p.relative_to(REPO_ROOT))
            found[bid] = entry
    _RAW_CACHE = found
    return found


def load_build_record(build_id: str) -> Dict[str, Any]:
    """Return raw verified build record dict for `build_id`."""
    builds = _discover_raw_builds()
    if build_id not in builds:
        raise KeyError(f"Unknown verified build_id {build_id!r}; {len(builds)} builds available.")
    return builds[build_id]


def _parse_l12_preview_stats(doc: Dict[str, Any]) -> Dict[str, Any]:
    abilities = _compute_abilities(doc, 12)
    cs = doc.get("combat_summary") or {}
    ve = doc.get("value_evaluation") or {}
    ver = doc.get("verification") or {}
    normal_reg = (ve.get("regimes") or {}).get("normal_day") or {}

    hp = _first_int(cs.get("hp"), 0)
    if hp <= 0:
        con_m = (abilities["con"] - 10) // 2
        hp = max(60, 8 + 11 * (5 + con_m) + 12)

    ac_str = str(cs.get("ac") or "")
    ac = _first_int(ac_str, int(normal_reg.get("effective_ac") or (10 + (abilities["dex"] - 10) // 2)))
    touch_ac = _extract_named_int(ac_str, r"Touch\s*(\d+)")
    if touch_ac is None:
        touch_ac = max(10, min(ac, 10 + (abilities["dex"] - 10) // 2 + 2))
    ff_ac = _extract_named_int(ac_str, r"Flat-Footed\s*(\d+)")
    if ff_ac is None:
        ff_ac = max(10, ac - max(0, (abilities["dex"] - 10) // 2))

    fort, ref, will = _extract_saves(doc, abilities)
    init_mod = _first_int(cs.get("initiative"), (abilities["dex"] - 10) // 2)
    bab = int(ver.get("computed_bab") or 9)
    return {
        "hp": hp,
        "ac": ac,
        "touch_ac": touch_ac,
        "flat_footed_ac": ff_ac,
        "fort": fort,
        "ref": ref,
        "will": will,
        "init_mod": init_mod,
        "bab": bab,
        "effective_dpr": round(float(normal_reg.get("effective_dpr") or 0.0), 1),
    }


def list_roster_catalog(*, force_reload: bool = False) -> List[Dict[str, Any]]:
    """List all 41 verified character builds with metadata for UI drafting and search."""
    builds = _discover_raw_builds(force_reload=force_reload)
    catalog: List[Dict[str, Any]] = []
    for bid, doc in builds.items():
        cls_levels = doc.get("class_levels") or {}
        sorted_cls = sorted(cls_levels.items(), key=lambda kv: (-int(kv[1]), kv[0]))
        cls_summary = " / ".join(f"{_pretty_class_name(k)} {v}" for k, v in sorted_cls[:3])
        if len(sorted_cls) > 3:
            cls_summary += f" (+{len(sorted_cls) - 3} dips)"

        ve = doc.get("value_evaluation") or {}
        ver = doc.get("verification") or {}
        cs = doc.get("combat_summary") or {}
        role = _infer_tactical_role(doc)
        has_comp = bool(doc.get("companion")) or ("unchained_summoner" in {_strip_class_prefix(k) for k in cls_levels})

        catalog.append(
            {
                "build_id": bid,
                "name": str(doc.get("name") or bid),
                "source_collection": str(doc["_source_collection"]),
                "rel_path": str(doc["_rel_path"]),
                "category": str(doc.get("category") or "player_viable"),
                "ruleset": normalize_ruleset(str(doc.get("ruleset") or "paizo_1pp")),
                "level": int(doc.get("level") or 12),
                "race": str(doc.get("race") or "Human"),
                "alignment": str(doc.get("alignment") or "N"),
                "class_summary": cls_summary,
                "class_levels": { _strip_class_prefix(k): int(v) for k, v in cls_levels.items() },
                "archetypes": list(doc.get("archetypes") or []),
                "role": role,
                "role_label": str(doc.get("role") or role.title()),
                "tags": list(doc.get("tags") or []),
                "summary": str(doc.get("summary") or ""),
                "headline_metric": str(cs.get("headline_metric") or ""),
                "balance_band": str(ve.get("balance_band") or "UNKNOWN"),
                "normal_day_pi": round(float(ve.get("normal_day_power_index", ve.get("overall_power_index", 50.0))), 2),
                "short_day_pi": round(float(ve.get("short_day_power_index", ve.get("overall_power_index", 50.0))), 2),
                "grueling_crawl_pi": round(float(ve.get("grueling_crawl_power_index", ve.get("overall_power_index", 50.0))), 2),
                "endurance_archetype": str(ve.get("endurance_archetype") or "MODERATE_ATTRITION"),
                "z3_status": str(ver.get("z3_status") or "PROVEN_LEGAL"),
                "lean_kernel_verified": bool(ver.get("lean_kernel_verified", False)),
                "has_companion": has_comp,
                "stats_l12": _parse_l12_preview_stats(doc),
                "original_book_verified": False,
            }
        )
    return catalog


def _parse_attack_materials(doc: Dict[str, Any], enh: int) -> FrozenSet[str]:
    mats = set()
    if enh >= 1:
        mats.add("magic")
    if enh >= 3:
        mats.update({"cold_iron", "silver"})
    if enh >= 4:
        mats.add("adamantine")
    items_txt = " ".join(str(it.get("name", "")) + " " + str(it.get("notes", "")) for it in (doc.get("items") or [])).lower()
    if "adamantine" in items_txt:
        mats.add("adamantine")
    if "cold iron" in items_txt:
        mats.add("cold_iron")
    if "silver" in items_txt or "mithral" in items_txt:
        mats.add("silver")
    if "holy" in items_txt or "paladin" in str(doc.get("build_id", "")).lower():
        mats.add("good")
    return frozenset(mats)


def _detect_weapon_info(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Inspect build items, combat_summary, and combat_routine to infer signature weapon specs."""
    items = doc.get("items") or []
    routine = doc.get("combat_routine") or {}
    cs = doc.get("combat_summary") or {}
    atk_str = str(cs.get("attack_line") or cs.get("headline_metric") or "")
    bid = str(doc.get("build_id", "")).lower()

    w_name = "Masterwork Weapon"
    w_enh = 1
    w_dmg_type = "slashing"
    is_ranged_weapon = False
    is_reach = False
    crit_min = 20
    crit_mult = 2.0
    weapon_visual = "two_handed_melee"

    for it in items:
        slot = str(it.get("slot", "")).lower()
        nm = str(it.get("name", ""))
        nml = nm.lower()
        if slot == "weapon" and "eidolon" not in nml:
            w_name = nm
            w_enh = max(1, int(it.get("base_enhancement") or _extract_named_int(nm, r"\+(\d+)", 1) or 1))
            if any(k in nml for k in ("bow", "crossbow", "sling", "pistol", "musket")):
                is_ranged_weapon = True
                w_dmg_type = "piercing"
                crit_mult = 3.0
                weapon_visual = "bow_ranged"
            elif any(k in nml for k in ("fauchard", "guisarme", "longspear", "bardiche", "glaive", "lance", "ranseur", "lucerne", "polearm", "halberd")):
                is_reach = True
                w_dmg_type = "piercing" if ("spear" in nml or "lance" in nml) else "slashing"
                if "fauchard" in nml:
                    crit_min, crit_mult = 18, 2.0
                elif "lance" in nml or "spear" in nml or "guisarme" in nml or "bardiche" in nml:
                    crit_min, crit_mult = 20, 3.0
                weapon_visual = "two_handed_melee"
            elif any(k in nml for k in ("rapier", "estoc", "dagger", "short sword", "trident")):
                w_dmg_type = "piercing"
                crit_min = 18 if "rapier" in nml else 19
                weapon_visual = "dual_light" if routine.get("uses_twf") else "shield_melee"
            elif any(k in nml for k in ("kukri", "scimitar", "falchion")):
                w_dmg_type = "slashing"
                crit_min = 18
                weapon_visual = "dual_light" if "kukri" in nml else "two_handed_melee"
            elif any(k in nml for k in ("greatsword", "longsword", "bastard sword")):
                w_dmg_type = "slashing"
                crit_min = 19
                weapon_visual = "two_handed_melee"
            elif any(k in nml for k in ("waraxe", "battleaxe", "greataxe", "pick")):
                w_dmg_type = "slashing"
                crit_mult = 3.0
                weapon_visual = "shield_melee" if routine.get("offhand_shield_equipped") else "two_handed_melee"
            elif any(k in nml for k in ("flail", "hammer", "mace", "morningstar", "club", "quarterstaff")):
                w_dmg_type = "bludgeoning"
                weapon_visual = "shield_melee"
            break

    # Refine crit from attack_line or Improved Critical / Keen
    feats_l = {str(f.get("feat", "")).lower() for f in (doc.get("feats_by_level") or [])}
    items_l = " ".join(str(it.get("name", "")).lower() for it in items)
    if "keen" in items_l or any("improved critical" in f for f in feats_l):
        if crit_min == 18:
            crit_min = 15
        elif crit_min == 19:
            crit_min = 17
        elif crit_min == 20:
            crit_min = 19
    cm = re.search(r"(\d+)-20/x(\d+)", atk_str)
    if cm:
        crit_min = int(cm.group(1))
        crit_mult = float(cm.group(2))

    if "reach" in bid or "reaper" in bid:
        is_reach = True

    return {
        "name": w_name,
        "enh": w_enh,
        "dmg_type": w_dmg_type,
        "is_ranged": is_ranged_weapon,
        "is_reach": is_reach,
        "crit_min": crit_min,
        "crit_mult": crit_mult,
        "weapon_visual": weapon_visual,
    }


def _build_companion_or_eidolon(
    doc: Dict[str, Any],
    owner_label: str,
    level: int,
    owner_slot_idx: int,
) -> Optional[CreatureV2]:
    """Build linked Animal Companion, Mount, or Unchained Eidolon when the sheet includes one."""
    cls_set = {_strip_class_prefix(k) for k in (doc.get("class_levels") or {})}
    bid = str(doc.get("build_id", "")).lower()
    comp = doc.get("companion")

    # 1. Unchained Summoner Large Biped Azata/Angel Eidolon
    if "unchained_summoner" in cls_set or "eidolon" in bid:
        e_hd = max(3, int(round(level * 0.75)))
        e_str = 16 + (level // 2) + (4 if level >= 8 else 0)
        e_dex = 14 + (level // 4)
        e_con = 14 + (2 if level >= 8 else 0)
        sm, dm, cm = (e_str - 10) // 2, (e_dex - 10) // 2, (e_con - 10) // 2
        e_bab = e_hd
        enh = 1 if level < 6 else (2 if level < 10 else 3)
        pa_pen = -(1 + e_bab // 4)
        pa_dmg = 3 * (1 + e_bab // 4)
        size = "Large" if level >= 8 else "Medium"
        fp = 2 if size == "Large" else 1
        reach = 2 if size == "Large" else 1
        base_die = 10.5 if size == "Large" else 7.0  # 3d6 vs 2d6 Greatsword
        atk0 = e_bab + sm + enh + pa_pen - (1 if size == "Large" else 0)
        dmg0 = round(base_die + int(sm * 1.5) + enh + pa_dmg, 1)
        mats = frozenset({"magic", "cold_iron", "silver", "good"}) if enh >= 3 else frozenset({"magic"})
        swings = tuple(
            AttackSpec(
                name=f"Eidolon +{enh} Greatsword",
                atk=atk0 - 5 * k,
                dmg=dmg0,
                dmg_type="slashing",
                materials=mats,
                crit_range_min=19,
                crit_mult=2.0,
                limb_id="both_hands",
                str_mod=sm,
            )
            for k in range(1 + (e_bab - 1) // 5)
        )
        return CreatureV2(
            name=f"{owner_label} Eidolon",
            cr=max(2.0, float(level - 1)),
            ctype="outsider",
            size=size,
            footprint=fp,
            hp=max(28, int(e_hd * (5.5 + cm)) + 10),
            ac=10 + dm + 6 + (level // 2) + (2 if level >= 8 else 1) - (1 if size == "Large" else 0),
            touch_ac=10 + dm + (2 if level >= 8 else 1) - (1 if size == "Large" else 0),
            fort=2 + e_hd // 2 + cm,
            ref=e_hd // 3 + dm,
            will=2 + e_hd // 2 + 1,
            cmd=10 + e_bab + sm + dm + (1 if size == "Large" else 0),
            init_mod=dm + 2,
            land_sq=6,
            fly_sq=0,
            reach_sq=reach,
            melee_full=swings,
            melee_single=swings[0],
            aoos_per_round=1,
            perception_mod=level + 2,
            int_val=7,
            wis_val=10,
            int_tier=3,
            dom_arch=1,
            arch_w=(0.0, 0.85, 0.0, 0.0, 0.15, 0.0),
            appearance=VisibleAppearance(size, fp, "outsider", "natural_scales", "two_handed_melee", False),
            feats=("Power Attack", "Weapon Focus"),
            tags=frozenset({"eidolon", "dependent_frontline"}),
            hit_dice=e_hd,
            is_eidolon=True,
            dependent_kind="eidolon",
            owner_slot_idx=owner_slot_idx,
            life_link_active=True,
            share_spells=True,
            str_val=e_str,
            dex_val=e_dex,
            bab=e_bab,
        )

    if not comp:
        return None

    # 2. Animal Companion / Cavalier Mount
    is_mount = ("cavalier" in cls_set) or ("mount" in bid) or ("charger" in bid)
    is_hunter = ("hunter" in cls_set) or ("pack_flanker" in bid)
    comp_hd = max(3, int(round(level * 0.84)))
    comp_str = 14 + (level // 2) + (2 if level >= 7 else 0)
    comp_dex = 15 + (level // 4)
    comp_con = 14 + (level // 4)
    sm, dm, cm = (comp_str - 10) // 2, (comp_dex - 10) // 2, (comp_con - 10) // 2
    c_bab = int(comp_hd * 0.75)
    c_size = "Large" if (level >= 7 or is_mount) else "Medium"
    c_fp = 2 if c_size == "Large" else 1
    mats = frozenset({"magic"}) if level >= 6 else frozenset()

    if is_mount:
        bite = AttackSpec("Warhorse Bite", atk=c_bab + sm, dmg=round(3.5 + sm, 1), dmg_type="piercing", materials=mats, attack_kind="natural", is_primary=True)
        hoof = AttackSpec("Warhorse Hoof", atk=c_bab + sm, dmg=round(4.5 + sm, 1), dmg_type="bludgeoning", materials=mats, attack_kind="natural", is_primary=True)
        m_full = (bite, hoof, hoof)
        comp_name = f"{owner_label} Warhorse"
        has_pounce = False
        has_trip = False
        dep_kind = "mount"
        shared_tw = frozenset()
    else:
        bite = AttackSpec("Companion Bite", atk=c_bab + sm + 1, dmg=round(4.5 + sm + (2.0 if level >= 7 else 0.0), 1), dmg_type="piercing", materials=mats, has_trip=True, attack_kind="natural", is_primary=True)
        claw = AttackSpec("Companion Claw", atk=c_bab + sm + 1, dmg=round(3.5 + sm + (1.0 if level >= 7 else 0.0), 1), dmg_type="slashing", materials=mats, attack_kind="natural", is_primary=True)
        m_full = (bite, claw, claw) if level >= 7 else (bite, claw)
        comp_name = f"{owner_label} Companion"
        has_pounce = level >= 7
        has_trip = True
        dep_kind = "animal_companion"
        shared_tw = frozenset({"outflank", "pack_flanking"}) if is_hunter else frozenset()

    return CreatureV2(
        name=comp_name,
        cr=max(2.0, float(level - 2)),
        ctype="animal",
        size=c_size,
        footprint=c_fp,
        hp=max(24, int(comp_hd * (4.5 + cm)) + 6),
        ac=10 + dm + 4 + (level // 2) + (2 if level >= 7 else 0) - (1 if c_size == "Large" else 0),
        touch_ac=10 + dm + (1 if level >= 7 else 0) - (1 if c_size == "Large" else 0),
        fort=2 + comp_hd // 2 + cm,
        ref=2 + comp_hd // 2 + dm,
        will=comp_hd // 3 + 2,
        cmd=10 + c_bab + sm + dm + 2,
        init_mod=dm,
        land_sq=10 if is_mount else 8,
        fly_sq=0,
        reach_sq=1,
        melee_full=m_full,
        melee_single=bite,
        has_pounce=has_pounce,
        has_trip=has_trip,
        aoos_per_round=1,
        perception_mod=level + 2,
        int_val=2,
        wis_val=12,
        int_tier=2,
        dom_arch=4,
        arch_w=(0.0, 0.40, 0.0, 0.0, 0.60, 0.0),
        appearance=VisibleAppearance(c_size, c_fp, "beast", "natural_scales", "natural_claws", False),
        feats=("Weapon Focus", "Improved Natural Attack") if level >= 7 else ("Weapon Focus",),
        tags=frozenset({"animal_companion", "pack_flanker", "quadruped"}),
        hit_dice=comp_hd,
        dependent_kind=dep_kind,
        owner_slot_idx=owner_slot_idx,
        share_spells=True,
        shared_teamwork_feats=shared_tw,
        str_val=comp_str,
        dex_val=comp_dex,
        bab=c_bab,
    )


def _build_spellbook_and_buffs(
    doc: Dict[str, Any],
    primary_class: str,
    cls_set: frozenset,
    level: int,
    abilities: Dict[str, int],
    feats_l: frozenset,
    role: str,
    str_m: int,
    dex_m: int,
) -> Dict[str, Any]:
    """Assemble authentic spells, buffs, controls, heals, terrains, summons, and polymorphs for the build."""
    bid = str(doc.get("build_id", "")).lower()
    items_l = " ".join(str(it.get("name", "")).lower() for it in (doc.get("items") or []))

    int_m = (abilities["int"] - 10) // 2
    wis_m = (abilities["wis"] - 10) // 2
    cha_m = (abilities["cha"] - 10) // 2

    aoes: List[AoESpec] = []
    controls: List[ControlSpec] = []
    heals: List[HealSpec] = []
    buffs: List[BuffSpec] = []
    terrains: List[TerrainSpec] = []
    summons: List[SummonSpec] = []
    polymorphs: List[PolymorphSpec] = []
    wards: set = set()
    sr_pen = (2 if "spell penetration" in feats_l else 0) + (2 if "greater spell penetration" in feats_l else 0)

    sf_bon = (1 if any("spell focus" in f for f in feats_l) else 0) + (1 if any("greater spell focus" in f for f in feats_l) else 0)
    max_9 = min(9, (level + 1) // 2)
    max_6 = min(6, max(1, (level + 2) // 3))

    # --- 1. CUSTOM GNOME ILLUSIONIST TACTICIAN ---
    if bid == "custom_01_gnome_illusionist_tactician":
        dc_base = 10 + int_m + 1 + sf_bon  # +1 Gnome Magic + Spell Focus (Illusion)
        controls.append(ControlSpec("Glitterdust", 12, dc_base + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=2))
        if level >= 5:
            controls.append(ControlSpec("Shadow Enchantment / Major Image Trap", 14, dc_base + min(4, max_9), "will", "staggered", duration=3, is_spell=True, subject_to_sr=False, is_mind_affecting=True, uses=3, spell_level=min(4, max_9)))
        if level >= 6:
            is_gr = level >= 11
            controls.append(ControlSpec("Greater Dispel Magic" if is_gr else "Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2 if level >= 10 else 1, spell_level=6 if is_gr else 3))
        terrains.append(TerrainSpec("Threatening Silent Image Wall", "wall", 1, 14, difficult=True, blocks_move=False, blocks_los=True, concealment=0.20, dc=dc_base + 1, duration=6, uses=3, spell_level=1))
        if level >= 7:
            terrains.append(TerrainSpec("Illusory Wall / Hallucinatory Terrain", "burst", 2, 16, difficult=True, blocks_los=True, concealment=0.50, dc=dc_base + 4, duration=6, uses=2, spell_level=4))
        if level >= 5:
            aoes.append(AoESpec("Shadow Gambit / Solid Shadow Evocation", "burst", 2, 14, dmg=round(min(10, level) * 2.8, 1), dmg_type="force", dc=dc_base + min(5, max_9), save_type="will", half_on_save=True, is_spell=True, subject_to_sr=False, uses=3, spell_level=min(5, max_9)))
        buffs.append(BuffSpec("Mage Armor", "self", ac_bonus=4, duration=30, uses=1, spell_level=1, bonus_type="armor", duration_minutes=float(60 * level)))
        buffs.append(BuffSpec("Mirror Image", "self", mirror_images=min(8, 3 + level // 3), duration=10, uses=2, spell_level=2, duration_minutes=float(level)))
        if level >= 5:
            buffs.append(BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
            buffs.append(BuffSpec("Displacement", "self", concealment=0.50, duration=min(12, level), uses=2, spell_level=3, duration_minutes=round(0.1 * level, 2)))
        if level >= 7:
            summons.append(SummonSpec("Solid Shadow Conjuration", spell_level=4, creature_name="Dire Wolf", template_name="", count=1, range_sq=8, duration=level, uses=2))

    # --- 2. FULL ARCANE CASTERS (Wizard, Sorcerer, Witch, Arcanist) ---
    elif primary_class in _FULL_ARCANE:
        cast_m = cha_m if primary_class == "sorcerer" else int_m
        dc_base = 10 + cast_m + sf_bon + (2 if primary_class == "arcanist" else 0)
        is_meta_wiz = "metamagic" in bid
        is_drac_sorc = "draconic" in bid or primary_class == "sorcerer"
        is_witch = primary_class == "witch"

        if is_witch:
            # Signature Witch Hexes (non-spell, ignores SR!)
            controls.append(ControlSpec("Slumber Hex", 8, 10 + level // 2 + int_m, "will", "paralyzed", duration=2, is_spell=False, subject_to_sr=False, is_mind_affecting=True, uses=4, spell_level=1))
            controls.append(ControlSpec("Evil Eye / Misfortune Hex", 8, 10 + level // 2 + int_m, "will", "staggered", duration=3, is_spell=False, subject_to_sr=False, is_mind_affecting=True, uses=4, spell_level=1))
            if level >= 10:
                aoes.append(AoESpec("Ice Tomb Major Hex", "burst", 1, 10, dmg=round(3 * 4.5 + level, 1), dmg_type="cold", dc=10 + level // 2 + int_m, save_type="fort", half_on_save=True, is_spell=False, subject_to_sr=False, uses=3, spell_level=5))
            else:
                aoes.append(AoESpec("Lightning Bolt", "line", 6, 6, dmg=round(min(10, level) * 3.5, 1), dmg_type="electricity", dc=dc_base + 3, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=3))
            heals.append(HealSpec("Cure Serious Wounds" if level >= 7 else "Cure Moderate Wounds", 1, 13.5 + min(15, level) if level >= 7 else 9.0 + min(10, level), False, 0, uses=2))
            buffs.append(BuffSpec("Blur (Corset)", "self", concealment=0.20, duration=10, uses=2, spell_level=2, duration_minutes=float(level)))
        else:
            if is_meta_wiz:
                fb_dice = min(10, level)
                evok_b = max(1, level // 2)
                if level >= 10:
                    fb_dmg, fb_nm, fb_slv = round(60.0 + 17.5 + evok_b, 1), "Empowered Maximized Fireball", 5
                elif level >= 6:
                    fb_dmg, fb_nm, fb_slv = round(fb_dice * 3.5 * 1.5 + evok_b, 1), "Empowered Fireball", 3
                else:
                    fb_dmg, fb_nm, fb_slv = round(min(5, level) * 3.5 + evok_b, 1), "Compressed Burning Hands", 1
                aoes.append(AoESpec(fb_nm, "burst", 3 if level >= 6 else 2, 16, dmg=fb_dmg, dmg_type="fire", dc=dc_base + fb_slv, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=3, spell_level=fb_slv))
                if level >= 9:
                    aoes.append(AoESpec("Cone of Cold", "cone", 6, 6, dmg=round(min(15, level) * 3.5 + evok_b, 1), dmg_type="cold", dc=dc_base + 5, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=5))
            elif is_drac_sorc:
                drac_per_die = 4.5  # 1d6+1 Draconic Bloodline!
                fb_dice = min(10, level)
                fb_mult = 1.5 if level >= 8 else 1.0
                aoes.append(AoESpec("Empowered Draconic Fireball" if level >= 8 else "Draconic Fireball", "burst", 3, 16, dmg=round(fb_dice * drac_per_die * fb_mult, 1), dmg_type="fire", dc=dc_base + min(5, max_9), save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=4, spell_level=min(5, max_9)))
                if level >= 10:
                    aoes.append(AoESpec("Chain Lightning", "burst", 3, 16, dmg=round(min(15, level) * 3.5, 1), dmg_type="electricity", dc=dc_base + 6, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=6))
            else:
                aoes.append(AoESpec("Cone of Cold" if level >= 9 else "Fireball", "cone" if level >= 9 else "burst", 5 if level >= 9 else 3, 14, dmg=round(min(12, level) * 3.5, 1), dmg_type="cold" if level >= 9 else "fire", dc=dc_base + min(5, max_9), save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=min(5, max_9)))

            controls.append(ControlSpec("Glitterdust", 12, dc_base + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=2))
            if level >= 5:
                ctrl_nm = "Chains of Light" if (primary_class == "arcanist" and level >= 11) else "Slow"
                ctrl_sv = "ref" if "chains" in ctrl_nm.lower() else "will"
                ctrl_eff = "paralyzed" if "chains" in ctrl_nm.lower() else "staggered"
                controls.append(ControlSpec(ctrl_nm, 12, dc_base + min(6, max_9), ctrl_sv, ctrl_eff, duration=3, is_spell=True, subject_to_sr=(ctrl_nm == "Slow"), uses=2, spell_level=min(6, max_9)))
            terrains.append(TerrainSpec("Wall of Stone" if level >= 9 else "Web", "wall" if level >= 9 else "burst", 1 if level >= 9 else 2, 14, difficult=(level < 9), blocks_move=(level >= 9), blocks_los=(level >= 9), dc=dc_base + 2, duration=5, uses=2, spell_level=5 if level >= 9 else 2))
            if level >= 7 and ("conjurer" in bid or "arcanist" in bid):
                summons.append(SummonSpec("Summon Monster VI" if level >= 11 else "Summon Monster IV", spell_level=6 if level >= 11 else 4, creature_name="Dire Wolf", template_name="Celestial", count=1, range_sq=8, duration=level, uses=2, augment_summoning=("augment summoning" in feats_l)))
            buffs.append(BuffSpec("Mage Armor", "self", ac_bonus=4, duration=30, uses=1, spell_level=1, bonus_type="armor", duration_minutes=float(60 * level)))
            buffs.append(BuffSpec("Mirror Image", "self", mirror_images=min(8, 3 + level // 3), duration=10, uses=2, spell_level=2, duration_minutes=float(level)))
            if level >= 5:
                buffs.append(BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))

        if level >= 6:
            is_gr = level >= 11
            controls.append(ControlSpec("Greater Dispel Magic" if is_gr else "Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2 if level >= 10 else 1, spell_level=6 if is_gr else 3))

    # --- 3. FULL DIVINE CASTERS (Cleric, Oracle, Druid, Shaman) ---
    elif primary_class in _FULL_DIVINE:
        cast_m = cha_m if primary_class == "oracle" else wis_m
        dc_base = 10 + cast_m + sf_bon
        if primary_class in ("cleric", "oracle"):
            chan_dice = max(2, (level + 1) // 2)
            chan_uses = 5 if primary_class == "oracle" else 4
            heals.append(HealSpec("Selective Channel Positive Energy", 6, round(chan_dice * 3.5 + (2.0 if primary_class == "oracle" else 0.0), 1), is_aoe_allies=True, radius_sq=6, uses=chan_uses))
            if level >= 11:
                heals.append(HealSpec("Heal", 1, float(min(150, 10 * level)), is_aoe_allies=False, radius_sq=0, uses=2))
            else:
                heals.append(HealSpec("Cure Serious Wounds", 1, round(13.5 + min(15, level), 1), is_aoe_allies=False, radius_sq=0, uses=2))
            buffs.append(BuffSpec("Bless", "allies", atk_bonus=1, duration=10, uses=2, spell_level=1, bonus_type="morale", duration_minutes=float(level)))
            if level >= 5:
                buffs.append(BuffSpec("Prayer", "allies", atk_bonus=1, ac_bonus=1, duration=level, uses=2, spell_level=3, bonus_type="luck", duration_minutes=round(0.1 * level, 2)))
            if level >= 7:
                buffs.append(BuffSpec("Blessing of Fervor", "allies", ac_bonus=2, touch_ac_bonus=2, atk_bonus=2, extra_attack=True, duration=level, uses=2, spell_level=4, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
                wards.add("freedom_of_movement")
            if level >= 9:
                aoes.append(AoESpec("Blade Barrier" if level >= 11 else "Flame Strike", "burst", 2, 14, dmg=round(min(15, level) * 3.5, 1), dmg_type="force" if level >= 11 else "fire", dc=dc_base + min(6, max_9), save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=min(6, max_9)))
            else:
                aoes.append(AoESpec("Sound Burst", "burst", 2, 10, dmg=4.5, dmg_type="sonic", dc=dc_base + 2, save_type="fort", half_on_save=False, is_spell=True, subject_to_sr=True, uses=2, spell_level=2))
            if primary_class == "oracle" and level >= 11:
                controls.append(ControlSpec("Chains of Light", 12, dc_base + 6, "ref", "paralyzed", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=6))
            else:
                controls.append(ControlSpec("Hold Person", 12, dc_base + 2, "will", "paralyzed", duration=2, is_spell=True, subject_to_sr=True, is_mind_affecting=True, uses=2, spell_level=2))
            if level >= 6:
                is_gr = level >= 11
                controls.append(ControlSpec("Greater Dispel Magic" if is_gr else "Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2 if level >= 10 else 1, spell_level=6 if is_gr else 3))
        else:  # Druid & Shaman
            buffs.append(BuffSpec("Barkskin", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)))
            if primary_class == "druid" and level >= 8:
                buffs.append(BuffSpec("Strong Jaw", "self", atk_bonus=1, duration=10, uses=2, spell_level=4, bonus_type="untyped", duration_minutes=float(level)))
            if primary_class == "shaman":
                buffs.append(BuffSpec("Bless", "allies", atk_bonus=1, duration=10, uses=2, spell_level=1, bonus_type="morale", duration_minutes=float(level)))
                controls.append(ControlSpec("Slumber Spirit Hex", 8, 10 + level // 2 + wis_m, "will", "paralyzed", duration=2, is_spell=False, subject_to_sr=False, is_mind_affecting=True, uses=3, spell_level=1))
            aoes.append(AoESpec("Sirocco / Flame Strike" if level >= 9 else "Call Lightning", "burst", 2, 14, dmg=round(min(12, level) * 3.5, 1), dmg_type="fire", dc=dc_base + min(6, max_9), save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=min(6, max_9)))
            controls.append(ControlSpec("Tar Pool" if level >= 10 else "Entangle Bind", 12, dc_base + min(6, max_9), "ref", "staggered" if level >= 10 else "entangled", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=min(6, max_9)))
            terrains.append(TerrainSpec("Wall of Thorns" if level >= 9 else "Entangle", "burst", 2, 12, difficult=True, dc=dc_base + 3, duration=5, uses=1, spell_level=5 if level >= 9 else 1))
            heals.append(HealSpec("Heal" if (primary_class == "shaman" and level >= 11) else "Cure Serious Wounds", 1, float(min(120, 10 * level)) if (primary_class == "shaman" and level >= 11) else round(13.5 + min(15, level), 1), False, 0, uses=2))
            if level >= 6:
                is_gr = level >= 11
                controls.append(ControlSpec("Greater Dispel Magic" if is_gr else "Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2 if level >= 10 else 1, spell_level=6 if is_gr else 3))

    # --- 4. SIX-LEVEL CASTERS (Alchemist, Magus, Inquisitor, Bard, Warpriest, Unchained Summoner, Hunter) ---
    elif primary_class in _SIX_LEVEL_CASTERS:
        if primary_class == "alchemist":
            is_vivi = ("vivisectionist" in bid) or ("valet" in bid)
            buffs.append(BuffSpec("Mutagen (10 min/lvl)", "self", ac_bonus=2 if level < 12 else 4, atk_bonus=2, duration=20, uses=1, spell_level=1, bonus_type="alchemical", duration_minutes=float(10 * level)))
            buffs.append(BuffSpec("Barkskin Extract", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)))
            buffs.append(BuffSpec("Shield Extract", "self", ac_bonus=4, duration=10, uses=2, spell_level=1, bonus_type="shield", duration_minutes=float(level)))
            if level >= 7:
                buffs.append(BuffSpec("Displacement Extract", "self", concealment=0.50, duration=min(12, level), uses=2, spell_level=3, duration_minutes=round(0.1 * level, 2)))
            if level >= 8:
                buffs.append(BuffSpec("Haste Extract", "self", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
            heals.append(HealSpec("Cure Serious Extract" if level >= 7 else "Cure Moderate Extract", 1, round(13.5 + level if level >= 7 else 9.0 + level, 1), False, 0, uses=2))
            if is_vivi and level >= 7:
                c_atk = int(level * 0.75) + str_m + 2
                polymorphs.append(PolymorphSpec(
                    name="Beast Shape II (Dire Tiger)", form_name="Dire Tiger", spell_level=4,
                    target_size="Large", str_bonus=4, dex_bonus=-2, nac_bonus=4, reach_sq=2,
                    grant_pounce=True, grant_grab=True,
                    natural_attacks=(
                        AttackSpec("Tiger Bite", atk=c_atk, dmg=round(9.0 + str_m + 2, 1), dmg_type="piercing", materials=frozenset({"magic"}), has_grab=True, attack_kind="natural"),
                        AttackSpec("Tiger Claw", atk=c_atk, dmg=round(7.0 + str_m + 2, 1), dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural"),
                        AttackSpec("Tiger Claw", atk=c_atk, dmg=round(7.0 + str_m + 2, 1), dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural"),
                    ),
                    duration=level, uses=1,
                ))
        elif primary_class == "bard":
            ic_bon = 1 + (level // 4)
            buffs.append(BuffSpec(f"Inspire Courage +{ic_bon}", "allies", atk_bonus=ic_bon, duration=8, uses=3, spell_level=1, bonus_type="competence", duration_minutes=round(0.1 * level, 2)))
            if level >= 7:
                buffs.append(BuffSpec("Good Hope", "allies", atk_bonus=2, duration=10, uses=2, spell_level=3, bonus_type="morale", duration_minutes=float(level)))
                buffs.append(BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
            controls.append(ControlSpec("Glitterdust", 12, 10 + cha_m + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=2))
            if level >= 7:
                controls.append(ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=1, spell_level=3))
            heals.append(HealSpec("Cure Serious Wounds" if level >= 7 else "Cure Moderate Wounds", 1, round(13.5 + level if level >= 7 else 9.0 + level, 1), False, 0, uses=2))
        elif primary_class == "unchained_summoner":
            dc_base = 10 + cha_m + sf_bon
            buffs.append(BuffSpec("Heroism", "allies", atk_bonus=2, duration=20, uses=2, spell_level=2, bonus_type="morale", duration_minutes=float(10 * level)))
            buffs.append(BuffSpec("Barkskin", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)))
            if level >= 7:
                buffs.append(BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=3, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
            controls.append(ControlSpec("Glitterdust", 12, dc_base + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=2))
            if level >= 7:
                controls.append(ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=1, spell_level=3))
                terrains.append(TerrainSpec("Black Tentacles", "burst", 2, 12, difficult=True, dc=dc_base + 4, duration=5, uses=2, spell_level=4))
        elif primary_class == "magus":
            dc_base = 10 + int_m
            buffs.append(BuffSpec("Shield", "self", ac_bonus=4, duration=10, uses=2, spell_level=1, bonus_type="shield", duration_minutes=float(level)))
            buffs.append(BuffSpec("Mirror Image", "self", mirror_images=min(8, 3 + level // 3), duration=10, uses=2, spell_level=2, duration_minutes=float(level)))
            if level >= 7:
                buffs.append(BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
                aoes.append(AoESpec("Lightning Bolt", "line", 6, 6, dmg=round(min(10, level) * 3.5, 1), dmg_type="electricity", dc=dc_base + 3, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=3))
                controls.append(ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=1, spell_level=3))
        elif primary_class == "warpriest":
            buffs.append(BuffSpec("Divine Favor", "self", atk_bonus=min(3, 1 + level // 3), duration=10, uses=3, spell_level=1, bonus_type="luck", duration_minutes=1.0))
            if level >= 10:
                buffs.append(BuffSpec("Blessing of Fervor", "allies", ac_bonus=2, touch_ac_bonus=2, atk_bonus=2, extra_attack=True, duration=level, uses=2, spell_level=4, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
            heals.append(HealSpec("Fervor Cure", 1, round(max(2, level // 3) * 3.5 + 4, 1), False, 0, uses=4))
            if level >= 7:
                controls.append(ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=1, spell_level=3))
        elif primary_class == "inquisitor":
            buffs.append(BuffSpec("Divine Favor / Judgment", "self", atk_bonus=min(3, 1 + level // 4), ac_bonus=2, duration=10, uses=3, spell_level=1, bonus_type="luck", duration_minutes=1.0))
            heals.append(HealSpec("Cure Moderate Wounds", 1, round(9.0 + min(10, level), 1), False, 0, uses=2))
            if level >= 7:
                controls.append(ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2, spell_level=3))
        elif primary_class == "hunter":
            buffs.append(BuffSpec("Barkskin", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)))
            heals.append(HealSpec("Cure Moderate Wounds", 1, round(9.0 + min(10, level), 1), False, 0, uses=2))

    # --- 5. FOUR-LEVEL CASTERS (Paladin, Ranger, Bloodrager) ---
    elif primary_class in _FOUR_LEVEL_CASTERS:
        if primary_class == "paladin":
            loh_dice = max(2, level // 2)
            heals.append(HealSpec("Lay on Hands", 1, round(loh_dice * 3.5 + 4, 1), False, 0, uses=max(3, level // 2 + 2)))
            buffs.append(BuffSpec("Smite Evil / Divine Favor", "self", atk_bonus=min(4, 1 + level // 3), ac_bonus=2, touch_ac_bonus=2, duration=8, uses=max(2, level // 3), spell_level=1, bonus_type="deflection", duration_minutes=1.0))
        elif primary_class == "ranger" and level >= 7:
            buffs.append(BuffSpec("Barkskin", "self", ac_bonus=min(4, 2 + (level - 3) // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * max(1, level - 3))))
        elif primary_class == "bloodrager":
            if level >= 4:
                buffs.append(BuffSpec("Arcane Bloodrage Blur", "self", concealment=0.20, duration=10, uses=2, spell_level=2, duration_minutes=1.0))
                buffs.append(BuffSpec("Shield", "self", ac_bonus=4, duration=10, uses=2, spell_level=1, bonus_type="shield", duration_minutes=float(level)))
            if level >= 10:
                buffs.append(BuffSpec("Arcane Bloodrage Haste", "self", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=1.0))

    # Boots of Speed universal free-action Haste on verified martials (Lv 9+)
    if "boots of speed" in items_l and level >= 9 and not any("haste" in b.name.lower() for b in buffs):
        buffs.append(BuffSpec("Haste (Boots of Speed)", "self", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=5, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=0.5))

    # Ensure every buff carries duration_minutes
    fixed_buffs = tuple(
        replace(
            b,
            duration_minutes=(
                b.duration_minutes
                if b.duration_minutes > 0.0
                else infer_buff_duration_minutes(b.name, max(1, level), b.duration)
            ),
        )
        for b in buffs
    )

    return {
        "aoes": tuple(aoes),
        "controls": tuple(controls),
        "heals": tuple(heals),
        "buffs": fixed_buffs,
        "terrains": tuple(terrains),
        "summons": tuple(summons),
        "polymorphs": tuple(polymorphs),
        "wards": frozenset(wards),
        "sr_pen": sr_pen,
    }


def compile_build_to_creature(
    build_id_or_doc: Any,
    level: int = 12,
    ruleset: str = "paizo_1pp",
    index: Optional[PF1SystemIndex] = None,
    *,
    owner_slot_idx: int = -1,
    name_override: str = "",
) -> Tuple[CreatureV2, Optional[CreatureV2]]:
    """Compile any of the 41 verified build JSONs into `(hero_spec, optional_dependent_spec)`."""
    doc = load_build_record(build_id_or_doc) if isinstance(build_id_or_doc, str) else dict(build_id_or_doc)
    lvl = max(1, min(20, int(level)))
    eitr = is_eitr_ruleset(ruleset)
    bid = str(doc.get("build_id") or "custom_build")
    label = name_override or str(doc.get("name") or bid)
    role = _infer_tactical_role(doc)

    cls_levels_raw = doc.get("class_levels") or {"class:fighter": 12}
    cls_levels = {_strip_class_prefix(k): int(v) for k, v in cls_levels_raw.items()}
    cls_set = frozenset(cls_levels.keys())
    primary_class = max(cls_levels.items(), key=lambda kv: (kv[1], kv[0]))[0]
    if "druid" in cls_levels and cls_levels["druid"] >= 6:
        primary_class = "druid"

    abilities = _compute_abilities(doc, lvl)
    str_m = (abilities["str"] - 10) // 2
    dex_m = (abilities["dex"] - 10) // 2
    con_m = (abilities["con"] - 10) // 2
    int_m = (abilities["int"] - 10) // 2
    wis_m = (abilities["wis"] - 10) // 2
    cha_m = (abilities["cha"] - 10) // 2

    # Filter feats unlocked at or before `lvl`
    feats_list = [
        str(f.get("feat", "")).strip()
        for f in (doc.get("feats_by_level") or [])
        if int(f.get("level", 1)) <= lvl and str(f.get("feat", "")).strip()
    ]
    feats_l = frozenset(f.lower() for f in feats_list)

    # Parse Level-12 baseline stats and scale cleanly to `lvl`
    l12 = _parse_l12_preview_stats(doc)
    scale = lvl / 12.0
    hp = max(18, int(round(l12["hp"] * scale)))
    bab = max(1, int(round(l12["bab"] * scale)))

    # Avoid double-counting long buffs already baked into combat_summary AC
    raw_ac_12 = l12["ac"]
    ac_str_l = str((doc.get("combat_summary") or {}).get("ac") or "").lower()
    if "cave_ooze" in bid:
        raw_ac_12 = max(18, raw_ac_12 - 4)  # Barkskin +4 is cast via BuffSpec
    elif "valet_craft" in bid or "vivisectionist" in bid:
        raw_ac_12 = max(20, raw_ac_12 - 4)  # Mutagen +4 is cast via BuffSpec
    elif "alchemist_standard_bomber" in bid:
        raw_ac_12 = 26  # Base before Mutagen (+2) and Shield (+4)
    elif ac_str_l.startswith(f"{raw_ac_12} with barkskin") or "in large dire tiger form with extended barkskin" in ac_str_l:
        raw_ac_12 = max(16, raw_ac_12 - 4)

    # Scale AC/Touch/Saves linearly relative to Level 12
    lvl_diff = lvl - 12
    ac_slope = 0.65 if primary_class in _FULL_ARCANE else 1.15
    sv_slope = 0.75 if bid != "l12_11class_franken_save_dip" else 1.2
    ac = max(10 + dex_m, int(round(raw_ac_12 + lvl_diff * ac_slope)))
    touch_ac = max(10 + dex_m, min(ac, int(round(l12["touch_ac"] + lvl_diff * 0.55))))
    ff_ac = max(10, min(ac, int(round(l12["flat_footed_ac"] + lvl_diff * ac_slope))))
    fort = max(1, int(round(l12["fort"] + lvl_diff * sv_slope)))
    ref = max(1, int(round(l12["ref"] + lvl_diff * sv_slope)))
    will = max(1, int(round(l12["will"] + lvl_diff * sv_slope)))
    init_mod = int(round(l12["init_mod"] + min(0, lvl_diff) * 0.25))

    race_l = str(doc.get("race") or "Human").strip().lower()
    is_small = any(sr in race_l for sr in _SMALL_RACES)
    size = "Small" if is_small else "Medium"
    fp = 1
    ctype = "humanoid"
    prec_imm = False
    cond_imm: set = set()

    # Special forms: Cave Ooze Druid & Wildshape Druid
    is_ooze_online = ("cave_ooze" in bid and lvl >= 10)
    is_tiger_ws = ("druid_wildshape" in bid and lvl >= 7)
    if is_ooze_online:
        ctype = "ooze"
        size = "Medium"
        fp = 1
        prec_imm = True
        cond_imm.update({"prone", "trip", "flanking", "paralysis", "sleep", "stun", "polymorph", "critical_hits"})
    elif is_tiger_ws:
        size = "Large"
        fp = 2

    if "paladin" in cls_set:
        cond_imm.update({"frightened", "panicked", "shaken"})
    if "alchemist" in cls_set and lvl >= 10:
        cond_imm.add("poison")

    # Speed & flight
    speed_str = str((doc.get("combat_summary") or {}).get("speed") or "")
    items_l = " ".join(str(it.get("name", "")).lower() for it in (doc.get("items") or []))
    land_ft = _first_int(speed_str, 20 if (is_small or "dwarf" in race_l) else 30)
    if "monk" in primary_class:
        land_ft = 30 + (lvl // 3) * 10
    elif "barbarian" in primary_class or "bloodrager" in primary_class:
        land_ft = max(land_ft, 40)
    elif "cavalier" in primary_class:
        land_ft = 50
    elif is_ooze_online:
        land_ft = 20
    land_sq = max(4, land_ft // 5)

    fly_sq = 0
    if ("winged boots" in items_l or "celestial armor" in items_l or "wings" in speed_str.lower() or "kineticist" in primary_class) and lvl >= 8:
        fly_sq = 12
    elif primary_class in _FULL_ARCANE and lvl >= 9:
        fly_sq = 12

    # Spellbook, Buffs, Controls, Heals
    sb = _build_spellbook_and_buffs(doc, primary_class, cls_set, lvl, abilities, feats_l, role, str_m, dex_m)

    # Offense assembly
    w_info = _detect_weapon_info(doc)
    w_enh = max(1, min(w_info["enh"], 1 + lvl // 4))
    mats = _parse_attack_materials(doc, w_enh)
    routine = doc.get("combat_routine") or {}
    reach_sq = 2 if (w_info["is_reach"] or is_tiger_ws) else 1
    min_reach_sq = 2 if (w_info["is_reach"] and not is_tiger_ws and "lunge" not in feats_l) else None

    melee_full: Tuple[AttackSpec, ...] = ()
    melee_single: Optional[AttackSpec] = None
    ranged_full: Tuple[AttackSpec, ...] = ()
    ranged_single: Optional[AttackSpec] = None
    ranged_range_sq = 0

    has_sneak = any(c in cls_set for c in ("unchained_rogue", "rogue", "slayer")) or ("vivisectionist" in bid) or ("valet" in bid)
    sneak_dice = 0
    if has_sneak:
        sneak_dice = max(1, lvl // 3) if "slayer" in cls_set else max(1, (lvl + 1) // 2)

    has_vital_strike = any("vital strike" in f for f in feats_l)
    has_trip = any("improved trip" in f for f in feats_l)
    has_pounce = is_tiger_ws
    dr_amount = 0
    dr_bypass: FrozenSet[str] = frozenset()
    if "invulnerable_rager" in bid:
        dr_amount = max(2, lvl // 2)
    elif "kineticist" in primary_class:
        dr_amount = max(2, lvl // 2)
        dr_bypass = frozenset({"adamantine"})
    elif is_ooze_online:
        dr_amount = 5
        dr_bypass = frozenset({"piercing"})

    # Case A: Cave Ooze Druid Carnivorous Crystal Slam
    if is_ooze_online:
        ooze_str_m = str_m + 2  # Beast Shape III Medium Ooze (+4 size Str)
        gmf_b = 2 if lvl >= 11 else 1
        pa_pen = -(1 + bab // 4)
        pa_dmg = int(round(3 * (1 + bab // 4)))
        slam_atk = bab + ooze_str_m + gmf_b + 1 + pa_pen
        slam_dmg = round(31.5 + int(ooze_str_m * 1.5) + gmf_b + pa_dmg, 1)
        slam = AttackSpec(
            name="Carnivorous Crystal Slam (7d8)",
            atk=slam_atk,
            dmg=slam_dmg,
            dmg_type="bludgeoning",
            materials=frozenset({"magic", "cold_iron", "silver"}),
            attack_kind="natural",
            is_primary=True,
            bonus_dice_dmg=3.5,
            str_mod=ooze_str_m,
            crit_mult=2.0,
        )
        melee_single = slam
        melee_full = (slam,)

    # Case B: Wildshape Dire Tiger Druid
    elif is_tiger_ws:
        pa_pen = -(1 + bab // 4)
        pa_dmg = 2 * (1 + bab // 4)
        nat_atk = bab + str_m + 3 + pa_pen
        bite = AttackSpec("Dire Tiger Bite", atk=nat_atk, dmg=round(7.0 + str_m + 3 + pa_dmg, 1), dmg_type="piercing", materials=mats, has_grab=True, attack_kind="natural", bonus_dice_dmg=3.5)
        claw = AttackSpec("Dire Tiger Claw", atk=nat_atk, dmg=round(4.5 + str_m + 3 + pa_dmg, 1), dmg_type="slashing", materials=mats, attack_kind="natural", bonus_dice_dmg=3.5)
        melee_full = (bite, claw, claw)
        melee_single = bite

    # Case C: Alchemist Bombers
    elif primary_class == "alchemist" and ("bomb" in bid or role == "ranged"):
        b_dice = max(2, (lvl + 1) // 2)
        b_atk = bab + dex_m + 2
        b_dmg = round(b_dice * 3.5 + max(1, int_m), 1)
        bomb = AttackSpec("Alchemist Bomb", atk=b_atk, dmg=b_dmg, dmg_type="fire", is_touch=True, is_spell=False)
        n_bombs = 1
        if "fast_bombs" in bid and lvl >= 8:
            n_bombs = 4 if lvl >= 11 else 3
        elif lvl >= 8:
            n_bombs = 2
        ranged_full = tuple(replace(bomb, atk=b_atk - (2 if n_bombs >= 3 else 0) - 5 * (k // 2 if n_bombs >= 4 else k)) for k in range(n_bombs))
        ranged_single = bomb
        ranged_range_sq = 10
        dagger = AttackSpec("Mithral Dagger", atk=bab + dex_m, dmg=round(2.5 + str_m, 1), dmg_type="piercing", materials=frozenset({"magic"}))
        melee_full = (dagger,)
        melee_single = dagger

    # Case D: Kineticist Blaster
    elif primary_class == "kineticist":
        bl_dice = max(2, (lvl + 1) // 2)
        overflow = max(1, lvl // 3)
        comp_mult = 2.0 if lvl >= 11 else 1.25
        bl_atk = bab + dex_m + overflow + 1
        comp_dmg = round(bl_dice * 3.5 * comp_mult + con_m + overflow * 2 + (3.5 if lvl >= 9 else 0.0), 1)
        touch_dmg = round(bl_dice * 3.5 * 1.5 + con_m // 2 + overflow * 2, 1)
        phys_bl = AttackSpec("Composite Earth/Air Blast", atk=bl_atk, dmg=comp_dmg, dmg_type="bludgeoning", materials=frozenset({"magic", "adamantine"}))
        elec_bl = AttackSpec("Empowered Electric Blast", atk=bl_atk, dmg=touch_dmg, dmg_type="electricity", is_touch=True, is_spell=False)
        ranged_full = (phys_bl, elec_bl)
        ranged_single = phys_bl
        ranged_range_sq = 16
        melee_single = AttackSpec("Kinetic Blade", atk=bab + dex_m + overflow, dmg=round(bl_dice * 3.5 + con_m, 1), dmg_type="bludgeoning", materials=frozenset({"magic"}))
        melee_full = (melee_single,)

    # Case E: Pure Full Casters (Wizard / Sorcerer / Witch / Arcanist / Caster Cleric / Oracle / Shaman / Summoner)
    elif primary_class in (_FULL_ARCANE | {"oracle", "shaman", "unchained_summoner"}) or "caster_channeler" in bid:
        staff = AttackSpec(w_info["name"] if w_info["name"] != "Masterwork Weapon" else "Quarterstaff", atk=max(1, bab + str_m), dmg=max(2.5, round(3.5 + str_m, 1)), dmg_type="bludgeoning", materials=frozenset({"magic"}))
        melee_full = (staff,)
        melee_single = staff
        ray_atk = bab + dex_m
        ray1 = AttackSpec("Scorching Ray / Shadow Bolt" if primary_class in _FULL_ARCANE else "Sacred Bolt", atk=ray_atk, dmg=round(max(3.5, lvl * 1.2), 1), dmg_type="fire" if primary_class in _FULL_ARCANE else "force", is_touch=True, is_spell=True)
        ray2 = AttackSpec("Acid Splash", atk=ray_atk, dmg=3.5, dmg_type="acid", is_touch=True, is_spell=True)
        ranged_full = (ray1, ray2)
        ranged_single = ray1
        ranged_range_sq = 14

    # Case F: Archers & Switch-Hitters
    elif w_info["is_ranged"] or role == "ranged" or "archer" in bid:
        da_pen = -(1 + bab // 4) if "deadly aim" in feats_l else 0
        da_dmg = 2 * (1 + bab // 4) if "deadly aim" in feats_l else 0
        bane_dmg = 7.0 if (primary_class == "inquisitor" and lvl >= 5) else 0.0
        ic_b = (1 + lvl // 4) if primary_class == "bard" else 0
        bow_atk = bab + dex_m + w_enh + 1 + da_pen + ic_b + (2 if primary_class == "inquisitor" and lvl >= 5 else 0)
        bow_dmg = round(4.5 + max(2, str_m) + w_enh + da_dmg + ic_b + (2 if "weapon specialization" in feats_l else 0), 1)
        has_rapid = "rapid shot" in feats_l
        has_many = "manyshot" in feats_l and lvl >= 6
        rs_pen = -2 if has_rapid else 0
        shots: List[AttackSpec] = []
        shots.append(AttackSpec(w_info["name"], atk=bow_atk + rs_pen, dmg=bow_dmg, dmg_type="piercing", materials=mats, crit_mult=3.0, bonus_dice_dmg=bane_dmg, is_manyshot=has_many))
        if has_rapid:
            shots.append(AttackSpec(w_info["name"], atk=bow_atk + rs_pen, dmg=bow_dmg, dmg_type="piercing", materials=mats, crit_mult=3.0, bonus_dice_dmg=bane_dmg))
        for k in range(1, 1 + (bab - 1) // 5):
            shots.append(AttackSpec(w_info["name"], atk=bow_atk + rs_pen - 5 * k, dmg=bow_dmg, dmg_type="piercing", materials=mats, crit_mult=3.0, bonus_dice_dmg=bane_dmg))
        ranged_full = tuple(shots)
        ranged_single = shots[0]
        ranged_range_sq = 18
        # Switch-hitter gets strong Greatsword backup; pure archers get modest melee backup
        if "switch_hitter" in bid:
            pa_pen = -(1 + bab // 4)
            pa_dmg = 3 * (1 + bab // 4)
            gs_atk = bab + str_m + w_enh + pa_pen
            gs_dmg = round(7.0 + int(str_m * 1.5) + w_enh + pa_dmg, 1)
            melee_full = tuple(AttackSpec("Greatsword", atk=gs_atk - 5 * k, dmg=gs_dmg, dmg_type="slashing", materials=mats, crit_range_min=19, crit_mult=2.0) for k in range(1 + (bab - 1) // 5))
            melee_single = melee_full[0]
        else:
            bk = AttackSpec("Backup Short Sword", atk=bab + str_m, dmg=round(3.5 + str_m, 1), dmg_type="piercing", materials=frozenset({"magic"}))
            melee_full = (bk,)
            melee_single = bk

    # Case G: 11-Class Franken Save Dip (intentionally low offense benchmark!)
    elif bid == "l12_11class_franken_save_dip":
        atk_s = AttackSpec("Unarmed / Dagger", atk=max(1, bab + str_m), dmg=3.5, dmg_type="bludgeoning")
        melee_full = (atk_s,)
        melee_single = atk_s

    # Case H: Martial Frontliners, Tanks, Flankers, Magus, Warpriest, Vivisectionist, Reach Cleric, Hunter
    else:
        uses_dex_dmg = (
            bool(routine.get("dex_to_dmg_sources"))
            or ("swashbuckler" in primary_class)
            or ("urogue" in bid)
            or any(f in feats_l for f in ("dervish dance", "fencing grace", "slashing grace"))
        )
        uses_dex_atk = uses_dex_dmg or ("weapon finesse" in feats_l)
        atk_stat_m = max(str_m, dex_m) if uses_dex_atk else str_m
        dmg_stat_m = max(str_m, dex_m) if uses_dex_dmg else str_m
        is_2h = (routine.get("weapon_grip") == "2h") or ("2h" in bid) or ("greatsword" in bid) or w_info["is_reach"]
        uses_pa = bool(routine.get("active_power_attack")) or ("power attack" in feats_l)
        uses_twf = bool(routine.get("uses_twf")) or ("twf" in bid)
        uses_flurry = bool(routine.get("uses_flurry")) or ("unchained_monk" in primary_class)
        is_vivi = ("vivisectionist" in bid) or ("valet" in bid)
        is_magus = (primary_class == "magus")
        is_cavalier = (primary_class == "cavalier")

        pa_step = 1 + bab // 4
        pa_pen = -pa_step if uses_pa else 0
        pa_dmg = (3 * pa_step if is_2h else 2 * pa_step) if uses_pa else 0
        ff_exempt = int(routine.get("furious_focus_exempt_attacks") or (1 if "furious focus" in feats_l else 0))

        wf_b = (1 if any("weapon focus" in f for f in feats_l) else 0) + (1 if any("greater weapon focus" in f for f in feats_l) else 0)
        ws_b = (2 if any("weapon specialization" in f for f in feats_l) else 0) + (2 if any("greater weapon specialization" in f for f in feats_l) else 0)
        wt_b = max(0, (lvl - 1) // 4) if primary_class == "fighter" else 0
        if "reaper" in bid and lvl >= 10:
            wt_b += 2  # Gloves of Dueling
        rage_atk = 3 if (primary_class in ("barbarian", "bloodrager") and lvl >= 11) else (2 if primary_class in ("barbarian", "bloodrager") else 0)
        rage_dmg = int(rage_atk * 1.5) if is_2h else rage_atk
        precise_dmg = lvl if primary_class == "swashbuckler" else 0
        elec_bonus = round(min(10, lvl) * 1.8, 1) if is_magus else 0.0
        magus_arc_b = (2 if lvl >= 9 else 1) if is_magus else 0

        base_atk = bab + atk_stat_m + w_enh + wf_b + wt_b + rage_atk + magus_arc_b + pa_pen
        die_avg = 7.0 if ("greatsword" in w_info["name"].lower()) else (5.5 if is_2h else 4.5)
        if uses_flurry:
            die_avg = 9.0 if lvl >= 12 else (5.5 if lvl >= 8 else 4.5)
        elif uses_twf:
            die_avg = 2.5
        stat_dmg = int(dmg_stat_m * 1.5) if (is_2h and not uses_twf) else dmg_stat_m
        base_dmg = round(die_avg + stat_dmg + w_enh + ws_b + wt_b + rage_dmg + magus_arc_b + pa_dmg + precise_dmg, 1)
        if is_cavalier:
            # Spirited Charge Lance punch on single/charge hits
            base_dmg = round(base_dmg * 1.8, 1)

        if is_vivi:
            v_atk = bab + max(str_m, dex_m) + w_enh + wf_b + 2
            bite = AttackSpec("Feral Bite", atk=v_atk, dmg=round(5.5 + dmg_stat_m + w_enh + 2, 1), dmg_type="piercing", materials=mats, attack_kind="natural", is_primary=True)
            claw = AttackSpec("Feral Claw", atk=v_atk, dmg=round(4.5 + dmg_stat_m + w_enh + 2, 1), dmg_type="slashing", materials=mats, attack_kind="natural", is_primary=True)
            melee_full = (bite, claw, claw)
            melee_single = bite
        elif uses_twf:
            twf_pen = -2
            n_iter = 1 + (bab - 1) // 5
            n_off = 1 + (1 if lvl >= 6 else 0) + (1 if lvl >= 11 else 0)
            swings: List[AttackSpec] = []
            for k in range(n_iter):
                swings.append(AttackSpec(w_info["name"], atk=base_atk + twf_pen - 5 * k, dmg=base_dmg, dmg_type=w_info["dmg_type"], materials=mats, crit_range_min=w_info["crit_min"], crit_mult=w_info["crit_mult"], limb_id="right_hand", str_mod=atk_stat_m))
                if k < n_off:
                    swings.append(AttackSpec(f"{w_info['name']} (Off)", atk=base_atk + twf_pen - 5 * k - 1, dmg=max(2.0, round(base_dmg - atk_stat_m * 0.5, 1)), dmg_type=w_info["dmg_type"], materials=mats, crit_range_min=w_info["crit_min"], crit_mult=w_info["crit_mult"], limb_id="left_hand", str_mod=atk_stat_m))
            melee_full = tuple(swings)
            melee_single = swings[0]
        elif uses_flurry:
            n_top = 3 if lvl >= 11 else 2
            n_iter = 1 + (bab - 1) // 5
            swings = [
                AttackSpec("Flying Kick Unarmed", atk=base_atk, dmg=base_dmg, dmg_type="bludgeoning", materials=mats, crit_range_min=19 if lvl >= 9 else 20, crit_mult=2.0, attack_kind="natural")
                for _ in range(n_top)
            ]
            for k in range(1, n_iter):
                swings.append(AttackSpec("Flurry Unarmed", atk=base_atk - 5 * k, dmg=base_dmg, dmg_type="bludgeoning", materials=mats, crit_range_min=19 if lvl >= 9 else 20, crit_mult=2.0, attack_kind="natural"))
            melee_full = tuple(swings)
            melee_single = swings[0]
        else:
            n_iter = 1 + (bab - 1) // 5
            swings = []
            for k in range(n_iter):
                atk_k = base_atk - 5 * k + (-pa_pen if k < ff_exempt else 0)
                swings.append(
                    AttackSpec(
                        name=w_info["name"],
                        atk=atk_k,
                        dmg=base_dmg,
                        dmg_type=w_info["dmg_type"],
                        materials=mats,
                        crit_range_min=w_info["crit_min"],
                        crit_mult=w_info["crit_mult"],
                        bonus_dice_dmg=elec_bonus if k == 0 else 0.0,
                        has_trip=has_trip,
                        limb_id="both_hands" if is_2h else "right_hand",
                        str_mod=atk_stat_m,
                    )
                )
            melee_full = tuple(swings)
            melee_single = swings[0]

        # Give melee martials a backup Composite Longbow vs flying monsters
        if not sb["aoes"] and fly_sq == 0:
            bow = AttackSpec("Backup Composite Longbow", atk=max(1, bab + dex_m + 1), dmg=round(4.5 + max(1, str_m), 1), dmg_type="piercing", materials=frozenset({"magic"}) if lvl >= 6 else frozenset())
            ranged_full = (bow,)
            ranged_single = bow
            ranged_range_sq = 16

    # Knowledge & perception skills
    skills = doc.get("skill_ranks") or {}
    perc_ranks = int(skills.get("Perception", max(2, lvl // 2)))
    perc_mod = int(round(perc_ranks * scale)) + wis_m + (5 if "eyes of the eagle" in items_l else 0) + (2 if "gnome" in race_l else 0)
    acro_ranks = int(skills.get("Acrobatics", 0))
    acro_mod = int(round(acro_ranks * scale)) + dex_m
    stealth_ranks = int(skills.get("Stealth", 0))
    stealth_mod = int(round(stealth_ranks * scale)) + dex_m + (4 if is_small else 0)

    k_bonuses: List[Tuple[str, int]] = []
    for k_name, k_tag in (
        ("Knowledge (arcana)", "arcana"),
        ("Knowledge (planes)", "planes"),
        ("Knowledge (dungeoneering)", "dungeoneering"),
        ("Knowledge (religion)", "religion"),
        ("Knowledge (nature)", "nature"),
        ("Knowledge (local)", "local"),
    ):
        if k_name in skills:
            k_bonuses.append((k_tag, int(round(int(skills[k_name]) * scale)) + int_m + 3))
    if not k_bonuses:
        k_bonuses.append(("dungeoneering", lvl // 2 + int_m))

    # Archetype tactical AI weights matching role
    if role == "controller":
        dom_arch, arch_w = 0, (0.85, 0.0, 0.0, 0.15, 0.0, 0.0)
    elif role == "support":
        dom_arch, arch_w = 0, (0.70, 0.15, 0.0, 0.05, 0.0, 0.10)
    elif role == "ranged":
        dom_arch, arch_w = 3, (0.10, 0.05, 0.0, 0.85, 0.0, 0.0)
    elif role == "flanker":
        dom_arch, arch_w = 4, (0.10, 0.25, 0.0, 0.0, 0.65, 0.0)
    elif role == "tank":
        dom_arch, arch_w = 1, (0.10, 0.85, 0.0, 0.0, 0.05, 0.0)
    else:
        dom_arch, arch_w = 1, (0.05, 0.75, 0.0, 0.0, 0.20, 0.0)

    # Appearance visual
    if is_ooze_online:
        armor_vis = "amorphous"
        sil = "ooze"
        weap_vis = "natural_claws"
    elif is_tiger_ws:
        armor_vis = "natural_scales"
        sil = "beast"
        weap_vis = "natural_claws"
    elif primary_class in _FULL_ARCANE or "monk" in primary_class:
        armor_vis = "robes"
        sil = "humanoid"
        weap_vis = "staff_focus" if primary_class in _FULL_ARCANE else "natural_claws"
    elif any("plate" in str(it.get("name", "")).lower() for it in (doc.get("items") or [])):
        armor_vis = "heavy_armor"
        sil = "humanoid"
        weap_vis = w_info["weapon_visual"]
    else:
        armor_vis = "light_armor"
        sil = "humanoid"
        weap_vis = w_info["weapon_visual"]

    tags = set(str(t).lower() for t in (doc.get("tags") or []))
    tags.add(f"role_{role}")
    tags.add(f"build_{bid}")
    tags.add(f"source_{doc.get('_source_collection', 'verified')}")
    if any("combat reflexes" in f for f in feats_l):
        tags.add("combat_reflexes")
    if any("dodge" in f for f in feats_l):
        tags.add("dodge")
    if any("spring attack" in f for f in feats_l):
        tags.add("spring_attack")
    if any("spring-heeled reaping" in f for f in feats_l) and lvl >= 8:
        tags.add("spring_heeled_reaping")
    if "hunter" in cls_set:
        tags.add("pack_flanker")

    aoos = (1 + max(1, dex_m)) if ("combat_reflexes" in tags or role == "tank") else 1

    # Elephant in the Room (2021) feat/flag propagation
    is_martial = role in ("tank", "frontliner", "flanker") and primary_class not in _FULL_ARCANE
    if eitr:
        if is_martial and "Dodge" not in feats_list:
            feats_list.append("Dodge")
            tags.add("dodge")
        if is_martial and "Powerful Maneuvers" not in feats_list and lvl >= 5:
            feats_list.append("Powerful Maneuvers")
        if is_martial and "Deft Maneuvers" not in feats_list and lvl >= 5:
            feats_list.append("Deft Maneuvers")

    cmd = 10 + bab + str_m + dex_m + (-1 if is_small else (1 if size == "Large" else 0)) + (wis_m if "monk" in primary_class else 0) + 2

    hero_spec = CreatureV2(
        name=label,
        cr=float(lvl),
        ctype=ctype,
        size=size,
        footprint=fp,
        hp=hp,
        ac=ac,
        touch_ac=touch_ac,
        flat_footed_ac=ff_ac,
        fort=fort,
        ref=ref,
        will=will,
        cmd=max(12, cmd),
        init_mod=init_mod,
        land_sq=land_sq,
        fly_sq=fly_sq,
        reach_sq=reach_sq,
        min_reach_sq=min_reach_sq,
        melee_full=melee_full,
        melee_single=melee_single,
        ranged_full=ranged_full,
        ranged_single=ranged_single,
        ranged_range_sq=ranged_range_sq,
        aoes=sb["aoes"],
        controls=sb["controls"],
        heals=sb["heals"],
        buffs=sb["buffs"],
        terrains=sb["terrains"],
        summons=sb["summons"],
        polymorphs=sb["polymorphs"],
        dr_amount=dr_amount,
        dr_bypass=dr_bypass,
        sr_pen=sb["sr_pen"],
        precision_immune=prec_imm,
        has_pounce=has_pounce,
        has_trip=has_trip,
        has_sneak=has_sneak,
        sneak_dice=sneak_dice,
        aoos_per_round=aoos,
        acrobatics_mod=acro_mod,
        stealth_mod=stealth_mod,
        perception_mod=perc_mod,
        int_val=abilities["int"],
        wis_val=abilities["wis"],
        int_tier=5 if primary_class in _FULL_ARCANE else (4 if primary_class in (_FULL_DIVINE | _SIX_LEVEL_CASTERS) else 3),
        knowledge_bonuses=tuple(k_bonuses),
        dom_arch=dom_arch,
        arch_w=arch_w,
        appearance=VisibleAppearance(size, fp, sil, armor_vis, weap_vis, fly_sq > 0),
        feats=tuple(feats_list),
        tags=frozenset(tags),
        has_vital_strike=has_vital_strike,
        is_spontaneous_caster=(primary_class in ("sorcerer", "oracle", "bard", "unchained_summoner", "bloodrager", "inquisitor", "hunter")),
        hit_dice=lvl,
        initial_wards=sb["wards"],
        condition_immunities=frozenset(cond_imm),
        str_val=abilities["str"],
        dex_val=abilities["dex"],
        bab=bab,
        use_elephant_in_the_room=eitr,
        has_savage_charge=(eitr and ("reaper" in bid or "charger" in bid)),
        uses_risky_strike=(eitr and is_martial and not bool(routine.get("active_power_attack"))),
        uses_defensive_stance=(eitr and role == "tank"),
    )

    dep_spec = _build_companion_or_eidolon(doc, label, lvl, owner_slot_idx)
    return hero_spec, dep_spec


def build_roster_party(
    build_ids: Sequence[str],
    level: int = 12,
    ruleset: str = "paizo_1pp",
    index: Optional[PF1SystemIndex] = None,
) -> Tuple[List[CreatureV2], List[int]]:
    """Compile 3-8 verified build IDs into `(all_specs, core_slot_indices)` for combat & roguelike runs.

    Linked dependents (Animal Companions, Mounts, Eidolons) are appended after core hero
    slots with `owner_slot_idx` wired to their owner's index in `core_slot_indices`.
    """
    ids = list(build_ids)
    if not (3 <= len(ids) <= 8):
        raise ValueError(f"Roster party must contain 3 to 8 builds, got {len(ids)}")

    # Disambiguate duplicate selections cleanly
    seen_counts: Dict[str, int] = {}
    core_specs: List[CreatureV2] = []
    dep_specs: List[CreatureV2] = []

    for slot_idx, bid in enumerate(ids):
        doc = load_build_record(bid)
        base_name = str(doc.get("name") or bid)
        cnt = seen_counts.get(base_name, 0) + 1
        seen_counts[base_name] = cnt
        disp_name = base_name if cnt == 1 else f"{base_name} #{cnt}"
        hero, dep = compile_build_to_creature(
            doc,
            level=level,
            ruleset=ruleset,
            index=index,
            owner_slot_idx=slot_idx,
            name_override=disp_name,
        )
        core_specs.append(hero)
        if dep is not None:
            dep_specs.append(dep)

    return core_specs + dep_specs, list(range(len(core_specs)))


def describe_roster_party(build_ids: Sequence[str]) -> Dict[str, Any]:
    """Summarize roles, pillar coverage, balance bands, and PI stats for a drafted verified squad."""
    catalog_by_id = {c["build_id"]: c for c in list_roster_catalog()}
    members_meta: List[Dict[str, Any]] = []
    pm_cfgs: List[PartyMemberConfig] = []
    for idx, bid in enumerate(build_ids):
        c = catalog_by_id[bid]
        members_meta.append(c)
        pm_cfgs.append(
            PartyMemberConfig(
                slot_idx=idx,
                class_name=c["class_summary"].split()[0],
                tier="verified_carry" if c["source_collection"] == "verified_benchmarks" else "optimized",
                label=c["name"],
                role=c["role"],
            )
        )
    pillars, balance_score = compute_role_coverage(pm_cfgs)
    mean_pi = round(sum(m["normal_day_pi"] for m in members_meta) / max(1, len(members_meta)), 2)
    return {
        "original_book_verified": False,
        "party_size": len(members_meta),
        "role_pillars_covered": pillars,
        "role_balance_score": balance_score,
        "mean_normal_day_pi": mean_pi,
        "members": members_meta,
    }


__all__ = [
    "ROSTER_COLLECTIONS",
    "ROSTER_PRESETS",
    "build_roster_party",
    "compile_build_to_creature",
    "describe_roster_party",
    "is_eitr_ruleset",
    "list_roster_catalog",
    "load_build_record",
    "normalize_ruleset",
]
