#!/usr/bin/env python3
"""Player-Facing PF1e Build Auditor, Multi-Format Importer & Legality-Verified Upgrade Advisor.

Imports PF1e character sheets from three formats (`repo`, `foundry`, `pathbuilder`, with
automatic detection via `fmt="auto"`), audits them formally with Z3 (67 axioms), optional
Lean 4 v1.3.0, AMF no-gear checks, point-buy, WBL / single-item half-WBL caps, and
`BonusLedger` overlap & errata trap scanning, benchmarks them against the Standard 30
middle-bound yardstick, compares Paizo 1PP vs Elephant in the Room (2021), and proposes
up to 5 concrete, live Z3-verified upgrade prescriptions with exact `gp_delta` and
`normal_day_pi_delta`.

All generated reports and JSON artifacts carry `"original_book_verified": false`.
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import math
import pathlib
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from pf1_sys.build_inventory import (
    WBL_TABLE,
    _ensure_lean_path,
    compute_point_buy,
    entry_to_build_spec,
)
from pf1_sys.build_value_function import (
    BuildCombatProfile,
    BuildValueReport,
    _d20_hit_prob,
    _d20_save_pass_prob,
    evaluate_build_value,
    load_cr_benchmark,
    profile_from_inventory_entry,
)
from pf1_sys.rules_compiler import BonusLedger
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    PF1Catalog,
    verify_build_z3,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
STANDARD_30_DIR = REPO_ROOT / "builds" / "standard_30" / "entries"
STANDARD_30_REGISTRY_PATH = REPO_ROOT / "builds" / "standard_30" / "registry.json"
CUSTOM_GNOME_PATH = REPO_ROOT / "builds" / "custom" / "custom_01_gnome_illusionist_tactician.json"

SCHEMA_VERSION = "1.0.0"
ABILITIES: Tuple[str, ...] = ("str", "dex", "con", "int", "wis", "cha")
VALUE_AXES: Tuple[str, ...] = (
    "offense",
    "defense",
    "saves",
    "action_sustainability",
    "economy_leverage",
    "versatility_resilience",
)
VALID_TACTICAL_ROLES: Tuple[str, ...] = (
    "frontliner",
    "tank",
    "ranged",
    "flanker",
    "support",
    "controller",
)

ALIGNMENT_MAP: Dict[str, str] = {
    "lg": "LG", "lawful good": "LG",
    "ng": "NG", "neutral good": "NG",
    "cg": "CG", "chaotic good": "CG",
    "ln": "LN", "lawful neutral": "LN",
    "n": "N", "tn": "N", "neutral": "N", "true neutral": "N",
    "cn": "CN", "chaotic neutral": "CN",
    "le": "LE", "lawful evil": "LE",
    "ne": "NE", "neutral evil": "NE",
    "ce": "CE", "chaotic evil": "CE",
}

FOUNDRY_SKILL_MAP: Dict[str, str] = {
    "acr": "Acrobatics",
    "apr": "Appraise",
    "blf": "Bluff",
    "clm": "Climb",
    "crf": "Craft",
    "dip": "Diplomacy",
    "dev": "Disable Device",
    "dis": "Disguise",
    "esc": "Escape Artist",
    "fly": "Fly",
    "han": "Handle Animal",
    "hea": "Heal",
    "int": "Intimidate",
    "kar": "Knowledge (arcana)",
    "kdu": "Knowledge (dungeoneering)",
    "ken": "Knowledge (engineering)",
    "kge": "Knowledge (geography)",
    "khi": "Knowledge (history)",
    "klo": "Knowledge (local)",
    "kna": "Knowledge (nature)",
    "kno": "Knowledge (nobility)",
    "kpl": "Knowledge (planes)",
    "kre": "Knowledge (religion)",
    "lin": "Linguistics",
    "per": "Perception",
    "prf": "Perform",
    "pro": "Profession",
    "rid": "Ride",
    "sen": "Sense Motive",
    "slt": "Sleight of Hand",
    "spl": "Spellcraft",
    "ste": "Stealth",
    "sur": "Survival",
    "swm": "Swim",
    "umd": "Use Magic Device",
}

CLASS_HD_AVG: Dict[str, float] = {
    "class:barbarian": 6.5, "class:unchained_barbarian": 6.5,
    "class:fighter": 5.5, "class:paladin": 5.5, "class:antipaladin": 5.5,
    "class:cavalier": 5.5, "class:samurai": 5.5, "class:ranger": 5.5,
    "class:slayer": 5.5, "class:swashbuckler": 5.5, "class:gunslinger": 5.5,
    "class:brawler": 5.5, "class:bloodrager": 5.5, "class:unchained_monk": 5.5,
    "class:monk": 4.5, "class:rogue": 4.5, "class:unchained_rogue": 4.5,
    "class:ninja": 4.5, "class:magus": 4.5, "class:inquisitor": 4.5,
    "class:alchemist": 4.5, "class:bard": 4.5, "class:skald": 4.5,
    "class:warpriest": 4.5, "class:cleric": 4.5, "class:druid": 4.5,
    "class:oracle": 4.5, "class:shaman": 4.5, "class:hunter": 4.5,
    "class:kineticist": 4.5, "class:summoner": 4.5, "class:unchained_summoner": 4.5,
    "class:wizard": 3.5, "class:sorcerer": 3.5, "class:witch": 3.5,
    "class:arcanist": 3.5, "class:psychic": 3.5,
}

FULL_CASTERS: Set[str] = {
    "class:wizard", "class:sorcerer", "class:witch", "class:arcanist",
    "class:cleric", "class:druid", "class:oracle", "class:shaman", "class:psychic",
}

MARTIAL_FULL_ATTACK_CLASSES: Set[str] = {
    "class:fighter", "class:barbarian", "class:unchained_barbarian",
    "class:paladin", "class:antipaladin", "class:ranger", "class:slayer",
    "class:rogue", "class:unchained_rogue", "class:ninja",
    "class:monk", "class:unchained_monk", "class:swashbuckler",
    "class:gunslinger", "class:brawler", "class:magus", "class:inquisitor",
    "class:warpriest", "class:bloodrager", "class:hunter", "class:cavalier",
}

BARKSKIN_ACCESS_MIN_LEVEL: Dict[str, int] = {
    "class:druid": 3,
    "class:shaman": 3,
    "class:alchemist": 4,
    "class:hunter": 4,
    "class:ranger": 7,
}

GMF_ACCESS_MIN_LEVEL: Dict[str, int] = {
    "class:druid": 5,
    "class:hunter": 7,
    "class:ranger": 10,
}

_STANDARD_30_CACHE: Optional[Dict[str, Any]] = None
_CATALOG_CACHE: Optional[PF1Catalog] = None


def _get_catalog(catalog: Optional[PF1Catalog] = None) -> PF1Catalog:
    global _CATALOG_CACHE
    if catalog is not None:
        return catalog
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = PF1Catalog()
    return _CATALOG_CACHE


def load_standard_30_registry() -> Dict[str, Any]:
    """Load and cache `builds/standard_30/registry.json`."""
    global _STANDARD_30_CACHE
    if _STANDARD_30_CACHE is None:
        _STANDARD_30_CACHE = json.loads(STANDARD_30_REGISTRY_PATH.read_text(encoding="utf-8"))
    return _STANDARD_30_CACHE


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")


def _norm_alignment(raw: Any) -> str:
    if not raw:
        return "NG"
    s = str(raw).strip().lower()
    if s in ALIGNMENT_MAP:
        return ALIGNMENT_MAP[s]
    su = s.upper()
    if su in ("LG", "NG", "CG", "LN", "N", "CN", "LE", "NE", "CE"):
        return su
    return "NG"


def _ability_mod(score: int) -> int:
    return (int(score) - 10) // 2


def _infer_slot(name: str, raw_slot: str = "", raw_type: str = "") -> str:
    valid = {
        "head", "headband", "eyes", "shoulders", "neck", "chest", "body",
        "armor", "shield", "belt", "wrists", "hands", "feet", "ring",
        "slotless", "weapon",
    }
    rs = str(raw_slot or "").strip().lower()
    if rs == "rings":
        return "ring"
    if rs == "slotless" or rs == "none":
        pass
    elif rs in valid:
        return rs

    rt = str(raw_type or "").strip().lower()
    nl = str(name or "").strip().lower()

    if "amulet of mighty fists" in nl or "amulet" in nl or "periapt" in nl or "necklace" in nl or "torc" in nl:
        return "neck"
    if "ring of " in nl or nl.startswith("ring ") or "ring," in nl:
        return "ring"
    if "cloak" in nl or "mantle" in nl or "cape" in nl or "pauldrons" in nl:
        return "shoulders"
    if "belt" in nl or "cord" in nl or "baldric" in nl:
        if "baldric" in nl:
            return "chest"
        return "belt"
    if "headband" in nl or "phylactery" in nl or "diadem" in nl:
        return "headband"
    if "jingasa" in nl or "helm" in nl or "hat" in nl or "crown" in nl or "mask" in nl or "sikke" in nl:
        return "head"
    if "eyes of " in nl or "goggles" in nl or "spectacles" in nl or "lenses" in nl:
        return "eyes"
    if "boots" in nl or "shoes" in nl or "sandals" in nl or "slippers" in nl:
        return "feet"
    if "gloves" in nl or "gauntlets" in nl:
        return "hands"
    if "bracers" in nl or "bracelet" in nl:
        return "wrists"
    if "robe" in nl or "vestment" in nl or "corset" in nl:
        return "body"
    if "jacket" in nl or "shirt" in nl and "chain shirt" not in nl or "vest" in nl or "blouse" in nl or "sash" in nl:
        return "chest"
    if any(k in nl for k in ("buckler", "shield")):
        return "shield"
    if any(k in nl for k in (
        "full plate", "breastplate", "chain shirt", "chainmail", "half-plate",
        "scale mail", "studded leather", "leather armor", "hide armor",
        "celestial armor", "haramaki", "kikko", "banded mail", "splint mail",
    )):
        return "armor"
    if any(k in nl for k in (
        "ioun stone", "haversack", "bag of holding", "quiver", "rod", "pearl of power",
        "runestone of power", "boro bead", "wand of", "potion of", "elixir of",
        "scroll", "page of spell", "wayfinder",
    )):
        return "slotless"
    if rt == "weapon" or any(k in nl for k in (
        "sword", "greatsword", "falchion", "rapier", "scimitar", "kukri", "dagger",
        "longbow", "shortbow", "crossbow", "guisarme", "bardiche", "longspear",
        "lance", "warhammer", "morningstar", "axe", "greataxe", "battleaxe",
        "flail", "glaive", "halberd", "mace", "spear", "trident", "earth breaker",
        "nodachi", "katana", "wakizashi", "starknife", "estoc", "bow",
    )):
        return "weapon"
    if rt == "armor":
        return "armor"
    if rt == "shield":
        return "shield"
    if rs in valid:
        return rs
    return "slotless"


def _parse_ability_bonuses_from_name(name: str) -> Dict[str, int]:
    nl = str(name or "").lower()
    m = re.search(r"\+(\d+)", nl)
    if not m:
        return {}
    val = int(m.group(1))
    if val not in (2, 4, 6):
        return {}
    if "belt of giant strength" in nl:
        return {"str": val}
    if "belt of incredible dexterity" in nl:
        return {"dex": val}
    if "belt of mighty constitution" in nl:
        return {"con": val}
    if "belt of physical perfection" in nl:
        return {"str": val, "dex": val, "con": val}
    if "belt of physical might" in nl:
        stats: Dict[str, int] = {}
        for ab in ("str", "dex", "con"):
            if re.search(rf"\b{ab}\b", nl):
                stats[ab] = val
        if len(stats) == 2:
            return stats
        return {"str": val, "con": val}
    if "headband of vast intelligence" in nl:
        return {"int": val}
    if "headband of inspired wisdom" in nl:
        return {"wis": val}
    if "headband of alluring charisma" in nl:
        return {"cha": val}
    if "headband of mental superiority" in nl:
        return {"int": val, "wis": val, "cha": val}
    if "headband of mental prowess" in nl:
        stats = {}
        for ab in ("int", "wis", "cha"):
            if re.search(rf"\b{ab}\b", nl):
                stats[ab] = val
        if len(stats) == 2:
            return stats
        return {"int": val, "wis": val}
    return {}


_SPECIAL_ABILITY_EQUIV: Dict[str, int] = {
    "keen": 1,
    "furious": 1,
    "frost": 1,
    "flaming": 1,
    "shock": 1,
    "corrosive": 1,
    "bane": 1,
    "agile": 1,
    "cruel": 1,
    "ghost touch": 1,
    "merciful": 1,
    "seeking": 1,
    "adaptive": 0,  # flat +1,000 gp
    "holy": 2,
    "unholy": 2,
    "anarchic": 2,
    "axiomatic": 2,
    "impact": 2,
    "speed": 3,
    "wild": 3,
    "fortification": 1,
}


def _estimate_canonical_item_cost(
    name: str,
    slot: str,
    ability_bonuses: Dict[str, int],
    base_enhancement: int,
    special_equiv: int,
    is_mithral: bool,
    armor_weight: Optional[str],
    catalog: Optional[PF1Catalog] = None,
) -> int:
    nl = str(name or "").lower()
    fixed_table = {
        "boots of speed": 12000,
        "winged boots": 16000,
        "boots of striding and springing": 5500,
        "handy haversack": 2000,
        "efficient quiver": 1800,
        "jingasa of the fortunate soldier": 5000,
        "cracked dusty rose prism ioun stone": 500,
        "dusty rose prism ioun stone": 5000,
        "cracked pale green prism ioun stone": 4000,
        "pale green prism ioun stone": 30000,
        "eyes of the eagle": 2500,
        "gloves of dueling": 15000,
        "gloves of reconnaissance": 2000,
        "hat of disguise": 1800,
        "ring of sustenance": 2500,
        "ring of feather falling": 2200,
        "monk's robe": 13000,
        "robe of arcane heritage": 16000,
        "bane baldric": 10000,
        "dervish sikke": 10000,
        "celestial armor": 22400,
        "sash of the war champion": 4000,
        "druid's vestment": 3750,
        "gauntlets of the skilled maneuver": 4000,
        "sipping jacket": 5000,
        "wand of cure light wounds": 750,
        "wand of mage armor": 750,
    }
    for k, price in fixed_table.items():
        if k in nl:
            return price

    if "cloak of resistance" in nl:
        m = re.search(r"\+(\d+)", nl)
        n = int(m.group(1)) if m else 1
        return n * n * 1000
    if "ring of protection" in nl or "amulet of natural armor" in nl:
        m = re.search(r"\+(\d+)", nl)
        n = int(m.group(1)) if m else 1
        return n * n * 2000
    if "bracers of armor" in nl:
        m = re.search(r"\+(\d+)", nl)
        n = int(m.group(1)) if m else 1
        return n * n * 1000
    if "amulet of mighty fists" in nl:
        tot = max(1, base_enhancement + special_equiv)
        return tot * tot * 4000
    if ability_bonuses:
        vals = list(ability_bonuses.values())
        n = max(vals)
        if len(vals) == 1:
            return n * n * 1000
        if len(vals) == 2:
            return n * n * 2500
        return n * n * 4000
    if slot == "weapon":
        tot = base_enhancement + special_equiv
        enh_cost = (tot * tot * 2000) if tot > 0 else 0
        extra = 1000 if "adaptive" in nl else 0
        extra += 3000 if "adamantine" in nl else 0
        mwk = 300 if (tot > 0 or "masterwork" in nl) else 0
        return enh_cost + extra + mwk + 50
    if slot == "armor":
        tot = base_enhancement + special_equiv
        enh_cost = (tot * tot * 1000) if tot > 0 else 0
        base_armor = 1500 if "full plate" in nl else (200 if "breastplate" in nl else 100)
        mat = 0
        if is_mithral:
            mat = 9000 if armor_weight == "heavy" else (4000 if armor_weight == "medium" else 1000)
        elif tot > 0 or "masterwork" in nl:
            mat = 150
        return enh_cost + base_armor + mat
    if slot == "shield":
        tot = base_enhancement + special_equiv
        enh_cost = (tot * tot * 1000) if tot > 0 else 0
        mat = 1000 if is_mithral else (150 if tot > 0 else 0)
        return enh_cost + mat + 20
    if "metamagic rod" in nl:
        if "quicken" in nl:
            return 35000 if "lesser" in nl else 75500
        if "persistent" in nl or "empower" in nl:
            return 9000 if "lesser" in nl else 32500
        return 3000 if "lesser" in nl else 11000
    if "pearl of power" in nl or "boro bead" in nl:
        m = re.search(r"(\d+)", nl)
        lvl = int(m.group(1)) if m else 1
        return lvl * lvl * 1000

    if catalog is not None:
        rec = catalog.resolve_item(name)
        if rec and rec.get("price_gp"):
            return int(rec["price_gp"])
    return 0


def _normalize_item_dict(
    name: str,
    *,
    raw_slot: str = "",
    raw_cost: Optional[Union[int, float]] = None,
    raw_type: str = "",
    ability_bonuses: Optional[Dict[str, int]] = None,
    base_enhancement: Optional[int] = None,
    special_abilities: Optional[List[str]] = None,
    armor_weight: Optional[str] = None,
    is_mithral: Optional[bool] = None,
    notes: str = "",
    catalog: Optional[PF1Catalog] = None,
    diagnostics: Optional[List[str]] = None,
) -> Dict[str, Any]:
    clean_name = str(name or "Unknown Item").strip()
    nl = clean_name.lower()
    slot = _infer_slot(clean_name, raw_slot, raw_type)

    ab_bon = dict(ability_bonuses or {})
    if not ab_bon:
        ab_bon = _parse_ability_bonuses_from_name(clean_name)

    mith = bool(is_mithral) if is_mithral is not None else ("mithral" in nl)

    a_weight = armor_weight
    if slot == "armor" and not a_weight:
        if any(k in nl for k in ("full plate", "half-plate", "banded mail", "splint mail")):
            a_weight = "heavy"
        elif any(k in nl for k in ("breastplate", "scale mail", "chainmail", "hide")):
            a_weight = "medium"
        else:
            a_weight = "light"

    specs = list(special_abilities or [])
    if not specs and slot in ("weapon", "armor", "shield", "neck"):
        for sp_k in _SPECIAL_ABILITY_EQUIV:
            if sp_k == "wild" and slot != "armor":
                continue
            if re.search(rf"\b{re.escape(sp_k)}\b", nl):
                specs.append(sp_k.title())

    sp_eq = sum(_SPECIAL_ABILITY_EQUIV.get(s.lower(), 0) for s in specs)

    enh = base_enhancement
    if enh is None:
        if slot in ("weapon", "armor", "shield") or "amulet of mighty fists" in nl:
            m = re.search(r"\+(\d+)", nl)
            enh = int(m.group(1)) if m else 0
        else:
            enh = 0

    cost = int(round(float(raw_cost))) if (raw_cost is not None and float(raw_cost) > 0) else 0
    if cost <= 0:
        est = _estimate_canonical_item_cost(
            clean_name, slot, ab_bon, int(enh), sp_eq, mith, a_weight, catalog
        )
        if est > 0:
            cost = est
            if diagnostics is not None:
                diagnostics.append(f"Inferred canonical cost {cost:,} gp for '{clean_name}' (missing price).")

    item_obj: Dict[str, Any] = {
        "name": clean_name,
        "slot": slot,
        "cost_gp": cost,
        "notes": notes,
    }
    if ab_bon:
        item_obj["ability_bonuses"] = {k: int(v) for k, v in ab_bon.items()}
    if enh > 0:
        item_obj["base_enhancement"] = int(enh)
    if sp_eq > 0:
        item_obj["special_equiv"] = int(sp_eq)
    if specs:
        item_obj["special_abilities"] = specs
    if a_weight:
        item_obj["armor_weight"] = a_weight
    if mith:
        item_obj["is_mithral"] = True
    return item_obj


# ============================================================================
# 1. Multi-Format Sheet Importers (`repo`, `foundry`, `pathbuilder`, `auto`)
# ============================================================================

def detect_sheet_format(raw: Dict[str, Any]) -> str:
    """Auto-detect sheet JSON format: `'repo'`, `'foundry'`, or `'pathbuilder'`."""
    if not isinstance(raw, dict):
        raise ValueError("Build sheet JSON must be a JSON object.")

    if "class_levels" in raw and "base_abilities" in raw:
        return "repo"

    if isinstance(raw.get("build"), dict):
        b = raw["build"]
        if any(k in b for k in ("abilities", "class", "classes", "feats", "ancestry", "race")):
            return "pathbuilder"

    sys_blk = raw.get("system") if isinstance(raw.get("system"), dict) else raw.get("data")
    if isinstance(sys_blk, dict) and any(
        k in sys_blk for k in ("abilities", "details", "attributes", "skills")
    ):
        return "foundry"
    if isinstance(raw.get("items"), list) and raw.get("items"):
        first = raw["items"][0]
        if isinstance(first, dict) and first.get("type") in (
            "class", "feat", "equipment", "weapon", "loot", "race", "consumable", "spell"
        ):
            return "foundry"

    if any(k in raw for k in ("class", "classes")) and ("abilities" in raw or "feats" in raw):
        return "pathbuilder"

    raise ValueError(
        "Unable to auto-detect sheet format; expected native repo JSON, Foundry VTT PF1e Actor JSON, "
        "or Pathbuilder-style JSON."
    )


def _infer_racial_bonuses(
    race_name: str,
    base_abilities: Dict[str, int],
    explicit_racial: Optional[Dict[str, int]],
    catalog: PF1Catalog,
    diagnostics: List[str],
) -> Dict[str, int]:
    if explicit_racial:
        return {k.lower(): int(v) for k, v in explicit_racial.items() if k.lower() in ABILITIES}

    r_rec = catalog.races.get(race_name.strip().lower()) or catalog.races.get(f"race:{_slug(race_name)}")
    if r_rec:
        mods = {k.lower(): int(v) for k, v in (r_rec.get("ability_mods") or {}).items() if k.lower() in ABILITIES}
        if mods:
            return mods
        if r_rec.get("flexible_ability_plus2"):
            # Pick the highest ability score that yields a valid PF1e point buy
            best_ab = max(ABILITIES, key=lambda ab: int(base_abilities.get(ab, 10)))
            for cand_ab in sorted(ABILITIES, key=lambda ab: int(base_abilities.get(ab, 10)), reverse=True):
                pb = compute_point_buy(base_abilities, {cand_ab: 2})
                if pb is not None and 10 <= pb <= 25:
                    best_ab = cand_ab
                    break
            diagnostics.append(f"Inferred flexible racial +2 bonus on {best_ab.upper()} for {race_name}.")
            return {best_ab: 2}
    return {}


def _infer_level_up_bumps(
    raw_abilities: Dict[str, int],
    level: int,
    racial_bonuses: Dict[str, int],
    explicit_bumps: Optional[Dict[str, str]],
    diagnostics: List[str],
) -> Tuple[Dict[str, int], Dict[str, str]]:
    """Split level-4/8/12/16/20 bumps off ability totals when an export bundles them together."""
    if explicit_bumps:
        return dict(raw_abilities), dict(explicit_bumps)

    n_bumps = level // 4
    if n_bumps <= 0:
        return dict(raw_abilities), {}

    # Check if raw_abilities already has a clean point buy <= 25 with no bumps subtracted
    pb_as_is = compute_point_buy(raw_abilities, racial_bonuses)
    max_pre_racial = max(int(raw_abilities.get(ab, 10)) - int(racial_bonuses.get(ab, 0)) for ab in ABILITIES)
    if max_pre_racial <= 18 and pb_as_is is not None and pb_as_is <= 22:
        # Likely already starting base abilities; still assign nominal level-up bumps to highest stat
        top_ab = max(ABILITIES, key=lambda ab: int(raw_abilities.get(ab, 10)))
        bumps = {f"level_{4 * i}": top_ab for i in range(1, n_bumps + 1)}
        diagnostics.append(
            f"Export omitted explicit level_up_bumps; kept starting abilities and assigned +{n_bumps} bumps to {top_ab.upper()}."
        )
        return dict(raw_abilities), bumps

    # Otherwise peel off n_bumps from highest scores (above racial+18 first) to recover base scores
    base = {ab: int(raw_abilities.get(ab, 10)) for ab in ABILITIES}
    bumps = {}
    for i in range(1, n_bumps + 1):
        cand = max(
            ABILITIES,
            key=lambda ab: (base[ab] - int(racial_bonuses.get(ab, 0)), base[ab]),
        )
        if base[cand] > 8:
            base[cand] -= 1
            bumps[f"level_{4 * i}"] = cand
    diagnostics.append(
        f"Separated {n_bumps} level-up ability bumps ({', '.join(f'{k}:{v.upper()}' for k, v in bumps.items())}) "
        f"from imported total scores."
    )
    return base, bumps


def _resolve_class_id(raw_name: str, catalog: PF1Catalog, diagnostics: List[str]) -> str:
    clean = re.sub(r"\s*\([^)]*\)\s*", " ", str(raw_name or "")).strip()
    crec = catalog.resolve_class(clean)
    if crec:
        return str(crec["id"])
    # Handle common abbreviations / alternate spellings
    aliases = {
        "urogue": "class:unchained_rogue",
        "rogue (unchained)": "class:unchained_rogue",
        "unchained rogue": "class:unchained_rogue",
        "umonk": "class:unchained_monk",
        "monk (unchained)": "class:unchained_monk",
        "unchained monk": "class:unchained_monk",
        "ubarbarian": "class:unchained_barbarian",
        "barbarian (unchained)": "class:unchained_barbarian",
        "usummoner": "class:unchained_summoner",
        "summoner (unchained)": "class:unchained_summoner",
    }
    lk = str(raw_name or "").strip().lower()
    if lk in aliases:
        return aliases[lk]
    fallback = f"class:{_slug(clean)}"
    diagnostics.append(f"Class '{raw_name}' not found verbatim in catalog; mapped to '{fallback}'.")
    return fallback


def _extract_archetypes_from_class_name(raw_name: str, catalog: PF1Catalog) -> List[str]:
    found: List[str] = []
    for m in re.finditer(r"\(([^)]+)\)", str(raw_name or "")):
        chunk = m.group(1).strip()
        if chunk.lower() in ("unchained", "core"):
            continue
        for part in re.split(r"[,/&]+", chunk):
            cand = part.strip()
            if cand and catalog.resolve_archetype(cand):
                found.append(cand)
    return found


def import_repo_entry(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str], bool]:
    """Import native repository build JSON (`builds/entries/`, `builds/standard_30/entries/`, `builds/custom/`)."""
    entry = copy.deepcopy(raw)
    diagnostics: List[str] = []
    entry.setdefault("schema_version", SCHEMA_VERSION)
    entry.setdefault("category", "player_viable")
    entry.setdefault("ruleset", "paizo_1pp")
    entry.setdefault("tags", [])
    entry.setdefault("archetypes", [])
    entry.setdefault("traits", [])
    entry.setdefault("drawbacks", [])
    entry.setdefault("skill_ranks", {})
    entry.setdefault("gear_ability_bonuses", {})
    entry.setdefault("level_up_bumps", {})
    entry.setdefault("tactics", [])
    entry.setdefault("raw_notes", [])
    entry["original_book_verified"] = False
    pin_feats = all(row.get("level") is not None for row in (entry.get("feats_by_level") or []))
    return entry, diagnostics, pin_feats


def import_foundry_actor(
    raw: Dict[str, Any],
    catalog: Optional[PF1Catalog] = None,
) -> Tuple[Dict[str, Any], List[str], bool]:
    """Import a Foundry VTT PF1e Actor export JSON into canonical repo build schema."""
    cat = _get_catalog(catalog)
    diagnostics: List[str] = []
    sys_blk = raw.get("system") if isinstance(raw.get("system"), dict) else (raw.get("data") or {})
    if not isinstance(sys_blk, dict):
        sys_blk = {}
        diagnostics.append("Foundry actor missing `system` block; using item-derived defaults.")

    name = str(raw.get("name") or "Imported Foundry Character").strip()
    details = sys_blk.get("details") or {}
    alignment = _norm_alignment(details.get("alignment"))
    if not details.get("alignment"):
        diagnostics.append("Missing `system.details.alignment`; defaulted to 'NG'.")

    items_raw = raw.get("items") or []
    class_levels: Dict[str, int] = {}
    archetypes: List[str] = []
    race_name: Optional[str] = None
    explicit_racial: Dict[str, int] = {}
    feats_by_level: List[Dict[str, Any]] = []
    traits: List[str] = []
    drawbacks: List[str] = []
    equip_items: List[Dict[str, Any]] = []
    has_explicit_feat_levels = True

    for obj in items_raw:
        if not isinstance(obj, dict):
            continue
        itype = str(obj.get("type") or "").strip().lower()
        iname = str(obj.get("name") or "").strip()
        isys = obj.get("system") if isinstance(obj.get("system"), dict) else (obj.get("data") or {})
        if not isinstance(isys, dict):
            isys = {}

        if itype == "race":
            race_name = iname or race_name
            for ch in isys.get("changes") or []:
                if not isinstance(ch, dict):
                    continue
                tgt = str(ch.get("target") or ch.get("subTarget") or "").strip().lower()
                if tgt in ABILITIES:
                    try:
                        val = int(float(ch.get("formula", 0)))
                        explicit_racial[tgt] = explicit_racial.get(tgt, 0) + val
                    except (ValueError, TypeError):
                        pass
        elif itype == "class":
            lvl = int(isys.get("level") or isys.get("levels") or 1)
            cid = _resolve_class_id(iname or str(isys.get("tag") or "fighter"), cat, diagnostics)
            class_levels[cid] = class_levels.get(cid, 0) + max(1, lvl)
            for arch in _extract_archetypes_from_class_name(iname, cat):
                if arch not in archetypes:
                    archetypes.append(arch)
            raw_arch = isys.get("archetype") or isys.get("archetypes")
            if isinstance(raw_arch, str) and raw_arch.strip():
                archetypes.append(raw_arch.strip())
            elif isinstance(raw_arch, list):
                for a in raw_arch:
                    if str(a).strip():
                        archetypes.append(str(a).strip())
        elif itype == "feat":
            sub = str(isys.get("subType") or isys.get("featType") or "feat").strip().lower()
            if sub == "trait":
                if iname:
                    traits.append(iname)
            elif sub == "drawback":
                if iname:
                    drawbacks.append(iname)
            elif sub in ("classfeat", "racial", "template", "misc"):
                continue
            else:
                flv = isys.get("level")
                if flv is None:
                    has_explicit_feat_levels = False
                feats_by_level.append({
                    "level": int(flv) if flv is not None else 1,
                    "feat": iname,
                    "purpose": str(isys.get("description", {}).get("value", "") if isinstance(isys.get("description"), dict) else "")[:120],
                    "_level_inferred": flv is None,
                })
        elif itype in ("equipment", "weapon", "loot", "consumable"):
            equipped = isys.get("equipped")
            if equipped is False and itype in ("equipment", "weapon"):
                diagnostics.append(f"Skipped unequipped Foundry item '{iname}'.")
                continue
            qty = max(1, int(isys.get("quantity") or 1))
            price = isys.get("price")
            total_price = (float(price) * qty) if price is not None else None
            raw_slot = str(isys.get("slot") or isys.get("equipmentSubtype") or "")
            raw_enh = isys.get("enh")
            if raw_enh is None and isinstance(isys.get("armor"), dict):
                raw_enh = isys["armor"].get("enh")
            ab_bon: Dict[str, int] = {}
            for ch in isys.get("changes") or []:
                if not isinstance(ch, dict):
                    continue
                tgt = str(ch.get("target") or ch.get("subTarget") or "").strip().lower()
                mod_t = str(ch.get("modifier") or ch.get("type") or "enh").strip().lower()
                if tgt in ABILITIES and mod_t in ("enh", "enhancement", ""):
                    try:
                        ab_bon[tgt] = max(ab_bon.get(tgt, 0), int(float(ch.get("formula", 0))))
                    except (ValueError, TypeError):
                        pass
            mat = str(isys.get("material", {}).get("normal", {}).get("value", "") if isinstance(isys.get("material"), dict) else isys.get("material") or "").lower()
            norm_it = _normalize_item_dict(
                iname,
                raw_slot=raw_slot,
                raw_cost=total_price,
                raw_type=itype,
                ability_bonuses=ab_bon or None,
                base_enhancement=int(raw_enh) if raw_enh is not None else None,
                is_mithral=("mithral" in mat or "mithral" in iname.lower()),
                notes=f"Imported from Foundry ({itype})",
                catalog=cat,
                diagnostics=diagnostics,
            )
            equip_items.append(norm_it)

    if not race_name:
        r_det = details.get("race")
        race_name = str(r_det.get("name") if isinstance(r_det, dict) else (r_det or "Human")).strip() or "Human"
        if not r_det:
            diagnostics.append("Missing race item/detail; defaulted to 'Human'.")

    if not class_levels:
        lvl_fb = details.get("level")
        lvl_int = int(lvl_fb.get("value", 1)) if isinstance(lvl_fb, dict) else int(lvl_fb or 1)
        class_levels = {"class:fighter": max(1, lvl_int)}
        diagnostics.append(f"No Foundry class items found; defaulted to Fighter {max(1, lvl_int)}.")

    level = sum(class_levels.values())

    # Aggregate gear ability bonuses from equipped Belt/Headband items
    gear_ability_bonuses: Dict[str, int] = {}
    for it in equip_items:
        for ab, val in (it.get("ability_bonuses") or {}).items():
            gear_ability_bonuses[ab] = max(gear_ability_bonuses.get(ab, 0), int(val))

    # Abilities
    ab_blk = sys_blk.get("abilities") or {}
    raw_ab: Dict[str, int] = {}
    for ab in ABILITIES:
        cell = ab_blk.get(ab)
        if isinstance(cell, dict):
            if cell.get("base") is not None:
                raw_ab[ab] = int(cell["base"])
            elif cell.get("value") is not None:
                val = int(cell["value"])
                tot = cell.get("total")
                # If value == total and gear bonus exists and value > 18, subtract gear
                if tot is not None and int(tot) == val and gear_ability_bonuses.get(ab, 0) > 0 and val - gear_ability_bonuses[ab] >= 7:
                    raw_ab[ab] = val - gear_ability_bonuses[ab]
                else:
                    raw_ab[ab] = val
            elif cell.get("total") is not None:
                raw_ab[ab] = max(7, int(cell["total"]) - gear_ability_bonuses.get(ab, 0))
            else:
                raw_ab[ab] = 10
                diagnostics.append(f"Missing ability '{ab}'; defaulted to 10.")
        elif isinstance(cell, (int, float)):
            raw_ab[ab] = int(cell)
        else:
            raw_ab[ab] = 10
            diagnostics.append(f"Missing ability '{ab}'; defaulted to 10.")

    racial_bonuses = _infer_racial_bonuses(race_name, raw_ab, explicit_racial or None, cat, diagnostics)
    base_abilities, level_up_bumps = _infer_level_up_bumps(raw_ab, level, racial_bonuses, None, diagnostics)

    # Skills
    skill_ranks: Dict[str, int] = {}
    for sk_key, sk_val in (sys_blk.get("skills") or {}).items():
        if isinstance(sk_val, dict):
            rk = int(sk_val.get("rank") or sk_val.get("ranks") or 0)
            if rk > 0:
                sk_name = FOUNDRY_SKILL_MAP.get(sk_key.lower(), str(sk_val.get("name") or sk_key))
                skill_ranks[sk_name] = rk
            for sub_k, sub_v in (sk_val.get("subSkills") or {}).items():
                if isinstance(sub_v, dict) and int(sub_v.get("rank") or 0) > 0:
                    parent = FOUNDRY_SKILL_MAP.get(sk_key.lower(), sk_key.title())
                    sub_nm = str(sub_v.get("name") or sub_k)
                    skill_ranks[f"{parent} ({sub_nm})"] = int(sub_v["rank"])
        elif isinstance(sk_val, (int, float)) and int(sk_val) > 0:
            sk_name = FOUNDRY_SKILL_MAP.get(sk_key.lower(), sk_key)
            skill_ranks[sk_name] = int(sk_val)

    # Preserve explicit Foundry combat attributes if present
    attrs = sys_blk.get("attributes") or {}
    foundry_overrides: Dict[str, Any] = {}
    if isinstance(attrs.get("hp"), dict) and attrs["hp"].get("max"):
        foundry_overrides["hp"] = int(attrs["hp"]["max"])
    if isinstance(attrs.get("ac"), dict):
        ac_blk = attrs["ac"]
        if isinstance(ac_blk.get("normal"), dict) and ac_blk["normal"].get("total") is not None:
            foundry_overrides["ac"] = int(ac_blk["normal"]["total"])
        if isinstance(ac_blk.get("touch"), dict) and ac_blk["touch"].get("total") is not None:
            foundry_overrides["touch_ac"] = int(ac_blk["touch"]["total"])
        if isinstance(ac_blk.get("flatFooted"), dict) and ac_blk["flatFooted"].get("total") is not None:
            foundry_overrides["flat_footed_ac"] = int(ac_blk["flatFooted"]["total"])
    saves_blk = attrs.get("savingThrows") or attrs.get("saves") or {}
    if isinstance(saves_blk, dict):
        for sv in ("fort", "ref", "will"):
            sv_obj = saves_blk.get(sv)
            if isinstance(sv_obj, dict) and sv_obj.get("total") is not None:
                foundry_overrides[sv] = int(sv_obj["total"])
            elif isinstance(sv_obj, (int, float)):
                foundry_overrides[sv] = int(sv_obj)
    if isinstance(attrs.get("init"), dict) and attrs["init"].get("total") is not None:
        foundry_overrides["initiative"] = int(attrs["init"]["total"])

    if not has_explicit_feat_levels and feats_by_level:
        diagnostics.append(
            "Foundry feats lacked explicit acquisition levels; Z3 will synthesize a legal feat schedule."
        )

    entry: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "build_id": f"foundry_{_slug(name)}",
        "name": name,
        "category": "player_viable",
        "ruleset": "paizo_1pp",
        "role": "Imported Foundry Character",
        "tags": ["imported", "foundry-vtt"],
        "summary": f"Imported from Foundry VTT PF1e Actor JSON ({race_name}, Level {level}).",
        "level": level,
        "race": race_name,
        "alignment": alignment,
        "class_levels": class_levels,
        "archetypes": archetypes,
        "racial_ability_bonuses": racial_bonuses,
        "base_abilities": base_abilities,
        "level_up_bumps": level_up_bumps,
        "gear_ability_bonuses": gear_ability_bonuses,
        "traits": traits,
        "drawbacks": drawbacks,
        "feats_by_level": feats_by_level,
        "skill_ranks": skill_ranks,
        "items": equip_items,
        "single_item_half_wbl_cap": True,
        "check_amf_no_gear": True,
        "combat_summary": {},
        "tactics": [],
        "raw_notes": [f"Imported from Foundry VTT PF1e JSON. {len(diagnostics)} diagnostic notes."],
        "original_book_verified": False,
        "_import_overrides": foundry_overrides,
    }
    return entry, diagnostics, has_explicit_feat_levels


def import_pathbuilder_sheet(
    raw: Dict[str, Any],
    catalog: Optional[PF1Catalog] = None,
) -> Tuple[Dict[str, Any], List[str], bool]:
    """Import a Pathbuilder-style JSON export into canonical repo build schema."""
    cat = _get_catalog(catalog)
    diagnostics: List[str] = []
    b = raw["build"] if isinstance(raw.get("build"), dict) else raw

    name = str(b.get("name") or "Imported Pathbuilder Character").strip()
    race_name = str(b.get("race") or b.get("ancestry") or "Human").strip()
    if not (b.get("race") or b.get("ancestry")):
        diagnostics.append("Missing race/ancestry field; defaulted to 'Human'.")
    alignment = _norm_alignment(b.get("alignment"))
    if not b.get("alignment"):
        diagnostics.append("Missing alignment field; defaulted to 'NG'.")

    # Classes & Level
    class_levels: Dict[str, int] = {}
    archetypes: List[str] = [str(a).strip() for a in (b.get("archetypes") or []) if str(a).strip()]
    declared_level = int(b.get("level") or 0)

    raw_classes = b.get("classes")
    if isinstance(raw_classes, dict):
        for cname, clvl in raw_classes.items():
            cid = _resolve_class_id(cname, cat, diagnostics)
            class_levels[cid] = class_levels.get(cid, 0) + int(clvl)
            for arch in _extract_archetypes_from_class_name(cname, cat):
                if arch not in archetypes:
                    archetypes.append(arch)
    elif isinstance(raw_classes, list):
        for row in raw_classes:
            if isinstance(row, dict):
                cname = str(row.get("name") or row.get("class") or "Fighter")
                clvl = int(row.get("level") or row.get("levels") or 1)
                if row.get("archetype"):
                    archetypes.append(str(row["archetype"]).strip())
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                cname = str(row[0])
                clvl = int(row[1])
            else:
                cname = str(row)
                clvl = max(1, declared_level or 1)
            cid = _resolve_class_id(cname, cat, diagnostics)
            class_levels[cid] = class_levels.get(cid, 0) + clvl
            for arch in _extract_archetypes_from_class_name(cname, cat):
                if arch not in archetypes:
                    archetypes.append(arch)
    elif b.get("class"):
        cstr = str(b["class"]).strip()
        if "/" in cstr:
            for part in cstr.split("/"):
                part = part.strip()
                m = re.match(r"(.+?)\s+(\d+)$", part)
                if m:
                    cid = _resolve_class_id(m.group(1), cat, diagnostics)
                    class_levels[cid] = class_levels.get(cid, 0) + int(m.group(2))
                else:
                    cid = _resolve_class_id(part, cat, diagnostics)
                    class_levels[cid] = class_levels.get(cid, 0) + 1
        else:
            m = re.match(r"(.+?)\s+(\d+)$", cstr)
            if m:
                cid = _resolve_class_id(m.group(1), cat, diagnostics)
                class_levels[cid] = int(m.group(2))
            else:
                cid = _resolve_class_id(cstr, cat, diagnostics)
                class_levels[cid] = max(1, declared_level or 1)
            for arch in _extract_archetypes_from_class_name(cstr, cat):
                if arch not in archetypes:
                    archetypes.append(arch)
    else:
        lvl_fb = max(1, declared_level or 1)
        class_levels = {"class:fighter": lvl_fb}
        diagnostics.append(f"Missing class/classes field; defaulted to Fighter {lvl_fb}.")

    level = sum(class_levels.values())
    if declared_level > 0 and declared_level != level:
        diagnostics.append(f"Declared level ({declared_level}) differed from sum(classes) ({level}); using {level}.")

    # Equipment / Gear / Weapons / Armor
    equip_items: List[Dict[str, Any]] = []
    raw_gear_lists: List[Tuple[str, Any]] = [
        ("equipment", b.get("equipment") or []),
        ("gear", b.get("gear") or []),
        ("weapons", b.get("weapons") or []),
        ("armor", b.get("armor") or []),
    ]
    for kind, lst in raw_gear_lists:
        if not isinstance(lst, list):
            continue
        for row in lst:
            if isinstance(row, str):
                equip_items.append(
                    _normalize_item_dict(row, raw_type=kind.rstrip("s"), catalog=cat, diagnostics=diagnostics)
                )
            elif isinstance(row, (list, tuple)) and row:
                iname = str(row[0])
                qty = int(row[1]) if len(row) >= 2 and isinstance(row[1], (int, float)) else 1
                rcost = float(row[2]) * max(1, qty) if len(row) >= 3 and isinstance(row[2], (int, float)) else None
                equip_items.append(
                    _normalize_item_dict(
                        iname, raw_cost=rcost, raw_type=kind.rstrip("s"), catalog=cat, diagnostics=diagnostics
                    )
                )
            elif isinstance(row, dict):
                iname = str(row.get("name") or row.get("display") or "Item")
                qty = max(1, int(row.get("qty") or row.get("quantity") or 1))
                rcost = row.get("cost_gp") if row.get("cost_gp") is not None else row.get("price")
                total_cost = float(rcost) * qty if rcost is not None else None
                equip_items.append(
                    _normalize_item_dict(
                        iname,
                        raw_slot=str(row.get("slot") or ""),
                        raw_cost=total_cost,
                        raw_type=str(row.get("type") or kind.rstrip("s")),
                        ability_bonuses=row.get("ability_bonuses"),
                        base_enhancement=row.get("base_enhancement") if row.get("base_enhancement") is not None else row.get("pot"),
                        special_abilities=row.get("special_abilities") or row.get("runes"),
                        armor_weight=row.get("armor_weight"),
                        is_mithral=row.get("is_mithral"),
                        notes=str(row.get("notes") or "Imported from Pathbuilder"),
                        catalog=cat,
                        diagnostics=diagnostics,
                    )
                )

    gear_ability_bonuses: Dict[str, int] = {}
    for it in equip_items:
        for ab, val in (it.get("ability_bonuses") or {}).items():
            gear_ability_bonuses[ab] = max(gear_ability_bonuses.get(ab, 0), int(val))

    # Abilities
    ab_src = b.get("base_abilities") or b.get("abilities") or {}
    abilities_include_gear = bool(b.get("abilities_include_gear", False))
    raw_ab: Dict[str, int] = {}
    for ab in ABILITIES:
        val = ab_src.get(ab)
        if val is None:
            val = ab_src.get(ab.upper())
        if val is None:
            raw_ab[ab] = 10
            diagnostics.append(f"Missing Pathbuilder ability '{ab}'; defaulted to 10.")
        else:
            raw_ab[ab] = int(val)

    # Auto-detect if Pathbuilder exported final totals including Belt/Headband bonuses
    if not b.get("base_abilities") and gear_ability_bonuses:
        max_raw = max(raw_ab.values())
        if abilities_include_gear or max_raw >= 22:
            for ab, gbon in gear_ability_bonuses.items():
                if raw_ab[ab] - gbon >= 7:
                    raw_ab[ab] -= gbon
            diagnostics.append("Subtracted equipped Belt/Headband bonuses from Pathbuilder total abilities.")

    explicit_racial = b.get("racial_ability_bonuses")
    racial_bonuses = _infer_racial_bonuses(race_name, raw_ab, explicit_racial, cat, diagnostics)
    base_abilities, level_up_bumps = _infer_level_up_bumps(
        raw_ab, level, racial_bonuses, b.get("level_up_bumps"), diagnostics
    )

    # Feats
    feats_by_level: List[Dict[str, Any]] = []
    has_explicit_feat_levels = True
    for row in b.get("feats") or []:
        if isinstance(row, str):
            has_explicit_feat_levels = False
            feats_by_level.append({"level": 1, "feat": row.strip(), "purpose": "", "_level_inferred": True})
        elif isinstance(row, (list, tuple)) and row:
            fname = str(row[0]).strip()
            flv = None
            for elem in reversed(row[1:]):
                if isinstance(elem, int) and 1 <= elem <= 20:
                    flv = elem
                    break
            if flv is None:
                has_explicit_feat_levels = False
            feats_by_level.append({
                "level": flv if flv is not None else 1,
                "feat": fname,
                "purpose": "",
                "_level_inferred": flv is None,
            })
        elif isinstance(row, dict):
            fname = str(row.get("feat") or row.get("name") or "").strip()
            flv = row.get("level")
            if flv is None:
                has_explicit_feat_levels = False
            if fname:
                feats_by_level.append({
                    "level": int(flv) if flv is not None else 1,
                    "feat": fname,
                    "purpose": str(row.get("purpose") or ""),
                    "_level_inferred": flv is None,
                })

    if not has_explicit_feat_levels and feats_by_level:
        diagnostics.append(
            "Pathbuilder feats lacked explicit acquisition levels; Z3 will synthesize a legal feat schedule."
        )

    traits = [str(t).strip() for t in (b.get("traits") or []) if str(t).strip()]
    drawbacks = [str(d).strip() for d in (b.get("drawbacks") or []) if str(d).strip()]
    skill_ranks = {str(k): int(v) for k, v in (b.get("skill_ranks") or b.get("skills") or {}).items() if int(v) > 0}

    entry: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "build_id": f"pathbuilder_{_slug(name)}",
        "name": name,
        "category": "player_viable",
        "ruleset": str(b.get("ruleset") or "paizo_1pp"),
        "role": str(b.get("role") or "Imported Pathbuilder Character"),
        "tags": ["imported", "pathbuilder"],
        "summary": f"Imported from Pathbuilder JSON ({race_name}, Level {level}).",
        "level": level,
        "race": race_name,
        "alignment": alignment,
        "class_levels": class_levels,
        "archetypes": archetypes,
        "racial_ability_bonuses": racial_bonuses,
        "base_abilities": base_abilities,
        "level_up_bumps": level_up_bumps,
        "gear_ability_bonuses": gear_ability_bonuses,
        "traits": traits,
        "drawbacks": drawbacks,
        "feats_by_level": feats_by_level,
        "skill_ranks": skill_ranks,
        "items": equip_items,
        "single_item_half_wbl_cap": True,
        "check_amf_no_gear": True,
        "combat_summary": dict(b.get("combat_summary") or {}),
        "tactics": list(b.get("tactics") or []),
        "raw_notes": [f"Imported from Pathbuilder JSON. {len(diagnostics)} diagnostic notes."],
        "original_book_verified": False,
    }
    return entry, diagnostics, has_explicit_feat_levels


def import_build_sheet(
    source: Union[str, pathlib.Path, Dict[str, Any]],
    *,
    fmt: str = "auto",
    catalog: Optional[PF1Catalog] = None,
) -> Dict[str, Any]:
    """Load and normalize a character sheet from file path or dict (`repo`, `foundry`, `pathbuilder`, `auto`)."""
    cat = _get_catalog(catalog)
    source_path: Optional[str] = None
    if isinstance(source, (str, pathlib.Path)):
        p = pathlib.Path(source)
        source_path = str(p)
        raw = json.loads(p.read_text(encoding="utf-8"))
    elif isinstance(source, dict):
        raw = source
    else:
        raise TypeError(f"Unsupported sheet source type: {type(source).__name__}")

    detected = detect_sheet_format(raw) if fmt == "auto" else str(fmt).strip().lower()
    if detected == "repo":
        entry, diags, pin_feats = import_repo_entry(raw)
    elif detected == "foundry":
        entry, diags, pin_feats = import_foundry_actor(raw, catalog=cat)
    elif detected == "pathbuilder":
        entry, diags, pin_feats = import_pathbuilder_sheet(raw, catalog=cat)
    else:
        raise ValueError(f"Unsupported sheet format '{detected}'; expected 'auto', 'repo', 'foundry', or 'pathbuilder'.")

    return {
        "entry": entry,
        "source_format": detected,
        "source_path": source_path,
        "diagnostics": diags,
        "pin_feat_levels": pin_feats,
        "original_book_verified": False,
    }


def _final_abilities_strict(entry: Dict[str, Any]) -> Dict[str, int]:
    """Compute final abilities strictly: base (post-racial) + level_up_bumps + gear + inherent."""
    base = {ab: int((entry.get("base_abilities") or {}).get(ab, 10)) for ab in ABILITIES}
    bumps: Dict[str, int] = {}
    for _, ab in (entry.get("level_up_bumps") or {}).items():
        k = str(ab).lower()
        if k in ABILITIES:
            bumps[k] = bumps.get(k, 0) + 1
    gear = {ab: int((entry.get("gear_ability_bonuses") or {}).get(ab, 0)) for ab in ABILITIES}
    inh = {ab: int((entry.get("inherent_bonuses") or {}).get(ab, 0)) for ab in ABILITIES}
    return {ab: base[ab] + bumps.get(ab, 0) + gear[ab] + inh[ab] for ab in ABILITIES}


def _ensure_combat_summary(
    entry: Dict[str, Any],
    z3_res: Dict[str, Any],
    catalog: PF1Catalog,
) -> None:
    """Populate a RAW-derived `combat_summary` for imported sheets that omit one."""
    cs = entry.get("combat_summary") or {}
    if cs.get("hp") and cs.get("ac") and cs.get("saves") and (
        cs.get("dpr_vs_ac27") or cs.get("dpr_vs_artemis_cr12_mean") or cs.get("control_lockdown_rate")
    ):
        return

    level = max(1, int(entry.get("level", 12)))
    bm = load_cr_benchmark(level)
    class_levels = entry.get("class_levels") or {}
    items = entry.get("items") or []
    feats = {str(f.get("feat", "")) for f in (entry.get("feats_by_level") or [])}
    traits = {str(t) for t in (entry.get("traits") or [])}
    overrides = entry.get("_import_overrides") or {}

    final_ab = _final_abilities_strict(entry)
    mods = {ab: _ability_mod(v) for ab, v in final_ab.items()}
    bab = int(z3_res.get("computed_bab") if z3_res.get("computed_bab") is not None else round(0.75 * level))
    base_saves = z3_res.get("computed_saves") or {"fort": 2 + level // 2, "ref": level // 3, "will": level // 3}

    # HP
    if "hp" in overrides:
        hp = int(overrides["hp"])
    else:
        hd_sum = 0.0
        first_done = False
        for cid, clvl in class_levels.items():
            avg = CLASS_HD_AVG.get(cid, 4.5)
            if not first_done and clvl > 0:
                hd_sum += (avg * 2.0 - 1.0) + (clvl - 1) * avg
                first_done = True
            else:
                hd_sum += clvl * avg
        tough = level if "Toughness" in feats else 0
        hp = int(round(hd_sum + level * mods["con"] + tough + level))

    # AC
    armor_ac = 0
    max_dex = 99
    shield_ac = 0
    deflect = 0
    nat_enh = 0
    insight_ac = 0
    has_boots_speed = False
    max_wep_enh = 0
    is_ranged = False
    for it in items:
        nm = str(it.get("name", "")).lower()
        sl = str(it.get("slot", ""))
        enh = int(it.get("base_enhancement") or 0)
        if sl == "armor":
            if "celestial armor" in nm:
                armor_ac = max(armor_ac, 9)
                max_dex = min(max_dex, 8)
            elif "full plate" in nm:
                armor_ac = max(armor_ac, 9 + enh)
                max_dex = min(max_dex, 3 if it.get("is_mithral") else 1)
            elif "breastplate" in nm:
                armor_ac = max(armor_ac, 6 + enh)
                max_dex = min(max_dex, 5 if it.get("is_mithral") else 3)
            elif "chain shirt" in nm:
                armor_ac = max(armor_ac, 4 + enh)
                max_dex = min(max_dex, 6 if it.get("is_mithral") else 4)
            else:
                armor_ac = max(armor_ac, 4 + enh)
        elif sl == "shield":
            base_s = 1 if "buckler" in nm else 2
            shield_ac = max(shield_ac, base_s + enh)
        elif "bracers of armor" in nm:
            m = re.search(r"\+(\d+)", nm)
            if m:
                armor_ac = max(armor_ac, int(m.group(1)))
        elif "ring of protection" in nm:
            m = re.search(r"\+(\d+)", nm)
            if m:
                deflect = max(deflect, int(m.group(1)))
        elif "amulet of natural armor" in nm:
            m = re.search(r"\+(\d+)", nm)
            if m:
                nat_enh = max(nat_enh, int(m.group(1)))
        elif "dusty rose prism" in nm and "cracked" not in nm:
            insight_ac = max(insight_ac, 1)
        elif "boots of speed" in nm:
            has_boots_speed = True
        elif sl == "weapon":
            max_wep_enh = max(max_wep_enh, enh)
            if any(rw in nm for rw in ("bow", "crossbow", "sling", "pistol", "musket")):
                is_ranged = True

    # Armor Training raises Max Dex for Fighters
    fighter_lvl = int(class_levels.get("class:fighter", 0))
    if fighter_lvl >= 3 and max_dex < 99:
        max_dex += min(4, (fighter_lvl + 1) // 4)

    eff_dex = min(mods["dex"], max_dex)
    dodge = 1 if "Dodge" in feats else 0
    monk_ac = 0
    if (int(class_levels.get("class:unchained_monk", 0)) + int(class_levels.get("class:monk", 0))) > 0 and armor_ac == 0 and shield_ac == 0:
        mlvl = int(class_levels.get("class:unchained_monk", 0)) + int(class_levels.get("class:monk", 0))
        monk_ac = max(0, mods["wis"]) + (mlvl // 4)
    size_ac = 1 if str(entry.get("race", "")).lower() in ("gnome", "halfling", "goblin", "kobold") else 0

    ac = int(overrides.get("ac", 10 + armor_ac + shield_ac + eff_dex + deflect + nat_enh + insight_ac + dodge + monk_ac + size_ac))
    touch_ac = int(overrides.get("touch_ac", 10 + eff_dex + deflect + insight_ac + dodge + monk_ac + size_ac))
    ff_ac = int(overrides.get("flat_footed_ac", max(10, ac - max(0, eff_dex) - dodge)))

    # Saves
    cloak = 0
    cracked_pg = 0
    for it in items:
        nm = str(it.get("name", "")).lower()
        if "cloak of resistance" in nm:
            m = re.search(r"\+(\d+)", nm)
            if m:
                cloak = max(cloak, int(m.group(1)))
        elif "cracked pale green prism" in nm and "save" in nm:
            cracked_pg = 1
    pal_cha = max(0, mods["cha"]) if int(class_levels.get("class:paladin", 0)) >= 2 else 0
    fort = int(overrides.get("fort", int(base_saves.get("fort", 4)) + mods["con"] + cloak + cracked_pg + pal_cha + (2 if "Great Fortitude" in feats else 0)))
    ref = int(overrides.get("ref", int(base_saves.get("ref", 4)) + mods["dex"] + cloak + cracked_pg + pal_cha + (2 if "Lightning Reflexes" in feats else 0)))
    will = int(overrides.get("will", int(base_saves.get("will", 4)) + mods["wis"] + cloak + cracked_pg + pal_cha + (2 if "Iron Will" in feats else 0) + (1 if "Indomitable Faith" in traits else 0)))

    # Initiative
    cracked_dr = 1 if any("cracked dusty rose" in str(it.get("name", "")).lower() for it in items) else 0
    init_val = int(overrides.get("initiative", mods["dex"] + (4 if "Improved Initiative" in feats else 0) + (2 if "Reactionary" in traits else 0) + cracked_dr))

    # Offense estimate
    full_caster_lvls = sum(int(class_levels.get(cid, 0)) for cid in FULL_CASTERS)
    if full_caster_lvls >= max(1, int(0.75 * level)) and int(class_levels.get("class:druid", 0)) < 6:
        cast_stat = max(mods["int"], mods["wis"], mods["cha"])
        sf = 2 if "Greater Spell Focus" in feats else (1 if "Spell Focus" in feats else 0)
        dc = 10 + min(9, (level + 1) // 2) + cast_stat + sf
        mean_sv = (bm.mean_ref + bm.mean_will) / 2.0
        pass_p = _d20_save_pass_prob(int(round(mean_sv)), dc)
        lockdown = round((1.0 - (pass_p ** 2 if "Persistent Spell" in feats else pass_p)) * 0.80, 2)
        routine_dpr = round(max(18.0, 2.5 * level), 1)
        cs.setdefault("control_lockdown_rate", lockdown)
        cs.setdefault("bypasses_sr", ("Spell Penetration" in feats or "Greater Spell Penetration" in feats))
        cs.setdefault("amf_resilient", False)
        cs.setdefault("dpr_vs_ac27", f"{routine_dpr:.1f} (estimated spell/cantrip baseline)")
    else:
        atk_stat = mods["dex"] if (is_ranged or "Weapon Finesse" in feats or "Fencing Grace" in feats or "Dervish Dance" in feats or int(class_levels.get("class:unchained_rogue", 0)) >= 1) else mods["str"]
        wf = (1 if any(f.lower().startswith("weapon focus") for f in feats) else 0) + (1 if any(f.lower().startswith("greater weapon focus") for f in feats) else 0)
        ws = (2 if any(f.lower().startswith("weapon specialization") for f in feats) else 0) + (2 if any(f.lower().startswith("greater weapon specialization") for f in feats) else 0)
        wt = (fighter_lvl - 1) // 4 if fighter_lvl >= 5 else 0
        pa_step = (1 + bab // 4) if ("Power Attack" in feats or "Deadly Aim" in feats) else 0
        pa_dmg = (3 * pa_step) if (not is_ranged and "Power Attack" in feats) else (2 * pa_step)
        atk_top = bab + atk_stat + max_wep_enh + wf + wt - pa_step + (1 if has_boots_speed else 0)
        n_iter = 1 + max(0, (bab - 1) // 5)
        atks = [atk_top - 5 * i for i in range(n_iter)]
        if has_boots_speed:
            atks.insert(0, atk_top)
        if is_ranged and "Rapid Shot" in feats:
            atks = [a - 2 for a in atks]
            atks.insert(0, atk_top - 2)
        if "Two-Weapon Fighting" in feats and not is_ranged:
            atks = [a - 2 for a in atks] + [atk_top - 2]
            if "Improved Two-Weapon Fighting" in feats:
                atks.append(atk_top - 7)
            if "Greater Two-Weapon Fighting" in feats:
                atks.append(atk_top - 12)
        dmg_per_hit = max(4.5, 5.5 + (int(1.5 * mods["str"]) if not is_ranged and not ("Weapon Finesse" in feats or "Fencing Grace" in feats) else atk_stat) + max_wep_enh + ws + wt + pa_dmg)
        crit_mult = 1.15 if "Improved Critical" in feats else 1.07
        routine_dpr = round(sum(_d20_hit_prob(a, bm.mean_ac) * dmg_per_hit * crit_mult for a in atks), 1)
        if is_ranged and "Manyshot" in feats and atks:
            routine_dpr = round(routine_dpr + _d20_hit_prob(atks[0], bm.mean_ac) * dmg_per_hit, 1)
        cs.setdefault("dpr_vs_ac27", f"{routine_dpr:.1f} (synthesized full-attack routine)")
        cs.setdefault("bypasses_dr", max_wep_enh >= 3 or "Clustered Shots" in feats)
        cs.setdefault("bypasses_sr", True)
        cs.setdefault("amf_resilient", True)

    cs.setdefault("hp", f"{hp} avg")
    cs.setdefault("ac", f"{ac} (Touch {touch_ac}, Flat-Footed {ff_ac})")
    cs.setdefault("saves", f"Fort {fort:+d}, Ref {ref:+d}, Will {will:+d}")
    cs.setdefault("initiative", f"{init_val:+d}")
    cs.setdefault("sustainable_rounds", 24.0)
    cs.setdefault("headline_metric", f"{cs.get('dpr_vs_ac27', '')} | AC {ac}, {hp} HP")
    entry["combat_summary"] = cs


# ============================================================================
# 2. Layer A: Formal RAW Legality Audit (Z3 + Lean 4 + AMF + PB + WBL)
# ============================================================================

def _entry_to_spec_flexible(
    entry: Dict[str, Any],
    *,
    strip_gear_for_amf: bool = False,
    pin_feat_levels: bool = True,
    unpin_all_feats: bool = False,
    ruleset_override: Optional[str] = None,
    enforce_half_wbl: bool = False,
) -> BuildSpec:
    e_copy = copy.deepcopy(entry)
    if ruleset_override is not None:
        e_copy["ruleset"] = ruleset_override
    if enforce_half_wbl:
        e_copy["single_item_half_wbl_cap"] = True
    spec = entry_to_build_spec(e_copy, strip_gear_for_amf=strip_gear_for_amf)
    if unpin_all_feats:
        spec.pinned_feat_levels = {}
    elif not pin_feat_levels:
        pinned = {}
        for row in e_copy.get("feats_by_level") or []:
            if not row.get("_level_inferred") and row.get("level") is not None:
                pinned[str(row["feat"])] = int(row["level"])
        spec.pinned_feat_levels = pinned
    return spec


def audit_formal_legality(
    entry: Dict[str, Any],
    catalog: Optional[PF1Catalog] = None,
    *,
    check_lean: bool = False,
    pin_feat_levels: bool = True,
) -> Dict[str, Any]:
    """Run Z3 (67 axioms), optional Lean 4 v1.3.0, AMF no-gear, point-buy, and WBL audits."""
    cat = _get_catalog(catalog)
    if check_lean:
        _ensure_lean_path()

    spec = _entry_to_spec_flexible(entry, strip_gear_for_amf=False, pin_feat_levels=pin_feat_levels)
    z3_res = verify_build_z3(spec, cat, check_lean=check_lean)

    # AMF no-gear check (always run Z3 without gear / gear ability bonuses)
    amf_spec = _entry_to_spec_flexible(entry, strip_gear_for_amf=True, pin_feat_levels=pin_feat_levels)
    amf_res = verify_build_z3(amf_spec, cat, check_lean=False)
    amf_unsat = sorted({c["axiom_id"] for c in (amf_res.get("unsat_core") or [])})

    level = max(1, int(entry.get("level", 12)))
    wbl_cap = int(WBL_TABLE.get(level, 108000))
    items = entry.get("items") or []
    total_cost = int(z3_res.get("total_cost_gp", sum(int(i.get("cost_gp", 0)) for i in items)))
    max_item = max(items, key=lambda i: int(i.get("cost_gp", 0)), default=None)
    max_item_gp = int(max_item.get("cost_gp", 0)) if max_item else 0
    max_item_name = str(max_item.get("name", "")) if max_item else ""
    half_wbl_cap = wbl_cap // 2
    half_wbl_ok = max_item_gp <= half_wbl_cap

    pb = compute_point_buy(entry.get("base_abilities") or {}, entry.get("racial_ability_bonuses"))
    unsat_core = z3_res.get("unsat_core") or []
    unsat_axioms = sorted({c["axiom_id"] for c in unsat_core})

    # If Z3 synthesized a legal feat schedule for unpinned imported feats, backfill levels
    if z3_res.get("status") == "PROVEN_LEGAL" and not pin_feat_levels and z3_res.get("synthesized_feat_schedule"):
        sched_map = {nm.lower(): lv for nm, lv in z3_res["synthesized_feat_schedule"]}
        for row in entry.get("feats_by_level") or []:
            if row.get("_level_inferred"):
                lv = sched_map.get(str(row["feat"]).lower())
                if lv is not None:
                    row["level"] = int(lv)

    return {
        "ruleset": str(entry.get("ruleset") or "paizo_1pp"),
        "z3_status": z3_res.get("status"),
        "z3_legal": z3_res.get("status") == "PROVEN_LEGAL",
        "tracked_assertions_count": int(z3_res.get("tracked_assertions_count", 0)),
        "unsat_axioms": unsat_axioms,
        "unsat_details": [
            {
                "axiom_id": c.get("axiom_id"),
                "detail": c.get("detail"),
                "source_book": c.get("source_book"),
                "page_ref": c.get("page_ref"),
            }
            for c in unsat_core
        ],
        "lean_checked": bool(check_lean),
        "lean_kernel_verified": bool(z3_res.get("lean_kernel_verified", False)),
        "lean_kernel_message": z3_res.get("lean_kernel_message"),
        "amf_no_gear_legal": amf_res.get("status") == "PROVEN_LEGAL",
        "amf_unsat_axioms": amf_unsat,
        "amf_unsat_details": [
            {"axiom_id": c.get("axiom_id"), "detail": c.get("detail")}
            for c in (amf_res.get("unsat_core") or [])
        ],
        "computed_bab": z3_res.get("computed_bab"),
        "computed_saves": z3_res.get("computed_saves"),
        "point_buy": pb,
        "point_buy_band": (
            "OUT_OF_RANGE" if pb is None
            else "LOW_FANTASY (<=15)" if pb <= 15
            else "STANDARD_TABLE (<=20)" if pb <= 20
            else "HIGH_FANTASY (<=25)" if pb <= 25
            else "ABOVE_25_POINT_BUY"
        ),
        "total_cost_gp": total_cost,
        "wbl_cap_gp": wbl_cap,
        "wbl_utilization_pct": round(100.0 * total_cost / max(1, wbl_cap), 1),
        "wbl_ok": total_cost <= wbl_cap,
        "max_single_item_gp": max_item_gp,
        "max_single_item_name": max_item_name,
        "half_wbl_cap_gp": half_wbl_cap,
        "single_item_half_wbl_ok": half_wbl_ok,
        "synthesized_feat_schedule": z3_res.get("synthesized_feat_schedule"),
        "original_book_verified": False,
    }


# ============================================================================
# 3. Layer B: BonusLedger Overlap & Errata Trap Scanner
# ============================================================================

def _entry_text_blob(entry: Dict[str, Any]) -> str:
    parts = [
        str(entry.get("summary") or ""),
        " ".join(str(x) for x in (entry.get("tactics") or [])),
        " ".join(str(x) for x in (entry.get("raw_notes") or [])),
        " ".join(str(it.get("notes") or "") + " " + str(it.get("name") or "") for it in (entry.get("items") or [])),
        " ".join(str(v) for v in (entry.get("combat_summary") or {}).values()),
    ]
    return " ".join(parts).lower()


def _has_barkskin_access(entry: Dict[str, Any], blob: str) -> Tuple[bool, int]:
    class_levels = entry.get("class_levels") or {}
    best_cl = 0
    for cid, min_l in BARKSKIN_ACCESS_MIN_LEVEL.items():
        cl = int(class_levels.get(cid, 0))
        if cl >= min_l:
            eff_cl = max(1, cl - 3) if cid == "class:ranger" else cl
            best_cl = max(best_cl, eff_cl)
    if best_cl > 0:
        return True, min(5, 2 + max(0, (best_cl - 3) // 3))
    if "barkskin" in blob:
        lvl = max(1, int(entry.get("level", 12)))
        return True, min(5, 2 + max(0, (lvl - 3) // 3))
    return False, 0


def _has_gmf_access(entry: Dict[str, Any], blob: str) -> Tuple[bool, int]:
    class_levels = entry.get("class_levels") or {}
    best_cl = 0
    for cid, min_l in GMF_ACCESS_MIN_LEVEL.items():
        cl = int(class_levels.get(cid, 0))
        if cl >= min_l:
            eff_cl = max(1, cl - 3) if cid == "class:ranger" else cl
            best_cl = max(best_cl, eff_cl)
    if best_cl > 0:
        return True, max(1, min(5, best_cl // 4))
    if "greater magic fang" in blob or "gmf +5" in blob or "gmf +3" in blob:
        m = re.search(r"(?:greater magic fang|gmf)\s*\+(\d+)", blob)
        return True, int(m.group(1)) if m else max(1, int(entry.get("level", 12)) // 4)
    return False, 0


def _is_full_attack_martial(entry: Dict[str, Any], blob: str) -> Tuple[bool, Optional[str]]:
    """Determine if build is a full-attack martial eligible for Boots of Speed (with RAW exceptions)."""
    class_levels = entry.get("class_levels") or {}
    level = max(1, int(entry.get("level", 12)))
    feats = {str(f.get("feat", "")) for f in (entry.get("feats_by_level") or [])}

    # Explicit RAW/economic exceptions from items_analysis.json:
    if int(class_levels.get("class:druid", 0)) >= 4 or "wild shape" in blob:
        return False, "Wild Shape / Polymorph melds Boots of Speed (cannot activate while shifted, CRB p. 212)."
    if entry.get("alchemist_bomb_claim") and entry["alchemist_bomb_claim"].get("uses_fast_bombs"):
        return False, "Fast Bombs Alchemist burns daily bombs faster with Boots of Speed (-1.55 Normal PI)."
    if int(class_levels.get("class:bloodrager", 0)) >= 8 and ("arcane" in blob and "haste" in blob):
        return False, "Arcane Bloodrager 8+ already gains free Haste upon entering Bloodrage."
    if int(class_levels.get("class:cavalier", 0)) >= 4 and "spirited charge" in {f.lower() for f in feats}:
        return False, "Mounted Lance Charger relies on mount speed and single x3 charge strikes before L14 Mounted Skirmisher."

    martial_lvls = sum(int(class_levels.get(cid, 0)) for cid in MARTIAL_FULL_ATTACK_CLASSES)
    if martial_lvls >= max(1, int(0.5 * level)):
        return True, None
    return False, None


def scan_bonus_ledger_and_traps(
    entry: Dict[str, Any],
    value_report: Optional[BuildValueReport] = None,
) -> Dict[str, Any]:
    """Run live `BonusLedger` stacking analysis + errata, WBL cliff, and tactical trap scanners."""
    ledger = BonusLedger()
    items = entry.get("items") or []
    feats = {str(f.get("feat", "")) for f in (entry.get("feats_by_level") or [])}
    class_levels = entry.get("class_levels") or {}
    level = max(1, int(entry.get("level", 12)))
    blob = _entry_text_blob(entry)
    findings: List[Dict[str, Any]] = []

    def _add_finding(
        code: str,
        severity: str,
        title: str,
        detail: str,
        wasted_gp: int = 0,
        affected_items: Optional[List[str]] = None,
        rule_ref: str = "",
        recommendation: str = "",
    ) -> None:
        findings.append({
            "code": code,
            "severity": severity,
            "title": title,
            "detail": detail,
            "wasted_gp": int(wasted_gp),
            "affected_items": list(affected_items or []),
            "rule_ref": rule_ref,
            "recommendation": recommendation,
        })

    # Inspect equipped items & populate BonusLedger
    ring_items: List[Tuple[Dict[str, Any], int]] = []
    aona_items: List[Tuple[Dict[str, Any], int]] = []
    aomf_items: List[Tuple[Dict[str, Any], int, int]] = []
    jingasa_items: List[Dict[str, Any]] = []
    cloak_bonus = 0
    cloak_item: Optional[Dict[str, Any]] = None
    belt_item: Optional[Dict[str, Any]] = None
    has_boots_of_speed = False
    has_keen_weapon = False
    burnable_potion_gp = 0
    burnable_potion_names: List[str] = []
    has_alchemical_allocation = ("alchemical allocation" in blob) or any(
        "reusable" in str(it.get("notes", "")).lower() for it in items
    )

    for it in items:
        nm = str(it.get("name", ""))
        nl = nm.lower()
        cost = int(it.get("cost_gp", 0))
        slot = str(it.get("slot", ""))
        notes_l = str(it.get("notes", "")).lower()

        if "ring of protection" in nl and "eidolon" not in nl:
            m = re.search(r"\+(\d+)", nl)
            bon = int(m.group(1)) if m else 1
            ring_items.append((it, bon))
            ledger.add("ac", "deflection", bon, nm)
        elif "jingasa of the fortunate soldier" in nl:
            jingasa_items.append(it)
            ledger.add("ac", "deflection", 1, f"{nm} (post-2016 errata)")
        elif "amulet of natural armor" in nl:
            m = re.search(r"\+(\d+)", nl)
            bon = int(m.group(1)) if m else 1
            aona_items.append((it, bon))
            ledger.add("ac", "natural_armor_enhancement", bon, nm)
        elif "amulet of mighty fists" in nl:
            enh = int(it.get("base_enhancement") or 0)
            if enh == 0:
                m = re.search(r"\+(\d+)", nl)
                if m:
                    enh = int(m.group(1))
            sp_eq = int(it.get("special_equiv") or 0)
            aomf_items.append((it, enh, sp_eq))
            if enh > 0:
                ledger.add("natural_attack", "enh", enh, nm)
        elif "cloak of resistance" in nl:
            m = re.search(r"\+(\d+)", nl)
            bon = int(m.group(1)) if m else 1
            if bon >= cloak_bonus:
                cloak_bonus = bon
                cloak_item = it
            ledger.add("saves", "resist", bon, nm)
        elif "dusty rose prism" in nl and "cracked" not in nl:
            ledger.add("ac", "insight", 1, nm)
        elif "cracked dusty rose prism" in nl:
            ledger.add("initiative", "competence", 1, nm)
        elif "cracked pale green prism" in nl and "save" in nl:
            ledger.add("saves", "competence", 1, nm)
        elif "boots of speed" in nl:
            has_boots_of_speed = True
        elif slot == "belt":
            belt_item = it
            for ab, val in (it.get("ability_bonuses") or {}).items():
                ledger.add(ab.lower(), "enh", int(val), nm)
        elif slot == "headband":
            for ab, val in (it.get("ability_bonuses") or {}).items():
                ledger.add(ab.lower(), "enh", int(val), nm)

        if slot == "weapon":
            if "keen" in nl or any(str(s).lower() == "keen" for s in (it.get("special_abilities") or [])):
                has_keen_weapon = True

        if any(tok in nl for tok in ("potion of ", "elixir of ")) and "boro bead" not in nl:
            if "reusable" not in notes_l and "alchemical allocation" not in notes_l:
                burnable_potion_gp += cost
                burnable_potion_names.append(nm)

    # Populate active routine spells/class buffs in BonusLedger
    has_barkskin, barkskin_bon = _has_barkskin_access(entry, blob)
    if has_barkskin and barkskin_bon > 0:
        ledger.add("ac", "natural_armor_enhancement", barkskin_bon, f"Barkskin (+{barkskin_bon} nat armor enh)")

    has_gmf, gmf_bon = _has_gmf_access(entry, blob)
    if has_gmf and gmf_bon > 0:
        ledger.add("natural_attack", "enh", gmf_bon, f"Greater Magic Fang (+{gmf_bon} enh)")

    if "shield of faith" in blob and any(
        int(class_levels.get(c, 0)) >= 1
        for c in ("class:cleric", "class:oracle", "class:warpriest", "class:inquisitor", "class:paladin")
    ):
        sof_bon = min(5, 2 + level // 6)
        ledger.add("ac", "deflection", sof_bon, f"Shield of Faith (+{sof_bon} deflection)")

    if int(class_levels.get("class:hunter", 0)) >= 1:
        af_bon = 6 if level >= 15 else (4 if level >= 8 else 2)
        if "bull" in blob:
            ledger.add("str", "enh", af_bon, f"Hunter Animal Focus: Bull (+{af_bon} enh Str)")
        if "bear" in blob:
            ledger.add("con", "enh", af_bon, f"Hunter Animal Focus: Bear (+{af_bon} enh Con)")
        if "tiger" in blob:
            ledger.add("dex", "enh", af_bon, f"Hunter Animal Focus: Tiger (+{af_bon} enh Dex)")

    wasted = ledger.wasted_bonuses()

    # 1. Amulet of Natural Armor shadowed by Barkskin / Wild Shape / Beast Shape
    has_wild_or_beast = (
        int(class_levels.get("class:druid", 0)) >= 4
        or "wild shape" in blob
        or "beast shape" in blob
    )
    for it, bon in aona_items:
        if has_barkskin and barkskin_bon >= bon:
            _add_finding(
                code="AONA_BARKSKIN_OVERLAP",
                severity="HIGH",
                title=f"{it['name']} shadowed by Barkskin (+{barkskin_bon})",
                detail=(
                    f"{it['name']} grants +{bon} enhancement to natural armor, which does not stack with "
                    f"Barkskin (+{barkskin_bon} enhancement to natural armor, A_STACKING_01). "
                    f"Net AC gain while Barkskin is active is +0."
                ),
                wasted_gp=int(it.get("cost_gp", 0)),
                affected_items=[it["name"]],
                rule_ref="CRB p. 208 (Same-type enhancement bonuses do not stack)",
                recommendation="Remove Amulet of Natural Armor and reinvest GP into Cloak of Resistance, Dusty Rose Prism Ioun Stone, or Boots of Speed.",
            )
        elif has_wild_or_beast:
            _add_finding(
                code="AONA_WILDSHAPE_OVERLAP",
                severity="MEDIUM",
                title=f"{it['name']} neck-slot / natural-armor conflict with Wild Shape / Beast Shape",
                detail=(
                    f"Polymorph forms (Wild Shape / Beast Shape) pair with Barkskin (+{max(4, barkskin_bon)} nat armor enh) "
                    f"and compete for the neck slot with Amulet of Mighty Fists."
                ),
                wasted_gp=int(it.get("cost_gp", 0)),
                affected_items=[it["name"]],
                rule_ref="CRB p. 208, p. 212",
                recommendation="Replace Amulet of Natural Armor with Barkskin coverage and reserve neck slot for Amulet of Mighty Fists or Dusty Rose Prism Ioun Stone.",
            )

    # 2. Amulet of Mighty Fists shadowed by Greater Magic Fang
    for it, enh, sp_eq in aomf_items:
        if has_gmf and enh > 0 and gmf_bon >= enh:
            pure_special_cost = (sp_eq * sp_eq * 4000) if sp_eq > 0 else 0
            wasted_gp = max(0, int(it.get("cost_gp", 0)) - pure_special_cost)
            _add_finding(
                code="AOMF_GMF_OVERLAP",
                severity="HIGH",
                title=f"{it['name']} (+{enh} base enhancement) shadowed by Greater Magic Fang (+{gmf_bon})",
                detail=(
                    f"Greater Magic Fang (+{gmf_bon} enhancement, 1 hour/level) completely shadows the +{enh} "
                    f"base enhancement on {it['name']}. Under Ultimate Equipment p. 252, an Amulet of Mighty Fists "
                    f"does not require +1 base enhancement before adding special abilities."
                ),
                wasted_gp=wasted_gp,
                affected_items=[it["name"]],
                rule_ref="Ultimate Equipment p. 252; CRB p. 208",
                recommendation=(
                    f"Downgrade to a pure special-ability Amulet of Mighty Fists ({pure_special_cost:,} gp) "
                    f"to recover {wasted_gp:,} gp with zero DPR loss."
                ),
            )

    # 3. Post-2016 Errata Jingasa of the Fortunate Soldier
    for jit in jingasa_items:
        has_ring = len(ring_items) > 0
        ring_desc = ring_items[0][0]["name"] if has_ring else "Ring of Protection"
        _add_finding(
            code="JINGASA_ERRATA_2016",
            severity="HIGH" if has_ring else "MEDIUM",
            title="Post-2016 Errata Trap: Jingasa of the Fortunate Soldier",
            detail=(
                f"Paizo's 2016 Ultimate Equipment errata changed Jingasa from +1 luck AC to +1 deflection AC "
                f"(yielding +0 net AC alongside {ring_desc}) and reduced crit/sneak negation from 1/day to ONCE EVER."
                if has_ring else
                "Paizo's 2016 Ultimate Equipment errata changed Jingasa from +1 luck AC to +1 deflection AC "
                "and reduced crit/sneak negation from 1/day to ONCE EVER (5,000 gp vs 2,000 gp for Ring of Protection +1)."
            ),
            wasted_gp=int(jit.get("cost_gp", 5000)),
            affected_items=[jit["name"]],
            rule_ref="Ultimate Equipment 2016 Errata (p. 240); CRB p. 208",
            recommendation="Replace Jingasa (5,000 gp) with a Dusty Rose Prism Ioun Stone (+1 insight AC/Touch/CMD, 5,000 gp) or Cloak upgrade.",
        )

    # 4. Ring of Protection shadowed by Shield of Faith
    if ring_items and "shield of faith" in blob and any(
        int(class_levels.get(c, 0)) >= 1
        for c in ("class:cleric", "class:oracle", "class:warpriest", "class:inquisitor")
    ):
        rit, rbon = ring_items[0]
        sof_bon = min(5, 2 + level // 6)
        if sof_bon >= rbon:
            _add_finding(
                code="RING_SHIELD_OF_FAITH_OVERLAP",
                severity="LOW",
                title=f"{rit['name']} partially shadowed when Shield of Faith (+{sof_bon}) is active",
                detail=(
                    f"Shield of Faith grants +{sof_bon} deflection AC (1 min/lvl), shadowing {rit['name']} (+{rbon}) "
                    f"during buffed fights (Ring still covers surprise rounds and unbuffed rooms)."
                ),
                wasted_gp=int(rit.get("cost_gp", 0)),
                affected_items=[rit["name"]],
                rule_ref="CRB p. 208",
                recommendation="Keep Ring +1/+2 only if you value unbuffed surprise-round AC; otherwise divert WBL to Cloak +5 or weapon/armor.",
            )

    # 5. Hunter Animal Focus shadowed by Belt
    if int(class_levels.get("class:hunter", 0)) >= 1 and belt_item is not None:
        b_abs = belt_item.get("ability_bonuses") or {}
        overlapped_foci = []
        if "str" in b_abs and "bull" in blob:
            overlapped_foci.append("Bull (+Str enh)")
        if "con" in b_abs and "bear" in blob:
            overlapped_foci.append("Bear (+Con enh)")
        if "dex" in b_abs and "tiger" in blob:
            overlapped_foci.append("Tiger (+Dex enh)")
        if overlapped_foci:
            _add_finding(
                code="HUNTER_ANIMAL_FOCUS_BELT_OVERLAP",
                severity="MEDIUM",
                title=f"Hunter Animal Focus ({', '.join(overlapped_foci)}) overlaps {belt_item['name']}",
                detail=(
                    f"Hunter Animal Focus provides an enhancement bonus that does not stack with {belt_item['name']}. "
                    f"Switch personal Animal Focus to non-overlapping options (e.g., Tiger/Falcon/Owl) or downgrade the 40k Dual Belt."
                ),
                wasted_gp=24000 if len(b_abs) >= 2 else 0,
                affected_items=[belt_item["name"]],
                rule_ref="ACG p. 27 (Animal Focus enhancement bonus); CRB p. 208",
                recommendation="Downgrade 40,000 gp Dual Belt to 16,000 gp Single Belt +4 or use non-overlapping Animal Focus aspects on self.",
            )

    # 6. Keen + Improved Critical overlap
    if has_keen_weapon and "Improved Critical" in feats:
        _add_finding(
            code="KEEN_IMPROVED_CRIT_OVERLAP",
            severity="HIGH",
            title="Keen weapon enchantment does not stack with Improved Critical",
            detail="Keen and Improved Critical do not stack (CRB p. 126, A_EQUIP_01); paying +1 weapon equivalent for Keen wastes 6,000-14,000+ gp.",
            wasted_gp=8000,
            affected_items=[it["name"] for it in items if "keen" in str(it.get("name", "")).lower()],
            rule_ref="CRB p. 126, p. 469 (A_EQUIP_01)",
            recommendation="Replace Keen with pure weapon enhancement (+3/+4) or Furious/Bane.",
        )

    # 7. Level 12 Quadratic WBL Cliffs (Belt +6, Ring +3, Amulet +3, Lesser Quicken Rod)
    if level <= 13:
        if belt_item is not None:
            b_vals = list((belt_item.get("ability_bonuses") or {}).values())
            if b_vals and max(b_vals) >= 6:
                _add_finding(
                    code="QUADRATIC_WBL_BELT_PLUS6",
                    severity="HIGH",
                    title=f"Level {level} Quadratic WBL Cliff: {belt_item['name']} (+6)",
                    detail=(
                        f"Upgrading a physical Belt from +4 (16,000 gp) to +6 (36,000 gp = 33.3% of L12 WBL) "
                        f"triggers a -4.09 Normal PI WBL opportunity-cost drop in cross-bound analysis."
                    ),
                    wasted_gp=20000,
                    affected_items=[belt_item["name"]],
                    rule_ref="Cross-Bound Items Analysis (L12 WBL 108,000 gp)",
                    recommendation="Downgrade to Belt +4 (16,000 gp) and reinvest 20,000 gp into Cloak +5 and Boots of Speed or Weapon +4.",
                )
        for rit, rbon in ring_items:
            if rbon >= 3:
                _add_finding(
                    code="QUADRATIC_WBL_RING_PLUS3",
                    severity="MEDIUM",
                    title=f"Level {level} Quadratic WBL Cliff: {rit['name']} (+{rbon})",
                    detail=(
                        f"Ring of Protection +2 -> +3 costs +10,000 gp for +1 AC (+0.061 PI/1k gp, 38% worse than Cloak +4 -> +5) "
                        f"and causes -3.75 Normal PI WBL drag at Level 12."
                    ),
                    wasted_gp=int(rit.get("cost_gp", 18000)) - 8000,
                    affected_items=[rit["name"]],
                    rule_ref="Cross-Bound Items Analysis (Quadratic WBL Step Curve)",
                    recommendation="Cap Ring of Protection at +2 (8,000 gp) at Level 12 and buy Dusty Rose Prism (5,000 gp) or Cloak +5 first.",
                )
        for ait, abon in aona_items:
            if abon >= 3:
                _add_finding(
                    code="QUADRATIC_WBL_AMULET_PLUS3",
                    severity="MEDIUM",
                    title=f"Level {level} Quadratic WBL Cliff: {ait['name']} (+{abon})",
                    detail=(
                        f"Amulet of Natural Armor +3 (18,000 gp) gives zero Touch AC or CMD and drops -3.40 PI in cross-bound archives."
                    ),
                    wasted_gp=int(ait.get("cost_gp", 18000)) - 8000,
                    affected_items=[ait["name"]],
                    rule_ref="Cross-Bound Items Analysis",
                    recommendation="Cap Amulet of Natural Armor at +1/+2 (or +0 with Barkskin) and reinvest 10,000+ gp into Cloak +5 or Boots of Speed.",
                )
        for it in items:
            if "quicken" in str(it.get("name", "")).lower() and "rod" in str(it.get("name", "")).lower() and int(it.get("cost_gp", 0)) >= 30000:
                _add_finding(
                    code="QUADRATIC_WBL_QUICKEN_ROD",
                    severity="LOW",
                    title=f"Level {level} Pacing-Regime Trap: {it['name']} ({int(it.get('cost_gp', 35000)):,} gp)",
                    detail=(
                        f"Lesser Quicken Rod consumes {100.0 * int(it.get('cost_gp', 35000)) / max(1, WBL_TABLE.get(level, 108000)):.1f}% "
                        f"of WBL for 3/day swift spells (+0.008..+0.013 PI/1k gp at L12; 0.0% adoption in Upper QD)."
                    ),
                    wasted_gp=int(it.get("cost_gp", 35000)),
                    affected_items=[it["name"]],
                    rule_ref="Cross-Bound Items Analysis (Pacing-Regime Traps)",
                    recommendation="Defer Lesser Quicken Rod until Level 14+ and fund Cloak +5, Belt of Con +4, Dusty Rose Prism, and Lesser Persistent Rod.",
                )

    # 8. 40,000 gp Dual-Stat Belt + Cloak <= +3 Suboptimality
    if belt_item is not None:
        b_abs = belt_item.get("ability_bonuses") or {}
        if len(b_abs) >= 2 and int(belt_item.get("cost_gp", 0)) >= 36000 and cloak_bonus <= 3:
            _add_finding(
                code="DUAL_BELT_LOW_CLOAK",
                severity="HIGH",
                title=f"40,000 gp Dual-Stat Belt + Cloak +{cloak_bonus} Suboptimality",
                detail=(
                    f"{belt_item['name']} (40,000 gp) pays a 50% slot-consolidation tax (+24,000 gp) while leaving "
                    f"Cloak of Resistance at +{cloak_bonus} ({cloak_bonus * cloak_bonus * 1000:,} gp). "
                    f"Swapping to a 16,000 gp single-stat Belt +4 + 25,000 gp Cloak +5 lifts all three saves by +{5 - cloak_bonus} "
                    f"and saves {40000 + cloak_bonus * cloak_bonus * 1000 - 41000:,} gp."
                ),
                wasted_gp=max(0, 40000 + cloak_bonus * cloak_bonus * 1000 - 41000),
                affected_items=[belt_item["name"]] + ([cloak_item["name"]] if cloak_item else []),
                rule_ref="Cross-Bound Items Analysis (40k Dual-Stat Belt Substitution)",
                recommendation="Swap Dual Belt +4 (40k) + Cloak <= +3 for Single-Stat Belt +4 (16k) + Cloak of Resistance +5 (25k), saving GP and raising saves.",
            )

    # 9. One-Shot Combat Potion Gold-Bleed Trap without Alchemical Allocation
    wbl_spent = sum(int(i.get("cost_gp", 0)) for i in items)
    burnable_pct = 100.0 * burnable_potion_gp / max(1, wbl_spent)
    is_gold_bleed = bool(value_report is not None and value_report.endurance_archetype == "GOLD_BLEED_BURNER")
    if (not has_alchemical_allocation) and (burnable_potion_gp >= 2000 or burnable_pct >= 12.0 or is_gold_bleed):
        _add_finding(
            code="ONE_SHOT_POTION_GOLD_BLEED",
            severity="HIGH",
            title="One-Shot Combat Potion Gold-Bleed Trap (No Alchemical Allocation)",
            detail=(
                f"Carries {burnable_potion_gp:,} gp ({burnable_pct:.1f}% of spent WBL) in single-use potions/elixirs "
                f"without Alchemical Allocation reuse. One-shot combat potion spam burns >35% of encounter loot "
                f"and triggers GOLD_BLEED_BURNER attrition."
            ),
            wasted_gp=burnable_potion_gp,
            affected_items=burnable_potion_names[:6],
            rule_ref="Adventuring-Day Conservation Engine (GOLD_BLEED_BURNER)",
            recommendation="Replace burnable combat potions with permanent Big-Six/Boots of Speed gear, or pair with Alchemist Alchemical Allocation.",
        )

    # 10. Piranha Strike on High-Sneak-Attack Unchained Rogue (or non-light weapon)
    if "Piranha Strike" in feats:
        rogue_lvl = int(class_levels.get("class:unchained_rogue", 0)) + int(class_levels.get("class:rogue", 0))
        if rogue_lvl >= 7:
            sa_dice = (rogue_lvl + 1) // 2
            _add_finding(
                code="PIRANHA_STRIKE_HIGH_SA_ROGUE",
                severity="MEDIUM",
                title=f"Piranha Strike Penalty Trap on {sa_dice}d6 Sneak Attack Rogue",
                detail=(
                    f"With {sa_dice}d6 Sneak Attack on 3/4 BAB TWF iteratives, leaving Piranha Strike active during flanking "
                    f"loses ~7.64 DPR (-0.29 Normal PI) due to the attack penalty. Keep it strictly toggled OFF during Sneak Attacks "
                    f"(or swap for Improved Critical / Toughness; completely obsoleted by EitR Risky Strike)."
                ),
                wasted_gp=0,
                affected_items=["Feat: Piranha Strike"],
                rule_ref="Cross-Bound Feats Analysis (Sargava p. 16)",
                recommendation="Toggle Piranha Strike off whenever Sneak Attack applies, or swap the feat slot for Improved Critical / Toughness.",
            )
        wep_names = [str(it.get("name", "")).lower() for it in items if it.get("slot") == "weapon"]
        if wep_names and all(any(h in w for h in ("rapier", "scimitar", "longsword", "greatsword", "falchion", "bow")) for w in wep_names):
            _add_finding(
                code="PIRANHA_STRIKE_NON_LIGHT_WEAPON",
                severity="HIGH",
                title="Piranha Strike RAW-Ineligible on Non-Light Primary Weapons",
                detail="Strict RAW (Sargava p. 16) restricts Piranha Strike to light weapons only; Rapiers and one-handed weapons gain +0 damage.",
                wasted_gp=0,
                affected_items=["Feat: Piranha Strike"],
                rule_ref="Sargava, the Lost Colony p. 16",
                recommendation="Drop Piranha Strike on non-light weapons or switch to EitR 2021 free Risky Strike.",
            )

    # 11. Low Cloak of Resistance (< +4 at L12; scaled by level)
    target_cloak = 5 if level >= 16 else (4 if level >= 12 else (3 if level >= 9 else (2 if level >= 6 else 1)))
    if cloak_bonus < target_cloak:
        upgrade_cost = (target_cloak * target_cloak - cloak_bonus * cloak_bonus) * 1000
        _add_finding(
            code="LOW_CLOAK_OF_RESISTANCE",
            severity="MEDIUM" if cloak_bonus >= target_cloak - 1 else "HIGH",
            title=f"Under-Funded Cloak of Resistance (+{cloak_bonus} vs recommended +{target_cloak}+ at Level {level})",
            detail=(
                f"Cloak of Resistance is the highest gp-efficiency defensive item in PF1e. "
                f"At Level 12, even +4 -> +5 (+0.0845 PI/1k gp) beats Ring of Protection +2 -> +3 (+0.0614/1k gp) by 38%."
            ),
            wasted_gp=0,
            affected_items=[cloak_item["name"]] if cloak_item else ["Slot: shoulders (missing Cloak)"],
            rule_ref="Cross-Bound Items Analysis (Cloak Marginal ROI Curve)",
            recommendation=f"Upgrade Cloak of Resistance to +{target_cloak} (+{upgrade_cost:,} gp) or +5 before buying +3 Ring/Amulet or 40k Dual Belt.",
        )

    # 12. Missing Boots of Speed on Full-Attack Martials
    wants_boots, boots_exc_note = _is_full_attack_martial(entry, blob)
    if wants_boots and not has_boots_of_speed and level >= 9:
        feet_item = next((it for it in items if it.get("slot") == "feet"), None)
        feet_note = f" (currently occupies feet slot with {feet_item['name']})" if feet_item else ""
        _add_finding(
            code="MISSING_BOOTS_OF_SPEED",
            severity="MEDIUM",
            title="Full-Attack Martial Missing Boots of Speed",
            detail=(
                f"Boots of Speed (12,000 gp) deliver 10 rds/day of free-action Haste (+1 full-BAB attack, +1 atk/AC/Ref, +30 ft speed), "
                f"yielding +2.73 Standard-30 / +4.52 Upper QD Normal PI (+0.227..+0.377/1k gp){feet_note}."
            ),
            wasted_gp=0,
            affected_items=[feet_item["name"]] if feet_item else ["Slot: feet (empty)"],
            rule_ref="Cross-Bound Items Analysis (Boots of Speed ROI)",
            recommendation="Equip Boots of Speed (12,000 gp), funded if needed by downgrading Dual Belt +4 or removing shadowed Amulet of Natural Armor.",
        )

    sev_counts = {
        s: sum(1 for f in findings if f["severity"] == s)
        for s in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")
    }
    # Avoid double counting wasted GP across overlapping findings on the same item
    wasted_by_item: Dict[str, int] = {}
    for f in findings:
        if f["wasted_gp"] > 0:
            key = f["affected_items"][0] if f["affected_items"] else f["code"]
            wasted_by_item[key] = max(wasted_by_item.get(key, 0), int(f["wasted_gp"]))

    return {
        "bonus_ledger_totals": ledger.all_targets(),
        "bonus_ledger_wasted": wasted,
        "findings": findings,
        "finding_count": len(findings),
        "counts_by_severity": sev_counts,
        "estimated_recoverable_gp": sum(wasted_by_item.values()),
        "boots_of_speed_exception": boots_exc_note,
        "original_book_verified": False,
    }


# ============================================================================
# 4. Layer C: Standard 30 Table-Band Benchmarking
# ============================================================================

def infer_tactical_role(entry: Dict[str, Any], value_report: Optional[BuildValueReport] = None) -> str:
    pc = entry.get("progression_curve") or {}
    if pc.get("tactical_role") in VALID_TACTICAL_ROLES:
        return str(pc["tactical_role"])

    role_l = str(entry.get("role") or "").lower()
    tags_l = {str(t).lower() for t in (entry.get("tags") or [])}
    for r in VALID_TACTICAL_ROLES:
        if r in tags_l or r in role_l:
            return r

    class_levels = entry.get("class_levels") or {}
    items = entry.get("items") or []
    if any(k in role_l for k in ("archer", "ranged", "bomber", "gunslinger", "blaster")):
        return "ranged"
    if any(k in role_l for k in ("flank", "rogue", "scout", "sneak", "twf")):
        return "flanker"
    if any(k in role_l for k in ("tank", "shield", "trip")):
        return "tank"
    if any(k in role_l for k in ("healer", "support", "buffer", "channel", "summon")):
        return "support"
    if any(k in role_l for k in ("controller", "illusion", "hex", "wizard", "arcanist")):
        return "controller"

    if any(int(class_levels.get(c, 0)) >= 6 for c in ("class:wizard", "class:sorcerer", "class:witch", "class:arcanist")):
        return "controller"
    if any(int(class_levels.get(c, 0)) >= 6 for c in ("class:cleric", "class:oracle", "class:shaman", "class:bard", "class:unchained_summoner", "class:summoner")):
        return "support"
    if any(int(class_levels.get(c, 0)) >= 6 for c in ("class:rogue", "class:unchained_rogue", "class:slayer", "class:hunter")):
        return "flanker"
    if any(it.get("slot") == "weapon" and any(rw in str(it.get("name", "")).lower() for rw in ("bow", "crossbow", "gun", "pistol", "musket")) for it in items):
        return "ranged"
    if any(it.get("slot") == "shield" for it in items) or int(class_levels.get("class:paladin", 0)) >= 6:
        return "tank"
    if value_report is not None and value_report.offense_axis.metrics.get("control_lockdown_rate", 0.0) >= 0.35:
        return "controller"
    return "frontliner"


def _percentile_rank(value: float, cohort: Sequence[float]) -> float:
    if not cohort:
        return 50.0
    below = sum(1 for x in cohort if x < value - 1e-9)
    equal = sum(1 for x in cohort if abs(x - value) <= 1e-9)
    return round(100.0 * (below + 0.5 * equal) / len(cohort), 1)


def benchmark_against_standard_30(
    entry: Dict[str, Any],
    value_report: BuildValueReport,
) -> Dict[str, Any]:
    """Compute exact percentile ranks overall, within tactical role, and across all 6 axes."""
    reg = load_standard_30_registry()
    std_builds = reg["builds"]
    role = infer_tactical_role(entry, value_report)

    all_pis = [float(b["normal_day_power_index"]) for b in std_builds]
    role_builds = [b for b in std_builds if b.get("tactical_role") == role]
    role_pis = [float(b["normal_day_power_index"]) for b in role_builds]

    my_pi = float(value_report.normal_day_power_index)
    overall_pct = _percentile_rank(my_pi, all_pis)
    role_pct = _percentile_rank(my_pi, role_pis) if role_pis else overall_pct

    std_mean = float(reg["middle_bound_summary"]["normal_day_mean"])
    std_median = float(reg["middle_bound_summary"]["normal_day_median"])
    std_min = float(reg["middle_bound_summary"]["normal_day_min"])
    std_max = float(reg["middle_bound_summary"]["normal_day_max"])

    if my_pi < std_min:
        placement = "BELOW_STANDARD_30"
    elif my_pi < std_median:
        placement = "LOWER_HALF_STANDARD_30"
    elif my_pi <= std_max:
        placement = "UPPER_HALF_STANDARD_30"
    else:
        placement = "ABOVE_STANDARD_30"

    # Rank position among Standard 30 (1 = highest)
    higher_count = sum(1 for x in all_pis if x > my_pi + 1e-9)
    rank_pos = higher_count + 1

    my_axes = {
        "offense": value_report.offense_axis.score,
        "defense": value_report.defense_axis.score,
        "saves": value_report.save_axis.score,
        "action_sustainability": value_report.action_sustainability_axis.score,
        "economy_leverage": value_report.economy_leverage_axis.score,
        "versatility_resilience": value_report.versatility_resilience_axis.score,
    }
    my_bands = {
        "offense": value_report.offense_axis.band,
        "defense": value_report.defense_axis.band,
        "saves": value_report.save_axis.band,
        "action_sustainability": value_report.action_sustainability_axis.band,
        "economy_leverage": value_report.economy_leverage_axis.band,
        "versatility_resilience": value_report.versatility_resilience_axis.band,
    }

    axis_benchmarks: Dict[str, Dict[str, Any]] = {}
    for ax in VALUE_AXES:
        cohort_ax = [float(b["axis_scores"][ax]) for b in std_builds]
        ax_mean = round(sum(cohort_ax) / len(cohort_ax), 2)
        sc = round(float(my_axes[ax]), 2)
        axis_benchmarks[ax] = {
            "score": sc,
            "band": my_bands[ax],
            "std30_mean": ax_mean,
            "delta_vs_std30_mean": round(sc - ax_mean, 2),
            "percentile": _percentile_rank(sc, cohort_ax),
        }

    core_axes = ("offense", "defense", "saves", "action_sustainability", "versatility_resilience")
    weakest_axis = min(core_axes, key=lambda a: my_axes[a])
    strongest_axis = max(core_axes, key=lambda a: my_axes[a])

    audit = value_report.regime_audit or {}
    return {
        "tactical_role": role,
        "normal_day_power_index": round(my_pi, 2),
        "short_day_power_index": round(float(value_report.short_day_power_index), 2),
        "grueling_crawl_power_index": round(float(value_report.grueling_crawl_power_index), 2),
        "regime_volatility": round(float(value_report.regime_volatility), 2),
        "balance_band": value_report.balance_band,
        "endurance_archetype": value_report.endurance_archetype,
        "gm_pacing_diagnosis": audit.get("gm_pacing_diagnosis", ""),
        "overall_percentile": overall_pct,
        "rank_vs_standard_30": rank_pos,
        "standard_30_count": len(std_builds),
        "delta_vs_std30_mean": round(my_pi - std_mean, 2),
        "delta_vs_std30_median": round(my_pi - std_median, 2),
        "band_placement": placement,
        "role_percentile": role_pct,
        "role_cohort_size": len(role_builds),
        "role_mean_pi": round(sum(role_pis) / len(role_pis), 2) if role_pis else std_mean,
        "role_range": [round(min(role_pis), 2), round(max(role_pis), 2)] if role_pis else [std_min, std_max],
        "axis_benchmarks": axis_benchmarks,
        "weakest_axis": weakest_axis,
        "strongest_axis": strongest_axis,
        "floor_failures": list(value_report.floor_failures),
        "ceiling_breakouts": list(value_report.ceiling_breakouts),
        "original_book_verified": False,
    }


# ============================================================================
# 5. Layer D: Paizo 1PP vs Elephant in the Room (2021) Comparison
# ============================================================================

_EITR_FREE_UNIVERSAL_TAXES: Dict[str, str] = {
    "power attack": "Universal free Risky Strike (BAB +1)",
    "deadly aim": "Universal free Risky Strike (BAB +1)",
    "weapon finesse": "Universal free Finesse/Agile weapon rule",
    "combat expertise": "Universal free Defensive Stance (BAB +1)",
    "stand still": "Universal free Hamstring maneuver",
}

_EITR_CONSOLIDATION_MAP: Dict[str, str] = {
    "improved trip": "Deft Maneuvers",
    "improved disarm": "Deft Maneuvers",
    "improved feint": "Deft Maneuvers",
    "improved bull rush": "Powerful Maneuvers",
    "improved overrun": "Powerful Maneuvers",
    "improved sunder": "Powerful Maneuvers",
    "improved unarmed strike": "Unarmed Combatant",
    "improved grapple": "Unarmed Combatant",
    "mobility": "Dodge",
    "improved two-weapon fighting": "Greater Two-Weapon Fighting",
    "exotic weapon proficiency": "Weapon Proficiency",
    "martial weapon proficiency": "Weapon Proficiency",
    "scorpion style": "Scorpion Stance",
    "throw anything": "Catch Off-Guard",
}


def compare_1pp_vs_eitr(
    entry: Dict[str, Any],
    catalog: Optional[PF1Catalog] = None,
    *,
    pin_feat_levels: bool = True,
) -> Dict[str, Any]:
    """Compare a build under Paizo 1PP vs Elephant in the Room (2021), listing freed feat slots."""
    cat = _get_catalog(catalog)
    feats_rows = list(entry.get("feats_by_level") or [])
    feat_names_lower = {str(r["feat"]).strip().lower() for r in feats_rows}

    # Live Z3 check of the build AS-IS under EitR 2021
    raw_eitr_spec = _entry_to_spec_flexible(
        entry,
        strip_gear_for_amf=False,
        pin_feat_levels=pin_feat_levels,
        ruleset_override="elephant_in_the_room_2021",
    )
    raw_eitr_res = verify_build_z3(raw_eitr_spec, cat, check_lean=False)
    raw_eitr_unsat = sorted({c["axiom_id"] for c in (raw_eitr_res.get("unsat_core") or [])})

    removed_tax_feats: List[Dict[str, Any]] = []
    converted_feats: List[Dict[str, Any]] = []
    pbs_ordering_notes: List[str] = []
    migrated_rows: List[Dict[str, Any]] = []
    seen_targets: Set[str] = set()
    freed_slots = 0
    optional_freed_slots = 0

    # Pre-seed seen_targets with existing non-removed target feats (e.g. Dodge, Greater TWF)
    for r in feats_rows:
        fl = str(r["feat"]).strip().lower()
        if not cat.is_feat_removed_eitr(r["feat"]):
            seen_targets.add(fl)

    for r in feats_rows:
        fn = str(r["feat"]).strip()
        fl = fn.lower()
        lv = int(r.get("level") or 1)

        if fl in _EITR_FREE_UNIVERSAL_TAXES:
            freed_slots += 1
            removed_tax_feats.append({
                "feat": fn,
                "level": lv,
                "replacement": _EITR_FREE_UNIVERSAL_TAXES[fl],
                "frees_slot": True,
            })
            continue

        if fl == "piranha strike":
            optional_freed_slots += 1
            removed_tax_feats.append({
                "feat": fn,
                "level": lv,
                "replacement": "Superseded by universal free Risky Strike (works on light weapons)",
                "frees_slot": True,
                "optional": True,
            })
            # Drop in migrated EitR build because Risky Strike covers light weapons free
            continue

        if fl in _EITR_CONSOLIDATION_MAP or cat.is_feat_removed_eitr(fn):
            target = _EITR_CONSOLIDATION_MAP.get(fl)
            if target:
                tl = target.lower()
                if tl in seen_targets:
                    freed_slots += 1
                    removed_tax_feats.append({
                        "feat": fn,
                        "level": lv,
                        "replacement": f"Absorbed into already-owned '{target}'",
                        "frees_slot": True,
                    })
                else:
                    seen_targets.add(tl)
                    converted_feats.append({
                        "from_feat": fn,
                        "to_feat": target,
                        "level": lv,
                        "note": f"Consolidated into '{target}' (0 net slots freed, expanded maneuver/scaling value).",
                    })
                    migrated_rows.append({
                        "level": lv,
                        "feat": target,
                        "purpose": f"EitR 2021 consolidated replacement for {fn}",
                    })
            else:
                freed_slots += 1
                removed_tax_feats.append({
                    "feat": fn,
                    "level": lv,
                    "replacement": "Removed under EitR 2021",
                    "frees_slot": True,
                })
            continue

        migrated_rows.append(dict(r))

    # Check Point-Blank Shot vs Precise Shot ordering under EitR 2021
    pbs_idx = next((i for i, r in enumerate(migrated_rows) if str(r["feat"]).strip().lower() == "point-blank shot"), None)
    ps_idx = next((i for i, r in enumerate(migrated_rows) if str(r["feat"]).strip().lower() == "precise shot"), None)
    pbs_inverted = False
    if pbs_idx is not None:
        optional_freed_slots += 1
        if ps_idx is not None:
            pbs_lv = int(migrated_rows[pbs_idx]["level"])
            ps_lv = int(migrated_rows[ps_idx]["level"])
            if pbs_lv <= ps_lv:
                pbs_inverted = True
                pbs_ordering_notes.append(
                    f"Inverted EitR archery chain: Point-Blank Shot (L{pbs_lv}) precedes Precise Shot (L{ps_lv}). "
                    f"Under EitR 2021, Precise Shot is the root feat and Point-Blank Shot requires Precise Shot — "
                    f"swap their levels or drop Point-Blank Shot to free +1 optional feat slot."
                )
                # Swap levels in migrated build so it verifies cleanly in Z3
                migrated_rows[pbs_idx]["level"], migrated_rows[ps_idx]["level"] = ps_lv, pbs_lv
                if migrated_rows[pbs_idx]["level"] == migrated_rows[ps_idx]["level"]:
                    # Put Precise Shot first in list order if same level
                    if ps_idx > pbs_idx:
                        migrated_rows[pbs_idx], migrated_rows[ps_idx] = migrated_rows[ps_idx], migrated_rows[pbs_idx]
        else:
            pbs_inverted = True
            pbs_ordering_notes.append(
                "Point-Blank Shot requires Precise Shot under EitR 2021 (Precise Shot is missing); "
                "replace Point-Blank Shot with Precise Shot."
            )
            migrated_rows[pbs_idx]["feat"] = "Precise Shot"

    # Build migrated entry and verify live in Z3 under EitR 2021
    migrated_entry = copy.deepcopy(entry)
    migrated_entry["ruleset"] = "elephant_in_the_room_2021"
    migrated_entry["feats_by_level"] = migrated_rows

    # Migrate Animal Companion / Mount feats under EitR 2021 Appendix III
    companion_removed_taxes: List[Dict[str, Any]] = []
    companion_freed_slots = 0
    comp = migrated_entry.get("companion")
    if isinstance(comp, dict):
        cfeat_key = "feats" if comp.get("feats") else ("companion_feats" if comp.get("companion_feats") else None)
        if cfeat_key:
            new_cfeats: List[str] = []
            seen_cf: Set[str] = set()
            for cf in comp[cfeat_key]:
                cfl = str(cf).strip().lower()
                if cfl in _EITR_FREE_UNIVERSAL_TAXES:
                    companion_freed_slots += 1
                    companion_removed_taxes.append({
                        "feat": str(cf),
                        "replacement": _EITR_FREE_UNIVERSAL_TAXES[cfl],
                    })
                    continue
                if cfl in _EITR_CONSOLIDATION_MAP or cat.is_feat_removed_eitr(str(cf)):
                    tgt = _EITR_CONSOLIDATION_MAP.get(cfl)
                    if tgt and tgt.lower() not in seen_cf:
                        seen_cf.add(tgt.lower())
                        new_cfeats.append(tgt)
                    else:
                        companion_freed_slots += 1
                        companion_removed_taxes.append({
                            "feat": str(cf),
                            "replacement": tgt or "Removed under EitR 2021",
                        })
                    continue
                seen_cf.add(cfl)
                new_cfeats.append(str(cf))
            comp[cfeat_key] = new_cfeats

    migrated_spec = _entry_to_spec_flexible(
        migrated_entry,
        strip_gear_for_amf=False,
        unpin_all_feats=True,  # allow Z3 to validate legal EitR slot scheduling
        ruleset_override="elephant_in_the_room_2021",
    )
    migrated_res = verify_build_z3(migrated_spec, cat, check_lean=False)
    migrated_unsat = sorted({c["axiom_id"] for c in (migrated_res.get("unsat_core") or [])})

    # Suggest Z3-verified fill feats for newly freed slots
    total_available_new_slots = freed_slots + (1 if "piranha strike" in feat_names_lower else 0)
    cl_map = entry.get("class_levels") or {}
    has_casting = any(
        int(cl_map.get(cid, 0)) > 0
        for cid in (
            "class:wizard", "class:sorcerer", "class:witch", "class:arcanist",
            "class:cleric", "class:druid", "class:oracle", "class:shaman",
            "class:psychic", "class:bard", "class:skald", "class:magus",
            "class:inquisitor", "class:warpriest", "class:summoner",
            "class:unchained_summoner", "class:hunter", "class:bloodrager",
            "class:ranger", "class:paladin",
        )
    )
    candidate_fills = [
        ("Iron Will", "+2 Will save (98-100% HOF adoption across all martial chassis)"),
        ("Improved Initiative", "+4 Initiative (wins Round 1 action economy)"),
        ("Dodge", "+1 Dodge AC + absorbed Mobility (+4 AC vs AoOs; 96% EitR Workhorse adoption)"),
        ("Toughness", "+1 HP/level frontline durability (66% EitR HOF adoption)"),
        ("Combat Reflexes", "Extra AoOs/round (86% HOF/Workhorse adoption)"),
        ("Improved Critical", "Doubles threat range across entire EitR weapon group"),
        ("Lightning Reflexes", "+2 Reflex save to patch weak Reflex progression"),
        ("Blind-Fight", "Reroll concealment miss chances against Blur/Displacement"),
        ("Step Up", "Immediate 5-ft step to pressure enemy casters"),
    ]
    if has_casting:
        candidate_fills.append(("Spell Penetration", "+2 CL vs Spell Resistance for gishes/casters"))
    verified_fill_suggestions: List[Dict[str, str]] = []
    if total_available_new_slots > 0 and migrated_res.get("status") == "PROVEN_LEGAL":
        cur_migrated_lower = {str(r["feat"]).strip().lower() for r in migrated_rows}
        for fname, reason in candidate_fills:
            if len(verified_fill_suggestions) >= min(3, total_available_new_slots + 1):
                break
            if fname.lower() in cur_migrated_lower:
                continue
            test_e = copy.deepcopy(migrated_entry)
            test_e["feats_by_level"].append({"level": int(entry.get("level", 12)), "feat": fname, "purpose": reason})
            test_spec = _entry_to_spec_flexible(
                test_e,
                strip_gear_for_amf=False,
                unpin_all_feats=True,
                ruleset_override="elephant_in_the_room_2021",
            )
            tr = verify_build_z3(test_spec, cat, check_lean=False)
            if tr.get("status") == "PROVEN_LEGAL":
                verified_fill_suggestions.append({"feat": fname, "reason": reason, "z3_eitr_verified": True})

    # Weapon-group upgrades
    group_feats_owned = [
        str(r["feat"]) for r in feats_rows
        if str(r["feat"]).strip().lower() in (
            "weapon focus", "greater weapon focus", "weapon specialization",
            "greater weapon specialization", "improved critical",
        )
    ]

    return {
        "raw_eitr_z3_status": raw_eitr_res.get("status"),
        "raw_eitr_unsat_axioms": raw_eitr_unsat,
        "migrated_eitr_z3_status": migrated_res.get("status"),
        "migrated_eitr_unsat_axioms": migrated_unsat,
        "removed_tax_feats": removed_tax_feats,
        "converted_feats": converted_feats,
        "pbs_ordering_inverted": pbs_inverted,
        "pbs_ordering_notes": pbs_ordering_notes,
        "freed_feat_slots": freed_slots,
        "optional_freed_slots": optional_freed_slots,
        "companion_removed_tax_feats": companion_removed_taxes,
        "companion_freed_feat_slots": companion_freed_slots,
        "weapon_group_upgraded_feats": group_feats_owned,
        "verified_fill_suggestions": verified_fill_suggestions,
        "original_book_verified": False,
    }


# ============================================================================
# 6. Layer E: Legality-Verified Upgrade Advisor (Clone + Z3 + Live Value Delta)
# ============================================================================

def _find_item_idx(items: List[Dict[str, Any]], predicate) -> Optional[int]:
    for idx, it in enumerate(items):
        if predicate(it):
            return idx
    return None


def _recompute_gear_ability_bonuses(entry: Dict[str, Any]) -> None:
    bon: Dict[str, int] = {}
    for it in entry.get("items") or []:
        for ab, val in (it.get("ability_bonuses") or {}).items():
            k = str(ab).lower()
            bon[k] = max(bon.get(k, 0), int(val))
    entry["gear_ability_bonuses"] = bon


def _clone_and_apply_deltas(
    base_entry: Dict[str, Any],
    base_profile: BuildCombatProfile,
    base_report: BuildValueReport,
    cand_entry: Dict[str, Any],
    deltas: Dict[str, Any],
    catalog: PF1Catalog,
    *,
    require_amf_legal: bool,
    pin_feat_levels: bool = True,
) -> Optional[Dict[str, Any]]:
    """Verify a candidate cloned build live in Z3 (+AMF +WBL) and compute exact PI/GP deltas."""
    _recompute_gear_ability_bonuses(cand_entry)

    level = max(1, int(cand_entry.get("level", 12)))
    wbl_cap = int(WBL_TABLE.get(level, 108000))
    cand_cost = sum(int(i.get("cost_gp", 0)) for i in (cand_entry.get("items") or []))
    base_cost = sum(int(i.get("cost_gp", 0)) for i in (base_entry.get("items") or []))
    max_item_gp = max((int(i.get("cost_gp", 0)) for i in (cand_entry.get("items") or [])), default=0)

    if cand_cost > wbl_cap:
        return None
    if max_item_gp > (wbl_cap // 2):
        return None

    # Live Z3 verification on candidate build
    cand_spec = _entry_to_spec_flexible(
        cand_entry,
        strip_gear_for_amf=False,
        pin_feat_levels=pin_feat_levels,
        enforce_half_wbl=True,
    )
    z3_res = verify_build_z3(cand_spec, catalog, check_lean=False)
    if z3_res.get("status") != "PROVEN_LEGAL":
        return None

    amf_ok = True
    if require_amf_legal:
        amf_spec = _entry_to_spec_flexible(
            cand_entry,
            strip_gear_for_amf=True,
            pin_feat_levels=pin_feat_levels,
        )
        amf_res = verify_build_z3(amf_spec, catalog, check_lean=False)
        amf_ok = amf_res.get("status") == "PROVEN_LEGAL"
        if not amf_ok:
            return None

    # Construct mechanically-propagated BuildCombatProfile + synchronized ResourceEnduranceSpec
    new_prof = copy.deepcopy(base_profile)
    new_prof.wbl_spent_gp = float(cand_cost)
    if base_profile.wbl_spent_gp > 0:
        # Preserve crafting multiplier ratio if any, adjusting proportionally to spend
        mult_ratio = base_profile.effective_market_value_gp / max(1.0, base_profile.wbl_spent_gp)
        new_prof.effective_market_value_gp = round(cand_cost * mult_ratio, 2)
    else:
        new_prof.effective_market_value_gp = float(cand_cost)

    new_prof.hp = max(10.0, base_profile.hp + float(deltas.get("hp", 0.0)))
    new_prof.ac = max(10, base_profile.ac + int(deltas.get("ac", 0)))
    new_prof.touch_ac = max(10, base_profile.touch_ac + int(deltas.get("touch_ac", 0)))
    new_prof.flat_footed_ac = max(10, base_profile.flat_footed_ac + int(deltas.get("flat_ac", 0)))
    new_prof.fort = base_profile.fort + int(deltas.get("fort", 0))
    new_prof.ref = base_profile.ref + int(deltas.get("ref", 0))
    new_prof.will = base_profile.will + int(deltas.get("will", 0))
    new_prof.initiative = base_profile.initiative + int(deltas.get("init", 0))
    new_prof.actions_per_round_equiv = min(
        3.5, max(1.0, base_profile.actions_per_round_equiv + float(deltas.get("actions", 0.0)))
    )

    dpr_mult = float(deltas.get("dpr_mult", 1.0))
    dpr_flat = float(deltas.get("dpr_flat", 0.0))
    new_prof.expected_dpr_vs_ac = round(max(0.0, base_profile.expected_dpr_vs_ac * dpr_mult + dpr_flat), 2)
    new_prof.nova_dpr = round(max(new_prof.expected_dpr_vs_ac, base_profile.nova_dpr * dpr_mult + dpr_flat), 2)

    if "control_delta" in deltas:
        new_prof.control_lockdown_rate = round(
            max(0.0, min(0.90, base_profile.control_lockdown_rate + float(deltas["control_delta"]))), 4
        )
    if deltas.get("bypasses_dr") is not None:
        new_prof.bypasses_dr = bool(deltas["bypasses_dr"])
    if "consumable_share_pct" in deltas:
        new_prof.consumable_share_pct = float(deltas["consumable_share_pct"])

    # Synchronize ResourceEnduranceSpec so 3-regime conservation reflects exact upgrades
    if new_prof.resource_spec is not None:
        rs = copy.deepcopy(new_prof.resource_spec)
        rs.full_tempo_dpr = new_prof.expected_dpr_vs_ac
        rs.nova_dpr = new_prof.nova_dpr
        if rs.full_tempo_dpr > 0 and base_profile.expected_dpr_vs_ac > 0:
            ratio = new_prof.expected_dpr_vs_ac / base_profile.expected_dpr_vs_ac
            rs.fallback_dpr = round(rs.fallback_dpr * ratio, 2)
        if "control_delta" in deltas:
            rs.control_lockdown_peak = new_prof.control_lockdown_rate
        if deltas.get("add_boots_of_speed"):
            rs.haste_rounds_per_day = max(rs.haste_rounds_per_day, 10.0)
            rs.haste_dpr_bonus_fraction = max(rs.haste_dpr_bonus_fraction, 0.22)
            rs.encounter_ac_bonus = max(rs.encounter_ac_bonus, 1.0)
        if deltas.get("remove_quicken_rod"):
            rs.quicken_charges = 0
        if deltas.get("fix_gold_bleed"):
            rs.offense_pool_kind = "unlimited"
            rs.mandatory_gp_burn_per_encounter = 0.0
            rs.encounter_ac_paid_gp = 0.0
            rs.miss_chance_paid_potions = 0.0
        new_prof.resource_spec = rs

    cand_report = evaluate_build_value(new_prof)

    gp_delta = cand_cost - base_cost
    norm_delta = round(cand_report.normal_day_power_index - base_report.normal_day_power_index, 2)
    short_delta = round(cand_report.short_day_power_index - base_report.short_day_power_index, 2)
    crawl_delta = round(cand_report.grueling_crawl_power_index - base_report.grueling_crawl_power_index, 2)

    axis_deltas = {
        "offense": round(cand_report.offense_axis.score - base_report.offense_axis.score, 2),
        "defense": round(cand_report.defense_axis.score - base_report.defense_axis.score, 2),
        "saves": round(cand_report.save_axis.score - base_report.save_axis.score, 2),
        "action_sustainability": round(
            cand_report.action_sustainability_axis.score - base_report.action_sustainability_axis.score, 2
        ),
        "economy_leverage": round(
            cand_report.economy_leverage_axis.score - base_report.economy_leverage_axis.score, 2
        ),
        "versatility_resilience": round(
            cand_report.versatility_resilience_axis.score - base_report.versatility_resilience_axis.score, 2
        ),
    }

    return {
        "z3_status": "PROVEN_LEGAL",
        "amf_no_gear_legal": amf_ok,
        "new_total_cost_gp": cand_cost,
        "gp_delta": gp_delta,
        "new_normal_day_pi": round(cand_report.normal_day_power_index, 2),
        "normal_day_pi_delta": norm_delta,
        "short_day_pi_delta": short_delta,
        "grueling_crawl_pi_delta": crawl_delta,
        "axis_deltas": axis_deltas,
        "new_balance_band": cand_report.balance_band,
        "new_endurance_archetype": cand_report.endurance_archetype,
    }


def _primary_belt_stat(entry: Dict[str, Any], belt_abs: Dict[str, int]) -> str:
    """Choose which physical stat to retain when converting a Dual-Stat Belt to a Single-Stat Belt."""
    class_levels = entry.get("class_levels") or {}
    if int(class_levels.get("class:kineticist", 0)) >= 4 and "con" in belt_abs:
        return "con"
    role = infer_tactical_role(entry)
    feats = {str(f.get("feat", "")).lower() for f in (entry.get("feats_by_level") or [])}
    if (
        role == "ranged"
        or int(class_levels.get("class:unchained_rogue", 0)) >= 3
        or int(class_levels.get("class:swashbuckler", 0)) >= 1
        or "fencing grace" in feats
        or "dervish dance" in feats
        or "weapon finesse" in feats
    ) and "dex" in belt_abs:
        return "dex"
    if "str" in belt_abs:
        return "str"
    if "dex" in belt_abs:
        return "dex"
    return next(iter(belt_abs.keys()))


def _belt_name_for_stat(stat: str, bonus: int) -> str:
    names = {
        "str": f"Belt of Giant Strength +{bonus}",
        "dex": f"Belt of Incredible Dexterity +{bonus}",
        "con": f"Belt of Mighty Constitution +{bonus}",
    }
    return names.get(stat, f"Belt of Physical Stat ({stat.upper()}) +{bonus}")


def _headband_name_for_stat(stat: str, bonus: int) -> str:
    names = {
        "int": f"Headband of Vast Intelligence +{bonus}",
        "wis": f"Headband of Inspired Wisdom +{bonus}",
        "cha": f"Headband of Alluring Charisma +{bonus}",
    }
    return names.get(stat, f"Headband of Mental Stat ({stat.upper()}) +{bonus}")


def advise_verified_upgrades(
    entry: Dict[str, Any],
    base_profile: BuildCombatProfile,
    base_report: BuildValueReport,
    legality: Dict[str, Any],
    trap_scan: Dict[str, Any],
    catalog: Optional[PF1Catalog] = None,
    *,
    max_upgrades: int = 5,
    pin_feat_levels: bool = True,
) -> List[Dict[str, Any]]:
    """Generate, clone, Z3-verify, score, and rank up to `max_upgrades` concrete upgrade prescriptions."""
    cat = _get_catalog(catalog)
    if not legality.get("z3_legal"):
        # For RAW-illegal builds, still provide diagnostic repair guidance without claiming illegal upgrades pass
        return []

    require_amf = bool(legality.get("amf_no_gear_legal"))
    level = max(1, int(entry.get("level", 12)))
    wbl_cap = int(WBL_TABLE.get(level, 108000))
    items = entry.get("items") or []
    base_cost = sum(int(i.get("cost_gp", 0)) for i in items)
    spare_gp = wbl_cap - base_cost
    blob = _entry_text_blob(entry)
    feats = {str(f.get("feat", "")) for f in (entry.get("feats_by_level") or [])}
    class_levels = entry.get("class_levels") or {}
    bm = load_cr_benchmark(level)

    trap_codes = {f["code"] for f in (trap_scan.get("findings") or [])}
    candidates: List[Dict[str, Any]] = []

    def _try_candidate(
        upgrade_id: str,
        category: str,
        title: str,
        summary: str,
        cand_entry: Dict[str, Any],
        deltas: Dict[str, Any],
        priority_bonus: float = 0.0,
    ) -> None:
        res = _clone_and_apply_deltas(
            entry,
            base_profile,
            base_report,
            cand_entry,
            deltas,
            cat,
            require_amf_legal=require_amf,
            pin_feat_levels=pin_feat_levels,
        )
        if res is None:
            return
        nd = res["normal_day_pi_delta"]
        gpd = res["gp_delta"]
        # Accept strictly positive PI upgrades OR GP-saving trap/overlap cleanups with non-negative PI
        if nd > 0.01 or (gpd < 0 and nd >= -0.02):
            score_rank = nd * 10.0 + priority_bonus + (0.00015 * (-gpd) if gpd < 0 else -0.00004 * gpd)
            candidates.append({
                "upgrade_id": upgrade_id,
                "category": category,
                "title": title,
                "summary": summary,
                **res,
                "_rank_score": round(score_rank, 4),
            })

    # Common indices
    cloak_idx = _find_item_idx(items, lambda it: "cloak of resistance" in str(it.get("name", "")).lower())
    cloak_cur = 0
    if cloak_idx is not None:
        m = re.search(r"\+(\d+)", str(items[cloak_idx]["name"]))
        cloak_cur = int(m.group(1)) if m else 1

    belt_idx = _find_item_idx(items, lambda it: it.get("slot") == "belt")
    aona_idx = _find_item_idx(items, lambda it: "amulet of natural armor" in str(it.get("name", "")).lower())
    aomf_idx = _find_item_idx(items, lambda it: "amulet of mighty fists" in str(it.get("name", "")).lower())
    jingasa_idx = _find_item_idx(items, lambda it: "jingasa of the fortunate soldier" in str(it.get("name", "")).lower())
    ring_idx = _find_item_idx(items, lambda it: "ring of protection" in str(it.get("name", "")).lower() and "eidolon" not in str(it.get("name", "")).lower())
    feet_idx = _find_item_idx(items, lambda it: it.get("slot") == "feet")
    has_boots_speed = any("boots of speed" in str(it.get("name", "")).lower() for it in items)
    has_dusty_rose = any("dusty rose prism" in str(it.get("name", "")).lower() and "cracked" not in str(it.get("name", "")).lower() for it in items)
    has_cracked_dr = any("cracked dusty rose prism" in str(it.get("name", "")).lower() for it in items)
    has_cracked_pg = any("cracked pale green prism" in str(it.get("name", "")).lower() for it in items)
    wants_boots, _ = _is_full_attack_martial(entry, blob)
    has_barkskin, _ = _has_barkskin_access(entry, blob)

    # ---- Candidate 1: Jingasa post-2016 errata fix ----
    if jingasa_idx is not None:
        # 1a: Drop Jingasa -> Dusty Rose Prism Ioun Stone (+1 insight AC/Touch/FF/CMD, 0 gp delta!)
        if not has_dusty_rose:
            ce = copy.deepcopy(entry)
            ce["items"].pop(jingasa_idx)
            ce["items"].append({
                "name": "Dusty Rose Prism Ioun Stone",
                "slot": "slotless",
                "cost_gp": 5000,
                "notes": "+1 insight bonus to AC, Touch AC, Flat-Footed AC, and CMD (replaces post-errata Jingasa)",
            })
            _try_candidate(
                "replace_jingasa_dusty_rose",
                "errata_trap_fix",
                "Replace post-2016 Jingasa (5,000 gp) with Dusty Rose Prism Ioun Stone (5,000 gp)",
                "Post-2016 Jingasa (+1 deflection) gives +0 AC next to Ring of Protection; Dusty Rose Prism grants +1 insight AC/Touch/FF/CMD at identical cost.",
                ce,
                {"ac": 1, "touch_ac": 1, "flat_ac": 1},
                priority_bonus=4.0,
            )
        # 1b: Remove Jingasa + shadowed AoNA -> Cloak +5 + Dusty Rose Prism + Cracked Dusty Rose Prism
        if aona_idx is not None and "AONA_BARKSKIN_OVERLAP" in trap_codes and cloak_idx is not None and cloak_cur < 5:
            ce = copy.deepcopy(entry)
            ce["items"] = [
                it for i, it in enumerate(ce["items"])
                if i not in (jingasa_idx, aona_idx)
            ]
            c_idx2 = _find_item_idx(ce["items"], lambda it: "cloak of resistance" in str(it.get("name", "")).lower())
            if c_idx2 is not None:
                ce["items"][c_idx2]["name"] = "Cloak of Resistance +5"
                ce["items"][c_idx2]["cost_gp"] = 25000
            if not has_dusty_rose:
                ce["items"].append({
                    "name": "Dusty Rose Prism Ioun Stone",
                    "slot": "slotless",
                    "cost_gp": 5000,
                    "notes": "+1 insight AC/Touch/FF/CMD",
                })
            if not has_cracked_dr:
                ce["items"].append({
                    "name": "Cracked Dusty Rose Prism Ioun Stone",
                    "slot": "slotless",
                    "cost_gp": 500,
                    "notes": "+1 competence Initiative",
                })
            save_step = 5 - cloak_cur
            _try_candidate(
                "purge_jingasa_aona_bundle",
                "overlap_and_errata_fix",
                f"Purge Jingasa + Barkskin-shadowed AoNA -> Cloak +5 + Dusty Rose Prism + Cracked DRP",
                f"Eliminates two BonusLedger overlaps (Jingasa + AoNA) to fund Cloak +{cloak_cur}->+5 (+{save_step} all saves), +1 insight AC/Touch, and +1 Initiative.",
                ce,
                {
                    "fort": save_step,
                    "ref": save_step,
                    "will": save_step,
                    "ac": 0 if has_dusty_rose else 1,
                    "touch_ac": 0 if has_dusty_rose else 1,
                    "flat_ac": 0 if has_dusty_rose else 1,
                    "init": 0 if has_cracked_dr else 1,
                },
                priority_bonus=5.5,
            )

    # ---- Candidate 2: Amulet of Natural Armor shadowed by Barkskin ----
    if aona_idx is not None and "AONA_BARKSKIN_OVERLAP" in trap_codes:
        aona_it = items[aona_idx]
        aona_gp = int(aona_it.get("cost_gp", 0))
        # 2a: Pure removal (saves 2k-8k gp at 0 AC loss!)
        ce_drop = copy.deepcopy(entry)
        ce_drop["items"].pop(aona_idx)
        _try_candidate(
            "drop_shadowed_aona",
            "overlap_fix",
            f"Drop Barkskin-shadowed {aona_it['name']} (save {aona_gp:,} gp)",
            "Barkskin (+5 natural armor enh) fully shadows Amulet of Natural Armor; dropping it recovers WBL with 0.0 AC loss under Barkskin.",
            ce_drop,
            {},
            priority_bonus=2.5,
        )
        # 2b: Reinvest shadowed AoNA into Cloak +1 step
        if cloak_idx is not None and cloak_cur < 5:
            next_c = cloak_cur + 1
            ce_c = copy.deepcopy(entry)
            ce_c["items"].pop(aona_idx)
            c2 = _find_item_idx(ce_c["items"], lambda it: "cloak of resistance" in str(it.get("name", "")).lower())
            if c2 is not None:
                ce_c["items"][c2]["name"] = f"Cloak of Resistance +{next_c}"
                ce_c["items"][c2]["cost_gp"] = next_c * next_c * 1000
                _try_candidate(
                    f"swap_shadowed_aona_to_cloak_{next_c}",
                    "overlap_fix",
                    f"Swap Barkskin-shadowed {aona_it['name']} -> Cloak of Resistance +{next_c}",
                    f"Redirects {aona_gp:,} gp wasted under Barkskin into +{next_c} Cloak (+1 all saves).",
                    ce_c,
                    {"fort": 1, "ref": 1, "will": 1},
                    priority_bonus=4.5,
                )
        # 2c: Reinvest shadowed AoNA into Dusty Rose Prism Ioun Stone (+1 insight AC/Touch/FF/CMD)
        if not has_dusty_rose and aona_gp >= 2000:
            ce_dr = copy.deepcopy(entry)
            ce_dr["items"].pop(aona_idx)
            ce_dr["items"].append({
                "name": "Dusty Rose Prism Ioun Stone",
                "slot": "slotless",
                "cost_gp": 5000,
                "notes": "+1 insight bonus to AC, Touch AC, Flat-Footed AC, and CMD (stacks with Barkskin)",
            })
            _try_candidate(
                "swap_shadowed_aona_to_dusty_rose",
                "overlap_fix",
                f"Swap Barkskin-shadowed {aona_it['name']} -> Dusty Rose Prism Ioun Stone (5,000 gp)",
                "Replaces shadowed natural armor bonus with +1 insight AC, Touch AC, Flat-Footed AC, and CMD that stacks with Barkskin.",
                ce_dr,
                {"ac": 1, "touch_ac": 1, "flat_ac": 1},
                priority_bonus=4.0,
            )

    # ---- Candidate 3: Amulet of Mighty Fists (+1 special) shadowed by GMF -> pure special AoMF (UE p. 252) ----
    if aomf_idx is not None and "AOMF_GMF_OVERLAP" in trap_codes:
        aomf_it = items[aomf_idx]
        specs = list(aomf_it.get("special_abilities") or [])
        sp_eq = int(aomf_it.get("special_equiv") or 1)
        pure_cost = sp_eq * sp_eq * 4000
        pure_lbl = " ".join(specs) if specs else "Frost"
        # 3a: Pure downgrade saving 12,000 gp
        ce_a = copy.deepcopy(entry)
        ce_a["items"][aomf_idx]["name"] = f"Amulet of Mighty Fists ({pure_lbl})"
        ce_a["items"][aomf_idx]["cost_gp"] = pure_cost
        ce_a["items"][aomf_idx]["base_enhancement"] = 0
        ce_a["items"][aomf_idx]["special_equiv"] = sp_eq
        _try_candidate(
            "downgrade_aomf_pure_special",
            "overlap_fix",
            f"Replace {aomf_it['name']} with pure AoMF ({pure_lbl}, {pure_cost:,} gp)",
            f"Greater Magic Fang already supplies +3 enhancement; UE p. 252 allows special-only AoMF, recovering {int(aomf_it.get('cost_gp', 0)) - pure_cost:,} gp at 0.0 DPR loss.",
            ce_a,
            {},
            priority_bonus=4.0,
        )
        # 3b: Reinvest 12,000 gp savings into Cloak +5 (+9k) + Cracked Dusty Rose Prism (+500)
        if cloak_idx is not None and cloak_cur < 5:
            ce_ab = copy.deepcopy(ce_a)
            ce_ab["items"][cloak_idx]["name"] = "Cloak of Resistance +5"
            ce_ab["items"][cloak_idx]["cost_gp"] = 25000
            add_init = 0
            if not has_cracked_dr:
                ce_ab["items"].append({
                    "name": "Cracked Dusty Rose Prism Ioun Stone",
                    "slot": "slotless",
                    "cost_gp": 500,
                    "notes": "+1 competence bonus to Initiative",
                })
                add_init = 1
            save_step = 5 - cloak_cur
            _try_candidate(
                "swap_aomf_savings_to_cloak5",
                "overlap_fix",
                f"Downgrade AoMF to pure {pure_lbl} (4k) -> Cloak of Resistance +5 + Cracked DRP",
                f"Reinvests 12,000 gp saved from GMF-shadowed AoMF into Cloak +5 (+{save_step} all saves) and +1 Initiative while remaining net GP-negative.",
                ce_ab,
                {"fort": save_step, "ref": save_step, "will": save_step, "init": add_init},
                priority_bonus=6.0,
            )

    # ---- Candidate 4: 40,000 gp Dual-Stat Belt -> 16,000 gp Single-Stat Belt +4 + Cloak +5 (+ Boots of Speed) ----
    if belt_idx is not None:
        b_it = items[belt_idx]
        b_abs = b_it.get("ability_bonuses") or {}
        if len(b_abs) >= 2 and int(b_it.get("cost_gp", 0)) >= 36000:
            keep_stat = _primary_belt_stat(entry, b_abs)
            dropped_stats = [ab for ab in b_abs if ab != keep_stat]
            drop_deltas = {"hp": 0.0, "fort": 0, "ref": 0, "will": 0, "ac": 0, "touch_ac": 0, "flat_ac": 0, "init": 0}
            for dst in dropped_stats:
                d_mod = int(b_abs[dst]) // 2
                if dst == "con":
                    drop_deltas["hp"] -= float(d_mod * level)
                    drop_deltas["fort"] -= d_mod
                elif dst == "dex":
                    drop_deltas["ref"] -= d_mod
                    drop_deltas["init"] -= d_mod
                    drop_deltas["touch_ac"] -= d_mod
                    # Check if armor Max Dex limits AC loss
                    arm_it = next((it for it in items if it.get("slot") == "armor"), None)
                    if not (arm_it and "full plate" in str(arm_it.get("name", "")).lower() and not arm_it.get("is_mithral")):
                        drop_deltas["ac"] -= min(d_mod, 1)
                elif dst == "str":
                    # Secondary Str loss (e.g. switch-hitter bow Str mod)
                    drop_deltas["dpr_mult"] = 0.96

            # 4a: Dual Belt (40k) + Cloak <= +3 -> Single Belt +4 (16k) + Cloak +5 (25k) [saves 8k gp!]
            if cloak_idx is not None and cloak_cur <= 3:
                ce_b = copy.deepcopy(entry)
                ce_b["items"][belt_idx] = {
                    "name": _belt_name_for_stat(keep_stat, 4),
                    "slot": "belt",
                    "cost_gp": 16000,
                    "ability_bonuses": {keep_stat: 4},
                    "notes": f"Single-stat Belt +4 ({keep_stat.upper()}) replacing 40k Dual Belt",
                }
                ce_b["items"][cloak_idx]["name"] = "Cloak of Resistance +5"
                ce_b["items"][cloak_idx]["cost_gp"] = 25000
                save_gain = 5 - cloak_cur
                d_tot = dict(drop_deltas)
                d_tot["fort"] += save_gain
                d_tot["ref"] += save_gain
                d_tot["will"] += save_gain
                _try_candidate(
                    "swap_dual_belt_to_single_and_cloak5",
                    "wbl_reallocation",
                    f"Swap 40k Dual Belt + Cloak +{cloak_cur} -> {_belt_name_for_stat(keep_stat, 4)} (16k) + Cloak +5 (25k)",
                    f"Eliminates the 24,000 gp dual-stat consolidation tax to max Cloak +5 (+{save_gain} all saves) while saving {40000 + cloak_cur * cloak_cur * 1000 - 41000:,} gp.",
                    ce_b,
                    d_tot,
                    priority_bonus=5.0,
                )

            # 4b: Dual Belt (40k) -> Single Belt +4 (16k) + Boots of Speed (12k) + Cloak +4/+5 (for martials missing Boots!)
            if wants_boots and not has_boots_speed:
                target_c = 5 if cloak_cur >= 4 else 4
                ce_bs = copy.deepcopy(entry)
                ce_bs["items"][belt_idx] = {
                    "name": _belt_name_for_stat(keep_stat, 4),
                    "slot": "belt",
                    "cost_gp": 16000,
                    "ability_bonuses": {keep_stat: 4},
                    "notes": f"Single-stat Belt +4 ({keep_stat.upper()}) funding Boots of Speed + Cloak +{target_c}",
                }
                if cloak_idx is not None and cloak_cur < target_c:
                    ce_bs["items"][cloak_idx]["name"] = f"Cloak of Resistance +{target_c}"
                    ce_bs["items"][cloak_idx]["cost_gp"] = target_c * target_c * 1000
                    save_gain = target_c - cloak_cur
                else:
                    save_gain = 0
                if feet_idx is not None:
                    ce_bs["items"][feet_idx] = {
                        "name": "Boots of Speed",
                        "slot": "feet",
                        "cost_gp": 12000,
                        "notes": "10 rounds/day free-action Haste (+1 full-BAB attack, +1 atk/AC/Ref, +30 ft speed)",
                    }
                else:
                    ce_bs["items"].append({
                        "name": "Boots of Speed",
                        "slot": "feet",
                        "cost_gp": 12000,
                        "notes": "10 rounds/day free-action Haste (+1 full-BAB attack, +1 atk/AC/Ref, +30 ft speed)",
                    })
                d_tot = dict(drop_deltas)
                d_tot["fort"] += save_gain
                d_tot["ref"] += save_gain
                d_tot["will"] += save_gain
                d_tot["dpr_mult"] = d_tot.get("dpr_mult", 1.0) * 1.18
                d_tot["actions"] = 0.4
                d_tot["add_boots_of_speed"] = True
                _try_candidate(
                    "swap_dual_belt_to_boots_of_speed",
                    "wbl_reallocation",
                    f"Swap 40k Dual Belt -> {_belt_name_for_stat(keep_stat, 4)} (16k) + Boots of Speed (12k)" + (f" + Cloak +{target_c}" if save_gain > 0 else ""),
                    "Converts dual-stat belt surplus into free-action Haste (Boots of Speed, +1 full-BAB swing & +1 atk/AC/Ref) and save scaling.",
                    ce_bs,
                    d_tot,
                    priority_bonus=4.8,
                )

        # 4c: Belt +6 quadratic WBL cliff -> Belt +4 + Cloak +5 (+ Boots of Speed)
        b_vals = list(b_abs.values())
        if len(b_abs) == 1 and b_vals and b_vals[0] >= 6 and level <= 13:
            stat = next(iter(b_abs.keys()))
            ce_b6 = copy.deepcopy(entry)
            ce_b6["items"][belt_idx] = {
                "name": _belt_name_for_stat(stat, 4),
                "slot": "belt",
                "cost_gp": 16000,
                "ability_bonuses": {stat: 4},
                "notes": "Downgraded from Level 12 +6 Belt WBL cliff to +4",
            }
            d6 = {"fort": 0, "ref": 0, "will": 0, "hp": 0.0, "ac": 0, "touch_ac": 0, "flat_ac": 0, "init": 0}
            if stat == "con":
                d6["hp"] = -float(level)
                d6["fort"] -= 1
            elif stat == "dex":
                d6["ref"] -= 1
                d6["init"] -= 1
                d6["ac"] -= 1
                d6["touch_ac"] -= 1
                d6["dpr_mult"] = 0.96
            else:
                d6["dpr_mult"] = 0.95
            if cloak_idx is not None and cloak_cur < 5:
                save_g = 5 - cloak_cur
                ce_b6["items"][cloak_idx]["name"] = "Cloak of Resistance +5"
                ce_b6["items"][cloak_idx]["cost_gp"] = 25000
                d6["fort"] += save_g
                d6["ref"] += save_g
                d6["will"] += save_g
            if wants_boots and not has_boots_speed and feet_idx is None:
                ce_b6["items"].append({
                    "name": "Boots of Speed",
                    "slot": "feet",
                    "cost_gp": 12000,
                    "notes": "10 rounds/day free-action Haste",
                })
                d6["dpr_mult"] = d6.get("dpr_mult", 1.0) * 1.18
                d6["actions"] = 0.4
                d6["add_boots_of_speed"] = True
            _try_candidate(
                "downgrade_belt6_wbl_cliff",
                "wbl_cliff_fix",
                f"Downgrade {b_it['name']} (+6, 36k) -> +4 (16k) to fund Cloak +5 / Boots of Speed",
                "Eliminates the Level 12 Belt +6 quadratic WBL cliff (+20,000 gp freed for high-ROI saves and Haste).",
                ce_b6,
                d6,
                priority_bonus=5.0,
            )

    # ---- Candidate 5: Ring +3 / Amulet +3 Quadratic WBL Cliff Downgrade ----
    if level <= 13 and ring_idx is not None:
        m = re.search(r"\+(\d+)", str(items[ring_idx]["name"]))
        rbon = int(m.group(1)) if m else 1
        if rbon >= 3:
            ce_r = copy.deepcopy(entry)
            ce_r["items"][ring_idx]["name"] = "Ring of Protection +2"
            ce_r["items"][ring_idx]["cost_gp"] = 8000
            dr = {"ac": -1, "touch_ac": -1, "flat_ac": -1, "fort": 0, "ref": 0, "will": 0}
            if cloak_idx is not None and cloak_cur < 5:
                next_c = min(5, cloak_cur + 1)
                ce_r["items"][cloak_idx]["name"] = f"Cloak of Resistance +{next_c}"
                ce_r["items"][cloak_idx]["cost_gp"] = next_c * next_c * 1000
                sg = next_c - cloak_cur
                dr["fort"] += sg
                dr["ref"] += sg
                dr["will"] += sg
                _try_candidate(
                    "downgrade_ring3_to_cloak",
                    "wbl_cliff_fix",
                    f"Downgrade Ring of Protection +{rbon} -> +2 to fund Cloak +{next_c}",
                    "Replaces low-ROI +2->+3 Ring step (+0.061/1k gp) with higher-ROI Cloak step (+0.085..+0.117/1k gp).",
                    ce_r,
                    dr,
                    priority_bonus=3.5,
                )

    # ---- Candidate 6: Lesser Quicken Rod (35k L12 Pacing Trap) Reallocation ----
    qrod_idx = _find_item_idx(
        items,
        lambda it: "quicken" in str(it.get("name", "")).lower() and "rod" in str(it.get("name", "")).lower() and int(it.get("cost_gp", 0)) >= 30000,
    )
    if qrod_idx is not None and level <= 13:
        ce_q = copy.deepcopy(entry)
        ce_q["items"].pop(qrod_idx)
        dq: Dict[str, Any] = {"fort": 0, "ref": 0, "will": 0, "hp": 0.0, "ac": 0, "touch_ac": 0, "flat_ac": 0, "control_delta": 0.0, "actions": -0.25, "remove_quicken_rod": True}
        # Reinvest 35,000 gp: Cloak +5 (+9k), Belt Con +4 (+12k over +2), Dusty Rose Prism (+5k), Lesser Persistent Rod (+9k)
        c2 = _find_item_idx(ce_q["items"], lambda it: "cloak of resistance" in str(it.get("name", "")).lower())
        if c2 is not None and cloak_cur < 5:
            sg = 5 - cloak_cur
            ce_q["items"][c2]["name"] = "Cloak of Resistance +5"
            ce_q["items"][c2]["cost_gp"] = 25000
            dq["fort"] += sg
            dq["ref"] += sg
            dq["will"] += sg
        b2 = _find_item_idx(ce_q["items"], lambda it: it.get("slot") == "belt" and "con" in (it.get("ability_bonuses") or {}))
        if b2 is not None and int((ce_q["items"][b2].get("ability_bonuses") or {}).get("con", 0)) == 2:
            ce_q["items"][b2]["name"] = "Belt of Mighty Constitution +4"
            ce_q["items"][b2]["cost_gp"] = 16000
            ce_q["items"][b2]["ability_bonuses"] = {"con": 4}
            dq["hp"] += float(level)
            dq["fort"] += 1
        if not has_dusty_rose:
            ce_q["items"].append({
                "name": "Dusty Rose Prism Ioun Stone",
                "slot": "slotless",
                "cost_gp": 5000,
                "notes": "+1 insight AC/Touch/FF/CMD",
            })
            dq["ac"] += 1
            dq["touch_ac"] += 1
            dq["flat_ac"] += 1
        if not any("persistent" in str(it.get("name", "")).lower() for it in ce_q["items"]):
            ce_q["items"].append({
                "name": "Metamagic Rod, Persistent, Lesser",
                "slot": "slotless",
                "cost_gp": 9000,
                "notes": "3/day double-save enforcement on <= 3rd-level control spells",
            })
            dq["control_delta"] += 0.05
        _try_candidate(
            "swap_quicken_rod_to_balanced_defense_control",
            "wbl_reallocation",
            "Replace Lesser Quicken Rod (35k) -> Cloak +5 + Belt Con +4 + Dusty Rose Prism + Lesser Persistent Rod",
            "Converts a 35,000 gp 3/day pacing trap into all-day +1 saves, +12 HP, +1 Fort, +1 insight AC/Touch, and 3/day Persistent control.",
            ce_q,
            dq,
            priority_bonus=4.2,
        )

    # ---- Candidate 7: Direct Cloak of Resistance Upgrade (+1 step) ----
    if cloak_idx is not None and cloak_cur < 5:
        next_c = cloak_cur + 1
        step_gp = (next_c * next_c - cloak_cur * cloak_cur) * 1000
        if step_gp <= spare_gp:
            ce_cu = copy.deepcopy(entry)
            ce_cu["items"][cloak_idx]["name"] = f"Cloak of Resistance +{next_c}"
            ce_cu["items"][cloak_idx]["cost_gp"] = next_c * next_c * 1000
            _try_candidate(
                f"upgrade_cloak_direct_{next_c}",
                "save_upgrade",
                f"Upgrade Cloak of Resistance +{cloak_cur} -> +{next_c} (+{step_gp:,} gp)",
                f"Uses available WBL headroom to raise Fort, Ref, and Will by +1 all day.",
                ce_cu,
                {"fort": 1, "ref": 1, "will": 1},
                priority_bonus=3.5,
            )
        elif aona_idx is not None and not has_barkskin:
            # Fund Cloak upgrade by stepping AoNA +2 -> +1 (saves 6k; Cloak +1 all saves beats +1 non-touch nat AC!)
            m_a = re.search(r"\+(\d+)", str(items[aona_idx]["name"]))
            abon = int(m_a.group(1)) if m_a else 1
            if abon == 2 and (step_gp - 6000) <= spare_gp:
                ce_ca = copy.deepcopy(entry)
                ce_ca["items"][aona_idx]["name"] = "Amulet of Natural Armor +1"
                ce_ca["items"][aona_idx]["cost_gp"] = 2000
                ce_ca["items"][cloak_idx]["name"] = f"Cloak of Resistance +{next_c}"
                ce_ca["items"][cloak_idx]["cost_gp"] = next_c * next_c * 1000
                _try_candidate(
                    f"swap_aona2_to_cloak_{next_c}",
                    "save_upgrade",
                    f"Step AoNA +2 -> +1 (-6k) to upgrade Cloak +{cloak_cur} -> +{next_c}",
                    "Trades +1 non-Touch natural armor for +1 to all three saving throws (higher marginal ROI per gp).",
                    ce_ca,
                    {"ac": -1, "flat_ac": -1, "fort": 1, "ref": 1, "will": 1},
                    priority_bonus=2.2,
                )

    # ---- Candidate 8: Direct Boots of Speed Addition / Feet Swap ----
    if wants_boots and not has_boots_speed:
        if feet_idx is None and 12000 <= spare_gp:
            ce_bt = copy.deepcopy(entry)
            ce_bt["items"].append({
                "name": "Boots of Speed",
                "slot": "feet",
                "cost_gp": 12000,
                "notes": "10 rounds/day free-action Haste (+1 full-BAB attack, +1 atk/AC/Ref, +30 ft speed)",
            })
            _try_candidate(
                "add_boots_of_speed_direct",
                "action_economy_upgrade",
                "Add Boots of Speed (12,000 gp)",
                "Unlocks 10 rounds/day of free-action Haste (+1 full-BAB attack, +1 atk/AC/Ref, +30 ft speed).",
                ce_bt,
                {"dpr_mult": 1.18, "actions": 0.4, "add_boots_of_speed": True},
                priority_bonus=4.2,
            )
        elif feet_idx is not None and "striding and springing" in str(items[feet_idx].get("name", "")).lower():
            diff_gp = 12000 - int(items[feet_idx].get("cost_gp", 5500))
            if diff_gp <= spare_gp:
                ce_bs2 = copy.deepcopy(entry)
                ce_bs2["items"][feet_idx] = {
                    "name": "Boots of Speed",
                    "slot": "feet",
                    "cost_gp": 12000,
                    "notes": "10 rounds/day free-action Haste (replaces Boots of Striding and Springing)",
                }
                _try_candidate(
                    "upgrade_striding_to_boots_of_speed",
                    "action_economy_upgrade",
                    f"Upgrade Boots of Striding and Springing -> Boots of Speed (+{diff_gp:,} gp)",
                    "Upgrades passive +10 ft boots to 10 rds/day free-action Haste (+1 full-BAB attack, +1 atk/AC/Ref, +30 ft speed).",
                    ce_bs2,
                    {"dpr_mult": 1.18, "actions": 0.4, "add_boots_of_speed": True},
                    priority_bonus=4.2,
                )

    # ---- Candidate 9: Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp, +1 competence all saves!) ----
    if not has_cracked_pg:
        if 4000 <= spare_gp:
            ce_pg = copy.deepcopy(entry)
            ce_pg["items"].append({
                "name": "Cracked Pale Green Prism Ioun Stone (Saves)",
                "slot": "slotless",
                "cost_gp": 4000,
                "notes": "+1 competence bonus to all saving throws (stacks with Cloak of Resistance)",
            })
            _try_candidate(
                "add_cracked_pale_green_saves",
                "save_upgrade",
                "Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp)",
                "Grants +1 competence bonus to Fort, Ref, and Will for 4,000 gp (stacks with Cloak of Resistance; cheaper than Cloak +3->+4 or +4->+5).",
                ce_pg,
                {"fort": 1, "ref": 1, "will": 1},
                priority_bonus=3.2,
            )
        else:
            # Check if trimming a low-priority 3,000 gp rod or stepping AoNA +2->+1 funds Cracked Pale Green Prism
            trim_idx = _find_item_idx(
                items,
                lambda it: any(k in str(it.get("name", "")).lower() for k in ("bouncing, lesser", "reach, lesser")) and int(it.get("cost_gp", 0)) >= 3000,
            )
            if trim_idx is not None and (4000 - int(items[trim_idx].get("cost_gp", 0))) <= spare_gp:
                trimmed_nm = items[trim_idx]["name"]
                ce_pg2 = copy.deepcopy(entry)
                ce_pg2["items"].pop(trim_idx)
                ce_pg2["items"].append({
                    "name": "Cracked Pale Green Prism Ioun Stone (Saves)",
                    "slot": "slotless",
                    "cost_gp": 4000,
                    "notes": "+1 competence bonus to all saving throws (stacks with Cloak of Resistance)",
                })
                _try_candidate(
                    "swap_minor_rod_to_cracked_pale_green",
                    "save_upgrade",
                    f"Swap {trimmed_nm} -> Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp)",
                    "Trades a situational 3/day rod for permanent +1 competence bonus to Fort, Ref, and Will.",
                    ce_pg2,
                    {"fort": 1, "ref": 1, "will": 1},
                    priority_bonus=3.0,
                )
            elif aona_idx is not None and not has_barkskin:
                m_a = re.search(r"\+(\d+)", str(items[aona_idx]["name"]))
                if m_a and int(m_a.group(1)) == 2 and (4000 - 6000) <= spare_gp:
                    ce_pg3 = copy.deepcopy(entry)
                    ce_pg3["items"][aona_idx]["name"] = "Amulet of Natural Armor +1"
                    ce_pg3["items"][aona_idx]["cost_gp"] = 2000
                    ce_pg3["items"].append({
                        "name": "Cracked Pale Green Prism Ioun Stone (Saves)",
                        "slot": "slotless",
                        "cost_gp": 4000,
                        "notes": "+1 competence bonus to all saving throws (stacks with Cloak)",
                    })
                    _try_candidate(
                        "swap_aona2_to_cracked_pale_green",
                        "save_upgrade",
                        "Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k)",
                        "Saves 2,000 gp net while trading +1 non-Touch natural armor for +1 competence to all three saving throws.",
                        ce_pg3,
                        {"ac": -1, "flat_ac": -1, "fort": 1, "ref": 1, "will": 1},
                        priority_bonus=2.8,
                    )

    # ---- Candidate 10: Dusty Rose Prism Ioun Stone (+1 insight AC/Touch/FF/CMD, 5,000 gp) ----
    if not has_dusty_rose and 5000 <= spare_gp:
        ce_drp = copy.deepcopy(entry)
        ce_drp["items"].append({
            "name": "Dusty Rose Prism Ioun Stone",
            "slot": "slotless",
            "cost_gp": 5000,
            "notes": "+1 insight bonus to AC, Touch AC, Flat-Footed AC, and CMD",
        })
        _try_candidate(
            "add_dusty_rose_prism",
            "defense_upgrade",
            "Add Dusty Rose Prism Ioun Stone (5,000 gp)",
            "Grants +1 insight AC, Touch AC, Flat-Footed AC, and CMD (works while melded/unarmored, beats Ring +2->+3 by 2x).",
            ce_drp,
            {"ac": 1, "touch_ac": 1, "flat_ac": 1},
            priority_bonus=2.5,
        )

    # ---- Candidate 11: Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) ----
    if not has_cracked_dr and 500 <= spare_gp:
        ce_cdr = copy.deepcopy(entry)
        ce_cdr["items"].append({
            "name": "Cracked Dusty Rose Prism Ioun Stone",
            "slot": "slotless",
            "cost_gp": 500,
            "notes": "+1 competence bonus to Initiative",
        })
        _try_candidate(
            "add_cracked_dusty_rose_init",
            "initiative_upgrade",
            "Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp)",
            "Ultra-cheap slotless +1 competence bonus to Initiative (+0.02+ win-first probability for 500 gp).",
            ce_cdr,
            {"init": 1},
            priority_bonus=1.8,
        )

    # ---- Candidate 12: Weapon Enhancement Upgrade (+1/+2 -> +3 DR bypass, or +3 -> +4) ----
    wep_idx = _find_item_idx(
        items,
        lambda it: it.get("slot") == "weapon" and int(it.get("base_enhancement") or 0) in (1, 2, 3) and int(it.get("special_equiv") or 0) == 0,
    )
    if wep_idx is not None and base_profile.expected_dpr_vs_ac >= 25.0:
        wit = items[wep_idx]
        cur_e = int(wit.get("base_enhancement") or 1)
        nxt_e = cur_e + 1
        step_w = (nxt_e * nxt_e - cur_e * cur_e) * 2000
        if step_w <= spare_gp and nxt_e <= 4:
            ce_w = copy.deepcopy(entry)
            ce_w["items"][wep_idx]["name"] = re.sub(rf"\+{cur_e}", f"+{nxt_e}", str(wit["name"]), count=1)
            ce_w["items"][wep_idx]["base_enhancement"] = nxt_e
            ce_w["items"][wep_idx]["cost_gp"] = int(wit.get("cost_gp", 0)) + step_w
            _try_candidate(
                f"upgrade_weapon_to_plus{nxt_e}",
                "offense_upgrade",
                f"Upgrade {wit['name']} -> +{nxt_e} (+{step_w:,} gp)",
                f"Adds +1 attack and +1 damage on every iterative" + (" plus Cold Iron/Silver DR bypass." if nxt_e == 3 else " plus Adamantine DR bypass."),
                ce_w,
                {"dpr_mult": 1.075, "bypasses_dr": True if nxt_e >= 3 else base_profile.bypasses_dr},
                priority_bonus=2.6,
            )

    # ---- Candidate 13: One-Shot Potion Gold-Bleed Remediation ----
    if "ONE_SHOT_POTION_GOLD_BLEED" in trap_codes:
        ce_gb = copy.deepcopy(entry)
        removed_gp = 0
        kept_items = []
        for it in ce_gb["items"]:
            nl = str(it.get("name", "")).lower()
            notes_l = str(it.get("notes", "")).lower()
            if any(tok in nl for tok in ("potion of ", "elixir of ")) and "boro bead" not in nl and "reusable" not in notes_l and "alchemical allocation" not in notes_l:
                removed_gp += int(it.get("cost_gp", 0))
            else:
                kept_items.append(it)
        if removed_gp > 0:
            ce_gb["items"] = kept_items
            d_gb: Dict[str, Any] = {"fix_gold_bleed": True, "consumable_share_pct": 0.0, "fort": 0, "ref": 0, "will": 0}
            c2 = _find_item_idx(ce_gb["items"], lambda it: "cloak of resistance" in str(it.get("name", "")).lower())
            if c2 is not None and cloak_cur < 5 and (25000 - cloak_cur * cloak_cur * 1000) <= (spare_gp + removed_gp):
                sg = 5 - cloak_cur
                ce_gb["items"][c2]["name"] = "Cloak of Resistance +5"
                ce_gb["items"][c2]["cost_gp"] = 25000
                d_gb["fort"] += sg
                d_gb["ref"] += sg
                d_gb["will"] += sg
            _try_candidate(
                "eliminate_one_shot_potion_bleed",
                "endurance_and_economy_fix",
                f"Replace {removed_gp:,} gp One-Shot Combat Potions with Permanent Gear",
                "Eliminates GOLD_BLEED_BURNER encounter-loot drain and redirects WBL into all-day permanent saves/defenses.",
                ce_gb,
                d_gb,
                priority_bonus=6.5,
            )

    # ---- Candidate 14: High-SA Rogue Piranha Strike -> Toughness / Improved Critical Feat Swap ----
    if "PIRANHA_STRIKE_HIGH_SA_ROGUE" in trap_codes:
        ps_idx = next((i for i, f in enumerate(entry.get("feats_by_level") or []) if str(f.get("feat", "")).lower() == "piranha strike"), None)
        if ps_idx is not None and "Toughness" not in feats:
            ce_f = copy.deepcopy(entry)
            ce_f["feats_by_level"][ps_idx] = {
                "level": int(ce_f["feats_by_level"][ps_idx]["level"]),
                "feat": "Toughness",
                "purpose": "+12 HP replacing situational Piranha Strike on 6d6 SA flanking Rogue",
            }
            _try_candidate(
                "swap_piranha_strike_to_toughness",
                "feat_upgrade",
                "Swap Piranha Strike -> Toughness (+12 HP, 0 gp)",
                "Removes the high-SA Rogue Piranha Strike accuracy trap for +12 all-day HP (survives additional CR-12 hits).",
                ce_f,
                {"hp": float(level)},
                priority_bonus=3.0,
            )

    # ---- Candidate 15: Casting Stat Headband +4 -> +6 on Full Casters (e.g. custom_01 Gnome Illusionist!) ----
    full_caster_lvls = sum(int(class_levels.get(cid, 0)) for cid in FULL_CASTERS)
    hb_idx = _find_item_idx(items, lambda it: it.get("slot") == "headband")
    if full_caster_lvls >= 9 and hb_idx is not None and base_profile.control_lockdown_rate >= 0.30:
        hb_abs = items[hb_idx].get("ability_bonuses") or {}
        if len(hb_abs) == 1:
            cstat, cval = next(iter(hb_abs.items()))
            if cval == 4:
                # Try funding +20,000 gp upgrade by trimming low-priority Pearl (3rd, 9k) + 2x Pearl (2nd, 8k) + Bouncing Rod (3k)
                ce_hb = copy.deepcopy(entry)
                trimmable = [
                    i for i, it in enumerate(ce_hb["items"])
                    if any(k in str(it.get("name", "")).lower() for k in ("pearl of power (3rd)", "pearl of power (2nd)", "bouncing, lesser", "reach, lesser"))
                ]
                freed = 0
                to_drop: Set[int] = set()
                for ti in trimmable:
                    if spare_gp + freed >= 20000:
                        break
                    to_drop.add(ti)
                    freed += int(ce_hb["items"][ti].get("cost_gp", 0))
                if spare_gp + freed >= 20000:
                    ce_hb["items"] = [it for i, it in enumerate(ce_hb["items"]) if i not in to_drop]
                    hb2 = _find_item_idx(ce_hb["items"], lambda it: it.get("slot") == "headband")
                    if hb2 is not None:
                        ce_hb["items"][hb2]["name"] = _headband_name_for_stat(cstat, 6)
                        ce_hb["items"][hb2]["cost_gp"] = 36000
                        ce_hb["items"][hb2]["ability_bonuses"] = {cstat: 6}
                        d_hb = {"control_delta": 0.05}
                        if cstat == "wis":
                            d_hb["will"] = 1
                        dropped_names = [items[i]["name"] for i in sorted(to_drop)]
                        _try_candidate(
                            "upgrade_caster_headband_to_plus6",
                            "casting_dc_upgrade",
                            f"Consolidate {', '.join(dropped_names)} -> {_headband_name_for_stat(cstat, 6)}",
                            f"Raises primary casting stat by +2 (+1 Save DC on all spells, +5% lockdown rate, +1 bonus high-level slots).",
                            ce_hb,
                            d_hb,
                            priority_bonus=3.0,
                        )

    # ---- Candidate 15b: Bracers of Armor >= +5 Quadratic Step-Down (Unarmored Martials/Monks) ----
    bracers_idx = _find_item_idx(items, lambda it: "bracers of armor" in str(it.get("name", "")).lower())
    if bracers_idx is not None:
        m_br = re.search(r"\+(\d+)", str(items[bracers_idx]["name"]))
        br_bon = int(m_br.group(1)) if m_br else 0
        if br_bon >= 5:
            # Step Bracers +5 (25k) -> +3 (9k, saves 16k) to fund Boots of Speed (12k) + Cracked Pale Green Prism (4k)
            if wants_boots and not has_boots_speed and feet_idx is None:
                ce_br = copy.deepcopy(entry)
                ce_br["items"][bracers_idx]["name"] = "Bracers of Armor +3"
                ce_br["items"][bracers_idx]["cost_gp"] = 9000
                ce_br["items"].append({
                    "name": "Boots of Speed",
                    "slot": "feet",
                    "cost_gp": 12000,
                    "notes": "10 rounds/day free-action Haste (+1 full-BAB swing, +1 atk/AC/Ref, +30 ft speed)",
                })
                d_br: Dict[str, Any] = {
                    "ac": -(br_bon - 3),
                    "flat_ac": -(br_bon - 3),
                    "fort": 0,
                    "ref": 0,
                    "will": 0,
                    "dpr_mult": 1.18,
                    "actions": 0.4,
                    "add_boots_of_speed": True,
                }
                if not has_cracked_pg:
                    ce_br["items"].append({
                        "name": "Cracked Pale Green Prism Ioun Stone (Saves)",
                        "slot": "slotless",
                        "cost_gp": 4000,
                        "notes": "+1 competence bonus to all saving throws",
                    })
                    d_br["fort"] += 1
                    d_br["ref"] += 1
                    d_br["will"] += 1
                _try_candidate(
                    "step_bracers5_to_boots_of_speed",
                    "wbl_reallocation",
                    f"Step Bracers of Armor +{br_bon} -> +3 -> Boots of Speed (12k) + Cracked Pale Green Prism (4k)",
                    "Trades quadratic +4/+5 non-Touch Bracers AC for 10 rds/day free-action Haste and +1 competence all saves.",
                    ce_br,
                    d_br,
                    priority_bonus=4.2,
                )
            # Step Bracers +5 (25k) -> +4 (16k, saves 9k) to upgrade Cloak +1 step
            if cloak_idx is not None and cloak_cur < 5:
                nxt_c = cloak_cur + 1
                ce_br2 = copy.deepcopy(entry)
                ce_br2["items"][bracers_idx]["name"] = f"Bracers of Armor +{br_bon - 1}"
                ce_br2["items"][bracers_idx]["cost_gp"] = (br_bon - 1) * (br_bon - 1) * 1000
                ce_br2["items"][cloak_idx]["name"] = f"Cloak of Resistance +{nxt_c}"
                ce_br2["items"][cloak_idx]["cost_gp"] = nxt_c * nxt_c * 1000
                _try_candidate(
                    "step_bracers5_to_cloak",
                    "wbl_reallocation",
                    f"Step Bracers of Armor +{br_bon} -> +{br_bon - 1} to upgrade Cloak +{cloak_cur} -> +{nxt_c}",
                    "Reallocates quadratic 9,000 gp Bracers +5 step into +1 to all three saving throws with GP left over.",
                    ce_br2,
                    {"ac": -1, "flat_ac": -1, "fort": 1, "ref": 1, "will": 1},
                    priority_bonus=2.5,
                )

    # Deduplicate by upgrade_id and sort by rank score descending
    candidates.sort(key=lambda c: (-c["_rank_score"], -c["normal_day_pi_delta"], c["gp_delta"]))
    out: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    for c in candidates:
        if c["upgrade_id"] in seen_ids:
            continue
        seen_ids.add(c["upgrade_id"])
        rec = {k: v for k, v in c.items() if not k.startswith("_")}
        rec["rank"] = len(out) + 1
        out.append(rec)
        if len(out) >= max_upgrades:
            break
    return out


# ============================================================================
# 7. Unified Public API (`audit_build`) & Markdown Renderers
# ============================================================================

def audit_build(
    source: Union[str, pathlib.Path, Dict[str, Any]],
    *,
    fmt: str = "auto",
    check_lean: bool = False,
    compare_eitr: bool = True,
    max_upgrades: int = 5,
    catalog: Optional[PF1Catalog] = None,
) -> Dict[str, Any]:
    """Run the complete multi-layer PF1e Build Audit & Legality-Verified Upgrade Advisor."""
    cat = _get_catalog(catalog)
    imported = import_build_sheet(source, fmt=fmt, catalog=cat)
    entry = imported["entry"]
    pin_feats = bool(imported["pin_feat_levels"])

    # Layer A: Formal RAW Legality
    legality = audit_formal_legality(
        entry, catalog=cat, check_lean=check_lean, pin_feat_levels=pin_feats
    )
    # Attach live verification snapshot so profile_from_inventory_entry reads exact BAB/saves/WBL
    entry["verification"] = {
        "ruleset": legality["ruleset"],
        "z3_status": legality["z3_status"],
        "lean_kernel_verified": legality["lean_kernel_verified"],
        "amf_no_gear_legal": legality["amf_no_gear_legal"],
        "computed_bab": legality["computed_bab"],
        "computed_saves": legality["computed_saves"],
        "total_cost_gp": legality["total_cost_gp"],
        "wbl_cap_gp": legality["wbl_cap_gp"],
        "max_single_item_gp": legality["max_single_item_gp"],
        "single_item_half_wbl_ok": legality["single_item_half_wbl_ok"],
        "point_buy_verified": legality["point_buy"],
        "unsat_axioms": legality["unsat_axioms"],
        "original_book_verified": False,
    }

    # Ensure imported Foundry/Pathbuilder sheets have a complete combat_summary
    _ensure_combat_summary(entry, legality, cat)

    # Value Evaluation & Layer C: Standard 30 Benchmarking
    base_profile = profile_from_inventory_entry(entry)
    base_report = evaluate_build_value(base_profile)
    benchmark = benchmark_against_standard_30(entry, base_report)

    # Layer B: BonusLedger Overlap & Errata Trap Scanner
    trap_scan = scan_bonus_ledger_and_traps(entry, value_report=base_report)

    # Layer D: Paizo 1PP vs EitR 2021 Delta Comparison
    eitr_comparison: Optional[Dict[str, Any]] = None
    if compare_eitr:
        eitr_comparison = compare_1pp_vs_eitr(entry, catalog=cat, pin_feat_levels=pin_feats)

    # Layer E: Legality-Verified Upgrade Advisor
    upgrades = advise_verified_upgrades(
        entry,
        base_profile,
        base_report,
        legality,
        trap_scan,
        catalog=cat,
        max_upgrades=max_upgrades,
        pin_feat_levels=pin_feats,
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "original_book_verified": False,
        "audited_at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "build_id": str(entry.get("build_id") or _slug(entry.get("name", "build"))),
        "name": str(entry.get("name") or "Unnamed Build"),
        "source_format": imported["source_format"],
        "source_path": imported["source_path"],
        "import_diagnostics": imported["diagnostics"],
        "chassis": {
            "race": entry.get("race"),
            "alignment": entry.get("alignment"),
            "level": int(entry.get("level", 12)),
            "class_levels": entry.get("class_levels"),
            "archetypes": entry.get("archetypes") or [],
            "tactical_role": benchmark["tactical_role"],
            "ruleset": legality["ruleset"],
        },
        "legality": legality,
        "bonus_ledger_and_traps": trap_scan,
        "standard_30_benchmark": benchmark,
        "eitr_comparison": eitr_comparison,
        "verified_upgrades": upgrades,
    }


def _fmt_classes(class_levels: Dict[str, int]) -> str:
    parts = []
    for cid, lvl in (class_levels or {}).items():
        nm = str(cid).replace("class:", "").replace("_", " ").title()
        parts.append(f"{nm} {lvl}")
    return " / ".join(parts)


def render_audit_markdown(report: Dict[str, Any]) -> str:
    """Render a clean, player-facing Markdown audit report for a single build."""
    ch = report["chassis"]
    leg = report["legality"]
    bm = report["standard_30_benchmark"]
    tr = report["bonus_ledger_and_traps"]
    eitr = report.get("eitr_comparison")
    upgs = report.get("verified_upgrades") or []

    lines = [
        f"# PF1e Build Audit: {report['name']}",
        "",
        f"- **Build ID:** `{report['build_id']}` | **Source Format:** `{report['source_format']}` | `original_book_verified: false`",
        f"- **Chassis:** {ch['race']} {_fmt_classes(ch['class_levels'])} ({ch['alignment']}, Level {ch['level']}, Role `{ch['tactical_role']}`)",
        f"- **Formal Legality:** Z3 `{leg['z3_status']}` ({leg['tracked_assertions_count']} tracked constraints) | "
        f"Lean 4 `{leg['lean_kernel_verified']}` (checked={leg['lean_checked']}) | "
        f"AMF No-Gear `{leg['amf_no_gear_legal']}` | Point Buy `{leg['point_buy']}` (`{leg['point_buy_band']}`)",
        f"- **Wealth:** `{leg['total_cost_gp']:,} gp` / `{leg['wbl_cap_gp']:,} gp` WBL ({leg['wbl_utilization_pct']}%) | "
        f"Max Single Item `{leg['max_single_item_gp']:,} gp` (`{leg['max_single_item_name']}`, <= 50% WBL: `{leg['single_item_half_wbl_ok']}`)",
        f"- **Standard 30 Benchmark:** Normal PI `{bm['normal_day_power_index']:.2f}` "
        f"(percentile `P{bm['overall_percentile']:.1f}` overall, rank `#{bm['rank_vs_standard_30']}/{bm['standard_30_count']}`; "
        f"`P{bm['role_percentile']:.1f}` in `{bm['tactical_role']}`, n={bm['role_cohort_size']}) | "
        f"Band `{bm['balance_band']}` | Endurance `{bm['endurance_archetype']}`",
        f"- **3-Regime Curve (Short / Normal / Crawl):** "
        f"`{bm['short_day_power_index']:.2f}` / `{bm['normal_day_power_index']:.2f}` / `{bm['grueling_crawl_power_index']:.2f}` "
        f"(volatility `{bm['regime_volatility']:+.2f}`)",
        "",
    ]

    if report.get("import_diagnostics"):
        lines.append("## Import Diagnostics")
        lines.append("")
        for d in report["import_diagnostics"]:
            lines.append(f"- {d}")
        lines.append("")

    if not leg["z3_legal"]:
        lines.append("## Z3 Unsat Core (RAW Legality Violations)")
        lines.append("")
        for u in leg["unsat_details"]:
            lines.append(f"- **`{u['axiom_id']}`** ({u.get('source_book', '')} {u.get('page_ref', '')}): {u['detail']}")
        lines.append("")

    lines.extend([
        "## 6-Axis Standard 30 Percentile Profile",
        "",
        "| Axis | Score | Band | Std-30 Mean | Delta | Percentile |",
        "|---|---:|---|---:|---:|---:|",
    ])
    for ax in VALUE_AXES:
        ab = bm["axis_benchmarks"][ax]
        lines.append(
            f"| `{ax}` | `{ab['score']:.2f}` | `{ab['band']}` | `{ab['std30_mean']:.2f}` | "
            f"`{ab['delta_vs_std30_mean']:+.2f}` | `{ab['percentile']:.1f}%` |"
        )
    lines.append("")

    lines.append(f"## BonusLedger Overlaps & Errata Traps ({tr['finding_count']} findings, `{tr['estimated_recoverable_gp']:,} gp` recoverable)")
    lines.append("")
    if tr["findings"]:
        for f in tr["findings"]:
            w_str = f" | Wasted: `{f['wasted_gp']:,} gp`" if f["wasted_gp"] > 0 else ""
            lines.append(f"- **[{f['severity']}] `{f['code']}` — {f['title']}**{w_str}")
            lines.append(f"  - {f['detail']}")
            if f.get("recommendation"):
                lines.append(f"  - *Fix:* {f['recommendation']}")
    else:
        lines.append("- None detected.")
    lines.append("")

    if eitr is not None:
        lines.extend([
            "## Paizo 1PP vs Elephant in the Room (2021)",
            "",
            f"- **As-Is Z3 under EitR:** `{eitr['raw_eitr_z3_status']}` (unsat: `{eitr['raw_eitr_unsat_axioms']}`)",
            f"- **Migrated Z3 under EitR:** `{eitr['migrated_eitr_z3_status']}` | "
            f"**Guaranteed Freed Feat Slots:** `{eitr['freed_feat_slots']}` | **Optional Freed Slots:** `{eitr['optional_freed_slots']}`",
        ])
        for rf in eitr["removed_tax_feats"]:
            opt = " (optional)" if rf.get("optional") else ""
            lines.append(f"- Removed tax `{rf['feat']}` (L{rf['level']}){opt} -> {rf['replacement']}")
        for cf in eitr["converted_feats"]:
            lines.append(f"- Converted `{cf['from_feat']}` (L{cf['level']}) -> `{cf['to_feat']}`")
        for note in eitr["pbs_ordering_notes"]:
            lines.append(f"- Archery ordering: {note}")
        if eitr["verified_fill_suggestions"]:
            fills = ", ".join(f"`{s['feat']}`" for s in eitr["verified_fill_suggestions"])
            lines.append(f"- Z3-verified fill candidates for freed slots: {fills}")
        lines.append("")

    lines.append(f"## Legality-Verified Upgrade Prescriptions ({len(upgs)} Z3-proven)")
    lines.append("")
    if upgs:
        lines.extend([
            "| # | Upgrade | GP Delta | Normal PI Delta | New PI | Z3 / AMF |",
            "|---:|---|---:|---:|---:|---|",
        ])
        for u in upgs:
            lines.append(
                f"| {u['rank']} | **{u['title']}** | `{u['gp_delta']:+,} gp` | "
                f"`{u['normal_day_pi_delta']:+.2f}` | `{u['new_normal_day_pi']:.2f}` | "
                f"`{u['z3_status']}` / `{u['amf_no_gear_legal']}` |"
            )
        lines.append("")
        for u in upgs:
            lines.append(f"- **#{u['rank']} `{u['upgrade_id']}`:** {u['summary']} (Short `{u['short_day_pi_delta']:+.2f}`, Crawl `{u['grueling_crawl_pi_delta']:+.2f}`)")
    else:
        lines.append("- No additional Z3-verified positive or GP-saving upgrades found within WBL.")
    lines.append("")
    return "\n".join(lines)


def audit_standard_30_plus_custom(
    *,
    check_lean: bool = False,
    compare_eitr: bool = True,
    catalog: Optional[PF1Catalog] = None,
) -> List[Dict[str, Any]]:
    """Audit all 30 Standard Table builds plus `custom_01_gnome_illusionist_tactician.json` (31 sheets)."""
    cat = _get_catalog(catalog)
    paths = sorted(STANDARD_30_DIR.glob("*.json"))
    if CUSTOM_GNOME_PATH.exists():
        paths.append(CUSTOM_GNOME_PATH)
    reports: List[Dict[str, Any]] = []
    for p in paths:
        reports.append(
            audit_build(
                p,
                fmt="repo",
                check_lean=check_lean,
                compare_eitr=compare_eitr,
                max_upgrades=5,
                catalog=cat,
            )
        )
    return reports


def render_standard_30_audit_report(reports: List[Dict[str, Any]]) -> str:
    """Render `out/pf1_standard_30_audit_report.md` across all 31 audited sheets."""
    total = len(reports)
    z3_pass = sum(1 for r in reports if r["legality"]["z3_legal"])
    amf_pass = sum(1 for r in reports if r["legality"]["amf_no_gear_legal"])
    wbl_pass = sum(1 for r in reports if r["legality"]["wbl_ok"] and r["legality"]["single_item_half_wbl_ok"])

    all_findings = [
        (r["build_id"], r["name"], f)
        for r in reports
        for f in r["bonus_ledger_and_traps"]["findings"]
    ]
    code_counts: Dict[str, List[str]] = {}
    for bid, _, f in all_findings:
        code_counts.setdefault(f["code"], []).append(bid)

    total_recoverable = sum(r["bonus_ledger_and_traps"]["estimated_recoverable_gp"] for r in reports)
    eitr_affected = sum(
        1 for r in reports
        if r.get("eitr_comparison") and r["eitr_comparison"]["raw_eitr_z3_status"] != "PROVEN_LEGAL"
    )
    eitr_migrated_pass = sum(
        1 for r in reports
        if r.get("eitr_comparison") and r["eitr_comparison"]["migrated_eitr_z3_status"] == "PROVEN_LEGAL"
    )
    total_freed_slots = sum(
        int(r["eitr_comparison"]["freed_feat_slots"])
        for r in reports
        if r.get("eitr_comparison")
    )
    total_opt_slots = sum(
        int(r["eitr_comparison"]["optional_freed_slots"])
        for r in reports
        if r.get("eitr_comparison")
    )
    total_verified_upgrades = sum(len(r["verified_upgrades"]) for r in reports)
    builds_with_upgrades = sum(1 for r in reports if r["verified_upgrades"])

    top_upgrades = sorted(
        [
            (r["build_id"], r["name"], r["verified_upgrades"][0])
            for r in reports
            if r["verified_upgrades"]
        ],
        key=lambda t: (-t[2]["normal_day_pi_delta"], t[2]["gp_delta"]),
    )

    lines: List[str] = [
        "# PF1e Standard 30 + Gnome Illusionist Build Audit Report",
        "",
        "This report audits all 30 Standard Table builds (`builds/standard_30/entries/*.json`) plus the custom "
        "Gnome Illusionist Tactician (`builds/custom/custom_01_gnome_illusionist_tactician.json`) using "
        "`pf1_sys/build_auditor.py` and `scripts/audit_build_cli.py --audit-standard-30`.",
        "",
        "- **Provenance:** `original_book_verified: false` (verified against local Rules-IR v3.4.0 catalog, Z3 67 axioms, and `BonusLedger`).",
        f"- **Sheets Audited:** `{total}` (`30` Standard Table builds + `1` Gnome Illusionist Tactician)",
        f"- **Formal RAW Legality:** Z3 `PROVEN_LEGAL` `{z3_pass}/{total}` | AMF No-Gear Legal `{amf_pass}/{total}` | WBL & Half-WBL Cap `{wbl_pass}/{total}`",
        f"- **BonusLedger Overlaps & Traps:** `{len(all_findings)}` total diagnostic findings across `{sum(1 for r in reports if r['bonus_ledger_and_traps']['finding_count'] > 0)}/{total}` sheets (`{total_recoverable:,} gp` estimated recoverable WBL)",
        f"- **Paizo 1PP vs EitR 2021:** `{eitr_affected}/{total}` sheets fail raw EitR due to 1PP tax feats or inverted `Point-Blank Shot` ordering; `{eitr_migrated_pass}/{total}` pass live Z3 after automated EitR migration, freeing `{total_freed_slots}` guaranteed feat slots (+`{total_opt_slots}` optional PBS/Piranha slots)",
        f"- **Legality-Verified Upgrade Prescriptions:** `{total_verified_upgrades}` live Z3-verified upgrades across `{builds_with_upgrades}/{total}` sheets",
        "",
        "## Diagnostic Finding Taxonomy Across All 31 Sheets",
        "",
        "| Finding Code | Sheets Affected | Example Build IDs |",
        "|---|---:|---|",
    ]
    for code, bids in sorted(code_counts.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        uniq = sorted(set(bids))
        preview = ", ".join(f"`{b}`" for b in uniq[:6])
        if len(uniq) > 6:
            preview += f" (+{len(uniq) - 6} more)"
        lines.append(f"| `{code}` | `{len(uniq)}` | {preview} |")

    lines.extend([
        "",
        "## Highest-Impact Z3-Verified Upgrades (Top 15 by Normal PI Delta)",
        "",
        "| Rank | Build | Recommended Z3-Verified Swap | GP Delta | Normal PI Delta | New PI |",
        "|---:|---|---|---:|---:|---:|",
    ])
    for idx, (bid, bname, u) in enumerate(top_upgrades[:15], 1):
        lines.append(
            f"| {idx} | `{bid}` | {u['title']} | `{u['gp_delta']:+,} gp` | "
            f"`{u['normal_day_pi_delta']:+.2f}` | `{u['new_normal_day_pi']:.2f}` |"
        )

    lines.extend([
        "",
        "## Master 31-Sheet Audit Summary",
        "",
        "| # | Build ID | Role | WBL (gp) | Norm PI (Pct) | Z3 / AMF | Traps | EitR Freed (+Opt) | Top Verified Upgrade (GP / PI Delta) |",
        "|---:|---|---|---:|---|---|---:|---|---|",
    ])
    for idx, r in enumerate(reports, 1):
        leg = r["legality"]
        bm = r["standard_30_benchmark"]
        tr = r["bonus_ledger_and_traps"]
        ei = r.get("eitr_comparison") or {}
        u0 = r["verified_upgrades"][0] if r["verified_upgrades"] else None
        u_str = (
            f"{u0['title']} (`{u0['gp_delta']:+,} gp`, `{u0['normal_day_pi_delta']:+.2f}` PI)"
            if u0 else "No positive WBL upgrade"
        )
        e_str = f"`{ei.get('freed_feat_slots', 0)}` (+`{ei.get('optional_freed_slots', 0)}`)"
        if ei.get("pbs_ordering_inverted"):
            e_str += " PBS-inv"
        z_str = f"`{'PASS' if leg['z3_legal'] else 'FAIL'}` / `{'OK' if leg['amf_no_gear_legal'] else 'FAIL'}`"
        lines.append(
            f"| {idx} | `{r['build_id']}` | `{bm['tactical_role']}` | `{leg['total_cost_gp']:,}` | "
            f"`{bm['normal_day_power_index']:.2f}` (`{bm['overall_percentile']:.0f}%`) | {z_str} | "
            f"`{tr['finding_count']}` | {e_str} | {u_str} |"
        )

    lines.extend([
        "",
        "## Per-Sheet Detailed Findings, EitR Migration, and Verified Upgrades",
        "",
    ])

    for r in reports:
        leg = r["legality"]
        bm = r["standard_30_benchmark"]
        tr = r["bonus_ledger_and_traps"]
        ei = r.get("eitr_comparison") or {}
        upgs = r["verified_upgrades"]
        lines.append(f"### `{r['build_id']}` — {r['name']}")
        lines.append("")
        lines.append(
            f"- **Chassis & Legality:** {r['chassis']['race']} {_fmt_classes(r['chassis']['class_levels'])} "
            f"(`{r['chassis']['alignment']}`, Role `{bm['tactical_role']}`) | "
            f"Z3 `{leg['z3_status']}`, AMF `{leg['amf_no_gear_legal']}`, PB `{leg['point_buy']}`, "
            f"WBL `{leg['total_cost_gp']:,}/{leg['wbl_cap_gp']:,} gp` (max item `{leg['max_single_item_gp']:,} gp`)."
        )
        lines.append(
            f"- **Benchmark & Endurance:** Normal PI `{bm['normal_day_power_index']:.2f}` "
            f"(Short `{bm['short_day_power_index']:.2f}` / Crawl `{bm['grueling_crawl_power_index']:.2f}`, "
            f"`{bm['endurance_archetype']}`) | Overall `P{bm['overall_percentile']:.1f}` "
            f"(`P{bm['role_percentile']:.1f}` in `{bm['tactical_role']}`) | "
            f"Strongest `{bm['strongest_axis']}`, Weakest `{bm['weakest_axis']}`."
        )
        if tr["findings"]:
            f_tags = "; ".join(
                f"[{f['severity']}] `{f['code']}` ({f['title']}" + (f", {f['wasted_gp']:,} gp" if f["wasted_gp"] > 0 else "") + ")"
                for f in tr["findings"]
            )
            lines.append(f"- **Overlaps & Traps ({tr['finding_count']}):** {f_tags}.")
        else:
            lines.append("- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.")

        if ei:
            rem_s = ", ".join(f"`{x['feat']}`" for x in ei.get("removed_tax_feats", [])) or "none"
            conv_s = ", ".join(f"`{x['from_feat']}`->`{x['to_feat']}`" for x in ei.get("converted_feats", []))
            conv_bit = f" | Converted: {conv_s}" if conv_s else ""
            pbs_bit = " | Inverted `Point-Blank Shot` before `Precise Shot`" if ei.get("pbs_ordering_inverted") else ""
            fills_s = ", ".join(f"`{x['feat']}`" for x in ei.get("verified_fill_suggestions", []))
            fills_bit = f" | Z3-verified fills: {fills_s}" if fills_s else ""
            comp_bit = (
                f" | Companion freed slots: `{ei['companion_freed_feat_slots']}`"
                if ei.get("companion_freed_feat_slots", 0) > 0 else ""
            )
            lines.append(
                f"- **EitR 2021 Delta:** Raw `{ei['raw_eitr_z3_status']}` -> Migrated `{ei['migrated_eitr_z3_status']}` | "
                f"Removed taxes: {rem_s}{conv_bit}{pbs_bit} | "
                f"Freed slots: `{ei['freed_feat_slots']}` guaranteed (+`{ei['optional_freed_slots']}` optional){comp_bit}{fills_bit}."
            )

        if upgs:
            lines.append("- **Z3-Verified Upgrades:**")
            for u in upgs[:3]:
                lines.append(
                    f"  {u['rank']}. {u['title']} — `{u['gp_delta']:+,} gp`, "
                    f"Normal PI `{u['normal_day_pi_delta']:+.2f}` (to `{u['new_normal_day_pi']:.2f}`), "
                    f"Z3 `{u['z3_status']}` / AMF `{u['amf_no_gear_legal']}`."
                )
        else:
            lines.append("- **Z3-Verified Upgrades:** None above threshold within current WBL.")
        lines.append("")

    lines.append("> `original_book_verified: false` across all entries and recommendations.")
    lines.append("")
    return "\n".join(lines)
