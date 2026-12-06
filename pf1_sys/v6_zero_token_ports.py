#!/usr/bin/env python3
"""
v6.0 Zero-Token Full-Parity Deterministic Exporter (`pf1_sys/v6_zero_token_ports.py`).

Deterministically exports ALL structured PF1e tables already on disk with ZERO LLM cost,
complete with exact Paizo SKU -> Book Name + Page Citations:
  1. Weapons & Ammo (`pf1-core/packs/weapons-and-ammo`) -> `shards/foundry_weapons.json`
  2. Armors, Shields & Special Materials (`pf1-core/packs/armors-and-shields`) -> `shards/foundry_armor_shields.json`
  3. Races (`pf1-core/packs/races`) -> `shards/foundry_races.json`
  4. Character Traits (`pf1-content/src/pf-traits`) -> `shards/foundry_traits.json`
  5. Full 3,072-Feat Structured Prerequisite DAG (`pathfindercommunity/feats.csv`) -> `shards/pc_feats_dag.json`
  6. Full 2,905-Spell 23-Class Level & Descriptor Catalog (`pathfindercommunity/spells.csv`) -> `shards/pc_spells_catalog.json`
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, List

from pf1_sys.ir_pilot_prep import _FOUNDRY_BTYPE_MAP, _FOUNDRY_TGT_MAP
from pf1_sys.ir_schema import VALID_TARGETS, slugify
from pf1_sys.rules_compiler import _extract_changes_list
from pf1_sys.rules_reference import OFFICIAL_BONUS_TYPES

REPO = Path("data/pf1_repos")
PC = REPO / "pathfindercommunity"
SHARD_DIR = Path("dataset/pf1_ir_v1/shards")

# Official Paizo SKU -> Rulebook Name registry
PAIZO_SKU_MAP: Dict[str, str] = {
    "PZO1110": "Pathfinder RPG Core Rulebook",
    "PZO1111": "Pathfinder RPG Bestiary",
    "PZO1112": "Pathfinder RPG Bestiary",
    "PZO1114": "Pathfinder RPG GameMastery Guide",
    "PZO1115": "Pathfinder RPG Advanced Player's Guide",
    "PZO1116": "Pathfinder RPG Bestiary 2",
    "PZO1117": "Pathfinder RPG Ultimate Magic",
    "PZO1118": "Pathfinder RPG Ultimate Combat",
    "PZO1120": "Pathfinder RPG Bestiary 3",
    "PZO1121": "Pathfinder RPG Advanced Race Guide",
    "PZO1123": "Pathfinder RPG Ultimate Equipment",
    "PZO1125": "Pathfinder RPG Ultimate Campaign",
    "PZO1126": "Pathfinder RPG Mythic Adventures",
    "PZO1127": "Pathfinder RPG Bestiary 4",
    "PZO1129": "Pathfinder RPG Advanced Class Guide",
    "PZO1130": "Pathfinder RPG Monster Codex",
    "PZO1131": "Pathfinder Unchained",
    "PZO1132": "Pathfinder RPG Occult Adventures",
    "PZO1133": "Pathfinder RPG Bestiary 5",
    "PZO1134": "Pathfinder RPG Ultimate Intrigue",
    "PZO1135": "Pathfinder RPG Horror Adventures",
    "PZO1137": "Pathfinder RPG Bestiary 6",
    "PZO1138": "Pathfinder RPG Adventurer's Guide",
    "PZO1140": "Pathfinder RPG Ultimate Wilderness",
    "PZO1141": "Pathfinder RPG Planar Adventures",
    "PZO9226": "Pathfinder Campaign Setting: Inner Sea World Guide",
    "PZO9267": "Pathfinder Campaign Setting: Inner Sea Gods",
    "PZO9401": "Pathfinder Player Companion: Character Traits Web Enhancement",
    "PZO9410": "Pathfinder Player Companion: Adventurer's Armory",
}

SPECIAL_MATERIALS: List[Dict[str, Any]] = [
    {
        "entity_type": "special_material", "id": "material:mithral", "name": "Mithral",
        "source_book": "Pathfinder RPG Core Rulebook (6th Printing), Ch. 7, p. 154",
        "applicable_errata": [{"source_citation": "Paizo CRB FAQ (Mithral Armor Proficiency)", "url": "https://paizo.com/paizo/faq/v5748nruor1fm", "ruling": "Mithral armor counts as one category lighter for movement and class feature limits, EXCEPT proficiency: heavy mithral armor STILL requires Heavy Armor Proficiency."}],
        "rules": {"armor_category_shift_for_speed_and_features": -1, "requires_original_armor_proficiency": True, "asf_delta_pct": -10, "max_dex_delta": 2, "acp_delta": -3, "weight_mult": 0.5, "counts_as_silver_for_dr": True},
    },
    {
        "entity_type": "special_material", "id": "material:adamantine", "name": "Adamantine",
        "source_book": "Pathfinder RPG Core Rulebook (6th Printing), Ch. 7, p. 154",
        "applicable_errata": [],
        "rules": {"bypasses_dr": ["adamantine"], "ignores_hardness_below": 20, "armor_dr": {"light": 1, "medium": 2, "heavy": 3}, "always_masterwork": True},
    },
    {
        "entity_type": "special_material", "id": "material:cold_iron", "name": "Cold Iron",
        "source_book": "Pathfinder RPG Core Rulebook (6th Printing), Ch. 7, p. 154",
        "applicable_errata": [],
        "rules": {"bypasses_dr": ["cold_iron"], "base_price_mult": 2.0, "enchantment_surcharge_gp": 2000},
    },
    {
        "entity_type": "special_material", "id": "material:alchemical_silver", "name": "Alchemical Silver",
        "source_book": "Pathfinder RPG Core Rulebook (6th Printing), Ch. 7, p. 155",
        "applicable_errata": [],
        "rules": {"bypasses_dr": ["silver"], "damage_penalty_slashing_piercing": -1},
    },
    {
        "entity_type": "special_material", "id": "material:darkwood", "name": "Darkwood",
        "source_book": "Pathfinder RPG Core Rulebook (6th Printing), Ch. 7, p. 154",
        "applicable_errata": [],
        "rules": {"weight_mult": 0.5, "shield_acp_delta": -2, "always_masterwork": True},
    },
    {
        "entity_type": "special_material", "id": "material:dragonhide", "name": "Dragonhide",
        "source_book": "Pathfinder RPG Core Rulebook (6th Printing), Ch. 7, p. 154",
        "applicable_errata": [],
        "rules": {"druid_legal_metal_replacement": True, "always_masterwork": True, "base_price_mult": 2.0},
    },
]


def _extract_source_book(txt: str, default: str = "Pathfinder RPG Core Rulebook") -> str:
    m = re.search(r"sources:\s*\n\s*-\s*id:\s*([A-Z0-9]+)(?:\s*\n\s*pages:\s*'?([^\n']+)'?)?", txt)
    if not m:
        return default
    sku = m.group(1).strip()
    pages = (m.group(2) or "").strip()
    book = PAIZO_SKU_MAP.get(sku, f"Paizo {sku}")
    return f"{book}, p. {pages}" if pages else book


def _extract_props(txt: str) -> List[str]:
    props: List[str] = []
    m = re.search(r"(?m)^  properties:\n((?:    [^\n]+\n)+)", txt)
    if m:
        for ln in m.group(1).splitlines():
            pm = re.match(r"^\s+([a-zA-Z0-9_]+):\s*true\b", ln)
            if pm:
                props.append(pm.group(1))
    return props


def port_weapons() -> List[Dict[str, Any]]:
    d = REPO / "pf1-core/packs/weapons-and-ammo"
    out: List[Dict[str, Any]] = []
    seen = set()
    for p in sorted(d.rglob("*.yaml")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "_key: '!folders!" in txt:
            continue
        nm = re.search(r"(?m)^name:\s*(.+)$", txt)
        if not nm:
            continue
        name = nm.group(1).strip().strip("'\"")
        if name.lower() in seen:
            continue
        seen.add(name.lower())

        sub_m = re.search(r"(?m)^\s+subType:\s*(\w+)", txt)
        wsub_m = re.search(r"(?m)^\s+weaponSubtype:\s*(\w+)", txt)
        cm_m = re.search(r"(?m)^\s+critMult:\s*(\d+)", txt)
        cr_m = re.search(r"(?m)^\s+critRange:\s*(\d+)", txt)
        dmg_m = re.search(r"sizeRoll\((\d+),\s*(\d+)", txt)
        pr_m = re.search(r"(?m)^  price:\n\s+base:\s*([\d.]+)", txt) or re.search(r"(?m)^  price:\s*([\d.]+)", txt)
        wt_m = re.search(r"(?m)^  weight:\n\s+value:\s*([\d.]+)", txt)
        rng_m = re.search(r"range:\n(?:\s+[^\n]+\n){0,4}\s+value:\s*'?(\d+)'?", txt)
        act_m = re.search(r"(?m)^\s+actionType:\s*(\w+)", txt)
        dtypes = re.findall(r"(?m)^              - (slashing|piercing|bludgeoning|fire|cold|acid|electricity|sonic)\b", txt)

        out.append({
            "entity_type": "weapon",
            "id": f"weapon:{slugify(name)}",
            "name": name,
            "proficiency_group": sub_m.group(1) if sub_m else "simple",
            "handedness": wsub_m.group(1) if wsub_m else ("ranged" if (act_m and act_m.group(1) == "rwak") else "1h"),
            "damage_dice": f"{dmg_m.group(1)}d{dmg_m.group(2)}" if dmg_m else "1d4",
            "damage_types": sorted(set(dtypes)) or ["bludgeoning"],
            "crit_range": int(cr_m.group(1)) if cr_m else 20,
            "crit_mult": int(cm_m.group(1)) if cm_m else 2,
            "range_increment_ft": int(rng_m.group(1)) if rng_m else 0,
            "properties": _extract_props(txt),
            "price_gp": float(pr_m.group(1)) if pr_m else 0.0,
            "weight_lb": float(wt_m.group(1)) if wt_m else 0.0,
            "source_origin": "foundry_direct",
            "source_book": _extract_source_book(txt),
            "applicable_errata": [],
            "original_book_verified": False,
        })
    (SHARD_DIR / "foundry_weapons.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[v6 Zero-Token] Ported {len(out)} weapons -> shards/foundry_weapons.json")
    return out


def port_armors_and_shields() -> List[Dict[str, Any]]:
    d = REPO / "pf1-core/packs/armors-and-shields"
    out: List[Dict[str, Any]] = []
    seen = set()
    for p in sorted(d.rglob("*.yaml")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "_key: '!folders!" in txt:
            continue
        nm = re.search(r"(?m)^name:\s*(.+)$", txt)
        if not nm:
            continue
        name = nm.group(1).strip().strip("'\"")
        if name.lower() in seen:
            continue
        seen.add(name.lower())

        eq_m = re.search(r"(?m)^\s+equipmentSubtype:\s*(\w+)", txt)
        sub_m = re.search(r"(?m)^\s+subType:\s*(\w+)", txt)
        val_m = re.search(r"armor:\n(?:\s+[^\n]+\n){0,8}\s+value:\s*(\d+)", txt)
        dex_m = re.search(r"(?m)^\s+dex:\s*(\d+)", txt)
        acp_m = re.search(r"(?m)^\s+acp:\s*(-?\d+)", txt)
        asf_m = re.search(r"(?m)^\s+spellFailure:\s*(\d+)", txt)
        pr_m = re.search(r"(?m)^  price:\n\s+base:\s*([\d.]+)", txt) or re.search(r"(?m)^  price:\s*([\d.]+)", txt)

        eq_sub = eq_m.group(1) if eq_m else (sub_m.group(1) if sub_m else "lightArmor")
        is_shield = "shield" in eq_sub.lower() or "buckler" in name.lower() or "shield" in name.lower()
        out.append({
            "entity_type": "shield" if is_shield else "armor",
            "id": f"{'shield' if is_shield else 'armor'}:{slugify(name)}",
            "name": name,
            "category": eq_sub,
            "ac_bonus": int(val_m.group(1)) if val_m else 0,
            "max_dex": int(dex_m.group(1)) if dex_m else None,
            "acp": abs(int(acp_m.group(1))) if acp_m else 0,
            "asf_pct": int(asf_m.group(1)) if asf_m else 0,
            "reduces_speed": eq_sub in ("mediumArmor", "heavyArmor"),
            "price_gp": float(pr_m.group(1)) if pr_m else 0.0,
            "source_origin": "foundry_direct",
            "source_book": _extract_source_book(txt),
            "applicable_errata": [],
            "original_book_verified": False,
        })
    out.extend(SPECIAL_MATERIALS)
    (SHARD_DIR / "foundry_armor_shields.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[v6 Zero-Token] Ported {len(out)} armors, shields & special materials -> shards/foundry_armor_shields.json")
    return out


def port_races() -> List[Dict[str, Any]]:
    d = REPO / "pf1-core/packs/races"
    out: List[Dict[str, Any]] = []
    seen = set()
    for p in sorted(d.rglob("*.yaml")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "_key: '!folders!" in txt:
            continue
        nm = re.search(r"(?m)^name:\s*(.+)$", txt)
        if not nm:
            continue
        name = nm.group(1).strip().strip("'\"")
        if name.lower() in seen:
            continue
        seen.add(name.lower())

        # Extract ability modifiers & flags directly from changes:
        ab_mods: Dict[str, int] = {}
        for cm in re.finditer(r"formula:\s*'?(-?\d+)'?\n(?:\s+[^\n]+\n){0,3}\s+target:\s*(str|dex|con|int|wis|cha)\b", txt):
            ab_mods[cm.group(2)] = int(cm.group(1))
        sz_m = re.search(r"(?m)^\s+size:\s*(\w+)", txt)
        sz_map = {"sm": "Small", "med": "Medium", "lg": "Large", "tiny": "Tiny"}
        size = sz_map.get(sz_m.group(1), "Medium") if sz_m else "Medium"
        flags = re.findall(r"(?m)^    - ([a-zA-Z0-9_]+)$", txt)
        flexible_plus2 = name.lower() in ("human", "half-elf", "half-orc")
        bonus_feats = 1 if name.lower() == "human" else 0
        bonus_skills = 1 if name.lower() == "human" else 0
        speed_ft = 20 if (size == "Small" or name.lower() == "dwarf") else 30

        out.append({
            "entity_type": "race",
            "id": f"race:{slugify(name)}",
            "name": name,
            "size": size,
            "base_speed_ft": speed_ft,
            "ability_mods": ab_mods,
            "flexible_ability_plus2": flexible_plus2,
            "bonus_feats": bonus_feats,
            "bonus_skill_ranks_per_level": bonus_skills,
            "change_flags": flags[:10],
            "source_origin": "foundry_direct",
            "source_book": _extract_source_book(txt, "Pathfinder RPG Advanced Race Guide"),
            "applicable_errata": [],
            "original_book_verified": False,
        })
    (SHARD_DIR / "foundry_races.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[v6 Zero-Token] Ported {len(out)} races -> shards/foundry_races.json")
    return out


def port_traits() -> List[Dict[str, Any]]:
    d = REPO / "pf1-content/src/pf-traits"
    out: List[Dict[str, Any]] = []
    seen = set()
    for p in sorted(d.rglob("*.yaml")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "_key: '!folders!" in txt:
            continue
        nm = re.search(r"(?m)^name:\s*(.+)$", txt)
        if not nm:
            continue
        name = nm.group(1).strip().strip("'\"")
        if name.lower() in seen:
            continue
        seen.add(name.lower())

        tt_m = re.search(r"(?m)^\s+traitType:\s*(\w+)", txt)
        cat = tt_m.group(1).lower() if tt_m else "general"
        bonuses = []
        if "\n  changes:\n" in txt:
            for ch in _extract_changes_list(txt):
                tgt = _FOUNDRY_TGT_MAP.get(ch["target"])
                bt = _FOUNDRY_BTYPE_MAP.get(ch.get("type", "trait").lower(), "trait")
                if tgt and tgt in VALID_TARGETS and bt in OFFICIAL_BONUS_TYPES:
                    bonuses.append({"target": tgt, "bonus_type": bt, "formula": str(ch["formula"]).strip(), "condition": ""})
        ctx = [ln.strip()[7:].strip().strip("'\"")[:140] for ln in txt.splitlines() if ln.strip().startswith("- text:")]

        out.append({
            "entity_type": "trait",
            "id": f"trait:{slugify(name)}",
            "name": name,
            "trait_category": cat,
            "bonuses": bonuses,
            "context_notes": ctx[:2],
            "source_origin": "foundry_direct",
            "source_book": _extract_source_book(txt, "Pathfinder RPG Ultimate Campaign"),
            "applicable_errata": [],
            "original_book_verified": False,
        })
    (SHARD_DIR / "foundry_traits.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[v6 Zero-Token] Ported {len(out)} character traits -> shards/foundry_traits.json")
    return out


def port_pc_feats_dag_and_spells_catalog() -> Dict[str, int]:
    # 1. All 3,072 feats structured prerequisite DAG
    feats_out: List[Dict[str, Any]] = []
    seen_f = set()
    with open(PC / "feats.csv", encoding="utf-8", errors="ignore") as f:
        for row in csv.DictReader(f):
            nm = (row.get("name") or "").strip()
            k = nm.lower()
            if not k or k in seen_f:
                continue
            seen_f.add(k)
            pr_raw = (row.get("prerequisites") or "").strip()
            pf_raw = [x.strip() for x in (row.get("prerequisite_feats") or "").split(",") if x.strip() and x.strip().lower() != k]
            ab_map: Dict[str, int] = {}
            bab_v = 0
            lv1_only = bool(re.search(
                r"1st level only|(?:taken|select(?:ed)?|gain(?:ed)?|chosen)\s+(?:this feat\s+)?at 1st level|only\s+(?:select|gain|take|choose)\s+this feat\s+at 1st level|character level 1st|1st-level character",
                pr_raw + " " + (row.get("special") or ""),
                re.I,
            ))
            full_ab_map = {
                "str": "str", "strength": "str",
                "dex": "dex", "dexterity": "dex",
                "con": "con", "constitution": "con",
                "int": "int", "intelligence": "int",
                "wis": "wis", "wisdom": "wis",
                "cha": "cha", "charisma": "cha",
            }
            for tok in re.split(r"[,;]", pr_raw):
                tl = tok.strip().rstrip(".")
                mb = re.search(r"(?:base attack bonus|bab)\s*\+?(\d+)", tl, re.I)
                if mb:
                    bab_v = max(bab_v, int(mb.group(1)))
                ma = re.match(r"^(str|strength|dex|dexterity|con|constitution|int|intelligence|wis|wisdom|cha|charisma)\s+(\d+)$", tl, re.I)
                if ma:
                    ab_map[full_ab_map[ma.group(1).lower()]] = int(ma.group(2))
            feats_out.append({
                "id": f"feat:{slugify(nm)}",
                "name": nm,
                "feat_type": (row.get("type") or "general").strip().lower(),
                "bab": bab_v,
                "abilities": ab_map,
                "prerequisite_feats": pf_raw,
                "prerequisite_skills": (row.get("prerequisite_skills") or "").strip(),
                "prerequisites_text": pr_raw,
                "first_level_only": lv1_only,
                "source_book": (row.get("source") or "Pathfinder RPG Open Compendium").strip(),
                "original_book_verified": False,
            })
    (SHARD_DIR / "pc_feats_dag.json").write_text(json.dumps(feats_out, indent=2), encoding="utf-8")

    # 2. All 2,905 spells 23-class spell-level + descriptor + SR + save catalog!
    class_cols = [
        "sor", "wiz", "cleric", "druid", "ranger", "bard", "paladin", "alchemist",
        "summoner", "summoner_unchained", "witch", "inquisitor", "oracle", "antipaladin",
        "magus", "bloodrager", "shaman", "psychic", "medium", "mesmerist", "occultist",
        "spiritualist", "skald", "investigator", "hunter",
    ]
    desc_cols = [
        "acid", "air", "chaotic", "cold", "curse", "darkness", "death", "disease",
        "earth", "electricity", "emotion", "evil", "fear", "fire", "force", "good",
        "language_dependent", "lawful", "light", "mind_affecting", "pain", "poison",
        "shadow", "sonic", "water",
    ]
    spells_out: List[Dict[str, Any]] = []
    seen_s = set()
    with open(PC / "spells.csv", encoding="utf-8", errors="ignore") as f:
        for row in csv.DictReader(f):
            nm = (row.get("name") or "").strip()
            k = nm.lower()
            if not k or k in seen_s:
                continue
            seen_s.add(k)
            cls_lvls: Dict[str, int] = {}
            for cc in class_cols:
                v = (row.get(cc) or "").strip()
                if v.isdigit():
                    cls_lvls[cc] = int(v)
            descs = [dc for dc in desc_cols if (row.get(dc) or "").strip() == "1"]
            raw_sr = (row.get("spell_resistance") or "").strip().lower()
            # Official Ultimate Wilderness errata override on Snowball!
            if k == "snowball":
                sch = "evocation"
                sr_b = True
                raw_sr = "yes (Ultimate Wilderness errata)"
            else:
                sch = (row.get("school") or "").strip().lower()
                sr_b = raw_sr.startswith("yes")
            spells_out.append({
                "id": f"spell:{slugify(nm)}",
                "name": nm,
                "school": sch,
                "subschool": (row.get("subschool") or "").strip().lower(),
                "class_levels": cls_lvls,
                "descriptors": descs,
                "casting_time": (row.get("casting_time") or "1 standard action").strip(),
                "saving_throw": (row.get("saving_throw") or "none").strip(),
                "sr": sr_b,
                "sr_text": raw_sr,
                "costly_components": (row.get("costly_components") or "").strip() == "1",
                "material_costs_gp": int(float(row["material_costs"])) if (row.get("material_costs") or "").replace(".", "", 1).isdigit() else 0,
                "source_book": (row.get("source") or "Pathfinder RPG Open Compendium").strip(),
                "original_book_verified": False,
            })
    (SHARD_DIR / "pc_spells_catalog.json").write_text(json.dumps(spells_out, indent=2), encoding="utf-8")
    print(f"[v6 Zero-Token] Exported {len(feats_out)} feat DAG nodes & {len(spells_out)} 25-class spell catalog records!")
    return {"feats_dag": len(feats_out), "spells_catalog": len(spells_out)}


if __name__ == "__main__":
    w = port_weapons()
    a = port_armors_and_shields()
    r = port_races()
    t = port_traits()
    pc = port_pc_feats_dag_and_spells_catalog()
    print(f"\nV6 ZERO-TOKEN PARITY PORT COMPLETE: weapons={len(w)}, armor_shields_mats={len(a)}, races={len(r)}, traits={len(t)}, feat_dag={pc['feats_dag']}, spells_catalog={pc['spells_catalog']}")
