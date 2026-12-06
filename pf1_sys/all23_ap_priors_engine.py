#!/usr/bin/env python3
"""All-23 Paizo Adventure Paths Campaign Priors & Combat Defense Engine.

Inspects all `src/sb-*` folders under `data/pf1_repos/pf1-statblock-library/`,
reconciles `module.json` (`22` official `AP - *` packs) and `README.md` (`23` items
listed under `## APs`, which adds `sb-emerald-spire` Megadungeon while 3.5e APs
Second Darkness and Legacy of Fire are absent), and evaluates every statblock
using pure Python stdlib HTML-stripped regex scanning (NO `import yaml`).

Reuses exact trigger patterns, conditional spell EV equations, and Shadow Magic
disbelief evaluations from `pf1_sys/campaign_priors_engine.py`,
`pf1_sys/multibody_power_engine.py`, and `engine/shadow_magic.py` for 100%
apples-to-apples comparability.
"""

from __future__ import annotations

import json
import pathlib
import re
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.shadow_magic import simulate_shadow_trials
from pf1_sys.campaign_priors_engine import (
    BASELINE_SPEC,
    TRIGGER_PATTERNS,
    compute_trigger_deltas,
    detect_acquisition_mode_flips,
    evaluate_shadow_suite_for_corpus,
    evaluate_spell_modes_for_prior,
    parse_cr,
    percentile,
    strip_html,
)
from pf1_sys.multibody_power_engine import (
    eval_conditional_situational_spells,
    scan_bestiary_trigger_prevalence,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATBLOCK_LIB_ROOT = ROOT / "data" / "pf1_repos" / "pf1-statblock-library"
STATBLOCK_SRC = STATBLOCK_LIB_ROOT / "src"
MODULE_JSON_PATH = STATBLOCK_LIB_ROOT / "module.json"
ARTEMIS_BESTIARY_PATH = ROOT / "data" / "artemis_api" / "bestiary.json"
OUT_PATH = ROOT / "out" / "pf1_all23_ap_campaign_priors_report.json"

# Canonical chronological order of all 22 PF1e-ruleset Paizo Adventure Paths present on disk.
# (AP #3 Second Darkness and AP #4 Legacy of Fire were published for D&D 3.5e and are absent.)
CANONICAL_AP_ORDER: List[Tuple[str, str, str]] = [
    ("rise_of_runelords", "Rise of the Runelords", "sb-rise-of-runelords"),
    ("curse_crimson_throne", "Curse of the Crimson Throne", "sb-curse-crimson-throne"),
    ("council_of_thieves", "Council of Thieves", "sb-council-of-thieves"),
    ("kingmaker", "Kingmaker", "sb-kingmaker"),
    ("serpents_skull", "Serpent's Skull", "sb-serpents-skull"),
    ("carrion_crown", "Carrion Crown", "sb-carrion-crown"),
    ("jade_regent", "Jade Regent", "sb-jade-regent"),
    ("skull_shackles", "Skull & Shackles", "sb-skull-shackles"),
    ("shattered_star", "Shattered Star", "sb-shattered-star"),
    ("reign_of_winter", "Reign of Winter", "sb-reign-of-winter"),
    ("wrath_righteous", "Wrath of the Righteous", "sb-wrath-righteous"),
    ("mummys_mask", "Mummy's Mask", "sb-mummys-mask"),
    ("iron_gods", "Iron Gods", "sb-iron-gods"),
    ("giantslayer", "Giantslayer", "sb-giantslayer"),
    ("hells_rebels", "Hell's Rebels", "sb-hells-rebels"),
    ("hells_vengeance", "Hell's Vengeance", "sb-hells-vengeance"),
    ("strange_aeons", "Strange Aeons", "sb-strange-aeons"),
    ("ironfang_invasion", "Ironfang Invasion", "sb-ironfang-invasion"),
    ("ruins_of_azlant", "Ruins of Azlant", "sb-ruins-of-azlant"),
    ("war_for_the_crown", "War for the Crown", "sb-war-for-the-crown"),
    ("return_of_runelords", "Return of the Runelords", "sb-return-of-runelords"),
    ("tyrants_grasp", "Tyrant's Grasp", "sb-tyrants-grasp"),
]

# Listed under "## APs" in pf1-statblock-library/README.md (making 23 entries in README),
# though labeled "Emerald Spire Megadungeon" in module.json and also listed under "## Modules".
README_EXTRA_AP_FOLDER: Tuple[str, str, str] = (
    "emerald_spire",
    "Emerald Spire Megadungeon",
    "sb-emerald-spire",
)

AC_RE = re.compile(r"\bAC\s+(-?\d+(?:\s+\d+)?)\s*,\s*touch\s+(-?\d+(?:\s+\d+)?)", re.I)
SAVES_RE = re.compile(
    r"\bFort\s+([+-]?\d+(?:\s+\d+)?)(?:\s*\([^)]*\))?\s*,\s*"
    r"Ref\s+([+-]?\d+(?:\s+\d+)?)(?:\s*\([^)]*\))?\s*,\s*"
    r"Will(?:\s+([+-]?\d+(?:\s+\d+)?))?",
    re.I,
)
WILL_PRIMARY_RE = re.compile(r"\bFort\s+[+-]?\d+[^;]*?\bWill\s+([+-]?\d+)", re.I)
WILL_FALLBACK_RE = re.compile(r"\bWill\s+([+-]\d+)\b")
SR_VALUE_RE = re.compile(r"\bSR\s+(\d+(?:\s+\d+)?)", re.I)
CR_TOKEN_RE = re.compile(r"^\s*(\d+/\d+|\d+)\s*$")


def _clean_int(token: str) -> int:
    """Parse integer tokens even when PDF OCR introduced an internal space (e.g. '2 7')."""
    return int(token.replace(" ", ""))


def _parse_cr_token(token: Any) -> Optional[float]:
    """Parse CR string or numeric value into a float."""
    if isinstance(token, (int, float)):
        return float(token)
    if not isinstance(token, str):
        return None
    m = CR_TOKEN_RE.match(token)
    if not m:
        return None
    raw = m.group(1)
    if "/" in raw:
        num, den = raw.split("/", 1)
        d = float(den)
        return float(num) / d if d != 0.0 else None
    return float(raw)


def parse_combat_defenses(plain: str) -> Dict[str, Optional[int]]:
    """Extract Full AC, Touch AC, Fort, Ref, Will, and SR value from HTML-stripped text."""
    ac_val: Optional[int] = None
    touch_val: Optional[int] = None
    fort_val: Optional[int] = None
    ref_val: Optional[int] = None
    will_val: Optional[int] = None
    sr_val: Optional[int] = None

    m_ac = AC_RE.search(plain)
    if m_ac:
        ac_val = _clean_int(m_ac.group(1))
        touch_val = _clean_int(m_ac.group(2))

    m_sv = SAVES_RE.search(plain)
    if m_sv:
        fort_val = _clean_int(m_sv.group(1))
        ref_val = _clean_int(m_sv.group(2))
        if m_sv.group(3) is not None:
            will_val = _clean_int(m_sv.group(3))

    if will_val is None:
        m_w = WILL_PRIMARY_RE.search(plain) or WILL_FALLBACK_RE.search(plain)
        if m_w:
            will_val = int(m_w.group(1))

    m_sr = SR_VALUE_RE.search(plain)
    if m_sr:
        sr_val = _clean_int(m_sr.group(1))

    return {
        "ac": ac_val,
        "touch_ac": touch_val,
        "fort": fort_val,
        "ref": ref_val,
        "will": will_val,
        "sr": sr_val,
    }


def summarize_numeric(vals: Sequence[float], digits: int = 2) -> Dict[str, Any]:
    """Compute distribution summary (count, mean, median, std_dev, min, max, percentiles)."""
    if not vals:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "std_dev": None,
            "min": None,
            "max": None,
            "p25": None,
            "p75": None,
            "p90": None,
        }
    fvals = sorted(float(v) for v in vals)
    return {
        "count": len(fvals),
        "mean": round(statistics.mean(fvals), digits),
        "median": round(statistics.median(fvals), digits),
        "std_dev": round(statistics.pstdev(fvals), digits),
        "min": round(fvals[0], 3 if any(x != int(x) for x in fvals) else 0),
        "max": round(fvals[-1], 3 if any(x != int(x) for x in fvals) else 0),
        "p25": round(percentile(fvals, 0.25), digits),
        "p75": round(percentile(fvals, 0.75), digits),
        "p90": round(percentile(fvals, 0.90), digits),
    }


def discover_ap_inventory() -> Dict[str, Any]:
    """Inspect all `src/sb-*` folders and reconcile `module.json` AP packs with disk."""
    disk_folders = sorted(p.name for p in STATBLOCK_SRC.glob("sb-*") if p.is_dir())
    module_ap_packs: List[Dict[str, str]] = []
    if MODULE_JSON_PATH.exists():
        mod = json.loads(MODULE_JSON_PATH.read_text(encoding="utf-8"))
        for pack in mod.get("packs", []):
            label = str(pack.get("label", ""))
            name = str(pack.get("name", ""))
            if label.startswith("AP - ") and name:
                module_ap_packs.append({"folder": name, "label": label})

    known_ap_folders = {folder for _, _, folder in CANONICAL_AP_ORDER}
    extra_module_aps = [
        p for p in module_ap_packs if p["folder"] not in known_ap_folders and (STATBLOCK_SRC / p["folder"]).is_dir()
    ]
    ap_specs = [
        (key, name, (folder,))
        for key, name, folder in CANONICAL_AP_ORDER
        if (STATBLOCK_SRC / folder).is_dir()
    ]
    for p in extra_module_aps:
        folder = p["folder"]
        slug = folder.removeprefix("sb-").replace("-", "_")
        label = p["label"].removeprefix("AP - ").strip()
        ap_specs.append((slug, label, (folder,)))

    return {
        "total_sb_folders_on_disk": len(disk_folders),
        "all_sb_folders_on_disk": disk_folders,
        "official_ap_folders_in_module_json": len(module_ap_packs),
        "official_ap_folders_found_on_disk": len(ap_specs),
        "readme_listed_extra_megadungeon": README_EXTRA_AP_FOLDER[2]
        if (STATBLOCK_SRC / README_EXTRA_AP_FOLDER[2]).is_dir()
        else None,
        "missing_3_5e_paizo_aps_not_in_pf1_library": [
            "Second Darkness (3.5e, AP #3)",
            "Legacy of Fire (3.5e, AP #4)",
        ],
        "ap_specs": ap_specs,
    }


def scan_corpus_full(
    corpus_key: str,
    display_name: str,
    subdirs: Sequence[str],
) -> Dict[str, Any]:
    """Scan all YAML statblocks in `subdirs` for triggers, CR, defenses, and touch gap."""
    files: List[pathlib.Path] = []
    for sd in subdirs:
        p = STATBLOCK_SRC / sd
        if p.exists():
            files.extend(sorted(p.rglob("*.yml")))

    trigger_counts = {k: 0 for k in TRIGGER_PATTERNS}
    crs: List[float] = []
    acs: List[int] = []
    touches: List[int] = []
    gaps: List[int] = []
    forts: List[int] = []
    refs: List[int] = []
    wills: List[int] = []
    sr_vals: List[int] = []

    for fp in files:
        raw = fp.read_text(encoding="utf-8", errors="ignore")
        plain = strip_html(raw)
        cr_val = parse_cr(plain)
        if cr_val is not None:
            crs.append(cr_val)
        defs = parse_combat_defenses(plain)
        if defs["ac"] is not None:
            acs.append(defs["ac"])
        if defs["touch_ac"] is not None:
            touches.append(defs["touch_ac"])
        if defs["ac"] is not None and defs["touch_ac"] is not None:
            gaps.append(defs["ac"] - defs["touch_ac"])
        if defs["fort"] is not None:
            forts.append(defs["fort"])
        if defs["ref"] is not None:
            refs.append(defs["ref"])
        if defs["will"] is not None:
            wills.append(defs["will"])
        if defs["sr"] is not None:
            sr_vals.append(defs["sr"])

        for k, rx in TRIGGER_PATTERNS.items():
            if rx.search(plain):
                trigger_counts[k] += 1

    n = len(files)
    prevalences = {k: round(v / max(1, n), 4) for k, v in trigger_counts.items()}

    cr_stats = summarize_numeric(crs, digits=2)
    ac_stats = summarize_numeric(acs, digits=2)
    touch_stats = summarize_numeric(touches, digits=2)
    gap_stats = summarize_numeric(gaps, digits=2)
    fort_stats = summarize_numeric(forts, digits=2)
    ref_stats = summarize_numeric(refs, digits=2)
    will_stats = summarize_numeric(wills, digits=2)
    sr_value_stats = summarize_numeric(sr_vals, digits=2)

    n_gaps = max(1, len(gaps))
    n_touch = max(1, len(touches))
    firearm_touch_profile = {
        "mean_ac_touch_gap": gap_stats["mean"],
        "median_ac_touch_gap": gap_stats["median"],
        "pct_gap_ge_10": round(sum(1 for g in gaps if g >= 10) / n_gaps, 4) if gaps else None,
        "pct_gap_ge_15": round(sum(1 for g in gaps if g >= 15) / n_gaps, 4) if gaps else None,
        "pct_touch_ac_le_12": round(sum(1 for t in touches if t <= 12) / n_touch, 4) if touches else None,
        "sr_prevalence": prevalences["sr"],
        "sr_mean_when_present": sr_value_stats["mean"],
        "sr_median_when_present": sr_value_stats["median"],
    }

    combat_defense_summary = {
        "cr_mean": cr_stats["mean"],
        "cr_median": cr_stats["median"],
        "full_ac_mean": ac_stats["mean"],
        "full_ac_median": ac_stats["median"],
        "touch_ac_mean": touch_stats["mean"],
        "touch_ac_median": touch_stats["median"],
        "ac_touch_gap_mean": gap_stats["mean"],
        "ac_touch_gap_median": gap_stats["median"],
        "fort_mean": fort_stats["mean"],
        "fort_median": fort_stats["median"],
        "ref_mean": ref_stats["mean"],
        "ref_median": ref_stats["median"],
        "will_mean": will_stats["mean"],
        "will_median": will_stats["median"],
        "sr_prevalence": prevalences["sr"],
    }

    return {
        "corpus_key": corpus_key,
        "name": display_name,
        "directories": list(subdirs),
        "statblock_count": n,
        "cr_stats": cr_stats,
        "full_ac_stats": ac_stats,
        "touch_ac_stats": touch_stats,
        "ac_touch_gap_stats": gap_stats,
        "fort_stats": fort_stats,
        "ref_stats": ref_stats,
        "will_stats": will_stats,
        "sr_value_stats": sr_value_stats,
        "combat_defense_summary": combat_defense_summary,
        "firearm_touch_attack_profile": firearm_touch_profile,
        "trigger_counts": trigger_counts,
        "trigger_prevalences": prevalences,
        "_will_mods": wills,
    }


def evaluate_artemis_bestiary(baseline_corpus: Dict[str, Any]) -> Dict[str, Any]:
    """Cross-check Bestiaries 1-6 baseline against `data/artemis_api/bestiary.json`."""
    if not ARTEMIS_BESTIARY_PATH.exists():
        return {"available": False, "path": str(ARTEMIS_BESTIARY_PATH)}

    raw = json.loads(ARTEMIS_BESTIARY_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return {"available": False, "error": "Unexpected non-list JSON structure"}

    crs: List[float] = []
    acs: List[float] = []
    touches: List[float] = []
    gaps: List[float] = []
    forts: List[float] = []
    refs: List[float] = []
    wills: List[float] = []
    srs: List[float] = []

    for entry in raw:
        cr_v = _parse_cr_token(entry.get("cr"))
        if cr_v is not None:
            crs.append(cr_v)
        st = entry.get("stats") or {}
        ac = st.get("ac")
        touch = st.get("ac_touch")
        fort = st.get("fort")
        ref = st.get("ref")
        will = st.get("will")
        sr = st.get("sr")
        if isinstance(ac, (int, float)):
            acs.append(float(ac))
        if isinstance(touch, (int, float)):
            touches.append(float(touch))
        if isinstance(ac, (int, float)) and isinstance(touch, (int, float)):
            gaps.append(float(ac) - float(touch))
        if isinstance(fort, (int, float)):
            forts.append(float(fort))
        if isinstance(ref, (int, float)):
            refs.append(float(ref))
        if isinstance(will, (int, float)):
            wills.append(float(will))
        if isinstance(sr, (int, float)) and sr > 0:
            srs.append(float(sr))

    n = len(raw)
    sr_rate = round(len(srs) / max(1, n), 4)
    art_summary = {
        "cr_mean": round(statistics.mean(crs), 2) if crs else None,
        "full_ac_mean": round(statistics.mean(acs), 2) if acs else None,
        "touch_ac_mean": round(statistics.mean(touches), 2) if touches else None,
        "ac_touch_gap_mean": round(statistics.mean(gaps), 2) if gaps else None,
        "fort_mean": round(statistics.mean(forts), 2) if forts else None,
        "ref_mean": round(statistics.mean(refs), 2) if refs else None,
        "will_mean": round(statistics.mean(wills), 2) if wills else None,
        "sr_prevalence": sr_rate,
        "sr_mean_when_present": round(statistics.mean(srs), 2) if srs else None,
    }
    b_sum = baseline_corpus["combat_defense_summary"]
    deltas = {
        k: round(art_summary[k] - b_sum[k], 4)
        for k in ("cr_mean", "full_ac_mean", "touch_ac_mean", "ac_touch_gap_mean", "fort_mean", "ref_mean", "will_mean", "sr_prevalence")
        if art_summary.get(k) is not None and b_sum.get(k) is not None
    }
    return {
        "available": True,
        "path": str(ARTEMIS_BESTIARY_PATH.relative_to(ROOT)),
        "creature_count": n,
        "cr_stats": summarize_numeric(crs, digits=2),
        "full_ac_stats": summarize_numeric(acs, digits=2),
        "touch_ac_stats": summarize_numeric(touches, digits=2),
        "ac_touch_gap_stats": summarize_numeric(gaps, digits=2),
        "fort_stats": summarize_numeric(forts, digits=2),
        "ref_stats": summarize_numeric(refs, digits=2),
        "will_stats": summarize_numeric(wills, digits=2),
        "sr_value_stats": summarize_numeric(srs, digits=2),
        "summary": art_summary,
        "delta_artemis_minus_bestiaries_1_6": deltas,
    }


def build_extremes_and_rankings(ap_corpora: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Compute cross-AP rankings and highlight extreme campaigns."""
    items = list(ap_corpora.values())

    def _top_bottom(metric_name: str, getter) -> Dict[str, Any]:
        ranked = sorted(
            [
                {"ap_key": c["corpus_key"], "name": c["name"], "value": getter(c)}
                for c in items
                if getter(c) is not None
            ],
            key=lambda x: (-x["value"], x["name"]),
        )
        return {
            "metric": metric_name,
            "highest": ranked[0] if ranked else None,
            "lowest": ranked[-1] if ranked else None,
            "top_3": ranked[:3],
            "bottom_3": ranked[-3:],
        }

    metrics = {
        "sr_prevalence": _top_bottom("SR %", lambda c: c["trigger_prevalences"]["sr"]),
        "energy_drain_death_prevalence": _top_bottom(
            "Energy Drain / Death %", lambda c: c["trigger_prevalences"]["energy_drain_death"]
        ),
        "evil_aligned_prevalence": _top_bottom(
            "Evil Aligned %", lambda c: c["trigger_prevalences"]["evil_aligned"]
        ),
        "compulsion_or_summon_prevalence": _top_bottom(
            "Compulsion / Summon %", lambda c: c["trigger_prevalences"]["compulsion_or_summon"]
        ),
        "grab_paralyze_prevalence": _top_bottom(
            "Grab / Paralyze %", lambda c: c["trigger_prevalences"]["grab_paralyze"]
        ),
        "invisibility_prevalence": _top_bottom(
            "Invisibility / Blur %", lambda c: c["trigger_prevalences"]["invisibility"]
        ),
        "incorporeal_prevalence": _top_bottom(
            "Incorporeal %", lambda c: c["trigger_prevalences"]["incorporeal"]
        ),
        "swarm_prevalence": _top_bottom("Swarm %", lambda c: c["trigger_prevalences"]["swarm"]),
        "fear_prevalence": _top_bottom("Fear %", lambda c: c["trigger_prevalences"]["fear"]),
        "fire_prevalence": _top_bottom("Fire %", lambda c: c["trigger_prevalences"]["fire"]),
        "cr_mean": _top_bottom("Mean CR", lambda c: c["cr_stats"]["mean"]),
        "will_mean": _top_bottom("Mean Will Save", lambda c: c["will_stats"]["mean"]),
        "will_median": _top_bottom("Median Will Save", lambda c: c["will_stats"]["median"]),
        "full_ac_mean": _top_bottom("Mean Full AC", lambda c: c["full_ac_stats"]["mean"]),
        "touch_ac_mean": _top_bottom("Mean Touch AC", lambda c: c["touch_ac_stats"]["mean"]),
        "ac_touch_gap_mean": _top_bottom("Mean AC-Touch Gap", lambda c: c["ac_touch_gap_stats"]["mean"]),
    }

    spotlight = {}
    for k in ("wrath_righteous", "war_for_the_crown", "tyrants_grasp", "iron_gods"):
        if k in ap_corpora:
            c = ap_corpora[k]
            spotlight[k] = {
                "name": c["name"],
                "statblock_count": c["statblock_count"],
                "combat_defense_summary": c["combat_defense_summary"],
                "firearm_touch_attack_profile": c["firearm_touch_attack_profile"],
                "sr_prevalence": c["trigger_prevalences"]["sr"],
                "energy_drain_prevalence": c["trigger_prevalences"]["energy_drain_death"],
            }

    return {"metrics": metrics, "spotlight_contrasts": spotlight}


def _enrich_corpus_evals(
    corpus: Dict[str, Any],
    wills: Sequence[int],
    baseline_corpus: Optional[Dict[str, Any]],
    spell_baselines: List[Dict[str, Any]],
) -> None:
    """Attach deltas (when not baseline), conditional spell EVs, and Shadow Magic stats."""
    if baseline_corpus is not None:
        corpus["top_trigger_deltas_vs_baseline"] = compute_trigger_deltas(
            corpus["trigger_prevalences"],
            baseline_corpus["trigger_prevalences"],
        )
    corpus["conditional_spells"] = evaluate_spell_modes_for_prior(
        spell_baselines, corpus["trigger_prevalences"]
    )
    corpus["shadow_magic_evaluation"] = evaluate_shadow_suite_for_corpus(wills)


def run_all() -> Dict[str, Any]:
    """Run All-22 Official Paizo APs (+ Emerald Spire Megadungeon) Campaign Priors Engine."""
    print("[1/5] Inspecting statblock library inventory & computing multibody conditional lifts...")
    inventory = discover_ap_inventory()
    mb_bestiary = scan_bestiary_trigger_prevalence()
    seeds = list(range(1001, 1025))
    spell_baselines = eval_conditional_situational_spells(mb_bestiary, seeds)

    print("[2/5] Scanning Bestiaries 1-6 baseline + all official Paizo Adventure Paths...")
    base_corpus = scan_corpus_full(*BASELINE_SPEC)
    base_wills = base_corpus.pop("_will_mods")
    _enrich_corpus_evals(base_corpus, base_wills, None, spell_baselines)
    base_spells = base_corpus["conditional_spells"]

    ap_corpora: Dict[str, Dict[str, Any]] = {}
    all_flips: List[Dict[str, Any]] = []
    flips_by_ap: Dict[str, List[Dict[str, Any]]] = {}

    for key, name, subdirs in inventory["ap_specs"]:
        c = scan_corpus_full(key, name, subdirs)
        wills = c.pop("_will_mods")
        _enrich_corpus_evals(c, wills, base_corpus, spell_baselines)
        ap_flips = detect_acquisition_mode_flips(key, name, c["conditional_spells"], base_spells)
        flips_by_ap[key] = ap_flips
        all_flips.extend(ap_flips)
        ap_corpora[key] = c

    emerald_corpus: Optional[Dict[str, Any]] = None
    emerald_flips: List[Dict[str, Any]] = []
    if inventory["readme_listed_extra_megadungeon"]:
        ek, en, efolder = README_EXTRA_AP_FOLDER
        emerald_corpus = scan_corpus_full(ek, en, (efolder,))
        ewills = emerald_corpus.pop("_will_mods")
        _enrich_corpus_evals(emerald_corpus, ewills, base_corpus, spell_baselines)
        emerald_flips = detect_acquisition_mode_flips(
            ek, en, emerald_corpus["conditional_spells"], base_spells
        )

    print("[3/5] Computing cross-AP defense/firearm extremes & rankings...")
    extremes = build_extremes_and_rankings(ap_corpora)

    print("[4/5] Cross-checking against data/artemis_api/bestiary.json (3,658 creatures)...")
    artemis_check = evaluate_artemis_bestiary(base_corpus)

    print("[5/5] Running Shadow Magic Monte Carlo validation at Bestiaries 1-6 median Will...")
    base_med_will = int(round(base_corpus["will_stats"]["median"] or 6))
    mc_validation = {
        "target_will_mod_baseline_median": base_med_will,
        "shadow_conjuration_focus2": simulate_shadow_trials(
            "shadow_conjuration",
            target_will_mod=base_med_will,
            base_value=1.0,
            caster_stat_mod=6,
            spell_focus_bonus=2,
            solid_shadows=False,
            n_trials=50_000,
            seed=777,
        ),
        "greater_shadow_conjuration_solid_focus2": simulate_shadow_trials(
            "greater_shadow_conjuration",
            target_will_mod=base_med_will,
            base_value=1.0,
            caster_stat_mod=6,
            spell_focus_bonus=2,
            solid_shadows=True,
            n_trials=50_000,
            seed=778,
        ),
        "shades_focus2": simulate_shadow_trials(
            "shades",
            target_will_mod=base_med_will,
            base_value=1.0,
            caster_stat_mod=6,
            spell_focus_bonus=2,
            solid_shadows=False,
            n_trials=50_000,
            seed=779,
        ),
    }

    total_ap_statblocks = sum(c["statblock_count"] for c in ap_corpora.values())
    inventory_report = {k: v for k, v in inventory.items() if k != "ap_specs"}

    report: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "statblock_unit": "unique_printed_statblocks_per_ap_not_encounter_weighted",
        "original_book_verified": False,
        "honesty_note": (
            "Each AP statblock file in pf1-statblock-library represents a unique printed statblock "
            "(monsters, villains, recurring NPCs, hazards), not an encounter-frequency-weighted table. "
            "On disk, module.json defines 22 official `AP - *` packs (all 22 PF1e-ruleset Paizo APs "
            "from Rise of the Runelords through Tyrant's Grasp; the two 3.5e APs Second Darkness and "
            "Legacy of Fire are absent). README.md lists 23 names under `## APs` by also including "
            "`sb-emerald-spire` (Emerald Spire Megadungeon, 48 statblocks), which is scanned separately "
            "below so both 22-AP and 23-README-entry totals are reported transparently."
        ),
        "ap_folder_inventory": inventory_report,
        "summary_totals": {
            "official_ap_folders_scanned": len(ap_corpora),
            "official_ap_total_statblocks": total_ap_statblocks,
            "emerald_spire_statblocks": emerald_corpus["statblock_count"] if emerald_corpus else 0,
            "official_plus_emerald_spire_statblocks": total_ap_statblocks
            + (emerald_corpus["statblock_count"] if emerald_corpus else 0),
            "bestiaries_1_6_statblocks": base_corpus["statblock_count"],
            "total_official_ap_flip_events": len(all_flips),
            "emerald_spire_flip_events": len(emerald_flips),
        },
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
                "solid_shadows": "+0.20 reality (capped at 1.0), +1 spell slot level",
                "caster_profiles": {
                    "shadow_specialist_focus2": "caster_stat_mod=+6, spell_focus_bonus=+2 (DC = 18 + spell_level)",
                    "standard_caster_no_focus": "caster_stat_mod=+5, spell_focus_bonus=0 (DC = 15 + spell_level)",
                },
            },
        },
        "baseline_bestiaries_1_6": base_corpus,
        "artemis_bestiary_crosscheck": artemis_check,
        "adventure_paths": ap_corpora,
        "readme_listed_megadungeon_emerald_spire": emerald_corpus,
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
            "emerald_spire_flips": emerald_flips,
        },
        "extremes_and_rankings": extremes,
        "shadow_magic_monte_carlo_validation": mc_validation,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    _print_summary(report)
    return report


def _print_summary(report: Dict[str, Any]) -> None:
    """Print complete summary tables across all scanned APs, baseline, and extremes."""
    inv = report["ap_folder_inventory"]
    totals = report["summary_totals"]
    base = report["baseline_bestiaries_1_6"]

    print(
        f"\nInventory: {inv['total_sb_folders_on_disk']} sb-* folders on disk | "
        f"{inv['official_ap_folders_found_on_disk']} official `AP - *` folders "
        f"(+ `{inv['readme_listed_extra_megadungeon']}` in README AP list = 23) | "
        f"Total AP statblocks={totals['official_ap_total_statblocks']} "
        f"(+{totals['emerald_spire_statblocks']} Emerald Spire) | "
        f"Total flip events={totals['total_official_ap_flip_events']} "
        f"(+{totals['emerald_spire_flip_events']} Emerald Spire)"
    )

    print("\n=== COMPLETE AP DEFENSE, TOUCH-GAP, SR & SHADOW MAGIC TABLE ===")
    hdr = (
        f"  {'Corpus':28s} | {'n':4s} | {'CR(m/M)':10s} | {'AC/Tch/Gap':14s} | "
        f"{'F/R/W mean':14s} | {'SR%':6s} | {'Drain%':6s} | {'Flips':5s} | {'SC20 E[M]/BE':12s}"
    )
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))

    def _row(c: Dict[str, Any], flip_count: int) -> None:
        d = c["combat_defense_summary"]
        p = c["trigger_prevalences"]
        sc = c["shadow_magic_evaluation"]["shadow_specialist_focus2"]["shadow_conjuration"]
        cr_s = f"{d['cr_mean']:.1f}/{d['cr_median']:.1f}"
        ac_s = f"{d['full_ac_mean']:.1f}/{d['touch_ac_mean']:.1f}/{d['ac_touch_gap_mean']:.1f}"
        sv_s = f"{d['fort_mean']:.1f}/{d['ref_mean']:.1f}/{d['will_mean']:.1f}"
        sc_s = f"{sc['mean_effective_reality_multiplier']:.3f}/{sc['break_even_toolbox_versatility_factor']:.2f}x"
        print(
            f"  {c['name'][:28]:28s} | {c['statblock_count']:4d} | {cr_s:10s} | {ac_s:14s} | "
            f"{sv_s:14s} | {p['sr']*100:5.1f}% | {p['energy_drain_death']*100:5.1f}% | "
            f"{flip_count:5d} | {sc_s:12s}"
        )

    _row(base, 0)
    flips_by_ap = report["campaign_acquisition_mode_flips"]["by_ap"]
    for key, ap in report["adventure_paths"].items():
        _row(ap, len(flips_by_ap[key]))
    if report["readme_listed_megadungeon_emerald_spire"]:
        _row(
            report["readme_listed_megadungeon_emerald_spire"],
            len(report["campaign_acquisition_mode_flips"]["emerald_spire_flips"]),
        )

    art = report["artemis_bestiary_crosscheck"]
    if art.get("available"):
        s = art["summary"]
        dl = art["delta_artemis_minus_bestiaries_1_6"]
        print(
            f"\n=== ARTEMIS BESTIARY CROSS-CHECK (n={art['creature_count']}) ===\n"
            f"  CR={s['cr_mean']:.2f} | AC={s['full_ac_mean']:.2f} | Touch={s['touch_ac_mean']:.2f} | "
            f"Gap={s['ac_touch_gap_mean']:.2f} | Fort={s['fort_mean']:.2f} | Ref={s['ref_mean']:.2f} | "
            f"Will={s['will_mean']:.2f} | SR%={s['sr_prevalence']*100:.1f}%\n"
            f"  Delta vs Bestiaries 1-6 (n={base['statblock_count']}): "
            f"AC={dl['full_ac_mean']:+.2f}, Touch={dl['touch_ac_mean']:+.2f}, "
            f"Gap={dl['ac_touch_gap_mean']:+.2f}, Will={dl['will_mean']:+.2f}, "
            f"SR={dl['sr_prevalence']*100:+.2f}pp"
        )

    ext = report["extremes_and_rankings"]["metrics"]
    print("\n=== EXTREME APs ACROSS ALL 22 OFFICIAL PAIZO APs ===")
    for label, mkey, fmt in [
        ("Highest SR %", "sr_prevalence", lambda v: f"{v*100:.1f}%"),
        ("Highest Energy Drain/Death %", "energy_drain_death_prevalence", lambda v: f"{v*100:.1f}%"),
        ("Highest Mean Will", "will_mean", lambda v: f"{v:+.2f}"),
        ("Lowest Mean Will", "will_mean", lambda v: f"{v:+.2f}"),
        ("Highest AC-Touch Gap", "ac_touch_gap_mean", lambda v: f"{v:.2f}"),
        ("Lowest AC-Touch Gap", "ac_touch_gap_mean", lambda v: f"{v:.2f}"),
    ]:
        side = "lowest" if label.startswith("Lowest") else "highest"
        entry = ext[mkey][side]
        if entry:
            print(f"  {label:28s}: {entry['name']:28s} ({fmt(entry['value'])})")

    print(f"\nWrote report -> {OUT_PATH}")


if __name__ == "__main__":
    run_all()
