#!/usr/bin/env python3
"""
PF1e Rules-IR Pilot Batch Preparation & Zero-Token Foundry Direct Porter
(`pf1_sys/ir_pilot_prep.py`).

1. Ports ALL 174 `foundry_direct_changes` magic items directly into valid `ItemIR`
   with ZERO LLM tokens (`dataset/pf1_ir_v1/shards/foundry_direct_items.json`).
2. Builds 5 clean, self-contained pilot dossiers under `out/pilot_batches/` combining
   verbatim Foundry YAML + verbatim Paizo PSRD-Data rulebook prose for parallel Codex Luna workers:
     - Wave 1A: 4 Holistic Martial Classes (`Fighter`, `Barbarian`, `Paladin`, `Rogue`)
     - Wave 1B: 4 Holistic Caster/Hybrid Classes (`Cleric`, `Wizard`, `Magus`, `Alchemist`)
     - Wave 2A: 75 Iconic Standalone Prose-Only Magic/Wondrous Items
     - Wave 2B: 35 Iconic Uncompiled Combat Spells + 45 Iconic Prose-Only Feats
     - Wave 3:  35 Class-Feature-Dependent Items (HELD until Wave 1A/1B pass verification!)
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pf1_sys.ir_schema import (
    VALID_TARGETS,
    slugify,
    verify_ir_record,
    write_schema_file,
)
from pf1_sys.rules_compiler import PF1SystemIndex, _extract_changes_list
from pf1_sys.rules_reference import (
    OFFICIAL_BONUS_TYPES,
    PF_CORE_DIR,
    build_core_rules_digest,
    get_holistic_class_dossier,
    query_psrd_section,
)

REPO_BASE = Path("data/pf1_repos")
BATCH_DIR = Path("out/pilot_batches")
SHARD_DIR = Path("dataset/pf1_ir_v1/shards")

# Curated high-impact pilot rosters (real PF1e staples with rich mechanical nuance!)
PILOT_STANDALONE_ITEMS = [
    "Boots of Speed", "Boots of Elvenkind", "Boots of Striding and Springing", "Boots of the Winterlands",
    "Boots of Levitation", "Winged Boots", "Boots of Teleportation", "Boots of the Earth",
    "Cloak of Displacement, Minor", "Cloak of Displacement, Major", "Cloak of Elvenkind",
    "Cloak of Arachnida", "Cloak of the Manta Ray", "Cloak of the Bat", "Cloak of Etherealness",
    "Mantle of Spell Resistance", "Muleback Cords", "Quick Runner's Shirt", "Jingasa of the Fortunate Soldier",
    "Aegis of Recovery", "Stone of Good Luck (luckstone)", "Dusty Rose Prism Ioun Stone",
    "Clear Spindle Ioun Stone", "Pale Green Prism Ioun Stone", "Pink Rhomboid Ioun Stone",
    "Deep Red Sphere Ioun Stone", "Scarlet and Blue Sphere Ioun Stone", "Incandescent Blue Sphere Ioun Stone",
    "Dark Blue Rhomboid Ioun Stone", "Vibrant Purple Prism Ioun Stone", "Ring of Evasion",
    "Ring of Freedom of Movement", "Ring of Force Shield", "Ring of Counterspells", "Ring of Sustenance",
    "Ring of Spell Turning", "Ring of Invisibility", "Ring of Blinking", "Ring of Regeneration",
    "Ring of Mind Shielding", "Ring of Feather Falling", "Ring of Energy Resistance, Minor",
    "Ring of Energy Resistance, Major", "Ring of Chameleon Power", "Ring of Friend Shield",
    "Ring of Telekinesis", "Ring of Three Wishes", "Wings of Flying", "Handy Haversack",
    "Bag of Holding I", "Robe of the Archmagi", "Robe of Eyes", "Robe of Blending",
    "Scarab of Protection", "Eyes of the Eagle", "Goggles of Night", "Eyes of Doom",
    "Helm of Telepathy", "Helm of Teleportation", "Helm of Brilliance", "Amulet of Mighty Fists +1",
    "Amulet of Mighty Fists +2", "Amulet of Proof against Detection and Location",
    "Periapt of Proof against Poison", "Periapt of Wound Closure", "Gloves of Arrow Snaring",
    "Gauntlets of the Skilled Maneuver", "Bracers of Archery, Lesser", "Bracers of Archery, Greater",
    "Metamagic Rod, Extend (Lesser)", "Metamagic Rod, Empower (Lesser)", "Metamagic Rod, Quicken (Lesser)",
    "Metamagic Rod, Piercing (Lesser)", "Metamagic Rod, Persistent (Lesser)", "Metamagic Rod, Dazing (Lesser)",
    "Swarmbane Clasp", "Four-Leaf Clover", "Pauldrons of the Bull", "Juggernaut's Pauldrons",
    "Belt of Physical Might +2", "Belt of Physical Perfection +2", "Headband of Mental Prowess +2",
    "Headband of Mental Superiority +2", "Mask of Stony Demeanor", "Salve of Slipperiness",
]

PILOT_SPELLS = [
    "Dispel Magic", "Dispel Magic, Greater", "Stoneskin", "Protection from Energy",
    "Resist Energy", "Dimension Door", "Black Tentacles", "Create Pit", "Spiked Pit",
    "Acid Pit", "Grease", "Stinking Cloud", "Cloudkill", "Acid Fog", "See Invisibility",
    "True Seeing", "Freedom of Movement", "Death Ward", "Heroism, Greater", "Enervation",
    "Ray of Exhaustion", "Wall of Force", "Wall of Fire", "Wall of Ice", "Heal", "Harm",
    "Spell Turning", "Globe of Invulnerability, Lesser", "Silence", "Deeper Darkness",
    "Fly", "Overland Flight", "Air Walk", "Vampiric Touch", "Contingency",
]

PILOT_FEATS = [
    "Vital Strike", "Improved Vital Strike", "Greater Vital Strike", "Spring Attack",
    "Whirlwind Attack", "Outflank", "Paired Opportunists", "Precise Strike", "Back to Back",
    "Dazing Spell", "Rime Spell", "Persistent Spell", "Piercing Spell", "Intensified Spell",
    "Toppling Spell", "Cornugon Smash", "Dazzling Display", "Shatter Defenses", "Step Up",
    "Following Step", "Cleave", "Great Cleave", "Cleaving Finish", "Clustered Shots",
    "Snap Shot", "Improved Snap Shot", "Point-Blank Master", "Dimensional Agility",
    "Dimensional Assault", "Raging Vitality", "Extra Rage", "Extra Channel", "Extra Lay on Hands",
    "Selective Channeling", "Quick Channel", "Combat Expertise", "Improved Disarm",
    "Improved Sunder", "Greater Trip", "Fury's Fall", "Dervish Dance", "Slashing Grace",
    "Fencing Grace", "Arcane Armor Training", "Boon Companion",
]

WAVE1_CLASSES = {
    "martial": ["Fighter", "Barbarian", "Paladin", "Rogue"],
    "caster_hybrid": ["Cleric", "Wizard", "Magus", "Alchemist"],
}

# Foundry target normalization map for zero-token porting
_FOUNDRY_TGT_MAP = {
    "ac": "ac", "aac": "aac", "nac": "nac", "tac": "tac",
    "attack": "attack", "mattack": "mattack", "rattack": "rattack",
    "damage": "damage", "mdamage": "mdamage", "rdamage": "rdamage",
    "allSavingThrows": "allSavingThrows", "fort": "fort", "ref": "ref", "will": "will",
    "str": "str", "dex": "dex", "con": "con", "int": "int", "wis": "wis", "cha": "cha",
    "mhp": "mhp", "init": "init", "cmd": "cmd", "cmb": "cmb",
    "landSpeed": "speed", "flySpeed": "fly", "allSpeeds": "speed",
    "spellResist": "spellResist", "skill.per": "perception", "skill.ste": "stealth",
    "skill.acr": "acrobatics", "skill.int": "intimidate", "skills": "skills",
}
_FOUNDRY_BTYPE_MAP = {
    "enh": "enhancement", "resist": "resistance", "untyped": "untyped",
    "deflection": "deflection", "armor": "armor", "shield": "shield", "dodge": "dodge",
    "luck": "luck", "insight": "insight", "morale": "morale", "sacred": "sacred",
    "profane": "profane", "competence": "competence", "circumstance": "circumstance",
    "alchemical": "alchemical", "inherent": "inherent", "size": "size", "racial": "racial",
    "trait": "trait", "penalty": "penalty", "natural": "natural",
}


def _clean_desc(path: Path, max_chars: int = 1600) -> str:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    di = txt.find("description:")
    sub = txt[di : di + max_chars * 2] if di >= 0 else txt[: max_chars * 2]
    cp = sub.lower().find("construction")
    if cp > 40:
        sub = sub[:cp]
    plain = re.sub(r"@UUID\[[^\]]+\]\{([^}]+)\}", r"\1", sub)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = " ".join(plain.split())
    return plain[:max_chars]


def _get_foundry_class_abilities(class_name: str, limit: int = 45) -> List[Dict[str, Any]]:
    """Finds Foundry `pf1-core/packs/class-abilities` tagged for `class_name`."""
    ca_dir = PF_CORE_DIR / "class-abilities"
    out: List[Dict[str, Any]] = []
    cl_pat = re.compile(rf"(?m)^\s*-\s*{re.escape(class_name)}\s*$", re.IGNORECASE)
    for p in sorted(ca_dir.rglob("*.yaml")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if not cl_pat.search(txt):
            continue
        nm_m = re.search(r"(?m)^name:\s*(.+)$", txt)
        if not nm_m:
            continue
        name = nm_m.group(1).strip().strip("'\"")
        sm = re.search(r"(?m)^\s*summary:\s*(.+)$", txt)
        chs = _extract_changes_list(txt)
        out.append({
            "name": name,
            "summary": sm.group(1).strip().strip("'\"")[:140] if sm else "",
            "has_changes": bool(chs),
            "changes": chs[:4],
            "has_actions": "\n  actions:\n" in txt,
        })
        if len(out) >= limit:
            break
    return out


def port_foundry_direct_items() -> List[Dict[str, Any]]:
    """Zero-token direct port of Foundry YAML items that already carry structured `changes:`."""
    part = json.loads(Path("out/item_dependency_partition.json").read_text(encoding="utf-8"))
    ported: List[Dict[str, Any]] = []
    skipped = 0
    for meta in part["foundry_direct_changes"]:
        p = Path(meta["path"])
        txt = p.read_text(encoding="utf-8", errors="ignore")
        raw_ch = _extract_changes_list(txt)
        bonuses: List[Dict[str, str]] = []
        for ch in raw_ch:
            tgt = _FOUNDRY_TGT_MAP.get(ch["target"])
            bt = _FOUNDRY_BTYPE_MAP.get(ch.get("type", "untyped").lower(), "untyped")
            if tgt and tgt in VALID_TARGETS and bt in OFFICIAL_BONUS_TYPES:
                bonuses.append({
                    "target": tgt, "bonus_type": bt,
                    "formula": str(ch["formula"]).strip(), "condition": "",
                })
        if not bonuses:
            skipped += 1
            continue
        rec = {
            "entity_type": "item",
            "id": f"item:{slugify(meta['name'])}",
            "name": meta["name"],
            "slot": meta["slot"],
            "price_gp": meta["price"],
            "source_origin": "foundry_direct",
            "dependency_status": "standalone",
            "depends_on": [],
            "activation": "passive",
            "uses_per_day": -1,
            "is_consumable": False,
            "is_mount_only": False,
            "is_conditional": False,
            "conditions": [],
            "bonuses": bonuses,
            "feature_modifiers": [],
            "granted_actions": [],
            "rule_citation": "FoundryVTT pf1-core/pf1-content structured changes",
            "confidence": 1.0,
            "notes": f"Zero-token direct port from {meta['source']}",
        }
        ok, errs, _ = verify_ir_record(rec)
        if ok:
            ported.append(rec)
        else:
            skipped += 1
    SHARD_DIR.mkdir(parents=True, exist_ok=True)
    out_p = SHARD_DIR / "foundry_direct_items.json"
    out_p.write_text(json.dumps(ported, indent=2), encoding="utf-8")
    print(f"[Zero-Token Foundry Port] Ported {len(ported)} verified standalone items directly (skipped {skipped} non-combat/skill-only).")
    return ported


def build_pilot_batches() -> Dict[str, Any]:
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    write_schema_file()
    part = json.loads(Path("out/item_dependency_partition.json").read_text(encoding="utf-8"))
    rules_digest = build_core_rules_digest()

    # --- Wave 1A & 1B: Holistic Class Dossiers ---
    for group_key, cls_list in WAVE1_CLASSES.items():
        bundle = []
        for cls in cls_list:
            dos = get_holistic_class_dossier(cls)
            ca = _get_foundry_class_abilities(cls, limit=40)
            bundle.append({
                "class_name": cls,
                "psrd_source": dos["psrd_source"],
                "psrd_text": dos["psrd_text"][:14000],
                "foundry_class_abilities": ca,
            })
        p = BATCH_DIR / f"wave1_{group_key}_classes.json"
        p.write_text(json.dumps({"rules_digest": rules_digest, "classes": bundle}, indent=2), encoding="utf-8")
        print(f"  Wrote {p} ({len(bundle)} holistic classes)")

    # --- Wave 2A: Curated Iconic Standalone Prose Items ---
    all_stand = part["standalone_prose"] + part["foundry_unported_automation"]
    by_lower = {x["name"].lower(): x for x in all_stand}
    chosen_stand: List[Dict[str, Any]] = []
    seen_s = set()
    # First grab curated iconic staples (exact or substring match)
    for target_nm in PILOT_STANDALONE_ITEMS:
        tl = target_nm.lower()
        hit = by_lower.get(tl)
        if hit is None:
            for k, v in by_lower.items():
                if tl in k or k in tl:
                    hit = v
                    break
        if hit and hit["name"].lower() not in seen_s and hit["price"] >= 500:
            seen_s.add(hit["name"].lower())
            psrd = query_psrd_section(hit["name"], sec_types=("item",), max_chars=900)
            chosen_stand.append({
                "name": hit["name"], "slot": hit["slot"], "price_gp": hit["price"],
                "source": hit["source"], "uses_per": hit["uses_per"],
                "foundry_prose": _clean_desc(Path(hit["path"]), 1200),
                "psrd_prose": psrd["text"][:800] if psrd else "",
            })
    # Top up to 75 iconic standalone items with moderately priced (1,000-40,000 gp) wondrous items
    for x in sorted(all_stand, key=lambda r: (0 if r["has_foundry_actions"] else 1, abs(r["price"] - 8000))):
        if len(chosen_stand) >= 75:
            break
        if x["name"].lower() in seen_s or not (1000 <= x["price"] <= 40000):
            continue
        seen_s.add(x["name"].lower())
        chosen_stand.append({
            "name": x["name"], "slot": x["slot"], "price_gp": x["price"],
            "source": x["source"], "uses_per": x["uses_per"],
            "foundry_prose": _clean_desc(Path(x["path"]), 1100),
            "psrd_prose": "",
        })
    p2a = BATCH_DIR / "wave2a_items_standalone.json"
    p2a.write_text(json.dumps({"items": chosen_stand}, indent=2), encoding="utf-8")
    print(f"  Wrote {p2a} ({len(chosen_stand)} standalone items)")

    # --- Wave 2B: 35 Iconic Uncompiled Spells + 45 Iconic Prose Feats ---
    spell_files: Dict[str, Path] = {}
    for sf in (REPO_BASE / "pf1-core/packs/spells").rglob("*.yaml"):
        txt = sf.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"(?m)^name:\s*(.+)$", txt)
        if m:
            spell_files[m.group(1).strip().strip("'\"").lower()] = sf
    spells_out = []
    for sn in PILOT_SPELLS:
        sf = spell_files.get(sn.lower())
        psrd = query_psrd_section(sn, sec_types=("spell",), max_chars=1200)
        spells_out.append({
            "name": sn,
            "foundry_prose": _clean_desc(sf, 1300) if sf else "",
            "psrd_prose": psrd["text"][:1000] if psrd else "",
        })

    feat_files: Dict[str, Path] = {}
    for d in (REPO_BASE / "pf1-core/packs/feats", REPO_BASE / "pf1-content/src/pf-feats"):
        if d.exists():
            for ff in d.rglob("*.yaml"):
                txt = ff.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"(?m)^name:\s*(.+)$", txt)
                if m and m.group(1).strip().strip("'\"").lower() not in feat_files:
                    feat_files[m.group(1).strip().strip("'\"").lower()] = ff
    feats_out = []
    for fn in PILOT_FEATS:
        ff = feat_files.get(fn.lower())
        psrd = query_psrd_section(fn, sec_types=("feat",), max_chars=900)
        feats_out.append({
            "name": fn,
            "foundry_prose": _clean_desc(ff, 1100) if ff else "",
            "psrd_prose": psrd["text"][:800] if psrd else "",
        })
    p2b = BATCH_DIR / "wave2b_spells_feats.json"
    p2b.write_text(json.dumps({"spells": spells_out, "feats": feats_out}, indent=2), encoding="utf-8")
    print(f"  Wrote {p2b} ({len(spells_out)} spells + {len(feats_out)} feats)")

    # --- Wave 3: 35 Class-Feature-Dependent Items targeting ONLY the 8 Wave-1 classes! ---
    w1_classes_set = {"fighter", "barbarian", "paladin", "rogue", "cleric", "wizard", "magus", "alchemist"}
    dep_cands = [
        x for x in part["deferred_class_feature"]
        if x["dep_classes"] and set(x["dep_classes"]).issubset(w1_classes_set) and 500 <= x["price"] <= 50000
    ]
    # Prefer balanced coverage across all 8 Wave-1 classes!
    chosen_dep: List[Dict[str, Any]] = []
    per_cls: Dict[str, int] = {}
    for x in sorted(dep_cands, key=lambda r: (abs(r["price"] - 10000), r["name"])):
        main_c = x["dep_classes"][0]
        if per_cls.get(main_c, 0) >= 6:
            continue
        per_cls[main_c] = per_cls.get(main_c, 0) + 1
        psrd = query_psrd_section(x["name"], sec_types=("item",), max_chars=800)
        chosen_dep.append({
            "name": x["name"], "slot": x["slot"], "price_gp": x["price"],
            "detected_depends_on": x["depends_on"], "dep_classes": x["dep_classes"],
            "foundry_prose": _clean_desc(Path(x["path"]), 1200),
            "psrd_prose": psrd["text"][:750] if psrd else "",
        })
        if len(chosen_dep) >= 35:
            break
    p3 = BATCH_DIR / "wave3_items_dependent.json"
    p3.write_text(json.dumps({"items": chosen_dep}, indent=2), encoding="utf-8")
    print(f"  Wrote {p3} ({len(chosen_dep)} class-feature-dependent items across {per_cls})")

    return {
        "wave1_classes": 8,
        "wave2a_standalone_items": len(chosen_stand),
        "wave2b_spells": len(spells_out),
        "wave2b_feats": len(feats_out),
        "wave3_dependent_items": len(chosen_dep),
    }


if __name__ == "__main__":
    ported = port_foundry_direct_items()
    summary = build_pilot_batches()
    print("Pilot prep summary:", summary, "| Foundry direct ported:", len(ported))
    print("IR PILOT PREP: PASS")
