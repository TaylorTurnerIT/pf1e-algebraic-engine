#!/usr/bin/env python3
"""Tier 3 Adventure-Path Campaign Encounter Priors & Shadow Magic Evaluation Engine.

Scans all 12 official Paizo Adventure Path statblock directories + the Bestiaries 1-6
uniform baseline under `data/pf1_repos/pf1-statblock-library/src/`, using pure Python
stdlib regex/line scanning after HTML tag stripping (no PyYAML dependency).

Combines:
1. Empirical AP trigger prevalences (10 combat/utility triggers), CR distributions, and
   Will-save distributions across all 12 APs + Bestiaries 1-6 baseline.
2. Conditional/situational spell re-evaluation (6 core counter-spells x 4 acquisition
   modes) using exact combat-simulated lifts and EV equations from
   `pf1_sys/multibody_power_engine.py`, explicitly enumerating all campaign-driven
   optimal acquisition-mode flips vs the Bestiaries 1-6 baseline.
3. Exact PF1e Shadow Magic disbelief evaluation (`engine/shadow_magic.py`) across each
   AP's empirical Will-save distribution for Shadow Conjuration (20%), Greater Shadow
   Conjuration (60%), Shades (80%), and Solid Shadows (+20% reality) variants.
"""

from __future__ import annotations

import html
import json
import math
import pathlib
import re
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.shadow_magic import (
    evaluate_against_will_distribution,
    simulate_shadow_trials,
)
from pf1_sys.multibody_power_engine import (
    eval_conditional_situational_spells,
    scan_bestiary_trigger_prevalence,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATBLOCK_SRC = ROOT / "data" / "pf1_repos" / "pf1-statblock-library" / "src"
OUT_PATH = ROOT / "out" / "pf1_tier3_campaign_priors_and_shadow_report.json"

AP_CORPUS_SPECS: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("tyrants_grasp", "Tyrant's Grasp", ("sb-tyrants-grasp",)),
    ("carrion_crown", "Carrion Crown", ("sb-carrion-crown",)),
    ("mummys_mask", "Mummy's Mask", ("sb-mummys-mask",)),
    ("hells_rebels", "Hell's Rebels", ("sb-hells-rebels",)),
    ("hells_vengeance", "Hell's Vengeance", ("sb-hells-vengeance",)),
    ("strange_aeons", "Strange Aeons", ("sb-strange-aeons",)),
    ("skull_shackles", "Skull & Shackles", ("sb-skull-shackles",)),
    ("giantslayer", "Giantslayer", ("sb-giantslayer",)),
    ("iron_gods", "Iron Gods", ("sb-iron-gods",)),
    ("reign_of_winter", "Reign of Winter", ("sb-reign-of-winter",)),
    ("kingmaker", "Kingmaker", ("sb-kingmaker",)),
    ("ironfang_invasion", "Ironfang Invasion", ("sb-ironfang-invasion",)),
]

BASELINE_SPEC: Tuple[str, str, Tuple[str, ...]] = (
    "bestiaries_1_6",
    "Bestiaries 1-6 Uniform Baseline",
    ("sb-bestiaries1-3", "sb-bestiaries4-6"),
)

# Exact 10 trigger regexes aligned apples-to-apples with `pf1_sys/multibody_power_engine.py`
TRIGGER_PATTERNS: Dict[str, re.Pattern[str]] = {
    "evil_aligned": re.compile(
        r"\b(?:LE|NE|CE)\s+(?:Fine|Diminutive|Tiny|Small|Medium|Large|Huge|Gargantuan|Colossal)\b",
        re.I,
    ),
    "compulsion_or_summon": re.compile(
        r"\b(?:dominate\s+person|dominate\s+monster|charm\s+person|charm\s+monster|suggestion|confusion|summon\s+monster|summon\s+nature|summon\s+\(level)\b",
        re.I,
    ),
    "grab_paralyze": re.compile(
        r"\b(?:grab|constrict|swallow whole|paralysis|paralyz|web\b|entangle)",
        re.I,
    ),
    "energy_drain_death": re.compile(
        r"\b(?:energy drain|negative level|death effect|finger of death|slay living|channel negative|enervation)",
        re.I,
    ),
    "invisibility": re.compile(
        r"\b(?:invisibility|invisible|ethereal|blur\b|displacement|blink\b)",
        re.I,
    ),
    "incorporeal": re.compile(r"\bincorporeal\b", re.I),
    "swarm": re.compile(
        r"\bswarm\s+traits|\bimmune\b[^.]{0,80}\bweapon\s+damage|\b(?:Tiny|Diminutive|Fine)\s+[a-z]+\s+\([^)]*swarm[^)]*\)",
        re.I,
    ),
    "fear": re.compile(
        r"\b(?:frightful presence|fear\s+aura|cause fear|panicked|frightened|shaken)",
        re.I,
    ),
    "fire": re.compile(
        r"\bfire\s+damage|\bbreath weapon\b[^.]{0,60}fire|\bfireball\b|\bburn\s+\(",
        re.I,
    ),
    "sr": re.compile(r"\bSR\s+\d+", re.I),
}

# Mapping from multibody_power_engine.py trigger keys to canonical 10-trigger keys
MULTIBODY_TO_AP_TRIGGER: Dict[str, str] = {
    "charm_compulsion_or_summon": "compulsion_or_summon",
    "grab_constrict_web_paralyze": "grab_paralyze",
    "invisibility_blur_ethereal": "invisibility",
    "energy_drain_death_neg_energy": "energy_drain_death",
    "incorporeal": "incorporeal",
    "swarm_weapon_immune": "swarm",
}

SHORT_SPELL_NAMES: Dict[str, str] = {
    "Protection from Evil (vs Compulsion+Summon)": "Protection from Evil",
    "Freedom of Movement": "Freedom of Movement",
    "See Invisibility": "See Invisibility",
    "Death Ward": "Death Ward",
    "Ghostbane Dirge / Force Weapon Counter": "Ghostbane Dirge",
    "Swarm AoE (Fireball / Alchemist's Fire)": "Swarm AoE (Burning Hands/Fireball)",
}

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
CR_RE = re.compile(r"\bCR\s+(\d+/\d+|\d+)\b", re.I)
WILL_PRIMARY_RE = re.compile(r"\bFort\s+[+-]?\d+[^;]*?\bWill\s+([+-]?\d+)", re.I)
WILL_FALLBACK_RE = re.compile(r"\bWill\s+([+-]\d+)\b")


def strip_html(raw: str) -> str:
    """Strip HTML tags and unescape entities cleanly before regex matching."""
    no_tags = TAG_RE.sub(" ", raw)
    return html.unescape(WS_RE.sub(" ", no_tags))


def parse_cr(plain: str) -> Optional[float]:
    """Parse PF1e CR string (integer or fraction such as 1/2, 1/3, 1/4, 1/8)."""
    m = CR_RE.search(plain)
    if not m:
        return None
    token = m.group(1)
    if "/" in token:
        num, den = token.split("/", 1)
        d = float(den)
        return float(num) / d if d != 0.0 else None
    return float(token)


def parse_will(plain: str) -> Optional[int]:
    """Parse PF1e Will save modifier from Defense block."""
    m = WILL_PRIMARY_RE.search(plain) or WILL_FALLBACK_RE.search(plain)
    if not m:
        return None
    return int(m.group(1))


def percentile(sorted_vals: Sequence[float], q: float) -> float:
    """Compute linear-interpolated percentile q in [0, 1] on pre-sorted values."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def scan_corpus(
    corpus_key: str,
    display_name: str,
    subdirs: Sequence[str],
) -> Dict[str, Any]:
    """Scan all YAML statblocks in `subdirs` for CR, Will saves, and 10 triggers."""
    files: List[pathlib.Path] = []
    for sd in subdirs:
        p = STATBLOCK_SRC / sd
        if p.exists():
            files.extend(sorted(p.rglob("*.yml")))

    trigger_counts = {k: 0 for k in TRIGGER_PATTERNS}
    crs: List[float] = []
    wills: List[int] = []

    for fp in files:
        raw = fp.read_text(encoding="utf-8", errors="ignore")
        plain = strip_html(raw)
        cr_val = parse_cr(plain)
        if cr_val is not None:
            crs.append(cr_val)
        will_val = parse_will(plain)
        if will_val is not None:
            wills.append(will_val)
        for k, rx in TRIGGER_PATTERNS.items():
            if rx.search(plain):
                trigger_counts[k] += 1

    n = len(files)
    prevalences = {k: round(v / max(1, n), 4) for k, v in trigger_counts.items()}

    crs_sorted = sorted(crs)
    wills_sorted = sorted(float(w) for w in wills)
    will_mean = statistics.mean(wills) if wills else 0.0
    will_std = statistics.pstdev(wills) if wills else 0.0

    return {
        "corpus_key": corpus_key,
        "name": display_name,
        "directories": list(subdirs),
        "statblock_count": n,
        "cr_stats": {
            "count": len(crs),
            "mean": round(statistics.mean(crs), 2) if crs else None,
            "median": round(statistics.median(crs_sorted), 2) if crs else None,
            "min": round(min(crs_sorted), 3) if crs else None,
            "max": round(max(crs_sorted), 1) if crs else None,
        },
        "will_stats": {
            "count": len(wills),
            "mean": round(will_mean, 2),
            "median": round(statistics.median(wills_sorted), 2) if wills else None,
            "std_dev": round(will_std, 2),
            "min": min(wills) if wills else None,
            "max": max(wills) if wills else None,
            "p25": round(percentile(wills_sorted, 0.25), 2) if wills else None,
            "p75": round(percentile(wills_sorted, 0.75), 2) if wills else None,
            "p90": round(percentile(wills_sorted, 0.90), 2) if wills else None,
        },
        "trigger_counts": trigger_counts,
        "trigger_prevalences": prevalences,
        "_will_mods": wills,  # internal vector stripped before JSON serialization
    }


def compute_trigger_deltas(
    ap_prev: Dict[str, float],
    base_prev: Dict[str, float],
) -> List[Dict[str, Any]]:
    """Compute sorted trigger prevalence deltas vs the Bestiaries 1-6 baseline."""
    deltas: List[Dict[str, Any]] = []
    for k in TRIGGER_PATTERNS:
        ap_v = ap_prev[k]
        base_v = base_prev[k]
        diff_pp = round((ap_v - base_v) * 100.0, 2)
        ratio = round(ap_v / base_v, 3) if base_v > 0.0 else None
        deltas.append(
            {
                "trigger": k,
                "ap_prevalence": ap_v,
                "baseline_prevalence": base_v,
                "delta_percentage_points": diff_pp,
                "abs_delta_pp": abs(diff_pp),
                "relative_ratio": ratio,
            }
        )
    deltas.sort(key=lambda d: (-d["abs_delta_pp"], -d["delta_percentage_points"], d["trigger"]))
    for d in deltas:
        d.pop("abs_delta_pp", None)
    return deltas


def evaluate_spell_modes_for_prior(
    spell_baselines: List[Dict[str, Any]],
    prevalences: Dict[str, float],
) -> List[Dict[str, Any]]:
    """Re-evaluate all 6 conditional/situational spells under a campaign trigger prior.

    Uses the exact conditional lifts, scroll costs, and opportunity-cost equations
    from `pf1_sys/multibody_power_engine.py`:
      - Sorcerer Spell Known: -0.045 utility/enc
      - Wizard Prepared Slot: -0.020 utility/enc
      - Arcanist Quick Study / Open Slot: -0.008 utility/enc
      - Scroll Carry: -(((scroll_gp * (1 + 14 * p_trig)) / 62000) * 0.45 + 0.06 * p_trig)
    """
    rows: List[Dict[str, Any]] = []
    for base in spell_baselines:
        mb_key = base["bestiary_trigger_key"]
        trig_key = MULTIBODY_TO_AP_TRIGGER[mb_key]
        p_trig = prevalences[trig_key]
        cond_lift = base["conditional_peak_lift"]
        scroll_gp = base["scroll_cost_gp"]

        uncond_ev = round(p_trig * cond_lift, 4)
        expected_scrolls_per_lvl = 1.0 + 14.0 * p_trig
        scroll_cost_u = round(
            ((scroll_gp * expected_scrolls_per_lvl) / 62000.0) * 0.45 + 0.06 * p_trig,
            5,
        )

        mode_net_ev = {
            "sorcerer_spell_known": round(uncond_ev - 0.045, 4),
            "wizard_prepared_slot": round(uncond_ev - 0.020, 4),
            "arcanist_quick_study_or_open_slot": round(uncond_ev - 0.008, 4),
            "scroll_carry": round(uncond_ev - scroll_cost_u, 4),
        }
        best_overall = max(mode_net_ev, key=lambda k: mode_net_ev[k])

        def _best_class_mode(slot_key: str) -> str:
            slot_ev = mode_net_ev[slot_key]
            scr_ev = mode_net_ev["scroll_carry"]
            if slot_ev <= 0.0 and scr_ev <= 0.0:
                return "skip_negative_ev"
            if slot_ev > scr_ev:
                return slot_key
            return "scroll_carry"

        rows.append(
            {
                "spell": base["spell"],
                "short_name": SHORT_SPELL_NAMES.get(base["spell"], base["spell"]),
                "spell_level": base["spell_level"],
                "scroll_cost_gp": scroll_gp,
                "trigger_key": trig_key,
                "p_trigger": p_trig,
                "conditional_peak_lift": cond_lift,
                "tail_risk_tpk_reduction": base["tail_risk_tpk_reduction"],
                "unconditional_expected_lift": uncond_ev,
                "scroll_cost_utility_equiv": scroll_cost_u,
                "net_ev_by_acquisition_mode": mode_net_ev,
                "optimal_acquisition_mode": best_overall,
                "class_optimal_modes": {
                    "wizard": _best_class_mode("wizard_prepared_slot"),
                    "sorcerer": _best_class_mode("sorcerer_spell_known"),
                    "arcanist": _best_class_mode("arcanist_quick_study_or_open_slot"),
                },
            }
        )
    return rows


def detect_acquisition_mode_flips(
    ap_key: str,
    ap_name: str,
    ap_spells: List[Dict[str, Any]],
    base_spells: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Compare AP spell optimal modes vs Bestiaries 1-6 baseline and return all flips."""
    base_by_spell = {s["spell"]: s for s in base_spells}
    flips: List[Dict[str, Any]] = []

    for ap_s in ap_spells:
        b_s = base_by_spell[ap_s["spell"]]
        # 1. Overall 4-mode winner flip
        if ap_s["optimal_acquisition_mode"] != b_s["optimal_acquisition_mode"]:
            flips.append(
                {
                    "ap_key": ap_key,
                    "ap_name": ap_name,
                    "spell": ap_s["spell"],
                    "short_name": ap_s["short_name"],
                    "flip_scope": "overall_4_mode",
                    "baseline_mode": b_s["optimal_acquisition_mode"],
                    "campaign_mode": ap_s["optimal_acquisition_mode"],
                    "baseline_p_trigger": b_s["p_trigger"],
                    "campaign_p_trigger": ap_s["p_trigger"],
                    "baseline_uncond_ev": b_s["unconditional_expected_lift"],
                    "campaign_uncond_ev": ap_s["unconditional_expected_lift"],
                    "campaign_net_ev": ap_s["net_ev_by_acquisition_mode"],
                }
            )
        # 2. Per-class optimal mode vs Scroll flips (Wizard, Sorcerer, Arcanist)
        for cls_name in ("wizard", "sorcerer", "arcanist"):
            b_cls = b_s["class_optimal_modes"][cls_name]
            a_cls = ap_s["class_optimal_modes"][cls_name]
            if a_cls != b_cls:
                flips.append(
                    {
                        "ap_key": ap_key,
                        "ap_name": ap_name,
                        "spell": ap_s["spell"],
                        "short_name": ap_s["short_name"],
                        "flip_scope": f"{cls_name}_vs_scroll",
                        "baseline_mode": b_cls,
                        "campaign_mode": a_cls,
                        "baseline_p_trigger": b_s["p_trigger"],
                        "campaign_p_trigger": ap_s["p_trigger"],
                        "baseline_uncond_ev": b_s["unconditional_expected_lift"],
                        "campaign_uncond_ev": ap_s["unconditional_expected_lift"],
                        "campaign_net_ev": ap_s["net_ev_by_acquisition_mode"],
                    }
                )
        # 3. Positive-EV threshold crossings for Wizard Prepared & Sorcerer Known
        for mode_key in ("wizard_prepared_slot", "sorcerer_spell_known"):
            b_ev = b_s["net_ev_by_acquisition_mode"][mode_key]
            a_ev = ap_s["net_ev_by_acquisition_mode"][mode_key]
            if (b_ev > 0.0) != (a_ev > 0.0):
                flips.append(
                    {
                        "ap_key": ap_key,
                        "ap_name": ap_name,
                        "spell": ap_s["spell"],
                        "short_name": ap_s["short_name"],
                        "flip_scope": f"{mode_key}_sign_crossing",
                        "baseline_mode": f"positive ({b_ev:+.4f})" if b_ev > 0.0 else f"non_positive ({b_ev:+.4f})",
                        "campaign_mode": f"positive ({a_ev:+.4f})" if a_ev > 0.0 else f"non_positive ({a_ev:+.4f})",
                        "baseline_p_trigger": b_s["p_trigger"],
                        "campaign_p_trigger": ap_s["p_trigger"],
                        "baseline_uncond_ev": b_s["unconditional_expected_lift"],
                        "campaign_uncond_ev": ap_s["unconditional_expected_lift"],
                        "campaign_net_ev": ap_s["net_ev_by_acquisition_mode"],
                    }
                )
    return flips


def evaluate_shadow_suite_for_corpus(will_mods: Sequence[int]) -> Dict[str, Any]:
    """Evaluate Shadow Conjuration, Greater Shadow Conjuration, Shades & Solid Shadows
    across a corpus's empirical enemy Will-save distribution."""
    variants = [
        ("shadow_conjuration", False),
        ("shadow_conjuration", True),
        ("greater_shadow_conjuration", False),
        ("greater_shadow_conjuration", True),
        ("shades", False),
        ("shades", True),
    ]
    profiles = {
        "shadow_specialist_focus2": {"caster_stat_mod": 6, "spell_focus_bonus": 2},
        "standard_caster_no_focus": {"caster_stat_mod": 5, "spell_focus_bonus": 0},
    }
    out: Dict[str, Any] = {}
    for prof_name, prof_cfg in profiles.items():
        prof_res: Dict[str, Any] = {}
        for sp_key, solid in variants:
            label = f"{sp_key}{'_solid' if solid else ''}"
            prof_res[label] = evaluate_against_will_distribution(
                spell_key=sp_key,
                will_mods=will_mods,
                base_value=1.0,
                caster_stat_mod=prof_cfg["caster_stat_mod"],
                spell_focus_bonus=prof_cfg["spell_focus_bonus"],
                solid_shadows=solid,
                k_toolbox_examples=(4, 6, 8),
                p_single_ref=0.12,
            )
        out[prof_name] = prof_res
    return out


def run_all() -> Dict[str, Any]:
    """Run full Tier 3 Campaign Priors & Shadow Magic Disbelief analysis."""
    print("[1/4] Computing baseline conditional spell combat lifts from multibody_power_engine...")
    mb_bestiary = scan_bestiary_trigger_prevalence()
    seeds = list(range(1001, 1025))
    spell_baselines = eval_conditional_situational_spells(mb_bestiary, seeds)

    print("[2/4] Scanning Bestiaries 1-6 baseline + all 12 official Paizo Adventure Paths...")
    base_corpus = scan_corpus(*BASELINE_SPEC)
    base_wills = base_corpus.pop("_will_mods")

    ap_corpora: Dict[str, Dict[str, Any]] = {}
    ap_wills_map: Dict[str, List[int]] = {}
    for key, name, subdirs in AP_CORPUS_SPECS:
        c = scan_corpus(key, name, subdirs)
        ap_wills_map[key] = c.pop("_will_mods")
        c["top_trigger_deltas_vs_baseline"] = compute_trigger_deltas(
            c["trigger_prevalences"],
            base_corpus["trigger_prevalences"],
        )
        ap_corpora[key] = c

    print("[3/4] Re-evaluating 6 conditional spells x 4 acquisition modes & detecting campaign flips...")
    base_spells = evaluate_spell_modes_for_prior(
        spell_baselines, base_corpus["trigger_prevalences"]
    )
    all_flips: List[Dict[str, Any]] = []
    flips_by_ap: Dict[str, List[Dict[str, Any]]] = {}

    for key, c in ap_corpora.items():
        ap_spells = evaluate_spell_modes_for_prior(
            spell_baselines, c["trigger_prevalences"]
        )
        c["conditional_spells"] = ap_spells
        ap_flips = detect_acquisition_mode_flips(
            key, c["name"], ap_spells, base_spells
        )
        flips_by_ap[key] = ap_flips
        all_flips.extend(ap_flips)

    print("[4/4] Evaluating Shadow Magic disbelief & toolbox break-evens across all AP Will distributions...")
    base_shadow = evaluate_shadow_suite_for_corpus(base_wills)
    for key, c in ap_corpora.items():
        c["shadow_magic_evaluation"] = evaluate_shadow_suite_for_corpus(ap_wills_map[key])

    # Monte Carlo cross-check at Bestiaries 1-6 median Will save
    base_med_will = int(round(base_corpus["will_stats"]["median"] or 6))
    mc_validation = {
        "target_will_mod_baseline_median": base_med_will,
        "shadow_conjuration_focus2": simulate_shadow_trials(
            "shadow_conjuration", target_will_mod=base_med_will, base_value=1.0,
            caster_stat_mod=6, spell_focus_bonus=2, solid_shadows=False, n_trials=50_000, seed=777,
        ),
        "greater_shadow_conjuration_solid_focus2": simulate_shadow_trials(
            "greater_shadow_conjuration", target_will_mod=base_med_will, base_value=1.0,
            caster_stat_mod=6, spell_focus_bonus=2, solid_shadows=True, n_trials=50_000, seed=778,
        ),
        "shades_focus2": simulate_shadow_trials(
            "shades", target_will_mod=base_med_will, base_value=1.0,
            caster_stat_mod=6, spell_focus_bonus=2, solid_shadows=False, n_trials=50_000, seed=779,
        ),
    }

    report: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "methodology": {
            "statblock_parser": "Pure Python stdlib HTML-stripped regex/line scanner (no PyYAML)",
            "conditional_spell_lifts_source": "pf1_sys/multibody_power_engine.py (seeds 1001..1024)",
            "acquisition_mode_opportunity_costs": {
                "sorcerer_spell_known": 0.045,
                "wizard_prepared_slot": 0.020,
                "arcanist_quick_study_or_open_slot": 0.008,
                "scroll_carry_formula": "((scroll_gp * (1 + 14 * p_trig)) / 62000) * 0.45 + 0.06 * p_trig",
            },
            "shadow_magic_rules": {
                "disbelief_formula": "clamp((21 - (dc - target_will_mod)) / 20, 0.05, 0.95)",
                "solid_shadows": "+0.20 reality (capped at 1.0), +1 spell slot level (Shades + Solid Shadows requires Metamagic Rod or -1 reducer above 9th-level slots)",
                "caster_profiles": {
                    "shadow_specialist_focus2": "caster_stat_mod=+6, spell_focus_bonus=+2 (DC = 18 + spell_level)",
                    "standard_caster_no_focus": "caster_stat_mod=+5, spell_focus_bonus=0 (DC = 15 + spell_level)",
                },
            },
        },
        "baseline_bestiaries_1_6": {
            **base_corpus,
            "conditional_spells": base_spells,
            "shadow_magic_evaluation": base_shadow,
        },
        "adventure_paths": ap_corpora,
        "campaign_acquisition_mode_flips": {
            "total_flip_events": len(all_flips),
            "overall_4_mode_flips": [f for f in all_flips if f["flip_scope"] == "overall_4_mode"],
            "wizard_vs_scroll_flips": [f for f in all_flips if f["flip_scope"] == "wizard_vs_scroll"],
            "sorcerer_vs_scroll_flips": [f for f in all_flips if f["flip_scope"] == "sorcerer_vs_scroll"],
            "arcanist_vs_scroll_flips": [f for f in all_flips if f["flip_scope"] == "arcanist_vs_scroll"],
            "positive_ev_sign_crossings": [
                f for f in all_flips if f["flip_scope"].endswith("_sign_crossing")
            ],
            "by_ap": flips_by_ap,
        },
        "shadow_magic_monte_carlo_validation": mc_validation,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    _print_summary(report)
    return report


def _print_summary(report: Dict[str, Any]) -> None:
    """Print clean console summary of all 12 APs, top deltas, mode flips, and Shadow stats."""
    base = report["baseline_bestiaries_1_6"]
    print("\n=== BESTIARIES 1-6 BASELINE ===")
    print(
        f"  {base['name']:30s} | n={base['statblock_count']:4d} | "
        f"CR mean={base['cr_stats']['mean']:5.2f} med={base['cr_stats']['median']:4.1f} | "
        f"Will mean={base['will_stats']['mean']:5.2f} med={base['will_stats']['median']:4.1f}"
    )

    print("\n=== 12 PAIZO ADVENTURE PATHS: STATS & TOP TRIGGER DELTAS VS BASELINE ===")
    for _, ap in report["adventure_paths"].items():
        top3 = ", ".join(
            f"{d['trigger']} ({d['ap_prevalence']:.1%}, {d['delta_percentage_points']:+.1f}pp)"
            for d in ap["top_trigger_deltas_vs_baseline"][:3]
        )
        print(
            f"  {ap['name']:20s} | n={ap['statblock_count']:3d} | "
            f"CR mean={ap['cr_stats']['mean']:5.2f} med={ap['cr_stats']['median']:4.1f} | "
            f"Will mean={ap['will_stats']['mean']:5.2f} med={ap['will_stats']['median']:4.1f} | "
            f"Top: {top3}"
        )

    flips = report["campaign_acquisition_mode_flips"]
    print("\n=== CAMPAIGN-DRIVEN ACQUISITION-MODE FLIPS VS BESTIARIES 1-6 ===")
    for scope_label, key in [
        ("Overall 4-Mode Flips (Scroll <-> Arcanist Quick Study)", "overall_4_mode_flips"),
        ("Wizard Flips (Scroll / Skip <-> Wizard Prepared Slot)", "wizard_vs_scroll_flips"),
        ("Sorcerer / Sign Crossings (Wizard Prepared / Sorcerer Known EV Sign)", "positive_ev_sign_crossings"),
    ]:
        items = flips[key]
        print(f"  [{scope_label}] ({len(items)} flips):")
        for f in items:
            print(
                f"    - {f['ap_name']:18s} | {f['short_name']:32s} | "
                f"{f['baseline_mode']} -> {f['campaign_mode']} "
                f"(p={f['baseline_p_trigger']:.1%}->{f['campaign_p_trigger']:.1%})"
            )

    print("\n=== SHADOW MAGIC DISBELIEF STATS BY AP (Shadow Specialist: +6 stat, +2 Spell Focus) ===")
    header = (
        f"  {'Corpus':20s} | {'SC20% p_d/E[M]/BE':19s} | {'SC+S40% p_d/E[M]/BE':19s} | "
        f"{'GSC60% p_d/E[M]/BE':19s} | {'Shades80% p_d/E[M]/BE':21s}"
    )
    print(header)
    for label, sm_root in [("Bestiaries 1-6", base["shadow_magic_evaluation"])] + [
        (ap["name"], ap["shadow_magic_evaluation"])
        for ap in report["adventure_paths"].values()
    ]:
        prof = sm_root["shadow_specialist_focus2"]
        def _fmt(k: str) -> str:
            r = prof[k]
            return f"{r['mean_p_disbelieve']:.2f}/{r['mean_effective_reality_multiplier']:.2f}/{r['break_even_toolbox_versatility_factor']:.2f}x"
        print(
            f"  {label:20s} | {_fmt('shadow_conjuration'):19s} | "
            f"{_fmt('shadow_conjuration_solid'):19s} | "
            f"{_fmt('greater_shadow_conjuration'):19s} | "
            f"{_fmt('shades'):21s}"
        )

    print(f"\nWrote report -> {OUT_PATH}")


if __name__ == "__main__":
    run_all()
