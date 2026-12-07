#!/usr/bin/env python3
"""
Exact Pathfinder 1e Bestiary Ingestion & Direct FoundryVTT `pf1` YAML Actor Parser.
Eliminates CR-scaled fake AoE approximations by parsing real breath weapons, spells,
SLAs, DR bypass materials, SR, Spell Immunity, energy immunities/resistances,
regeneration suppressors, Combat Reflexes, multi-square footprints, and morale.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from engine.types import (
    ENERGY_TYPES,
    SIZE_FOOTPRINT,
    TYPE_KNOWLEDGE_SKILL,
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    TerrainSpec,
    VisibleAppearance,
    infer_buff_duration_minutes,
)


# ============================================================================
# 1. Dice, Number, Attack, Breath Weapon, Spell/SLA & Defense Parsers
# ============================================================================

def _parse_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return int(round(val))
    m = re.search(r"[+-]?\d+", str(val))
    return int(m.group(0)) if m else default


def _parse_cr(val: Any) -> float:
    if val is None:
        return 1.0
    s = str(val).strip()
    if "/" in s:
        a, b = s.split("/", 1)
        try:
            return float(a) / float(b)
        except Exception:
            return 0.5
    try:
        return float(s)
    except Exception:
        return 1.0


def avg_dice(expr: str) -> float:
    """Computes average damage from a PF1e dice expression, safely stripping crit suffixes."""
    if not expr:
        return 0.0
    # Strip crit ranges/multipliers like /19-20, /18-20/x3, /x3, /×3 BEFORE parsing dice
    cleaned = re.sub(r"/\s*[\d\s\-x×/]+", " ", str(expr))
    # Remove trailing 'plus ...' parenthetical riders unless energy damage
    total = 0.0
    for m in re.finditer(r"(\d+)d(\d+)(\s*[+-]\s*\d+)?", cleaned, re.IGNORECASE):
        n = int(m.group(1))
        d = int(m.group(2))
        if d <= 0 or d > 20 or n > 40:
            continue
        k = int(m.group(3).replace(" ", "")) if m.group(3) else 0
        total += max(1.0, n * (d + 1) / 2.0 + k)
    if total > 0.0:
        return total
    # Flat integer fallback
    m = re.search(r"\b(\d+)\b", cleaned)
    return float(m.group(1)) if m else 0.0


_BLUDGEONING_TOKENS = (
    "rock", "boulder", "stone", "sling", "slam", "tail", "mace", "club", "hammer",
    "flail", "hoof", "tentacle", "fist", "wing", "morningstar", "staff", "unarmed",
    "gauntlet", "cestus", "sap",
)
_PIERCING_TOKENS = (
    "bite", "gore", "sting", "spear", "arrow", "bow", "dagger", "rapier", "horn",
    "tusk", "javelin", "short sword", "shortsword", "bolt", "lance", "trident",
    "dart", "pick", "crossbow", "longbow", "shortbow",
)
_SLASHING_TOKENS = (
    "sword", "axe", "claw", "talon", "glaive", "guisarme", "halberd", "scimitar",
    "falchion", "kukri", "scythe", "whip", "kama", "sickle", "glaive", "blade",
)


def _infer_dmg_type(name: str, dmg_blob: str) -> str:
    nl = (name or "").lower()
    if any(k in nl for k in _BLUDGEONING_TOKENS):
        return "bludgeoning"
    if any(k in nl for k in _PIERCING_TOKENS):
        return "piercing"
    if any(k in nl for k in _SLASHING_TOKENS):
        return "slashing"
    txt = f"{name} {dmg_blob}".lower()
    for e in ENERGY_TYPES:
        if re.search(rf"\b{e}\b", txt):
            return e
    if any(k in txt for k in _PIERCING_TOKENS):
        return "piercing"
    if any(k in txt for k in _BLUDGEONING_TOKENS):
        return "bludgeoning"
    return "slashing"


def _extract_materials(text: str, default_materials: FrozenSet[str] = frozenset(), is_ranged: bool = False) -> FrozenSet[str]:
    tl = text.lower()
    mats = set(default_materials)
    enh_m = re.search(r"(?:^|[\s,(])\+([1-6])\b", tl)
    enh_val = int(enh_m.group(1)) if enh_m else 0
    if enh_val >= 1 or "magic" in tl:
        mats.add("magic")
    # Official PF1e CRB DR enhancement hierarchy (+3 cold iron/silver, +4 adamantine, +5 alignment);
    # per Paizo FAQ, ranged launchers with mundane ammo only grant DR/magic (not material/alignment tiers).
    if not is_ranged:
        if enh_val >= 3:
            mats.update({"cold_iron", "silver"})
        if enh_val >= 4:
            mats.add("adamantine")
        if enh_val >= 5:
            mats.update({"good", "evil", "lawful", "chaotic"})
    if "cold iron" in tl:
        mats.add("cold_iron")
    if "silver" in tl or "alchemical silver" in tl:
        mats.add("silver")
    if "adamantine" in tl:
        mats.add("adamantine")
    if "ghost touch" in tl:
        mats.add("ghost_touch")
    if "good" in tl or "holy" in tl:
        mats.add("good")
    if "evil" in tl or "unholy" in tl:
        mats.add("evil")
    return frozenset(mats)


def parse_attack_line(
    text: str,
    is_ranged: bool = False,
    default_materials: FrozenSet[str] = frozenset(),
) -> Tuple[Tuple[AttackSpec, ...], Optional[AttackSpec]]:
    """Parses PF1e Melee/Ranged attack strings into exact AttackSpec full-attack routines."""
    if not text or str(text).strip() in ("", "NULL", "-"):
        return (), None
    s = str(text).replace("\n", " ")
    # Split 'or' alternatives and pick the routine with highest expected DPR proxy
    alts = re.split(r"\bor\b", s, flags=re.IGNORECASE)
    best_routine: List[AttackSpec] = []
    best_score = -1.0

    for alt in alts:
        # Split comma-separated clauses outside parentheses
        clauses: List[str] = []
        depth = 0
        buf: List[str] = []
        for ch in alt:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            if ch == "," and depth == 0:
                clauses.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        if buf:
            clauses.append("".join(buf).strip())

        routine: List[AttackSpec] = []
        for clause in clauses:
            if not clause:
                continue
            # Match: [count] name (+atk[/+atk2...]) [touch] (dmg_blob)
            m = re.search(
                r"^(?:(\d+)\s+)?([A-Za-z0-9\"'+\-\s]+?)\s+([+-]\d+(?:/[+-]\d+)*)\s*(touch|ranged touch|melee touch)?\s*\(([^)]+)\)",
                clause.strip(),
                re.IGNORECASE,
            )
            if not m:
                continue
            count = int(m.group(1)) if m.group(1) else 1
            count = min(max(count, 1), 6)
            wname = m.group(2).strip().strip('"').strip("'")
            atks_raw = m.group(3)
            touch_flag = bool(m.group(4)) or ("touch" in clause.lower())
            dmg_blob = m.group(5)

            dmg_parts = re.split(r"\bplus\b", dmg_blob, maxsplit=1, flags=re.IGNORECASE)
            primary_blob = dmg_parts[0].strip()
            secondary_blob = dmg_parts[1].strip() if len(dmg_parts) > 1 else ""
            bonus_dice_dmg = 0.0
            if secondary_blob and any(re.search(rf"\b{e}\b", secondary_blob.lower()) for e in ENERGY_TYPES):
                dmg = avg_dice(primary_blob)
                bonus_dice_dmg = avg_dice(secondary_blob)
            else:
                dmg = avg_dice(dmg_blob)
            if dmg <= 0.0:
                dmg = 3.5
            dtype = _infer_dmg_type(wname, dmg_blob)
            mats = _extract_materials(f"{wname} {dmg_blob}", default_materials, is_ranged=is_ranged)
            has_grab = "grab" in dmg_blob.lower()
            has_trip = "trip" in dmg_blob.lower()
            crit_m = 3.0 if ("x3" in dmg_blob.lower() or "×3" in dmg_blob.lower()) else 2.0

            atk_bonuses = [int(x) for x in re.findall(r"[+-]\d+", atks_raw)]
            for atk_b in atk_bonuses:
                for _ in range(count):
                    routine.append(
                        AttackSpec(
                            name=wname,
                            atk=atk_b,
                            dmg=round(dmg, 2),
                            dmg_type=dtype,
                            materials=mats,
                            is_touch=touch_flag,
                            is_spell=False,
                            has_grab=has_grab,
                            has_trip=has_trip,
                            crit_mult=crit_m,
                            bonus_dice_dmg=round(bonus_dice_dmg, 2),
                        )
                    )

        if routine:
            # Rank alternatives by rough expected damage vs AC 18
            score = sum(
                max(0.05, min(0.95, (21 - ((12 if a.is_touch else 18) - a.atk)) / 20.0)) * a.dmg
                for a in routine
            )
            if score > best_score:
                best_score = score
                best_routine = routine

    if not best_routine:
        return (), None
    single = max(best_routine, key=lambda a: (a.atk + (4 if a.is_touch else 0)) * 0.6 + a.dmg)
    return tuple(best_routine), single


def parse_breath_weapon(
    special_attacks: str,
    special_abilities: str,
    cr: float,
) -> Tuple[AoESpec, ...]:
    """Parses exact PF1e breath weapons (shape, length, dice average, energy type, DC)."""
    blob = f"{special_attacks or ''} ; {special_abilities or ''}"
    bl = blob.lower()
    if "breath weapon" not in bl and "whirlwind blast" not in bl:
        return ()

    aoes: List[AoESpec] = []
    # Match breath weapon (...)
    for m in re.finditer(r"breath weapon\s*\(([^)]+)\)", blob, re.IGNORECASE):
        inner = m.group(1)
        il = inner.lower()
        shape = "line" if "line" in il else ("cone" if "cone" in il else "burst")
        ft_m = re.search(r"(\d+)\s*-?\s*(?:ft\.?|foot)", il)
        length_sq = max(3, int(ft_m.group(1)) // 5) if ft_m else (12 if shape == "line" else 6)
        dc_m = re.search(r"dc\s*(\d+)", il)
        dc = int(dc_m.group(1)) if dc_m else int(10 + max(1, round(cr)))
        dmg = avg_dice(inner)
        if dmg < 3.0:
            # Check SpecialAbilities narrative for dice if SpecialAttacks omitted it
            sa_m = re.search(r"breath weapon.{0,180}?(\d+d\d+(?:\s*[+-]\s*\d+)?)", blob, re.IGNORECASE)
            dmg = avg_dice(sa_m.group(1)) if sa_m else 0.0
        if dmg < 3.0:
            continue
        dtype = "fire"
        for e in ENERGY_TYPES:
            if e in il:
                dtype = e
                break
        save_type = "fort" if "fort" in il else ("will" if "will" in il else "ref")
        aoes.append(
            AoESpec(
                name=f"Breath Weapon ({dtype})",
                shape=shape,
                radius_sq=length_sq,
                range_sq=0 if shape in ("line", "cone") else 12,
                dmg=round(dmg, 2),
                dmg_type=dtype,
                dc=dc,
                save_type=save_type,
                half_on_save=True,
                is_spell=False,
                subject_to_sr=False,
                uses=-1,
                cooldown=3,
                spell_level=0,
            )
        )
        break  # Primary breath weapon

    # Special named line/cone blasts (e.g. Bralani Azata Whirlwind Blast)
    if not aoes and "whirlwind blast" in bl:
        wb_m = re.search(r"whirlwind blast.{0,220}", blob, re.IGNORECASE)
        if wb_m:
            seg = wb_m.group(0)
            dmg = avg_dice(seg)
            dc_m = re.search(r"dc\s*(\d+)", seg, re.IGNORECASE)
            ft_m = re.search(r"(\d+)\s*-?\s*(?:ft\.?|foot)", seg, re.IGNORECASE)
            if dmg >= 3.0:
                aoes.append(
                    AoESpec(
                        name="Whirlwind Blast",
                        shape="line",
                        radius_sq=max(4, int(ft_m.group(1)) // 5) if ft_m else 4,
                        range_sq=0,
                        dmg=round(dmg, 2),
                        dmg_type="force",
                        dc=int(dc_m.group(1)) if dc_m else int(11 + cr),
                        save_type="ref",
                        half_on_save=True,
                        is_spell=False,
                        subject_to_sr=False,
                        uses=-1,
                        cooldown=2,
                        spell_level=0,
                    )
                )
    return tuple(aoes)


def _extract_spell_dc(text: str, spell_name: str, default_dc: int) -> int:
    pat = re.escape(spell_name) + r"[^,;.\n]{0,30}?\(\s*dc\s*(\d+)"
    m = re.search(pat, text, re.IGNORECASE)
    return int(m.group(1)) if m else default_dc


def _extract_cl(sla_text: str, spells_text: str, cr: float) -> int:
    for txt in (spells_text, sla_text):
        m = re.search(r"CL\s*(\d+)", str(txt or ""), re.IGNORECASE)
        if m:
            return int(m.group(1))
    return max(1, int(round(cr)))


def parse_spell_catalog(
    sla_text: str,
    spells_text: str,
    cr: float,
    cl_override: int = 0,
) -> Tuple[
    Tuple[AoESpec, ...],
    Tuple[ControlSpec, ...],
    Tuple[HealSpec, ...],
    Tuple[BuffSpec, ...],
    Tuple[TerrainSpec, ...],
]:
    """Parses real PF1e spells and SLAs into structured AoE, Control, Heal, Buff, and Terrain specs."""
    combined = f"{sla_text or ''}\n{spells_text or ''}"
    cl_low = combined.lower()
    if not cl_low.strip():
        return (), (), (), (), ()

    cl = cl_override if cl_override > 0 else _extract_cl(sla_text, spells_text, cr)
    base_mod = max(1, int(round(cr / 2.5)))

    aoes: List[AoESpec] = []
    ctrls: List[ControlSpec] = []
    heals: List[HealSpec] = []
    buffs: List[BuffSpec] = []
    terrains: List[TerrainSpec] = []

    def has_sp(name: str) -> bool:
        return re.search(r"\b" + re.escape(name) + r"\b", cl_low) is not None

    # --- AoE Spells ---
    aoe_defs = [
        ("fireball", "Fireball", "burst", 2, 20, min(10, cl) * 3.5, "fire", "ref", 3, 2),
        ("lightning bolt", "Lightning Bolt", "line", 12, 0, min(10, cl) * 3.5, "electricity", "ref", 3, 2),
        ("cone of cold", "Cone of Cold", "cone", 6, 0, min(15, cl) * 3.5, "cold", "ref", 5, 1),
        ("burning hands", "Burning Hands", "cone", 3, 0, min(5, cl) * 3.5, "fire", "ref", 1, 2),
        ("flame strike", "Flame Strike", "burst", 2, 20, min(15, cl) * 3.5, "fire", "ref", 5, 1),
        ("ice storm", "Ice Storm", "burst", 3, 20, 17.5, "cold", "ref", 4, 1),
        ("sound burst", "Sound Burst", "burst", 2, 10, 9.0, "sonic", "fort", 2, 2),
        ("holy smite", "Holy Smite", "burst", 3, 20, min(5, max(2, cl // 2)) * 4.5, "force", "will", 4, 1),
        ("unholy blight", "Unholy Blight", "burst", 3, 20, min(5, max(2, cl // 2)) * 4.5, "force", "will", 4, 1),
        ("call lightning", "Call Lightning", "burst", 1, 20, 10.5, "electricity", "ref", 3, 2),
        ("chain lightning", "Chain Lightning", "burst", 3, 20, min(15, cl) * 3.5, "electricity", "ref", 6, 1),
        ("acid fog", "Acid Fog", "burst", 2, 16, 7.0, "acid", "ref", 6, 1),
    ]
    for key, label, shape, rad, rng_sq, dmg, dtype, sv, slv, uses in aoe_defs:
        if has_sp(key):
            dc = _extract_spell_dc(combined, key, 10 + slv + base_mod)
            aoes.append(
                AoESpec(
                    name=label, shape=shape, radius_sq=rad, range_sq=rng_sq,
                    dmg=round(dmg, 2), dmg_type=dtype, dc=dc, save_type=sv,
                    half_on_save=True, is_spell=True, subject_to_sr=True,
                    uses=uses, cooldown=0, spell_level=slv,
                )
            )

    # --- Control Spells ---
    ctrl_defs = [
        ("dominate person", "Dominate Person", 12, "will", "paralyzed", 2, True, 5, 2),
        ("charm monster", "Charm Monster", 12, "will", "staggered", 2, True, 4, 2),
        ("hold monster", "Hold Monster", 12, "will", "paralyzed", 2, True, 5, 1),
        ("hold person", "Hold Person", 12, "will", "paralyzed", 2, True, 2, 2),
        ("confusion", "Confusion", 14, "will", "staggered", 2, True, 4, 1),
        ("slow", "Slow", 12, "will", "staggered", 2, False, 3, 1),
        ("fear", "Fear", 8, "will", "frightened", 2, True, 4, 1),
        ("cause fear", "Cause Fear", 8, "will", "frightened", 2, True, 1, 1),
        ("blindness", "Blindness", 12, "fort", "blinded", 3, False, 2, 1),
        ("glitterdust", "Glitterdust", 12, "will", "blinded", 2, False, 2, 1),
        ("color spray", "Color Spray", 4, "will", "staggered", 2, True, 1, 2),
        ("deep slumber", "Deep Slumber", 12, "will", "paralyzed", 2, True, 3, 1),
        ("suggestion", "Suggestion", 10, "will", "staggered", 2, True, 3, 1),
        ("charm person", "Charm Person", 10, "will", "staggered", 2, True, 1, 1),
        ("stinking cloud", "Stinking Cloud", 14, "fort", "staggered", 2, False, 3, 1),
        ("ray of enfeeblement", "Ray of Enfeeblement", 8, "fort", "staggered", 2, False, 1, 1),
    ]
    for key, label, rng_sq, sv, eff, dur, mind_aff, slv, uses in ctrl_defs:
        if has_sp(key) and len(ctrls) < 3:
            dc = _extract_spell_dc(combined, key, 10 + slv + base_mod)
            ctrls.append(
                ControlSpec(
                    name=label, range_sq=rng_sq, dc=dc, save_type=sv,
                    effect=eff, duration=dur, is_spell=True, subject_to_sr=True,
                    is_mind_affecting=mind_aff, uses=uses, spell_level=slv,
                )
            )
    # Dispel Magic / Greater Dispel Magic (CRB p. 272: CL check 1d20 + CL >= 11 + buff CL, no SR)
    if has_sp("greater dispel magic"):
        ctrls.append(
            ControlSpec(
                name="Greater Dispel Magic", range_sq=20, dc=0, save_type="none",
                effect="dispel", duration=0, is_spell=True, subject_to_sr=False,
                is_mind_affecting=False, uses=1, spell_level=6,
            )
        )
    elif has_sp("dispel magic"):
        ctrls.append(
            ControlSpec(
                name="Dispel Magic", range_sq=20, dc=0, save_type="none",
                effect="dispel", duration=0, is_spell=True, subject_to_sr=False,
                is_mind_affecting=False, uses=1, spell_level=3,
            )
        )

    # --- Heal Spells ---
    heal_defs = [
        ("heal", "Heal", 1, min(150.0, 10.0 * cl), False, 0, 1),
        ("cure critical wounds", "Cure Critical Wounds", 1, 18.0 + min(20, cl), False, 0, 2),
        ("cure serious wounds", "Cure Serious Wounds", 1, 13.5 + min(15, cl), False, 0, 2),
        ("cure moderate wounds", "Cure Moderate Wounds", 1, 9.0 + min(10, cl), False, 0, 2),
        ("cure light wounds", "Cure Light Wounds", 1, 4.5 + min(5, cl), False, 0, 2),
        ("channel positive energy", "Channel Positive Energy", 6, ((cl + 1) // 2) * 3.5, True, 6, 3),
    ]
    for key, label, rng_sq, avg_h, is_aoe, rad, uses in heal_defs:
        if has_sp(key) and len(heals) < 2:
            heals.append(
                HealSpec(name=label, range_sq=rng_sq, heal_avg=round(avg_h, 2),
                         is_aoe_allies=is_aoe, radius_sq=rad, uses=uses)
            )

    # --- Buff Spells ---
    buff_defs = [
        ("haste", "Haste", "allies", 1, 1, 1, True, 0.0, 6, 1, 3),
        ("displacement", "Displacement", "self", 0, 0, 0, False, 0.50, 5, 1, 3),
        ("greater invisibility", "Greater Invisibility", "self", 0, 0, 0, False, 0.50, 5, 1, 4),
        ("invisibility", "Invisibility", "self", 0, 0, 0, False, 0.40, 3, 1, 2),
        ("mirror image", "Mirror Image", "self", 0, 0, 0, False, 0.35, 5, 1, 2),
        ("blur", "Blur", "self", 0, 0, 0, False, 0.20, 6, 1, 2),
        ("shield", "Shield", "self", 4, 0, 0, False, 0.0, 6, 1, 1),
        ("barkskin", "Barkskin", "self", 3, 0, 0, False, 0.0, 6, 1, 2),
        ("shield of faith", "Shield of Faith", "self", 2, 2, 0, False, 0.0, 6, 1, 1),
        ("bless", "Bless", "allies", 0, 0, 1, False, 0.0, 6, 1, 1),
        ("heroism", "Heroism", "self", 0, 0, 2, False, 0.0, 6, 1, 3),
    ]
    for key, label, scope, acb, tacb, atkb, ext, conc, dur, uses, slv in buff_defs:
        if has_sp(key) and len(buffs) < 2:
            # Skip 'shield' false match inside 'shield of faith' or 'fire shield'
            if key == "shield" and ("shield of faith" in cl_low or "fire shield" in cl_low):
                if not re.search(r"\bshield\s*(?:[,;(\n]|$)", cl_low):
                    continue
            m_imgs = 4 if key == "mirror image" else 0
            eff_conc = 0.0 if key == "mirror image" else conc
            buffs.append(
                BuffSpec(
                    name=label, target_scope=scope, ac_bonus=acb, touch_ac_bonus=tacb,
                    atk_bonus=atkb, extra_attack=ext, concealment=eff_conc,
                    mirror_images=m_imgs, duration=dur, uses=uses, spell_level=slv,
                    duration_minutes=infer_buff_duration_minutes(label, cl, dur),
                )
            )

    # --- Terrain Spells ---
    terrain_defs = [
        ("web", "Web", "burst", 2, 12, True, 0.0, False, False, 2, 1),
        ("grease", "Grease", "burst", 1, 8, True, 0.0, False, False, 1, 1),
        ("obscuring mist", "Obscuring Mist", "burst", 2, 6, False, 0.50, False, False, 1, 1),
        ("fog cloud", "Fog Cloud", "burst", 2, 12, False, 0.50, False, False, 2, 1),
        ("wall of stone", "Wall of Stone", "wall", 1, 12, False, 0.0, True, True, 5, 1),
        ("wall of ice", "Wall of Ice", "wall", 1, 12, False, 0.0, True, True, 4, 1),
        ("wind wall", "Wind Wall", "wall", 1, 12, False, 0.20, False, False, 3, 1),
    ]
    for key, label, shape, rad, rng_sq, diff, conc, bmove, blos, slv, uses in terrain_defs:
        if has_sp(key) and len(terrains) < 2:
            dc = _extract_spell_dc(combined, key, 10 + slv + base_mod)
            terrains.append(
                TerrainSpec(
                    name=label, shape=shape, radius_sq=rad, range_sq=rng_sq,
                    difficult=diff, concealment=conc, blocks_move=bmove, blocks_los=blos,
                    dc=dc, save_type="ref", duration=4, uses=uses, spell_level=slv,
                )
            )

    return tuple(aoes), tuple(ctrls), tuple(heals), tuple(buffs), tuple(terrains)


def _parse_abilities(ab_str: str) -> Dict[str, Optional[int]]:
    out: Dict[str, Optional[int]] = {"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10}
    if not ab_str:
        return out
    for k in out:
        m = re.search(rf"\b{k}\s+(\d+|-|—)", str(ab_str), re.IGNORECASE)
        if m:
            val = m.group(1)
            out[k] = None if val in ("-", "—") else int(val)
    return out


def parse_defenses(row: Dict[str, Any], ctype: str, abilities: Dict[str, Optional[int]]) -> Dict[str, Any]:
    """Parses DR + bypass, SR, Spell Immunity, Energy Immune/Resist, Precision/Mind Immunity, Regen, Combat Reflexes, Morale."""
    dr_str = str(row.get("DR") or "")
    dr_amt = 0
    dr_bypass: Set[str] = set()
    dr_bypass_all = False
    m_dr = re.search(r"(\d+)\s*/\s*([^,;]+)", dr_str)
    if m_dr:
        dr_amt = int(m_dr.group(1))
        byp_raw = m_dr.group(2).lower()
        dr_bypass_all = bool(re.search(r"\band\b", byp_raw))
        for tok, norm in (
            ("cold iron", "cold_iron"),
            ("silver", "silver"),
            ("adamantine", "adamantine"),
            ("magic", "magic"),
            ("good", "good"),
            ("evil", "evil"),
            ("lawful", "lawful"),
            ("chaotic", "chaotic"),
            ("bludgeoning", "bludgeoning"),
            ("piercing", "piercing"),
            ("slashing", "slashing"),
        ):
            if tok in byp_raw:
                dr_bypass.add(norm)

    sr = _parse_int(row.get("SR"), 0)
    imm_str = str(row.get("Immune") or "").lower()
    res_str = str(row.get("Resist") or "").lower()
    def_str = str(row.get("DefensiveAbilities") or "").lower()
    sa_str = str(row.get("SpecialAbilities") or "").lower()
    hp_mods = str(row.get("HP_Mods") or "").lower()
    feats_str = str(row.get("Feats") or "").lower()

    spell_immune = (
        bool(re.search(r"\bmagic\b", imm_str))
        or "immunity to magic" in def_str
        or "immunity to magic" in sa_str
    )

    energy_immune = frozenset(e for e in ENERGY_TYPES if re.search(rf"\b{e}\b", imm_str))
    energy_resist_list: List[Tuple[str, int]] = []
    for e in ENERGY_TYPES:
        m_r = re.search(rf"\b{e}\s+(\d+)", res_str)
        if m_r:
            energy_resist_list.append((e, int(m_r.group(1))))

    sub = str(row.get("SubType") or "").lower()
    is_incorporeal = ("incorporeal" in sub) or ("incorporeal" in def_str)
    precision_immune = (
        ctype in ("ooze",)
        or "elemental" in sub
        or "swarm" in sub
        or is_incorporeal
        or "ooze traits" in imm_str
        or "elemental traits" in imm_str
        or "critical hits" in imm_str
        or "precision" in imm_str
    )

    int_val = abilities.get("int")
    is_mindless = (int_val is None) or (int_val <= 0)
    mind_immune = (
        is_mindless
        or ctype in ("construct", "ooze", "plant", "undead", "vermin")
        or "mind-affecting" in imm_str
        or "ooze traits" in imm_str
        or "undead traits" in imm_str
        or "construct traits" in imm_str
    )

    # Fast healing & Regeneration
    fast_heal = 0
    m_fh = re.search(r"fast healing\s+(\d+)", hp_mods)
    if m_fh:
        fast_heal = int(m_fh.group(1))
    regen_amount = 0
    regen_suppress: Set[str] = set()
    m_rg = re.search(r"regeneration\s+(\d+)(?:\s*\(([^)]+)\))?", hp_mods)
    if m_rg:
        regen_amount = int(m_rg.group(1))
        sup_raw = (m_rg.group(2) or "").lower()
        for e in ENERGY_TYPES:
            if e in sup_raw:
                regen_suppress.add(e)
        for mat in ("silver", "cold iron", "adamantine", "good", "evil"):
            if mat in sup_raw:
                regen_suppress.add(mat.replace(" ", "_"))

    dex_val = abilities.get("dex") or 10
    dex_mod = (dex_val - 10) // 2
    aoos_per_round = (1 + max(0, dex_mod)) if "combat reflexes" in feats_str else 1

    # Morale threshold: mindless/undead/constructs/oozes fight to death; animals & humanoids retreat when losing
    if is_mindless or ctype in ("construct", "undead", "ooze", "vermin"):
        morale = 0.0
    elif ctype == "animal":
        morale = 0.30
    elif ctype in ("humanoid", "fey", "monstrous humanoid"):
        morale = 0.22
    else:
        morale = 0.15

    condition_immunities: Set[str] = set()
    imm_src = f"{imm_str} {def_str} {sa_str}"
    for tok, norm in (
        ("poison", "poison"),
        ("disease", "disease"),
        ("paralysis", "paralysis"),
        ("paralyzed", "paralyzed"),
        ("mind-affecting", "mind_affecting"),
        ("fear", "fear"),
        ("sleep", "sleep"),
        ("stun", "stunned"),
        ("bleed", "bleed"),
        ("death", "death"),
        ("energy drain", "energy_drain"),
        ("negative level", "negative_levels"),
        ("nonlethal", "nonlethal"),
        ("ability damage", "ability_damage"),
        ("ability drain", "ability_drain"),
    ):
        if re.search(rf"\b{re.escape(tok)}\b", imm_src):
            condition_immunities.add(norm)
    if "paralysis" in condition_immunities:
        condition_immunities.add("paralyzed")
    if "energy_drain" in condition_immunities or "negative_levels" in condition_immunities:
        condition_immunities.update({"energy_drain", "negative_level", "negative_levels"})
    if ctype in ("undead", "construct") or "undead traits" in imm_str or "construct traits" in imm_str:
        condition_immunities.update({
            "mind_affecting", "bleed", "death", "disease", "paralysis", "paralyzed",
            "poison", "sleep", "stun", "stunned", "nonlethal", "energy_drain",
            "negative_level", "negative_levels", "ability_damage", "ability_drain",
            "fatigued", "exhausted", "nauseated", "sickened",
        })
    elif ctype == "ooze" or "ooze traits" in imm_str:
        condition_immunities.update({
            "mind_affecting", "paralysis", "paralyzed", "poison", "sleep", "stun", "stunned",
        })

    return {
        "dr_amount": dr_amt,
        "dr_bypass": frozenset(dr_bypass),
        "dr_bypass_all": dr_bypass_all,
        "condition_immunities": frozenset(condition_immunities),
        "sr": sr,
        "spell_immune": spell_immune,
        "energy_immune": energy_immune,
        "energy_resist": tuple(energy_resist_list),
        "precision_immune": precision_immune,
        "mind_immune": mind_immune,
        "is_incorporeal": is_incorporeal,
        "fast_heal": fast_heal,
        "regen_amount": regen_amount,
        "regen_suppress": frozenset(regen_suppress),
        "aoos_per_round": aoos_per_round,
        "morale_retreat_hp": morale,
        "is_mindless": is_mindless,
    }


def _infer_appearance(
    name: str,
    size: str,
    footprint: int,
    ctype: str,
    fly_sq: int,
    melee_text: str,
    ranged_text: str,
    ac_mods: str,
    is_incorporeal: bool,
    spell_immune: bool,
    has_spells: bool,
) -> VisibleAppearance:
    """Builds honest Round-1 VisibleAppearance strictly from visible silhouette, armor, and held weapons."""
    sil = ctype if ctype in ("humanoid", "dragon", "ooze", "aberration", "undead", "construct", "outsider", "fey") else "beast"
    acl = (ac_mods or "").lower()
    ml = (melee_text or "").lower()
    rl = (ranged_text or "").lower()

    # Armor visual
    if ctype == "ooze":
        armor_vis = "amorphous"
    elif is_incorporeal or ("will-o'-wisp" in name.lower()):
        armor_vis = "incorporeal"
    elif any(k in acl for k in ("+6 armor", "+7 armor", "+8 armor", "+9 armor", "+10 armor", "plate", "breastplate", "chainmail")):
        armor_vis = "heavy_armor"
    elif "armor" in acl and "mage armor" not in acl:
        armor_vis = "light_armor"
    elif "natural" in acl and ctype not in ("humanoid",):
        armor_vis = "natural_scales"
    elif has_spells and ctype in ("humanoid", "fey"):
        armor_vis = "robes"
    else:
        armor_vis = "none"

    # Weapon visual
    if "bow" in rl or "crossbow" in rl or "sling" in rl:
        weapon_vis = "bow_ranged"
    elif any(k in ml for k in ("greatsword", "greataxe", "halberd", "glaive", "earth breaker", "heavy flail")):
        weapon_vis = "two_handed_melee"
    elif "shield" in acl and any(k in ml for k in ("sword", "mace", "axe", "morningstar", "hammer", "spear", "scimitar")):
        weapon_vis = "shield_melee"
    elif any(k in ml for k in ("2 daggers", "2 short swords", "2 shortswords", "kukri")):
        weapon_vis = "dual_light"
    elif any(k in ml for k in ("sword", "scimitar", "mace", "axe", "spear", "trident", "morningstar", "club")):
        weapon_vis = "two_handed_melee"
    elif "tentacle" in ml:
        weapon_vis = "tentacles"
    elif any(k in ml for k in ("claw", "bite", "talon", "gore", "tail", "wing", "slam", "hoof")):
        weapon_vis = "natural_claws"
    elif has_spells:
        weapon_vis = "staff_focus"
    else:
        weapon_vis = "none"

    # Visible wings (exclude incorporeal wisps, oozes, and magical levitators)
    has_wings = (fly_sq > 0) and (ctype in ("dragon", "animal", "magical beast", "fey", "outsider", "monstrous humanoid")) and (not is_incorporeal) and ("wisp" not in name.lower())
    return VisibleAppearance(
        size=size,
        footprint=footprint,
        ctype_silhouette=sil,
        armor_class_visual=armor_vis,
        weapon_visual=weapon_vis,
        has_visible_wings=has_wings,
    )


def _int_to_tier(int_val: Optional[int]) -> int:
    if int_val is None or int_val <= 0:
        return 0
    if int_val <= 2:
        return 1
    if int_val <= 7:
        return 2
    if int_val <= 11:
        return 3
    if int_val <= 15:
        return 4
    return 5


def _default_archetype_weights(
    aoes: Tuple[AoESpec, ...],
    ctrls: Tuple[ControlSpec, ...],
    ranged_single: Optional[AttackSpec],
    fly_sq: int,
    reach_sq: int,
    has_grab: bool,
    has_pounce: bool,
    is_mindless: bool,
) -> Tuple[int, Tuple[float, ...]]:
    """Fallback 6-archetype simplex weights for creatures outside the Bestiary 1-4 AA matrix."""
    w = [0.05, 0.05, 0.05, 0.05, 0.05, 0.05]
    if is_mindless:
        w[5] += 0.70
    if aoes or ctrls:
        w[0] += 0.55
    if reach_sq >= 2 or has_grab:
        w[1] += 0.50
    if fly_sq >= 10:
        w[2] += 0.55
    if ranged_single is not None:
        w[3] += 0.50
    if has_pounce:
        w[4] += 0.50
    if max(w) <= 0.06:
        w[1] += 0.65
    s = sum(w)
    wn = tuple(round(x / s, 4) for x in w)
    dom = int(max(range(6), key=lambda i: wn[i]))
    return dom, wn


# ============================================================================
# 2. Bestiary DB Loader & Name Lookup
# ============================================================================

def load_bestiary_v2(
    db_path: str = "data/bestiaryDB.json",
    summary_path: str = "out/analysis_summary.json",
) -> Dict[str, CreatureV2]:
    """Ingests all creatures from bestiaryDB.json with exact PF1e combat parsing."""
    with open(db_path, "r", encoding="utf-8") as f:
        raw_db: Dict[str, Dict[str, Any]] = json.load(f)

    aa_lookup: Dict[str, Tuple[int, Tuple[float, ...]]] = {}
    if os.path.exists(summary_path):
        with open(summary_path, "r", encoding="utf-8") as f:
            summ = json.load(f)
        for rec in summ.get("creatures", []):
            nm = rec.get("name")
            aw = rec.get("arch_w")
            da = rec.get("dom_arch")
            if nm and isinstance(aw, list) and len(aw) == 6:
                aa_lookup[nm] = (int(da), tuple(float(x) for x in aw))

    out: Dict[str, CreatureV2] = {}
    for name, row in raw_db.items():
        cr = _parse_cr(row.get("CR"))
        ctype = str(row.get("Type") or "humanoid").strip().lower()
        size = str(row.get("Size") or "Medium").strip()
        if size not in SIZE_FOOTPRINT:
            size = "Medium"
        footprint = SIZE_FOOTPRINT[size]

        hp = max(1, _parse_int(row.get("HP"), 10))
        ac_raw = str(row.get("AC") or "10")
        ac = _parse_int(ac_raw, 10)
        m_touch = re.search(r"touch\s*(\d+)", ac_raw, re.IGNORECASE)
        touch_ac = int(m_touch.group(1)) if m_touch else min(ac, 10)

        fort = _parse_int(row.get("Fort"), 0)
        ref = _parse_int(row.get("Ref"), 0)
        will = _parse_int(row.get("Will"), 0)
        cmd = _parse_int(row.get("CMD"), 10 + int(cr))
        init_mod = _parse_int(row.get("Init"), 0)

        # Speed parsing
        spd_str = str(row.get("Speed") or "30 ft.")
        m_land = re.match(r"\s*(\d+)\s*ft", spd_str, re.IGNORECASE)
        land_sq = max(0, int(m_land.group(1)) // 5) if m_land else 0
        m_fly = re.search(r"fly\s+(\d+)\s*ft", spd_str, re.IGNORECASE)
        fly_sq = max(0, int(m_fly.group(1)) // 5) if m_fly else 0
        if land_sq == 0 and fly_sq == 0:
            land_sq = 6

        reach_ft = _parse_int(row.get("Reach"), 5)
        reach_sq = max(1, reach_ft // 5)

        abilities = _parse_abilities(str(row.get("AbilityScores") or ""))
        defs = parse_defenses(row, ctype, abilities)

        melee_text = str(row.get("Melee") or "")
        ranged_text = str(row.get("Ranged") or "")
        sa_text = str(row.get("SpecialAttacks") or "")
        sabi_text = str(row.get("SpecialAbilities") or "")
        sla_text = str(row.get("SpellLikeAbilities") or "")
        sp_text = f"{row.get('SpellsKnown') or ''} {row.get('SpellsPrepared') or ''}"

        melee_full, melee_single = parse_attack_line(melee_text, is_ranged=False)
        ranged_full, ranged_single = parse_attack_line(ranged_text, is_ranged=True)
        ranged_range_sq = 12 if ranged_single is not None else 0
        if ranged_single is not None and ("rock" in ranged_single.name.lower() or "rock throwing" in sa_text.lower()):
            m_rock_rng = re.search(r"rock\s+throwing\s*\((\d+)\s*-?\s*(?:ft\.?|foot)", sa_text, re.IGNORECASE)
            if not m_rock_rng:
                m_rock_rng = re.search(r"rock\s+throwing\s*\((\d+)\s*-?\s*(?:ft\.?|foot)", sabi_text, re.IGNORECASE)
            if m_rock_rng:
                ranged_range_sq = max(12, int(m_rock_rng.group(1)) // 5)
            else:
                ranged_range_sq = max(ranged_range_sq, 24)

        breath_aoes = parse_breath_weapon(sa_text, sabi_text, cr)
        sp_aoes, ctrls, heals, buffs, terrains = parse_spell_catalog(sla_text, sp_text, cr)
        aoes = breath_aoes + sp_aoes

        # Add special-attack single-target web if present and no Web terrain spell yet
        if "web" in sa_text.lower() and not any(t.name == "Web" for t in terrains):
            dc_m = re.search(r"web[^;]*?dc\s*(\d+)", sa_text, re.IGNORECASE)
            wdc = int(dc_m.group(1)) if dc_m else int(12 + cr)
            terrains = terrains + (
                TerrainSpec(
                    name="Web", shape="burst", radius_sq=1, range_sq=8,
                    difficult=True, concealment=0.0, blocks_move=False, blocks_los=False,
                    dc=wdc, save_type="ref", duration=3, uses=2, spell_level=0,
                ),
            )

        has_pounce = "pounce" in sa_text.lower() or "pounce" in sabi_text.lower()
        has_grab = any(a.has_grab for a in melee_full) or "grab" in sa_text.lower()
        has_trip = any(a.has_trip for a in melee_full) or ("trip" in sa_text.lower())
        constrict_dmg = 0.0
        m_constrict = re.search(r"constrict\s*\(([^)]+)\)", sa_text, re.IGNORECASE)
        if m_constrict:
            constrict_dmg = round(avg_dice(m_constrict.group(1)), 2)
        elif "constrict" in sa_text.lower() and melee_single is not None:
            constrict_dmg = round(melee_single.dmg, 2)
        skills_str = str(row.get("Skills") or "")
        def _skill_mod(sname: str, fallback: int) -> int:
            m_sk = re.search(rf"\b{sname}\s*([+-]?\d+)", skills_str, re.IGNORECASE)
            return int(m_sk.group(1)) if m_sk else fallback
        dex_m = ((abilities.get("dex") or 10) - 10) // 2
        wis_m = ((abilities.get("wis") or 10) - 10) // 2
        acrobatics_mod = _skill_mod("Acrobatics", dex_m)
        stealth_mod = _skill_mod("Stealth", dex_m)
        perception_mod = _skill_mod("Perception", max(0, wis_m + int(cr // 2)))
        sneak_m = re.search(r"sneak attack\s*\+(\d+)d6", sa_text, re.IGNORECASE)
        sneak_dice = int(sneak_m.group(1)) if sneak_m else 0
        has_sneak = sneak_dice > 0

        # Ensure ranged spellcasters with no weapon get a basic touch ray if Scorching Ray / Magic Missile present
        if ranged_single is None and ("magic missile" in (sla_text + sp_text).lower() or "scorching ray" in (sla_text + sp_text).lower()):
            if "scorching ray" in (sla_text + sp_text).lower():
                ray = AttackSpec("Scorching Ray", atk=max(4, int(cr)), dmg=14.0, dmg_type="fire", is_touch=True, is_spell=True)
            else:
                ray = AttackSpec("Magic Missile", atk=max(10, int(cr) + 6), dmg=10.5, dmg_type="force", is_touch=True, is_spell=True)
            ranged_full = (ray,)
            ranged_single = ray
            ranged_range_sq = 12

        if name in aa_lookup:
            dom_arch, arch_w = aa_lookup[name]
        else:
            dom_arch, arch_w = _default_archetype_weights(
                aoes, ctrls, ranged_single, fly_sq, reach_sq, has_grab, has_pounce, defs["is_mindless"]
            )

        has_any_spells = bool(sp_aoes or ctrls or heals or buffs or terrains)
        appearance = _infer_appearance(
            name=name, size=size, footprint=footprint, ctype=ctype, fly_sq=fly_sq,
            melee_text=melee_text, ranged_text=ranged_text, ac_mods=str(row.get("AC_Mods") or ""),
            is_incorporeal=defs["is_incorporeal"], spell_immune=defs["spell_immune"],
            has_spells=has_any_spells,
        )

        # Knowledge bonuses for intelligent monsters (gives realistic monster Knowledge checks!)
        int_val = abilities.get("int")
        wis_val = abilities.get("wis")
        int_tier = _int_to_tier(int_val)
        int_mod = ((int_val - 10) // 2) if int_val is not None else -5
        k_bonuses: List[Tuple[str, int]] = []
        if int_val is not None and int_val >= 10:
            # Intelligent monsters have Knowledge (local) vs humanoids scaled modestly by INT/CR
            k_bonuses.append(("local", max(1, int_mod + int(cr // 2))))
            if has_any_spells:
                k_bonuses.append(("arcana", max(2, int_mod + int(cr))))

        tags: Set[str] = {ctype}
        if defs["regen_amount"] > 0:
            tags.add("regen")
        if defs["spell_immune"]:
            tags.add("spell_immune")
        if fly_sq > 0:
            tags.add("flyer")
        if has_sneak or "trip" in melee_text.lower() or ctype == "animal":
            tags.add("pack_flanker")
        for c_imm in defs["condition_immunities"]:
            tags.add(f"immune_{c_imm}")

        extra_creature_kwargs: Dict[str, Any] = {}
        if "condition_immunities" in CreatureV2.__dataclass_fields__:
            extra_creature_kwargs["condition_immunities"] = defs["condition_immunities"]
        if constrict_dmg > 0.0 and "constrict_dmg" in CreatureV2.__dataclass_fields__:
            extra_creature_kwargs["constrict_dmg"] = constrict_dmg

        out[name] = CreatureV2(
            name=name,
            cr=cr,
            ctype=ctype,
            size=size,
            footprint=footprint,
            hp=hp,
            ac=ac,
            touch_ac=touch_ac,
            fort=fort,
            ref=ref,
            will=will,
            cmd=cmd,
            init_mod=init_mod,
            land_sq=land_sq,
            fly_sq=fly_sq,
            reach_sq=reach_sq,
            melee_full=melee_full,
            melee_single=melee_single,
            ranged_full=ranged_full,
            ranged_single=ranged_single,
            ranged_range_sq=ranged_range_sq,
            aoes=aoes,
            controls=ctrls,
            heals=heals,
            buffs=buffs,
            terrains=terrains,
            dr_amount=defs["dr_amount"],
            dr_bypass=defs["dr_bypass"],
            dr_bypass_all=defs["dr_bypass_all"],
            energy_resist=defs["energy_resist"],
            energy_immune=defs["energy_immune"],
            sr=defs["sr"],
            spell_immune=defs["spell_immune"],
            precision_immune=defs["precision_immune"],
            mind_immune=defs["mind_immune"],
            is_incorporeal=defs["is_incorporeal"],
            fast_heal=defs["fast_heal"],
            regen_amount=defs["regen_amount"],
            regen_suppress=defs["regen_suppress"],
            has_pounce=has_pounce,
            has_grab=has_grab,
            has_trip=has_trip,
            has_sneak=has_sneak,
            sneak_dice=sneak_dice,
            aoos_per_round=defs["aoos_per_round"],
            acrobatics_mod=acrobatics_mod,
            stealth_mod=stealth_mod,
            perception_mod=perception_mod,
            int_val=int_val,
            wis_val=wis_val,
            int_tier=int_tier,
            is_mindless=defs["is_mindless"],
            knowledge_skill=TYPE_KNOWLEDGE_SKILL.get(ctype, "arcana"),
            knowledge_bonuses=tuple(k_bonuses),
            morale_retreat_hp=defs["morale_retreat_hp"],
            dom_arch=dom_arch,
            arch_w=arch_w,
            appearance=appearance,
            tags=frozenset(tags),
            **extra_creature_kwargs,
        )
    return out


def find_creature(bestiary: Dict[str, CreatureV2], query: str) -> CreatureV2:
    if query in bestiary:
        return bestiary[query]
    ql = query.lower()
    for k, v in bestiary.items():
        if k.lower() == ql:
            return v
    matches = [v for k, v in bestiary.items() if ql in k.lower()]
    if matches:
        return sorted(matches, key=lambda c: len(c.name))[0]
    raise KeyError(f"Creature not found: {query}")


# ============================================================================
# 3. Exact Level 6 Party v2 (Materials, Combat Reflexes, Heals, Buffs, Probes)
# ============================================================================

def build_lv6_party_v2() -> List[CreatureV2]:
    """Iconic Level 6 PF1e adventuring party with full spellbook, materials, and Knowledge skills."""
    # Fighter 6: +1 cold iron greatsword, Combat Reflexes (2 AoOs/round)
    f_sw1 = AttackSpec("+1 Cold Iron Greatsword", atk=11, dmg=15.0, dmg_type="slashing",
                       materials=frozenset({"magic", "cold_iron"}))
    f_sw2 = AttackSpec("+1 Cold Iron Greatsword (iter)", atk=6, dmg=15.0, dmg_type="slashing",
                       materials=frozenset({"magic", "cold_iron"}))
    f_jav = AttackSpec("Javelin", atk=7, dmg=7.5, dmg_type="piercing", materials=frozenset())
    fighter = CreatureV2(
        name="Fighter 6", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=58, ac=22, touch_ac=11, fort=7, ref=3, will=3, cmd=22, init_mod=2,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(f_sw1, f_sw2), melee_single=f_sw1,
        ranged_full=(f_jav,), ranged_single=f_jav, ranged_range_sq=6,
        aoos_per_round=2, acrobatics_mod=2, stealth_mod=-2, perception_mod=6, int_val=10, wis_val=12, int_tier=3,
        knowledge_skill="local", knowledge_bonuses=(("dungeoneering", 4),),
        morale_retreat_hp=0.0, dom_arch=1, arch_w=(0.0, 0.85, 0.0, 0.0, 0.15, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
        tags=frozenset({"pc", "fighter", "frontline"}),
    )

    # Rogue 6: dual +1 silver short swords, 3d6 Sneak Attack on every flanking hit
    r_sw1 = AttackSpec("+1 Silver Short Sword", atk=9, dmg=7.5, dmg_type="piercing",
                       materials=frozenset({"magic", "silver"}))
    r_sw2 = AttackSpec("+1 Short Sword (off)", atk=9, dmg=7.5, dmg_type="piercing",
                       materials=frozenset({"magic"}))
    r_bow = AttackSpec("+1 Shortbow", atk=9, dmg=6.5, dmg_type="piercing",
                       materials=frozenset({"magic"}))
    rogue = CreatureV2(
        name="Rogue 6", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=42, ac=18, touch_ac=14, fort=3, ref=9, will=3, cmd=18, init_mod=6,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(r_sw1, r_sw2), melee_single=r_sw1,
        ranged_full=(r_bow,), ranged_single=r_bow, ranged_range_sq=12,
        has_sneak=True, sneak_dice=3, aoos_per_round=1,
        acrobatics_mod=11, stealth_mod=12, perception_mod=9,
        int_val=12, wis_val=10, int_tier=4,
        knowledge_skill="local", knowledge_bonuses=(("local", 9), ("dungeoneering", 6)),
        morale_retreat_hp=0.0, dom_arch=4, arch_w=(0.0, 0.15, 0.0, 0.15, 0.70, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
        tags=frozenset({"pc", "rogue", "flanker"}),
    )

    # Cleric 6: heavy armor + shield, Cure Serious Wounds, Channel Positive Energy, Bless, Hold Person, Blindness
    c_mace = AttackSpec("+1 Morningstar", atk=7, dmg=8.5, dmg_type="bludgeoning",
                        materials=frozenset({"magic"}))
    cleric = CreatureV2(
        name="Cleric 6", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=48, ac=20, touch_ac=10, fort=7, ref=2, will=9, cmd=17, init_mod=0,
        land_sq=4, fly_sq=0, reach_sq=1,
        melee_full=(c_mace,), melee_single=c_mace,
        controls=(
            ControlSpec("Hold Person", range_sq=12, dc=16, save_type="will", effect="paralyzed",
                        duration=2, is_spell=True, subject_to_sr=True, is_mind_affecting=True, uses=1, spell_level=2),
            ControlSpec("Blindness", range_sq=12, dc=16, save_type="fort", effect="blinded",
                        duration=3, is_spell=True, subject_to_sr=True, is_mind_affecting=False, uses=1, spell_level=2),
        ),
        heals=(
            HealSpec("Cure Serious Wounds", range_sq=1, heal_avg=20.5, is_aoe_allies=False, radius_sq=0, uses=3),
            HealSpec("Channel Positive Energy", range_sq=6, heal_avg=10.5, is_aoe_allies=True, radius_sq=6, uses=4),
        ),
        buffs=(
            BuffSpec("Bless", target_scope="allies", atk_bonus=1, duration=6, uses=1, spell_level=1),
            BuffSpec("Shield of Faith", target_scope="self", ac_bonus=2, touch_ac_bonus=2, duration=6, uses=1, spell_level=1),
        ),
        aoos_per_round=1, acrobatics_mod=-2, stealth_mod=-3, perception_mod=8, int_val=10, wis_val=18, int_tier=3,
        knowledge_skill="local", knowledge_bonuses=(("religion", 11), ("planes", 9)),
        morale_retreat_hp=0.0, dom_arch=0, arch_w=(0.65, 0.25, 0.0, 0.0, 0.0, 0.10),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
        tags=frozenset({"pc", "cleric", "healer", "caster"}),
    )

    # Wizard 6: Fireball, Burning Hands, Acid Splash & Ray of Frost cantrips (probes!), Slow, Haste, Shield, Web, Obscuring Mist
    w_staff = AttackSpec("Quarterstaff", atk=3, dmg=3.5, dmg_type="bludgeoning")
    w_acid = AttackSpec("Acid Splash", atk=5, dmg=3.5, dmg_type="acid", is_touch=True, is_spell=True)
    w_frost = AttackSpec("Ray of Frost", atk=5, dmg=3.5, dmg_type="cold", is_touch=True, is_spell=True)
    wizard = CreatureV2(
        name="Wizard 6", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=34, ac=13, touch_ac=12, fort=3, ref=4, will=7, cmd=14, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(w_staff,), melee_single=w_staff,
        ranged_full=(w_acid, w_frost), ranged_single=w_acid, ranged_range_sq=10,
        aoes=(
            AoESpec("Fireball", shape="burst", radius_sq=2, range_sq=20, dmg=21.0, dmg_type="fire",
                    dc=17, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=3),
            AoESpec("Burning Hands", shape="cone", radius_sq=3, range_sq=0, dmg=17.5, dmg_type="fire",
                    dc=15, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=1, spell_level=1),
        ),
        controls=(
            ControlSpec("Slow", range_sq=12, dc=17, save_type="will", effect="staggered",
                        duration=2, is_spell=True, subject_to_sr=True, is_mind_affecting=False, uses=1, spell_level=3),
        ),
        buffs=(
            BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1,
                     extra_attack=True, duration=6, uses=1, spell_level=3),
            BuffSpec("Shield", target_scope="self", ac_bonus=4, touch_ac_bonus=0, duration=6, uses=2, spell_level=1),
        ),
        terrains=(
            TerrainSpec("Web", shape="burst", radius_sq=2, range_sq=12, difficult=True,
                        concealment=0.0, blocks_move=False, blocks_los=False, dc=16, save_type="ref", duration=4, uses=1, spell_level=2),
            TerrainSpec("Obscuring Mist", shape="burst", radius_sq=2, range_sq=6, difficult=False,
                        concealment=0.50, blocks_move=False, blocks_los=False, dc=15, save_type="ref", duration=4, uses=1, spell_level=1),
        ),
        aoos_per_round=1, acrobatics_mod=2, stealth_mod=2, perception_mod=7, int_val=18, wis_val=12, int_tier=5,
        knowledge_skill="local",
        knowledge_bonuses=(
            ("arcana", 13), ("planes", 12), ("dungeoneering", 11),
            ("nature", 11), ("religion", 10), ("local", 10),
        ),
        morale_retreat_hp=0.0, dom_arch=0, arch_w=(0.75, 0.0, 0.0, 0.25, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
        tags=frozenset({"pc", "wizard", "caster", "controller"}),
    )
    return [fighter, rogue, cleric, wizard]


# ============================================================================
# 4. Direct FoundryVTT `pf1` YAML Actor Parser (Zero External Dependencies)
# ============================================================================

_FOUNDRY_SIZE_MAP = {
    "fine": "Fine", "dim": "Diminutive", "tiny": "Tiny", "sm": "Small",
    "med": "Medium", "lg": "Large", "huge": "Huge", "grg": "Gargantuan", "col": "Colossal",
}
_SIZE_AC_MOD = {
    "Fine": 8, "Diminutive": 4, "Tiny": 2, "Small": 1, "Medium": 0,
    "Large": -1, "Huge": -2, "Gargantuan": -4, "Colossal": -8,
}
_SIZE_DICE_STEP = {"Tiny": -2, "Small": -1, "Medium": 0, "Large": 1, "Huge": 2}
_DIE_LADDER = [2, 3, 4, 6, 8, 10, 12]


def _foundry_extract_items(yaml_text: str) -> List[Dict[str, str]]:
    """Lightweight extractor for FoundryVTT PF1 YAML `items:` blocks (handles multiline descriptions safely)."""
    items: List[Dict[str, str]] = []
    m_items = re.search(r"^items:\n", yaml_text, re.MULTILINE)
    if not m_items:
        return items
    # Split on top-level item separator `  - _id:`
    rest = yaml_text[m_items.end():]
    # End items block at next column-0 key (e.g. `name:`)
    m_end = re.search(r"^[a-zA-Z_][a-zA-Z0-9_]*:", rest, re.MULTILINE)
    items_blob = rest[:m_end.start()] if m_end else rest
    chunks = re.split(r"(?m)^  - _id:", items_blob)
    for ch in chunks[1:]:
        block = "  - _id:" + ch
        name_m = re.search(r"(?m)^    name:\s*(.+)$", block)
        type_m = re.search(r"(?m)^    type:\s*(\S+)$", block)
        if not name_m or not type_m:
            continue
        items.append({
            "name": name_m.group(1).strip().strip("'").strip('"'),
            "type": type_m.group(1).strip(),
            "raw": block,
        })
    return items


def parse_foundry_pf1_yaml(yaml_text: str) -> CreatureV2:
    """
    Directly parses an official FoundryVTT `foundryvtt-pathfinder1` YAML actor file
    (deriving HP, AC, saves, BAB, attacks, spells, traits, and footprint per PF1e rules).
    """
    # Actor-level fields appear at column 0 after `items:`
    m_end_items = re.search(r"(?m)^name:\s*(.+)$", yaml_text)
    name = m_end_items.group(1).strip().strip("'").strip('"') if m_end_items else "Foundry Actor"
    actor_tail = yaml_text[m_end_items.start():] if m_end_items else yaml_text

    # Abilities
    ab: Dict[str, Optional[int]] = {"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10}
    for k in ab:
        m = re.search(rf"(?m)^    {k}:\n      value:\s*(\d+|null)", actor_tail)
        if m:
            ab[k] = None if m.group(1) == "null" else int(m.group(1))

    def ab_mod(k: str) -> int:
        v = ab.get(k)
        return ((v - 10) // 2) if v is not None else 0

    # Size & prototypeToken footprint
    m_sz = re.search(r"(?m)^    size:\s*(\w+)", actor_tail)
    size = _FOUNDRY_SIZE_MAP.get(m_sz.group(1).lower(), "Medium") if m_sz else "Medium"
    m_pw = re.search(r"(?m)^  width:\s*(\d+)", actor_tail)
    footprint = max(1, int(m_pw.group(1))) if m_pw else SIZE_FOOTPRINT.get(size, 1)

    # CR base or offset
    m_cr_base = re.search(r"(?m)^      base:\s*([0-9.]+)", actor_tail)
    m_cr_off = re.search(r"(?m)^      offset:\s*([+-]?[0-9.]+)", actor_tail)
    cr = float(m_cr_base.group(1)) if m_cr_base else (max(0.25, float(m_cr_off.group(1)) / 2.0) if m_cr_off else 1.0)

    # Traits (SR, CI, DI)
    m_sr = re.search(r"(?m)^      formula:\s*'(\d+)'", actor_tail)
    sr = int(m_sr.group(1)) if (m_sr and "sr:" in actor_tail) else 0
    mind_immune = ("mindAffecting" in actor_tail) or (ab["int"] is None)
    energy_immune = frozenset(e for e in ENERGY_TYPES if re.search(rf"- {e}\b", actor_tail))

    items = _foundry_extract_items(yaml_text)

    # Derive HD, HP, BAB, Saves, Armor, Natural Armor, Attacks, Spells from Foundry items
    total_hp = 0
    total_hd = 0
    bab = 0
    fort_base, ref_base, will_base = 0, 0, 0
    armor_ac, shield_ac, nat_ac = 0, 0, 0
    ctype = "humanoid"
    melee_specs: List[AttackSpec] = []
    ranged_specs: List[AttackSpec] = []
    spell_names: List[str] = []

    for it in items:
        itype = it["type"]
        raw = it["raw"]
        iname = it["name"]

        if itype == "race":
            m_ct = re.search(r"creatureTypes:\n\s+- (\w+)", raw)
            if m_ct:
                ctype = m_ct.group(1).lower()
            m_nac = re.search(r"formula:\s*'?(\d+)'?\n\s+target:\s*nac", raw)
            if m_nac:
                nat_ac += int(m_nac.group(1))

        elif itype == "class":
            m_lvl = re.search(r"(?m)^      level:\s*(\d+)", raw)
            m_hp = re.search(r"(?m)^      hp:\s*(\d+)", raw)
            m_hd = re.search(r"(?m)^      hd:\s*(\d+)", raw)
            m_bab = re.search(r"(?m)^      bab:\s*(\w+)", raw)
            lvl = int(m_lvl.group(1)) if m_lvl else 1
            hd = int(m_hd.group(1)) if m_hd else 8
            hp_v = int(m_hp.group(1)) if m_hp else int(lvl * (hd / 2.0 + 0.5))
            total_hd += lvl
            total_hp += hp_v + lvl * ab_mod("con")
            bab_r = m_bab.group(1) if m_bab else "med"
            bab += lvl if bab_r == "high" else (int(lvl * 0.75) if bab_r == "med" else lvl // 2)
            for sv, acc in (("fort", "f"), ("ref", "r"), ("will", "w")):
                m_sv = re.search(rf"{sv}:\n\s+value:\s*(\w+)", raw)
                rate = m_sv.group(1) if m_sv else "low"
                inc = (2 + lvl // 2) if rate == "high" else (lvl // 3)
                if acc == "f":
                    fort_base += inc
                elif acc == "r":
                    ref_base += inc
                else:
                    will_base += inc
            if "subType: racial" in raw:
                m_tag = re.search(r"(?m)^      tag:\s*(\w+)", raw)
                if m_tag:
                    ctype = m_tag.group(1).lower()

        elif itype == "equipment":
            if "equipped: false" not in raw:
                m_av = re.search(r"armor:\n\s+value:\s*(\d+)", raw)
                if m_av:
                    if "subType: shield" in raw:
                        shield_ac = max(shield_ac, int(m_av.group(1)))
                    else:
                        armor_ac = max(armor_ac, int(m_av.group(1)))

        elif itype in ("attack", "weapon"):
            m_act = re.search(r"actionType:\s*(\w+)", raw)
            act_t = m_act.group(1) if m_act else "mwak"
            m_form = re.search(r"formula:\s*([^\n]+)", raw)
            dmg = 4.5
            if m_form:
                fstr = m_form.group(1).strip().strip("'").strip('"')
                m_sr_roll = re.search(r"sizeRoll\((\d+),\s*(\d+)", fstr)
                if m_sr_roll:
                    n_d, die = int(m_sr_roll.group(1)), int(m_sr_roll.group(2))
                    if die in _DIE_LADDER:
                        idx = max(0, min(len(_DIE_LADDER) - 1, _DIE_LADDER.index(die) + _SIZE_DICE_STEP.get(size, 0)))
                        die = _DIE_LADDER[idx]
                    dmg = n_d * (die + 1) / 2.0 + max(0, ab_mod("str"))
                else:
                    dmg = max(2.5, avg_dice(fstr) + (max(0, ab_mod("str")) if act_t == "mwak" else 0))
            is_ranged = act_t in ("rwak", "rsak")
            atk_b = bab + (ab_mod("dex") if is_ranged else ab_mod("str")) + _SIZE_AC_MOD.get(size, 0)
            dtype = _infer_dmg_type(iname, raw)
            sp = AttackSpec(iname, atk=atk_b, dmg=round(dmg, 2), dmg_type=dtype, is_touch=(act_t in ("msak", "rsak")))
            if is_ranged:
                ranged_specs.append(sp)
            else:
                melee_specs.append(sp)

        elif itype == "spell":
            spell_names.append(iname)

    if total_hp <= 0:
        total_hp = max(4, int(round(cr * 12)))
    if not m_cr_base and total_hd > 0:
        cr = max(0.33, float(total_hd))

    size_mod = _SIZE_AC_MOD.get(size, 0)
    ac = 10 + armor_ac + shield_ac + nat_ac + ab_mod("dex") + size_mod
    touch_ac = 10 + ab_mod("dex") + size_mod
    fort = fort_base + ab_mod("con")
    ref = ref_base + ab_mod("dex")
    will = will_base + ab_mod("wis")
    cmd = 10 + bab + ab_mod("str") + ab_mod("dex") - size_mod

    aoes, ctrls, heals, buffs, terrains = parse_spell_catalog("", ", ".join(spell_names), cr, cl_override=max(1, total_hd))
    melee_single = max(melee_specs, key=lambda a: a.atk + a.dmg) if melee_specs else None
    ranged_single = max(ranged_specs, key=lambda a: a.atk + a.dmg) if ranged_specs else None

    is_mindless = ab["int"] is None
    dom_arch, arch_w = _default_archetype_weights(
        aoes, ctrls, ranged_single, 0, max(1, footprint - 1), False, False, is_mindless
    )
    armor_vis = "heavy_armor" if armor_ac >= 6 else ("light_armor" if armor_ac > 0 else ("robes" if spell_names else "natural_scales"))
    weapon_vis = "bow_ranged" if ranged_single else ("staff_focus" if spell_names else "natural_claws")
    app = VisibleAppearance(size, footprint, ctype if ctype in TYPE_KNOWLEDGE_SKILL else "beast", armor_vis, weapon_vis, False)

    return CreatureV2(
        name=name,
        cr=round(cr, 2),
        ctype=ctype,
        size=size,
        footprint=footprint,
        hp=total_hp,
        ac=ac,
        touch_ac=touch_ac,
        fort=fort,
        ref=ref,
        will=will,
        cmd=cmd,
        init_mod=ab_mod("dex"),
        land_sq=6,
        fly_sq=0,
        reach_sq=max(1, footprint - 1),
        melee_full=tuple(melee_specs),
        melee_single=melee_single,
        ranged_full=tuple(ranged_specs),
        ranged_single=ranged_single,
        ranged_range_sq=12 if ranged_single else 0,
        aoes=aoes,
        controls=ctrls,
        heals=heals,
        buffs=buffs,
        terrains=terrains,
        energy_immune=energy_immune,
        sr=sr,
        mind_immune=mind_immune,
        int_val=ab["int"],
        wis_val=ab["wis"],
        int_tier=_int_to_tier(ab["int"]),
        is_mindless=is_mindless,
        knowledge_skill=TYPE_KNOWLEDGE_SKILL.get(ctype, "arcana"),
        morale_retreat_hp=0.0 if is_mindless else 0.22,
        dom_arch=dom_arch,
        arch_w=arch_w,
        appearance=app,
        tags=frozenset({"foundry_pf1", ctype}),
    )


def fetch_and_verify_foundry_samples(out_dir: str = "data/foundry_samples") -> Dict[str, Any]:
    """Downloads (or reads cached) official FoundryVTT PF1 YAML actors and parses them into CreatureV2."""
    sample_files = [
        "fire-beetle.ULCbksaP9uXP7e5M.yaml",
        "battle-mage.oD0nCSr4SCXk09r1.yaml",
        "acolyte.z9jpxa14KvsDkQrx.yaml",
    ]
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    parsed: List[Dict[str, Any]] = []
    errors: List[str] = []

    for fn in sample_files:
        local_f = out_path / fn
        yml_text: Optional[str] = None
        if local_f.exists():
            yml_text = local_f.read_text(encoding="utf-8")
        else:
            url = f"https://gitlab.com/foundryvtt_pathfinder1e/foundryvtt-pathfinder1/-/raw/master/packs/basic-monsters/{fn}"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "pf1-tactical-engine-v2"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    yml_text = resp.read().decode("utf-8")
                local_f.write_text(yml_text, encoding="utf-8")
            except Exception as exc:
                errors.append(f"{fn}: {exc}")
                continue

        c = parse_foundry_pf1_yaml(yml_text)
        parsed.append({
            "file": fn,
            "name": c.name,
            "cr": c.cr,
            "ctype": c.ctype,
            "size": c.size,
            "hp": c.hp,
            "ac": c.ac,
            "saves": [c.fort, c.ref, c.will],
            "melee": [a.name for a in c.melee_full],
            "ranged": [a.name for a in c.ranged_full],
            "spells_parsed": {
                "aoes": [a.name for a in c.aoes],
                "buffs": [b.name for b in c.buffs],
                "heals": [h.name for h in c.heals],
                "terrains": [t.name for t in c.terrains],
            },
        })
    return {"source_repo": "foundryvtt_pathfinder1e/foundryvtt-pathfinder1", "parsed": parsed, "errors": errors}


# ============================================================================
# 5. Self-Tests
# ============================================================================

def _run_self_tests() -> None:
    bestiary = load_bestiary_v2()
    print(f"Loaded {len(bestiary)} Bestiary creatures into CreatureV2.")

    showcase = [
        "Young Brine Dragon", "Young White Dragon", "Drider", "Brain Ooze",
        "Will-o'-Wisp", "Bralani Azata", "Troll", "Dire Wolf", "Ankylosaurus",
    ]
    for nm in showcase:
        c = find_creature(bestiary, nm)
        print(
            f"  {c.name:<20} CR {c.cr:>3.0f} | {c.size:<6} ({c.footprint}x{c.footprint}) | "
            f"HP {c.hp:>3} AC {c.ac:>2}(T{c.touch_ac:>2}) | DR {c.dr_amount}/{','.join(sorted(c.dr_bypass)) or '-'} | "
            f"SR {c.sr:>2} | SpImm={c.spell_immune} | Regen={c.regen_amount}({','.join(sorted(c.regen_suppress))}) | "
            f"AoEs={[f'{a.name}:{a.dmg:.0f}{a.dmg_type}/{a.shape}' for a in c.aoes]} | "
            f"Buffs={[b.name for b in c.buffs]} | Terr={[t.name for t in c.terrains]}"
        )

    # Exact assertions
    brine = find_creature(bestiary, "Young Brine Dragon")
    assert brine.aoes and brine.aoes[0].dmg == 21.0 and brine.aoes[0].shape == "line" and brine.aoes[0].radius_sq == 12
    assert brine.aoes[0].dc == 16 and brine.aoes[0].dmg_type == "acid"
    assert any(t.name == "Obscuring Mist" for t in brine.terrains)

    troll = find_creature(bestiary, "Troll")
    assert troll.regen_amount == 5 and troll.regen_suppress == frozenset({"acid", "fire"}) and troll.footprint == 2

    wisp = find_creature(bestiary, "Will-o'-Wisp")
    assert wisp.spell_immune and wisp.ac >= 25

    bralani = find_creature(bestiary, "Bralani Azata")
    assert bralani.dr_amount == 10 and ("cold_iron" in bralani.dr_bypass) and bralani.sr >= 17
    assert any(a.name == "Lightning Bolt" for a in bralani.aoes)
    assert any(h.name == "Cure Serious Wounds" for h in bralani.heals)
    assert any(b.name == "Blur" for b in bralani.buffs)

    drider = find_creature(bestiary, "Drider")
    assert drider.sr == 18 and drider.footprint == 2
    assert any(a.name == "Lightning Bolt" for a in drider.aoes)
    assert any(t.name == "Web" for t in drider.terrains)

    party = build_lv6_party_v2()
    assert len(party) == 4 and party[0].aoos_per_round == 2 and party[1].sneak_dice == 3

    foundry_res = fetch_and_verify_foundry_samples()
    assert len(foundry_res["parsed"]) == 3, f"Foundry sample parse failed: {foundry_res}"
    print("FoundryVTT pf1 YAML samples parsed:")
    for fp in foundry_res["parsed"]:
        print(f"  {fp['name']:<15} (CR {fp['cr']}, {fp['size']} {fp['ctype']}): HP {fp['hp']}, AC {fp['ac']}, Spells={fp['spells_parsed']}")
    print("BESTIARY & FOUNDRY PF1 INGESTION: PASS")


if __name__ == "__main__":
    _run_self_tests()
