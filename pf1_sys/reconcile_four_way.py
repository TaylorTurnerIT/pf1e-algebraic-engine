#!/usr/bin/env python3
"""
Four-Way Reconciliation Sweep (`pf1_sys/reconcile_four_way.py`).

Applies EVERY deterministic four-way fix surfaced by:
  1. `PathfinderCommunity` open CSV databases (`spells.csv`, `magic_items.csv`, `feats.csv`)
  2. `foundryvtt-pathfinder1` (`pf1-core`) & `PSRD-Data`
  3. Official Paizo PF1e Errata/FAQ reports (`out/errata/*.json`)
  4. All 4 Codex Luna Adversarial Auditors (`v5_semantic_prd_audit_post.json`,
     `v5_audit_classes_26.json`, `v5_audit_unseen_50_items.json`, `v5_audit_unseen_60_and_prover.json`).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List

from pf1_sys.ir_dataset_builder import _normalize_slot
from pf1_sys.triangulate_pf1_core import OFFICIAL_26_CHASSIS

SHARD_DIR = Path("dataset/pf1_ir_v1/shards")
PC_DIR = Path("data/pf1_repos/pathfindercommunity")

VALID_SLOTS = {
    "belt", "body", "chest", "eyes", "feet", "hands", "head", "headband",
    "neck", "ring", "shoulders", "wrists", "slotless", "weapon", "armor", "shield",
}


def reconcile_all() -> Dict[str, int]:
    stats = {
        "class_fixes": 0,
        "spell_school_fixes": 0,
        "spell_sr_fixes": 0,
        "item_slot_fixes": 0,
        "item_action_schema_fixes": 0,
        "targeted_audit_fixes": 0,
    }

    # 1. Load PathfinderCommunity CSV ground truth
    with open(PC_DIR / "spells.csv", encoding="utf-8", errors="ignore") as f:
        pc_spells = {r["name"].strip().lower(): r for r in csv.DictReader(f) if r.get("name")}
    with open(PC_DIR / "magic_items.csv", encoding="utf-8", errors="ignore") as f:
        pc_items = {r["Name"].strip().lower(): r for r in csv.DictReader(f) if r.get("Name")}

    # 2. Reconcile ALL 6 Holistic Class Shards (skill ranks + all 16 Audit 1 & Audit 2 class catches!)
    for p in sorted(SHARD_DIR.glob("classes_*.json")):
        rows = json.loads(p.read_text(encoding="utf-8"))
        for c in rows:
            cname = c["name"]
            truth = OFFICIAL_26_CHASSIS.get(cname)
            if truth and c.get("skill_ranks_per_level") != truth["skills"]:
                c["skill_ranks_per_level"] = truth["skills"]
                stats["class_fixes"] += 1

            f_by_id = {f["id"]: f for f in c.get("features", [])}

            if cname == "Fighter":
                wt = f_by_id.get("class_feature:fighter:weapon_training")
                if wt:
                    for b in wt.get("bonuses", []):
                        b["condition"] = "with first selected weapon group (subsequent groups start at +1 and scale every 4 levels thereafter)"
                    stats["class_fixes"] += 1

            elif cname == "Barbarian":
                for fid in ("class_feature:barbarian:greater_rage", "class_feature:barbarian:mighty_rage"):
                    if fid in f_by_id:
                        f_by_id[fid]["summary"] = f_by_id[fid]["summary"].replace("temporary hit points", "Constitution-derived hit points (Core Barbarian; Unchained uses temporary HP)")
                        stats["class_fixes"] += 1
                if "class_feature:barbarian:improved_uncanny_dodge" not in f_by_id:
                    c["features"].append({
                        "id": "class_feature:barbarian:improved_uncanny_dodge",
                        "name": "Improved Uncanny Dodge",
                        "min_level": 5,
                        "activation": "passive",
                        "bonuses": [],
                        "summary": "Cannot be flanked except by a rogue with at least 4 more rogue levels than the barbarian's level.",
                    })
                    stats["class_fixes"] += 1

            elif cname == "Cleric":
                ce = f_by_id.get("class_feature:cleric:channel_energy")
                if ce:
                    for b in ce.get("bonuses", []):
                        b["condition"] = "channel energy save DC (10 + floor(@level / 2) + @abilities.cha.mod)"
                    stats["class_fixes"] += 1

            elif cname == "Wizard":
                ab = f_by_id.get("class_feature:wizard:arcane_bond")
                if ab:
                    ab["summary"] = "Familiar or bonded object (cast any non-opposition spell from spellbook 1/day without preparing it; requires concentration check DC 20 + spell level if casting without bonded object in hand)."
                    stats["class_fixes"] += 1

            elif cname == "Magus":
                for rp in c.get("resource_pools", []):
                    if "arcane_pool" in rp.get("id", "") or "arcane pool" in rp.get("name", "").lower():
                        rp["formula"] = "max(1, floor(@cl / 2)) + @abilities.int.mod"
                        stats["class_fixes"] += 1
                isr = f_by_id.get("class_feature:magus:improved_spell_recall")
                if isr:
                    isr["summary"] = "At 11th level, Spell Recall costs half the spell's level in arcane pool points (minimum 1), and can spend pool points equal to spell level to prepare any unprepared spell from the spellbook as a swift action."
                    stats["class_fixes"] += 1
                tm = f_by_id.get("class_feature:magus:true_magus")
                if tm:
                    tm["summary"] = "At 20th level, when using Spell Combat the magus never needs to make concentration checks to cast defensively, and may spend 1 arcane pool point or increase the Spell Combat penalty to add +2 to caster level checks vs SR or +2 to spell save DC."
                    stats["class_fixes"] += 1

            elif cname == "Alchemist":
                for fid in ("class_feature:alchemist:bombs", "class_feature:alchemist:mutagen_bombs"):
                    if fid in f_by_id and "8th level" not in f_by_id[fid].get("summary", ""):
                        f_by_id[fid]["summary"] = f_by_id[fid]["summary"].rstrip(".") + ". Fast Bombs discovery (8th level) enables throwing multiple bombs as a full-attack action (compatible with Rapid Shot/TWF/Haste per Paizo FAQ)."
                        stats["class_fixes"] += 1

            elif cname == "Druid":
                for rp in c.get("resource_pools", []):
                    if "wild" in rp.get("id", "").lower() or "wild" in rp.get("name", "").lower():
                        rp["formula"] = "max(0, floor((@level - 2) / 2))"
                        rp["min_level"] = 4
                        stats["class_fixes"] += 1

            elif cname == "Inquisitor":
                jd = f_by_id.get("class_feature:inquisitor:judgment")
                if jd:
                    jd["summary"] = "Swift action sacred/profane combat judgment: daily uses 1 + floor((@level - 1) / 3); attack/AC/saves scale as 1 + floor(@level / 5), while damage/healing/DR scale as 1 + floor(@level / 3) (fast healing 1 + floor(@level / 3), DR/magic 1 + floor(@level / 5))."
                    stats["class_fixes"] += 1

            elif cname == "Bard":
                for f in c.get("features", []):
                    s = f.get("summary", "")
                    if s.count("verbal component") > 1:
                        parts = s.split(". ")
                        dedup = []
                        for pt in parts:
                            if pt not in dedup:
                                dedup.append(pt)
                        f["summary"] = ". ".join(dedup)
                        stats["class_fixes"] += 1

            elif cname == "Summoner":
                if "class_feature:summoner:makers_call" not in f_by_id:
                    c["features"].append({
                        "id": "class_feature:summoner:makers_call",
                        "name": "Maker's Call",
                        "min_level": 6,
                        "activation": "standard",
                        "bonuses": [],
                        "summary": "Standard action dimension door calling the eidolon adjacent to the summoner (1/day at 6th, +1/day every 4 levels thereafter).",
                    })
                    stats["class_fixes"] += 1

            elif cname == "Monk":
                for rp in c.get("resource_pools", []):
                    if "ki" in rp.get("id", "").lower() or "ki" in rp.get("name", "").lower():
                        rp["formula"] = "max(1, floor(@level / 2) + @abilities.wis.mod)"
                        rp["min_level"] = 4
                        stats["class_fixes"] += 1

            elif cname == "Brawler":
                bf = f_by_id.get("class_feature:brawler:brawlers_flurry")
                if bf and bf.get("min_level") != 2:
                    bf["min_level"] = 2
                    stats["class_fixes"] += 1

            elif cname == "Cavalier":
                mc = f_by_id.get("class_feature:cavalier:mighty_charge")
                if mc and mc.get("min_level") != 11:
                    mc["min_level"] = 11
                    stats["class_fixes"] += 1

        p.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    # 3. Four-Way Spell Triangulation Fix (ALL 8 school fixes + ALL 20 SR fixes via PathfinderCommunity spells.csv + Dispel Magic mechanics!)
    for fn in ("spells_pilot_luna.json", "spells_scale_luna.json"):
        p = SHARD_DIR / fn
        rows = json.loads(p.read_text(encoding="utf-8"))
        for s in rows:
            nl = s["name"].strip().lower()
            pc = pc_spells.get(nl)
            if pc:
                pc_sch = pc["school"].strip().lower()
                # Snowball post-UW errata is Evocation + SR: Yes
                if nl == "snowball":
                    s["school"] = "evocation"
                    s["sr"] = True
                else:
                    if pc_sch and s.get("school", "").strip().lower() != pc_sch:
                        s["school"] = pc_sch
                        stats["spell_school_fixes"] += 1
                    raw_sr = (pc.get("spell_resistance") or "").strip().lower()
                    if raw_sr.startswith("yes") or raw_sr.startswith("no"):
                        exp_sr = raw_sr.startswith("yes")
                        if bool(s.get("sr")) != exp_sr:
                            s["sr"] = exp_sr
                            stats["spell_sr_fixes"] += 1
                        if "object" in raw_sr or "harmless" in raw_sr or "see text" in raw_sr:
                            s.setdefault("mechanics", {})["sr_detail"] = raw_sr
            if nl == "dispel magic":
                m = s.setdefault("mechanics", {})
                m["modes"] = ["targeted_dispel", "counterspell"]
                m["targeted_dispel"] = "1d20 + @cl vs DC 11 + caster_level (uncapped in PF1e); ends highest-CL active spell on creature or suppresses magic item 1d4 rounds"
                m["counterspell"] = "Readied action 1d20 + @cl vs DC 11 + caster_level to counterspell any spell"
                stats["targeted_audit_fixes"] += 1
        p.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    # 4. Fix Feat Audit Defects (`Improved Grapple` duplicate CMD bonus, `Startoss Comet` Vital Strike rule!)
    for fn in ("feats_pilot_luna.json", "feats_scale_luna.json"):
        p = SHARD_DIR / fn
        rows = json.loads(p.read_text(encoding="utf-8"))
        for ft in rows:
            nl = ft["name"].strip().lower()
            if nl == "improved grapple":
                # Deduplicate identical bonuses
                seen_b = set()
                dedup = []
                for b in ft.get("bonuses", []):
                    key = (b.get("target"), b.get("bonus_type"), b.get("formula"), b.get("condition", ""))
                    if key not in seen_b:
                        seen_b.add(key)
                        dedup.append(b)
                if len(dedup) < len(ft.get("bonuses", [])):
                    ft["bonuses"] = dedup
                    stats["targeted_audit_fixes"] += 1
            elif nl == "startoss comet":
                ce = ft.setdefault("combat_effect", {})
                ce["usable_with_vital_strike"] = True
                ce.pop("does_not_combine_with_vital_strike", None)
                ce.pop("compatible_with_vital_strike", None)
                ce["vital_strike_note"] = "Per Weapon Master's Handbook Special text, Startoss Comet can explicitly be combined with Vital Strike on the initial thrown attack."
                stats["targeted_audit_fixes"] += 1
        p.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    # 5. Fix ALL Item Shards:
    #    (a) Convert any non-dict `granted_actions` arrays (items_dep_p11.json!) into canonical dicts
    #    (b) Normalize ALL non-canonical `slot` values (`pf-magic-items`, etc.) via PC magic_items.csv + _normalize_slot
    #    (c) Fix ALL targeted item audit defects from Audit 1 & Audit 3!
    item_pats = ("foundry_direct_items.json", "foundry_direct_actions_items.json", "items_standalone_*.json", "items_s2_p*.json", "items_dependent*.json", "items_dep_hi_*.json", "items_dep_p*.json")
    for pat in item_pats:
        for p in sorted(SHARD_DIR.glob(pat)):
            rows = json.loads(p.read_text(encoding="utf-8"))
            changed = False
            for r in rows:
                nl = r["name"].strip().lower()
                # (a) Fix positional array granted_actions -> dict
                new_acts = []
                act_fixed = False
                for a in r.get("granted_actions", []):
                    if isinstance(a, dict):
                        new_acts.append(a)
                    elif isinstance(a, list):
                        act_fixed = True
                        new_acts.append({
                            "kind": str(a[0]) if len(a) > 0 else "activated_ability",
                            "name": str(a[1]) if len(a) > 1 else r["name"],
                            "action_type": str(a[2]) if len(a) > 2 else "standard",
                            "uses_per_day": int(a[3]) if len(a) > 3 and isinstance(a[3], (int, float)) else 1,
                            "formula": str(a[4]) if len(a) > 4 else "",
                            "effect": str(a[5]) if len(a) > 5 else "",
                        })
                if act_fixed:
                    r["granted_actions"] = new_acts
                    stats["item_action_schema_fixes"] += 1
                    changed = True

                # (b) Canonical slot via PC magic_items.csv or _normalize_slot
                if r.get("slot") not in VALID_SLOTS:
                    pc = pc_items.get(nl)
                    pc_sl = (pc.get("Slot") or "").strip().lower() if pc else ""
                    if pc_sl == "none":
                        pc_sl = "slotless"
                    r["slot"] = pc_sl if pc_sl in VALID_SLOTS else _normalize_slot(r.get("slot", ""), r["name"])
                    stats["item_slot_fixes"] += 1
                    changed = True

                # (c) Targeted Audit 1 & Audit 3 item defect fixes
                if nl == "longarm bracers":
                    r["is_conditional"] = True
                    r["bonuses"] = [
                        {"target": "reach", "bonus_type": "untyped", "formula": "5", "condition": "while active (3/day swift action for 1 round)"},
                        {"target": "mattack", "bonus_type": "penalty", "formula": "-4", "condition": "mandatory -4 penalty on weapon attack rolls while extended (does not apply to unarmed strikes or natural weapons)"},
                    ]
                    r["conditions"] = ["3/day swift action extends reach +5 ft for 1 round; imposes mandatory -4 attack penalty with manufactured weapons"]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "scarab breastplate":
                    r["slot"] = "armor"
                    r["is_conditional"] = True
                    if not any("move action" in c.lower() for c in r.get("conditions", [])):
                        r["conditions"] = list(r.get("conditions", [])) + ["swarm transformation controlled as a move action; armor bonus lost while dispersed as swarm"]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "robe of eyes":
                    r["is_conditional"] = True
                    if not any("flank" in c.lower() for c in r.get("conditions", [])):
                        r["conditions"] = list(r.get("conditions", [])) + ["all-around vision: wearer cannot be flanked, retains Dex to AC when flat-footed, sees invisible/ethereal within 120 ft"]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "ring of forcefangs":
                    r["is_conditional"] = True
                    r["conditions"] = ["absorbs targeted force spells/effects storing 1 charge per spell level (max 9 charges; overflow fails to absorb); expend charges as standard action to fire Magic Missiles (1 missile per charge, max 5)"]
                    r["granted_actions"] = [
                        {"kind": "passive_absorption", "name": "Absorb Targeted Force Effects (Max 9 Charges)", "action_type": "passive", "uses_per_day": -1, "formula": "max 9 charges", "effect": "Negates targeted force spells and stores 1 charge per spell level up to 9 charges."},
                        {"kind": "spell_like", "name": "Fire Stored Magic Missiles", "action_type": "standard", "uses_per_day": -1, "formula": "1d4+1 per charge (max 5)", "effect": "Expend 1-5 stored charges to fire Magic Missiles."},
                    ]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "ring of summoning affinity (div)":
                    r["is_conditional"] = True
                    r["conditions"] = ["requires ability to cast summon monster spells to add listed divs (doru, aghash, pairaka, shira) to summon lists; 1/day summon doru div"]
                    r["granted_actions"] = [{"kind": "spell_like", "name": "Summon Doru Div (1/day)", "action_type": "standard", "uses_per_day": 1, "formula": "Summon Monster III (doru div)", "effect": "Once per day cast summon monster III to summon a doru div; passively adds listed divs to caster's summon monster lists."}]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "boro bead 1st level":
                    r["slot"] = "slotless"
                    r["is_conditional"] = True
                    r["conditions"] = ["fixed to 1st-level alchemist extract only; usable 1/day by an alchemist to recharge an expended 1st-level extract slot"]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "monk's robe":
                    r["dependency_status"] = "class_feature_dependent"
                    r["depends_on"] = ["class_feature:monk:ac_bonus", "class_feature:monk:unarmed_strike"]
                    r["is_conditional"] = True
                    r["conditions"] = ["treats monk level as +5 for AC bonus and unarmed strike damage (or grants AC/unarmed of a 5th-level monk if non-monk); +1 daily Stunning Fist if wearer has Stunning Fist"]
                    r["feature_modifiers"] = [
                        {"feature_id": "class_feature:monk:ac_bonus", "hook": "monk_ac_effective_level", "delta_formula": "5", "note": "Increases effective monk level by +5 for Monk AC Bonus (or grants 5th-level monk AC bonus to non-monks)."},
                        {"feature_id": "class_feature:monk:unarmed_strike", "hook": "unarmed_strike_effective_level", "delta_formula": "5", "note": "Increases effective monk level by +5 for unarmed strike damage dice."},
                    ]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "cloak of arachnida":
                    r["is_conditional"] = True
                    r["conditions"] = ["continuous spider climb; immune to entrapment by webs and moves at half speed through webs; +2 luck bonus vs poison"]
                    r["granted_actions"] = [
                        {"kind": "spell_like", "name": "Web (1/day)", "action_type": "standard", "uses_per_day": 1, "formula": "DC 13 Ref", "effect": "Cast web once per day as a spell-like ability."},
                    ]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "ki crystal":
                    r["dependency_status"] = "class_feature_dependent"
                    r["depends_on"] = ["class_feature:monk:ki_pool"]
                    r["is_consumable"] = True
                    r["is_conditional"] = True
                    r["conditions"] = ["stored ki point usable only by a creature possessing a ki pool"]
                    r["feature_modifiers"] = [{"feature_id": "class_feature:monk:ki_pool", "hook": "ki_pool_points", "delta_formula": "1", "note": "Stores and supplies 1 expendable ki point to a wearer with a ki pool."}]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "mimetic rod":
                    r["is_conditional"] = True
                    r["conditions"] = ["cannot copy magical-writing traps or symbols (explicitly excluded by item rules)"]
                    for a in r.get("granted_actions", []):
                        a["effect"] = "Copies mundane or non-trap writing; explicitly CANNOT copy magical-writing traps."
                    stats["targeted_audit_fixes"] += 1
                    changed = True
                elif nl == "hero's hauberk":
                    r["dependency_status"] = "standalone"
                    r["depends_on"] = []
                    r["feature_modifiers"] = []
                    r["slot"] = "armor"
                    r["is_conditional"] = True
                    r["conditions"] = ["adamantine chain shirt granting DR 2/— (stacks with other DR/— up to cap per item prose) and hero-point recovery mechanics; does not require Barbarian Rage"]
                    stats["targeted_audit_fixes"] += 1
                    changed = True
            if changed:
                p.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    print("FOUR-WAY RECONCILIATION SWEEP COMPLETE:", json.dumps(stats, indent=2))
    return stats


if __name__ == "__main__":
    reconcile_all()
