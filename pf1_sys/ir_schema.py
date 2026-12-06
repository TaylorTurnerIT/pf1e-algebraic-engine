#!/usr/bin/env python3
"""
Canonical Pathfinder 1e Rules-IR v1.0 Schema & Deterministic Verifier (`pf1_sys/ir_schema.py`).

Enforces strict algebraic validity, official PF1e Core Rulebook bonus types,
safe AST formula evaluation, stat safety bounds, and strict topological dependency
resolution (`class_feature:*` prerequisites must exist in verified `classes.jsonl`
before any dependent wondrous item or feat activates).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pf1_sys.rules_compiler import BonusLedger, eval_pf1_formula
from pf1_sys.rules_reference import OFFICIAL_BONUS_TYPES, STACKING_BONUS_TYPES

VALID_ACTIVATIONS = frozenset({"passive", "free", "swift", "move", "standard", "full_round", "immediate", "triggered"})
VALID_DEP_STATUS = frozenset({"standalone", "class_feature_dependent", "consumable_or_mount"})
VALID_SLOTS = frozenset({
    "belt", "body", "chest", "eyes", "feet", "hands", "head", "headband",
    "neck", "ring", "shoulders", "wrists", "slotless", "weapon", "armor", "shield",
})
VALID_TARGETS = frozenset({
    "ac", "aac", "nac", "tac", "attack", "mattack", "rattack", "damage", "mdamage", "rdamage",
    "allSavingThrows", "fort", "ref", "will", "str", "dex", "con", "int", "wis", "cha",
    "mhp", "init", "cmd", "cmb", "speed", "fly", "spellResist", "dc", "cl", "sr_pen",
    "perception", "stealth", "acrobatics", "intimidate", "skills", "dr", "energy_resist",
    "concealment", "reach", "crit_threat", "sneak_dice",
})
VALID_SPELL_KINDS = frozenset({
    "dispel", "dr_pool", "energy_pool", "teleport", "hazard_zone", "grapple_zone",
    "condition_aoe", "buff", "debuff", "summon", "polymorph", "damage", "heal",
    "defense_immunity", "utility",
})

SCHEMA_JSON: Dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "PF1e Algebraic Rules-IR v1.0",
    "version": "1.0.0",
    "official_bonus_types": sorted(OFFICIAL_BONUS_TYPES),
    "stacking_bonus_types": sorted(STACKING_BONUS_TYPES),
    "valid_activations": sorted(VALID_ACTIVATIONS),
    "valid_targets": sorted(VALID_TARGETS),
    "valid_spell_effect_kinds": sorted(VALID_SPELL_KINDS),
    "record_types": {
        "class": {
            "required": ["entity_type", "id", "name", "source_book", "hd", "bab_rate", "saves", "resource_pools", "features", "interaction_hooks"],
            "feature_required": ["id", "name", "min_level", "activation", "summary"],
        },
        "item": {
            "required": [
                "entity_type", "id", "name", "slot", "price_gp", "source_origin",
                "dependency_status", "depends_on", "activation", "uses_per_day",
                "is_consumable", "is_mount_only", "is_conditional", "conditions",
                "bonuses", "feature_modifiers", "granted_actions", "confidence",
            ],
        },
        "feat": {
            "required": [
                "entity_type", "id", "name", "feat_type", "source_origin",
                "prereqs", "depends_on", "activation", "conditions",
                "bonuses", "triggers", "combat_effect", "confidence",
            ],
        },
        "spell": {
            "required": [
                "entity_type", "id", "name", "level", "school", "source_origin",
                "cast_action", "sr", "save_type", "effect_kind", "mechanics", "confidence",
            ],
        },
    },
}


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return s or "unknown"


def _check_bonus_list(bonuses: Any, label: str, errors: List[str]) -> None:
    if not isinstance(bonuses, list):
        errors.append(f"{label}: bonuses must be a list")
        return
    test_ctxs = [
        {"cl": 6.0, "level": 6.0, "hd": 6.0, "bab": 6.0, "str": 3.0, "dex": 2.0, "con": 2.0, "int": 3.0, "wis": 2.0, "cha": 2.0},
        {"cl": 12.0, "level": 12.0, "hd": 12.0, "bab": 12.0, "str": 5.0, "dex": 3.0, "con": 3.0, "int": 5.0, "wis": 3.0, "cha": 3.0},
    ]
    led = BonusLedger()
    for i, b in enumerate(bonuses):
        if not isinstance(b, dict):
            errors.append(f"{label}.bonuses[{i}]: must be object")
            continue
        tgt = str(b.get("target", "")).strip()
        btype = str(b.get("bonus_type", "untyped")).strip().lower()
        form = str(b.get("formula", "")).strip()
        if tgt not in VALID_TARGETS:
            errors.append(f"{label}.bonuses[{i}]: invalid target '{tgt}'")
        if btype not in OFFICIAL_BONUS_TYPES:
            errors.append(f"{label}.bonuses[{i}]: non-PF1e bonus_type '{btype}'")
        if not form:
            errors.append(f"{label}.bonuses[{i}]: empty formula")
            continue
        for ctx in test_ctxs:
            val = eval_pf1_formula(form, ctx)
            # Sanity bounds per PF1e scaling rules
            cap = 150.0 if tgt in ("mhp", "speed", "fly", "energy_resist") else (40.0 if tgt in ("spellResist", "dr") else 20.0)
            if abs(val) > cap:
                errors.append(f"{label}.bonuses[{i}]: formula '{form}' evaluated to out-of-bounds {val} for target '{tgt}'")
                break
            led.add(tgt, btype, val, f"{label}#{i}")


def verify_ir_record(
    rec: Dict[str, Any],
    known_class_features: Optional[Set[str]] = None,
) -> Tuple[bool, List[str], List[str]]:
    """
    Validates one Rules-IR record strictly.
    Returns `(is_valid, errors, warnings)`.
    `known_class_features` enforces topological dependency ordering for items & feats.
    """
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(rec, dict):
        return False, ["Record is not a JSON object"], []

    etype = rec.get("entity_type")
    if etype not in SCHEMA_JSON["record_types"]:
        return False, [f"Invalid entity_type: {etype}"], []

    req = SCHEMA_JSON["record_types"][etype]["required"]
    label = f"{etype}:{rec.get('name', rec.get('id', '?'))}"
    for k in req:
        if k not in rec:
            errors.append(f"{label}: missing required field '{k}'")
    if errors:
        return False, errors, warnings

    if etype == "class":
        if rec["bab_rate"] not in ("high", "med", "low"):
            errors.append(f"{label}: invalid bab_rate '{rec['bab_rate']}'")
        if not isinstance(rec["hd"], int) or rec["hd"] not in (6, 8, 10, 12):
            errors.append(f"{label}: invalid hd '{rec['hd']}'")
        if not isinstance(rec["features"], list) or len(rec["features"]) < 2:
            errors.append(f"{label}: holistic class must define at least 2 features")
        for f in rec.get("features", []):
            fid = str(f.get("id", ""))
            if not fid.startswith("class_feature:"):
                errors.append(f"{label}: feature id '{fid}' must start with 'class_feature:'")
            act = f.get("activation", "passive")
            if act not in VALID_ACTIVATIONS:
                errors.append(f"{label}.{fid}: invalid activation '{act}'")
            if f.get("bonuses"):
                _check_bonus_list(f["bonuses"], f"{label}.{fid}", errors)

    elif etype == "item":
        if rec["dependency_status"] not in VALID_DEP_STATUS:
            errors.append(f"{label}: invalid dependency_status '{rec['dependency_status']}'")
        if rec["activation"] not in VALID_ACTIVATIONS:
            errors.append(f"{label}: invalid activation '{rec['activation']}'")
        if str(rec.get("slot", "")).strip().lower() not in VALID_SLOTS:
            errors.append(f"{label}: non-canonical slot '{rec.get('slot')}'")
        for gi, ga in enumerate(rec.get("granted_actions") or []):
            if not isinstance(ga, dict):
                errors.append(f"{label}.granted_actions[{gi}]: must be object, got {type(ga).__name__}")
        for fi, fm in enumerate(rec.get("feature_modifiers") or []):
            if not isinstance(fm, dict):
                errors.append(f"{label}.feature_modifiers[{fi}]: must be object, got {type(fm).__name__}")
        _check_bonus_list(rec["bonuses"], label, errors)

        # Enforce strict consistency between dependency_status & depends_on
        deps = rec.get("depends_on") or []
        if deps and rec["dependency_status"] == "standalone":
            errors.append(f"{label}: has depends_on={deps} but marked standalone")
        if rec["dependency_status"] == "class_feature_dependent" and not deps:
            warnings.append(f"{label}: marked class_feature_dependent with empty depends_on")
        if known_class_features is not None:
            for dep in deps:
                if dep not in known_class_features:
                    errors.append(f"{label}: unresolved dependency '{dep}' (class feature IR not compiled yet)")

        # Guardrail: conditional bonuses must set is_conditional=True
        has_cond_b = any(bool(b.get("condition")) for b in rec["bonuses"] if isinstance(b, dict))
        if (has_cond_b or rec.get("conditions")) and not rec.get("is_conditional"):
            warnings.append(f"{label}: has conditions but is_conditional=False (auto-flagged)")
            rec["is_conditional"] = True

    elif etype == "feat":
        if rec["activation"] not in VALID_ACTIVATIONS:
            errors.append(f"{label}: invalid activation '{rec['activation']}'")
        _check_bonus_list(rec["bonuses"], label, errors)
        if known_class_features is not None:
            for dep in rec.get("depends_on") or []:
                if dep.startswith("class_feature:") and dep not in known_class_features:
                    warnings.append(f"{label}: feat depends on uncompiled '{dep}' (kept in deferred-feature watch)")

    elif etype == "spell":
        if rec["effect_kind"] not in VALID_SPELL_KINDS:
            errors.append(f"{label}: invalid effect_kind '{rec['effect_kind']}'")
        mech = rec.get("mechanics")
        if not isinstance(mech, dict):
            errors.append(f"{label}: mechanics must be a dict")
        elif mech.get("bonuses"):
            _check_bonus_list(mech["bonuses"], label, errors)

    return len(errors) == 0, errors, warnings


def write_schema_file(out_dir: Path = Path("dataset/pf1_ir_v1")) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    sp = out_dir / "schema.json"
    sp.write_text(json.dumps(SCHEMA_JSON, indent=2), encoding="utf-8")
    return sp


if __name__ == "__main__":
    p = write_schema_file()
    # Self-test valid + invalid + dependency gate
    cls_rec = {
        "entity_type": "class", "id": "class:fighter", "name": "Fighter", "source_book": "Core Rulebook",
        "hd": 10, "bab_rate": "high", "saves": {"fort": "high", "ref": "low", "will": "low"},
        "resource_pools": [], "interaction_hooks": ["weapon_training_bonus"],
        "features": [
            {"id": "class_feature:fighter:weapon_training", "name": "Weapon Training", "min_level": 5, "activation": "passive",
             "bonuses": [{"target": "attack", "bonus_type": "untyped", "formula": "1 + floor((@level - 5) / 4)", "condition": ""}], "summary": "Scaling weapon group bonus."},
            {"id": "class_feature:fighter:armor_training", "name": "Armor Training", "min_level": 3, "activation": "passive", "bonuses": [], "summary": "Armor mobility."},
        ],
    }
    ok, errs, _ = verify_ir_record(cls_rec)
    assert ok, errs
    dep_item = {
        "entity_type": "item", "id": "item:gloves_of_dueling", "name": "Gloves of Dueling", "slot": "hands", "price_gp": 15000,
        "source_origin": "codex_luna", "dependency_status": "class_feature_dependent",
        "depends_on": ["class_feature:fighter:weapon_training"], "activation": "passive", "uses_per_day": -1,
        "is_consumable": False, "is_mount_only": False, "is_conditional": False, "conditions": [],
        "bonuses": [], "feature_modifiers": [{"feature_id": "class_feature:fighter:weapon_training", "hook": "weapon_training_bonus", "delta_formula": "2", "note": "+2 weapon training"}],
        "granted_actions": [], "confidence": 0.98,
    }
    # Must FAIL before fighter feature exists, PASS once fighter feature exists!
    ok_before, errs_before, _ = verify_ir_record(dep_item, known_class_features=set())
    assert not ok_before and "unresolved dependency" in errs_before[0]
    ok_after, errs_after, _ = verify_ir_record(dep_item, known_class_features={"class_feature:fighter:weapon_training"})
    assert ok_after, errs_after
    print(f"Wrote canonical schema to {p} | Dependency Gate & Verifier Self-Tests: PASS")
