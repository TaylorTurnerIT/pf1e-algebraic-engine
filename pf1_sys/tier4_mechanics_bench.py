#!/usr/bin/env python3
"""Tier 4 Runtime Mechanics Quantitative Benchmark (`pf1_sys/tier4_mechanics_bench.py`).

Scans all 1,750 official Bestiaries 1-6 statblocks (pure Python stdlib after HTML
tag stripping; no PyYAML) to measure the empirical Full AC vs Touch AC and SR
landscape across CR bands, then benchmarks:
  1. Kineticist Burn vs Gather Power DPR & Effective-HP tradeoffs (L5, L10, L15, L20)
  2. Psychic vs Arcane spellcasting reliability matrix (Normal + 5 disruption states)
  3. Firearms Early vs Advanced Touch-AC DPR lift & broken-misfire risk across CR bands
     + Class Resource Pools & Rage Cycling validator
  4. Mythic Tier 1-10 reactive Surge lift, Amazing Initiative martial DPR multiplier,
     and Hard to Kill survivability multiplier.

Outputs: `out/pf1_tier4_mechanics_report.json` (`original_book_verified: false`).
"""
from __future__ import annotations

import html
import json
import math
import pathlib
import re
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.mythic_and_pools import (
    FirearmSpec,
    MythicProfile,
    can_rage_cycle,
    compute_resource_pool,
    expected_surge_roll,
    mythic_power_max,
    resolve_firearm_attack,
    resolve_mythic_turn,
    surge_die_sides,
    surge_hit_lift,
)
from engine.occult_kineticist import (
    KineticistState,
    compare_psychic_vs_arcane_matrix,
    daily_burn_cap,
    max_burn_per_round,
    resolve_kinetic_blast,
    safe_operating_burn_curve,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATBLOCK_SRC = ROOT / "data" / "pf1_repos" / "pf1-statblock-library" / "src"
OUT_PATH = ROOT / "out" / "pf1_tier4_mechanics_report.json"

BESTIARY_DIRS: Tuple[str, ...] = ("sb-bestiaries1-3", "sb-bestiaries4-6")

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
CR_RE = re.compile(r"\bCR\s+(\d+/\d+|\d+)\b", re.I)
AC_RE = re.compile(
    r"\bAC\s+(-?\d+)\s*,\s*touch\s+(-?\d+)\s*,\s*f\s*lat-?footed\s+(-?\d+)",
    re.I,
)
SR_RE = re.compile(r"\bSR\s+(\d+)\b", re.I)

CR_BAND_SPECS: Tuple[Tuple[str, float, float, int], ...] = (
    ("CR <1", 0.0, 0.999, 1),
    ("CR 1-4", 1.0, 4.0, 3),
    ("CR 5-8", 5.0, 8.0, 7),
    ("CR 9-12", 9.0, 12.0, 11),
    ("CR 13-16", 13.0, 16.0, 15),
    ("CR 17+", 17.0, 999.0, 19),
)


def strip_html(raw: str) -> str:
    """Strip HTML tags and normalize whitespace cleanly with stdlib."""
    return html.unescape(WS_RE.sub(" ", TAG_RE.sub(" ", raw)))


def parse_cr(plain: str) -> Optional[float]:
    """Parse PF1e CR token (integer or fraction like 1/2, 1/3, 1/4, 1/8)."""
    m = CR_RE.search(plain)
    if not m:
        return None
    tok = m.group(1)
    if "/" in tok:
        num, den = tok.split("/", 1)
        d = float(den)
        return float(num) / d if d != 0.0 else None
    return float(tok)


def percentile(sorted_vals: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile on sorted values."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _cr_band_label(cr: float) -> str:
    for label, lo, hi, _ in CR_BAND_SPECS:
        if lo <= cr <= hi:
            return label
    return "CR 17+"


def scan_bestiaries_ac_and_sr() -> Tuple[Dict[str, Any], Dict[str, List[Dict[str, Any]]]]:
    """Scan all Bestiaries 1-6 statblocks for CR, Full AC, Touch AC, Flat-Footed AC, and SR."""
    files: List[pathlib.Path] = []
    for sub in BESTIARY_DIRS:
        d = STATBLOCK_SRC / sub
        if d.exists():
            files.extend(sorted(d.rglob("*.yml")))

    records_by_band: Dict[str, List[Dict[str, Any]]] = {
        label: [] for label, _, _, _ in CR_BAND_SPECS
    }
    all_records: List[Dict[str, Any]] = []
    unparsed: List[str] = []

    for fp in files:
        plain = strip_html(fp.read_text(encoding="utf-8", errors="ignore"))
        cr = parse_cr(plain)
        m_ac = AC_RE.search(plain)
        if cr is None or not m_ac:
            unparsed.append(fp.name)
            continue
        full_ac = int(m_ac.group(1))
        touch_ac = int(m_ac.group(2))
        ff_ac = int(m_ac.group(3))
        m_sr = SR_RE.search(plain)
        sr = int(m_sr.group(1)) if m_sr else 0

        rec = {
            "file": fp.name,
            "cr": cr,
            "full_ac": full_ac,
            "touch_ac": touch_ac,
            "flat_footed_ac": ff_ac,
            "ac_touch_gap": full_ac - touch_ac,
            "sr": sr,
        }
        all_records.append(rec)
        records_by_band[_cr_band_label(cr)].append(rec)

    band_summaries: List[Dict[str, Any]] = []
    for label, _, _, rep_lvl in CR_BAND_SPECS:
        recs = records_by_band[label]
        full_acs = sorted(r["full_ac"] for r in recs)
        touch_acs = sorted(r["touch_ac"] for r in recs)
        gaps = sorted(r["ac_touch_gap"] for r in recs)
        srs = [r["sr"] for r in recs if r["sr"] > 0]

        # Representative martial/gunslinger & kineticist attack bonus at rep_lvl:
        # Full-BAB martial/gunslinger: BAB = rep_lvl, Dex mod = 4 + rep_lvl // 4, Enhancement+WF = 1 + rep_lvl // 4
        gun_atk = rep_lvl + (4 + rep_lvl // 4) + (1 + rep_lvl // 4)
        # 3/4-BAB Kineticist: BAB = (3*rep_lvl)//4, Dex mod = 4 + rep_lvl // 5, Overflow/misc = 1 + rep_lvl // 4
        kin_atk = (3 * rep_lvl) // 4 + (4 + rep_lvl // 5) + (1 + rep_lvl // 4)

        full_hits_gun: List[float] = []
        touch_hits_gun: List[float] = []
        phys_hits_kin: List[float] = []
        energy_eff_hits_kin: List[float] = []

        for r in recs:
            # Exact d20 hit probability (nat 1 misses, nat 20 hits)
            g_full = min(0.95, max(0.05, (21.0 - (r["full_ac"] - gun_atk)) / 20.0))
            g_touch = min(0.95, max(0.05, (21.0 - (r["touch_ac"] - gun_atk)) / 20.0))
            full_hits_gun.append(g_full)
            touch_hits_gun.append(g_touch)

            k_full = min(0.95, max(0.05, (21.0 - (r["full_ac"] - kin_atk)) / 20.0))
            k_touch = min(0.95, max(0.05, (21.0 - (r["touch_ac"] - kin_atk)) / 20.0))
            if r["sr"] > 0:
                sr_pass = min(1.0, max(0.0, (21.0 + rep_lvl - r["sr"]) / 20.0))
            else:
                sr_pass = 1.0
            phys_hits_kin.append(k_full)
            energy_eff_hits_kin.append(k_touch * sr_pass)

        mean_gun_full = statistics.mean(full_hits_gun) if full_hits_gun else 0.0
        mean_gun_touch = statistics.mean(touch_hits_gun) if touch_hits_gun else 0.0
        mean_kin_phys = statistics.mean(phys_hits_kin) if phys_hits_kin else 0.0
        mean_kin_energy = statistics.mean(energy_eff_hits_kin) if energy_eff_hits_kin else 0.0

        band_summaries.append(
            {
                "cr_band": label,
                "statblock_count": len(recs),
                "representative_pc_level": rep_lvl,
                "full_ac": {
                    "mean": round(statistics.mean(full_acs), 2) if full_acs else 0.0,
                    "median": round(statistics.median(full_acs), 2) if full_acs else 0.0,
                    "p25": round(percentile(full_acs, 0.25), 2),
                    "p75": round(percentile(full_acs, 0.75), 2),
                },
                "touch_ac": {
                    "mean": round(statistics.mean(touch_acs), 2) if touch_acs else 0.0,
                    "median": round(statistics.median(touch_acs), 2) if touch_acs else 0.0,
                    "p25": round(percentile(touch_acs, 0.25), 2),
                    "p75": round(percentile(touch_acs, 0.75), 2),
                },
                "ac_touch_gap": {
                    "mean": round(statistics.mean(gaps), 2) if gaps else 0.0,
                    "median": round(statistics.median(gaps), 2) if gaps else 0.0,
                    "p25": round(percentile(gaps, 0.25), 2),
                    "p75": round(percentile(gaps, 0.75), 2),
                    "p90": round(percentile(gaps, 0.90), 2),
                    "max": max(gaps) if gaps else 0,
                },
                "sr_prevalence": round(len(srs) / max(1, len(recs)), 4),
                "sr_count": len(srs),
                "sr_mean_when_present": round(statistics.mean(srs), 2) if srs else 0.0,
                "empirical_touch_advantage": {
                    "firearm_attack_bonus": gun_atk,
                    "firearm_mean_full_ac_hit_prob": round(mean_gun_full, 4),
                    "firearm_mean_touch_ac_hit_prob": round(mean_gun_touch, 4),
                    "firearm_hit_prob_lift_pp": round((mean_gun_touch - mean_gun_full) * 100.0, 2),
                    "kineticist_attack_bonus": kin_atk,
                    "kineticist_phys_full_ac_hit_prob": round(mean_kin_phys, 4),
                    "kineticist_energy_touch_x_sr_prob": round(mean_kin_energy, 4),
                    "kineticist_energy_net_hit_lift_pp": round((mean_kin_energy - mean_kin_phys) * 100.0, 2),
                },
            }
        )

    all_gaps = [r["ac_touch_gap"] for r in all_records]
    all_srs = [r["sr"] for r in all_records if r["sr"] > 0]
    corpus_summary = {
        "directories": list(BESTIARY_DIRS),
        "total_files_scanned": len(files),
        "total_parsed": len(all_records),
        "unparsed_count": len(unparsed),
        "overall_mean_full_ac": round(statistics.mean(r["full_ac"] for r in all_records), 2),
        "overall_mean_touch_ac": round(statistics.mean(r["touch_ac"] for r in all_records), 2),
        "overall_mean_ac_touch_gap": round(statistics.mean(all_gaps), 2),
        "overall_sr_count": len(all_srs),
        "overall_sr_prevalence": round(len(all_srs) / max(1, len(all_records)), 4),
        "cr_bands": band_summaries,
    }
    return corpus_summary, records_by_band


def benchmark_kineticist(bestiary_summary: Dict[str, Any]) -> Dict[str, Any]:
    """Benchmark Kineticist Burn vs Gather Power DPR & Effective-HP across L5, L10, L15, L20."""
    band_by_name = {b["cr_band"]: b for b in bestiary_summary["cr_bands"]}
    level_to_band = {
        5: ("CR 5-8", 4, 4, 2),     # con_mod, dex_mod, misc_atk
        10: ("CR 9-12", 5, 5, 3),
        15: ("CR 13-16", 6, 6, 4),
        20: ("CR 17+", 7, 7, 5),
    }

    level_comparisons: List[Dict[str, Any]] = []
    safe_curves: Dict[str, List[Dict[str, Any]]] = {}

    for lvl, (band_name, con_mod, dex_mod, misc_atk) in level_to_band.items():
        b = band_by_name[band_name]
        t_full = round(b["full_ac"]["mean"])
        t_touch = round(b["touch_ac"]["mean"])
        t_sr = round(b["sr_mean_when_present"]) if b["sr_prevalence"] >= 0.25 else 0
        safe_burn = min(daily_burn_cap(con_mod), max(1, lvl // 3))

        configs = [
            ("simple_physical_0burn", "physical", False, 0, "none", 0, 0),
            ("simple_physical_overflow", "physical", False, safe_burn, "move", 1, 0),
            ("simple_energy_overflow", "energy", False, safe_burn, "move", 1, 0),
            ("composite_physical_move_gp", "physical", True, safe_burn, "move", 0, 0),
            ("composite_physical_full_gp", "physical", True, safe_burn, "full_round", 0, 0),
            ("composite_energy_full_gp", "energy", True, safe_burn, "full_round", 0, 0),
            ("composite_physical_empowered_full_plus_move", "physical", True, safe_burn, "full_plus_move", 0, 1),
        ]

        rows: List[Dict[str, Any]] = []
        for cfg_name, bkind, is_comp, cur_burn, gp_mode, inf_burn, meta_burn in configs:
            res = resolve_kinetic_blast(
                KineticistState(
                    level=lvl,
                    con_mod=con_mod,
                    dex_mod=dex_mod,
                    current_burn=cur_burn,
                    attack_misc_bonus=misc_atk,
                    is_composite=is_comp,
                    blast_kind=bkind,
                    raw_infusion_burn=inf_burn,
                    raw_metakinesis_burn=meta_burn,
                    gather_mode=gp_mode,
                    damage_multiplier=1.5 if meta_burn == 1 else 1.0,
                ),
                target_full_ac=t_full,
                target_touch_ac=t_touch,
                target_sr=t_sr,
            )
            rows.append(
                {
                    "config": cfg_name,
                    "blast_kind": bkind,
                    "is_composite": is_comp,
                    "gather_mode": gp_mode,
                    "can_use_blast": res.can_use_blast,
                    "blocked_reason": res.blocked_reason,
                    "net_burn": res.net_burn,
                    "total_burn_after": res.total_burn_after,
                    "infusion_spec_reduction": res.infusion_specialization_reduction,
                    "composite_spec_reduction": res.composite_specialization_reduction,
                    "gather_power_reduction": res.gather_power_reduction,
                    "unhealable_nonlethal_damage": res.unhealable_nonlethal_damage,
                    "remaining_effective_hp": res.remaining_effective_hp,
                    "effective_hp_ratio": res.effective_hp_ratio,
                    "hit_prob": res.hit_prob,
                    "sr_pass_prob": res.sr_pass_prob,
                    "expected_single_blast_damage": res.expected_single_blast_damage,
                    "blasts_per_round": res.blasts_per_round,
                    "expected_dpr": res.expected_dpr,
                }
            )

        level_comparisons.append(
            {
                "level": lvl,
                "cr_band": band_name,
                "target_full_ac": t_full,
                "target_touch_ac": t_touch,
                "target_sr_applied": t_sr,
                "max_burn_per_round": max_burn_per_round(lvl),
                "daily_burn_cap": daily_burn_cap(con_mod),
                "safe_overflow_burn": safe_burn,
                "blast_matrix": rows,
            }
        )
        safe_curves[f"L{lvl}"] = safe_operating_burn_curve(
            level=lvl,
            con_mod=con_mod,
            dex_mod=dex_mod,
            target_full_ac=t_full,
            target_touch_ac=t_touch,
            target_sr=t_sr,
            blast_kind="physical",
            is_composite=False,
            gather_mode="move",
        )

    return {
        "level_comparisons": level_comparisons,
        "safe_operating_burn_curves": safe_curves,
    }


def benchmark_psychic_vs_arcane() -> Dict[str, Any]:
    """Benchmark Psychic vs Arcane reliability matrix across Normal + 5 disruption states."""
    l7_matrix = compare_psychic_vs_arcane_matrix(
        caster_level=7,
        casting_stat_mod=5,
        spell_level=3,
        grappler_cmd=14,
        armor_asf_pct=35.0,
    )
    l12_matrix = compare_psychic_vs_arcane_matrix(
        caster_level=12,
        casting_stat_mod=6,
        spell_level=6,
        grappler_cmd=20,
        armor_asf_pct=35.0,
    )
    return {
        "reference_l7_sl3": {
            "caster_level": 7,
            "casting_stat_mod": 5,
            "spell_level": 3,
            "grappler_cmd": 14,
            "armor_asf_pct": 35.0,
            "matrix": l7_matrix,
        },
        "high_level_l12_sl6": {
            "caster_level": 12,
            "casting_stat_mod": 6,
            "spell_level": 6,
            "grappler_cmd": 20,
            "armor_asf_pct": 35.0,
            "matrix": l12_matrix,
        },
    }


def benchmark_firearms_and_pools(bestiary_summary: Dict[str, Any]) -> Dict[str, Any]:
    """Benchmark Early vs Advanced Firearms across CR 1-17+ using empirical Bestiary AC gaps."""
    early_pistol = FirearmSpec(
        name="Pistol (Early)",
        firearm_type="early",
        range_increment_ft=20,
        base_misfire=1,
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
    )
    early_pistol_broken = FirearmSpec(
        name="Pistol (Early, Broken)",
        firearm_type="early",
        range_increment_ft=20,
        base_misfire=1,
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
        is_broken=True,
    )
    adv_revolver = FirearmSpec(
        name="Revolver (Advanced)",
        firearm_type="advanced",
        range_increment_ft=20,
        base_misfire=1,
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
    )
    adv_revolver_broken = FirearmSpec(
        name="Revolver (Advanced, Broken)",
        firearm_type="advanced",
        range_increment_ft=20,
        base_misfire=1,
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
        is_broken=True,
    )

    cr_band_rows: List[Dict[str, Any]] = []
    for band in bestiary_summary["cr_bands"]:
        if band["cr_band"] == "CR <1":
            continue
        lvl = band["representative_pc_level"]
        full_ac = round(band["full_ac"]["mean"])
        touch_ac = round(band["touch_ac"]["mean"])
        atk_bonus = band["empirical_touch_advantage"]["firearm_attack_bonus"]
        dex_dmg = (4 + lvl // 4) if lvl >= 5 else 0
        enh = 1 + lvl // 5

        ep_spec = FirearmSpec(**{**early_pistol.__dict__, "dex_to_damage": dex_dmg, "enhancement_bonus": enh})
        ep_brk_spec = FirearmSpec(**{**early_pistol_broken.__dict__, "dex_to_damage": dex_dmg, "enhancement_bonus": enh})
        adv_spec = FirearmSpec(**{**adv_revolver.__dict__, "dex_to_damage": dex_dmg, "enhancement_bonus": enh})
        adv_brk_spec = FirearmSpec(**{**adv_revolver_broken.__dict__, "dex_to_damage": dex_dmg, "enhancement_bonus": enh})

        # Reference Full-AC attack (no misfire, e.g. bow with equivalent stats)
        full_ac_hit = min(0.95, max(0.05, (21.0 - (full_ac - (atk_bonus + enh))) / 20.0))
        base_dmg = 4.5 + enh + dex_dmg
        full_ac_dpr = full_ac_hit * base_dmg + (0.05 * full_ac_hit) * 2.0 * base_dmg

        early_20ft = resolve_firearm_attack(ep_spec, atk_bonus, full_ac, touch_ac, distance_ft=20)
        early_40ft = resolve_firearm_attack(ep_spec, atk_bonus, full_ac, touch_ac, distance_ft=40)
        early_brk_20ft = resolve_firearm_attack(ep_brk_spec, atk_bonus, full_ac, touch_ac, distance_ft=20, d20_roll=3)

        adv_40ft = resolve_firearm_attack(adv_spec, atk_bonus, full_ac, touch_ac, distance_ft=40)
        adv_100ft = resolve_firearm_attack(adv_spec, atk_bonus, full_ac, touch_ac, distance_ft=100)
        adv_brk_40ft = resolve_firearm_attack(adv_brk_spec, atk_bonus, full_ac, touch_ac, distance_ft=40, d20_roll=5)

        # Full-attack iterative routine with Rapid Shot (-2) & Deadly Aim (-1 - lvl//4, +2*(1 + lvl//4) dmg)
        da_pen = 1 + (lvl // 4)
        da_dmg = 2 * da_pen
        iter_offsets = [0] + [-(5 * i) for i in range(1, 1 + (lvl - 1) // 5)]
        # Rapid Shot adds one extra shot at highest BAB, all attacks take -2 - da_pen
        shot_offsets = [0] + iter_offsets
        full_ac_routine_dpr = 0.0
        early_20ft_routine_dpr = 0.0
        adv_40ft_routine_dpr = 0.0
        ep_da = FirearmSpec(**{**ep_spec.__dict__, "dex_to_damage": dex_dmg + da_dmg})
        adv_da = FirearmSpec(**{**adv_spec.__dict__, "dex_to_damage": dex_dmg + da_dmg})
        for off in shot_offsets:
            shot_atk = atk_bonus + off - 2 - da_pen
            f_hit = min(0.95, max(0.05, (21.0 - (full_ac - (shot_atk + enh))) / 20.0))
            f_dmg = base_dmg + da_dmg
            full_ac_routine_dpr += f_hit * f_dmg + (0.05 * f_hit) * 2.0 * f_dmg
            early_20ft_routine_dpr += resolve_firearm_attack(ep_da, shot_atk, full_ac, touch_ac, distance_ft=20).expected_dpr
            adv_40ft_routine_dpr += resolve_firearm_attack(adv_da, shot_atk, full_ac, touch_ac, distance_ft=40).expected_dpr

        cr_band_rows.append(
            {
                "cr_band": band["cr_band"],
                "rep_level": lvl,
                "mean_full_ac": full_ac,
                "mean_touch_ac": touch_ac,
                "ac_touch_gap": full_ac - touch_ac,
                "full_ac_baseline_dpr": round(full_ac_dpr, 3),
                "full_attack_routine": {
                    "num_shots": len(shot_offsets),
                    "deadly_aim_penalty": -da_pen,
                    "deadly_aim_damage_bonus": da_dmg,
                    "full_ac_routine_dpr": round(full_ac_routine_dpr, 3),
                    "early_20ft_touch_routine_dpr": round(early_20ft_routine_dpr, 3),
                    "early_20ft_routine_lift_ratio": round(early_20ft_routine_dpr / max(0.01, full_ac_routine_dpr), 3),
                    "advanced_40ft_touch_routine_dpr": round(adv_40ft_routine_dpr, 3),
                    "advanced_40ft_routine_lift_ratio": round(adv_40ft_routine_dpr / max(0.01, full_ac_routine_dpr), 3),
                },
                "early_20ft_touch": {
                    "targets_touch_ac": early_20ft.targets_touch_ac,
                    "hit_prob": early_20ft.hit_prob,
                    "misfire_prob": early_20ft.misfire_prob,
                    "expected_dpr": early_20ft.expected_dpr,
                    "dpr_lift_ratio_vs_full_ac": round(early_20ft.expected_dpr / max(0.01, full_ac_dpr), 3),
                },
                "early_40ft_past_first_increment": {
                    "targets_touch_ac": early_40ft.targets_touch_ac,
                    "hit_prob": early_40ft.hit_prob,
                    "expected_dpr": early_40ft.expected_dpr,
                },
                "early_broken_20ft": {
                    "effective_misfire_max": early_brk_20ft.effective_misfire_max,
                    "misfire_prob": early_brk_20ft.misfire_prob,
                    "explosion_prob": early_brk_20ft.explosion_prob,
                    "expected_dpr": early_brk_20ft.expected_dpr,
                    "roll_3_outcome": early_brk_20ft.roll_outcome,
                },
                "advanced_40ft_touch": {
                    "targets_touch_ac": adv_40ft.targets_touch_ac,
                    "hit_prob": adv_40ft.hit_prob,
                    "expected_dpr": adv_40ft.expected_dpr,
                    "dpr_lift_ratio_vs_full_ac": round(adv_40ft.expected_dpr / max(0.01, full_ac_dpr), 3),
                },
                "advanced_100ft_5x_increment_touch": {
                    "targets_touch_ac": adv_100ft.targets_touch_ac,
                    "range_penalty": adv_100ft.range_penalty,
                    "hit_prob": adv_100ft.hit_prob,
                    "expected_dpr": adv_100ft.expected_dpr,
                },
                "advanced_broken_40ft": {
                    "effective_misfire_max": adv_brk_40ft.effective_misfire_max,
                    "explosion_prob": adv_brk_40ft.explosion_prob,
                    "expected_dpr": adv_brk_40ft.expected_dpr,
                    "roll_5_outcome": adv_brk_40ft.roll_outcome,
                },
            }
        )

    resource_pools = [
        compute_resource_pool("gunslinger", level=10, ability_mod=4).__dict__,
        compute_resource_pool("swashbuckler", level=10, ability_mod=5).__dict__,
        compute_resource_pool("monk", level=10, ability_mod=4).__dict__,
        compute_resource_pool("magus", level=10, ability_mod=5).__dict__,
    ]

    rage_cycling_cases = [
        can_rage_cycle(rounds_raged=4, has_fatigue_immunity=False),
        can_rage_cycle(rounds_raged=4, has_fatigue_immunity=True, immunity_source="oracle_lame_curse_5"),
        can_rage_cycle(rounds_raged=8, has_fatigue_immunity=True, immunity_source="tireless_rage"),
    ]

    return {
        "cr_band_firearm_performance": cr_band_rows,
        "class_resource_pools": resource_pools,
        "rage_cycling_validation": rage_cycling_cases,
    }


def benchmark_mythic_tiers() -> Dict[str, Any]:
    """Benchmark Mythic Tiers 1-10 Surge lift, Amazing Initiative DPR, and Hard to Kill."""
    tier_rows: List[Dict[str, Any]] = []
    for tier in range(1, 11):
        prof = MythicProfile(tier=tier, con_score=18)
        turn_attack = resolve_mythic_turn(
            prof,
            use_amazing_initiative=(tier >= 2),
            extra_action_type="attack",
            needed_d20_for_surge=13,
        )
        turn_spell_check = resolve_mythic_turn(
            prof,
            use_amazing_initiative=(tier >= 2),
            extra_action_type="spell",
        )

        # Reactive Surge across 4 target difficulties (needed d20 = 11, 13, 15, 17)
        surge_by_need = {
            f"need_{n}": surge_hit_lift(n, tier) for n in (11, 13, 15, 17)
        }

        # Amazing Initiative martial DPR multiplier:
        # Compare a 3-attack full-attack (e.g. BAB +11/+6/+1, hitting on 9+/14+/19+)
        # plus 1 extra Amazing Initiative standard-action attack at full BAB (or Vital Strike).
        base_hit_probs = [0.60, 0.35, 0.10]  # total 1.05 expected hits/round
        base_expected_hits = sum(base_hit_probs)
        extra_std_hit = 0.60 if tier >= 2 else 0.0
        vital_strike_equiv_hits = (0.60 * 1.65) if tier >= 2 else 0.0  # ~2dX weapon dice + static
        ai_dpr_mult_single = round((base_expected_hits + extra_std_hit) / base_expected_hits, 4)
        ai_dpr_mult_vital = round((base_expected_hits + vital_strike_equiv_hits) / base_expected_hits, 4)

        tier_rows.append(
            {
                "tier": tier,
                "mythic_power_max": mythic_power_max(tier),
                "surge_die_sides": surge_die_sides(tier),
                "expected_surge_roll": expected_surge_roll(tier),
                "hard_to_kill_death_hp_at_con18": turn_attack.death_hp_threshold,
                "non_mythic_death_hp_at_con18": turn_attack.non_mythic_death_hp_threshold,
                "negative_hp_survivability_multiplier": turn_attack.negative_hp_survivability_multiplier,
                "amazing_initiative_available": turn_attack.amazing_initiative_available,
                "amazing_initiative_spell_blocked": (not turn_spell_check.extra_action_legal) if tier >= 2 else None,
                "amazing_initiative_martial_dpr_multiplier": ai_dpr_mult_single,
                "amazing_initiative_vital_strike_dpr_multiplier": ai_dpr_mult_vital,
                "surge_hit_lifts": surge_by_need,
            }
        )

    return {
        "tiers_1_to_10": tier_rows,
        "summary_highlights": {
            "t1_surge_lift_need13_pp": round(tier_rows[0]["surge_hit_lifts"]["need_13"]["hit_rate_lift"] * 100.0, 2),
            "t5_surge_lift_need13_pp": round(tier_rows[4]["surge_hit_lifts"]["need_13"]["hit_rate_lift"] * 100.0, 2),
            "t10_surge_lift_need13_pp": round(tier_rows[9]["surge_hit_lifts"]["need_13"]["hit_rate_lift"] * 100.0, 2),
            "t10_surge_lift_need17_pp": round(tier_rows[9]["surge_hit_lifts"]["need_17"]["hit_rate_lift"] * 100.0, 2),
            "amazing_initiative_martial_dpr_multiplier": tier_rows[1]["amazing_initiative_martial_dpr_multiplier"],
            "amazing_initiative_vital_strike_dpr_multiplier": tier_rows[1]["amazing_initiative_vital_strike_dpr_multiplier"],
            "hard_to_kill_negative_hp_multiplier": 2.0,
        },
    }


def main() -> None:
    bestiary_summary, _ = scan_bestiaries_ac_and_sr()
    kineticist_bench = benchmark_kineticist(bestiary_summary)
    psychic_bench = benchmark_psychic_vs_arcane()
    firearms_bench = benchmark_firearms_and_pools(bestiary_summary)
    mythic_bench = benchmark_mythic_tiers()

    report: Dict[str, Any] = {
        "schema_version": "pf1_tier4_mechanics_report_v1",
        "original_book_verified": False,
        "bestiary_empirical_ac_gap": bestiary_summary,
        "kineticist_burn_and_blast_benchmark": kineticist_bench,
        "psychic_vs_arcane_reliability_matrix": psychic_bench,
        "firearms_and_resource_pools_benchmark": firearms_bench,
        "mythic_tiers_1_to_10_benchmark": mythic_bench,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        f"Wrote {OUT_PATH} | parsed={bestiary_summary['total_parsed']}/{bestiary_summary['total_files_scanned']} "
        f"| mean_ac={bestiary_summary['overall_mean_full_ac']} "
        f"| mean_touch={bestiary_summary['overall_mean_touch_ac']} "
        f"| mean_gap=+{bestiary_summary['overall_mean_ac_touch_gap']}"
    )


if __name__ == "__main__":
    main()
