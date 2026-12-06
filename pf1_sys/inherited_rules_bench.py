#!/usr/bin/env python3
"""Quantitative Combat-Impact Benchmark for PF1e Inherited-Rules Exceptions (`pf1_sys/inherited_rules_bench.py`).

Quantifies exact combat distortion (naive buggy engine vs. strict PF1e inherited-rule enforcement)
across all 6 inherited-rule chains using real empirical CR-band targets from
`out/pf1_artemis_3658_bestiary_priors.json` (`n=3,658`) and its normalized creature shard
`dataset/pf1_ir_v1/shards/artemis_bestiary_structured.jsonl` (plus empirical CR 9-12 melee offense
from `data/artemis_api/bestiary.json`):

  1. Volley Precision (`Scorching Ray` L11 Arcane Trickster, 3 rays, 5d6 Sneak Attack)
  2. Polymorph Melded Gear (`Beast Shape III` / `Form of the Dragon I` Armored Cleric/Druid)
  3. Maneuver Weapon Bonus (`+7` weapon bonus: Trip/Disarm/Sunder vs Bull Rush/Grapple/Dirty Trick)
  4. Scroll vs. Wand vs. Staff (`Slow` / `Hold Person` / `Fireball` SL3, CL 12 Int 24 vs Min CL 5)
  5. Firearms vs. Rays (`Deadly Aim` legal on Early Pistol Touch AC vs illegal on Ray Touch AC)
  6. Alchemist Extracts & Monk Unarmed (`Infusion` action-economy sharing + `Magic Fang` Monk vs non-Monk)

Outputs `out/pf1_inherited_rules_impact_report.json` (`original_book_verified: false`).
"""
from __future__ import annotations

import json
import pathlib
import re
import statistics
from typing import Any, Dict, List, Optional, Tuple

from engine.maneuvers import compute_effective_maneuver_cmb
from engine.mythic_and_pools import FirearmSpec, resolve_firearm_attack
from engine.sim import (
    resolve_live_magic_item_use,
    resolve_live_polymorph_ac,
    resolve_live_volley_ray_attack,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
PRIORS_PATH = ROOT / "out" / "pf1_artemis_3658_bestiary_priors.json"
STRUCTURED_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "artemis_bestiary_structured.jsonl"
RAW_BESTIARY_PATH = ROOT / "data" / "artemis_api" / "bestiary.json"
OUT_PATH = ROOT / "out" / "pf1_inherited_rules_impact_report.json"


def _d20_hit_prob(atk_bonus: int, target_ac: int) -> float:
    """Exact PF1e d20 hit probability (natural 1 always misses, natural 20 always hits)."""
    return max(0.05, min(0.95, (21.0 - (target_ac - atk_bonus)) / 20.0))


def _d20_save_fail_prob(dc: int, save_bonus: int) -> float:
    """Exact PF1e d20 saving throw failure probability (natural 1 fails, natural 20 saves)."""
    return max(0.05, min(0.95, (dc - save_bonus - 1) / 20.0))


def _load_empirical_cohorts() -> Dict[str, Any]:
    """Load Artemis 3,658 Bestiary priors, per-creature CR 9-12 & CR 13-16 rows, and CR 9-12 melee offense."""
    priors = json.loads(PRIORS_PATH.read_text(encoding="utf-8"))
    cr9_12_rows: List[Dict[str, Any]] = []
    cr13_16_rows: List[Dict[str, Any]] = []
    with STRUCTURED_PATH.open(encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            cr = row.get("cr")
            if not isinstance(cr, (int, float)):
                continue
            if 9.0 <= cr <= 12.0:
                cr9_12_rows.append(row)
            elif 13.0 <= cr <= 16.0:
                cr13_16_rows.append(row)

    # Extract empirical CR 9-12 primary melee attack bonus & routine damage from raw bestiary
    raw_data = json.loads(RAW_BESTIARY_PATH.read_text(encoding="utf-8"))
    cr9_12_offense: List[Tuple[int, float]] = []
    for rec in raw_data:
        try:
            cr_val = float(rec.get("cr", ""))
        except (TypeError, ValueError):
            continue
        if not (9.0 <= cr_val <= 12.0):
            continue
        melee_groups = rec.get("meleeAttacks") or []
        if not melee_groups:
            continue
        grp = melee_groups[0] if isinstance(melee_groups[0], list) else melee_groups
        first_atk: Optional[int] = None
        routine_raw_dmg = 0.0
        for entry in grp:
            m = re.search(r"(\d+)?\s*.*?([+-]\d+)\s*\(([^)]+)\)", str(entry))
            if not m:
                continue
            cnt = int(m.group(1)) if m.group(1) else 1
            atk = int(m.group(2))
            if first_atk is None:
                first_atk = atk
            dm = re.search(r"(\d+)d(\d+)([+-]\d+)?", m.group(3))
            if dm:
                n_dice, die_sides = int(dm.group(1)), int(dm.group(2))
                flat = int(dm.group(3)) if dm.group(3) else 0
                mean_d = max(1.0, n_dice * (die_sides + 1) / 2.0 + flat)
                routine_raw_dmg += cnt * mean_d
        if first_atk is not None and routine_raw_dmg > 0.0:
            cr9_12_offense.append((first_atk, routine_raw_dmg))

    return {
        "priors": priors,
        "cr9_12_rows": cr9_12_rows,
        "cr13_16_rows": cr13_16_rows,
        "cr9_12_offense": cr9_12_offense,
    }


def bench_chain1_volley_precision(cohorts: Dict[str, Any]) -> Dict[str, Any]:
    """Chain 1: Scorching Ray (L11 Arcane Trickster, 3 rays, 5d6 Sneak Attack) vs CR 9-12 Touch AC."""
    priors_9_12 = cohorts["priors"]["cr_bands"]["CR 9-12"]
    mean_touch_ac = float(priors_9_12["ac_touch"]["mean"])
    rep_touch_ac = int(round(mean_touch_ac))  # 13 from empirical 13.14
    rows = cohorts["cr9_12_rows"]

    caster = {"bab": 5, "level": 11}  # Wiz 3 / Rog 3 / AT 5: BAB 5, Dex +4, PBS/WF +1 -> +10 ray atk
    ray_atk = 10
    ray_dmg_mean = 14.0  # 4d6 fire per ray
    sneak_mean = 17.5    # 5d6 sneak attack

    raw_rep = resolve_live_volley_ray_attack(
        caster,
        rep_touch_ac,
        num_rays=3,
        ray_atk_bonus=ray_atk,
        ray_damage_mean=ray_dmg_mean,
        sneak_attack_mean=sneak_mean,
        allow_deadly_aim=False,
        enforce_paizo_single_precision=True,
    )
    naive_rep = resolve_live_volley_ray_attack(
        caster,
        rep_touch_ac,
        num_rays=3,
        ray_atk_bonus=ray_atk,
        ray_damage_mean=ray_dmg_mean,
        sneak_attack_mean=sneak_mean,
        allow_deadly_aim=True,
        enforce_paizo_single_precision=False,
    )
    naive_3x_only_rep = resolve_live_volley_ray_attack(
        caster,
        rep_touch_ac,
        num_rays=3,
        ray_atk_bonus=ray_atk,
        ray_damage_mean=ray_dmg_mean,
        sneak_attack_mean=sneak_mean,
        allow_deadly_aim=False,
        enforce_paizo_single_precision=False,
    )

    # Full empirical average over all n=659 CR 9-12 Artemis monsters
    emp_raw = [
        resolve_live_volley_ray_attack(
            caster,
            r,
            num_rays=3,
            ray_atk_bonus=ray_atk,
            ray_damage_mean=ray_dmg_mean,
            sneak_attack_mean=sneak_mean,
            allow_deadly_aim=False,
            enforce_paizo_single_precision=True,
        )
        for r in rows
    ]
    emp_naive = [
        resolve_live_volley_ray_attack(
            caster,
            r,
            num_rays=3,
            ray_atk_bonus=ray_atk,
            ray_damage_mean=ray_dmg_mean,
            sneak_attack_mean=sneak_mean,
            allow_deadly_aim=True,
            enforce_paizo_single_precision=False,
        )
        for r in rows
    ]

    emp_raw_dpr = statistics.mean(x["expected_dpr"] for x in emp_raw)
    emp_naive_dpr = statistics.mean(x["expected_dpr"] for x in emp_naive)
    emp_raw_prec = statistics.mean(x["precision_dpr"] for x in emp_raw)
    emp_naive_prec = statistics.mean(x["precision_dpr"] for x in emp_naive)

    return {
        "rule": "Volley Precision (1x Sneak Attack per volley, no Deadly Aim on touch attacks)",
        "scenario": "L11 Arcane Trickster casting Scorching Ray (3 rays x 4d6, 5d6 Sneak Attack, +10 ray atk)",
        "target_cohort": {
            "cr_band": "CR 9-12",
            "creature_count": len(rows),
            "empirical_mean_touch_ac": mean_touch_ac,
            "rounded_touch_ac": rep_touch_ac,
        },
        "mean_target_comparison": {
            "raw_enforced": raw_rep,
            "naive_3x_precision_plus_deadly_aim": naive_rep,
            "naive_3x_precision_only": naive_3x_only_rep,
            "dpr_overcount_delta": round(naive_rep["expected_dpr"] - raw_rep["expected_dpr"], 4),
            "dpr_overcount_multiplier": round(naive_rep["expected_dpr"] / raw_rep["expected_dpr"], 4),
            "precision_overcount_multiplier": round(naive_rep["precision_dpr"] / raw_rep["precision_dpr"], 4),
        },
        "empirical_cohort_mean": {
            "raw_expected_dpr": round(emp_raw_dpr, 4),
            "naive_expected_dpr": round(emp_naive_dpr, 4),
            "dpr_overcount_delta": round(emp_naive_dpr - emp_raw_dpr, 4),
            "dpr_overcount_multiplier": round(emp_naive_dpr / emp_raw_dpr, 4),
            "raw_precision_dpr": round(emp_raw_prec, 4),
            "naive_precision_dpr": round(emp_naive_prec, 4),
            "precision_overcount_multiplier": round(emp_naive_prec / emp_raw_prec, 4),
        },
    }


def bench_chain2_polymorph_melded_gear(cohorts: Dict[str, Any]) -> Dict[str, Any]:
    """Chain 2: Polymorph Melded Gear (Beast Shape III / Form of the Dragon I) for Armored Cleric/Druid."""
    offense_rows = cohorts["cr9_12_offense"]
    mean_monster_atk = statistics.mean(atk for atk, _ in offense_rows)
    mean_monster_raw_dmg = statistics.mean(dmg for _, dmg in offense_rows)

    # L11 Armored Cleric/Druid: HP 95, Dex 12 (+1), +2 Full Plate (+11), +2 Heavy Shield (+4), Ring +2, Cloak +3
    base_hp = 95
    forms = [
        {
            "form": "Beast Shape III (Large Animal)",
            "base_ac": 10,  # 10 + Dex 0 (-2 Dex from Large Animal reduces +1 Dex to +0)
            "form_natural_armor": 4,
            "size_ac_mod": -1,
            "hp_in_form": base_hp,
        },
        {
            "form": "Form of the Dragon I (Medium Dragon)",
            "base_ac": 11,  # 10 + Dex +1
            "form_natural_armor": 4,
            "size_ac_mod": 0,
            "hp_in_form": base_hp + 11,  # +2 Con mod (+1/lvl * 11 = +11 HP)
        },
    ]

    form_results: List[Dict[str, Any]] = []
    for f in forms:
        raw_ac_res = resolve_live_polymorph_ac(
            f["base_ac"],
            melded_armor_bonus=11,
            melded_shield_bonus=4,
            continuous_deflection_bonus=2,
            continuous_natural_bonus=0,
            form_natural_armor=f["form_natural_armor"],
            size_ac_mod=f["size_ac_mod"],
            melds_gear=True,
        )
        naive_ac_res = resolve_live_polymorph_ac(
            f["base_ac"],
            melded_armor_bonus=11,
            melded_shield_bonus=4,
            continuous_deflection_bonus=2,
            continuous_natural_bonus=0,
            form_natural_armor=f["form_natural_armor"],
            size_ac_mod=f["size_ac_mod"],
            melds_gear=False,
        )

        raw_hit_probs = [_d20_hit_prob(atk, raw_ac_res["effective_ac"]) for atk, _ in offense_rows]
        naive_hit_probs = [_d20_hit_prob(atk, naive_ac_res["effective_ac"]) for atk, _ in offense_rows]
        raw_dpr_taken = statistics.mean(_d20_hit_prob(atk, raw_ac_res["effective_ac"]) * dmg for atk, dmg in offense_rows)
        naive_dpr_taken = statistics.mean(_d20_hit_prob(atk, naive_ac_res["effective_ac"]) * dmg for atk, dmg in offense_rows)

        raw_surv = f["hp_in_form"] / raw_dpr_taken
        naive_surv = f["hp_in_form"] / naive_dpr_taken

        form_results.append({
            "form": f["form"],
            "hp_in_form": f["hp_in_form"],
            "continuous_items_preserved": {"ring_of_protection_plus2": 2, "cloak_of_resistance_plus3": 3},
            "raw_enforced": {
                **raw_ac_res,
                "mean_hit_prob_received": round(statistics.mean(raw_hit_probs), 4),
                "mean_dpr_received": round(raw_dpr_taken, 3),
                "expected_survival_rounds": round(raw_surv, 2),
            },
            "naive_gear_retained": {
                **naive_ac_res,
                "mean_hit_prob_received": round(statistics.mean(naive_hit_probs), 4),
                "mean_dpr_received": round(naive_dpr_taken, 3),
                "expected_survival_rounds": round(naive_surv, 2),
            },
            "distortion": {
                "ac_inflation": naive_ac_res["effective_ac"] - raw_ac_res["effective_ac"],
                "hit_prob_received_gap_pp": round((statistics.mean(raw_hit_probs) - statistics.mean(naive_hit_probs)) * 100.0, 2),
                "survival_rounds_overestimate_multiplier": round(naive_surv / raw_surv, 3),
                "survival_rounds_overestimate_delta": round(naive_surv - raw_surv, 2),
            },
        })

    return {
        "rule": "Polymorph Melded Gear (armor/shield bonuses meld OFF; Ring +2 & Cloak +3 stay ON)",
        "caster_gear": "+2 Full Plate (+11), +2 Heavy Shield (+4), Ring of Protection +2 (+2), Cloak of Resistance +3 (+3)",
        "empirical_threat_cohort": {
            "cr_band": "CR 9-12",
            "parsed_melee_monsters": len(offense_rows),
            "mean_primary_melee_attack": round(mean_monster_atk, 2),
            "mean_full_attack_raw_damage": round(mean_monster_raw_dmg, 2),
        },
        "forms": form_results,
    }


def bench_chain3_maneuver_weapon_bonus(cohorts: Dict[str, Any]) -> Dict[str, Any]:
    """Chain 3: Weapon Bonus (+7) allowed on Trip/Disarm/Sunder vs rejected on Bull Rush/Grapple/Dirty Trick."""
    # L11 Fighter: BAB 11 + Str 5 = base CMB 16; general bonuses = +3 (Heroism +2, Haste +1);
    # weapon-specific bonuses = +7 (+4 weapon, +1 Weapon Focus, +2 Weapon Training).
    base_cmb = 16
    general_bonus = 3
    weapon_bonus = 7

    maneuvers = ("trip", "disarm", "sunder", "bull_rush", "grapple", "dirty_trick")
    band_defs = [
        ("CR 9-12", [r for r in cohorts["cr9_12_rows"] if r.get("cmd") is not None]),
        ("CR 13-16", [r for r in cohorts["cr13_16_rows"] if r.get("cmd") is not None]),
    ]

    band_results: Dict[str, Any] = {}
    for band_name, rows in band_defs:
        cmds = [int(r["cmd"]) for r in rows]
        mean_cmd = statistics.mean(cmds)
        median_cmd = statistics.median(cmds)

        per_maneuver: List[Dict[str, Any]] = []
        for m in maneuvers:
            raw_info = compute_effective_maneuver_cmb(
                base_cmb,
                m,
                general_attack_bonus=general_bonus,
                weapon_specific_bonus=weapon_bonus,
                weapon_has_maneuver_quality=False,
            )
            naive_cmb = base_cmb + general_bonus + weapon_bonus
            raw_cmb = raw_info["effective_cmb"]

            raw_succ = statistics.mean(_d20_hit_prob(raw_cmb, c) for c in cmds)
            naive_succ = statistics.mean(_d20_hit_prob(naive_cmb, c) for c in cmds)

            per_maneuver.append({
                "maneuver": m,
                "weapon_bonus_applied": raw_info["weapon_bonus_applied"],
                "weapon_bonus_rejected": raw_info["weapon_bonus_rejected"],
                "reason": raw_info["reason"],
                "raw_effective_cmb": raw_cmb,
                "naive_cmb": naive_cmb,
                "raw_success_prob": round(raw_succ, 4),
                "naive_success_prob": round(naive_succ, 4),
                "success_prob_inflation_pp": round((naive_succ - raw_succ) * 100.0, 2),
            })

        qual_info = compute_effective_maneuver_cmb(
            base_cmb,
            "dirty_trick",
            general_attack_bonus=general_bonus,
            weapon_specific_bonus=weapon_bonus,
            weapon_has_maneuver_quality=True,
        )
        qual_succ = statistics.mean(_d20_hit_prob(qual_info["effective_cmb"], c) for c in cmds)

        band_results[band_name] = {
            "creature_count_with_cmd": len(cmds),
            "mean_cmd": round(mean_cmd, 2),
            "median_cmd": median_cmd,
            "maneuvers": per_maneuver,
            "maneuver_quality_exception": {
                "maneuver": "dirty_trick",
                "weapon_has_maneuver_quality": True,
                "effective_cmb": qual_info["effective_cmb"],
                "success_prob": round(qual_succ, 4),
            },
        }

    return {
        "rule": "Maneuver Weapon Bonus (enhancement/WF/WT apply to Trip/Disarm/Sunder or maneuver quality only)",
        "attacker_profile": {
            "base_cmb": base_cmb,
            "general_attack_bonus": general_bonus,
            "weapon_specific_bonus": weapon_bonus,
        },
        "cr_bands": band_results,
    }


def bench_chain4_scroll_wand_staff(cohorts: Dict[str, Any]) -> Dict[str, Any]:
    """Chain 4: Scroll vs Wand vs Staff (SL3 CL 12 Int 24 +7 vs Min CL 5 +1) & L1-3 Paladin Wand access."""
    rows = cohorts["cr9_12_rows"]
    priors_9_12 = cohorts["priors"]["cr_bands"]["CR 9-12"]
    mean_will = float(priors_9_12["will"]["mean"])
    mean_ref = float(priors_9_12["ref"]["mean"])

    # SL 3 Will negates (`Slow` / `Hold Person`): Wielder CL 12, Int 24 (+7) vs Item Min CL 5 (+1)
    will_results: Dict[str, Any] = {}
    for kind in ("scroll", "wand", "staff"):
        res_mean = resolve_live_magic_item_use(
            kind,
            3,
            item_cl=5,
            user_cl=12,
            user_stat_mod=7,
            user_has_slots=True,
            target_save_bonus=int(round(mean_will)),
        )
        emp_fail = statistics.mean(
            _d20_save_fail_prob(res_mean["effective_dc"], int(r["will"])) for r in rows
        )
        will_results[kind] = {
            **res_mean,
            "empirical_cr9_12_save_fail_prob": round(emp_fail, 4),
        }

    # SL 3 Ref half (`Fireball`): Staff 10d6 (35.0 mean) DC 20 vs Wand/Scroll 5d6 (17.5 mean) DC 14
    fireball_results: Dict[str, Any] = {}
    for kind in ("scroll", "wand", "staff"):
        res_fb = resolve_live_magic_item_use(
            kind,
            3,
            item_cl=5,
            user_cl=12,
            user_stat_mod=7,
            user_has_slots=True,
            target_save_bonus=int(round(mean_ref)),
        )
        base_dmg = min(10, res_fb["effective_cl"]) * 3.5
        emp_fail = statistics.mean(
            _d20_save_fail_prob(res_fb["effective_dc"], int(r["ref"])) for r in rows
        )
        exp_dmg = base_dmg * (emp_fail + 0.5 * (1.0 - emp_fail))
        fireball_results[kind] = {
            "effective_cl": res_fb["effective_cl"],
            "effective_dc": res_fb["effective_dc"],
            "provokes_aoo": res_fb["provokes_aoo"],
            "base_damage_mean": round(base_dmg, 2),
            "empirical_cr9_12_ref_fail_prob": round(emp_fail, 4),
            "expected_fireball_damage_per_target": round(exp_dmg, 3),
        }

    # AoO provocation cost when using a Scroll vs Wand/Staff in melee threat range
    offense_rows = cohorts["cr9_12_offense"]
    caster_ac = 18  # typical L12 wizard AC with Mage Armor + Dex + Ring
    mean_aoo_hit = statistics.mean(_d20_hit_prob(atk, caster_ac) for atk, _ in offense_rows)
    mean_aoo_dmg = statistics.mean(dmg * 0.55 for _, dmg in offense_rows)  # single primary AoO vs full attack
    expected_aoo_hp_cost = mean_aoo_hit * mean_aoo_dmg

    # Level 1-3 Paladin Wand access (`user_has_slots=False`, `user_cl=0`, `spell_level=1`, `user_stat_mod=1`)
    pal_wand = resolve_live_magic_item_use(
        "wand", 1, item_cl=1, user_cl=0, user_stat_mod=1, user_has_slots=False, user_has_spell_on_list=True
    )
    pal_scroll = resolve_live_magic_item_use(
        "scroll", 1, item_cl=1, user_cl=0, user_stat_mod=1, user_has_slots=False, user_has_spell_on_list=True
    )

    return {
        "rule": "Scroll vs Wand vs Staff (Staff uses wielder CL/DC; Wand/Scroll pinned at min; Spell Trigger no AoO & works for L1-3 Paladin)",
        "target_cohort": {
            "cr_band": "CR 9-12",
            "creature_count": len(rows),
            "empirical_mean_will": mean_will,
            "empirical_mean_ref": mean_ref,
        },
        "sl3_will_negates_slow_hold_person": {
            **will_results,
            "staff_vs_wand_scroll_dc_gap": will_results["staff"]["effective_dc"] - will_results["wand"]["effective_dc"],
            "staff_vs_wand_scroll_fail_prob_lift_pp": round(
                (will_results["staff"]["empirical_cr9_12_save_fail_prob"] - will_results["wand"]["empirical_cr9_12_save_fail_prob"]) * 100.0,
                2,
            ),
            "naive_wand_with_user_dc_false_fail_prob_inflation_pp": round(
                (will_results["staff"]["empirical_cr9_12_save_fail_prob"] - will_results["wand"]["empirical_cr9_12_save_fail_prob"]) * 100.0,
                2,
            ),
        },
        "sl3_fireball_comparison": {
            **fireball_results,
            "staff_vs_wand_expected_damage_ratio": round(
                fireball_results["staff"]["expected_fireball_damage_per_target"]
                / fireball_results["wand"]["expected_fireball_damage_per_target"],
                3,
            ),
        },
        "aoo_provocation_cost": {
            "scroll_provokes_aoo": True,
            "wand_provokes_aoo": False,
            "staff_provokes_aoo": False,
            "expected_aoo_damage_on_scroll_use": round(expected_aoo_hp_cost, 2),
        },
        "paladin_l1_to_l3_wand_access": {
            "raw_wand_usable_without_slots": pal_wand["usable"],
            "naive_slot_gated_wand_usable": False,
            "raw_scroll_usable_without_slots_or_umd": pal_scroll["usable"],
        },
    }


def bench_chain5_firearms_vs_rays(cohorts: Dict[str, Any]) -> Dict[str, Any]:
    """Chain 5: Deadly Aim legal on Early Pistol Touch AC (L10 Gunslinger) vs illegal on Ray Touch AC (L10 Caster)."""
    rows = cohorts["cr9_12_rows"]
    # L10 Gunslinger: BAB 10, Dex +5 (+15), +2 Pistol, Rapid Shot (-2), 3 shots (+15/+15/+10 before Rapid/DA)
    # Deadly Aim at BAB 10: -3 atk / +6 dmg (LEGAL on firearms within 1st range increment Touch AC!)
    pistol_no_da = FirearmSpec(
        name="Early Pistol +2",
        firearm_type="early",
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
        range_increment_ft=20,
        base_misfire=1,
        dex_to_damage=5,
        enhancement_bonus=2,
    )
    pistol_with_da = FirearmSpec(
        name="Early Pistol +2 (Deadly Aim)",
        firearm_type="early",
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
        range_increment_ft=20,
        base_misfire=1,
        dex_to_damage=11,  # +5 Dex +6 Deadly Aim
        enhancement_bonus=2,
    )

    shot_offsets = (0, 0, -5)  # Rapid Shot + 2 iteratives
    rapid_pen = -2
    da_pen = -3

    gun_no_da_dprs: List[float] = []
    gun_with_da_dprs: List[float] = []
    gun_full_ac_dprs: List[float] = []

    for r in rows:
        full_ac = int(r["ac"])
        touch_ac = int(r["ac_touch"])
        dpr_no_da = sum(
            resolve_firearm_attack(
                pistol_no_da, 15 + off + rapid_pen, full_ac, touch_ac, distance_ft=20
            ).expected_dpr
            for off in shot_offsets
        )
        dpr_with_da = sum(
            resolve_firearm_attack(
                pistol_with_da, 15 + off + rapid_pen + da_pen, full_ac, touch_ac, distance_ft=20
            ).expected_dpr
            for off in shot_offsets
        )
        dpr_full_ac = sum(
            resolve_firearm_attack(
                pistol_with_da, 15 + off + rapid_pen + da_pen, full_ac, touch_ac, distance_ft=40
            ).expected_dpr
            for off in shot_offsets
        )
        gun_no_da_dprs.append(dpr_no_da)
        gun_with_da_dprs.append(dpr_with_da)
        gun_full_ac_dprs.append(dpr_full_ac)

    mean_gun_no_da = statistics.mean(gun_no_da_dprs)
    mean_gun_da = statistics.mean(gun_with_da_dprs)
    mean_gun_full = statistics.mean(gun_full_ac_dprs)

    # L10 Ray Caster: Scorching Ray (2 rays @ 4d6 = 14.0 mean, BAB 5 -> illegal Deadly Aim -2/+4)
    ray_caster = {"bab": 5, "level": 10}
    ray_raw_dprs = [
        resolve_live_volley_ray_attack(
            ray_caster,
            r,
            num_rays=2,
            ray_atk_bonus=10,  # BAB 5 + Dex 4 + PBS 1
            ray_damage_mean=14.0,
            sneak_attack_mean=0.0,
            allow_deadly_aim=False,
            enforce_paizo_single_precision=True,
        )["expected_dpr"]
        for r in rows
    ]
    ray_illegal_da_dprs = [
        resolve_live_volley_ray_attack(
            ray_caster,
            r,
            num_rays=2,
            ray_atk_bonus=10,
            ray_damage_mean=14.0,
            sneak_attack_mean=0.0,
            allow_deadly_aim=True,
            enforce_paizo_single_precision=True,
        )["expected_dpr"]
        for r in rows
    ]
    mean_ray_raw = statistics.mean(ray_raw_dprs)
    mean_ray_illegal_da = statistics.mean(ray_illegal_da_dprs)

    return {
        "rule": "Firearms vs Rays (Deadly Aim legal on Firearm Touch AC, illegal on Ray Touch Attacks)",
        "target_cohort": {"cr_band": "CR 9-12", "creature_count": len(rows)},
        "l10_gunslinger_early_pistol_20ft": {
            "deadly_aim_legal": True,
            "without_deadly_aim_dpr": round(mean_gun_no_da, 3),
            "with_deadly_aim_raw_dpr": round(mean_gun_da, 3),
            "deadly_aim_dpr_lift": round(mean_gun_da - mean_gun_no_da, 3),
            "deadly_aim_dpr_lift_pct": round(((mean_gun_da / mean_gun_no_da) - 1.0) * 100.0, 2),
            "past_first_increment_full_ac_dpr": round(mean_gun_full, 3),
        },
        "l10_ray_caster_scorching_ray_2rays": {
            "deadly_aim_legal": False,
            "raw_no_deadly_aim_dpr": round(mean_ray_raw, 3),
            "naive_illegal_deadly_aim_dpr": round(mean_ray_illegal_da, 3),
            "illegal_deadly_aim_dpr_inflation": round(mean_ray_illegal_da - mean_ray_raw, 3),
            "illegal_deadly_aim_dpr_inflation_pct": round(((mean_ray_illegal_da / mean_ray_raw) - 1.0) * 100.0, 2),
        },
    }


def bench_chain6_alchemist_and_monk(cohorts: Dict[str, Any]) -> Dict[str, Any]:
    """Chain 6: Alchemist Infusion action-economy sharing + Magic Fang Monk vs non-Monk hit/DPR delta."""
    rows = cohorts["cr9_12_rows"]
    offense_rows = cohorts["cr9_12_offense"]
    priors_9_12 = cohorts["priors"]["cr_bands"]["CR 9-12"]
    dr_prevalence = float(priors_9_12["dr_prevalence"])  # 0.4613

    # Part A: Alchemist Infusion (L10 Alchemist, Fast Bombs 2 bombs/round: +12/+7 Touch, 5d6+5 = 22.5 dmg each)
    bomb_dpr = statistics.mean(
        sum(
            (_d20_hit_prob(atk, int(r["ac_touch"])) + 0.05 * _d20_hit_prob(atk, int(r["ac_touch"]))) * 22.5
            for atk in (12, 7)
        )
        for r in rows
    )
    # Ally Fighter AC 26 -> 30 with Shield (+4 shield bonus) extract via Infusion
    fighter_base_ac = 26
    fighter_shield_ac = 30
    hit_no_shield = statistics.mean(_d20_hit_prob(atk, fighter_base_ac) for atk, _ in offense_rows)
    hit_with_shield = statistics.mean(_d20_hit_prob(atk, fighter_shield_ac) for atk, _ in offense_rows)
    dmg_no_shield = statistics.mean(_d20_hit_prob(atk, fighter_base_ac) * dmg for atk, dmg in offense_rows)
    dmg_with_shield = statistics.mean(_d20_hit_prob(atk, fighter_shield_ac) * dmg for atk, dmg in offense_rows)

    # Part B: Greater Magic Fang (+3 at CL 12) on Monk Unarmed vs Non-Monk Unarmed
    # Identical base attack routine (+12/+12/+7/+7/+2, 2d6+4 = 11.0 dmg, 20/x2) to isolate Magic Fang + DR/magic bypass
    # PLUS realistic non-Monk baseline (+12/+7/+2, 1d3+4 = 6.0 dmg).
    monk_routine = (12, 12, 7, 7, 2)
    nonmonk_routine = (12, 7, 2)

    def _routine_dpr(atks: Tuple[int, ...], base_dmg: float, enh: int, bypasses_magic_dr: bool) -> Tuple[float, float]:
        hit_probs: List[float] = []
        dprs: List[float] = []
        for r in rows:
            ac = int(r["ac"])
            has_dr = bool(r.get("dr_list"))
            dr_pen = 0.0
            if has_dr and not bypasses_magic_dr:
                # Conservative 5-pt magic DR tax when weapon is non-magical against DR-bearing CR 9-12 monsters
                dr_vals = [int(d.get("magnitude", 5)) for d in r["dr_list"] if isinstance(d, dict) and d.get("magnitude")]
                dr_pen = float(min(10, dr_vals[0])) if dr_vals else 5.0
            tot_d = 0.0
            for a in atks:
                p = _d20_hit_prob(a + enh, ac)
                hit_probs.append(p)
                per_hit = max(0.0, (base_dmg + enh) - dr_pen)
                crit_extra = (0.05 * p) * (base_dmg + enh)
                tot_d += p * per_hit + crit_extra
            dprs.append(tot_d)
        return statistics.mean(hit_probs), statistics.mean(dprs)

    monk_legal_hit, monk_legal_dpr = _routine_dpr(monk_routine, 11.0, enh=3, bypasses_magic_dr=True)
    monk_no_mf_hit, monk_no_mf_dpr = _routine_dpr(monk_routine, 11.0, enh=0, bypasses_magic_dr=False)
    # Non-Monk (isolated same routine vs realistic 3-attack 1d3+4)
    nonmonk_raw_hit, nonmonk_raw_dpr = _routine_dpr(nonmonk_routine, 6.0, enh=0, bypasses_magic_dr=False)
    nonmonk_naive_hit, nonmonk_naive_dpr = _routine_dpr(nonmonk_routine, 6.0, enh=3, bypasses_magic_dr=True)

    return {
        "rule": "Alchemist Infusion Sharing + Magic Fang Monk vs Non-Monk Unarmed",
        "alchemist_infusion_action_economy": {
            "rule": "Infusion lets ally drink personal extracts (e.g. Shield +4 AC) while occupying Alchemist slot until used",
            "alchemist_round1_fast_bombs_dpr_retained": round(bomb_dpr, 3),
            "ally_fighter_ac_without_infusion": fighter_base_ac,
            "ally_fighter_ac_with_infused_shield": fighter_shield_ac,
            "ally_incoming_hit_prob_without_shield": round(hit_no_shield, 4),
            "ally_incoming_hit_prob_with_shield": round(hit_with_shield, 4),
            "ally_incoming_hit_prob_drop_pp": round((hit_no_shield - hit_with_shield) * 100.0, 2),
            "ally_incoming_dpr_reduction": round(dmg_no_shield - dmg_with_shield, 3),
        },
        "magic_fang_monk_vs_non_monk": {
            "rule": "Monk unarmed counts as natural+manufactured (Greater Magic Fang +3 legal); non-Monk unarmed cannot be targeted by Magic Fang",
            "cr9_12_dr_prevalence": dr_prevalence,
            "monk_with_legal_greater_magic_fang_plus3": {
                "mean_hit_prob": round(monk_legal_hit, 4),
                "expected_dpr": round(monk_legal_dpr, 3),
            },
            "monk_without_magic_fang": {
                "mean_hit_prob": round(monk_no_mf_hit, 4),
                "expected_dpr": round(monk_no_mf_dpr, 3),
            },
            "monk_magic_fang_dpr_lift": round(monk_legal_dpr - monk_no_mf_dpr, 3),
            "monk_magic_fang_hit_lift_pp": round((monk_legal_hit - monk_no_mf_hit) * 100.0, 2),
            "non_monk_raw_rejected": {
                "mean_hit_prob": round(nonmonk_raw_hit, 4),
                "expected_dpr": round(nonmonk_raw_dpr, 3),
            },
            "non_monk_naive_illegal_magic_fang": {
                "mean_hit_prob": round(nonmonk_naive_hit, 4),
                "expected_dpr": round(nonmonk_naive_dpr, 3),
            },
            "non_monk_illegal_dpr_inflation": round(nonmonk_naive_dpr - nonmonk_raw_dpr, 3),
            "non_monk_illegal_hit_inflation_pp": round((nonmonk_naive_hit - nonmonk_raw_hit) * 100.0, 2),
        },
    }


def run_benchmark() -> Dict[str, Any]:
    cohorts = _load_empirical_cohorts()
    c1 = bench_chain1_volley_precision(cohorts)
    c2 = bench_chain2_polymorph_melded_gear(cohorts)
    c3 = bench_chain3_maneuver_weapon_bonus(cohorts)
    c4 = bench_chain4_scroll_wand_staff(cohorts)
    c5 = bench_chain5_firearms_vs_rays(cohorts)
    c6 = bench_chain6_alchemist_and_monk(cohorts)

    report: Dict[str, Any] = {
        "schema_version": "pf1_inherited_rules_impact_report_v1",
        "original_book_verified": False,
        "corpus": {
            "priors_path": str(PRIORS_PATH.relative_to(ROOT)),
            "structured_path": str(STRUCTURED_PATH.relative_to(ROOT)),
            "total_bestiary_records": cohorts["priors"]["overall"]["count"],
            "cr9_12_count": len(cohorts["cr9_12_rows"]),
            "cr13_16_count": len(cohorts["cr13_16_rows"]),
        },
        "chains": {
            "1_volley_precision": c1,
            "2_polymorph_melded_gear": c2,
            "3_maneuver_weapon_bonus": c3,
            "4_scroll_wand_staff": c4,
            "5_firearms_vs_rays": c5,
            "6_alchemist_and_monk": c6,
        },
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    rep = run_benchmark()
    ch = rep["chains"]
    print("=== PF1e Inherited-Rules Combat Impact Benchmark ===")
    print(f"Written: {OUT_PATH} (corpus n={rep['corpus']['total_bestiary_records']})")
    c1 = ch["1_volley_precision"]["empirical_cohort_mean"]
    print(f"[1] Volley Precision (CR 9-12 mean): RAW={c1['raw_expected_dpr']:.2f} vs Naive={c1['naive_expected_dpr']:.2f} DPR ({c1['dpr_overcount_multiplier']:.2f}x total, {c1['precision_overcount_multiplier']:.2f}x precision)")
    c2_bs = ch["2_polymorph_melded_gear"]["forms"][0]
    print(f"[2] Polymorph Melded Gear ({c2_bs['form']}): RAW AC={c2_bs['raw_enforced']['effective_ac']} ({c2_bs['raw_enforced']['expected_survival_rounds']} rds) vs Naive AC={c2_bs['naive_gear_retained']['effective_ac']} ({c2_bs['naive_gear_retained']['expected_survival_rounds']} rds)")
    c3_9 = ch["3_maneuver_weapon_bonus"]["cr_bands"]["CR 9-12"]
    trip_r = next(x for x in c3_9["maneuvers"] if x["maneuver"] == "trip")
    bull_r = next(x for x in c3_9["maneuvers"] if x["maneuver"] == "bull_rush")
    print(f"[3] Maneuver Weapon Bonus (CR 9-12 CMD {c3_9['mean_cmd']}): Trip={trip_r['raw_success_prob']*100:.1f}% vs Bull Rush RAW={bull_r['raw_success_prob']*100:.1f}% (Naive={bull_r['naive_success_prob']*100:.1f}%)")
    c4_w = ch["4_scroll_wand_staff"]["sl3_will_negates_slow_hold_person"]
    print(f"[4] Staff vs Wand/Scroll (CR 9-12 Will): Staff DC {c4_w['staff']['effective_dc']} ({c4_w['staff']['empirical_cr9_12_save_fail_prob']*100:.1f}% fail) vs Wand/Scroll DC {c4_w['wand']['effective_dc']} ({c4_w['wand']['empirical_cr9_12_save_fail_prob']*100:.1f}% fail)")
    c5_g = ch["5_firearms_vs_rays"]["l10_gunslinger_early_pistol_20ft"]
    c5_r = ch["5_firearms_vs_rays"]["l10_ray_caster_scorching_ray_2rays"]
    print(f"[5] Firearms vs Rays: Gunslinger DA lift=+{c5_g['deadly_aim_dpr_lift']:.2f} DPR (+{c5_g['deadly_aim_dpr_lift_pct']:.1f}%); Ray illegal DA inflation=+{c5_r['illegal_deadly_aim_dpr_inflation']:.2f} DPR")
    c6 = ch["6_alchemist_and_monk"]
    print(f"[6] Infusion & Magic Fang: Fast Bombs retained={c6['alchemist_infusion_action_economy']['alchemist_round1_fast_bombs_dpr_retained']:.2f} DPR; Monk GMF+3 lift=+{c6['magic_fang_monk_vs_non_monk']['monk_magic_fang_dpr_lift']:.2f} DPR")


if __name__ == "__main__":
    main()
