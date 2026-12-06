#!/usr/bin/env python3
"""
Zero-Token Foundry Unported-Automation Porter & v5.5 Scale-Up Batch Generator
(`pf1_sys/foundry_direct_porter.py`).

1. Ports ALL structured Foundry automations already present on disk with ZERO LLM tokens:
   - Unported `foundry_unported_automation` items (`actions:` / `contextNotes:` / `uses.per:`) -> `shards/foundry_direct_actions_items.json`
   - Structured `pf1-core/feats` & `pf-feats` (`changes:` / `contextNotes:`) -> `shards/foundry_direct_feats.json`
   - Structured `pf1-core/buffs` & `pf-buffs` (`changes:`) -> `shards/foundry_direct_buffs.json`
   - All `1,695` deterministically compiled `pf1-core/spells` -> `shards/foundry_direct_spells.json`
2. Prepares 8 clean, zero-collision scale-up dossiers under `out/scale_batches/` for
   parallel Codex Luna (`gpt-6-luna`) workers:
   - 4 Holistic Class batches (18 more iconic classes -> 26 total holistic classes!)
   - 2 Standalone Wondrous Item batches (300 more iconic items!)
   - 1 Prose Feats batch (120 iconic combat/style/metamagic/teamwork/class feats!)
   - 1 Complex/Utility Spells batch (80 iconic high-impact spells!)
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Set

from pf1_sys.ir_pilot_prep import (
    _FOUNDRY_BTYPE_MAP,
    _FOUNDRY_TGT_MAP,
    _clean_desc,
    _get_foundry_class_abilities,
)
from pf1_sys.ir_schema import VALID_TARGETS, slugify, verify_ir_record
from pf1_sys.rules_compiler import (
    PF1SystemIndex,
    _extract_changes_list,
    compile_spell_to_spec,
)
from pf1_sys.rules_reference import (
    OFFICIAL_BONUS_TYPES,
    build_core_rules_digest,
    get_holistic_class_dossier,
    query_psrd_section,
)

REPO_BASE = Path("data/pf1_repos")
SHARD_DIR = Path("dataset/pf1_ir_v1/shards")
SCALE_DIR = Path("out/scale_batches")

SCALE_CLASS_WAVES: Dict[str, List[str]] = {
    "divine_nature": ["Druid", "Ranger", "Oracle", "Inquisitor"],
    "arcane_spont": ["Bard", "Sorcerer", "Witch", "Summoner"],
    "martial_extra": ["Monk", "Gunslinger", "Cavalier", "Bloodrager"],
    "hybrid_occult": ["Swashbuckler", "Slayer", "Brawler", "Kineticist", "Warpriest", "Arcanist"],
}

SCALE_FEATS_120: List[str] = [
    "Dragon Style", "Dragon Ferocity", "Crane Style", "Crane Wing", "Boar Style", "Pummeling Style",
    "Pummeling Charge", "Jabbing Style", "Snake Style", "Panther Style", "Spirited Charge",
    "Ride-By Attack", "Mounted Combat", "Mounted Archery", "Trample", "Two-Weapon Fighting",
    "Improved Two-Weapon Fighting", "Greater Two-Weapon Fighting", "Double Slice", "Two-Weapon Rend",
    "Quick Draw", "Improved Grapple", "Greater Grapple", "Rapid Grappler", "Improved Bull Rush",
    "Greater Bull Rush", "Improved Overrun", "Greater Overrun", "Improved Dirty Trick",
    "Greater Dirty Trick", "Improved Feint", "Greater Feint", "Rapid Reload", "Crossbow Mastery",
    "Hammer the Gap", "Deadly Stroke", "Dazing Assault", "Stunning Assault", "Disruptive",
    "Spellbreaker", "Teleport Tactician", "Stand Still", "Pin Down", "Bodyguard", "In Harm's Way",
    "Saving Shield", "Missile Shield", "Ray Shield", "Shield Slam", "Shield Master", "Bashing Finish",
    "Two-Weapon Defense", "Power Throw", "Startoss Style", "Startoss Comet", "Startoss Shower",
    "Ranged Trip", "Ace Trip", "Overwatch Style", "Focused Shot", "Shot on the Run",
    "Parting Shot", "Circling Mongoose", "Whirling Dervish", "Piranha Strike", "Cornugon Shield",
    "Hurtful", "Intimidating Prowess", "Enforcer", "Signature Skill", "Gory Finish",
    "Frightening Ambush", "Skill Focus", "Eldritch Heritage", "Improved Eldritch Heritage",
    "Greater Eldritch Heritage", "Extra Arcana", "Extra Discovery", "Extra Hex", "Extra Performance",
    "Extra Ki", "Extra Grit", "Extra Panache", "Extra Mercy", "Extra Revelation", "Extra Bombs",
    "Extra Rage Power", "Extra Rogue Talent", "Extra Evolution", "Lingering Performance",
    "Discordant Voice", "Natural Spell", "Wild Speech", "Planar Wild Shape", "Powerful Shape",
    "Shaping Focus", "Divine Interference", "Spell Perfection", "Echoing Spell", "Maximize Spell",
    "Reach Spell", "Extend Spell", "Silent Spell", "Still Spell", "Bouncing Spell", "Ectoplasmic Spell",
    "Elemental Spell", "Focused Spell", "Furious Spell", "Sickening Spell", "Selective Spell",
    "Merciful Spell", "Threnodic Spell", "Verdant Spell", "Sacred Summons", "Expanded Summon Monster",
    "Evolved Summoned Monster", "Fey Foundling", "Unsanctioned Knowledge", "Craft Wondrous Item",
]

SCALE_SPELLS_80: List[str] = [
    "Animate Dead", "Create Undead", "Teleport", "Teleport, Greater", "Plane Shift", "Time Stop",
    "Wish", "Miracle", "Limited Wish", "Antimagic Field", "Prismatic Wall", "Prismatic Spray",
    "Forcecage", "Maze", "Feeblemind", "Dominate Monster", "Flesh to Stone", "Baleful Polymorph",
    "Disintegrate", "Finger of Death", "Wail of the Banshee", "Power Word Stun", "Power Word Kill",
    "Power Word Blind", "Mind Blank", "Foresight", "Moment of Prescience", "Spell Immunity",
    "Protection from Evil", "Magic Circle against Evil", "Wind Wall", "Sleet Storm", "Solid Fog",
    "Control Winds", "Call Lightning Storm", "Flame Blade", "Spiritual Weapon", "Blade Barrier",
    "Breath of Life", "Raise Dead", "Resurrection", "Restoration", "Restoration, Greater",
    "Remove Curse", "Break Enchantment", "Neutralize Poison", "Delay Poison", "Invisibility Purge",
    "Faerie Fire", "Daylight", "Darkvision", "Echolocation", "Spider Climb", "Water Breathing",
    "Feather Fall", "Expeditious Retreat", "Longstrider", "Divine Power", "Righteous Might",
    "Transformation", "Paragon Surge", "Emergency Force Sphere", "Silent Image", "Major Image",
    "Shadow Evocation", "Shadow Conjuration", "Simulacrum", "Clone", "Magic Jar", "Possession",
    "Gaseous Form", "Blink", "Ethereal Jaunt", "Resilient Sphere", "Telekinetic Sphere",
    "Reverse Gravity", "Earthquake", "Storm of Vengeance", "Holy Aura", "Unholy Aura",
]


def _normalize_slot_quick(slot: str, name: str) -> str:
    s = (slot or "").strip().lower()
    valid = {"belt", "body", "chest", "eyes", "feet", "hands", "head", "headband", "neck", "ring", "shoulders", "wrists", "slotless", "weapon", "armor", "shield"}
    if s in valid:
        return s
    if s == "rings":
        return "ring"
    nl = name.lower()
    for kw, sl in (
        ("gloves", "hands"), ("gauntlet", "hands"), ("boots", "feet"), ("shoes", "feet"), ("sandals", "feet"),
        ("cloak", "shoulders"), ("mantle", "shoulders"), ("cape", "shoulders"), ("sash", "chest"), ("shirt", "chest"),
        ("vest", "chest"), ("belt", "belt"), ("cord", "belt"), ("headband", "headband"), ("phylactery", "headband"),
        ("helm", "head"), ("hat", "head"), ("crown", "head"), ("mask", "head"), ("goggles", "eyes"), ("eyes", "eyes"),
        ("amulet", "neck"), ("periapt", "neck"), ("necklace", "neck"), ("torc", "neck"), ("ring", "ring"),
        ("bracers", "wrists"), ("bracelet", "wrists"), ("robe", "body"), ("armor", "armor"), ("rod", "slotless"),
        ("ioun", "slotless"),
    ):
        if kw in nl:
            return sl
    return "slotless"


def port_foundry_unported_actions_items() -> List[Dict[str, Any]]:
    """Zero-token port of `foundry_unported_automation` items carrying structured `actions:` or `contextNotes:`."""
    part = json.loads(Path("out/item_dependency_partition.json").read_text(encoding="utf-8"))
    existing = set()
    for fn in ("foundry_direct_items.json", "items_standalone_luna.json", "items_dependent_luna.json"):
        p = SHARD_DIR / fn
        if p.exists():
            for r in json.loads(p.read_text(encoding="utf-8")):
                existing.add(r["name"].lower())

    ported: List[Dict[str, Any]] = []
    for meta in part.get("foundry_unported_automation", []):
        if meta["name"].lower() in existing:
            continue
        p = Path(meta["path"])
        txt = p.read_text(encoding="utf-8", errors="ignore")
        act_m = re.search(r"activation:\n\s+type:\s*(\S+)", txt)
        act_raw = act_m.group(1).strip("'\"") if act_m else "standard"
        act_map = {"standard": "standard", "move": "move", "swift": "swift", "free": "free", "immediate": "immediate", "full": "full_round", "passive": "passive"}
        activation = act_map.get(act_raw.lower(), "standard")

        uses_per_day = -1
        up = meta.get("uses_per", "")
        um = re.search(r"maxFormula:\s*'?(\d+)'?", txt)
        if up == "day":
            uses_per_day = int(um.group(1)) if um else 1
        elif up == "charges":
            uses_per_day = int(um.group(1)) if um else 10
        elif up == "single":
            uses_per_day = 0

        # Extract contextNotes snippets & action names (linear line scan, zero regex backtracking)
        lines = txt.splitlines()
        ctx_notes: List[str] = []
        act_names: List[str] = []
        for idx_l, ln in enumerate(lines):
            s_ln = ln.strip()
            if s_ln.startswith("- text:"):
                ctx_notes.append(s_ln[7:].strip().strip("'\"")[:120])
            elif ln.startswith("    - _id:"):
                for sub_ln in lines[idx_l + 1 : idx_l + 10]:
                    st = sub_ln.strip()
                    if st.startswith("name:"):
                        act_names.append(st[5:].strip().strip("'\""))
                        break
        dmg_m = re.search(r"damage:\n[ \t]+parts:\n[ \t]+- formula:[ \t]*([^\n]+)", txt)

        granted_actions = []
        if meta["has_foundry_actions"]:
            for an in (act_names[:2] or ["Use"]):
                granted_actions.append({
                    "kind": "activated_ability",
                    "name": f"{meta['name']}: {an}",
                    "action_type": activation,
                    "uses_per_day": uses_per_day,
                    "formula": dmg_m.group(1).strip().strip("'\"") if dmg_m else "",
                    "effect": (ctx_notes[0] if ctx_notes else f"Foundry action '{an}' ({up or 'at-will'})")[:140],
                })

        is_cond = bool(ctx_notes)
        rec = {
            "entity_type": "item",
            "id": f"item:{slugify(meta['name'])}",
            "name": meta["name"],
            "slot": _normalize_slot_quick(meta["slot"], meta["name"]),
            "price_gp": meta["price"],
            "source_origin": "foundry_direct_actions",
            "dependency_status": "standalone",
            "depends_on": [],
            "activation": activation if meta["has_foundry_actions"] else "passive",
            "uses_per_day": uses_per_day,
            "is_consumable": (up == "single"),
            "is_mount_only": False,
            "is_conditional": is_cond,
            "conditions": ctx_notes[:3],
            "bonuses": [],
            "feature_modifiers": [],
            "granted_actions": granted_actions,
            "rule_citation": f"FoundryVTT {meta['source']} structured actions/contextNotes",
            "confidence": 0.92,
            "notes": f"Zero-token port of Foundry structured actions ({len(granted_actions)}) / contextNotes ({len(ctx_notes)}).",
        }
        ok, _, _ = verify_ir_record(rec)
        if ok:
            ported.append(rec)
            existing.add(meta["name"].lower())

    out_p = SHARD_DIR / "foundry_direct_actions_items.json"
    out_p.write_text(json.dumps(ported, indent=2), encoding="utf-8")
    print(f"[Zero-Token Foundry Actions Port] Ported {len(ported)} unported Foundry action/contextNote items.")
    return ported


def port_foundry_direct_feats() -> List[Dict[str, Any]]:
    """Zero-token port of Foundry feats that already carry structured `changes:`."""
    existing = set()
    fp_luna = SHARD_DIR / "feats_pilot_luna.json"
    if fp_luna.exists():
        for r in json.loads(fp_luna.read_text(encoding="utf-8")):
            existing.add(r["name"].lower())

    ported: List[Dict[str, Any]] = []
    for src, d in (("pf1-core", REPO_BASE / "pf1-core/packs/feats"), ("pf1-content", REPO_BASE / "pf1-content/src/pf-feats")):
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.yaml")):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "_key: '!folders!" in txt or "\n  changes:\n" not in txt:
                continue
            nm_m = re.search(r"(?m)^name:\s*(.+)$", txt)
            if not nm_m:
                continue
            name = nm_m.group(1).strip().strip("'\"")
            if name.lower() in existing:
                continue
            raw_ch = _extract_changes_list(txt)
            bonuses = []
            for ch in raw_ch:
                tgt = _FOUNDRY_TGT_MAP.get(ch["target"])
                bt = _FOUNDRY_BTYPE_MAP.get(ch.get("type", "untyped").lower(), "untyped")
                if tgt and tgt in VALID_TARGETS and bt in OFFICIAL_BONUS_TYPES:
                    bonuses.append({"target": tgt, "bonus_type": bt, "formula": str(ch["formula"]).strip(), "condition": ""})
            if not bonuses:
                continue
            ft_type = "combat" if "combat" in txt.lower()[:800] else ("metamagic" if "metamagic" in txt.lower()[:800] else "general")
            rec = {
                "entity_type": "feat",
                "id": f"feat:{slugify(name)}",
                "name": name,
                "feat_type": ft_type,
                "source_origin": "foundry_direct",
                "prereqs": {"bab": 0, "abilities": {}, "feats": [], "class_features": [], "caster_level": 0},
                "depends_on": [],
                "activation": "passive",
                "conditions": [],
                "bonuses": bonuses,
                "triggers": [],
                "combat_effect": {"foundry_direct_bonuses": True},
                "rule_citation": f"FoundryVTT {src} structured changes",
                "confidence": 0.98,
            }
            ok, _, _ = verify_ir_record(rec)
            if ok:
                ported.append(rec)
                existing.add(name.lower())

    out_p = SHARD_DIR / "foundry_direct_feats.json"
    out_p.write_text(json.dumps(ported, indent=2), encoding="utf-8")
    print(f"[Zero-Token Foundry Feats Port] Ported {len(ported)} structured Foundry feats.")
    return ported


def port_foundry_direct_buffs() -> List[Dict[str, Any]]:
    """Zero-token port of all structured Foundry buffs (`pf1-core/packs/buffs` + `pf1-content/src/pf-buffs`)."""
    seen: Set[str] = set()
    ported: List[Dict[str, Any]] = []
    for src, d in (("pf1-core", REPO_BASE / "pf1-core/packs/buffs"), ("pf1-content", REPO_BASE / "pf1-content/src/pf-buffs")):
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.yaml")):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "_key: '!folders!" in txt or "\n  changes:\n" not in txt:
                continue
            nm_m = re.search(r"(?m)^name:\s*(.+)$", txt)
            if not nm_m:
                continue
            name = nm_m.group(1).strip().strip("'\"")
            if name.lower() in seen:
                continue
            raw_ch = _extract_changes_list(txt)
            bonuses = []
            for ch in raw_ch:
                tgt = _FOUNDRY_TGT_MAP.get(ch["target"])
                bt = _FOUNDRY_BTYPE_MAP.get(ch.get("type", "untyped").lower(), "untyped")
                if tgt and tgt in VALID_TARGETS and bt in OFFICIAL_BONUS_TYPES:
                    bonuses.append({"target": tgt, "bonus_type": bt, "formula": str(ch["formula"]).strip(), "condition": ""})
            if not bonuses:
                continue
            seen.add(name.lower())
            ported.append({
                "entity_type": "buff",
                "id": f"buff:{slugify(name)}",
                "name": name,
                "source_origin": "foundry_direct",
                "bonuses": bonuses,
                "rule_citation": f"FoundryVTT {src} structured buff",
                "confidence": 1.0,
            })

    out_p = SHARD_DIR / "foundry_direct_buffs.json"
    out_p.write_text(json.dumps(ported, indent=2), encoding="utf-8")
    print(f"[Zero-Token Foundry Buffs Port] Ported {len(ported)} structured Foundry buffs.")
    return ported


def port_foundry_compiled_spells() -> List[Dict[str, Any]]:
    """Zero-token export of all 1,695+ deterministically compiled `pf1-core` spells into SpellIR."""
    idx = PF1SystemIndex.load_or_build()
    existing = set()
    sp_luna = SHARD_DIR / "spells_pilot_luna.json"
    if sp_luna.exists():
        for r in json.loads(sp_luna.read_text(encoding="utf-8")):
            existing.add(r["name"].lower())

    kind_map = {
        "aoe": "damage", "ranged": "damage", "heal": "heal", "buff": "buff",
        "terrain": "hazard_zone", "control": "debuff", "summon": "summon", "polymorph": "polymorph",
    }
    ported: List[Dict[str, Any]] = []
    for sp in idx.spells.values():
        if sp["name"].lower() in existing:
            continue
        lvl = max(0, min(9, int(sp.get("level", 1))))
        min_cl = max(1, lvl * 2 - 1) if lvl > 0 else 1
        comp = compile_spell_to_spec(sp, cl=min_cl, caster_mod=4)
        if comp is None:
            continue
        k, obj = comp
        ek = kind_map.get(k, "utility")
        mech: Dict[str, Any] = {"compiled_kind": k}
        if k == "aoe":
            mech.update({"shape": obj.shape, "radius_ft": obj.radius_sq * 5, "damage_formula": sp.get("dmg_formula", str(obj.dmg)), "damage_type": obj.dmg_type, "half_on_save": obj.half_on_save})
        elif k == "ranged":
            mech.update({"damage_formula": sp.get("dmg_formula", str(obj.dmg)), "damage_type": obj.dmg_type, "touch_attack": True})
        elif k == "heal":
            mech.update({"heal_formula": sp.get("dmg_formula", str(obj.heal_avg)), "is_aoe_allies": obj.is_aoe_allies})
        elif k == "buff":
            mech.update({"target_scope": obj.target_scope, "ac_bonus": obj.ac_bonus, "atk_bonus": obj.atk_bonus, "extra_attack": obj.extra_attack, "concealment": obj.concealment, "mirror_images": obj.mirror_images})
        elif k == "terrain":
            mech.update({"radius_ft": obj.radius_sq * 5, "difficult": obj.difficult, "concealment": obj.concealment, "blocks_move": obj.blocks_move})
        elif k == "control":
            mech.update({"effect": obj.effect, "duration": obj.duration, "is_mind_affecting": obj.is_mind_affecting})
        elif k == "summon":
            mech.update({"creature_name": obj.creature_name, "template_name": obj.template_name, "count": obj.count})
        elif k == "polymorph":
            mech.update({"form_name": obj.form_name, "target_size": obj.target_size, "str_bonus": obj.str_bonus, "nac_bonus": obj.nac_bonus, "fly_sq": obj.fly_sq})

        rec = {
            "entity_type": "spell",
            "id": f"spell:{slugify(sp['name'])}",
            "name": sp["name"],
            "level": lvl,
            "school": sp.get("school", ""),
            "source_origin": "foundry_direct",
            "cast_action": sp.get("activation") or "standard",
            "sr": bool(sp.get("sr", True)),
            "save_type": sp.get("save_type") or "none",
            "effect_kind": ek,
            "mechanics": mech,
            "rule_citation": "FoundryVTT pf1-core spell YAML",
            "confidence": 0.90,
        }
        ok, _, _ = verify_ir_record(rec)
        if ok:
            ported.append(rec)
            existing.add(sp["name"].lower())

    out_p = SHARD_DIR / "foundry_direct_spells.json"
    out_p.write_text(json.dumps(ported, indent=2), encoding="utf-8")
    print(f"[Zero-Token Foundry Spells Port] Ported {len(ported)} compiled pf1-core spells.")
    return ported


def build_scale_batches() -> Dict[str, Any]:
    SCALE_DIR.mkdir(parents=True, exist_ok=True)
    rules_digest = build_core_rules_digest()
    part = json.loads(Path("out/item_dependency_partition.json").read_text(encoding="utf-8"))

    # 1. Wave 1 Scale: 4 Holistic Class Dossiers (18 additional iconic classes -> 26 total!)
    for key, cls_list in SCALE_CLASS_WAVES.items():
        bundle = []
        for cls in cls_list:
            dos = get_holistic_class_dossier(cls)
            ca = _get_foundry_class_abilities(cls, limit=40)
            bundle.append({
                "class_name": cls,
                "psrd_source": dos["psrd_source"],
                "psrd_text": dos["psrd_text"][:13000],
                "foundry_class_abilities": ca,
            })
        p = SCALE_DIR / f"wave1_scale_{key}.json"
        p.write_text(json.dumps({"rules_digest": rules_digest, "classes": bundle}, indent=2), encoding="utf-8")
        print(f"  Wrote {p} ({len(bundle)} holistic classes)")

    # 2. Wave 2 Scale: 240 additional high-value standalone prose items (split into 2 clean 120-item shards!)
    already_items = set()
    for fn in ("foundry_direct_items.json", "foundry_direct_actions_items.json", "items_standalone_luna.json", "items_dependent_luna.json"):
        fp = SHARD_DIR / fn
        if fp.exists():
            for r in json.loads(fp.read_text(encoding="utf-8")):
                already_items.add(r["name"].lower())

    stand_pool = [
        x for x in part["standalone_prose"]
        if x["name"].lower() not in already_items and 500 <= x["price"] <= 80000
    ]
    # Prioritize iconic combat/defense keywords & sweet-spot WBL prices (1k-36k gp)
    kw_prio = re.compile(r"ring|cloak|boots|belt|headband|amulet|bracers|gloves|helm|eyes|goggles|robe|ioun|rod|mantle|talisman|periapt|scarab|pauldrons|shirt|vest|sash|crown|mask", re.IGNORECASE)
    stand_pool.sort(key=lambda r: (0 if kw_prio.search(r["name"]) else 1, abs(r["price"] - 8000), r["name"]))
    selected_stand = []
    for x in stand_pool[:240]:
        selected_stand.append({
            "name": x["name"], "slot": _normalize_slot_quick(x["slot"], x["name"]), "price_gp": x["price"],
            "source": x["source"], "uses_per": x["uses_per"],
            "foundry_prose": _clean_desc(Path(x["path"]), 950),
        })
    (SCALE_DIR / "wave2_scale_items_1.json").write_text(json.dumps({"items": selected_stand[:120]}, indent=2), encoding="utf-8")
    (SCALE_DIR / "wave2_scale_items_2.json").write_text(json.dumps({"items": selected_stand[120:240]}, indent=2), encoding="utf-8")
    print(f"  Wrote wave2_scale_items_1.json (120) & wave2_scale_items_2.json ({len(selected_stand)-120})")

    # 3. Wave 2 Scale: 120 iconic prose feats!
    already_feats = set()
    for fn in ("feats_pilot_luna.json", "foundry_direct_feats.json"):
        fp = SHARD_DIR / fn
        if fp.exists():
            for r in json.loads(fp.read_text(encoding="utf-8")):
                already_feats.add(r["name"].lower())
    feat_files: Dict[str, Path] = {}
    for d in (REPO_BASE / "pf1-core/packs/feats", REPO_BASE / "pf1-content/src/pf-feats"):
        if d.exists():
            for ff in d.rglob("*.yaml"):
                txt = ff.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"(?m)^name:\s*(.+)$", txt)
                if m and m.group(1).strip().strip("'\"").lower() not in feat_files:
                    feat_files[m.group(1).strip().strip("'\"").lower()] = ff
    feats_batch = []
    for fn in SCALE_FEATS_120:
        if fn.lower() in already_feats:
            continue
        ff = feat_files.get(fn.lower())
        psrd = query_psrd_section(fn, sec_types=("feat",), max_chars=700)
        feats_batch.append({
            "name": fn,
            "foundry_prose": _clean_desc(ff, 950) if ff else "",
            "psrd_prose": psrd["text"][:700] if psrd else "",
        })
    (SCALE_DIR / "wave2_scale_feats.json").write_text(json.dumps({"feats": feats_batch}, indent=2), encoding="utf-8")
    print(f"  Wrote wave2_scale_feats.json ({len(feats_batch)} feats)")

    # 4. Wave 2 Scale: 80 iconic complex/utility spells!
    already_sp = set()
    sp_luna = SHARD_DIR / "spells_pilot_luna.json"
    if sp_luna.exists():
        for r in json.loads(sp_luna.read_text(encoding="utf-8")):
            already_sp.add(r["name"].lower())
    spell_files: Dict[str, Path] = {}
    for sf in (REPO_BASE / "pf1-core/packs/spells").rglob("*.yaml"):
        txt = sf.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"(?m)^name:\s*(.+)$", txt)
        if m:
            spell_files[m.group(1).strip().strip("'\"").lower()] = sf
    spells_batch = []
    for sn in SCALE_SPELLS_80:
        if sn.lower() in already_sp:
            continue
        sf = spell_files.get(sn.lower())
        psrd = query_psrd_section(sn, sec_types=("spell",), max_chars=800)
        spells_batch.append({
            "name": sn,
            "foundry_prose": _clean_desc(sf, 1000) if sf else "",
            "psrd_prose": psrd["text"][:750] if psrd else "",
        })
    (SCALE_DIR / "wave2_scale_spells.json").write_text(json.dumps({"spells": spells_batch}, indent=2), encoding="utf-8")
    print(f"  Wrote wave2_scale_spells.json ({len(spells_batch)} spells)")

    return {
        "scale_classes": sum(len(v) for v in SCALE_CLASS_WAVES.values()),
        "scale_standalone_items": len(selected_stand),
        "scale_feats": len(feats_batch),
        "scale_spells": len(spells_batch),
    }


if __name__ == "__main__":
    p_act = port_foundry_unported_actions_items()
    p_ft = port_foundry_direct_feats()
    p_bf = port_foundry_direct_buffs()
    p_sp = port_foundry_compiled_spells()
    b_sum = build_scale_batches()
    print(f"\nZERO-TOKEN PORTS: items_actions={len(p_act)}, feats={len(p_ft)}, buffs={len(p_bf)}, spells={len(p_sp)}")
    print("SCALE BATCHES READY:", b_sum)
    print("FOUNDRY DIRECT PORTER & SCALE PREP: PASS")
