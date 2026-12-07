#!/usr/bin/env python3
"""Universal PF1e Build Value Function & Balance-Band Scorer (`pf1_sys/build_value_function.py`).

Transparent, mathematically principled 6-axis value function calibrated against:
1. Empirical CR-L creature cohorts loaded directly from
   `dataset/pf1_ir_v1/artemis_bestiary_structured.jsonl` (3,658 PF1e creatures).
2. Paizo Bestiary Monster Creation Table 1-1 attack, damage, and Save DC baselines.
3. Core Rulebook Table 12-4 Wealth by Level (`WBL_TABLE`).

Detects BOTH unplayable floor traps (`UNDERPOWERED_TRAP`), glass-cannon / extreme-dip
asymmetries (`SKEWED_SPECIALIST`), healthy table builds (`HEALTHY_TABLE_VIABLE` /
`HIGH_OP_BORDERLINE`), and ban-candidate outliers (`COMICALLY_OP_OUTLIER`).

Running as a script evaluates all 7 entries in `builds/entries/*.json` plus two
synthetic calibration anchors and writes `out/pf1_build_value_calibration.json`.
"""
from __future__ import annotations

import json
import math
import pathlib
import re
import statistics
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
BESTIARY_PATH = ROOT / "dataset" / "pf1_ir_v1" / "artemis_bestiary_structured.jsonl"
BUILDS_DIR = ROOT / "builds" / "entries"
OUT_PATH = ROOT / "out" / "pf1_build_value_calibration.json"

# CRB p. 399 Table 12-4: Character Wealth by Level (gp)
WBL_TABLE: Dict[int, int] = {
    1: 1000, 2: 1000, 3: 3000, 4: 6000, 5: 10500,
    6: 16000, 7: 23500, 8: 33000, 9: 46000, 10: 62000,
    11: 82000, 12: 108000, 13: 140000, 14: 185000, 15: 240000,
    16: 315000, 17: 410000, 18: 530000, 19: 685000, 20: 880000,
}

# Paizo Bestiary Table 1-1: Monster Statistics by CR (High Attack, High Avg Damage)
PAIZO_TABLE_1_1: Dict[int, Tuple[int, float]] = {
    1: (4, 7.0),
    2: (6, 10.0),
    3: (7, 13.0),
    4: (8, 16.0),
    5: (10, 20.0),
    6: (12, 25.0),
    7: (13, 30.0),
    8: (15, 35.0),
    9: (17, 40.0),
    10: (18, 45.0),
    11: (19, 50.0),
    12: (20, 56.0),
    13: (22, 60.0),
    14: (23, 70.0),
    15: (24, 75.0),
    16: (26, 85.0),
    17: (27, 95.0),
    18: (28, 105.0),
    19: (29, 115.0),
    20: (30, 130.0),
}

# Module-level caches for bestiary rows and CR benchmarks
_BESTIARY_CACHE: Optional[List[Dict[str, Any]]] = None
_CR_BENCHMARK_CACHE: Dict[int, "CRBenchmark"] = {}


# ============================================================================
# 1. Empirical CR-L Benchmark Loader
# ============================================================================

@dataclass(frozen=True)
class CRBenchmark:
    level: int
    creature_count: int
    used_fallback_window: bool
    mean_hp: float
    median_hp: float
    mean_ac: float
    p75_ac: float
    mean_touch_ac: float
    mean_flat_ac: float
    mean_fort: float
    mean_ref: float
    mean_will: float
    sr_prevalence: float
    mean_sr: float
    mean_cmd: float
    mean_init: float
    estimated_cr_save_dc: int
    estimated_cr_enemy_atk: int
    estimated_cr_enemy_full_dmg: float


def _load_bestiary_rows() -> List[Dict[str, Any]]:
    global _BESTIARY_CACHE
    if _BESTIARY_CACHE is not None:
        return _BESTIARY_CACHE
    if not BESTIARY_PATH.exists():
        raise FileNotFoundError(f"Bestiary dataset not found at {BESTIARY_PATH}")
    rows: List[Dict[str, Any]] = []
    with BESTIARY_PATH.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    _BESTIARY_CACHE = rows
    return rows


def _percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile for q in [0, 1]."""
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(s[lo])
    frac = pos - lo
    return float(s[lo] * (1.0 - frac) + s[hi] * frac)


def _paizo_table_1_1_offense(level: int) -> Tuple[int, float]:
    """Return (high_attack, high_avg_damage) calibrated to Paizo Monster Creation Table 1-1."""
    if level in PAIZO_TABLE_1_1:
        return PAIZO_TABLE_1_1[level]
    if level < 1:
        return (2, 4.0)
    # Extrapolate above CR 20 using Table 1-1 slope (+1.2 atk/CR, +12 dmg/CR)
    base_atk, base_dmg = PAIZO_TABLE_1_1[20]
    delta = level - 20
    return (int(round(base_atk + 1.2 * delta)), round(base_dmg + 12.0 * delta, 2))


def load_cr_benchmark(level: int) -> CRBenchmark:
    """Load empirical CR-L monster distributions directly from the Artemis bestiary JSONL."""
    lvl = max(1, int(level))
    if lvl in _CR_BENCHMARK_CACHE:
        return _CR_BENCHMARK_CACHE[lvl]

    rows = _load_bestiary_rows()
    exact = [r for r in rows if r.get("cr") is not None and float(r["cr"]) == float(lvl)]
    used_fallback = False
    cohort = exact
    if len(cohort) < 10:
        used_fallback = True
        cohort = [
            r for r in rows
            if r.get("cr") is not None and (lvl - 1.0) <= float(r["cr"]) <= (lvl + 1.0)
        ]
    if not cohort:
        raise ValueError(f"No bestiary creatures found near CR {lvl} in {BESTIARY_PATH}")

    def _nums(field_name: str) -> List[float]:
        return [float(r[field_name]) for r in cohort if r.get(field_name) is not None]

    hps = _nums("hp")
    acs = _nums("ac")
    touch_acs = _nums("ac_touch")
    flat_acs = _nums("ac_flat")
    forts = _nums("fort")
    refs = _nums("ref")
    wills = _nums("will")
    cmds = _nums("cmd")
    inits = _nums("init")
    srs = [float(r["sr"]) for r in cohort if (r.get("sr") or 0) > 0]

    est_atk, est_dmg = _paizo_table_1_1_offense(lvl)
    est_dc = 10 + lvl // 2 + 5  # Paizo Table 1-1 Primary Ability DC (e.g. 21 at CR 12)

    bm = CRBenchmark(
        level=lvl,
        creature_count=len(cohort),
        used_fallback_window=used_fallback,
        mean_hp=round(statistics.mean(hps), 2),
        median_hp=round(statistics.median(hps), 2),
        mean_ac=round(statistics.mean(acs), 2),
        p75_ac=round(_percentile(acs, 0.75), 2),
        mean_touch_ac=round(statistics.mean(touch_acs), 2),
        mean_flat_ac=round(statistics.mean(flat_acs), 2),
        mean_fort=round(statistics.mean(forts), 2),
        mean_ref=round(statistics.mean(refs), 2),
        mean_will=round(statistics.mean(wills), 2),
        sr_prevalence=round(len(srs) / len(cohort), 4),
        mean_sr=round(statistics.mean(srs), 2) if srs else 0.0,
        mean_cmd=round(statistics.mean(cmds), 2) if cmds else 0.0,
        mean_init=round(statistics.mean(inits), 2) if inits else 0.0,
        estimated_cr_save_dc=est_dc,
        estimated_cr_enemy_atk=est_atk,
        estimated_cr_enemy_full_dmg=est_dmg,
    )
    _CR_BENCHMARK_CACHE[lvl] = bm
    return bm


# ============================================================================
# 2. Input & Output Dataclasses
# ============================================================================

@dataclass
class BuildCombatProfile:
    build_id: str
    name: str
    level: int = 12
    ruleset: str = "paizo_1pp"
    # Offense
    expected_dpr_vs_ac: float = 0.0          # Primary routine DPR vs CR-L mean AC (or Touch AC if touch attacker!)
    targets_touch_ac: bool = False
    nova_dpr: float = 0.0                    # Peak single-round burst DPR (defaults to expected_dpr_vs_ac)
    control_lockdown_rate: float = 0.0       # 0.0..1.0 expected probability of locking down CR-L enemy on Round 1
    bypasses_sr: bool = True
    bypasses_dr: bool = False
    # Defense
    hp: float = 80.0
    ac: int = 24
    touch_ac: int = 14
    flat_footed_ac: int = 18
    miss_chance: float = 0.0                 # e.g. 0.20 Blur, 0.50 Displacement
    kiting_damage_denial: float = 0.0        # 0.0..0.60 fraction of enemy full-attacks denied via reach/Spring Attack/Fly
    # Saves
    fort: int = 10
    ref: int = 10
    will: int = 10
    # Action Economy & Sustainability
    initiative: int = 4
    actions_per_round_equiv: float = 2.0     # 2.0 = standard+move; 3.0+ = swift/move potion cheese, Haste, Quicken, AoOs
    sustainable_rounds_per_day: float = 20.0 # e.g. 20+ for Fighter/Alchemical Allocation; 3.5 for full-nova 6-bomb Alchemist
    amf_resilient: bool = True
    # Economy & Crafting
    wbl_spent_gp: float = 108000.0
    wbl_cap_gp: float = 108000.0
    effective_market_value_gp: float = 108000.0  # Includes crafting savings + Alchemical Allocation / Enhance Potion value
    consumable_share_pct: float = 0.0            # 0..100
    downtime_crafting_days: float = 0.0
    # Optional ability tags for commonality analysis
    abilities_used: List[str] = field(default_factory=list)
    # Optional explicit multi-regime resource conservation spec (`ResourceEnduranceSpec`)
    resource_spec: Optional[Any] = None


@dataclass
class AxisResult:
    score: float
    band: str
    metrics: Dict[str, Any]
    notes: List[str] = field(default_factory=list)


@dataclass
class BuildValueReport:
    build_id: str
    name: str
    level: int
    ruleset: str
    overall_power_index: float
    balance_band: str
    offense_axis: AxisResult
    defense_axis: AxisResult
    save_axis: AxisResult
    action_sustainability_axis: AxisResult
    economy_leverage_axis: AxisResult
    versatility_resilience_axis: AxisResult
    floor_failures: List[str]
    ceiling_breakouts: List[str]
    amber_alerts: List[str]
    cr_benchmark: CRBenchmark
    short_day_power_index: float = 0.0
    normal_day_power_index: float = 0.0
    grueling_crawl_power_index: float = 0.0
    regime_volatility: float = 0.0
    endurance_archetype: str = "ALL_DAY_WORKHORSE"
    regime_audit: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ============================================================================
# 3. Core Mathematical Helpers & 6-Axis Evaluators
# ============================================================================

def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _piecewise_linear(x: float, knots: Sequence[Tuple[float, float]]) -> float:
    """Monotonic piecewise-linear interpolation clamped to endpoint y values."""
    if x <= knots[0][0]:
        return float(knots[0][1])
    if x >= knots[-1][0]:
        return float(knots[-1][1])
    for (x0, y0), (x1, y1) in zip(knots, knots[1:]):
        if x <= x1:
            t = (x - x0) / max(1e-9, (x1 - x0))
            return float(y0 + t * (y1 - y0))
    return float(knots[-1][1])


def _axis_band(score: float) -> str:
    if score < 25.0:
        return "RED_FLOOR"
    if score < 35.0:
        return "LOW_CAUTION"
    if score <= 70.0:
        return "GREEN_HEALTHY"
    if score <= 85.0:
        return "AMBER_HIGH_OP"
    return "RED_CEILING"


def _d20_hit_prob(atk_bonus: int, target_ac: float) -> float:
    """Exact PF1e d20 hit probability (Nat 1 always misses, Nat 20 always hits)."""
    needed = target_ac - atk_bonus
    return _clamp((21.0 - needed) / 20.0, 0.05, 0.95)


def _d20_save_pass_prob(save_bonus: int, dc: int) -> float:
    """Exact PF1e d20 saving throw success probability (Nat 1 fails, Nat 20 passes)."""
    needed = dc - save_bonus
    return _clamp((21.0 - needed) / 20.0, 0.05, 0.95)


from functools import lru_cache


@lru_cache(maxsize=4096)
def _initiative_win_prob_int(pc_init: int, enemy_init: int) -> float:
    wins = 0.0
    for d_pc in range(1, 21):
        for d_en in range(1, 21):
            tot_pc = d_pc + pc_init
            tot_en = d_en + enemy_init
            if tot_pc > tot_en:
                wins += 1.0
            elif tot_pc == tot_en:
                if pc_init > enemy_init:
                    wins += 1.0
                elif pc_init == enemy_init:
                    wins += 0.5
    return round(wins / 400.0, 4)


def _initiative_win_prob(pc_init: int, enemy_init_mean: float) -> float:
    """Exact 2-d20 probability that PC acts before an enemy with rounded mean init."""
    return _initiative_win_prob_int(int(pc_init), int(round(enemy_init_mean)))


def _score_offense(profile: BuildCombatProfile, bm: CRBenchmark) -> AxisResult:
    routine_dpr = max(0.0, float(profile.expected_dpr_vs_ac))
    nova = max(routine_dpr, float(profile.nova_dpr)) if profile.nova_dpr > 0.0 else routine_dpr
    blended_dpr = 0.75 * routine_dpr + 0.25 * nova

    # Weapon DR matters primarily for non-touch, non-caster physical damage
    is_pure_spell_blaster = profile.control_lockdown_rate >= 0.25 and not profile.bypasses_dr
    dr_mult = 1.0 if (profile.bypasses_dr or profile.targets_touch_ac or is_pure_spell_blaster or blended_dpr <= 0.0) else 0.95
    effective_weapon_dpr = blended_dpr * dr_mult

    sr_mult = 1.0 if profile.bypasses_sr else (1.0 - 0.50 * bm.sr_prevalence)
    lockdown_p = _clamp(profile.control_lockdown_rate, 0.0, 1.0) * sr_mult
    control_equiv_dpr = lockdown_p * (bm.mean_hp / 1.4)

    effective_dpr_or_control = max(effective_weapon_dpr, control_equiv_dpr) + 0.35 * min(effective_weapon_dpr, control_equiv_dpr)
    solo_ttk_rounds = bm.mean_hp / effective_dpr_or_control if effective_dpr_or_control > 0.0 else 99.0
    hp_ratio = effective_dpr_or_control / max(1.0, bm.mean_hp)

    # Calibrated so 0.45 * CR-L HP/round (~67 DPR at L12, TTK ~2.2 rds) = 50
    knots = [
        (0.00, 0.0),
        (0.20, 22.0),
        (0.45, 50.0),
        (0.80, 68.0),
        (1.15, 81.0),
        (1.40, 88.0),
        (2.00, 100.0),
    ]
    score = round(_piecewise_linear(hp_ratio, knots), 2)
    notes: List[str] = []
    if score < 25.0:
        notes.append(f"Offense output ({effective_dpr_or_control:.1f} equiv DPR, solo TTK {solo_ttk_rounds:.1f} rds) is critically below CR-{bm.level} expectations.")
    elif routine_dpr > max(200.0, 1.34 * bm.mean_hp) or score > 85.0:
        notes.append(f"Offense output ({effective_dpr_or_control:.1f} equiv DPR, solo TTK {solo_ttk_rounds:.2f} rds) deletes CR-{bm.level} bosses in under 1 round.")
    elif score > 70.0:
        notes.append(f"High-op offense ({effective_dpr_or_control:.1f} equiv DPR, solo TTK {solo_ttk_rounds:.2f} rds).")

    return AxisResult(
        score=score,
        band=_axis_band(score),
        metrics={
            "routine_dpr": round(routine_dpr, 2),
            "nova_dpr": round(nova, 2),
            "control_lockdown_rate": round(lockdown_p, 4),
            "effective_dpr_or_control": round(effective_dpr_or_control, 2),
            "solo_ttk_rounds": round(solo_ttk_rounds, 2),
            "cr_hp_fraction_per_round": round(hp_ratio, 4),
        },
        notes=notes,
    )


def _score_defense(profile: BuildCombatProfile, bm: CRBenchmark) -> AxisResult:
    enemy_atk = bm.estimated_cr_enemy_atk
    enemy_dmg = bm.estimated_cr_enemy_full_dmg

    # Model representative 3-attack CR-L full-attack cadence: primary, -2, -5
    atk_weights = [(enemy_atk, 0.40), (enemy_atk - 2, 0.35), (enemy_atk - 5, 0.25)]
    hit_factor = sum(w * _d20_hit_prob(atk, profile.ac) for atk, w in atk_weights)

    miss_chance = _clamp(profile.miss_chance, 0.0, 0.85)
    kiting = _clamp(profile.kiting_damage_denial, 0.0, 0.60)
    mitigation_mult = (1.0 - miss_chance) * (1.0 - kiting)

    incoming_dpr = max(0.5, enemy_dmg * hit_factor * mitigation_mult)
    effective_hp = profile.hp / max(0.10, mitigation_mult)
    rounds_survived = profile.hp / incoming_dpr

    knots = [
        (0.00, 0.0),
        (1.55, 23.0),
        (1.85, 36.0),
        (2.75, 50.0),
        (5.00, 68.0),
        (10.00, 80.0),
        (20.00, 88.0),
        (40.00, 100.0),
    ]
    score = round(_piecewise_linear(rounds_survived, knots), 2)
    notes: List[str] = []
    if score < 25.0:
        notes.append(f"Defense fragility: survives only {rounds_survived:.2f} CR-{bm.level} full attacks (HP {profile.hp:.0f}, AC {profile.ac}, incoming {incoming_dpr:.1f} DPR).")
    elif score > 85.0:
        notes.append(f"Defense ceiling breakout: survives {rounds_survived:.1f} CR-{bm.level} full attacks (AC {profile.ac}, {int(miss_chance*100)}% miss, {int(kiting*100)}% kiting denial).")
    elif score > 70.0:
        notes.append(f"Strong defense: survives {rounds_survived:.1f} CR-{bm.level} full attacks.")

    return AxisResult(
        score=score,
        band=_axis_band(score),
        metrics={
            "hp": round(profile.hp, 1),
            "ac": profile.ac,
            "miss_chance": round(miss_chance, 2),
            "kiting_damage_denial": round(kiting, 2),
            "effective_hp": round(effective_hp, 1),
            "expected_cr_incoming_dpr": round(incoming_dpr, 2),
            "rounds_survived_vs_cr": round(rounds_survived, 2),
        },
        notes=notes,
    )


def _score_saves(profile: BuildCombatProfile, bm: CRBenchmark) -> AxisResult:
    dc = bm.estimated_cr_save_dc
    fort_p = _d20_save_pass_prob(profile.fort, dc)
    ref_p = _d20_save_pass_prob(profile.ref, dc)
    will_p = _d20_save_pass_prob(profile.will, dc)
    min_p = min(fort_p, ref_p, will_p)
    mean_p = (fort_p + ref_p + will_p) / 3.0
    combined_saves = profile.fort + profile.ref + profile.will

    effective_pass = 0.50 * min_p + 0.50 * mean_p
    knots = [
        (0.05, 5.0),
        (0.35, 35.0),
        (0.50, 50.0),
        (0.70, 68.0),
        (0.85, 82.0),
        (0.95, 92.0),
    ]
    score = _piecewise_linear(effective_pass, knots)

    # Weakest-link floor penalty: never let high Fort/Ref hide a catastrophic Will hole
    if min_p < 0.35:
        score = min(score, 24.0 * (min_p / 0.35))

    # Ceiling save-immunity threshold: >= 90% mean pass rate OR combined >= 75 (scaled by level: 6.25 * L)
    combined_ceiling = round(6.25 * bm.level)
    if mean_p >= 0.90 or combined_saves >= combined_ceiling:
        overshoot = max(0.0, (combined_saves - combined_ceiling) / max(1.0, 0.5 * combined_ceiling))
        score = max(score, min(100.0, 88.0 + 12.0 * overshoot))

    score = round(_clamp(score, 0.0, 100.0), 2)
    notes: List[str] = []
    if min_p < 0.35:
        weakest_name = min(
            [("Fort", profile.fort, fort_p), ("Ref", profile.ref, ref_p), ("Will", profile.will, will_p)],
            key=lambda t: t[2],
        )
        notes.append(f"Critical weakest-save gap: {weakest_name[0]} +{weakest_name[1]} passes only {weakest_name[2]*100:.0f}% vs CR-{bm.level} DC {dc} (< 35% floor).")
    if mean_p >= 0.90 or combined_saves >= combined_ceiling:
        notes.append(f"Save-immunity ceiling breakout: +{combined_saves} combined saves ({mean_p*100:.1f}% mean pass rate vs DC {dc}; fails mostly on Nat 1).")

    return AxisResult(
        score=score,
        band=_axis_band(score),
        metrics={
            "cr_save_dc": dc,
            "fort_pass_rate": round(fort_p, 4),
            "ref_pass_rate": round(ref_p, 4),
            "will_pass_rate": round(will_p, 4),
            "min_save_pass_rate": round(min_p, 4),
            "mean_save_pass_rate": round(mean_p, 4),
            "combined_saves": combined_saves,
        },
        notes=notes,
    )


def _score_action_sustainability(profile: BuildCombatProfile, bm: CRBenchmark) -> AxisResult:
    init_prob = _initiative_win_prob(profile.initiative, bm.mean_init)
    actions = max(0.5, float(profile.actions_per_round_equiv))
    sust_rounds = max(0.0, float(profile.sustainable_rounds_per_day))

    init_pts = 25.0 * init_prob
    action_pts = _piecewise_linear(actions, [(1.0, 5.0), (2.0, 22.0), (2.5, 29.0), (3.0, 35.0), (3.6, 40.0)])
    sust_pts = _piecewise_linear(sust_rounds, [(0.0, 0.0), (2.0, 4.0), (6.0, 14.0), (12.0, 20.0), (20.0, 26.0), (30.0, 30.0)])
    amf_pts = 5.0 if profile.amf_resilient else -5.0

    raw_score = init_pts + action_pts + sust_pts + amf_pts
    # Explicit burnout floor guard if a build runs dry in <= 2.5 rounds/day
    if sust_rounds <= 2.5:
        raw_score = min(raw_score, 23.0)
    elif sust_rounds < 6.0:
        raw_score -= (6.0 - sust_rounds) * 2.5

    score = round(_clamp(raw_score, 0.0, 100.0), 2)
    notes: List[str] = []
    if sust_rounds < 6.0:
        notes.append(f"Short daily endurance ({sust_rounds:.1f} sustainable rounds/day < 6.0): pace nova resources carefully.")
    if actions >= 3.0:
        notes.append(f"High action-economy compression ({actions:.2f} action-equivalents/round).")
    if not profile.amf_resilient:
        notes.append("Vulnerable to Antimagic Field / total dispel shutdown.")

    return AxisResult(
        score=score,
        band=_axis_band(score),
        metrics={
            "initiative_win_prob": init_prob,
            "actions_per_round_equiv": round(actions, 2),
            "sustainable_rounds_per_day": round(sust_rounds, 1),
            "amf_resilient": profile.amf_resilient,
        },
        notes=notes,
    )


def _score_economy_leverage(profile: BuildCombatProfile, bm: CRBenchmark) -> AxisResult:
    spent = max(1.0, float(profile.wbl_spent_gp))
    cap = max(1.0, float(profile.wbl_cap_gp or WBL_TABLE.get(bm.level, 108000)))
    eff_value = max(0.0, float(profile.effective_market_value_gp))
    wealth_multiplier = eff_value / spent
    wbl_utilization = spent / cap

    # Standard 1.0x WBL = 50; >2.5x = HIGH_OP_ECONOMY (75+); >3.5x = RED_CEILING (86+)
    mult_knots = [
        (0.50, 35.0),
        (1.00, 50.0),
        (1.75, 65.0),
        (2.50, 75.0),
        (3.50, 87.0),
        (4.50, 98.0),
    ]
    score = _piecewise_linear(wealth_multiplier, mult_knots)

    # Small utilization adjustment if vastly under-spent (< 65% WBL) or over-spent (> 110% WBL)
    if wbl_utilization < 0.65:
        score -= (0.65 - wbl_utilization) * 18.0
    elif wbl_utilization > 1.10:
        score += min(12.0, (wbl_utilization - 1.10) * 35.0)

    score = round(_clamp(score, 0.0, 100.0), 2)
    notes: List[str] = []
    if wealth_multiplier > 3.5:
        notes.append(f"RED_CEILING economy breakout: {wealth_multiplier:.2f}x effective wealth multiplier ({eff_value:,.0f} gp value on {spent:,.0f} gp spent).")
    elif wealth_multiplier > 2.5:
        notes.append(f"HIGH_OP_ECONOMY leverage: {wealth_multiplier:.2f}x effective wealth multiplier.")
    if wbl_utilization > 1.05:
        notes.append(f"Exceeds Level-{bm.level} WBL cap ({spent:,.0f} / {cap:,.0f} gp).")
    if profile.consumable_share_pct >= 50.0:
        notes.append(f"Consumable-heavy portfolio ({profile.consumable_share_pct:.1f}% of WBL in potions/consumables).")

    return AxisResult(
        score=score,
        band=_axis_band(score),
        metrics={
            "wbl_spent_gp": round(spent, 2),
            "wbl_cap_gp": round(cap, 2),
            "effective_market_value_gp": round(eff_value, 2),
            "wealth_multiplier": round(wealth_multiplier, 3),
            "wbl_utilization": round(wbl_utilization, 3),
            "consumable_share_pct": round(profile.consumable_share_pct, 1),
            "downtime_crafting_days": round(profile.downtime_crafting_days, 1),
        },
        notes=notes,
    )


def _score_versatility_resilience(profile: BuildCombatProfile, bm: CRBenchmark) -> AxisResult:
    # 6th axis: defense-bypass coverage + Touch/Flat-Footed AC integrity + multi-mode toolkit
    expected_touch_baseline = 10 + bm.level // 2  # ~16 at L12
    touch_ratio = _clamp(profile.touch_ac / max(10.0, float(expected_touch_baseline)), 0.5, 1.5)
    ff_hit_avoid = 1.0 - _d20_hit_prob(bm.estimated_cr_enemy_atk - 2, profile.flat_footed_ac)

    pts = 15.0  # base
    pts += 15.0 * touch_ratio  # ~15 at baseline touch AC, up to 22.5
    pts += 22.0 * ff_hit_avoid  # ~10-16 for solid FF AC

    if profile.targets_touch_ac or profile.bypasses_dr:
        pts += 12.0
    if profile.bypasses_sr:
        pts += 10.0
    if profile.amf_resilient:
        pts += 8.0
    if profile.kiting_damage_denial >= 0.20:
        pts += 6.0
    if profile.control_lockdown_rate >= 0.30 and profile.expected_dpr_vs_ac >= 0.25 * bm.mean_hp:
        pts += 8.0
    elif len(profile.abilities_used) >= 5:
        pts += 5.0

    score = round(_clamp(pts, 0.0, 100.0), 2)
    notes: List[str] = []
    if not profile.bypasses_dr and not profile.targets_touch_ac and profile.control_lockdown_rate < 0.25:
        notes.append("Lacks reliable DR/Touch-AC bypass for resistant bosses.")
    if not profile.bypasses_sr and profile.control_lockdown_rate >= 0.20:
        notes.append(f"No Spell Penetration vs CR-{bm.level} SR ({bm.sr_prevalence*100:.1f}% prevalence, mean SR {bm.mean_sr:.0f}).")

    return AxisResult(
        score=score,
        band=_axis_band(score),
        metrics={
            "touch_ac": profile.touch_ac,
            "flat_footed_ac": profile.flat_footed_ac,
            "bypasses_dr": profile.bypasses_dr,
            "bypasses_sr": profile.bypasses_sr,
            "targets_touch_ac": profile.targets_touch_ac,
            "amf_resilient": profile.amf_resilient,
        },
        notes=notes,
    )


# ============================================================================
# 4. Main Evaluator & Balance-Band Classifier
# ============================================================================

def _infer_default_resource_spec(profile: BuildCombatProfile) -> Any:
    """Synthesize a conservative ResourceEnduranceSpec when caller omits `profile.resource_spec`."""
    from pf1_sys.adventuring_day_regimes import ResourceEnduranceSpec

    sust = float(profile.sustainable_rounds_per_day)
    full_dpr = max(0.0, float(profile.expected_dpr_vs_ac))
    nova = max(full_dpr, float(profile.nova_dpr)) if profile.nova_dpr > 0.0 else full_dpr

    if sust < 10.0:
        # Short daily ammo/nova pool: strictly conserved across 6 / 16 / 32 rounds
        tempo = 5.0
        pool = max(1.0, sust * tempo)
        dmg_each = full_dpr / tempo if tempo > 0 else full_dpr
        return ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=full_dpr,
            nova_dpr=nova,
            fallback_dpr=round(max(10.0, full_dpr * 0.12), 2),
            daily_ammo_pool=pool,
            routine_ammo_per_round=tempo,
            nova_ammo_per_round=tempo + 1.0,
            dmg_per_ammo=dmg_each,
            haste_rounds_per_day=10.0,
            amf_resilient=profile.amf_resilient,
        )
    if profile.control_lockdown_rate >= 0.30 and not profile.amf_resilient:
        return ResourceEnduranceSpec(
            offense_pool_kind="spell_slots",
            full_tempo_dpr=full_dpr,
            nova_dpr=nova,
            fallback_dpr=14.0,
            high_tier_slots=5,
            mid_tier_slots=8,
            low_tier_slots=7,
            quicken_charges=3 if nova > full_dpr + 15.0 else 0,
            control_lockdown_peak=profile.control_lockdown_rate,
            hour_buff_duration_hours=12.0,
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=4.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_bonus=4.0,
            mandatory_gp_burn_per_encounter=25.0,
            buff_dependent_fraction=0.75,
            amf_resilient=False,
        )
    if profile.consumable_share_pct >= 30.0:
        has_aa = any("alchemical_allocation" in a.lower() or "alchemical allocation" in a.lower() for a in profile.abilities_used)
        has_hm = any("hedge" in a.lower() for a in profile.abilities_used)
        has_sj = any("sipping" in a.lower() for a in profile.abilities_used)
        burn_enc = (195.0 if has_hm else 360.0) if has_aa else (650.0 if has_hm else 1150.0)
        return ResourceEnduranceSpec(
            offense_pool_kind="consumable_martial",
            full_tempo_dpr=full_dpr,
            nova_dpr=nova,
            fallback_dpr=round(full_dpr * 0.48, 2),
            haste_rounds_per_day=16.0 if has_aa else 10.0,
            haste_dpr_bonus_fraction=0.20,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0 if has_aa else 1.0,
            hour_buff_breather_bonus=1.0,
            hour_buff_dpr_fraction=0.30,
            hour_buff_ac_bonus=5.0,
            encounter_ac_free_charges=5.0 if has_aa else 2.0,
            encounter_ac_paid_charges=4.0,
            encounter_ac_bonus=4.0,
            encounter_ac_paid_gp=23.75 if has_hm else 50.0,
            miss_chance_peak=profile.miss_chance,
            miss_chance_free_rounds=5.0 if (has_sj and profile.miss_chance > 0.0) else 0.0,
            miss_chance_paid_potions=3.0 if profile.miss_chance > 0.0 else 0.0,
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=356.25 if has_hm else 750.0,
            mandatory_gp_burn_per_encounter=burn_enc,
            carried_consumable_pool_gp=round(profile.wbl_spent_gp * (profile.consumable_share_pct / 100.0), 2),
            buff_dependent_fraction=0.70,
            amf_resilient=profile.amf_resilient,
        )
    return ResourceEnduranceSpec(
        offense_pool_kind="unlimited",
        full_tempo_dpr=full_dpr,
        nova_dpr=nova,
        fallback_dpr=round(full_dpr * 0.92, 2),
        amf_resilient=profile.amf_resilient,
    )


def evaluate_build_value(
    profile: BuildCombatProfile,
    include_regime_audit: bool = True,
) -> BuildValueReport:
    """Evaluate a BuildCombatProfile across 6 axes and 3 adventuring-day regimes (Short / Normal / Grueling)."""
    from pf1_sys.adventuring_day_regimes import evaluate_profile_across_regimes

    bm = load_cr_benchmark(profile.level)
    rspec = profile.resource_spec if profile.resource_spec is not None else _infer_default_resource_spec(profile)
    audit = evaluate_profile_across_regimes(base_profile=profile, spec=rspec, bm=bm)
    norm = audit.normal_day

    # Build the Normal-Day conserved profile so all 6 axes strictly respect daily ammo/buff conservation!
    gold_bleed_penalty = max(0.0, (norm.gp_burn_pct_of_loot - 25.0) / 100.0)
    adj_eff_val = profile.effective_market_value_gp * max(0.35, 1.0 - 0.85 * gold_bleed_penalty)
    norm_prof = BuildCombatProfile(
        build_id=profile.build_id,
        name=profile.name,
        level=profile.level,
        ruleset=profile.ruleset,
        expected_dpr_vs_ac=norm.effective_dpr,
        targets_touch_ac=profile.targets_touch_ac,
        nova_dpr=norm.effective_nova_dpr,
        control_lockdown_rate=norm.effective_control_lockdown,
        bypasses_sr=profile.bypasses_sr,
        bypasses_dr=profile.bypasses_dr,
        hp=profile.hp,
        ac=norm.effective_ac,
        touch_ac=profile.touch_ac,
        flat_footed_ac=min(profile.flat_footed_ac, norm.effective_ac),
        miss_chance=norm.effective_miss_chance,
        kiting_damage_denial=profile.kiting_damage_denial,
        fort=profile.fort,
        ref=profile.ref,
        will=profile.will,
        initiative=profile.initiative,
        actions_per_round_equiv=profile.actions_per_round_equiv,
        sustainable_rounds_per_day=norm.effective_sustainable_rounds,
        amf_resilient=profile.amf_resilient,
        wbl_spent_gp=profile.wbl_spent_gp,
        wbl_cap_gp=profile.wbl_cap_gp,
        effective_market_value_gp=round(adj_eff_val, 2),
        consumable_share_pct=profile.consumable_share_pct,
        downtime_crafting_days=profile.downtime_crafting_days,
        abilities_used=profile.abilities_used,
    )

    offense = _score_offense(norm_prof, bm)
    # Apply strict conserved offense score from Normal Day (prevents double-counting spent nova ammo!)
    if norm.offense_score is not None:
        offense = AxisResult(
            score=norm.offense_score,
            band=_axis_band(norm.offense_score),
            metrics={
                **offense.metrics,
                "short_day_dpr": audit.short_day.effective_dpr,
                "normal_day_dpr": norm.effective_dpr,
                "grueling_crawl_dpr": audit.grueling_crawl.effective_dpr,
                "nova_weight_in_normal_day": norm.nova_weight_in_regime,
            },
            notes=list(offense.notes),
        )
    defense = _score_defense(norm_prof, bm)
    saves = _score_saves(norm_prof, bm)
    action_sust = _score_action_sustainability(norm_prof, bm)
    if norm.action_sustainability_score is not None:
        act_notes = list(action_sust.notes) + list(norm.warnings)
        if audit.is_fifteen_minute_nova:
            act_notes.append(audit.gm_pacing_diagnosis)
        action_sust = AxisResult(
            score=norm.action_sustainability_score,
            band=_axis_band(norm.action_sustainability_score),
            metrics={
                **action_sust.metrics,
                "normal_day_full_power_uptime_pct": norm.full_power_uptime_pct,
                "normal_day_encounters_dry": norm.encounters_dry_of_primary,
                "grueling_crawl_encounters_dry": audit.grueling_crawl.encounters_dry_of_primary,
                "endurance_archetype": audit.endurance_archetype,
            },
            notes=act_notes,
        )
    economy = _score_economy_leverage(norm_prof, bm)
    if norm.economy_score is not None:
        eco_notes = list(economy.notes)
        if audit.is_gold_bleed_burner:
            eco_notes.append(
                f"GOLD_BLEED_BURNER: burns {norm.consumable_gp_burned:,.0f} gp/normal day "
                f"({norm.gp_burn_pct_of_loot:.1f}% of CR-{bm.level} PC loot)."
            )
        economy = AxisResult(
            score=norm.economy_score,
            band=_axis_band(norm.economy_score),
            metrics={
                **economy.metrics,
                "normal_day_gp_burned": norm.consumable_gp_burned,
                "normal_day_gp_burn_pct_of_loot": norm.gp_burn_pct_of_loot,
                "grueling_crawl_gp_burned": audit.grueling_crawl.consumable_gp_burned,
                "grueling_crawl_gp_burn_pct_of_loot": audit.grueling_crawl.gp_burn_pct_of_loot,
            },
            notes=eco_notes,
        )
    versatility = _score_versatility_resilience(norm_prof, bm)

    axes = {
        "offense": (offense, 0.26),
        "defense": (defense, 0.22),
        "saves": (saves, 0.20),
        "action_sustainability": (action_sust, 0.14),
        "economy_leverage": (economy, 0.10),
        "versatility_resilience": (versatility, 0.08),
    }

    overall_power_index = float(norm.power_index) if norm.power_index is not None else round(
        _clamp(
            0.82 * sum(ax.score * w for ax, w in axes.values())
            + 0.18 * min(offense.score, defense.score, saves.score, action_sust.score),
            0.0,
            100.0,
        ),
        2,
    )

    floor_failures: List[str] = []
    ceiling_breakouts: List[str] = []
    amber_alerts: List[str] = []

    for axis_name, (ax, _) in axes.items():
        if ax.score < 25.0:
            detail = ax.notes[0] if ax.notes else f"score {ax.score:.1f} < 25"
            floor_failures.append(f"{axis_name}: {detail}")
        elif ax.score > 85.0:
            detail = ax.notes[0] if ax.notes else f"score {ax.score:.1f} > 85"
            ceiling_breakouts.append(f"{axis_name}: {detail}")
        elif ax.score > 70.0:
            amber_alerts.append(f"{axis_name}: score {ax.score:.1f} (AMBER_HIGH_OP)")

    if audit.is_fifteen_minute_nova:
        amber_alerts.append(
            f"endurance_volatility: FIFTEEN_MINUTE_NOVA (Short {audit.short_day.power_index:.1f} -> "
            f"Normal {norm.power_index:.1f} -> Grueling {audit.grueling_crawl.power_index:.1f}, "
            f"{audit.dpr_collapse_pct:.0f}% DPR drop)"
        )
    if audit.is_gold_bleed_burner:
        amber_alerts.append(
            f"gold_bleed: GOLD_BLEED_BURNER ({norm.gp_burn_pct_of_loot:.1f}% normal / "
            f"{audit.grueling_crawl.gp_burn_pct_of_loot:.1f}% crawl loot burn)"
        )

    # Extreme single-axis outlier triggers regardless of average
    extreme_dpr = norm.effective_dpr > max(200.0, 1.34 * bm.mean_hp)
    wealth_mult = float(economy.metrics["wealth_multiplier"])
    extreme_economy = wealth_mult > 4.0 and not audit.is_gold_bleed_burner
    max_axis_score = max(ax.score for ax, _ in axes.values())

    if floor_failures and (ceiling_breakouts or max_axis_score >= 75.0):
        balance_band = "SKEWED_SPECIALIST"
    elif floor_failures or overall_power_index < 40.0:
        balance_band = "UNDERPOWERED_TRAP"
    elif len(ceiling_breakouts) >= 2 or overall_power_index > 84.0 or extreme_dpr or extreme_economy:
        balance_band = "COMICALLY_OP_OUTLIER"
    elif overall_power_index > 72.0 or len(ceiling_breakouts) == 1:
        balance_band = "HIGH_OP_BORDERLINE"
    else:
        balance_band = "HEALTHY_TABLE_VIABLE"

    return BuildValueReport(
        build_id=profile.build_id,
        name=profile.name,
        level=profile.level,
        ruleset=profile.ruleset,
        overall_power_index=overall_power_index,
        balance_band=balance_band,
        offense_axis=offense,
        defense_axis=defense,
        save_axis=saves,
        action_sustainability_axis=action_sust,
        economy_leverage_axis=economy,
        versatility_resilience_axis=versatility,
        floor_failures=floor_failures,
        ceiling_breakouts=ceiling_breakouts,
        amber_alerts=amber_alerts,
        cr_benchmark=bm,
        short_day_power_index=float(audit.short_day.power_index or 0.0),
        normal_day_power_index=float(norm.power_index or 0.0),
        grueling_crawl_power_index=float(audit.grueling_crawl.power_index or 0.0),
        regime_volatility=audit.regime_volatility,
        endurance_archetype=audit.endurance_archetype,
        regime_audit=audit.to_dict() if include_regime_audit else {},
    )


# ============================================================================
# 5. Inventory Adapter (`builds/entries/*.json` -> `BuildCombatProfile`)
# ============================================================================

def _compute_final_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = entry.get("base_abilities") or {}
    racial = entry.get("racial_ability_bonuses") or {}
    gear = entry.get("gear_ability_bonuses") or {}
    bumps = entry.get("level_up_bumps") or {}

    totals = {ab: int(base.get(ab, 10)) + int(racial.get(ab, 0)) + int(gear.get(ab, 0)) for ab in ("str", "dex", "con", "int", "wis", "cha")}
    for ab in bumps.values():
        if isinstance(ab, str) and ab in totals:
            totals[ab] += 1
    return totals


def _ability_mod(score: int) -> int:
    return (score - 10) // 2


def _parse_first_int(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    m = re.search(r"([+-]?\d+)", str(text))
    return int(m.group(1)) if m else None


def _parse_saves_from_summary(entry: Dict[str, Any], mods: Dict[str, int], items: List[Dict[str, Any]], feats: set, traits: set) -> Tuple[int, int, int]:
    cs = entry.get("combat_summary") or {}
    save_str = cs.get("saves") or cs.get("total_standard_saves") or ""
    fort_m = re.search(r"Fort\s*([+-]?\d+)", save_str)
    ref_m = re.search(r"Ref\s*([+-]?\d+)", save_str)
    will_m = re.search(r"Will\s*([+-]?\d+)", save_str)
    if fort_m and ref_m and will_m:
        return int(fort_m.group(1)), int(ref_m.group(1)), int(will_m.group(1))

    # Fallback: verification base saves + ability mods + cloak + Iron Will/Indomitable Faith
    ver_saves = (entry.get("verification") or {}).get("computed_saves") or {}
    cloak = 0
    for it in items:
        m = re.search(r"Cloak of Resistance\s*\+(\d+)", str(it.get("name", "")), re.IGNORECASE)
        if m:
            cloak = max(cloak, int(m.group(1)))
    fort = int(ver_saves.get("fort", 4)) + mods["con"] + cloak
    ref = int(ver_saves.get("ref", 4)) + mods["dex"] + cloak
    will = int(ver_saves.get("will", 4)) + mods["wis"] + cloak + (2 if "Iron Will" in feats else 0) + (1 if "Indomitable Faith" in traits else 0)
    return fort, ref, will


def _parse_ac_from_summary(entry: Dict[str, Any], mods: Dict[str, int], items: List[Dict[str, Any]]) -> Tuple[int, int, int, float]:
    cs = entry.get("combat_summary") or {}
    ac_str = str(cs.get("ac", ""))
    miss_chance = 0.0
    if "50%" in ac_str and "displacement" in ac_str.lower():
        miss_chance = 0.50
    elif "20%" in ac_str and "blur" in ac_str.lower():
        miss_chance = 0.20

    # Parse AC: prefer Shield-buffed if caster/alchemist, hasted if listed, else base
    ac: Optional[int] = None
    m_shield = re.search(r"(\d+)\s+with\s+Shield", ac_str, re.IGNORECASE)
    m_buffed = re.search(r"(\d+)\s+potion-buffed", ac_str, re.IGNORECASE)
    m_hasted = re.search(r"(\d+)\s+hasted", ac_str, re.IGNORECASE)
    if m_buffed and m_shield:
        # Routine midpoint between potion-buffed and short-duration Shield extract
        ac = round(0.5 * int(m_buffed.group(1)) + 0.5 * int(m_shield.group(1)))
    elif m_shield:
        ac = int(m_shield.group(1))
    elif m_hasted:
        ac = int(m_hasted.group(1))
    else:
        ac = _parse_first_int(ac_str)

    if ac is None:
        # Compute from items + Dex
        armor_bonus = 0
        deflect = 0
        nat = 0
        for it in items:
            nm = str(it.get("name", "")).lower()
            if it.get("slot") == "armor":
                enh = int(it.get("base_enhancement") or 0)
                base_ac = 6 if "breastplate" in nm else (4 if "chain shirt" in nm else 4)
                armor_bonus = max(armor_bonus, base_ac + enh)
            elif "ring of protection" in nm:
                m = re.search(r"\+(\d+)", nm)
                if m:
                    deflect = max(deflect, int(m.group(1)))
            elif "amulet of natural armor" in nm:
                m = re.search(r"\+(\d+)", nm)
                if m:
                    nat = max(nat, int(m.group(1)))
        ac = 10 + armor_bonus + mods["dex"] + deflect + nat

    m_touch = re.search(r"Touch\s+(\d+)", ac_str, re.IGNORECASE)
    m_ff = re.search(r"Flat-Footed\s+(\d+)", ac_str, re.IGNORECASE)
    touch_ac = int(m_touch.group(1)) if m_touch else max(10, min(ac, 10 + mods["dex"] + 2))
    flat_ac = int(m_ff.group(1)) if m_ff else max(10, ac - max(0, mods["dex"]))
    return ac, touch_ac, flat_ac, miss_chance


def profile_from_inventory_entry(entry: Dict[str, Any]) -> BuildCombatProfile:
    """Convert any `builds/entries/*.json` entry into a `BuildCombatProfile`."""
    build_id = str(entry["build_id"])
    name = str(entry["name"])
    level = int(entry.get("level", 12))
    ruleset = str(entry.get("ruleset", "paizo_1pp"))
    bm = load_cr_benchmark(level)

    abilities = _compute_final_abilities(entry)
    mods = {k: _ability_mod(v) for k, v in abilities.items()}
    items = entry.get("items") or []
    feats = {str(f.get("feat", "")) for f in (entry.get("feats_by_level") or [])}
    traits = {str(t) for t in (entry.get("traits") or [])}
    class_levels = entry.get("class_levels") or {}
    archetypes = {str(a) for a in (entry.get("archetypes") or [])}
    cs = entry.get("combat_summary") or {}
    ver = entry.get("verification") or {}

    # HP
    hp_val = _parse_first_int(cs.get("hp"))
    if hp_val is None:
        tough = level if "Toughness" in feats else 0
        hp_val = int(round(level * (5.5 + mods["con"]) + tough + 2))
    hp = float(hp_val)

    # AC & Saves & Initiative
    ac, touch_ac, flat_ac, miss_chance = _parse_ac_from_summary(entry, mods, items)
    fort, ref, will = _parse_saves_from_summary(entry, mods, items, feats, traits)
    init_parsed = _parse_first_int(cs.get("initiative"))
    if init_parsed is not None:
        initiative = init_parsed
    else:
        initiative = mods["dex"] + (4 if "Improved Initiative" in feats else 0) + (2 if "Reactionary" in traits else 0)

    # Action economy & WBL
    has_haste_boots = any("boots of speed" in str(it.get("name", "")).lower() for it in items)
    has_quicken_rod = any("quicken" in str(it.get("name", "")).lower() for it in items)
    actions_per_round = 2.0
    if has_haste_boots or has_quicken_rod or "Quicken Spell" in feats:
        actions_per_round += 0.4
    if any("sipping jacket" in str(it.get("name", "")).lower() for it in items):
        actions_per_round += 0.5
    if "Accelerated Drinker" in traits or "Combat Reflexes" in feats:
        actions_per_round += 0.4
    actions_per_round = min(3.5, actions_per_round)

    wbl_cap = float(ver.get("wbl_cap_gp") or WBL_TABLE.get(level, 108000))
    wbl_spent = float(ver.get("total_cost_gp") or sum(float(it.get("cost_gp") or 0) for it in items))

    consumable_cost = 0.0
    alchemical_reusable_cost = 0.0
    burnable_potion_cost = 0.0
    for it in items:
        nm = str(it.get("name", "")).lower()
        notes = str(it.get("notes", "")).lower()
        cost = float(it.get("cost_gp") or 0)
        if any(tok in nm for tok in ("potion of ", "elixir of ")) and "boro bead" not in nm:
            consumable_cost += cost
            if "reusable" in notes or "alchemical allocation" in notes:
                alchemical_reusable_cost += cost
            else:
                burnable_potion_cost += cost
    consumable_share_pct = round((consumable_cost / max(1.0, wbl_spent)) * 100.0, 2)

    effective_market_value = wbl_spent
    downtime_days = 0.0
    has_cwi = "Craft Wondrous Item" in feats
    has_hm = "Hedge Magician" in traits
    disc_txt = str((entry.get("combat_summary") or {}).get("discoveries", "")).lower()
    notes_txt = " ".join(str(x).lower() for x in (entry.get("raw_notes") or []))
    has_valet = "valet" in disc_txt or "valet" in notes_txt or "valet" in str(entry.get("summary", "")).lower()
    speed_mult = 4.0 if has_valet else 1.0
    if has_cwi:
        wondrous_cost = sum(
            float(it.get("cost_gp") or 0)
            for it in items
            if it.get("slot") in ("headband", "shoulders", "chest", "hands", "belt", "feet", "neck")
            or any(kw in str(it.get("name", "")).lower() for kw in ("boro bead", "handy haversack", "elixir of "))
        )
        wondrous_mult = 0.475 if has_hm else 0.50
        effective_market_value += wondrous_cost * (1.0 - wondrous_mult)
        downtime_days += wondrous_cost / (1000.0 * speed_mult)
    if has_hm and burnable_potion_cost > 0:
        # Brew Potion + Hedge Magician = 47.5% crafting cost -> ~2.105x market value on brewed consumables
        brewed_market = burnable_potion_cost / 0.475
        effective_market_value += (brewed_market - burnable_potion_cost)
        downtime_days += brewed_market / (1000.0 * speed_mult)
    if alchemical_reusable_cost > 0:
        # Alchemical Allocation lets a master potion/elixir fire repeatedly without consumption (~2.5x value)
        effective_market_value += 1.5 * alchemical_reusable_cost

    # Offense & Sustainability by archetype/class mechanics
    bab = int(ver.get("computed_bab") or round(0.75 * level))
    expected_dpr = 0.0
    nova_dpr = 0.0
    targets_touch = False
    control_lockdown = 0.0
    bypasses_sr = True
    bypasses_dr = False
    kiting_denial = 0.0
    sustainable_rounds = 22.0
    amf_resilient = True

    bomb_claim = entry.get("alchemist_bomb_claim")
    metamagic_claims = entry.get("metamagic_claims") or []
    alch_lvl = int(class_levels.get("class:alchemist", 0))
    wiz_lvl = int(class_levels.get("class:wizard", 0))
    druid_lvl = int(class_levels.get("class:druid", 0))

    if bomb_claim and bomb_claim.get("uses_fast_bombs"):
        targets_touch = True
        bypasses_dr = True
        bypasses_sr = True
        bombs_per_round = int(bomb_claim.get("bombs_per_round", 5))
        dice = 1 + (max(1, alch_lvl) - 1) // 2
        pbs = 1 if "Point-Blank Shot" in feats else 0
        avg_bomb_dmg = 3.5 * dice + mods["int"] + pbs
        # Routine attack bonuses for Rapid Shot + TWF/ITWF (or GTWF under EitR)
        base_atk = bab + mods["dex"] + pbs - 2 - 2
        atks = [base_atk, base_atk, base_atk, base_atk - 5, base_atk - 5][:bombs_per_round]
        full_volley_dpr = sum(_d20_hit_prob(a, bm.mean_touch_ac) * avg_bomb_dmg for a in atks)
        # Hasted adds 1 extra full-BAB bomb at +1 attack across the volley
        hasted_atks = [base_atk + 1] + [a + 1 for a in atks]
        nova_dpr = sum(_d20_hit_prob(a, bm.mean_touch_ac) * avg_bomb_dmg for a in hasted_atks)
        # Full-tempo 5-bomb volley DPR and exact full-tempo endurance (strict ammo conservation!)
        expected_dpr = full_volley_dpr
        daily_bombs = alch_lvl + mods["int"] + (2 if "Extra Bombs" in feats else 0)
        sustainable_rounds = round(daily_bombs / float(max(1, bombs_per_round)), 2)

    elif "Vivisectionist" in archetypes or (alch_lvl >= 8 and "Power Attack" in feats):
        # Feral Mutagen natural attacker with Sneak Attack + potion buffs
        bypasses_dr = True  # Greater Magic Fang +5 bypasses DR/magic, cold iron, silver, alignment
        bypasses_sr = True
        str_buffed = abilities["str"] + 6  # Greater Strength Mutagen (+6 alchemical)
        str_mod_b = _ability_mod(str_buffed)
        pa_pen = 1 + (bab // 4)
        pa_dmg = 2 * pa_pen
        hit_atk = bab + str_mod_b + 5 + 2 + 1 - pa_pen  # GMF +5, Heroism +2, Haste +1
        hit_p = _d20_hit_prob(hit_atk, bm.mean_ac)
        # Bite + 2 Claws + Haste Claw; amortized 6d6 Sneak Attack (~40% routine, ~85% nova)
        sa_dice = (alch_lvl + 1) // 2
        base_hit_dmg = 4.0 + str_mod_b + 5 + pa_dmg + 2  # ~1d6/1d8 + Str + GMF + PA + Good Hope
        crit_bonus = 0.10 * hit_p * base_hit_dmg  # 19-20/x2 Improved Critical Claws
        expected_dpr = 4.0 * (hit_p * (base_hit_dmg + 0.40 * 3.5 * sa_dice) + crit_bonus)
        nova_dpr = 4.0 * (hit_p * (base_hit_dmg + 0.85 * 3.5 * sa_dice) + crit_bonus)
        sustainable_rounds = 18.0

    elif metamagic_claims or (wiz_lvl >= 9 and "dpr_vs_ac27" not in cs and "control_lockdown_rate" not in cs):
        amf_resilient = False
        bypasses_sr = ("Spell Penetration" in feats or "Greater Spell Penetration" in feats)
        max_spell_lvl = min(9, (max(1, wiz_lvl or level) + 1) // 2)
        sf_bonus = 2 if "Greater Spell Focus" in feats else (1 if "Spell Focus" in feats else 0)
        top_dc = 10 + max_spell_lvl + mods["int"] + sf_bonus

        # Persistent Spell control (e.g., Persistent Slow / Glitterdust at 4th-5th slot)
        control_dc = top_dc - 1
        mean_enemy_save = (bm.mean_ref + bm.mean_will) / 2.0
        single_save_pass = _d20_save_pass_prob(int(round(mean_enemy_save)), control_dc)
        if "Persistent Spell" in feats:
            # Target must succeed twice; factor ~0.82 immunity/situational discount
            control_lockdown = (1.0 - (single_save_pass ** 2)) * 0.82
        else:
            control_lockdown = (1.0 - single_save_pass) * 0.80

        # AoE Fireball compression DPR (single-target baseline + Quicken rod burst)
        fireball_dc = 10 + 3 + mods["int"] + sf_bonus
        ref_pass = _d20_save_pass_prob(int(round(bm.mean_ref)), fireball_dc)
        save_dmg_mult = (1.0 - ref_pass) + 0.5 * ref_pass
        # Empowered Maximized Fireball: 60 + 0.5 * 35 = 77.5 base (single-target); routine mixes lower slots
        fb_dmg = 77.5 * save_dmg_mult
        expected_dpr = fb_dmg * 0.85
        nova_dpr = fb_dmg + (35.0 * save_dmg_mult if has_quicken_rod else 0.0)
        sustainable_rounds = 12.0

    elif "Cave Druid" in archetypes or (druid_lvl >= 10 and "Vital Strike" in feats):
        # Cave Druid Ooze Wild Shaper: Medium Carnivorous Crystal (7d8 slam, +4 Str BS III) +
        # Vital Strike (14d8 zero-spell / 28d8 Strong Jaw), Greater Magic Fang, Corrosive AoMF (+1d6 acid).
        # Strict RAW (APG p. 161 FAQ): Furious Focus does NOT apply to natural attacks; Weapon Focus (Slam) gives +1.
        bypasses_dr = (druid_lvl // 4) >= 3  # Greater Magic Fang +3 bypasses DR/magic, cold iron, silver
        bypasses_sr = True
        str_ooze = abilities["str"] + 4  # Beast Shape III Medium magical beast (+4 Str)
        str_mod_o = _ability_mod(str_ooze)
        gmf = max(1, druid_lvl // 4)
        pa_pen = 1 + (bab // 4)
        pa_dmg = 3 * pa_pen  # 1.5x sole natural attack
        wf_slam = 1 if any(f.lower().startswith("weapon focus") for f in feats) else 0
        has_companion = bool(entry.get("companion"))
        flank_b = 2 if has_companion else 0
        comp_dpr = 12.0 if has_companion else 0.0
        hit_atk = bab + str_mod_o + gmf + wf_slam + flank_b - pa_pen
        hit_p = _d20_hit_prob(hit_atk, bm.mean_ac)
        has_corrosive = any("corrosive" in str(it.get("name", "")).lower() for it in items)
        acid_bonus = 3.5 if has_corrosive else 0.0
        static_dmg = int(1.5 * str_mod_o) + pa_dmg + gmf
        # Zero-spell baseline (14d8 Vital Strike) vs Strong Jaw boss routine (28d8 Vital Strike)
        vs_mult = 2.0 if "Vital Strike" in feats else 1.0
        base_dice_avg = 31.5  # Carnivorous Crystal 7d8 slam (strict RAW 20/x2)
        zero_spell_hit = base_dice_avg * vs_mult + static_dmg + acid_bonus
        zero_spell_crit = 0.05 * hit_p * (base_dice_avg + static_dmg)
        zero_spell_dpr = hit_p * zero_spell_hit + zero_spell_crit + comp_dpr

        sj_base_avg = 63.0  # Strong Jaw (+2 size steps: 7d8 -> 14d8 base)
        sj_hit = sj_base_avg * vs_mult + static_dmg + acid_bonus
        sj_crit = 0.05 * hit_p * (sj_base_avg + static_dmg)
        sj_dpr = hit_p * sj_hit + sj_crit + comp_dpr

        # Strong Jaw is 4th-level (11-12 min/cast): ~3-4 casts/day cover Short/Normal boss rounds; zero-spell fills rest
        expected_dpr = sj_dpr
        nova_dpr = sj_dpr
        control_lockdown = 0.28 if druid_lvl >= 11 else 0.22
        kiting_denial = 0.20 if has_companion else 0.18
        if has_companion:
            actions_per_round = min(3.5, actions_per_round + 0.3)
        sustainable_rounds = 32.0

    elif "dpr_vs_artemis_cr12_mean" in cs or "dpr_vs_ac27" in cs or "control_lockdown_rate" in cs:
        # Parse empirical DPR and optional caster/skirmisher metrics directly from combat_summary
        dpr_text = str(cs.get("dpr_vs_artemis_cr12_mean") or cs.get("dpr_vs_ac27") or "")
        headline_m = re.search(r"([\d.]+)\s+mean CR 12 DPR", str(cs.get("headline_metric", "")))
        nums = [float(x) for x in re.findall(r"(\d+\.\d+)", dpr_text)]
        if headline_m:
            expected_dpr = float(headline_m.group(1))
            nova_dpr = max(nums) if nums else expected_dpr
        elif nums:
            expected_dpr = nums[0]
            nova_dpr = max(nums)
        if "control_lockdown_rate" in cs:
            control_lockdown = max(0.0, min(0.85, float(cs["control_lockdown_rate"])))
        if "targets_touch_ac" in cs:
            targets_touch = bool(cs["targets_touch_ac"])
        if "bypasses_sr" in cs:
            bypasses_sr = bool(cs["bypasses_sr"])
        if "amf_resilient" in cs:
            amf_resilient = bool(cs["amf_resilient"])
        if "bypasses_dr" in cs:
            bypasses_dr = bool(cs["bypasses_dr"])
        else:
            bypasses_dr = any("bypasses" in str(it.get("notes", "")).lower() or int(it.get("base_enhancement") or 0) >= 3 for it in items)
        if "kiting_damage_denial" in cs:
            kiting_denial = max(0.0, min(0.50, float(cs["kiting_damage_denial"])))
        elif "Spring Attack" in feats or "Spring-Heeled Sprint" in feats:
            kiting_denial = 0.35
        sustainable_rounds = float(cs.get("sustainable_rounds", 24.0))

    else:
        # Unoptimized / dip-heavy fallback (e.g. T04 Franken-Dip BAB +6, Str 10)
        atk = bab + max(mods["str"], mods["dex"])
        hit_p = _d20_hit_prob(atk, bm.mean_ac)
        n_atks = 1 + max(0, (bab - 1) // 5)
        expected_dpr = n_atks * hit_p * (5.5 + max(0, mods["str"]))
        nova_dpr = expected_dpr
        sustainable_rounds = 18.0

    from pf1_sys.adventuring_day_regimes import resource_spec_from_inventory_entry

    abilities_used = sorted(feats | traits | archetypes)
    rspec = resource_spec_from_inventory_entry(
        entry,
        cr_mean_ac=bm.mean_ac,
        cr_mean_touch_ac=bm.mean_touch_ac,
        full_tempo_dpr=round(expected_dpr, 2),
        nova_dpr=round(nova_dpr, 2),
        control_lockdown=round(control_lockdown, 4),
        miss_chance=miss_chance,
    )

    return BuildCombatProfile(
        build_id=build_id,
        name=name,
        level=level,
        ruleset=ruleset,
        expected_dpr_vs_ac=round(expected_dpr, 2),
        targets_touch_ac=targets_touch,
        nova_dpr=round(nova_dpr, 2),
        control_lockdown_rate=round(control_lockdown, 4),
        bypasses_sr=bypasses_sr,
        bypasses_dr=bypasses_dr,
        hp=hp,
        ac=ac,
        touch_ac=touch_ac,
        flat_footed_ac=flat_ac,
        miss_chance=miss_chance,
        kiting_damage_denial=kiting_denial,
        fort=fort,
        ref=ref,
        will=will,
        initiative=initiative,
        actions_per_round_equiv=round(actions_per_round, 2),
        sustainable_rounds_per_day=sustainable_rounds,
        amf_resilient=amf_resilient,
        wbl_spent_gp=wbl_spent,
        wbl_cap_gp=wbl_cap,
        effective_market_value_gp=round(effective_market_value, 2),
        consumable_share_pct=consumable_share_pct,
        downtime_crafting_days=round(downtime_days, 1),
        abilities_used=abilities_used,
        resource_spec=rspec,
    )


# ============================================================================
# 6. Self-Calibration Benchmark & CLI Entrypoint
# ============================================================================

def _synthetic_calibration_anchors() -> List[BuildCombatProfile]:
    from pf1_sys.adventuring_day_regimes import ResourceEnduranceSpec

    terrible_trap = BuildCombatProfile(
        build_id="CALIB_TERRIBLE_TRAP_FIGHTER12",
        name="Synthetic Anchor: Poorly Built Fighter 12",
        level=12,
        ruleset="paizo_1pp",
        expected_dpr_vs_ac=24.0,
        targets_touch_ac=False,
        nova_dpr=24.0,
        control_lockdown_rate=0.0,
        bypasses_sr=True,
        bypasses_dr=False,
        hp=68.0,
        ac=18,
        touch_ac=11,
        flat_footed_ac=17,
        miss_chance=0.0,
        kiting_damage_denial=0.0,
        fort=10,
        ref=5,
        will=3,
        initiative=2,
        actions_per_round_equiv=2.0,
        sustainable_rounds_per_day=20.0,
        amf_resilient=True,
        wbl_spent_gp=108000.0,
        wbl_cap_gp=108000.0,
        effective_market_value_gp=108000.0,
        consumable_share_pct=0.0,
        downtime_crafting_days=0.0,
        abilities_used=["Toughness_missing", "Weak_Will"],
    )
    one_shot_burner = BuildCombatProfile(
        build_id="CALIB_ONE_SHOT_POTION_BURNER",
        name="Synthetic Anchor: One-Shot Potion Spammer (No Alchemical Allocation)",
        level=12,
        ruleset="paizo_1pp",
        expected_dpr_vs_ac=115.0,
        targets_touch_ac=False,
        nova_dpr=140.0,
        control_lockdown_rate=0.0,
        bypasses_sr=True,
        bypasses_dr=True,
        hp=95.0,
        ac=34,
        touch_ac=15,
        flat_footed_ac=28,
        miss_chance=0.50,
        kiting_damage_denial=0.0,
        fort=14,
        ref=13,
        will=11,
        initiative=8,
        actions_per_round_equiv=2.9,
        sustainable_rounds_per_day=12.0,
        amf_resilient=False,
        wbl_spent_gp=108000.0,
        wbl_cap_gp=108000.0,
        effective_market_value_gp=108000.0,
        consumable_share_pct=65.0,
        downtime_crafting_days=0.0,
        abilities_used=["Single_Use_Potion_Spam", "No_Alchemical_Allocation"],
        resource_spec=ResourceEnduranceSpec(
            offense_pool_kind="consumable_martial",
            full_tempo_dpr=115.0,
            nova_dpr=140.0,
            fallback_dpr=38.0,
            haste_rounds_per_day=10.0,
            haste_dpr_bonus_fraction=0.25,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=1.0,
            hour_buff_dpr_fraction=0.30,
            hour_buff_ac_bonus=6.0,
            encounter_ac_free_charges=0.0,
            encounter_ac_paid_charges=4.0,
            encounter_ac_bonus=4.0,
            encounter_ac_paid_gp=300.0,
            miss_chance_peak=0.50,
            miss_chance_free_rounds=0.0,
            miss_chance_paid_potions=3.0,
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=750.0,
            mandatory_gp_burn_per_encounter=1250.0,
            carried_consumable_pool_gp=9000.0,
            buff_dependent_fraction=0.80,
            amf_resilient=False,
        ),
    )
    comically_op = BuildCombatProfile(
        build_id="CALIB_COMICALLY_OP_SOLO_DELETER",
        name="Synthetic Anchor: Theoretical L12 Solo-Deleter Runaway",
        level=12,
        ruleset="paizo_1pp",
        expected_dpr_vs_ac=260.0,
        targets_touch_ac=True,
        nova_dpr=310.0,
        control_lockdown_rate=0.0,
        bypasses_sr=True,
        bypasses_dr=True,
        hp=150.0,
        ac=42,
        touch_ac=28,
        flat_footed_ac=36,
        miss_chance=0.50,
        kiting_damage_denial=0.40,
        fort=28,
        ref=26,
        will=26,
        initiative=18,
        actions_per_round_equiv=3.5,
        sustainable_rounds_per_day=30.0,
        amf_resilient=True,
        wbl_spent_gp=108000.0,
        wbl_cap_gp=108000.0,
        effective_market_value_gp=486000.0,  # 4.5x WBL
        consumable_share_pct=15.0,
        downtime_crafting_days=120.0,
        abilities_used=["Infinite_WBL_Loop", "Save_Immunity", "AC_42_Displacement"],
    )
    return [terrible_trap, one_shot_burner, comically_op]


def run_calibration() -> Dict[str, Any]:
    bm12 = load_cr_benchmark(12)
    reports: List[BuildValueReport] = []

    for path in sorted(BUILDS_DIR.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        profile = profile_from_inventory_entry(entry)
        reports.append(evaluate_build_value(profile))

    for anchor in _synthetic_calibration_anchors():
        reports.append(evaluate_build_value(anchor))

    payload = {
        "schema_version": "2.0.0",
        "original_book_verified": False,
        "bestiary_source": str(BESTIARY_PATH.relative_to(ROOT)),
        "cr12_empirical_benchmark": asdict(bm12),
        "evaluated_count": len(reports),
        "band_summary": {
            band: sum(1 for r in reports if r.balance_band == band)
            for band in (
                "UNDERPOWERED_TRAP",
                "SKEWED_SPECIALIST",
                "HEALTHY_TABLE_VIABLE",
                "HIGH_OP_BORDERLINE",
                "COMICALLY_OP_OUTLIER",
            )
        },
        "endurance_summary": {
            arch: sum(1 for r in reports if r.endurance_archetype == arch)
            for arch in (
                "ALL_DAY_WORKHORSE",
                "MODERATE_ATTRITION",
                "FIFTEEN_MINUTE_NOVA",
                "GOLD_BLEED_BURNER",
            )
        },
        "reports": [r.to_dict() for r in reports],
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def _print_calibration_table(payload: Dict[str, Any]) -> None:
    bm = payload["cr12_empirical_benchmark"]
    print(
        f"CR {bm['level']} Empirical Cohort (n={bm['creature_count']} Artemis): "
        f"HP mean {bm['mean_hp']} (med {bm['median_hp']}), AC mean {bm['mean_ac']} (p75 {bm['p75_ac']}), "
        f"Touch {bm['mean_touch_ac']}, FF {bm['mean_flat_ac']}, "
        f"Saves F+{bm['mean_fort']:.1f}/R+{bm['mean_ref']:.1f}/W+{bm['mean_will']:.1f}, "
        f"SR prev {bm['sr_prevalence']*100:.1f}% (mean {bm['mean_sr']}), "
        f"Table 1-1 DC {bm['estimated_cr_save_dc']} / Atk +{bm['estimated_cr_enemy_atk']} / Dmg {bm['estimated_cr_enemy_full_dmg']}"
    )
    print("-" * 162)
    header = (
        f"{'Build ID':<42} | {'Sht':>4} {'Nrm':>4} {'Crl':>4} | {'Band (Normal)':<21} | "
        f"{'Off':>4} {'Def':>4} {'Sav':>4} {'Act':>4} {'Eco':>4} {'Vrs':>4} | {'Archetype':<19} | {'Flr':>3} {'Cil':>3}"
    )
    print(header)
    print("-" * 162)
    for r in payload["reports"]:
        print(
            f"{r['build_id']:<42} | "
            f"{r['short_day_power_index']:>4.1f} {r['normal_day_power_index']:>4.1f} {r['grueling_crawl_power_index']:>4.1f} | "
            f"{r['balance_band']:<21} | "
            f"{r['offense_axis']['score']:>4.1f} "
            f"{r['defense_axis']['score']:>4.1f} "
            f"{r['save_axis']['score']:>4.1f} "
            f"{r['action_sustainability_axis']['score']:>4.1f} "
            f"{r['economy_leverage_axis']['score']:>4.1f} "
            f"{r['versatility_resilience_axis']['score']:>4.1f} | "
            f"{r['endurance_archetype']:<19} | "
            f"{len(r['floor_failures']):>3} {len(r['ceiling_breakouts']):>3}"
        )
    print("-" * 162)
    print(f"Wrote {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    data = run_calibration()
    _print_calibration_table(data)
