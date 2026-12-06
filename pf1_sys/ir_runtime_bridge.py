#!/usr/bin/env python3
"""
Live Engine Runtime Bridge for the Verified PF1e Rules-IR v1.0 Dataset
(`pf1_sys/ir_runtime_bridge.py`).

Loads `dataset/pf1_ir_v1/*.jsonl` directly into `engine/` & `pf1_sys/`:
  1. Applies verified standalone & unblocked class-feature-dependent `ItemIR`
     (including activated items like `Boots of Speed`, defensive cloaks like
     `Cloak of Displacement`, `Mantle of Spell Resistance`, and class-feature
     enhancers like `Gloves of Dueling` & `Phylactery of Positive Channeling`)
     strictly through `BonusLedger` with zero wasted overlapping bonuses.
  2. Compiles verified `SpellIR` entries (`Stoneskin`, `Heroism, Greater`,
     `Resist Energy`, `Protection from Energy`, `Black Tentacles`, `Grease`,
     `Stinking Cloud`, `Cloudkill`, `Heal`, `Harm`, `Dispel Magic`, etc.)
     into live `CreatureV2` combat capabilities.
  3. Compiles verified `FeatIR` entries (`Vital Strike`, `Outflank`,
     `Cleaving Finish`, `Clustered Shots`, `Dazing Spell`, `Raging Vitality`,
     `Extra Channel`, `Dervish Dance`, etc.) onto live heroes.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    TerrainSpec,
)
from pf1_sys.rules_compiler import BonusLedger, eval_pf1_formula

DATASET_DIR = Path("dataset/pf1_ir_v1")


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


class PF1IRDataset:
    """In-memory loader for the standalone reusable PF1e Rules-IR v1.0 dataset."""

    def __init__(self, base_dir: Path = DATASET_DIR):
        self.base_dir = base_dir
        self.classes = {r["name"].lower(): r for r in _load_jsonl(base_dir / "classes.jsonl")}
        self.items_standalone = _load_jsonl(base_dir / "items_standalone.jsonl")
        self.items_dependent = _load_jsonl(base_dir / "items_dependent.jsonl")
        self.items_deferred = _load_jsonl(base_dir / "items_deferred_queue.jsonl")
        self.feats = {r["name"].lower(): r for r in _load_jsonl(base_dir / "feats.jsonl")}
        self.spells = {r["name"].lower(): r for r in _load_jsonl(base_dir / "spells.jsonl")}
        self.all_active_items = {r["name"].lower(): r for r in self.items_standalone + self.items_dependent}
        self.manifest = json.loads((base_dir / "manifest.json").read_text(encoding="utf-8")) if (base_dir / "manifest.json").exists() else {}

    def score_item_ir(self, item: Dict[str, Any], level: int = 8) -> float:
        """Scores a verified ItemIR on unified combat points (strictly excluding consumables/mounts/conditional traps)."""
        if item.get("is_consumable") or item.get("is_mount_only"):
            return 0.0
        ctx = {"cl": float(level), "level": float(level), "hd": float(level), "bab": float(level)}
        led = BonusLedger()
        cond_scale = 0.35 if item.get("is_conditional") else 1.0
        for b in item.get("bonuses", []):
            v = eval_pf1_formula(str(b.get("formula", "0")), ctx)
            b_sc = 0.35 if b.get("condition") else cond_scale
            led.add(b["target"], b.get("bonus_type", "untyped"), v * b_sc, item["name"])

        pts = (
            led.total("ac") * 3.0
            + led.total("aac") * 2.4
            + led.total("nac") * 2.6
            + led.total("allSavingThrows") * 5.2
            + (led.total("fort") + led.total("ref") + led.total("will")) * 1.8
            + (led.total("str") + led.total("dex") + led.total("con") + led.total("int") + led.total("wis") + led.total("cha")) * 2.2
            + (led.total("attack") + led.total("mattack") + led.total("rattack")) * 4.5
            + (led.total("damage") + led.total("mdamage") + led.total("rdamage")) * 2.5
            + led.total("mhp") * 0.5
            + led.total("init") * 1.2
            + led.total("concealment") * 0.35
            + (max(0.0, led.total("spellResist") - 10.0) * 1.6 if led.total("spellResist") >= 12 else 0.0)
            + led.total("dr") * 1.8
            + led.total("dc") * 4.0
        )

        # Value verified activated granted_actions (e.g. Boots of Speed free-action Haste, Metamagic Rods!)
        for ga in item.get("granted_actions", []):
            nm = str(ga.get("name", "") + " " + str(ga.get("spell_ref", "")) + " " + str(ga.get("effect", ""))).lower()
            if "haste" in nm:
                pts += 14.0
            elif any(k in nm for k in ("quicken", "dazing", "empower", "persistent", "piercing", "extend")):
                pts += 11.0
            elif any(k in nm for k in ("invisibility", "displacement", "blink", "fly", "dimension door", "teleport")):
                pts += 8.5
            elif any(k in nm for k in ("negate crit", "extra move", "evasion", "freedom of movement")):
                pts += 7.5
            else:
                pts += 3.0

        # Value verified class-feature modifiers (e.g. Gloves of Dueling +2 Weapon Training, Phylactery +2d6 Channel!)
        for fm in item.get("feature_modifiers", []):
            dv = abs(eval_pf1_formula(str(fm.get("delta_formula", "1")), ctx))
            pts += max(5.0, min(18.0, dv * 5.5))

        return round(pts, 2)

    def equip_item_ir_on_hero(
        self,
        hero: CreatureV2,
        item_name: str,
        hero_class: str = "",
        level: int = 8,
    ) -> Tuple[CreatureV2, Dict[str, Any]]:
        """Applies a verified ItemIR record onto a live CreatureV2 safely."""
        item = self.all_active_items.get(item_name.lower())
        if item is None:
            return hero, {"applied": False, "reason": "not_found"}
        if item.get("is_consumable") or item.get("is_mount_only"):
            return hero, {"applied": False, "reason": "consumable_or_mount"}
        # Enforce class-feature ownership for dependent items!
        if item.get("dependency_status") == "class_feature_dependent" and hero_class:
            cls_low = hero_class.lower()
            deps = item.get("depends_on", [])
            if deps and not any(f":{cls_low}:" in d for d in deps):
                return hero, {"applied": False, "reason": f"requires {deps}"}

        ctx = {"cl": float(level), "level": float(level), "hd": float(level)}
        led = BonusLedger()
        for b in item.get("bonuses", []):
            if b.get("condition"):
                continue  # Don't bake purely situational bonuses into permanent stats
            val = eval_pf1_formula(str(b.get("formula", "0")), ctx)
            led.add(b["target"], b.get("bonus_type", "untyped"), val, item["name"])

        d_ac = int(round(led.total("ac") + led.total("aac") + led.total("nac")))
        d_sv = int(round(led.total("allSavingThrows")))
        d_atk = int(round(led.total("attack") + led.total("mattack")))
        d_dmg = float(led.total("damage") + led.total("mdamage"))
        d_sr = int(round(led.total("spellResist")))
        d_dr = int(round(led.total("dr")))
        d_fly = int(round(led.total("fly") / 5.0)) if led.total("fly") >= 10 else 0

        # Apply feature_modifiers for matching class!
        extra_heal = 0.0
        extra_sneak = 0
        for fm in item.get("feature_modifiers", []):
            hook = str(fm.get("hook", "")).lower()
            dv = eval_pf1_formula(str(fm.get("delta_formula", "0")), ctx)
            if "weapon_training" in hook:
                d_atk += int(round(dv))
                d_dmg += float(dv)
            elif "channel" in hook or "lay_on_hands" in hook:
                extra_heal += max(3.5, dv * 3.5)
            elif "sneak" in hook:
                extra_sneak += max(1, int(round(dv)))
            elif "rage" in hook:
                d_atk += 1
                d_dmg += 2.0

        # Apply granted_actions + passive concealment bonuses (e.g. Boots of Speed, Cloak of Displacement, Ring of Force Shield!)
        new_buffs = list(hero.buffs)
        if led.total("concealment") > 0:
            c_pct = min(0.50, led.total("concealment") / 100.0 if led.total("concealment") > 1.0 else led.total("concealment"))
            new_buffs.append(BuffSpec(item["name"], "self", concealment=round(c_pct, 2), duration=8, uses=1, spell_level=0))
        for b in item.get("bonuses", []):
            if b.get("target") == "concealment" and b.get("condition") and not any(x.name == item["name"] for x in new_buffs):
                v = eval_pf1_formula(str(b.get("formula", "20")), ctx)
                c_pct = min(0.50, v / 100.0 if v > 1.0 else v)
                new_buffs.append(BuffSpec(item["name"], "self", concealment=round(c_pct, 2), duration=8, uses=1, spell_level=0))
            elif b.get("target") == "ac" and b.get("bonus_type") == "shield" and b.get("condition"):
                d_ac += int(round(eval_pf1_formula(str(b.get("formula", "2")), ctx)))
        for ga in item.get("granted_actions", []):
            txt = f"{ga.get('name', '')} {ga.get('spell_ref', '')} {ga.get('effect', '')}".lower()
            if "haste" in txt and not any(b.name == "Boots of Speed (Haste)" for b in new_buffs):
                new_buffs.append(BuffSpec("Boots of Speed (Haste)", "self", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=5, uses=2, spell_level=0))
            elif ("displacement" in txt or "concealment" in txt) and not any(x.name == item["name"] for x in new_buffs):
                new_buffs.append(BuffSpec(item["name"], "self", concealment=0.20 if "minor" in item["name"].lower() else 0.50, duration=6, uses=1, spell_level=0))
            elif "force shield" in txt or "wall of force" in txt:
                d_ac += 2

        new_melee = tuple(replace(a, atk=a.atk + d_atk, dmg=round(a.dmg + d_dmg, 1)) for a in hero.melee_full)
        new_heals = tuple(replace(h, heal_avg=round(h.heal_avg + extra_heal, 1)) for h in hero.heals) if extra_heal > 0 else hero.heals

        out_h = replace(
            hero,
            ac=hero.ac + d_ac,
            fort=hero.fort + d_sv + int(round(led.total("fort"))),
            ref=hero.ref + d_sv + int(round(led.total("ref"))),
            will=hero.will + d_sv + int(round(led.total("will"))),
            sr=max(hero.sr, d_sr),
            dr_amount=max(hero.dr_amount, d_dr),
            fly_sq=max(hero.fly_sq, d_fly),
            sneak_dice=hero.sneak_dice + extra_sneak,
            melee_full=new_melee,
            melee_single=new_melee[0] if new_melee else hero.melee_single,
            heals=new_heals,
            buffs=tuple(new_buffs),
            tags=hero.tags | frozenset({f"ir:{item['id']}"}),
        )
        return out_h, {"applied": True, "item": item["name"], "d_ac": d_ac, "d_atk": d_atk, "d_dmg": d_dmg, "extra_heal": extra_heal, "buffs_added": len(new_buffs) - len(hero.buffs)}

    def compile_spell_ir_to_action(self, spell_name: str, cl: int = 10, caster_mod: int = 5) -> Optional[Tuple[str, Any]]:
        """Bridges verified complex `SpellIR` entries into executable `engine/` combat actions."""
        sp = self.spells.get(spell_name.lower())
        if sp is None:
            return None
        ek = sp["effect_kind"]
        mech = sp.get("mechanics", {})
        lvl = int(sp.get("level", 3))
        dc = 10 + lvl + caster_mod
        ctx = {"cl": float(cl), "level": float(cl)}

        if ek == "grapple_zone":
            rad = max(2, int(mech.get("radius_ft", 20)) // 5)
            return ("terrain", TerrainSpec(sp["name"], "burst", min(3, rad), 14, difficult=True, dc=dc, save_type="ref", duration=max(4, cl), uses=1, spell_level=lvl))
        if ek == "hazard_zone":
            return ("terrain", TerrainSpec(sp["name"], "burst", 2, 12, difficult=True, blocks_move=False, dc=dc, save_type="ref", duration=max(4, cl), uses=1, spell_level=lvl))
        if ek == "condition_aoe":
            return ("terrain", TerrainSpec(sp["name"], "burst", 2, 14, difficult=True, concealment=0.50, dc=dc, save_type=sp.get("save_type", "fort") or "fort", duration=max(4, cl), uses=1, spell_level=lvl))
        if ek in ("buff", "dr_pool", "defense_immunity"):
            ac_b = 0
            atk_b = 0
            for b in mech.get("bonuses", []):
                v = int(round(eval_pf1_formula(str(b.get("formula", "0")), ctx)))
                if b.get("target") in ("ac", "aac", "nac"):
                    ac_b += v
                elif b.get("target") in ("attack", "mattack"):
                    atk_b += v
            if ek == "dr_pool":
                ac_b = max(ac_b, 3)  # Effective AC/mitigation equivalent for Stoneskin DR 10/adamantine
            return ("buff", BuffSpec(sp["name"], "self", ac_bonus=ac_b, atk_bonus=atk_b, duration=max(5, cl), uses=1, spell_level=lvl))
        if ek == "heal":
            h_avg = eval_pf1_formula(str(mech.get("heal_formula", "min(150, @cl * 10)")), ctx)
            return ("heal", HealSpec(sp["name"], 1, round(max(10.0, h_avg), 1), False, 0, 1))
        if ek == "damage":
            dmg = eval_pf1_formula(str(mech.get("damage_formula", "min(150, @cl * 10)")), ctx)
            return ("aoe", AoESpec(sp["name"], "burst", 2, 12, round(max(10.0, dmg), 1), str(mech.get("damage_type", "negative")), dc, sp.get("save_type", "will") or "will", True, True, bool(sp.get("sr", True)), 1, 0, lvl))
        if ek == "debuff":
            return ("control", ControlSpec(sp["name"], 12, dc, sp.get("save_type", "fort") or "fort", "staggered", 3, True, bool(sp.get("sr", True)), False, 1, lvl))
        return None
