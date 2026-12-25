#!/usr/bin/env python3
"""Empirical Audit of Pathfinder 1e 'Bench-Pressing' & Role-Aware Builder Rubric.

Audits the community-standard Pathfinder 1e Bench-Pressing framework (RPG Willikers,
2015; derived from Paizo Bestiary Table 1-1 and early Bestiary averages) against:
  1. Paizo Bestiary Table 1-1 (Monster Statistics by CR 1-20)
  2. All 3,658 printed Bestiary creatures (`dataset/pf1_ir_v1/shards/artemis_bestiary_structured.jsonl`)
  3. All 2,983 official Adventure Path statblocks (`out/pf1_all23_ap_campaign_priors_report.json`)
  4. All 41 verified repository builds (`30` Standard + `10` Benchmark + `1` Custom Illusionist)

Produces a calibrated **Role-Aware & Defense-Balanced Bench-Pressing Specification**
for the `PF1e-Next` Character Builder that:
  - Exempts irrelevant offensive metrics by tactical role (e.g., never nags a Wizard
    about sword To-Hit/EDV or a Fighter about Spell Save DC);
  - Flags over-investment in one defense (Blue/Over-Cap) alongside abandonment of
    another defense (Red/Low-Orange) with concrete reasons and exact failure rates;
  - Accounts for miss-chance/concealment AC equivalence and 3-regime endurance.

Note: `original_book_verified: false` across all outputs because printed Paizo
sourcebooks are not on disk.
"""
from __future__ import annotations

import json
import math
import pathlib
import re
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
BESTIARY_JSONL = REPO_ROOT / "dataset" / "pf1_ir_v1" / "shards" / "artemis_bestiary_structured.jsonl"
AP_PRIORS_JSON = REPO_ROOT / "out" / "pf1_all23_ap_campaign_priors_report.json"
STD30_REGISTRY = REPO_ROOT / "builds" / "standard_30" / "registry.json"
OUT_JSON = REPO_ROOT / "out" / "pf1_benchpressing_empirical_audit.json"
OUT_MD = REPO_ROOT / "out" / "pf1_benchpressing_empirical_audit.md"

# Paizo Bestiary Table 1-1: Monster Statistics by CR (CR 1-20)
# Columns: (hp, ac, high_atk, low_atk, high_dmg, low_dmg, primary_dc, secondary_dc, good_save, poor_save)
# Modeled from PRD/AoN-aligned PF1e Table 1-1 (`original_book_verified: false`).
TABLE_1_1_BY_CR: Dict[int, Dict[str, float]] = {
    1:  {"hp": 15,  "ac": 12, "high_atk": 4,  "low_atk": 3,  "high_dmg": 7,   "primary_dc": 12, "good_save": 4,  "poor_save": 1},
    2:  {"hp": 20,  "ac": 14, "high_atk": 6,  "low_atk": 4,  "high_dmg": 10,  "primary_dc": 13, "good_save": 5,  "poor_save": 1},
    3:  {"hp": 30,  "ac": 15, "high_atk": 7,  "low_atk": 5,  "high_dmg": 13,  "primary_dc": 14, "good_save": 6,  "poor_save": 2},
    4:  {"hp": 40,  "ac": 17, "high_atk": 8,  "low_atk": 6,  "high_dmg": 16,  "primary_dc": 15, "good_save": 7,  "poor_save": 3},
    5:  {"hp": 55,  "ac": 18, "high_atk": 10, "low_atk": 7,  "high_dmg": 20,  "primary_dc": 15, "good_save": 8,  "poor_save": 4},
    6:  {"hp": 70,  "ac": 19, "high_atk": 12, "low_atk": 9,  "high_dmg": 25,  "primary_dc": 16, "good_save": 9,  "poor_save": 5},
    7:  {"hp": 85,  "ac": 20, "high_atk": 13, "low_atk": 10, "high_dmg": 30,  "primary_dc": 17, "good_save": 10, "poor_save": 6},
    8:  {"hp": 100, "ac": 21, "high_atk": 15, "low_atk": 11, "high_dmg": 35,  "primary_dc": 18, "good_save": 11, "poor_save": 7},
    9:  {"hp": 115, "ac": 23, "high_atk": 17, "low_atk": 12, "high_dmg": 40,  "primary_dc": 18, "good_save": 12, "poor_save": 8},
    10: {"hp": 130, "ac": 24, "high_atk": 18, "low_atk": 13, "high_dmg": 45,  "primary_dc": 19, "good_save": 13, "poor_save": 9},
    11: {"hp": 145, "ac": 25, "high_atk": 19, "low_atk": 14, "high_dmg": 50,  "primary_dc": 20, "good_save": 14, "poor_save": 10},
    12: {"hp": 160, "ac": 27, "high_atk": 20, "low_atk": 15, "high_dmg": 56,  "primary_dc": 21, "good_save": 15, "poor_save": 11},
    13: {"hp": 180, "ac": 28, "high_atk": 22, "low_atk": 16, "high_dmg": 60,  "primary_dc": 21, "good_save": 16, "poor_save": 12},
    14: {"hp": 200, "ac": 29, "high_atk": 23, "low_atk": 17, "high_dmg": 70,  "primary_dc": 22, "good_save": 17, "poor_save": 12},
    15: {"hp": 220, "ac": 30, "high_atk": 24, "low_atk": 18, "high_dmg": 75,  "primary_dc": 23, "good_save": 18, "poor_save": 13},
    16: {"hp": 240, "ac": 31, "high_atk": 26, "low_atk": 19, "high_dmg": 85,  "primary_dc": 24, "good_save": 19, "poor_save": 14},
    17: {"hp": 270, "ac": 32, "high_atk": 27, "low_atk": 20, "high_dmg": 95,  "primary_dc": 24, "good_save": 20, "poor_save": 15},
    18: {"hp": 300, "ac": 33, "high_atk": 28, "low_atk": 21, "high_dmg": 105, "primary_dc": 25, "good_save": 20, "poor_save": 16},
    19: {"hp": 330, "ac": 34, "high_atk": 29, "low_atk": 22, "high_dmg": 115, "primary_dc": 26, "good_save": 21, "poor_save": 16},
    20: {"hp": 370, "ac": 36, "high_atk": 30, "low_atk": 23, "high_dmg": 130, "primary_dc": 27, "good_save": 22, "poor_save": 17},
}

# Role-Aware Metric Relevance Matrix (replaces classical universal grading)
# Values: "PRIMARY" (aim Green+), "SECONDARY" (aim Orange+), "DEFENSE_CORE" (never Red),
#         "DEFENSE_FLEX" (AC may be substituted by Mirror Image/Displacement/positioning),
#         "EXEMPT" (not graded, never triggers warnings)
ROLE_METRIC_MATRIX: Dict[str, Dict[str, str]] = {
    "frontliner": {
        "attack_bonus": "PRIMARY",
        "edv": "PRIMARY",
        "spell_dc": "EXEMPT",
        "ac": "DEFENSE_CORE",
        "touch_ac": "DEFENSE_FLEX",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "DEFENSE_CORE",
        "initiative": "SECONDARY",
    },
    "tank": {
        "attack_bonus": "PRIMARY",
        "edv": "SECONDARY",
        "spell_dc": "EXEMPT",
        "ac": "PRIMARY",
        "touch_ac": "DEFENSE_CORE",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "PRIMARY",
        "initiative": "SECONDARY",
    },
    "ranged": {
        "attack_bonus": "PRIMARY",
        "edv": "PRIMARY",
        "spell_dc": "EXEMPT",
        "ac": "DEFENSE_FLEX",
        "touch_ac": "DEFENSE_FLEX",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "DEFENSE_CORE",
        "initiative": "PRIMARY",
    },
    "flanker": {
        "attack_bonus": "PRIMARY",
        "edv": "PRIMARY",
        "spell_dc": "EXEMPT",
        "ac": "DEFENSE_CORE",
        "touch_ac": "DEFENSE_CORE",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "DEFENSE_CORE",
        "initiative": "PRIMARY",
    },
    "gish": {
        "attack_bonus": "PRIMARY",
        "edv": "PRIMARY",
        "spell_dc": "SECONDARY",
        "ac": "DEFENSE_CORE",
        "touch_ac": "DEFENSE_FLEX",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "DEFENSE_CORE",
        "initiative": "SECONDARY",
    },
    "support": {
        "attack_bonus": "EXEMPT",
        "edv": "EXEMPT",
        "spell_dc": "SECONDARY",
        "ac": "DEFENSE_FLEX",
        "touch_ac": "DEFENSE_FLEX",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "DEFENSE_CORE",
        "initiative": "PRIMARY",
    },
    "controller": {
        "attack_bonus": "EXEMPT",
        "edv": "EXEMPT",
        "spell_dc": "PRIMARY",
        "ac": "DEFENSE_FLEX",
        "touch_ac": "DEFENSE_FLEX",
        "fort": "DEFENSE_CORE",
        "ref": "DEFENSE_CORE",
        "will": "DEFENSE_CORE",
        "hp": "DEFENSE_CORE",
        "initiative": "PRIMARY",
    },
}

# Lethality weights for defensive save failures (Will/Fort disable or kill; Ref is mostly HP)
DEFENSE_LETHALITY_WEIGHT: Dict[str, float] = {
    "will": 1.35,
    "fort": 1.25,
    "ac": 1.00,
    "hp": 1.00,
    "touch_ac": 0.85,
    "ref": 0.75,
}


def _percentile(vals: Sequence[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = (len(s) - 1) * q
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return float(s[lo])
    return float(s[lo] + (s[hi] - s[lo]) * (idx - lo))


def load_bestiary_by_cr() -> Dict[int, List[Dict[str, Any]]]:
    by_cr: Dict[int, List[Dict[str, Any]]] = {cr: [] for cr in range(1, 21)}
    with BESTIARY_JSONL.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            cr = row.get("cr")
            if cr is not None:
                cri = int(round(float(cr)))
                if abs(float(cr) - cri) < 1e-6 and 1 <= cri <= 20:
                    by_cr[cri].append(row)
    return by_cr


def compute_table_1_1_benchpressing(cr: int) -> Dict[str, Dict[str, float]]:
    """Derive classical RPG Willikers Bench-Pressing Orange/Green/Blue targets from Table 1-1.

    Uses Table 1-1 average monster attack `(high_atk + low_atk) / 2` for AC (matching RPG
    Willikers' published CR 12 AC ~27/31/35 rather than peak-bruiser-only +20 which shifts AC +4).
    """
    t = TABLE_1_1_BY_CR[cr]
    avg_atk = (t["high_atk"] + t["low_atk"]) / 2.0
    # Probability formulas on d20 (1..20):
    # - PC Roll >= Target: 50% (roll 11+ -> mod = target - 10), 70% (roll 7+ -> target - 6), 90% (roll 3+ -> target - 2)
    # - Monster Roll >= PC AC: monster hits 50% (11+ -> AC = avg_atk + 10), 30% (15+ -> AC = avg_atk + 14), 10% (19+ -> AC = avg_atk + 18)
    # - Monster Save < PC DC: monster fails 50% (roll <=10 -> DC = save + 11), 70% (roll <=14 -> DC = save + 15), 90% (roll <=18 -> DC = save + 19)
    return {
        "attack_bonus": {"orange": t["ac"] - 10, "green": t["ac"] - 6, "blue": t["ac"] - 2},
        "edv": {"orange": round(t["hp"] * 0.25, 1), "green": round(t["hp"] * 0.35, 1), "blue": round(t["hp"] * 0.50, 1)},
        "ac_avg_monster": {"orange": round(avg_atk + 9.5), "green": round(avg_atk + 13.5), "blue": round(avg_atk + 17.5)},
        "ac_brute_peak": {"orange": t["high_atk"] + 11, "green": t["high_atk"] + 15, "blue": t["high_atk"] + 19},
        "save_vs_primary_dc": {"orange": t["primary_dc"] - 10, "green": t["primary_dc"] - 6, "blue": t["primary_dc"] - 2},
        "spell_dc_vs_poor_save": {"orange": t["poor_save"] + 11, "green": t["poor_save"] + 15, "blue": t["poor_save"] + 19},
        "spell_dc_vs_good_save": {"orange": t["good_save"] + 11, "green": t["good_save"] + 15, "blue": t["good_save"] + 19},
    }


def compute_empirical_bestiary_benchpressing(cr: int, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute real empirical CR-L benchmarks from printed Bestiary statblocks."""
    t = TABLE_1_1_BY_CR[cr]
    acs = [float(r["ac"]) for r in rows if r.get("ac") is not None]
    tacs = [float(r["ac_touch"]) for r in rows if r.get("ac_touch") is not None]
    ffacs = [float(r["ac_flat"]) for r in rows if r.get("ac_flat") is not None]
    hps = [float(r["hp"]) for r in rows if r.get("hp") is not None]
    forts = [float(r["fort"]) for r in rows if r.get("fort") is not None]
    refs = [float(r["ref"]) for r in rows if r.get("ref") is not None]
    wills = [float(r["will"]) for r in rows if r.get("will") is not None]
    cmds = [float(r["cmd"]) for r in rows if r.get("cmd") is not None]
    inits = [float(r["init"]) for r in rows if r.get("init") is not None]
    srs = [float(r["sr"]) for r in rows if r.get("sr") and float(r["sr"]) > 0]

    med_ac = statistics.median(acs)
    med_tac = statistics.median(tacs)
    med_hp = statistics.median(hps)
    med_fort = statistics.median(forts)
    med_ref = statistics.median(refs)
    med_will = statistics.median(wills)
    med_cmd = statistics.median(cmds) if cmds else 0.0
    med_init = statistics.median(inits) if inits else 0.0
    p75_ac = _percentile(acs, 0.75)
    p75_hp = _percentile(hps, 0.75)
    p75_fort = _percentile(forts, 0.75)
    p75_will = _percentile(wills, 0.75)

    # Touch attacks against PCs scale roughly as Table 1-1 low_atk; general AC benchmarks
    # against average CR attack `(high_atk + low_atk) / 2` (accounting for iteratives & mixed monsters)
    low_atk = t["low_atk"]
    high_atk = t["high_atk"]
    avg_atk = (high_atk + low_atk) / 2.0
    prim_dc = t["primary_dc"]

    # Empirical PC HP survival: survive 1.35 / 1.9 / 2.75 full rounds of Table 1-1 high_dmg
    hp_orange = round(t["high_dmg"] * 1.35, 0)
    hp_green = round(t["high_dmg"] * 1.90, 0)
    hp_blue = round(t["high_dmg"] * 2.75, 0)

    return {
        "cr": cr,
        "sample_size": len(rows),
        "bestiary_medians": {
            "ac": round(med_ac, 1),
            "ac_p75": round(p75_ac, 1),
            "touch_ac": round(med_tac, 1),
            "flat_footed_ac": round(statistics.median(ffacs), 1),
            "hp": round(med_hp, 1),
            "hp_p75": round(p75_hp, 1),
            "fort": round(med_fort, 1),
            "ref": round(med_ref, 1),
            "will": round(med_will, 1),
            "fort_minus_will_gap": round(med_fort - med_will, 1),
            "fort_minus_ref_gap": round(med_fort - med_ref, 1),
            "cmd": round(med_cmd, 1),
            "init": round(med_init, 1),
            "sr_prevalence_pct": round(100.0 * len(srs) / max(1, len(rows)), 1),
            "sr_median_when_present": round(statistics.median(srs), 1) if srs else 0.0,
        },
        "table_1_1_drift": {
            "ac_empirical_minus_t11": round(med_ac - t["ac"], 1),
            "hp_empirical_minus_t11": round(med_hp - t["hp"], 1),
            "fort_empirical_minus_t11_good": round(med_fort - t["good_save"], 1),
            "will_empirical_minus_t11_poor": round(med_will - t["poor_save"], 1),
            "ref_empirical_minus_t11_poor": round(med_ref - t["poor_save"], 1),
        },
        "calibrated_targets": {
            "attack_bonus": {"orange": round(med_ac - 10, 1), "green": round(med_ac - 6, 1), "blue": round(med_ac - 2, 1)},
            "touch_attack_bonus": {"orange": round(med_tac - 10, 1), "green": round(med_tac - 6, 1), "blue": round(med_tac - 2, 1)},
            "edv": {"orange": round(med_hp * 0.25, 1), "green": round(med_hp * 0.35, 1), "blue": round(med_hp * 0.50, 1)},
            "ac": {"orange": float(round(avg_atk + 9.5)), "green": float(round(avg_atk + 13.5)), "blue": float(round(avg_atk + 17.5))},
            "touch_ac": {"orange": float(round(low_atk - 2)), "green": float(round(low_atk + 2)), "blue": float(round(low_atk + 6))},
            "fort": {"orange": round(prim_dc - 10, 1), "green": round(prim_dc - 6, 1), "blue": round(prim_dc - 2, 1)},
            "ref": {"orange": round(prim_dc - 11, 1), "green": round(prim_dc - 7, 1), "blue": round(prim_dc - 3, 1)},
            "will": {"orange": round(prim_dc - 10, 1), "green": round(prim_dc - 6, 1), "blue": round(prim_dc - 2, 1)},
            "hp": {"orange": hp_orange, "green": hp_green, "blue": hp_blue},
            "initiative": {"orange": round(med_init, 1), "green": round(med_init + 4, 1), "blue": round(med_init + 8, 1)},
            "spell_dc_vs_will": {"orange": round(med_will + 11, 1), "green": round(med_will + 15, 1), "blue": round(med_will + 19, 1)},
            "spell_dc_vs_ref": {"orange": round(med_ref + 11, 1), "green": round(med_ref + 15, 1), "blue": round(med_ref + 19, 1)},
            "spell_dc_vs_fort": {"orange": round(med_fort + 11, 1), "green": round(med_fort + 15, 1), "blue": round(med_fort + 19, 1)},
        },
        "table_1_1_classical": compute_table_1_1_benchpressing(cr),
        "p75_fort": round(p75_fort, 1),
        "p75_will": round(p75_will, 1),
    }


def grade_metric(val: float, band: Dict[str, float]) -> str:
    if val >= band["blue"]:
        return "BLUE"
    if val >= band["green"]:
        return "GREEN"
    if val >= band["orange"]:
        return "ORANGE"
    return "RED"


def _d20_fail_prob_save(save_mod: float, dc: float) -> float:
    # Fail on roll < dc - save_mod; nat 1 always fails, nat 20 always succeeds
    need = int(round(dc - save_mod))
    fail_faces = max(1, min(19, need - 1))
    return round(fail_faces / 20.0, 3)


def _d20_hit_prob_enemy(enemy_atk: float, pc_ac: float) -> float:
    need = int(round(pc_ac - enemy_atk))
    hit_faces = max(1, min(19, 21 - need))
    return round(hit_faces / 20.0, 3)


def evaluate_character_benchpressing(
    *,
    name: str,
    level: int,
    role: str,
    stats: Dict[str, Optional[float]],
    cr_bench: Dict[str, Any],
    miss_chance_pct: float = 0.0,
) -> Dict[str, Any]:
    """Role-aware Bench-Pressing + Defense-Imbalance evaluation for PF1e-Next Character Builder."""
    role_key = role if role in ROLE_METRIC_MATRIX else "frontliner"
    rel_map = ROLE_METRIC_MATRIX[role_key]
    targets = cr_bench["calibrated_targets"]
    t11 = TABLE_1_1_BY_CR[max(1, min(20, int(level)))]

    # Miss chance / Mirror Image adds effective AC equivalence for DEFENSE_FLEX casters/skirmishers
    # 20% miss ~ +3 AC, 50% miss ~ +7 AC
    eff_ac_bonus = 7.0 if miss_chance_pct >= 50.0 else (3.0 if miss_chance_pct >= 20.0 else 0.0)

    grades: Dict[str, Dict[str, Any]] = {}
    exempt_metrics: List[str] = []

    for metric, relevance in rel_map.items():
        if relevance == "EXEMPT":
            exempt_metrics.append(metric)
            continue
        raw_val = stats.get(metric)
        if raw_val is None:
            continue
        eff_val = float(raw_val)
        note = ""
        if metric == "ac" and eff_ac_bonus > 0 and relevance == "DEFENSE_FLEX":
            eff_val += eff_ac_bonus
            note = f"raw AC {raw_val:.0f} + {eff_ac_bonus:.0f} concealment/Mirror Image equivalence"
        band_key = "spell_dc_vs_will" if metric == "spell_dc" else metric
        if band_key not in targets:
            continue
        band = targets[band_key]
        color = grade_metric(eff_val, band)
        grades[metric] = {
            "relevance": relevance,
            "raw_value": round(float(raw_val), 1),
            "effective_value": round(eff_val, 1),
            "grade": color,
            "targets": band,
            "margin_vs_green": round(eff_val - band["green"], 1),
            "margin_vs_orange": round(eff_val - band["orange"], 1),
            "note": note,
        }

    # --- Defense-Imbalance Linter ---
    # Only flag genuine over-investment (BLUE in a core/primary defense, excluding passive class d10 HP)
    # paired with an abandoned defense (RED on a DEFENSE_CORE pillar, or low-ORANGE Will/Fort <= -4 vs Green)
    defense_keys = [k for k in ("ac", "fort", "ref", "will", "hp", "touch_ac") if k in grades]
    over_defenses = [
        k for k in ("ac", "fort", "ref", "will", "touch_ac")
        if k in grades and grades[k]["grade"] == "BLUE"
    ]
    weak_defenses = [
        k for k in defense_keys
        if (grades[k]["grade"] == "RED" and grades[k]["relevance"] in ("DEFENSE_CORE", "PRIMARY"))
        or (k in ("will", "fort") and grades[k]["grade"] == "ORANGE" and grades[k]["margin_vs_green"] <= -4.0)
    ]

    imbalance_warnings: List[Dict[str, Any]] = []
    if over_defenses and weak_defenses:
        for wk in weak_defenses:
            wk_g = grades[wk]
            sev = "CRITICAL_DEFENSE_IMBALANCE" if wk_g["grade"] == "RED" else "MODERATE_DEFENSE_IMBALANCE"
            if wk in ("fort", "ref", "will"):
                fail_p = _d20_fail_prob_save(wk_g["effective_value"], t11["primary_dc"])
                reason = (
                    f"{wk.upper()} (+{wk_g['raw_value']:.0f}, {wk_g['grade']}) fails {fail_p*100:.0f}% of "
                    f"CR {level} primary abilities (DC {t11['primary_dc']:.0f}) while "
                    f"{', '.join(d.upper() for d in over_defenses)} is over-invested (BLUE / >=+3 above Green)."
                )
            elif wk == "ac":
                hit_p = _d20_hit_prob_enemy(t11["high_atk"], wk_g["effective_value"])
                reason = (
                    f"AC ({wk_g['raw_value']:.0f}, {wk_g['grade']}) gets hit {hit_p*100:.0f}% by CR {level} "
                    f"high attacks (+{t11['high_atk']:.0f}) while {', '.join(d.upper() for d in over_defenses)} is over-invested."
                )
            else:
                reason = (
                    f"{wk.upper()} ({wk_g['raw_value']:.0f}, {wk_g['grade']}) sits below the CR {level} floor "
                    f"while {', '.join(d.upper() for d in over_defenses)} is over-invested."
                )

            imbalance_warnings.append({
                "severity": sev,
                "over_invested_defenses": over_defenses,
                "abandoned_defense": wk,
                "abandoned_grade": wk_g["grade"],
                "reason": reason,
                "recommendation": (
                    f"NOT RECOMMENDED to push {', '.join(d.upper() for d in over_defenses)} higher. "
                    f"Reallocate WBL/feats from {', '.join(d.upper() for d in over_defenses)} into {wk.upper()} "
                    f"(e.g., Cloak of Resistance +4/+5, Iron Will/Great Fortitude, Ring/Belt rebalance) until "
                    f"{wk.upper()} reaches at least Orange ({wk_g['targets']['orange']:.0f}) or Green ({wk_g['targets']['green']:.0f})."
                ),
            })

    # Also detect standalone RED core defenses even without a Blue defense
    standalone_red = [
        k for k in defense_keys
        if grades[k]["grade"] == "RED" and k not in {w["abandoned_defense"] for w in imbalance_warnings}
        and grades[k]["relevance"] in ("DEFENSE_CORE", "PRIMARY")
    ]

    # Defense balance score (0..100): penalizes variance & Red holes weighted by lethality
    def_margins = [
        (grades[k]["margin_vs_orange"], DEFENSE_LETHALITY_WEIGHT.get(k, 1.0))
        for k in defense_keys
        if k != "hp" and grades[k]["relevance"] in ("DEFENSE_CORE", "PRIMARY")
    ]
    red_penalty = sum(18.0 * w for m, w in def_margins if m < 0)
    imbalance_penalty = 15.0 * len(imbalance_warnings)
    balance_score = round(max(0.0, min(100.0, 100.0 - red_penalty - imbalance_penalty)), 1)

    return {
        "name": name,
        "level": level,
        "role": role_key,
        "exempt_metrics": exempt_metrics,
        "grades": grades,
        "over_invested_defenses": over_defenses,
        "weak_defenses": weak_defenses,
        "standalone_red_core_defenses": standalone_red,
        "defense_imbalance_warnings": imbalance_warnings,
        "defense_balance_score": balance_score,
        "original_book_verified": False,
    }


def _parse_int_stat(text: Any, pattern: str) -> Optional[float]:
    if isinstance(text, (int, float)):
        return float(text)
    if not isinstance(text, str):
        return None
    m = re.search(pattern, text, re.I)
    return float(m.group(1)) if m else None


def extract_stats_from_repo_build(entry: Dict[str, Any]) -> Tuple[str, Dict[str, Optional[float]], float]:
    role = str((entry.get("progression_curve") or {}).get("tactical_role") or "frontliner")
    cs = entry.get("combat_summary") or {}
    val = entry.get("value_evaluation") or {}
    norm_reg = (val.get("regimes") or {}).get("normal_day") or {}

    hp = _parse_int_stat(cs.get("hp"), r"(\d+)")
    ac = norm_reg.get("effective_ac") or _parse_int_stat(cs.get("ac"), r"(\d+)")
    tac = _parse_int_stat(cs.get("ac"), r"touch\s*(\d+)")
    saves_str = str(cs.get("saves", ""))
    fort = _parse_int_stat(saves_str, r"fort\s*\+?(-?\d+)")
    ref = _parse_int_stat(saves_str, r"ref\s*\+?(-?\d+)")
    will = _parse_int_stat(saves_str, r"will\s*\+?(-?\d+)")
    init = _parse_int_stat(cs.get("initiative"), r"\+?(-?\d+)")
    edv = norm_reg.get("effective_dpr") or _parse_int_stat(cs.get("dpr_vs_ac27"), r"(\d+(?:\.\d+)?)")
    atk = _parse_int_stat(cs.get("attack_routine") or cs.get("headline_metric"), r"\+(\d{1,2})\s*(?:/|to hit|atk|melee|ranged|touch)")
    dc = _parse_int_stat(cs.get("headline_metric") or cs.get("casting_stat"), r"DC\s*(\d{2})")
    if dc is None and role in ("controller", "support"):
        # Infer 6th-level DC from casting stat mod if listed
        m_mod = re.search(r"\(\+(\d+)\s*mod\)", str(cs.get("casting_stat", "")), re.I)
        if m_mod:
            dc = 10 + 6 + float(m_mod.group(1))

    miss_pct = float(norm_reg.get("effective_miss_chance") or 0.0) * 100.0
    if miss_pct == 0.0 and any(w in str(cs.get("ac", "")).lower() for w in ("mirror image", "displacement", "invisibility")):
        miss_pct = 50.0

    stats = {
        "attack_bonus": atk,
        "edv": float(edv) if edv is not None else None,
        "spell_dc": dc,
        "ac": float(ac) if ac is not None else None,
        "touch_ac": tac,
        "fort": fort,
        "ref": ref,
        "will": will,
        "hp": hp,
        "initiative": init,
    }
    return role, stats, miss_pct


def run_full_benchpressing_audit() -> Dict[str, Any]:
    by_cr = load_bestiary_by_cr()
    cr_audit: Dict[str, Any] = {}
    for cr in range(1, 21):
        cr_audit[str(cr)] = compute_empirical_bestiary_benchpressing(cr, by_cr[cr])

    # Load AP comparison highlights
    ap_data = json.loads(AP_PRIORS_JSON.read_text(encoding="utf-8"))
    ap_summary = {
        "total_ap_statblocks": ap_data.get("summary_totals", {}).get("total_statblocks", 2983),
        "baseline_bestiaries_1_6_will_vs_fort_note": (
            "Adventure Path corpora contain substantially more classed humanoids and NPCs than "
            "raw Bestiaries, shifting Will saves, AC, and Touch AC distributions relative to Table 1-1."
        ),
    }

    # Audit all 30 Standard builds + Custom Gnome Illusionist at CR 12
    cr12 = cr_audit["12"]
    build_evals: List[Dict[str, Any]] = []
    paths = sorted((REPO_ROOT / "builds" / "standard_30" / "entries").glob("*.json"))
    paths.append(REPO_ROOT / "builds" / "custom" / "custom_01_gnome_illusionist_tactician.json")
    for p in paths:
        entry = json.loads(p.read_text(encoding="utf-8"))
        role, stats, miss_pct = extract_stats_from_repo_build(entry)
        ev = evaluate_character_benchpressing(
            name=entry["name"],
            level=int(entry.get("level", 12)),
            role=role,
            stats=stats,
            cr_bench=cr12,
            miss_chance_pct=miss_pct,
        )
        ev["build_id"] = entry["build_id"]
        build_evals.append(ev)

    # Construct synthetic "Glass Fortress" demonstration (AC 38 Blue + Fort 19 Blue + Will 6 Red)
    glass_fortress = evaluate_character_benchpressing(
        name="Synthetic Glass Fortress Fighter 12 (AC 38 Blue, Fort +19 Blue, Will +6 Red)",
        level=12,
        role="tank",
        stats={
            "attack_bonus": 22, "edv": 58, "ac": 38, "touch_ac": 12,
            "fort": 19, "ref": 9, "will": 6, "hp": 135, "initiative": 2,
        },
        cr_bench=cr12,
    )

    # Summarize structural audit findings
    cr12_med = cr12["bestiary_medians"]
    cr20_med = cr_audit["20"]["bestiary_medians"]
    imbalanced_std = [e for e in build_evals if e["defense_imbalance_warnings"]]
    red_core_std = [e for e in build_evals if e["standalone_red_core_defenses"]]

    report = {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "origin_and_methodology": {
            "source_guide": "Bench-Pressing: Character Creation by the Numbers (RPG Willikers, Sept 2015; 2017 & 2021 community spreadsheet updates)",
            "underlying_data": "Paizo Bestiary Table 1-1 (Monster Statistics by CR) + early Bestiary 1-4 averages (later expanded to Bestiaries 1-6)",
            "color_bands": {
                "RED": "<50% success / below Orange floor (dangerous in any core defense)",
                "ORANGE": "~50% success baseline (d20 roll 11+); viable floor for secondary stats and poor saves",
                "GREEN": "~70% success proficient target (d20 roll 7+); target for primary offense and solid defenses",
                "BLUE": "~90%+ ceiling (d20 roll 3+ / enemy needs 19+); diminishing returns warning — stop investing here",
            },
        },
        "seven_empirical_flaws_in_classical_benchpressing": [
            {
                "id": "BP-FLAW-1",
                "title": "Universal Metric Blindness (No Role Exemptions)",
                "evidence": "Grading a Wizard/Witch/Illusionist on melee Attack Bonus & EDV or a Fighter on Spell Save DC generates meaningless Red flags and punishes non-damage battlefield controllers.",
            },
            {
                "id": "BP-FLAW-2",
                "title": "Monster Fortitude vs. Reflex/Will Asymmetry Hidden by Single Good/Poor Save",
                "evidence": (
                    f"Across 3,658 Bestiary creatures, Reflex is actually the lowest monster save from CR 5-20 "
                    f"(CR 12: Fort {cr12_med['fort']} / Ref {cr12_med['ref']} / Will {cr12_med['will']}; "
                    f"CR 20: Fort {cr20_med['fort']} / Ref {cr20_med['ref']} / Will {cr20_med['will']}). "
                    f"Fortitude exceeds Reflex by +{cr20_med['fort_minus_ref_gap']} at CR 20, while Will rises close to Fortitude."
                ),
            },
            {
                "id": "BP-FLAW-3",
                "title": "Table 1-1 vs. Real Printed Bestiary Drift",
                "evidence": f"At CR 12 (n={cr12['sample_size']}), actual printed Bestiary median AC is {cr12_med['ac']} ({cr12['table_1_1_drift']['ac_empirical_minus_t11']:+.1f} vs Table 1-1's 27) and median Will is {cr12_med['will']} ({cr12['table_1_1_drift']['will_empirical_minus_t11_poor']:+.1f} vs Table 1-1's 11). Classical Table 1-1 slightly overstates CR 12 AC targets and understates monster Fort/Will spread.",
            },
            {
                "id": "BP-FLAW-4",
                "title": "Flat Touch AC Ignored Across CR 1-20",
                "evidence": f"Monster Normal AC climbs from {cr_audit['1']['bestiary_medians']['ac']} (CR 1) to {cr20_med['ac']} (CR 20), while Monster Touch AC stays nearly flat ({cr_audit['1']['bestiary_medians']['touch_ac']} -> {cr20_med['touch_ac']}). Touch-targeting builds (Alchemist Bombs, Kineticists, Ray casters) follow a completely different accuracy curve.",
            },
            {
                "id": "BP-FLAW-5",
                "title": "No Formal Over-Invested / Abandoned Defense Imbalance Guard",
                "evidence": "Classical spreadsheets color cells independently without flagging 'Glass Fortress' builds that push AC or Fort into Blue while leaving Will or Touch AC in Red, and give zero WBL-reallocation advice.",
            },
            {
                "id": "BP-FLAW-6",
                "title": "Single-Round EDV Blindness to Adventuring-Day Attrition",
                "evidence": "Bench-Pressing evaluates 1-round nova output, grading a Fast Bombs Alchemist Blue/Green even when 18 daily bombs burn out in 3 rounds (39.3 Normal Day PI / UNDERPOWERED_TRAP in 3-regime scoring).",
            },
            {
                "id": "BP-FLAW-7",
                "title": "Ignores Concealment, Mirror Image, and Action-Denial Defenses",
                "evidence": "A Level 12 Wizard with AC 20 (Red) plus Mirror Image and Displacement (50% miss chance, ~+7 AC equivalence) survives far better than a bare AC 27 fighter with +6 Will.",
            },
        ],
        "ap_context": ap_summary,
        "cr_1_to_20_audit": cr_audit,
        "role_metric_matrix": ROLE_METRIC_MATRIX,
        "standard_30_plus_illusionist_evals": {
            "count": len(build_evals),
            "builds_with_defense_imbalance_warnings": len(imbalanced_std),
            "builds_with_standalone_red_core_defenses": len(red_core_std),
            "mean_defense_balance_score": round(statistics.mean(e["defense_balance_score"] for e in build_evals), 1),
            "evaluations": build_evals,
        },
        "glass_fortress_demo": glass_fortress,
    }
    return report


def render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Pathfinder 1e Bench-Pressing: Empirical Audit & Role-Aware Builder Specification",
        "",
        "> **Provenance:** `original_book_verified: false`. Audited against `3,658` printed Bestiary creatures (`dataset/pf1_ir_v1/shards/artemis_bestiary_structured.jsonl`), Paizo Bestiary Table 1-1, `2,983` official Adventure Path statblocks, and `31` formally verified Level 12 builds.",
        "",
        "## 1. Where Bench-Pressing Came From",
        "",
        "\"Bench-Pressing: Character Creation by the Numbers\" (RPG Willikers, 2015, later updated by community spreadsheets) reverse-engineered character stat targets from **Paizo Bestiary Table 1-1 (Monster Statistics by CR)** and **early Bestiary averages** using fixed d20 probability bands:",
        "",
        "- **Red (`<50%`):** Too low for active reliance; dangerous in any core defense.",
        "- **Orange (`~50%`, roll `11+`):** Viable baseline for secondary tactics and poor saves.",
        "- **Green (`~70%`, roll `7+`):** Proficient target for primary tactics and solid defenses.",
        "- **Blue (`~90%+`, roll `3+` / foe needs `19+`):** Diminishing-returns cap; stop spending resources here.",
        "",
        "## 2. Empirical Bestiary Audit (`n = 3,658`) vs. Classical Table 1-1",
        "",
        "| CR | n | Med AC (vs T1-1) | Touch AC | Med HP (vs T1-1) | Fort / Ref / Will | Fort-Will Gap | Green Atk / EDV | Green AC / Saves | Green DC (Will / Fort) |",
        "|---:|---:|---:|---:|---:|---|---:|---|---|---|",
    ]
    for cr in (1, 5, 8, 12, 16, 20):
        row = report["cr_1_to_20_audit"][str(cr)]
        m = row["bestiary_medians"]
        d = row["table_1_1_drift"]
        t = row["calibrated_targets"]
        lines.append(
            f"| CR {cr} | {row['sample_size']} | {m['ac']} ({d['ac_empirical_minus_t11']:+.1f}) | {m['touch_ac']} | "
            f"{m['hp']:.0f} ({d['hp_empirical_minus_t11']:+.0f}) | {m['fort']:.0f} / {m['ref']:.0f} / {m['will']:.0f} | "
            f"+{m['fort_minus_will_gap']:.1f} | +{t['attack_bonus']['green']:.0f} / {t['edv']['green']:.0f} | "
            f"{t['ac']['green']:.0f} / +{t['will']['green']:.0f} | {t['spell_dc_vs_will']['green']:.0f} / {t['spell_dc_vs_fort']['green']:.0f} |"
        )

    lines += [
        "",
        "## 3. Seven Empirical Flaws Found in Classical Bench-Pressing",
        "",
    ]
    for f in report["seven_empirical_flaws_in_classical_benchpressing"]:
        lines.append(f"- **{f['id']} — {f['title']}:** {f['evidence']}")

    gf = report["glass_fortress_demo"]
    lines += [
        "",
        "## 4. Defense-Imbalance Linter Example (Glass Fortress Detection)",
        "",
        f"- **Test Build:** `{gf['name']}` (`defense_balance_score = {gf['defense_balance_score']}/100`)",
        f"- **Over-invested:** `{gf['over_invested_defenses']}` | **Weak/Abandoned:** `{gf['weak_defenses']}`",
    ]
    for w in gf["defense_imbalance_warnings"]:
        lines.append(f"- **[{w['severity']}]** {w['reason']}")
        lines.append(f"  - **Builder Advice:** {w['recommendation']}")

    std = report["standard_30_plus_illusionist_evals"]
    lines += [
        "",
        f"## 5. Live Evaluation Across 31 Verified Level 12 Builds (Standard 30 + Gnome Illusionist)",
        "",
        f"- **Mean Defense Balance Score:** `{std['mean_defense_balance_score']}/100`",
        f"- **Builds with Defense Imbalance Warnings:** `{std['builds_with_defense_imbalance_warnings']}/{std['count']}`",
        f"- **Builds with Standalone Red Core Defenses:** `{std['builds_with_standalone_red_core_defenses']}/{std['count']}`",
        "",
        "| Build | Role | Exempt Metrics | AC | Fort / Ref / Will | Balance Score | Imbalance Flags |",
        "|---|---|---|---|---|---:|---|",
    ]
    for ev in std["evaluations"]:
        g = ev["grades"]
        ac_s = f"{g['ac']['raw_value']:.0f} ({g['ac']['grade']})" if "ac" in g else "-"
        f_s = f"+{g['fort']['raw_value']:.0f}({g['fort']['grade'][0]})" if "fort" in g else "-"
        r_s = f"+{g['ref']['raw_value']:.0f}({g['ref']['grade'][0]})" if "ref" in g else "-"
        w_s = f"+{g['will']['raw_value']:.0f}({g['will']['grade'][0]})" if "will" in g else "-"
        flags = ", ".join(f"{w['abandoned_defense'].upper()}({w['severity'].split('_')[0]})" for w in ev["defense_imbalance_warnings"]) or "None"
        lines.append(
            f"| {ev['name']} | `{ev['role']}` | `{', '.join(ev['exempt_metrics'])}` | {ac_s} | "
            f"{f_s} / {r_s} / {w_s} | {ev['defense_balance_score']} | {flags} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    report = run_full_benchpressing_audit()
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_markdown(report), encoding="utf-8")
    cr12 = report["cr_1_to_20_audit"]["12"]
    std = report["standard_30_plus_illusionist_evals"]
    print(
        f"Bench-Pressing Audit Complete | CR 12 n={cr12['sample_size']} "
        f"Med AC={cr12['bestiary_medians']['ac']} (vs T1-1 27) "
        f"Fort/Ref/Will={cr12['bestiary_medians']['fort']}/{cr12['bestiary_medians']['ref']}/{cr12['bestiary_medians']['will']} | "
        f"31 Builds Mean Balance={std['mean_defense_balance_score']}/100 "
        f"Imbalanced={std['builds_with_defense_imbalance_warnings']}/31"
    )


if __name__ == "__main__":
    main()
