#!/usr/bin/env python3
"""
Universal Pathfinder 1e Algebraic Rules Compiler (`pf1_sys/rules_compiler.py`).

Ingests the full official FoundryVTT PF1e repositories on disk (`data/pf1_repos/`):
  - `pf1-core`: 3,037 spells, 49 classes, 82 races, 207 buffs, 198 monster templates,
                390 core feats, 507 weapons, 75 armors/shields, 1,726 items
  - `pf1-content`: 3,251 feats, 2,864 wondrous items, 261 buffs, 1,998 traits,
                   94 executable Traps & Haunts, 101 maladies
  - `pf1-statblock-library`: 10,387 official Bestiary 1-6, NPC, and Adventure Path actors

Provides:
  1. `BonusLedger` — Exact PF1e Semilattice Bonus-Stacking Engine (sum for untyped/dodge,
     max per named bonus type, automatic shadowed/wasted bonus detection).
  2. `eval_pf1_formula` — Safe AST-based Foundry PF1 formula & dice average evaluator.
  3. `PF1SystemIndex` — Fast indexed catalog cached to `out/pf1_system_index.json`.
  4. `compile_spell_to_spec` — Compiles any of the 3,037 Paizo spells directly into
     engine/types.py AoESpec / ControlSpec / HealSpec / BuffSpec / TerrainSpec / AttackSpec.
  5. `apply_template` — Algebraically composes any of the 198 official monster templates
     onto any CreatureV2 via BonusLedger + DR/Energy Resist formulas.
  6. `parse_statblock_library_file` — Compiles any of the 10,387 statblock-library .yml
     actors into a live CreatureV2 backed by the full 3,037-spell compiler.
"""
from __future__ import annotations

import ast
import html as html_lib
import json
import math
import operator
import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from engine.pf1_ingest import (
    _default_archetype_weights,
    _infer_appearance,
    _int_to_tier,
    _parse_abilities,
    _parse_cr,
    _parse_int,
    avg_dice,
    parse_attack_line,
    parse_breath_weapon,
    parse_defenses,
)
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
    PolymorphSpec,
    SummonSpec,
    TerrainSpec,
)

REPO_BASE = Path("data/pf1_repos")
CACHE_PATH = Path("out/pf1_system_index.json")

# ============================================================================
# 1. Exact PF1e Semilattice Bonus-Stacking Engine (`BonusLedger`)
# ============================================================================

STACKING_BONUS_TYPES = frozenset({"untyped", "dodge", "circumstance", "penalty", "racial", ""})
_POSITIVE_STACKING_TYPES = frozenset({"untyped", "dodge", "circumstance", "racial", ""})
_ABILITY_TARGETS = frozenset({"str", "dex", "con", "int", "wis", "cha"})
_STACKING_TYPE_RANK = {
    "dodge": 0,
    "untyped": 1,
    "": 1,
    "circumstance": 2,
    "racial": 3,
}

_TYPE_NORMALIZE = {
    "enhancement": "enh",
    "enh": "enh",
    "natural": "nac",
    "nac": "nac",
    "naturalarmor": "nac",
    "natural_armor": "nac",
    "natural armor": "nac",
    "naturalarmorenhancement": "natural_armor_enhancement",
    "natural_armor_enhancement": "natural_armor_enhancement",
    "natural armor enhancement": "natural_armor_enhancement",
    "armorenhancement": "armor_enhancement",
    "armor_enhancement": "armor_enhancement",
    "armor enhancement": "armor_enhancement",
    "shieldenhancement": "shield_enhancement",
    "shield_enhancement": "shield_enhancement",
    "shield enhancement": "shield_enhancement",
    "deflect": "deflection",
    "deflection": "deflection",
    "resistance": "resist",
    "resist": "resist",
    "morale": "morale",
    "luck": "luck",
    "sacred": "sacred",
    "profane": "profane",
    "insight": "insight",
    "alchemical": "alchemical",
    "competence": "competence",
    "haste": "haste",
    "armor": "armor",
    "shield": "shield",
    "size": "size",
    "trait": "trait",
    "inherent": "inherent",
    "dodge": "dodge",
    "circumstance": "circumstance",
    "racial": "racial",
    "penalty": "penalty",
    "untyped": "untyped",
}


@dataclass(frozen=True)
class BonusEntry:
    target: str
    btype: str
    value: float
    source: str
    ability_source: str = ""  # Paizo FAQ #v5748eaic9sgk: same ability untyped bonuses do NOT stack


class BonusLedger:
    """
    Algebraic Join-Semilattice over PF1e bonus types (CRB p. 208 + Paizo FAQ + BonusAlgebra.lean):
      - `untyped`, `dodge`, `circumstance`, `racial` -> sum across distinct sources, EXCEPT:
          * same named `source` across ALL stacking types takes max(+)
          * same `ability_source` across ALL stacking types on the same `target` takes max(+) (Paizo FAQ)
      - Penalties (`value < 0`) across ALL bonus types -> same `source` takes min(-); distinct sources sum
      - Positive `inherent` bonuses on ability targets (`str`..`cha`) are clamped at +5
      - Every named non-stacking type (`enh`, `deflection`, `nac`, `resist`, `morale`, ...) -> max(+)
    Tracks shadowed/wasted bonuses so the Gear/Buff Optimizer never wastes GP or spell slots.
    """

    def __init__(self) -> None:
        self.entries: List[BonusEntry] = []

    def add(
        self,
        target: str,
        btype: str,
        value: float,
        source: str,
        ability_source: str = "",
    ) -> None:
        if abs(value) < 1e-9:
            return
        nt = _TYPE_NORMALIZE.get(str(btype or "untyped").strip().lower(), str(btype).strip().lower())
        self.entries.append(BonusEntry(target.strip(), nt, float(value), source, ability_source.strip().lower()))

    def total(self, target: str) -> float:
        tgt_norm = target.strip()
        tgt_is_ability = tgt_norm.lower() in _ABILITY_TARGETS

        non_stack: Dict[str, float] = {}
        stack_by_src: Dict[str, Tuple[str, Optional[str], float]] = {}
        neg_by_src: Dict[str, float] = {}

        for e in self.entries:
            if e.target != tgt_norm:
                continue
            if e.value > 0:
                if e.btype == "inherent":
                    cval = min(5.0, e.value) if tgt_is_ability else 0.0
                else:
                    cval = e.value
                if e.btype in _POSITIVE_STACKING_TYPES:
                    bt = "untyped" if e.btype == "" else e.btype
                    ab_opt: Optional[str] = e.ability_source if e.ability_source else None
                    if e.source not in stack_by_src:
                        stack_by_src[e.source] = (bt, ab_opt, cval)
                    else:
                        old_bt, old_ab, old_val = stack_by_src[e.source]
                        new_bt = bt if _STACKING_TYPE_RANK[bt] <= _STACKING_TYPE_RANK[old_bt] else old_bt
                        if old_ab is None:
                            new_ab = ab_opt
                        elif ab_opt is None:
                            new_ab = old_ab
                        else:
                            new_ab = min(old_ab, ab_opt)
                        stack_by_src[e.source] = (new_bt, new_ab, max(old_val, cval))
                else:
                    non_stack[e.btype] = max(non_stack.get(e.btype, 0.0), cval)
            elif e.value < 0:
                neg_by_src[e.source] = min(neg_by_src.get(e.source, 0.0), e.value)

        collapsed: Dict[Tuple[str, str], float] = {}
        for src, (bt, ab_opt, val) in stack_by_src.items():
            bkey = ("ab", ab_opt) if ab_opt is not None else ("src", f"{bt}:{src}")
            collapsed[bkey] = max(collapsed.get(bkey, 0.0), val)

        return float(sum(non_stack.values()) + sum(collapsed.values()) + sum(neg_by_src.values()))

    def wasted_bonuses(self) -> List[Dict[str, Any]]:
        """Returns all positive bonuses partially or fully shadowed by a same-type bonus on the same target."""
        grouped: Dict[Tuple[str, str], List[BonusEntry]] = {}
        for e in self.entries:
            if e.btype not in STACKING_BONUS_TYPES and e.value > 0:
                grouped.setdefault((e.target, e.btype), []).append(e)
        wasted: List[Dict[str, Any]] = []
        for (tgt, bt), lst in grouped.items():
            if len(lst) <= 1:
                continue
            lst_s = sorted(lst, key=lambda x: x.value, reverse=True)
            winner = lst_s[0]
            for loser in lst_s[1:]:
                wasted.append({
                    "target": tgt,
                    "type": bt,
                    "wasted_value": loser.value,
                    "source": loser.source,
                    "shadowed_by": winner.source,
                    "winner_value": winner.value,
                })
        return wasted

    def all_targets(self) -> Dict[str, float]:
        tgts = sorted({e.target for e in self.entries})
        return {t: self.total(t) for t in tgts}

    def copy(self) -> "BonusLedger":
        nb = BonusLedger()
        nb.entries = list(self.entries)
        return nb


# ============================================================================
# 2. Safe Foundry PF1 Formula & Dice Evaluator
# ============================================================================

_DIE_LADDER = [2, 3, 4, 6, 8, 10, 12]
_SIZE_NUM = {"Fine": 0, "Diminutive": 1, "Tiny": 2, "Small": 3, "Medium": 4, "Large": 5, "Huge": 6, "Gargantuan": 7, "Colossal": 8}

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_SAFE_FUNCS = {
    "min": min,
    "max": max,
    "floor": math.floor,
    "ceil": math.ceil,
    "round": round,
    "abs": abs,
    "clamp": lambda v, lo, hi: max(lo, min(hi, v)),
    "gte": lambda a, b: 1.0 if a >= b else 0.0,
    "gt": lambda a, b: 1.0 if a > b else 0.0,
    "lte": lambda a, b: 1.0 if a <= b else 0.0,
    "lt": lambda a, b: 1.0 if a < b else 0.0,
    "eq": lambda a, b: 1.0 if abs(a - b) < 1e-9 else 0.0,
}


def _safe_eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
        a = _safe_eval_ast(node.left)
        b = _safe_eval_ast(node.right)
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and abs(b) < 1e-9:
            return 0.0
        return float(_SAFE_BINOPS[type(node.op)](a, b))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
        return float(_SAFE_UNARY[type(node.op)](_safe_eval_ast(node.operand)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        args = [_safe_eval_ast(a) for a in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))
    if isinstance(node, ast.IfExp):
        return _safe_eval_ast(node.body) if _safe_eval_ast(node.test) != 0 else _safe_eval_ast(node.orelse)
    raise ValueError("Unsupported AST node")


def eval_pf1_formula(formula: str, ctx: Optional[Dict[str, float]] = None) -> float:
    """Safely evaluates FoundryVTT PF1 formulas & dice expressions into expected numerical values."""
    if formula is None:
        return 0.0
    s = str(formula).strip().strip("'").strip('"')
    if not s:
        return 0.0
    env = {
        "cl": 6.0, "cr": 6.0, "hd": 6.0, "level": 6.0, "bab": 6.0,
        "size": 4.0, "str": 2.0, "dex": 2.0, "con": 2.0, "int": 2.0, "wis": 2.0, "cha": 2.0,
        "land": 30.0, "fly": 0.0,
    }
    if ctx:
        env.update(ctx)

    # Substitute Foundry @variables cleanly
    subs = [
        (r"@details\.cr\.total|@details\.cr\.base", str(env["cr"])),
        (r"@attributes\.hd\.total", str(env["hd"])),
        (r"@attributes\.bab\.total", str(env["bab"])),
        (r"@cl\b|@item\.level\b|@class\.level\b|@classes\.[a-zA-Z0-9_]+\.level", str(env["cl"])),
        (r"@abilities\.str\.mod", str(env["str"])),
        (r"@abilities\.dex\.mod", str(env["dex"])),
        (r"@abilities\.con\.mod", str(env["con"])),
        (r"@abilities\.int\.mod", str(env["int"])),
        (r"@abilities\.wis\.mod", str(env["wis"])),
        (r"@abilities\.cha\.mod", str(env["cha"])),
        (r"@movement\.land\.base", str(env["land"])),
        (r"@movement\.fly\.base", str(env["fly"])),
        (r"@movement\.[a-z]+\.base", str(env["land"])),
        (r"@size\b", str(env["size"])),
        (r"@[a-zA-Z0-9_.]+", str(env["level"])),
    ]
    for pat, repl in subs:
        s = re.sub(pat, repl, s)

    # Expand sizeRoll(n, d, sz) -> expected dice value
    def _repl_sizeroll(m: re.Match) -> str:
        n = int(float(m.group(1)))
        d = int(float(m.group(2)))
        sz = int(round(float(m.group(3)))) if m.group(3) else int(round(env["size"]))
        if d in _DIE_LADDER:
            step = max(-2, min(2, sz - 4))
            d = _DIE_LADDER[max(0, min(len(_DIE_LADDER) - 1, _DIE_LADDER.index(d) + step))]
        return f"({n * (d + 1) / 2.0})"

    s = re.sub(r"sizeRoll\(\s*([0-9.]+)\s*,\s*([0-9.]+)(?:\s*,\s*([0-9.]+))?[^)]*\)", _repl_sizeroll, s)

    # Expand parenthesized dice counts like (min(10, 6.0))d6 -> ((min(10, 6.0)) * 3.5)
    s = re.sub(r"(\([^()]+\))\s*d(\d+)", lambda m: f"({m.group(1)} * {(int(m.group(2)) + 1) / 2.0})", s)
    # Expand nested one level deeper if needed: ((...)d6)
    s = re.sub(r"(\([^()]*(?:\([^()]*\)[^()]*)*\))\s*d(\d+)", lambda m: f"({m.group(1)} * {(int(m.group(2)) + 1) / 2.0})", s)
    # Expand plain NdM -> (N * (M+1)/2)
    s = re.sub(r"\b(\d+)d(\d+)\b", lambda m: f"({int(m.group(1)) * (int(m.group(2)) + 1) / 2.0})", s)
    # Strip any trailing flavor brackets [fire]
    s = re.sub(r"\[[^\]]*\]", "", s)
    # Strip Foundry ternary if present simply
    if "?" in s and ":" in s:
        s = s.split("?", 1)[1].split(":", 1)[0]

    try:
        tree = ast.parse(s.strip(), mode="eval")
        val = _safe_eval_ast(tree)
        return val if math.isfinite(val) else 0.0
    except Exception:
        return avg_dice(s)


# ============================================================================
# 3. Fast Targeted Foundry YAML Extractors (Zero External YAML Library Needed)
# ============================================================================

def _re_scalar(txt: str, key: str, default: str = "") -> str:
    m = re.search(rf"(?m)^\s*{re.escape(key)}:\s*([^\n]+)$", txt)
    if not m:
        return default
    v = m.group(1).strip()
    if v in (">-", "|", ">", "|-", "null", "~", "{}", "[]"):
        return default
    return v.strip("'").strip('"')


def _extract_changes_list(txt: str) -> List[Dict[str, str]]:
    """Extracts all Foundry `changes:` entries `{formula, target, type}` cleanly."""
    m = re.search(r"(?m)^  changes:\n", txt)
    if not m:
        return []
    rest = txt[m.end():]
    m_end = re.search(r"(?m)^  [a-zA-Z_]|^[a-zA-Z_]", rest)
    block = rest[:m_end.start()] if m_end else rest
    # Split either by 4-space dict keys or `    - _id:` list items
    chunks = re.split(r"(?m)^    (?:- )?[a-zA-Z0-9_]+:(?:\n| )", block)
    out: List[Dict[str, str]] = []
    for ch in chunks:
        if "formula:" not in ch or "target:" not in ch:
            continue
        f_m = re.search(r"formula:\s*([^\n]+)", ch)
        t_m = re.search(r"target:\s*([^\n]+)", ch)
        ty_m = re.search(r"type:\s*([^\n]+)", ch)
        if f_m and t_m:
            out.append({
                "formula": f_m.group(1).strip().strip("'").strip('"'),
                "target": t_m.group(1).strip().strip("'").strip('"'),
                "type": ty_m.group(1).strip().strip("'").strip('"') if ty_m else "untyped",
            })
    return out


def _extract_spell_yaml(path: Path) -> Optional[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if "_key: '!folders!" in txt or "\ntype: spell" not in txt:
        return None
    name = _re_scalar(txt, "name")
    if not name:
        return None

    level = _parse_int(_re_scalar(txt, "level", "0"), 0)
    school = _re_scalar(txt, "school", "")
    action_type = _re_scalar(txt, "actionType", "")
    act_time = ""
    m_at = re.search(r"activation:\n\s+type:\s*(\S+)", txt)
    if m_at:
        act_time = m_at.group(1).strip("'\"")

    # Range
    rng_units = ""
    m_ru = re.search(r"(?m)^      range:\n(?:\s+[^\n]+\n){0,3}?\s+units:\s*(\S+)", txt)
    if m_ru:
        rng_units = m_ru.group(1).strip("'\"")

    # Area text + Area template (slice cleanly until next 6-space key so nested `origin:` never truncates!)
    area_text = _re_scalar(txt, "area", "")
    tpl_type = ""
    tpl_size = 0
    m_atpl = re.search(r"(?m)^      areaTemplate:\n((?:        [^\n]+\n)+)", txt)
    if m_atpl:
        ab = m_atpl.group(1)
        mt = re.search(r"(?m)^        type:\s*(\S+)", ab)
        ms = re.search(r"(?m)^        size:\s*'?(\d+)'?", ab)
        tpl_type = mt.group(1).strip("'\"") if mt else ""
        tpl_size = int(ms.group(1)) if ms else 0
    elif area_text:
        al = area_text.lower()
        m_ft = re.search(r"(\d+)-ft", al)
        if m_ft:
            tpl_size = int(m_ft.group(1))
        if "cone" in al:
            tpl_type = "cone"
            tpl_size = tpl_size or 30
        elif "line" in al:
            tpl_type = "line"
            tpl_size = tpl_size or 60
        elif any(k in al for k in ("radius", "burst", "spread", "emanation", "cylinder")):
            tpl_type = "circle"
            tpl_size = tpl_size or 20

    # Save
    save_type = ""
    save_desc = ""
    m_sv = re.search(r"(?m)^      save:\n((?:        [^\n]+\n)+)", txt)
    if m_sv:
        sb = m_sv.group(1)
        mst = re.search(r"type:\s*(\S+)", sb)
        msd = re.search(r"description:\s*([^\n]+)", sb)
        save_type = mst.group(1).strip("'\"") if mst else ""
        save_desc = msd.group(1).strip().strip("'\"") if msd else ""

    # SR (Foundry defaults sr: true unless `sr: false`)
    sr_yes = "sr: false" not in txt

    # Damage formula + types
    dmg_formula = ""
    dmg_types: List[str] = []
    m_dp = re.search(r"damage:\n\s+parts:\n\s+- formula:\s*([^\n]+)\n(?:\s+types:\n((?:\s+- [^\n]+\n)+))?", txt)
    if m_dp:
        dmg_formula = m_dp.group(1).strip().strip("'\"")
        if m_dp.group(2):
            dmg_types = [x.strip().strip("'\"") for x in re.findall(r"- ([^\n]+)", m_dp.group(2))]

    # Descriptors
    descriptors: List[str] = []
    m_desc = re.search(r"(?m)^  descriptors:\n((?:\s+- [^\n]+\n)+)", txt)
    if m_desc:
        descriptors = [x.strip().strip("'\"") for x in re.findall(r"- ([^\n]+)", m_desc.group(1))]

    # Learned classes (handles bloodline/domain appearing before class!)
    classes: Dict[str, int] = {}
    m_la = re.search(r"(?m)^  learnedAt:\n((?:    [^\n]+\n)+)", txt)
    if m_la:
        m_lc = re.search(r"(?m)^    class:\n((?:      [a-zA-Z0-9_]+:\s*\d+\n)+)", m_la.group(1))
        if m_lc:
            for cm in re.finditer(r"([a-zA-Z0-9_]+):\s*(\d+)", m_lc.group(1)):
                classes[cm.group(1).lower()] = int(cm.group(2))

    # Summary text
    summary = _re_scalar(txt, "summary", "")[:140]

    return {
        "name": name,
        "level": level,
        "school": school,
        "action_type": action_type,
        "activation": act_time,
        "range_units": rng_units,
        "area_text": area_text[:100],
        "tpl_type": tpl_type,
        "tpl_size": tpl_size,
        "save_type": save_type,
        "save_desc": save_desc,
        "sr": sr_yes,
        "dmg_formula": dmg_formula,
        "dmg_types": dmg_types,
        "descriptors": descriptors,
        "classes": classes,
        "summary": summary,
    }


def _extract_buff_yaml(path: Path) -> Optional[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if "_key: '!folders!" in txt or "\ntype: buff" not in txt:
        return None
    name = _re_scalar(txt, "name")
    if not name:
        return None
    changes = _extract_changes_list(txt)
    flags = re.findall(r"changeFlags:\n((?:\s+- [^\n]+\n)+)", txt)
    c_flags = [x.strip() for x in re.findall(r"- (\S+)", flags[0])] if flags else []
    lvl = _parse_int(_re_scalar(txt, "level", "1"), 1)
    return {"name": name, "level": lvl, "changes": changes, "change_flags": c_flags}


def _extract_template_yaml(path: Path) -> Optional[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if "_key: '!folders!" in txt:
        return None
    name = _re_scalar(txt, "name")
    if not name:
        return None
    changes = _extract_changes_list(txt)
    cr_off = _re_scalar(txt, "crOffset", "0")
    # DR entries
    drs: List[Dict[str, Any]] = []
    for dm in re.finditer(r"(?m)^  dr:\n((?:\s+[^\n]+\n){1,8})", txt):
        blk = dm.group(1)
        fm = re.search(r"formula:\s*([^\n]+)", blk)
        tys = re.findall(r"- ([a-zA-Z_ ]+)", blk)
        if fm:
            drs.append({"formula": fm.group(1).strip().strip("'\""), "types": [t.strip().lower().replace(" ", "_") for t in tys]})
    # Energy resist entries
    eres: List[Dict[str, Any]] = []
    m_er = re.search(r"(?m)^  eres:\n((?:\s+[^\n]+\n){1,20})", txt)
    if m_er:
        for ch in re.split(r"(?m)^    - ", m_er.group(1)):
            fm = re.search(r"formula:\s*([^\n]+)", ch)
            tys = re.findall(r"- ([a-zA-Z]+)", ch)
            if fm and tys:
                eres.append({"formula": fm.group(1).strip().strip("'\""), "types": [t.lower() for t in tys]})
    size_change = _re_scalar(txt, "sizeChange", "0")
    return {
        "name": name,
        "cr_offset": cr_off,
        "changes": changes,
        "dr": drs,
        "eres": eres,
        "size_change": size_change,
    }


def _extract_magic_item_yaml(path: Path, source_repo: str) -> Optional[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if "_key: '!folders!" in txt:
        return None
    name = _re_scalar(txt, "name")
    if not name:
        return None
    price_s = _re_scalar(txt, "price", "")
    price = float(price_s) if re.match(r"^\d+(?:\.\d+)?$", price_s) else 0.0
    if price <= 0.0:
        # Check creation.cost.value * 2 for core items lacking top-level price!
        m_cc = re.search(r"creation:\n\s+cost:\n(?:\s+unit:[^\n]+\n)?\s+value:\s*(\d+)", txt)
        if m_cc:
            price = float(int(m_cc.group(1)) * 2)
    slot = _re_scalar(txt, "slot", "")
    if not slot:
        # Infer slot from parent directory name (`shoulders`, `belt`, `rings`, `neck`, `headband`, `wrists`, `feet`, `hands`, `body`, `head`, `eyes`, `slotless`)
        parent = path.parent.name.lower()
        slot_map = {"rings": "ring", "wondrous-items": "slotless", "ioun-stones": "slotless"}
        if parent in ("belt", "body", "eyes", "feet", "hands", "head", "headband", "neck", "shoulders", "wrists", "slotless", "rings", "ioun-stones"):
            slot = slot_map.get(parent, parent)
        else:
            nl = name.lower()
            for kw, sl in (("cloak", "shoulders"), ("belt", "belt"), ("headband", "headband"), ("amulet", "neck"), ("ring", "ring"), ("bracers", "wrists"), ("boots", "feet"), ("gloves", "hands"), ("helm", "head"), ("hat", "head"), ("goggles", "eyes"), ("robe", "body"), ("vest", "chest")):
                if kw in nl:
                    slot = sl
                    break
            if not slot:
                slot = "slotless"

    changes = _extract_changes_list(txt)
    # If item has no explicit `changes:` (common in pf-wondrous prose-only entries), extract standard Big-Six mechanical bonuses safely from name!
    if not changes:
        nl = name.lower()
        m_plus = re.search(r"\+(\d+)", name)
        pv = int(m_plus.group(1)) if m_plus else 0
        if pv > 0:
            if "cloak of resistance" in nl:
                changes = [{"formula": str(pv), "target": "allSavingThrows", "type": "resist"}]
            elif "ring of protection" in nl:
                changes = [{"formula": str(pv), "target": "ac", "type": "deflection"}]
            elif "amulet of natural armor" in nl:
                changes = [{"formula": str(pv), "target": "nac", "type": "enh"}]
            elif "bracers of armor" in nl:
                changes = [{"formula": str(pv), "target": "aac", "type": "armor"}]
            elif "belt of giant strength" in nl:
                changes = [{"formula": str(pv), "target": "str", "type": "enh"}]
            elif "belt of incredible dexterity" in nl:
                changes = [{"formula": str(pv), "target": "dex", "type": "enh"}]
            elif "belt of mighty constitution" in nl:
                changes = [{"formula": str(pv), "target": "con", "type": "enh"}]
            elif "belt of physical might" in nl:
                changes = [{"formula": str(pv), "target": "str", "type": "enh"}, {"formula": str(pv), "target": "con", "type": "enh"}]
            elif "belt of physical perfection" in nl:
                changes = [{"formula": str(pv), "target": "str", "type": "enh"}, {"formula": str(pv), "target": "dex", "type": "enh"}, {"formula": str(pv), "target": "con", "type": "enh"}]
            elif "headband of vast intelligence" in nl:
                changes = [{"formula": str(pv), "target": "int", "type": "enh"}]
            elif "headband of inspired wisdom" in nl:
                changes = [{"formula": str(pv), "target": "wis", "type": "enh"}]
            elif "headband of alluring charisma" in nl:
                changes = [{"formula": str(pv), "target": "cha", "type": "enh"}]
            elif "headband of mental" in nl:
                changes = [{"formula": str(pv), "target": "int", "type": "enh"}, {"formula": str(pv), "target": "wis", "type": "enh"}]
        elif "stone of good luck" in nl or "luckstone" in nl:
            changes = [{"formula": "1", "target": "allSavingThrows", "type": "luck"}]
        elif "jingasa of the fortunate soldier" in nl:
            changes = [{"formula": "1", "target": "ac", "type": "luck"}]
        elif "dusty rose prism" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "1", "target": "ac", "type": "insight"}]
        elif "pale blue rhomboid" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "2", "target": "str", "type": "enh"}]
        elif "deep red sphere" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "2", "target": "dex", "type": "enh"}]
        elif "pink rhomboid" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "2", "target": "con", "type": "enh"}]
        elif "scarlet and blue sphere" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "2", "target": "int", "type": "enh"}]
        elif "incandescent blue sphere" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "2", "target": "wis", "type": "enh"}]
        elif "pink and green sphere" in nl and "cracked" not in nl and "flawed" not in nl:
            changes = [{"formula": "2", "target": "cha", "type": "enh"}]
        elif "ring of force shield" in nl:
            changes = [{"formula": "2", "target": "ac", "type": "shield"}]
        elif "robe of the archmagi" in nl:
            changes = [{"formula": "5", "target": "aac", "type": "armor"}, {"formula": "4", "target": "allSavingThrows", "type": "resist"}]

    cl = _parse_int(_re_scalar(txt, "cl", "1"), 1)
    return {
        "name": name,
        "price": price,
        "slot": slot,
        "cl": cl,
        "changes": changes,
        "source": source_repo,
    }


def _extract_class_yaml(path: Path) -> Optional[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if "_key: '!folders!" in txt or "\ntype: class" not in txt:
        return None
    name = _re_scalar(txt, "name")
    tag = _re_scalar(txt, "tag", name.lower().replace(" ", "_"))
    hd = _parse_int(_re_scalar(txt, "hd", "8"), 8)
    bab = _re_scalar(txt, "bab", "med")
    skills_lvl = _parse_int(_re_scalar(txt, "skillsPerLevel", "2"), 2)
    sub_type = _re_scalar(txt, "subType", "base")
    saves = {}
    for sv in ("fort", "ref", "will"):
        ms = re.search(rf"{sv}:\n\s+value:\s*(\w+)", txt)
        saves[sv] = ms.group(1) if ms else "low"
    return {
        "name": name, "tag": tag, "hd": hd, "bab": bab,
        "saves": saves, "skills_per_level": skills_lvl, "sub_type": sub_type,
    }


def _extract_trap_yaml(path: Path) -> Optional[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if "_key: '!folders!" in txt:
        return None
    name = _re_scalar(txt, "name")
    if not name:
        return None
    # Extract CR, Perception/Disable DC, attackBonus, damage formula, save DC
    cr_m = re.search(r"CR\s*(\d+(?:/\d+)?)", txt, re.IGNORECASE)
    cr = _parse_cr(cr_m.group(1)) if cr_m else 2.0
    perc_m = re.search(r"Perception\s*DC\s*(\d+)", txt, re.IGNORECASE)
    perc_dc = int(perc_m.group(1)) if perc_m else int(18 + cr)
    atk_m = re.search(r"attackBonus:\s*'?([+-]?\d+)'?", txt)
    atk_b = int(atk_m.group(1)) if atk_m else int(6 + cr * 1.5)
    dc_m = re.search(r"DC\s*(\d+)\s*(Reflex|Fortitude|Will)", txt, re.IGNORECASE)
    save_dc = int(dc_m.group(1)) if dc_m else int(12 + cr)
    save_type = dc_m.group(2).lower()[:3] if dc_m else "ref"
    if save_type == "for":
        save_type = "fort"
    elif save_type == "wil":
        save_type = "will"
    dmg_m = re.search(r"formula:\s*'?(\d+d\d+(?:\s*[+-]\s*\d+)?)'?", txt)
    dmg = avg_dice(dmg_m.group(1)) if dmg_m else max(5.0, cr * 4.5)
    is_haunt = "haunt" in name.lower() or "haunt" in txt.lower()[:600]
    dtype = "piercing"
    for e in ENERGY_TYPES:
        if e in name.lower() or e in txt.lower()[:1200]:
            dtype = e
            break
    return {
        "name": name, "cr": cr, "perception_dc": perc_dc, "atk": atk_b,
        "save_dc": save_dc, "save_type": save_type, "dmg": round(dmg, 1),
        "dmg_type": dtype, "is_haunt": is_haunt,
    }


# ============================================================================
# 4. Statblock-Library `.yml` HTML Statblock Parser (All 10,387 Actors!)
# ============================================================================

def _strip_html(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"</p>|</div>|</li>|</tr>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    return s


def parse_statblock_yml_to_row(path: Path) -> Optional[Dict[str, Any]]:
    """Parses a Foundry `pf1-statblock-library` .yml journal into a clean PF1e statblock dict."""
    txt = path.read_text(encoding="utf-8", errors="ignore")
    name_m = re.search(r"(?m)^name:\s*(.+)$", txt)
    if not name_m:
        return None
    raw_name = name_m.group(1).strip().strip("'\"")
    clean_name = re.sub(r"\s*\(CR\s*[^)]+\)\s*$", "", raw_name).strip()

    # Extract HTML content block
    c_m = re.search(r"content:\s*>-\n((?:\s+[^\n]*\n)+)", txt)
    if not c_m:
        c_m = re.search(r"content:\s*['\"](.+?)['\"]\n", txt, re.DOTALL)
    if not c_m:
        return None
    plain = _strip_html(c_m.group(1))
    flat = " ".join(plain.split())

    cr_m = re.search(r"\bCR\s+(\d+/\d+|\d+)", raw_name)
    if not cr_m:
        cr_m = re.search(r"\bCR\s+(\d+/\d+|\d+)", flat)
    if cr_m:
        cr = _parse_cr(cr_m.group(1))
    else:
        # Fallback to official PF1e XP -> CR table if CR is omitted or `CR -`!
        xp_m = re.search(r"\bXP\s+([\d,]+)", flat)
        cr = 0.0
        if xp_m:
            xp_val = int(xp_m.group(1).replace(",", ""))
            if xp_val >= 100:
                _xp_tbl = [
                    (100, 0.25), (135, 0.33), (200, 0.5), (400, 1.0), (600, 2.0), (800, 3.0),
                    (1200, 4.0), (1600, 5.0), (2400, 6.0), (3200, 7.0), (4800, 8.0), (6400, 9.0),
                    (9600, 10.0), (12800, 11.0), (19200, 12.0), (25600, 13.0), (38400, 14.0),
                    (51200, 15.0), (76800, 16.0), (102400, 17.0), (153600, 18.0), (204800, 19.0),
                    (307200, 20.0), (409600, 21.0), (614400, 22.0), (819200, 23.0), (1228800, 24.0), (1638400, 25.0),
                ]
                for xp_t, cr_t in _xp_tbl:
                    if xp_val <= xp_t * 1.15:
                        cr = cr_t
                        break
                else:
                    cr = 25.0

    # Size & Type line (e.g. "CE Huge magical beast (fire)")
    sz_m = re.search(
        r"\b(Fine|Diminutive|Tiny|Small|Medium|Large|Huge|Gargantuan|Colossal)\s+"
        r"(aberration|animal|construct|dragon|fey|humanoid|magical beast|monstrous humanoid|ooze|outsider|plant|undead|vermin)\b",
        flat,
        re.IGNORECASE,
    )
    size = sz_m.group(1).capitalize() if sz_m else "Medium"
    ctype = sz_m.group(2).lower() if sz_m else "humanoid"

    def _grab(label: str, stops: str) -> str:
        m = re.search(rf"\b(?:{label})\s+(.+?)(?=\b(?:{stops})\b|$)", flat, re.IGNORECASE)
        return m.group(1).strip(" ;.,") if (m and m.group(1)) else ""

    ac_str = _grab("AC", "hp|Fort")
    hp_full = _grab("hp", "Fort|Ref|Will|DR|Immune|OFFENSE")
    hp_m = re.match(r"(\d+)", hp_full)
    hp = int(hp_m.group(1)) if hp_m else max(6, int(cr * 12))
    fort_m = re.search(r"\bFort\s+([+-]?\d+)", flat)
    ref_m = re.search(r"\bRef\s+([+-]?\d+)", flat)
    will_m = re.search(r"\bWill\s+([+-]?\d+)", flat)
    init_m = re.search(r"\bInit\s+([+-]?\d+)", flat)
    cmd_m = re.search(r"\bCMD\s+(\d+)", flat)

    dr_str = _grab("DR", "Immune|Resist|SR|Weaknesses|OFFENSE")
    sr_m = re.search(r"\bSR\s+(\d+)", flat)
    imm_str = _grab("Immune", "Resist|SR|Weaknesses|OFFENSE")
    res_str = _grab("Resist", "SR|Weaknesses|OFFENSE")
    def_str = _grab("Defensive Abilities", "DR|Immune|Resist|SR|Weaknesses|OFFENSE")
    spd_str = _grab("Spd|Speed", "Melee|Ranged|Space|Special Attacks|Spell-Like|STATISTICS")
    melee_str = _grab("Melee", "Ranged|Space|Reach|Special Attacks|Spell-Like|Spells|TACTICS|STATISTICS")
    ranged_str = _grab("Ranged", "Space|Reach|Special Attacks|Spell-Like|Spells|TACTICS|STATISTICS")
    reach_m = re.search(r"\bReach\s+(\d+)\s*ft", flat, re.IGNORECASE)
    sa_str = _grab("Special Attacks", "Spell-Like|Spells Known|Spells Prepared|TACTICS|STATISTICS")
    sla_str = _grab("Spell-Like Abilities", "Spells Known|Spells Prepared|TACTICS|STATISTICS")
    sp_str = _grab("Spells (?:Known|Prepared)", "TACTICS|STATISTICS|Str ")
    ab_m = re.search(r"(Str\s+\S+.*?Cha\s+\S+)", flat)
    feats_str = _grab("Feats", "Skills|Languages|SQ|ECOLOGY|SPECIAL ABILITIES")
    skills_str = _grab("Skills", "Languages|SQ|ECOLOGY|SPECIAL ABILITIES|Combat Gear")

    return {
        "Name": clean_name,
        "Pack": path.parent.name,
        "Path": str(path),
        "CR": cr,
        "Size": size,
        "Type": ctype,
        "AC": ac_str,
        "AC_Mods": ac_str,
        "HP": hp,
        "HP_Mods": hp_full,
        "Fort": int(fort_m.group(1)) if fort_m else 0,
        "Ref": int(ref_m.group(1)) if ref_m else 0,
        "Will": int(will_m.group(1)) if will_m else 0,
        "Init": int(init_m.group(1)) if init_m else 0,
        "CMD": int(cmd_m.group(1)) if cmd_m else 10 + int(cr),
        "DR": dr_str,
        "SR": int(sr_m.group(1)) if sr_m else 0,
        "Immune": imm_str,
        "Resist": res_str,
        "DefensiveAbilities": def_str,
        "Speed": spd_str or "30 ft.",
        "Reach": int(reach_m.group(1)) if reach_m else 5,
        "Melee": melee_str,
        "Ranged": ranged_str,
        "SpecialAttacks": sa_str,
        "SpellLikeAbilities": sla_str,
        "SpellsKnown": sp_str,
        "SpellsPrepared": "",
        "AbilityScores": ab_m.group(1) if ab_m else "",
        "Feats": feats_str,
        "Skills": skills_str,
        "SpecialAbilities": "",
    }


# ============================================================================
# 5. Universal Spell Compiler (All 3,037 Spells -> Engine v2.1 Action Specs)
# ============================================================================

_RANGE_UNITS_SQ = {"personal": 0, "touch": 1, "close": 7, "medium": 16, "long": 24, "ft": 10}


def compile_spell_to_spec(
    sp: Dict[str, Any],
    cl: int = 6,
    dc_override: Optional[int] = None,
    caster_mod: int = 4,
    uses: int = 1,
) -> Optional[Tuple[str, Any]]:
    """
    Compiles ANY of the 3,037 official `pf1-core` YAML spells directly into an
    executable engine/types.py action (`aoe`, `control`, `heal`, `buff`, `terrain`, or `ranged`).
    """
    name = sp["name"]
    nl = name.lower()
    lvl = int(sp.get("level", 1))
    dc = dc_override if dc_override is not None else (10 + lvl + caster_mod)
    rng_sq = _RANGE_UNITS_SQ.get(sp.get("range_units", "medium"), 12)
    sr = bool(sp.get("sr", True))
    descs = {d.lower() for d in sp.get("descriptors", [])}
    is_mind = ("mindaffecting" in descs) or ("mind-affecting" in descs) or (sp.get("school") == "enc")
    act_t = sp.get("action_type", "")
    tpl_t = sp.get("tpl_type", "")
    tpl_ft = int(sp.get("tpl_size", 0))
    save_t = sp.get("save_type", "") or "ref"
    if save_t not in ("ref", "fort", "will"):
        save_t = "ref"

    # 1. Healing spells
    if act_t == "heal" or ("cure " in nl and "wounds" in nl) or nl == "heal" or "mass cure" in nl:
        h_avg = eval_pf1_formula(sp.get("dmg_formula", ""), {"cl": float(cl)})
        if h_avg < 3.0:
            h_avg = max(5.5, lvl * 7.5 + min(15, cl))
        is_aoe = ("mass" in nl) or (tpl_ft >= 10)
        return ("heal", HealSpec(name, max(1, rng_sq), round(h_avg, 1), is_aoe, max(2, tpl_ft // 5) if is_aoe else 0, uses))

    # 1b. Multi-Stage Summon Spells (`Summon Monster I-IX`, `Summon Nature's Ally I-IX`)
    if "summon monster" in nl or "summon nature's ally" in nl:
        _summon_table = {
            1: ("Eagle", "Celestial", 1),
            2: ("Wolf", "Celestial", 1),
            3: ("Dire Wolf", "Celestial", 1),
            4: ("Dire Boar", "Celestial", 1),
            5: ("Bralani Azata", "", 1),
            6: ("Dire Tiger", "Celestial", 1),
            7: ("Tyrannosaurus", "Celestial", 1),
            8: ("Dire Tiger", "Celestial", 2),
            9: ("Bralani Azata", "Advanced (Quick)", 2),
        }
        tier = max(1, min(9, lvl))
        cname, tpl_n, cnt = _summon_table[tier]
        return (
            "summon",
            SummonSpec(
                name=name, spell_level=lvl, creature_name=cname,
                template_name=tpl_n, count=cnt, range_sq=max(5, rng_sq),
                duration=max(3, min(10, cl)), uses=uses,
            ),
        )

    # 1c. Multi-Stage Polymorph Spells (`Enlarge Person`, `Beast Shape I-IV`, `Elemental Body`, `Giant Form`, `Form of the Dragon`, `Monstrous Physique`)
    if any(k in nl for k in ("enlarge person", "beast shape", "form of the dragon", "giant form", "elemental body", "monstrous physique")):
        if "form of the dragon" in nl:
            tier = 2 if "ii" in nl and "iii" not in nl else (3 if "iii" in nl else 1)
            sz = "Large" if tier >= 2 else "Medium"
            bw = AoESpec(
                name="Dragon Form Breath (fire)", shape="cone", radius_sq=6, range_sq=0,
                dmg=round((6 + 2 * (tier - 1)) * 4.5, 1), dmg_type="fire", dc=dc,
                save_type="ref", half_on_save=True, is_spell=False, subject_to_sr=False,
                uses=1, cooldown=0, spell_level=lvl,
            )
            nat = (
                AttackSpec("Dragon Bite", atk=0, dmg=9.0 if tier >= 2 else 6.5, dmg_type="piercing", materials=frozenset({"magic"})),
                AttackSpec("Dragon Claw", atk=0, dmg=5.5 if tier >= 2 else 4.5, dmg_type="slashing", materials=frozenset({"magic"})),
                AttackSpec("Dragon Claw", atk=0, dmg=5.5 if tier >= 2 else 4.5, dmg_type="slashing", materials=frozenset({"magic"})),
            )
            return ("polymorph", PolymorphSpec(
                name=name, form_name=f"Gold Dragon (Tier {tier})", spell_level=lvl, target_size=sz,
                str_bonus=4 + 2 * (tier - 1), dex_bonus=0, con_bonus=2 + 2 * (tier - 1),
                nac_bonus=4 + 2 * (tier - 1), fly_sq=12, reach_sq=2 if sz == "Large" else 1,
                grant_pounce=False, grant_grab=False, natural_attacks=nat, breath_weapon=bw,
                duration=max(4, cl), uses=uses,
            ))
        if "giant form" in nl:
            nat = (
                AttackSpec("Giant Slam", atk=0, dmg=9.0, dmg_type="bludgeoning", materials=frozenset({"magic"})),
                AttackSpec("Giant Slam", atk=0, dmg=9.0, dmg_type="bludgeoning", materials=frozenset({"magic"})),
            )
            return ("polymorph", PolymorphSpec(
                name=name, form_name="Fire Giant", spell_level=lvl, target_size="Large",
                str_bonus=6, dex_bonus=-2, con_bonus=4, nac_bonus=4, fly_sq=0, reach_sq=2,
                grant_pounce=False, grant_grab=False, natural_attacks=nat, duration=max(4, cl), uses=uses,
            ))
        if "beast shape" in nl or "monstrous physique" in nl:
            is_large = any(k in nl for k in ("ii", "iii", "iv"))
            nat = (
                AttackSpec("Tiger Bite", atk=0, dmg=7.5 if is_large else 5.5, dmg_type="piercing", materials=frozenset({"magic"}), has_grab=is_large),
                AttackSpec("Tiger Claw", atk=0, dmg=5.5 if is_large else 4.5, dmg_type="slashing", materials=frozenset({"magic"})),
                AttackSpec("Tiger Claw", atk=0, dmg=5.5 if is_large else 4.5, dmg_type="slashing", materials=frozenset({"magic"})),
            )
            return ("polymorph", PolymorphSpec(
                name=name, form_name="Dire Tiger" if is_large else "Leopard", spell_level=lvl,
                target_size="Large" if is_large else "Medium",
                str_bonus=4 if is_large else 2, dex_bonus=-2 if is_large else 0, con_bonus=0,
                nac_bonus=4 if is_large else 2, fly_sq=0, reach_sq=2 if is_large else 1,
                grant_pounce=is_large, grant_grab=is_large, natural_attacks=nat, duration=max(4, cl), uses=uses,
            ))
        if "elemental body" in nl:
            nat = (
                AttackSpec("Elemental Slam", atk=0, dmg=7.5, dmg_type="bludgeoning", materials=frozenset({"magic"})),
                AttackSpec("Elemental Slam", atk=0, dmg=7.5, dmg_type="bludgeoning", materials=frozenset({"magic"})),
            )
            return ("polymorph", PolymorphSpec(
                name=name, form_name="Earth Elemental", spell_level=lvl, target_size="Large",
                str_bonus=4, dex_bonus=0, con_bonus=2, nac_bonus=5, fly_sq=0, reach_sq=2,
                natural_attacks=nat, duration=max(4, cl), uses=uses,
            ))
        # Enlarge Person (Lv 1 actual size change — suppressed while polymorphed per Paizo FAQ #v5748eaic9t5u!)
        return ("polymorph", PolymorphSpec(
            name=name, form_name="Enlarged Form", spell_level=lvl, target_size="Large",
            str_bonus=2, dex_bonus=-2, con_bonus=0, nac_bonus=0, fly_sq=0, reach_sq=2,
            natural_attacks=(), duration=max(4, cl), uses=uses, is_size_only=True,
        ))

    # 2. Terrain control spells (Web, Grease, Fog Cloud, Obscuring Mist, Wall of ..., Black Tentacles, Entangle, Sleet Storm)
    if any(k in nl for k in ("web", "grease", "obscuring mist", "fog cloud", "stinking cloud", "sleet storm", "entangle", "wall of", "black tentacles", "spike growth", "acid fog")):
        is_wall = "wall of" in nl
        is_mist = any(k in nl for k in ("mist", "fog", "cloud", "sleet"))
        rad = max(1, min(4, tpl_ft // 5)) if tpl_ft > 0 else 2
        return (
            "terrain",
            TerrainSpec(
                name=name, shape="wall" if is_wall else "burst", radius_sq=rad, range_sq=max(6, rng_sq),
                difficult=(not is_mist and not is_wall) or ("sleet" in nl or "acid fog" in nl),
                concealment=0.50 if is_mist else 0.0,
                blocks_move=is_wall, blocks_los=is_wall,
                dc=dc, save_type=save_t, duration=4, uses=uses, spell_level=lvl,
            ),
        )

    # 3. Direct damage AoE spells (any spell with areaTemplate/area + damage formula, OR multi-target chain/mass damage!)
    dmg_form = sp.get("dmg_formula", "")
    is_multi_dmg = any(k in nl for k in ("chain lightning", "mass ", "storm", "wave", "burst", "blast", "barrage", "swarm", "wail of the banshee", "horrid wilting"))
    if dmg_form and (tpl_t in ("circle", "cone", "ray", "line", "rect") or tpl_ft >= 10 or is_multi_dmg):
        dmg_val = eval_pf1_formula(dmg_form, {"cl": float(cl)})
        if dmg_val >= 3.0:
            shape = "line" if tpl_t in ("ray", "line") else ("cone" if tpl_t == "cone" else "burst")
            rad_sq = max(2, min(12, tpl_ft // 5)) if tpl_ft > 0 else 2
            if shape == "burst":
                rad_sq = min(rad_sq, 3)  # keep bursts tractable on 12x12..30x30 maps
            dtype = "force"
            for dt in sp.get("dmg_types", []):
                dtl = dt.lower()
                if dtl in ENERGY_TYPES:
                    dtype = dtl
                    break
            if dtype == "force":
                for e in ENERGY_TYPES:
                    if e in descs or e in nl:
                        dtype = e
                        break
            half_sv = "half" in sp.get("save_desc", "").lower() or save_t == "ref"
            return (
                "aoe",
                AoESpec(
                    name=name, shape=shape, radius_sq=rad_sq,
                    range_sq=0 if shape in ("line", "cone") else max(10, rng_sq),
                    dmg=round(dmg_val, 1), dmg_type=dtype, dc=dc, save_type=save_t,
                    half_on_save=half_sv, is_spell=True, subject_to_sr=sr,
                    uses=uses, cooldown=0, spell_level=lvl,
                ),
            )

    # 4. Single-target ranged / save damage spells (Scorching Ray, Disintegrate, Finger of Death, Magic Missile, Snowball, Harm)
    if dmg_form and (act_t in ("rsak", "msak", "spellsave") or "missile" in nl or "ray" in nl or "orb" in nl or "snowball" in nl):
        dmg_val = eval_pf1_formula(dmg_form, {"cl": float(cl)})
        if dmg_val >= 2.0:
            dtype = "force"
            for dt in sp.get("dmg_types", []):
                if dt.lower() in ENERGY_TYPES:
                    dtype = dt.lower()
                    break
            if dtype == "force":
                for e in ENERGY_TYPES:
                    if e in descs or e in nl:
                        dtype = e
                        break
            return (
                "ranged",
                AttackSpec(
                    name=name, atk=max(4, cl + 1), dmg=round(dmg_val, 1), dmg_type=dtype,
                    is_touch=True, is_spell=True,
                ),
            )

    # 5. Combat buffs (Haste, Shield, Mage Armor, Barkskin, Blur, Displacement, Mirror Image, Invisibility, Bless, Heroism, Stoneskin, Protection from Evil, Bull's Strength)
    buff_hints = {
        "haste": ("allies", 1, 1, 1, True, 0.0),
        "bless": ("allies", 0, 0, 1, False, 0.0),
        "prayer": ("allies", 0, 0, 1, False, 0.0),
        "good hope": ("allies", 0, 0, 2, False, 0.0),
        "shield of faith": ("self", 2 + cl // 6, 2 + cl // 6, 0, False, 0.0),
        "shield": ("self", 4, 0, 0, False, 0.0),
        "mage armor": ("self", 4, 0, 0, False, 0.0),
        "barkskin": ("self", min(5, 2 + max(0, (cl - 3) // 3)), 0, 0, False, 0.0),
        "blur": ("self", 0, 0, 0, False, 0.20),
        "displacement": ("self", 0, 0, 0, False, 0.50),
        "mirror image": ("self", 0, 0, 0, False, 0.35),
        "greater invisibility": ("self", 0, 0, 0, False, 0.50),
        "invisibility": ("self", 0, 0, 0, False, 0.45),
        "heroism": ("self", 0, 0, 2, False, 0.0),
        "divine favor": ("self", 0, 0, min(3, max(1, cl // 3)), False, 0.0),
        "divine power": ("self", 0, 0, min(6, max(1, cl // 3)), True, 0.0),
        "ironskin": ("self", 4, 0, 0, False, 0.0),
        "protection from evil": ("self", 2, 2, 0, False, 0.0),
        "magic circle against evil": ("allies", 2, 2, 0, False, 0.0),
        "mind blank": ("self", 0, 0, 0, False, 0.0),
        "death ward": ("self", 0, 0, 0, False, 0.0),
        "freedom of movement": ("self", 0, 0, 0, False, 0.0),
        "bull's strength": ("self", 0, 0, 2, False, 0.0),
    }
    for bk, (sc, acb, tacb, atkb, ext, conc) in buff_hints.items():
        if nl == bk:
            m_imgs = min(8, 2 + cl // 3) if bk == "mirror image" else 0
            eff_conc = 0.0 if bk == "mirror image" else conc
            return (
                "buff",
                BuffSpec(
                    name, sc, acb, tacb, atkb, ext, eff_conc,
                    mirror_images=m_imgs, duration=max(4, cl), uses=uses, spell_level=lvl,
                ),
            )

    # Guard against defensive/damage spells falling into control debuff fallback
    if any(k in nl for k in ("mind blank", "wail of the banshee", "magic circle", "protection from", "freedom of movement", "death ward", "stoneskin")):
        return None

    # 6. Offensive Save-or-Suck Control Spells (any spell with negates save + offensive school!)
    sv_d = sp.get("save_desc", "").lower()
    if sp.get("save_type") in ("will", "fort", "ref") and ("negates" in sv_d or "partial" in sv_d) and ("harmless" not in sv_d):
        eff = "staggered"
        if any(k in nl for k in ("hold", "paralyz", "sleep", "slumber", "dominate", "petrif", "flesh to stone", "ghoul touch", "icy prison", "phantasmal killer", "finger of death")):
            eff = "paralyzed"
        elif any(k in nl for k in ("blind", "glitterdust")):
            eff = "blinded"
        elif any(k in nl for k in ("fear", "scare", "panic", "cause fear")):
            eff = "frightened"
        return (
            "control",
            ControlSpec(
                name=name, range_sq=max(6, rng_sq), dc=dc, save_type=save_t, effect=eff,
                duration=2 if eff == "paralyzed" else 3, is_spell=True, subject_to_sr=sr,
                is_mind_affecting=is_mind, uses=uses, spell_level=lvl,
            ),
        )
    return None


# ============================================================================
# 6. Full PF1e System Index (`PF1SystemIndex` + Caching)
# ============================================================================

class PF1SystemIndex:
    """Fast cached index over all 39,156 PF1e system documents on disk."""

    def __init__(self, data: Dict[str, Any]):
        self.spells: Dict[str, Dict[str, Any]] = data["spells"]
        self.spells_lower: Dict[str, Dict[str, Any]] = {k.lower(): v for k, v in self.spells.items()}
        self.buffs: Dict[str, Dict[str, Any]] = data["buffs"]
        self.templates: Dict[str, Dict[str, Any]] = data["templates"]
        self.templates_lower: Dict[str, Dict[str, Any]] = {k.lower(): v for k, v in self.templates.items()}
        self.classes: Dict[str, Dict[str, Any]] = data["classes"]
        self.magic_items: List[Dict[str, Any]] = data["magic_items"]
        self.traps: List[Dict[str, Any]] = data["traps"]
        self.statblock_paths: Dict[str, str] = data["statblock_paths"]
        self.counts: Dict[str, int] = data["counts"]

    @classmethod
    def load_or_build(cls, force_rebuild: bool = False) -> "PF1SystemIndex":
        if CACHE_PATH.exists() and not force_rebuild:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                return cls(json.load(f))
        return cls.build_and_save()

    @classmethod
    def build_and_save(cls) -> "PF1SystemIndex":
        t0 = time.perf_counter()
        spells: Dict[str, Dict[str, Any]] = {}
        for f in (REPO_BASE / "pf1-core/packs/spells").rglob("*.yaml"):
            rec = _extract_spell_yaml(f)
            if rec:
                spells[rec["name"]] = rec

        buffs: Dict[str, Dict[str, Any]] = {}
        for d in (REPO_BASE / "pf1-core/packs/buffs", REPO_BASE / "pf1-content/src/pf-buffs"):
            if d.exists():
                for f in d.rglob("*.yaml"):
                    rec = _extract_buff_yaml(f)
                    if rec and (rec["name"] not in buffs or len(rec["changes"]) > len(buffs[rec["name"]]["changes"])):
                        buffs[rec["name"]] = rec

        templates: Dict[str, Dict[str, Any]] = {}
        for f in (REPO_BASE / "pf1-core/packs/monster-templates").rglob("*.yaml"):
            rec = _extract_template_yaml(f)
            if rec:
                templates[rec["name"]] = rec

        classes: Dict[str, Dict[str, Any]] = {}
        for f in (REPO_BASE / "pf1-core/packs/classes").rglob("*.yaml"):
            rec = _extract_class_yaml(f)
            if rec:
                classes[rec["name"]] = rec

        magic_items: List[Dict[str, Any]] = []
        seen_items: Set[str] = set()
        # Core magic items first (highest structured `changes:` fidelity!)
        for src_lbl, d in (
            ("pf1-core", REPO_BASE / "pf1-core/packs/items/magic-items"),
            ("pf1-content", REPO_BASE / "pf1-content/src/pf-wondrous"),
            ("pf1-content", REPO_BASE / "pf1-content/src/pf-magic-items"),
        ):
            if d.exists():
                for f in d.rglob("*.yaml"):
                    rec = _extract_magic_item_yaml(f, src_lbl)
                    if rec and rec["name"].lower() not in seen_items:
                        seen_items.add(rec["name"].lower())
                        magic_items.append(rec)

        traps: List[Dict[str, Any]] = []
        td = REPO_BASE / "pf1-content/src/pf-traps-and-haunts"
        if td.exists():
            for f in td.rglob("*.yaml"):
                rec = _extract_trap_yaml(f)
                if rec:
                    traps.append(rec)

        # Index all 10,387 statblock-library .yml paths cleanly by `Name [Pack]` and `Name`
        sb_paths: Dict[str, str] = {}
        sb_root = REPO_BASE / "pf1-statblock-library/src"
        sb_count = 0
        if sb_root.exists():
            for f in sb_root.rglob("*.yml"):
                sb_count += 1
                # Fast filename -> clean name key (e.g. `Thrasfyr__CR_17__Wsj8...yml` -> `Thrasfyr (CR 17)`)
                stem = f.stem
                parts = stem.rsplit("_", 1)[0]
                clean = parts.replace("__", " ").replace("_", " ").strip()
                clean = re.sub(r"\s+CR\s+[\d/]+$", "", clean, flags=re.IGNORECASE).strip()
                if clean and clean not in sb_paths:
                    sb_paths[clean] = str(f)
                sb_paths[f"{clean} [{f.parent.name}]"] = str(f)

        # Count remaining reference packs for full census
        feat_count = sum(1 for _ in (REPO_BASE / "pf1-core/packs/feats").rglob("*.yaml")) + sum(
            1 for _ in (REPO_BASE / "pf1-content/src/pf-feats").rglob("*.yaml")
        )
        trait_count = sum(1 for _ in (REPO_BASE / "pf1-content/src/pf-traits").rglob("*.yaml"))
        ca_count = sum(1 for _ in (REPO_BASE / "pf1-core/packs/class-abilities").rglob("*.yaml")) + sum(
            1 for _ in (REPO_BASE / "pf1-content/src/pf-class-abilities").rglob("*.yaml")
        )

        data = {
            "build_s": round(time.perf_counter() - t0, 2),
            "counts": {
                "spells": len(spells),
                "buffs": len(buffs),
                "templates": len(templates),
                "classes": len(classes),
                "magic_items": len(magic_items),
                "traps_and_haunts": len(traps),
                "statblocks": sb_count,
                "feats": feat_count,
                "traits": trait_count,
                "class_abilities": ca_count,
            },
            "spells": spells,
            "buffs": buffs,
            "templates": templates,
            "classes": classes,
            "magic_items": magic_items,
            "traps": traps,
            "statblock_paths": sb_paths,
        }
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return cls(data)

    def lookup_spell(self, name: str) -> Optional[Dict[str, Any]]:
        nl = name.strip().lower()
        if nl in self.spells_lower:
            return self.spells_lower[nl]
        # Strip suffixes like ", greater" or " (dc 16)"
        base = re.sub(r"\s*\([^)]*\)", "", nl).strip()
        return self.spells_lower.get(base)

    def lookup_template(self, name: str) -> Optional[Dict[str, Any]]:
        nl = name.strip().lower()
        if nl in self.templates_lower:
            return self.templates_lower[nl]
        for k, v in self.templates_lower.items():
            if nl in k:
                return v
        return None


# ============================================================================
# 7. Algebraic Monster Template Composer (`apply_template`)
# ============================================================================

_SIZE_LADDER = ["Fine", "Diminutive", "Tiny", "Small", "Medium", "Large", "Huge", "Gargantuan", "Colossal"]


def apply_template(creature: CreatureV2, template_name: str, index: PF1SystemIndex) -> CreatureV2:
    """
    Algebraically composes ANY of the 198 official `pf1-core` monster templates
    onto a `CreatureV2` via `BonusLedger` + exact DR/Energy Resistance formulas.
    """
    tpl = index.lookup_template(template_name)
    if tpl is None:
        raise KeyError(f"Template not found: {template_name}")

    hd_est = max(1.0, round(creature.cr * 1.4))
    ctx = {"cr": float(creature.cr), "hd": hd_est, "cl": max(1.0, float(creature.cr)), "level": hd_est}
    ledger = BonusLedger()
    for ch in tpl.get("changes", []):
        val = eval_pf1_formula(ch["formula"], ctx)
        ledger.add(ch["target"], ch.get("type", "untyped"), val, tpl["name"])

    # Compute ability-derived shifts from str/dex/con/int/wis/cha changes
    d_str = int(round(ledger.total("str") / 2.0))
    d_dex = int(round(ledger.total("dex") / 2.0))
    d_con = int(round(ledger.total("con") / 2.0))
    d_wis = int(round(ledger.total("wis") / 2.0))

    d_ac = int(round(ledger.total("ac") + ledger.total("nac") + ledger.total("aac") + d_dex))
    d_tac = int(round(ledger.total("ac") + d_dex))
    d_atk = int(round(ledger.total("attack") + ledger.total("mattack") + d_str))
    d_dmg = float(ledger.total("damage") + ledger.total("mdamage") + d_str)
    d_hp = int(round(ledger.total("mhp") + d_con * hd_est))
    d_init = int(round(ledger.total("init") + d_dex))
    d_cmd = int(round(ledger.total("cmd") + d_str + d_dex))
    d_fort = int(round(ledger.total("fort") + ledger.total("allSavingThrows") + d_con))
    d_ref = int(round(ledger.total("ref") + ledger.total("allSavingThrows") + d_dex))
    d_will = int(round(ledger.total("will") + ledger.total("allSavingThrows") + d_wis))

    # Special named templates with iconic PF1e size/undead/HP rules
    tlow = tpl["name"].lower()
    new_size = creature.size
    size_step = _parse_int(tpl.get("size_change", "0"), 0)
    if "giant" in tlow and size_step == 0:
        size_step = 1
    elif "young" in tlow and size_step == 0:
        size_step = -1
    if size_step != 0 and creature.size in _SIZE_LADDER:
        idx = max(0, min(len(_SIZE_LADDER) - 1, _SIZE_LADDER.index(creature.size) + size_step))
        new_size = _SIZE_LADDER[idx]
    new_fp = SIZE_FOOTPRINT.get(new_size, creature.footprint)
    new_reach = max(1, creature.reach_sq + (1 if new_fp > creature.footprint else 0))

    # CR offset
    cr_off = eval_pf1_formula(str(tpl.get("cr_offset", "0")), ctx)
    if cr_off == 0.0:
        if "young" in tlow:
            cr_off = -1.0
        elif any(k in tlow for k in ("lich", "vampire", "half-dragon")):
            cr_off = 2.0
        elif any(k in tlow for k in ("advanced", "giant", "fiendish", "celestial")):
            cr_off = 1.0
    if "advanced" in tlow and d_hp == 0:
        d_hp = int(round(2 * hd_est))  # +2 HP/HD from +4 Con in Advanced Simple Template

    # SR
    sr_add = int(round(ledger.total("spellResist")))
    new_sr = max(creature.sr, sr_add) if sr_add >= 10 else (creature.sr + sr_add)

    # DR
    new_dr = creature.dr_amount
    new_dr_byp = set(creature.dr_bypass)
    for dr_rec in tpl.get("dr", []):
        dv = int(round(eval_pf1_formula(dr_rec["formula"], ctx)))
        if dv > new_dr:
            new_dr = dv
            new_dr_byp = set(dr_rec["types"])

    # Energy Resistances
    res_map = dict(creature.energy_resist)
    for er_rec in tpl.get("eres", []):
        ev = int(round(eval_pf1_formula(er_rec["formula"], ctx)))
        if ev > 0:
            for et in er_rec["types"]:
                if et in ENERGY_TYPES:
                    res_map[et] = max(res_map.get(et, 0), ev)

    # Scale attack routines cleanly
    def _scale_atk(a: AttackSpec) -> AttackSpec:
        return replace(a, atk=a.atk + d_atk, dmg=round(max(1.0, a.dmg + d_dmg), 2))

    new_melee = tuple(_scale_atk(a) for a in creature.melee_full)
    new_ms = _scale_atk(creature.melee_single) if creature.melee_single else None
    new_ranged = tuple(replace(a, atk=a.atk + int(round(ledger.total("attack") + d_dex))) for a in creature.ranged_full)
    new_rs = replace(creature.ranged_single, atk=creature.ranged_single.atk + int(round(ledger.total("attack") + d_dex))) if creature.ranged_single else None

    new_ctype = "undead" if any(k in tlow for k in ("skeleton", "zombie", "lich", "vampire")) else creature.ctype
    mind_imm = creature.mind_immune or (new_ctype == "undead")
    morale = 0.0 if new_ctype == "undead" else creature.morale_retreat_hp

    return replace(
        creature,
        name=f"{tpl['name']} {creature.name}",
        cr=round(max(0.25, creature.cr + cr_off), 2),
        ctype=new_ctype,
        size=new_size,
        footprint=new_fp,
        reach_sq=new_reach,
        hp=max(1, creature.hp + d_hp),
        ac=max(5, creature.ac + d_ac),
        touch_ac=max(5, creature.touch_ac + d_tac),
        fort=creature.fort + d_fort,
        ref=creature.ref + d_ref,
        will=creature.will + d_will,
        cmd=creature.cmd + d_cmd,
        init_mod=creature.init_mod + d_init,
        melee_full=new_melee,
        melee_single=new_ms,
        ranged_full=new_ranged,
        ranged_single=new_rs,
        dr_amount=new_dr,
        dr_bypass=frozenset(new_dr_byp),
        energy_resist=tuple(sorted(res_map.items())),
        sr=new_sr,
        mind_immune=mind_imm,
        morale_retreat_hp=morale,
        appearance=replace(creature.appearance, size=new_size, footprint=new_fp),
        tags=creature.tags | frozenset({"templated", tlow.replace(" ", "_")}),
    )


# ============================================================================
# 8. Compile Any Statblock-Library Actor Using the Full 3,037-Spell Engine
# ============================================================================

def compile_statblock_to_creature(path: Path, index: PF1SystemIndex) -> Optional[CreatureV2]:
    """Compiles ANY of the 10,387 `pf1-statblock-library` actors into a full CreatureV2."""
    row = parse_statblock_yml_to_row(path)
    if row is None:
        return None
    cr = float(row["CR"])
    ctype = row["Type"]
    size = row["Size"] if row["Size"] in SIZE_FOOTPRINT else "Medium"
    footprint = SIZE_FOOTPRINT[size]
    hp = max(1, int(row["HP"]))
    ac_raw = str(row.get("AC") or "10")
    ac = _parse_int(ac_raw, 10)
    m_touch = re.search(r"touch\s*(\d+)", ac_raw, re.IGNORECASE)
    touch_ac = int(m_touch.group(1)) if m_touch else min(ac, 10)

    spd_str = str(row.get("Speed") or "30 ft.")
    m_land = re.match(r"\s*(\d+)\s*ft", spd_str, re.IGNORECASE)
    land_sq = max(0, int(m_land.group(1)) // 5) if m_land else 6
    m_fly = re.search(r"fly\s+(\d+)\s*ft", spd_str, re.IGNORECASE)
    fly_sq = max(0, int(m_fly.group(1)) // 5) if m_fly else 0
    reach_sq = max(1, int(row.get("Reach", 5)) // 5)

    abilities = _parse_abilities(row.get("AbilityScores", ""))
    defs = parse_defenses(row, ctype, abilities)
    melee_full, melee_single = parse_attack_line(row.get("Melee", ""), is_ranged=False)
    ranged_full, ranged_single = parse_attack_line(row.get("Ranged", ""), is_ranged=True)

    # Breath weapons + FULL 3,037-SPELL COMPILER lookup on every spell in SLA/SpellsKnown!
    aoes = list(parse_breath_weapon(row.get("SpecialAttacks", ""), "", cr))
    ctrls: List[ControlSpec] = []
    heals: List[HealSpec] = []
    buffs: List[BuffSpec] = []
    terrains: List[TerrainSpec] = []
    extra_ranged = list(ranged_full)

    spell_blob = f"{row.get('SpellLikeAbilities', '')}\n{row.get('SpellsKnown', '')}"
    cl_m = re.search(r"CL\s*(\d+)", spell_blob, re.IGNORECASE)
    cl = int(cl_m.group(1)) if cl_m else max(1, int(round(cr)))
    # Split candidate spell phrases cleanly and look each up in our 3,037-spell index!
    seen_sp: Set[str] = set()
    for chunk in re.split(r"[,;\n—\-]+", spell_blob):
        cand = re.sub(r"\([^)]*\)", "", chunk).strip().lower()
        cand = re.sub(r"^\d+(?:st|nd|rd|th)?\s*", "", cand).strip()
        if len(cand) < 3 or cand in seen_sp:
            continue
        sp_rec = index.lookup_spell(cand)
        if sp_rec is None:
            continue
        seen_sp.add(cand)
        dc_m = re.search(r"DC\s*(\d+)", chunk, re.IGNORECASE)
        dc_ov = int(dc_m.group(1)) if dc_m else None
        compiled = compile_spell_to_spec(sp_rec, cl=cl, dc_override=dc_ov, uses=2 if sp_rec["level"] <= 2 else 1)
        if compiled is None:
            continue
        kind, obj = compiled
        if kind == "aoe" and len(aoes) < 3:
            aoes.append(obj)
        elif kind == "control" and len(ctrls) < 3:
            ctrls.append(obj)
        elif kind == "heal" and len(heals) < 2:
            heals.append(obj)
        elif kind == "buff" and len(buffs) < 2:
            buffs.append(obj)
        elif kind == "terrain" and len(terrains) < 2:
            terrains.append(obj)
        elif kind == "ranged" and len(extra_ranged) < 2:
            extra_ranged.append(obj)

    if extra_ranged and ranged_single is None:
        ranged_full = tuple(extra_ranged)
        ranged_single = extra_ranged[0]

    has_pounce = "pounce" in row.get("SpecialAttacks", "").lower()
    has_grab = any(a.has_grab for a in melee_full) or "grab" in row.get("SpecialAttacks", "").lower()
    has_trip = any(a.has_trip for a in melee_full) or "trip" in row.get("SpecialAttacks", "").lower()
    dom_arch, arch_w = _default_archetype_weights(
        tuple(aoes), tuple(ctrls), ranged_single, fly_sq, reach_sq, has_grab, has_pounce, defs["is_mindless"]
    )
    app = _infer_appearance(
        row["Name"], size, footprint, ctype, fly_sq,
        row.get("Melee", ""), row.get("Ranged", ""), row.get("AC_Mods", ""),
        defs["is_incorporeal"], defs["spell_immune"], bool(aoes or ctrls or heals or buffs or terrains),
    )

    skills_str = row.get("Skills", "")
    def _sk(sn: str, fb: int) -> int:
        ms = re.search(rf"\b{sn}\s*([+-]?\d+)", skills_str, re.IGNORECASE)
        return int(ms.group(1)) if ms else fb
    dex_m = ((abilities.get("dex") or 10) - 10) // 2
    wis_m = ((abilities.get("wis") or 10) - 10) // 2

    return CreatureV2(
        name=row["Name"], cr=cr, ctype=ctype, size=size, footprint=footprint,
        hp=hp, ac=ac, touch_ac=touch_ac, fort=row["Fort"], ref=row["Ref"], will=row["Will"],
        cmd=row["CMD"], init_mod=row["Init"], land_sq=land_sq, fly_sq=fly_sq, reach_sq=reach_sq,
        melee_full=melee_full, melee_single=melee_single,
        ranged_full=ranged_full, ranged_single=ranged_single, ranged_range_sq=12 if ranged_single else 0,
        aoes=tuple(aoes), controls=tuple(ctrls), heals=tuple(heals), buffs=tuple(buffs), terrains=tuple(terrains),
        dr_amount=defs["dr_amount"], dr_bypass=defs["dr_bypass"],
        energy_resist=defs["energy_resist"], energy_immune=defs["energy_immune"],
        sr=defs["sr"], spell_immune=defs["spell_immune"], precision_immune=defs["precision_immune"],
        mind_immune=defs["mind_immune"], is_incorporeal=defs["is_incorporeal"],
        fast_heal=defs["fast_heal"], regen_amount=defs["regen_amount"], regen_suppress=defs["regen_suppress"],
        has_pounce=has_pounce, has_grab=has_grab, has_trip=has_trip,
        aoos_per_round=defs["aoos_per_round"],
        acrobatics_mod=_sk("Acrobatics", dex_m), stealth_mod=_sk("Stealth", dex_m),
        perception_mod=_sk("Perception", max(0, wis_m + int(cr // 2))),
        int_val=abilities.get("int"), wis_val=abilities.get("wis"),
        int_tier=_int_to_tier(abilities.get("int")), is_mindless=defs["is_mindless"],
        knowledge_skill=TYPE_KNOWLEDGE_SKILL.get(ctype, "arcana"),
        morale_retreat_hp=defs["morale_retreat_hp"],
        dom_arch=dom_arch, arch_w=arch_w, appearance=app,
        tags=frozenset({ctype, row["Pack"]}),
    )


# ============================================================================
# 9. Self-Tests
# ============================================================================

def _run_self_tests() -> None:
    # 1. BonusLedger Semilattice Proof
    led = BonusLedger()
    led.add("ac", "deflection", 2, "Ring of Protection +2")
    led.add("ac", "deflection", 3, "Shield of Faith")
    led.add("ac", "dodge", 1, "Dodge")
    led.add("ac", "dodge", 1, "Haste")
    led.add("ac", "untyped", 2, "Flank/Misc")
    assert led.total("ac") == 7.0, f"Expected 3 (max defl) + 2 (sum dodge) + 2 (untyped) = 7, got {led.total('ac')}"
    w = led.wasted_bonuses()
    assert len(w) == 1 and w[0]["source"] == "Ring of Protection +2" and w[0]["wasted_value"] == 2.0

    # 2. Formula evaluator proof
    assert abs(eval_pf1_formula("(min(10, @cl))d6", {"cl": 6}) - 21.0) < 1e-6
    assert abs(eval_pf1_formula("(min(10, @cl))d6", {"cl": 12}) - 35.0) < 1e-6
    assert abs(eval_pf1_formula("min(2, floor((@attributes.hd.total + 1) / 6)) * 5", {"hd": 7}) - 5.0) < 1e-6

    # 3. Build full PF1e system index
    idx = PF1SystemIndex.load_or_build(force_rebuild=True)
    print("Built PF1SystemIndex:", idx.counts)
    assert idx.counts["spells"] >= 3000
    assert idx.counts["templates"] >= 190
    assert idx.counts["statblocks"] >= 10000

    # 4. Universal Spell Compiler test (compile Fireball, Cone of Cold, Glitterdust, Cure Serious Wounds, Web, Haste)
    for sp_nm, exp_kind in [
        ("Fireball", "aoe"),
        ("Cone of Cold", "aoe"),
        ("Glitterdust", "control"),
        ("Cure Serious Wounds", "heal"),
        ("Web", "terrain"),
        ("Haste", "buff"),
    ]:
        sp = idx.lookup_spell(sp_nm)
        assert sp is not None, f"Missing spell {sp_nm}"
        comp = compile_spell_to_spec(sp, cl=10)
        assert comp is not None and comp[0] == exp_kind, f"Bad compile for {sp_nm}: {comp}"
    fb = compile_spell_to_spec(idx.lookup_spell("Fireball"), cl=10)[1]
    assert abs(fb.dmg - 35.0) < 0.1 and fb.dmg_type == "fire" and fb.shape == "burst"

    # 5. Template composition test (apply Fiendish + Advanced onto Dire Wolf!)
    from engine.pf1_ingest import find_creature, load_bestiary_v2
    wolf = find_creature(load_bestiary_v2(), "Dire Wolf")
    adv_wolf = apply_template(wolf, "Advanced (Quick)", idx)
    fiend_wolf = apply_template(wolf, "Fiendish", idx)
    assert adv_wolf.ac == wolf.ac + 4 and adv_wolf.melee_single.atk == wolf.melee_single.atk + 2
    assert fiend_wolf.sr == int(wolf.cr) + 5 and dict(fiend_wolf.energy_resist).get("fire", 0) >= 5

    # 6. Statblock-library live actor compile test (Thrasfyr CR 17 + a Kingmaker actor!)
    sb_sample = Path(next(v for k, v in idx.statblock_paths.items() if "Thrasfyr" in k))
    thras = compile_statblock_to_creature(sb_sample, idx)
    assert thras is not None and thras.cr == 17 and thras.hp == 279 and thras.footprint == 3 and len(thras.aoes) >= 1
    print(f"  Compiled statblock-library actor: {thras.name} CR {thras.cr}, HP {thras.hp}, AC {thras.ac}, AoEs={[a.name for a in thras.aoes]}")
    print("UNIVERSAL PF1E RULES COMPILER: PASS")


if __name__ == "__main__":
    _run_self_tests()
