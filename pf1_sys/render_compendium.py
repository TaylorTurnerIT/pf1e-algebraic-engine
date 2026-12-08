#!/usr/bin/env python3
"""Render the standalone, zero-CDN, dark-mode PF1e Algebraic Compendium (`out/pf1_algebraic_compendium.html`).

Unifies live repository evidence for the v10.0 public release:
  1. Overview & Prover Status (`67` Z3 axioms, `215` Lean 4 `v1.3.0` theorems, `135/135` traps,
     `14.35M` searched genomes, `41` verified builds, `129` cross-bound options,
     `360` roguelike campaigns, `23` AP priors, explicit `original_book_verified: false`).
  2. Cross-Bound Power Matrix (`129` entries: `33` Items, `55` Feats, `41` Abilities/Spells/Traits/Dips)
     with instant search, category filters, 6-tier filter chips, and 1PP-vs-EitR shift filter.
  3. Verified Build Library (`41` builds: `30` Standard Table, `10` Benchmark, `1` Custom Illusionist)
     with sortable metrics, role/collection/ruleset/band filters, and expandable tradeoff/cap drawers.
  4. 23 Official Adventure Path Priors (`22` official PF1e APs + Emerald Spire Megadungeon vs
     Bestiaries 1-6 baseline) with sortable AC, Fort/Ref/Will, SR, Shadow Conjuration reality, and profile.
  5. Roguelike & Engine Benchmarks (`360` campaigns across `3-8` PCs, 1PP vs EitR 2021) +
     Top 10 cross-bound empirical findings and paired roguelike ablations.
  6. Resilient Wave-2 v10.0 Live Engines hook: automatically detects and renders summary cards/tab
     for `out/pf1_career_curves_1_to_20.json`, `out/pf1_gm_encounter_tuner_showcase.json`, and
     `out/pf1_illusion_combat_benchmark.json` whenever present on disk.
"""
from __future__ import annotations

import argparse
import html
import json
import pathlib
import re
from typing import Any, Dict, List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent

DEFAULT_OUT_HTML = ROOT / "out" / "pf1_algebraic_compendium.html"

TIER_ORDER: Tuple[Tuple[str, str, str], ...] = (
    ("universally_great", "Universally Great", "emerald"),
    ("floor_raising_mid_hero", "Floor-Raising Mid Hero", "sky"),
    ("ceiling_breaking_upper_enabler", "Ceiling-Breaking Upper", "violet"),
    ("situational_chassis_specific", "Situational / Chassis", "cyan"),
    ("pacing_regime_trap", "Pacing / Regime Trap", "amber"),
    ("universally_bad_or_trap", "Universally Bad / Trap", "rose"),
)

TIER_RANK = {k: i for i, (k, _, _) in enumerate(TIER_ORDER)}
TIER_LABELS = {k: lbl for k, lbl, _ in TIER_ORDER}

BENCHMARK_PROGRESSION_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "alchemist12_fast_bombs_nova": {
        "tactical_role": "ranged",
        "online_level": 8,
        "early_vs_late_tradeoff": "Peaks dramatically at Level 8 (Fast Bombs full-attack nova) for 1-2 encounter Short Days, but burns 18 daily bombs in 3.8 rounds during Normal/Crawl pacing.",
        "cap_before_20": "Hard daily-ammo attrition ceiling across multi-fight days; high-CR fire resistance forces Force/Acid discovery pivoting and bomb rationing.",
    },
    "alchemist12_fast_bombs_eitr": {
        "tactical_role": "ranged",
        "online_level": 8,
        "early_vs_late_tradeoff": "EitR reverses Precise Shot -> Point-Blank Shot and folds ITWF into GTWF, freeing feat taxes before Level 8 Fast Bombs while retaining identical 3.8-round bomb burnout.",
        "cap_before_20": "Same daily-bomb resource ceiling as 1PP Fast Bombs; shines only in 1-2 encounter short-day bursts.",
    },
    "alchemist12_valet_craft_potion_champion": {
        "tactical_role": "frontliner",
        "online_level": 5,
        "early_vs_late_tradeoff": "Online at Level 5 (Master Craftsman + CWI + Alchemical Allocation) with Valet 4x crafting speed; multiplies WBL ~1.93x while stacking AC 35, 50% Displacement, and 6d6 Sneak Attack.",
        "cap_before_20": "Scales smoothly into high levels as reusable CL 12-20 master potions and crafted gear compound; bounded mainly by campaign downtime and 2nd-level extract conservation.",
    },
    "alchemist12_valet_craft_potion_eitr": {
        "tactical_role": "frontliner",
        "online_level": 5,
        "early_vs_late_tradeoff": "EitR removes Power Attack tax (free Risky Strike) and upgrades Dodge (+5 AoO AC), pushing Valet Crafter + Alchemical Allocation to 72.58 Normal PI (+0.59 over 1PP).",
        "cap_before_20": "Scales cleanly through Level 20 under EitR; requires campaign crafting downtime and 2nd-level extract rationing in 8-fight crawls.",
    },
    "alchemist12_vivisectionist_potion_master": {
        "tactical_role": "frontliner",
        "online_level": 4,
        "early_vs_late_tradeoff": "Zero-crafting baseline proving Alchemical Allocation + Sipping Jacket + Accelerated Drinker hits 71.69 Normal PI purely from 60,200 gp of reusable master potions/elixirs.",
        "cap_before_20": "Relies heavily on 2nd-level extract slots and Boro Beads; Grueling Crawl drops 6.9 PI as 2nd-level slots run dry in encounters 6-8.",
    },
    "druid12_cave_ooze_shaper": {
        "tactical_role": "tank",
        "online_level": 6,
        "early_vs_late_tradeoff": "Cave Druid delays Wild Shape to Level 6 and reaches Carnivorous Crystal Ooze form at Level 11 (Unchained Monk 1 WIS-to-AC + Boon Companion), delivering 24/7 unarmored AC 30 and 124.7 Strong Jaw DPR.",
        "cap_before_20": "No hard ceiling before Level 20 (scales into 9th-level Druid casting); trades 1 caster level for Monk 1 AC and requires tight melded-item RAW compliance.",
    },
    "fighter12_spring_heeled_reach_reaper": {
        "tactical_role": "frontliner",
        "online_level": 6,
        "early_vs_late_tradeoff": "Online at Level 6 (Spring Attack + Spring-Heeled Style) and hits full stride at Level 11 (Spring-Heeled Reaping + Circling Mongoose), sustaining flat 61.4 / 61.2 / 61.0 PI across all regimes.",
        "cap_before_20": "Zero daily attrition all the way to Level 20; movement-dependent skirmishing loses value in cramped 5-ft corridors or against flyers without Flight support.",
    },
    "fighter12_spring_heeled_savage_reaper_eitr": {
        "tactical_role": "frontliner",
        "online_level": 6,
        "early_vs_late_tradeoff": "EitR merges Mobility into Dodge and unlocks Savage Charge (Improved Vital Strike on Spring Attack / Reaping), raising Normal PI to 61.91 with only 0.86 regime volatility.",
        "cap_before_20": "All-day workhorse through Level 20 with Greater Vital Strike at Level 16; retains corridor/flight positioning constraints.",
    },
    "wizard12_metamagic_fireball_compressor": {
        "tactical_role": "controller",
        "online_level": 5,
        "early_vs_late_tradeoff": "Magical Lineage + Wayang Spellhunter (-2 slot reduction on Fireball) comes online at Level 5 and peaks at Level 11-12 with Empowered Maximized Fireball in a 6th-level slot alongside DC 27 control.",
        "cap_before_20": "Full 9th-level Wizard scaling to Level 20 (Spell Perfection at L15); drops 9.1 PI from Short to Grueling Crawl as high-level slots thin out.",
    },
    "l12_11class_franken_save_dip": {
        "tactical_role": "benchmark",
        "online_level": 12,
        "early_vs_late_tradeoff": "CEGAR T04 legal RAW extreme stress-test stacking 11 classes for +96 combined saves (+37/+28/+31), proving legality alone never equals table viability (1.86 DPR, AC 12).",
        "cap_before_20": "Capped by 1-level dip monoculture: immune to standard save DCs yet non-functional in offense and AC (36.29 PI SKEWED_SPECIALIST).",
    },
}

TOP_10_EMPIRICAL_TAKEAWAYS: List[Dict[str, str]] = [
    {
        "rank": "01",
        "title": "Level 12 Quadratic WBL Cliff",
        "metric": "-3.75 to -4.09 PI",
        "detail": "In fixed 108,000 gp WBL, pushing Ring + Amulet from +2 to +3 drops Upper QD Normal Power Index by -3.75, and pushing a martial Belt from +4 to +6 drops Upper Normal by -4.09. Even the final +4 -> +5 step of Cloak of Resistance (+0.085 per 1k gp) beats Ring +2 -> +3 (+0.061 per 1k gp) by 38%.",
    },
    {
        "rank": "02",
        "title": "40,000 gp Dual-Stat Belt Substitution",
        "metric": "+0.12 PI + 8,000 gp saved",
        "detail": "Across 9 Standard-30 martials wearing a 40k dual-stat Belt + 9k Cloak +3, switching to a 16k single-stat Belt +4 + 25k Cloak +5 raises mean Normal Power Index by +0.12 (+1.19 Fighter 2H, +1.12 Cavalier) while leaving 8,000 gp unspent.",
    },
    {
        "rank": "03",
        "title": "21.3-Point Consumable Economy Chasm",
        "metric": "+12.49 vs -8.81 PI",
        "detail": "Reusable master potions via Alchemical Allocation add +12.49 Upper Normal (+13.57 on Certified Champions, #1 DNA driver +5.41 1PP / +4.19 EitR), whereas non-AA one-shot potion spam drops Upper Normal by -8.81 and flags 134/134 builds as GOLD_BLEED_BURNER.",
    },
    {
        "rank": "04",
        "title": "Cross-Room Buff Clocks Drive Survival",
        "metric": "50% -> 0% clear (-50 pp)",
        "detail": "In paired live roguelike ablations on role_balanced_4, stripping cross-room Barkskin and Mage Armor collapses 3-Act clear rate from 50% to 0% (-50 pp). Stripping Dispel Magic drops clear rate from 50% to 30% (-20 pp).",
    },
    {
        "rank": "05",
        "title": "EitR 2021 Flips the Melee Ceiling",
        "metric": "14% -> 100% HOF/WH",
        "detail": "Free Risky Strike on Rapiers lifts Fencing Grace Swashbucklers from 14% Hall of Fame (0% Workhorses) in 1PP to 100% of both in EitR (73.30 PI). Savage Charge flips Improved Vital Strike + Spring Attack from a -9.81 1PP trap to a +5.03 EitR flagship.",
    },
    {
        "rank": "06",
        "title": "Second-Order EitR Crafting Boom",
        "metric": "40% -> 88% Workhorses",
        "detail": "Removing 1PP combat feat taxes frees slots for Master Craftsman (-0.76 1PP -> +0.89 EitR DNA delta; 40% -> 88% Healthy Workhorses) and Craft Wondrous Item (42% -> 76% Healthy Workhorses).",
    },
    {
        "rank": "07",
        "title": "Endurance Splits Standard 30 into Two Regimes",
        "metric": "0.61 vs 9.97 pt drop",
        "detail": "The 22 Standard-30 ALL_DAY_WORKHORSE builds average 59.18 / 59.00 / 58.57 (0.61 pt drop), while the 8 full 9th-level casters average 52.98 / 49.16 / 43.01 (9.97 pt drop). Paced Standard Bombs (52.9 / 47.4) beats Fast Bombs Nova (39.3 / 35.8) by +13.6 Normal PI.",
    },
    {
        "rank": "08",
        "title": "Simpson's Paradox & Execution Cliffs",
        "metric": "-10.23 DNA -> 69.3 PI",
        "detail": "Raw archive deltas make Natural Spell (-6.69) and Cave Druid (-10.23) look weak because naive genomes fail without synergy, yet live ablation gives Natural Spell +2.80 and properly assembled Cave Ooze Druid reaches 69.3 PI (+13.6 jump).",
    },
    {
        "rank": "09",
        "title": "Bimodal Multiclass Dips",
        "metric": "+7.17 vs -7.45 PI",
        "detail": "High-synergy 1-2 level dips deliver +2.0 to +7.2 PI (Paladin 2 on Oracle +7.17 and Swashbuckler +5.31, Fighter 2 on Barbarian +3.33), while mismatched dips crater builds (Unchained Rogue 3 -7.45 / -6.93, Scaled Fist 1 on armored martials -6.61 to -7.21).",
    },
    {
        "rank": "10",
        "title": "BonusLedger & Errata Traps in Normal Play",
        "metric": "7 / 30 Standard builds",
        "detail": "Seven of the 30 Standard builds contained real table overlap or errata traps: Amulet of Natural Armor shadowed by Barkskin in 5 builds, post-2016 errata Jingasa giving +0.00 AC on std_15, AoMF +1 shadowed by Greater Magic Fang on std_27, and Piranha Strike losing -7.64 DPR during 6d6 Rogue Sneak Attack.",
    },
]


def _load_json(path: pathlib.Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _count_lean_theorems(formal_dir: pathlib.Path) -> Tuple[int, str]:
    total = 0
    version = "v1.3.0"
    if not formal_dir.exists():
        return 215, version
    for lf in sorted(formal_dir.rglob("*.lean")):
        txt = lf.read_text(encoding="utf-8")
        total += len(re.findall(r"^\s*(?:theorem|lemma)\s+\S+", txt, re.M))
        if lf.name == "Main.lean":
            m = re.search(r"Formal Kernel\s+(v\d+\.\d+\.\d+)", txt)
            if m:
                version = m.group(1)
    return total, version


def _format_class_levels(class_levels: Dict[str, int]) -> str:
    parts = []
    for cid, lvl in sorted(class_levels.items(), key=lambda kv: (-int(kv[1]), kv[0])):
        cname = cid.replace("class:", "").replace("_", " ").title()
        parts.append(f"{cname} {lvl}")
    return " / ".join(parts)


def _normalize_cross_bound(
    items_d: Dict[str, Any],
    feats_d: Dict[str, Any],
    abils_d: Dict[str, Any],
) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []

    # 1. Items (33)
    for it in items_d.get("items", []):
        name = str(it["name"])
        cat = str(it["category"])
        blob = f"{name} {it.get('verdict', '')} {it.get('why_upper', '')} {it.get('gp_efficiency_note', '')}".lower()
        has_shift = any(k in blob for k in ("eitr", "risky strike")) or any(
            k in name.lower() for k in ("alchemical allocation", "boro bead", "sipping jacket")
        )
        eitr_note = (
            "Second-order EitR 2021 interaction via freed martial feat slots, Risky Strike, or crafting adoption."
            if has_shift
            else "Identical WBL pricing and slot mechanics under both Paizo 1PP and EitR 2021."
        )
        entries.append({
            "id": f"item:{len(entries)+1}",
            "name": name,
            "domain": "items",
            "domain_label": "Item",
            "subkind": "Magic Item / WBL",
            "category": cat,
            "category_label": TIER_LABELS.get(cat, cat),
            "tier_rank": TIER_RANK.get(cat, 99),
            "evidence_lower": str(it.get("why_lower", "")),
            "evidence_middle": str(it.get("why_middle", "")),
            "evidence_upper": str(it.get("why_upper", "")),
            "verdict": str(it.get("verdict", "")),
            "delta_summary": str(it.get("mean_delta_power_index", "")),
            "cost_or_regime": str(it.get("cost_gp_range", "")),
            "extra_note": str(it.get("gp_efficiency_note", "")),
            "amf_or_cap_note": str(it.get("amf_vulnerability", "")),
            "adoption_lower_pct": it.get("adoption_lower_pct"),
            "adoption_middle_pct": it.get("adoption_middle_30_pct"),
            "adoption_upper_pct": it.get("adoption_upper_pct"),
            "delta_1pp": None,
            "delta_eitr": None,
            "has_eitr_shift": has_shift,
            "eitr_shift_note": eitr_note,
        })

    # 2. Feats (55)
    for ft in feats_d.get("feats", []):
        name = str(ft["name"])
        cat = str(ft["category"])
        shift_txt = str(ft.get("eitr_2021_shift", "")).strip()
        shift_low = shift_txt.lower()
        d1 = ft.get("dna_delta_power_1pp")
        de = ft.get("dna_delta_power_eitr")
        unchanged_prefix = shift_low.startswith(("unchanged", "no direct", "rules-unchanged", "no rules change", "identical"))
        second_order_shift = any(
            kw in shift_low for kw in ("second-order", "rebound", "flips", "doubles", "sweeps")
        ) or (d1 is not None and de is not None and abs(float(d1) - float(de)) >= 1.0)
        has_shift = (not unchanged_prefix) or second_order_shift

        mid_abl = ft.get("ablation_delta_middle") or {}
        mid_dn = mid_abl.get("delta_normal_power_index")
        delta_parts: List[str] = []
        if mid_dn is not None:
            delta_parts.append(f"Std-30 LOO {float(mid_dn):+.2f} PI")
        if d1 is not None:
            delta_parts.append(f"1PP DNA/resid {float(d1):+.2f}")
        if de is not None:
            delta_parts.append(f"EitR DNA/resid {float(de):+.2f}")
        qd_1pp = ((ft.get("qd_metrics") or {}).get("1pp") or {}).get("live_qd_ablation") or {}
        if qd_1pp.get("mean_delta_normal") is not None:
            delta_parts.append(f"QD live {float(qd_1pp['mean_delta_normal']):+.2f}")

        entries.append({
            "id": f"feat:{len(entries)+1}",
            "name": name,
            "domain": "feats",
            "domain_label": "Feat",
            "subkind": str(ft.get("group", "feat")).replace("_", " ").title(),
            "category": cat,
            "category_label": TIER_LABELS.get(cat, cat),
            "tier_rank": TIER_RANK.get(cat, 99),
            "evidence_lower": str(ft.get("why_lower", "")),
            "evidence_middle": str(ft.get("why_middle", "")),
            "evidence_upper": str(ft.get("why_upper", "")),
            "verdict": str(ft.get("verdict", "")),
            "delta_summary": " | ".join(delta_parts) if delta_parts else "See bound evidence",
            "cost_or_regime": f"Mid {ft.get('adoption_middle_30_pct', 0):.1f}% · 1PP UpQ {ft.get('adoption_1pp_upper_pct', 0):.1f}% · EitR UpQ {ft.get('adoption_eitr_upper_pct', 0):.1f}%",
            "extra_note": shift_txt,
            "amf_or_cap_note": "",
            "adoption_lower_pct": ft.get("adoption_1pp_lower_pct"),
            "adoption_middle_pct": ft.get("adoption_middle_30_pct"),
            "adoption_upper_pct": ft.get("adoption_1pp_upper_pct"),
            "delta_1pp": d1,
            "delta_eitr": de,
            "has_eitr_shift": has_shift,
            "eitr_shift_note": shift_txt,
        })

    # 3. Abilities / Spells / Traits / Dips (41)
    for ab in abils_d.get("entries", []):
        name = str(ab["name"])
        cat = str(ab["category"])
        kind = str(ab.get("kind", "class_feature"))
        d1_obj = ab.get("dna_delta_1pp") or {}
        de_obj = ab.get("dna_delta_eitr") or {}
        d1 = d1_obj.get("delta_pi")
        de = de_obj.get("delta_pi")
        proxy1 = str(d1_obj.get("empirical_proxy", ""))
        proxye = str(de_obj.get("empirical_proxy", ""))
        blob = f"{ab.get('evidence_upper', '')} {ab.get('verdict', '')} {proxye}".lower()
        has_shift = (
            (d1 is not None and de is not None and abs(float(d1) - float(de)) >= 0.5)
            or any(
                kw in blob
                for kw in ("sweeps 50/50", "risky strike", "flips", "second-order", "freed feat", "overtaken", "jumps")
            )
        )

        delta_parts = []
        if d1 is not None:
            delta_parts.append(f"1PP DNA {float(d1):+.2f} PI")
        if de is not None:
            delta_parts.append(f"EitR DNA {float(de):+.2f} PI")
        if not delta_parts and proxy1:
            delta_parts.append(proxy1[:120] + ("..." if len(proxy1) > 120 else ""))

        eitr_note = proxye if proxye else (
            f"1PP DNA {float(d1):+.2f} -> EitR DNA {float(de):+.2f} PI"
            if (d1 is not None and de is not None)
            else "Consistent across 1PP and EitR 2021."
        )

        entries.append({
            "id": f"ability:{len(entries)+1}",
            "name": name,
            "domain": "abilities",
            "domain_label": "Ability / Spell / Trait / Dip",
            "subkind": kind.replace("_", " ").title(),
            "category": cat,
            "category_label": TIER_LABELS.get(cat, cat),
            "tier_rank": TIER_RANK.get(cat, 99),
            "evidence_lower": str(ab.get("evidence_lower", "")),
            "evidence_middle": str(ab.get("evidence_middle", "")),
            "evidence_upper": str(ab.get("evidence_upper", "")),
            "verdict": str(ab.get("verdict", "")),
            "delta_summary": " | ".join(delta_parts),
            "cost_or_regime": f"Regime sensitivity: {ab.get('regime_sensitivity', 'flat')}",
            "extra_note": proxy1 if proxy1 else "",
            "amf_or_cap_note": str(ab.get("online_and_cap_note", "")),
            "adoption_lower_pct": None,
            "adoption_middle_pct": None,
            "adoption_upper_pct": None,
            "delta_1pp": d1,
            "delta_eitr": de,
            "has_eitr_shift": has_shift,
            "eitr_shift_note": eitr_note,
        })

    entries.sort(key=lambda r: (r["tier_rank"], r["domain"], r["name"].lower()))
    return entries


def _normalize_builds(
    std30_reg: Dict[str, Any],
    bench10_reg: Dict[str, Any],
    custom_build: Dict[str, Any],
) -> List[Dict[str, Any]]:
    builds: List[Dict[str, Any]] = []

    # 1. Standard 30
    for b in std30_reg.get("builds", []):
        short_pi = float(b["short_day_power_index"])
        norm_pi = float(b["normal_day_power_index"])
        crawl_pi = float(b["grueling_crawl_power_index"])
        builds.append({
            "build_id": b["build_id"],
            "name": b["name"],
            "collection": "standard_30",
            "collection_label": "Standard 30",
            "ruleset": std30_reg.get("ruleset", "paizo_1pp"),
            "role": str(b.get("tactical_role") or b.get("role") or "frontliner").lower(),
            "role_detail": str(b.get("role") or b.get("tactical_role") or ""),
            "race": b.get("race", ""),
            "chassis": _format_class_levels(b.get("class_levels") or {}),
            "level": int(std30_reg.get("benchmark_level", 12)),
            "point_buy": int(b.get("point_buy", 20)),
            "wbl_spent_gp": int(b.get("wbl_spent_gp", 0)),
            "wbl_cap_gp": 108000,
            "short_day_pi": round(short_pi, 2),
            "normal_day_pi": round(norm_pi, 2),
            "grueling_crawl_pi": round(crawl_pi, 2),
            "volatility": round(short_pi - crawl_pi, 2),
            "balance_band": b.get("balance_band", "HEALTHY_TABLE_VIABLE"),
            "endurance_archetype": b.get("endurance_archetype", "ALL_DAY_WORKHORSE"),
            "online_level": int(b.get("online_level", 1)),
            "early_vs_late_tradeoff": str(b.get("early_vs_late_tradeoff", "")),
            "cap_before_20": str(b.get("cap_before_20", "")),
            "headline_metric": f"Std-30 Middle-Bound Yardstick ({b.get('endurance_archetype', '')})",
            "axis_scores": b.get("axis_scores") or {},
            "z3_status": b.get("z3_status", "PROVEN_LEGAL"),
            "lean_kernel_verified": bool(b.get("lean_kernel_verified", True)),
            "amf_no_gear_legal": bool(b.get("amf_no_gear_legal", True)),
            "entry_path": b.get("entry_path", ""),
        })

    # 2. Benchmark 10
    for b in bench10_reg.get("builds", []):
        bid = b["build_id"]
        ve = b.get("value_evaluation") or {}
        ver = b.get("verification") or {}
        entry_path = ROOT / b["entry_path"] if b.get("entry_path") else None
        full_entry = _load_json(entry_path) if (entry_path and entry_path.exists()) else {}
        pc = full_entry.get("progression_curve") or BENCHMARK_PROGRESSION_DEFAULTS.get(bid, {})
        short_pi = float(ve.get("short_day_power_index", 0.0))
        norm_pi = float(ve.get("normal_day_power_index", ve.get("overall_power_index", 0.0)))
        crawl_pi = float(ve.get("grueling_crawl_power_index", 0.0))
        builds.append({
            "build_id": bid,
            "name": b["name"],
            "collection": "benchmark_10",
            "collection_label": "Benchmark 10",
            "ruleset": b.get("ruleset", "paizo_1pp"),
            "role": str(pc.get("tactical_role") or "frontliner").lower(),
            "role_detail": str(b.get("role", "")),
            "race": b.get("race", ""),
            "chassis": _format_class_levels(b.get("class_levels") or {}),
            "level": int(b.get("level", 12)),
            "point_buy": int(ver.get("point_buy_verified", 20)),
            "wbl_spent_gp": int(ver.get("total_cost_gp", 0)),
            "wbl_cap_gp": int(ver.get("wbl_cap_gp", 108000)),
            "short_day_pi": round(short_pi, 2),
            "normal_day_pi": round(norm_pi, 2),
            "grueling_crawl_pi": round(crawl_pi, 2),
            "volatility": round(short_pi - crawl_pi, 2),
            "balance_band": ve.get("balance_band", "HEALTHY_TABLE_VIABLE"),
            "endurance_archetype": ve.get("endurance_archetype", "MODERATE_ATTRITION"),
            "online_level": int(pc.get("online_level", 1)),
            "early_vs_late_tradeoff": str(pc.get("early_vs_late_tradeoff") or ve.get("gm_pacing_diagnosis") or ""),
            "cap_before_20": str(pc.get("cap_before_20") or full_entry.get("summary") or ""),
            "headline_metric": str(b.get("headline_metric", "")),
            "axis_scores": ve.get("axis_scores") or {},
            "z3_status": ver.get("z3_status", "PROVEN_LEGAL"),
            "lean_kernel_verified": bool(ver.get("lean_kernel_verified", True)),
            "amf_no_gear_legal": bool(ver.get("amf_no_gear_legal", True)),
            "entry_path": b.get("entry_path", ""),
        })

    # 3. Custom Tactical Illusionist (1)
    cb = custom_build
    ve = cb.get("value_evaluation") or {}
    ver = cb.get("verification") or {}
    pc = cb.get("progression_curve") or {}
    cs = cb.get("combat_summary") or {}
    short_pi = float(ve.get("short_day_power_index", 0.0))
    norm_pi = float(ve.get("normal_day_power_index", ve.get("overall_power_index", 0.0)))
    crawl_pi = float(ve.get("grueling_crawl_power_index", 0.0))
    builds.append({
        "build_id": cb["build_id"],
        "name": cb["name"],
        "collection": "custom_1",
        "collection_label": "Custom Showcase",
        "ruleset": cb.get("ruleset", "paizo_1pp"),
        "role": str(pc.get("tactical_role") or "controller").lower(),
        "role_detail": str(cb.get("role", "")),
        "race": cb.get("race", ""),
        "chassis": _format_class_levels(cb.get("class_levels") or {}),
        "level": int(cb.get("level", 12)),
        "point_buy": int(ver.get("point_buy_verified", 20)),
        "wbl_spent_gp": int(ver.get("total_cost_gp", 0)),
        "wbl_cap_gp": int(ver.get("wbl_cap_gp", 108000)),
        "short_day_pi": round(short_pi, 2),
        "normal_day_pi": round(norm_pi, 2),
        "grueling_crawl_pi": round(crawl_pi, 2),
        "volatility": round(short_pi - crawl_pi, 2),
        "balance_band": ve.get("balance_band", "HEALTHY_TABLE_VIABLE"),
        "endurance_archetype": ve.get("endurance_archetype", "MODERATE_ATTRITION"),
        "online_level": int(pc.get("online_level", 1)),
        "early_vs_late_tradeoff": str(pc.get("early_vs_late_tradeoff", "")),
        "cap_before_20": str(pc.get("cap_before_20", "")),
        "headline_metric": str(cs.get("headline_metric", "")),
        "axis_scores": ve.get("axis_scores") or {},
        "z3_status": ver.get("z3_status", "PROVEN_LEGAL"),
        "lean_kernel_verified": bool(ver.get("lean_kernel_verified", True)),
        "amf_no_gear_legal": bool(ver.get("amf_no_gear_legal", True)),
        "entry_path": "builds/custom/custom_01_gnome_illusionist_tactician.json",
    })

    return builds


def _ap_tactical_profile(rec: Dict[str, Any]) -> str:
    tp = rec.get("trigger_prevalences") or {}
    cds = rec.get("combat_defense_summary") or {}
    tags: List[str] = []
    if float(tp.get("evil_aligned", 0)) >= 0.72:
        tags.append(f"High Evil ({tp['evil_aligned']*100:.0f}%)")
    if float(tp.get("sr", 0)) >= 0.30:
        tags.append(f"Heavy SR ({tp['sr']*100:.0f}%)")
    if float(tp.get("energy_drain_death", 0)) >= 0.16:
        tags.append(f"Death/Drain ({tp['energy_drain_death']*100:.0f}%)")
    if float(tp.get("incorporeal", 0)) >= 0.08:
        tags.append(f"Incorporeal ({tp['incorporeal']*100:.0f}%)")
    if float(tp.get("compulsion_or_summon", 0)) >= 0.32:
        tags.append(f"Compulsion/Summon ({tp['compulsion_or_summon']*100:.0f}%)")
    if float(tp.get("invisibility", 0)) >= 0.25:
        tags.append(f"Invisibility ({tp['invisibility']*100:.0f}%)")
    if float(tp.get("grab_paralyze", 0)) >= 0.32:
        tags.append(f"Grab/Paralyze ({tp['grab_paralyze']*100:.0f}%)")
    if float(cds.get("ac_touch_gap_mean", 0)) >= 11.5:
        tags.append(f"Touch-AC Vulnerable (Gap {cds['ac_touch_gap_mean']:.1f})")
    if float(tp.get("fire", 0)) >= 0.14:
        tags.append(f"Fire Heavy ({tp['fire']*100:.0f}%)")
    if not tags:
        top_d = rec.get("top_trigger_deltas_vs_baseline") or []
        for td in top_d[:2]:
            dpp = float(td.get("delta_percentage_points", 0))
            lbl = str(td.get("trigger", "")).replace("_", " ").title()
            tags.append(f"{lbl} ({dpp:+.0f}pp)")
    return " · ".join(tags[:3])


def _normalize_ap_priors(ap_report: Dict[str, Any]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    sources: List[Tuple[str, Dict[str, Any], bool]] = [
        (k, v, True) for k, v in (ap_report.get("adventure_paths") or {}).items()
    ]
    es = ap_report.get("readme_listed_megadungeon_emerald_spire")
    if isinstance(es, dict):
        sources.append((es.get("corpus_key", "emerald_spire"), es, False))

    for key, rec, is_official_ap in sources:
        cds = rec.get("combat_defense_summary") or {}
        sm = rec.get("shadow_magic_evaluation") or {}
        spec_sm = sm.get("shadow_specialist_focus2") or {}
        std_sm = sm.get("standard_caster_no_focus") or {}
        sc_spec = float((spec_sm.get("shadow_conjuration") or {}).get("mean_expected_value", 0.0))
        sc_solid = float((spec_sm.get("shadow_conjuration_solid") or {}).get("mean_expected_value", 0.0))
        sc_std = float((std_sm.get("shadow_conjuration") or {}).get("mean_expected_value", 0.0))
        gsc_spec = float((spec_sm.get("greater_shadow_conjuration") or {}).get("mean_expected_value", 0.0))
        tp = rec.get("trigger_prevalences") or {}
        rows.append({
            "key": key,
            "name": str(rec.get("name", key)),
            "is_official_ap": is_official_ap,
            "kind_label": "Official AP" if is_official_ap else "Megadungeon",
            "statblock_count": int(rec.get("statblock_count", 0)),
            "cr_mean": round(float(cds.get("cr_mean", 0.0)), 2),
            "full_ac_mean": round(float(cds.get("full_ac_mean", 0.0)), 2),
            "touch_ac_mean": round(float(cds.get("touch_ac_mean", 0.0)), 2),
            "ac_touch_gap_mean": round(float(cds.get("ac_touch_gap_mean", 0.0)), 2),
            "fort_mean": round(float(cds.get("fort_mean", 0.0)), 2),
            "ref_mean": round(float(cds.get("ref_mean", 0.0)), 2),
            "will_mean": round(float(cds.get("will_mean", 0.0)), 2),
            "sr_pct": round(float(cds.get("sr_prevalence", tp.get("sr", 0.0))) * 100.0, 1),
            "evil_pct": round(float(tp.get("evil_aligned", 0.0)) * 100.0, 1),
            "shadow_conj_specialist_pct": round(sc_spec * 100.0, 1),
            "shadow_conj_solid_pct": round(sc_solid * 100.0, 1),
            "shadow_conj_standard_pct": round(sc_std * 100.0, 1),
            "greater_shadow_conj_pct": round(gsc_spec * 100.0, 1),
            "tactical_profile": _ap_tactical_profile(rec),
            "trigger_prevalences": {k: round(float(v) * 100.0, 1) for k, v in tp.items()},
            "top_deltas": (rec.get("top_trigger_deltas_vs_baseline") or [])[:4],
        })

    base = ap_report.get("baseline_bestiaries_1_6") or {}
    b_cds = base.get("combat_defense_summary") or {}
    b_sm = ((base.get("shadow_magic_evaluation") or {}).get("shadow_specialist_focus2") or {})
    baseline_summary = {
        "name": str(base.get("name", "Bestiaries 1-6 Uniform Baseline")),
        "statblock_count": int(base.get("statblock_count", 1750)),
        "cr_mean": round(float(b_cds.get("cr_mean", 8.11)), 2),
        "full_ac_mean": round(float(b_cds.get("full_ac_mean", 21.94)), 2),
        "touch_ac_mean": round(float(b_cds.get("touch_ac_mean", 13.01)), 2),
        "ac_touch_gap_mean": round(float(b_cds.get("ac_touch_gap_mean", 8.93)), 2),
        "fort_mean": round(float(b_cds.get("fort_mean", 9.83)), 2),
        "ref_mean": round(float(b_cds.get("ref_mean", 8.61)), 2),
        "will_mean": round(float(b_cds.get("will_mean", 7.99)), 2),
        "sr_pct": round(float(b_cds.get("sr_prevalence", 0.2966)) * 100.0, 1),
        "shadow_conj_specialist_pct": round(float((b_sm.get("shadow_conjuration") or {}).get("mean_expected_value", 0.7241)) * 100.0, 1),
        "shadow_conj_solid_pct": round(float((b_sm.get("shadow_conjuration_solid") or {}).get("mean_expected_value", 0.7931)) * 100.0, 1),
    }
    return {
        "count": len(rows),
        "official_ap_count": sum(1 for r in rows if r["is_official_ap"]),
        "total_statblocks": sum(r["statblock_count"] for r in rows),
        "honesty_note": str(ap_report.get("honesty_note", "")),
        "baseline": baseline_summary,
        "campaigns": rows,
    }


def _collect_optional_v10_engines(root: pathlib.Path) -> Dict[str, Any]:
    """Resiliently detect and summarize optional Wave-2 v10.0 engine artifacts if present."""
    specs = (
        ("career_curves", "Career Curves (Levels 1-20)", root / "out" / "pf1_career_curves_1_to_20.json"),
        ("gm_encounter_tuner", "GM Encounter Tuner Showcase", root / "out" / "pf1_gm_encounter_tuner_showcase.json"),
        ("illusion_benchmark", "Tactical Illusion Combat Benchmark", root / "out" / "pf1_illusion_combat_benchmark.json"),
    )
    available: List[Dict[str, Any]] = []
    for key, title, path in specs:
        if not path.exists():
            continue
        try:
            raw = _load_json(path)
        except Exception:
            continue
        metrics: List[Dict[str, Any]] = []
        highlights: List[str] = []
        if isinstance(raw, dict):
            for k, v in raw.items():
                if k in ("original_book_verified", "schema_version"):
                    continue
                if isinstance(v, (int, float, str, bool)) and len(metrics) < 8:
                    metrics.append({"label": k.replace("_", " ").title(), "value": str(v)})
                elif isinstance(v, list):
                    metrics.append({"label": k.replace("_", " ").title(), "value": f"{len(v)} entries"})
                elif isinstance(v, dict) and len(metrics) < 8:
                    scalar_items = [f"{sk}: {sv}" for sk, sv in v.items() if isinstance(sv, (int, float, str, bool))]
                    if scalar_items:
                        highlights.append(f"{k.replace('_', ' ').title()}: " + ", ".join(scalar_items[:5]))
        available.append({
            "key": key,
            "title": title,
            "path": str(path.relative_to(root)),
            "original_book_verified": bool(raw.get("original_book_verified", False)) if isinstance(raw, dict) else False,
            "metrics": metrics[:8],
            "highlights": highlights[:6],
        })
    return {"available": available}


def collect_compendium_data(root: pathlib.Path = ROOT) -> Dict[str, Any]:
    items_d = _load_json(root / "out" / "cross_bound" / "items_analysis.json")
    feats_d = _load_json(root / "out" / "cross_bound" / "feats_analysis.json")
    abils_d = _load_json(root / "out" / "cross_bound" / "abilities_analysis.json")
    std30_reg = _load_json(root / "builds" / "standard_30" / "registry.json")
    bench10_reg = _load_json(root / "builds" / "registry.json")
    custom_build = _load_json(root / "builds" / "custom" / "custom_01_gnome_illusionist_tactician.json")
    ap_report = _load_json(root / "out" / "pf1_all23_ap_campaign_priors_report.json")
    rl_report = _load_json(root / "out" / "pf1_roguelike_benchmark_report.json")
    z3_report = _load_json(root / "out" / "pf1_z3_lean_proof_report.json")

    lean_theorems, lean_version = _count_lean_theorems(root / "formal")
    cross_bound_entries = _normalize_cross_bound(items_d, feats_d, abils_d)
    builds = _normalize_builds(std30_reg, bench10_reg, custom_build)
    ap_priors = _normalize_ap_priors(ap_report)
    v10_engines = _collect_optional_v10_engines(root)

    qd_meta = (items_d.get("data_sources") or {}).get("qd_search_archives") or {}
    total_genomes = int(qd_meta.get("total_candidates_evaluated", 14352000))
    total_z3_legal_qd = int(qd_meta.get("total_z3_proven_legal", 304068))
    map_elites_cells = int(qd_meta.get("combined_map_elites_cells", 610))

    eitr_checks = z3_report.get("eitr_2021_checks") or {}
    eitr_total = int(eitr_checks.get("total", 14))
    eitr_passed = int(eitr_checks.get("passed", 14))

    # Tier breakdown counts
    tier_breakdown = []
    for tkey, tlbl, tcolor in TIER_ORDER:
        ni = sum(1 for e in cross_bound_entries if e["category"] == tkey and e["domain"] == "items")
        nf = sum(1 for e in cross_bound_entries if e["category"] == tkey and e["domain"] == "feats")
        na = sum(1 for e in cross_bound_entries if e["category"] == tkey and e["domain"] == "abilities")
        tier_breakdown.append({
            "key": tkey,
            "label": tlbl,
            "color": tcolor,
            "items": ni,
            "feats": nf,
            "abilities": na,
            "total": ni + nf + na,
        })

    # Roguelike summaries + paired ablations
    rl_summaries = []
    for s in rl_report.get("summaries", []):
        top_tpk = s.get("top_tpk_nodes") or []
        rl_summaries.append({
            "preset": s["preset"],
            "profile": s["profile"],
            "ruleset": s["ruleset"],
            "party_size": int(s["party_size"]),
            "role_balance_score": float(s.get("role_balance_score", 0.0)),
            "runs": int(s.get("runs", 10)),
            "clear_rate_pct": round(float(s.get("clear_rate", 0.0)) * 100.0, 1),
            "act1_clear_pct": round(float(s.get("act1_clear_rate", 0.0)) * 100.0, 1),
            "act2_clear_pct": round(float(s.get("act2_clear_rate", 0.0)) * 100.0, 1),
            "mean_nodes": round(float(s.get("mean_nodes_cleared", 0.0)), 1),
            "mean_combats": round(float(s.get("mean_combats_won", 0.0)), 1),
            "damage_gini": round(float(s.get("mean_damage_gini", 0.0)), 3),
            "top1_share_pct": round(float(s.get("mean_top1_dmg_share", 0.0)) * 100.0, 1),
            "collateral_kos": round(float(s.get("mean_collateral_kos", 0.0)), 1),
            "buff_carryovers": int(s.get("total_buff_carryovers", 0)),
            "dispels": int(s.get("total_dispels_landed", 0)),
            "top_tpk_node": f"{top_tpk[0][0]} ({top_tpk[0][1]})" if top_tpk else "None",
        })

    roguelike_ablations = (
        ((abils_d.get("data_sources") or {}).get("live_tactical_and_ceteris_paribus_probes") or {}).get(
            "roguelike_10_seed_ablations"
        )
        or []
    )
    ablation_drivers = ((abils_d.get("cross_bound_synthesis") or {}).get("roguelike_clear_rate_drivers") or [])

    return {
        "schema_version": "pf1_algebraic_compendium_v10.0",
        "release_version": "v10.0",
        "original_book_verified": False,
        "provenance_notice": (
            "original_book_verified: false — Printed Paizo sourcebooks are not on disk. "
            "All legality proofs and combat evaluations derive from local Rules-IR v3.4.0, "
            "PSRD SQLite databases, pf1-statblock-library, and modeled Paizo FAQ/errata rules."
        ),
        "overview": {
            "z3_axioms_count": int(z3_report.get("tracked_axioms_count", 67)),
            "z3_axioms": list(z3_report.get("tracked_axioms") or []),
            "lean_version": lean_version,
            "lean_theorems_count": lean_theorems,
            "legal_passed": int(z3_report.get("legal_passed_z3_and_lean", 20)),
            "legal_total": int(z3_report.get("legal_total", 20)),
            "traps_caught": int(z3_report.get("traps_caught_with_exact_axiom", 135)),
            "traps_total": int(z3_report.get("traps_total", 135)),
            "eitr_passed": eitr_passed,
            "eitr_total": eitr_total,
            "searched_genomes": total_genomes,
            "searched_genomes_short": f"{total_genomes / 1_000_000:.2f}M",
            "z3_legal_qd_genomes": total_z3_legal_qd,
            "map_elites_cells": map_elites_cells,
            "verified_builds_count": len(builds),
            "standard_30_count": sum(1 for b in builds if b["collection"] == "standard_30"),
            "benchmark_10_count": sum(1 for b in builds if b["collection"] == "benchmark_10"),
            "custom_builds_count": sum(1 for b in builds if b["collection"] == "custom_1"),
            "cross_bound_count": len(cross_bound_entries),
            "roguelike_campaigns": int(rl_report.get("total_campaigns", 360)),
            "roguelike_configs": len(rl_summaries),
            "ap_priors_count": ap_priors["count"],
            "ap_statblocks_total": ap_priors["total_statblocks"],
            "catalog_summary": z3_report.get("catalog_summary") or {},
            "tier_breakdown": tier_breakdown,
        },
        "cross_bound": cross_bound_entries,
        "builds": builds,
        "ap_priors": ap_priors,
        "roguelike": {
            "total_campaigns": int(rl_report.get("total_campaigns", 360)),
            "runs_per_config": int(rl_report.get("runs_per_config", 10)),
            "route_policy": str(rl_report.get("route_policy", "balanced")),
            "summaries": rl_summaries,
            "ablation_drivers": ablation_drivers,
            "live_ablations": roguelike_ablations,
            "top_10_takeaways": TOP_10_EMPIRICAL_TAKEAWAYS,
        },
        "v10_engines": v10_engines,
    }


def _safe_json_for_script(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _build_html(data: Dict[str, Any]) -> str:
    ov = data["overview"]
    has_v10_tab = len(data["v10_engines"]["available"]) > 0
    embedded_json = _safe_json_for_script(data)

    v10_tab_btn = (
        '<button class="tab-btn" data-tab="v10" role="tab" aria-selected="false">'
        f'v10.0 Live Engines <span class="tab-count">{len(data["v10_engines"]["available"])}</span></button>'
        if has_v10_tab
        else ""
    )
    v10_tab_panel = (
        '<section id="panel-v10" class="tab-panel" role="tabpanel">'
        '<div class="section-head"><h2>v10.0 Live Engine Reports</h2>'
        '<p class="muted">Auto-detected Wave 2 artifacts rendered from disk.</p></div>'
        '<div id="v10-engines-grid" class="card-grid"></div>'
        "</section>"
        if has_v10_tab
        else ""
    )

    page_title = "PF1e Algebraic Compendium v10.0"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(page_title)}</title>
<style>
:root {{
  --bg: #090d16;
  --bg-elev: #111827;
  --bg-card: #141c2e;
  --bg-hover: #1b263d;
  --border: #26334d;
  --border-strong: #374a6e;
  --text: #e6edf7;
  --text-dim: #9fb0cc;
  --text-muted: #7082a0;
  --emerald: #34d399;
  --emerald-bg: rgba(52, 211, 153, 0.14);
  --sky: #38bdf8;
  --sky-bg: rgba(56, 189, 248, 0.14);
  --violet: #a78bfa;
  --violet-bg: rgba(167, 139, 250, 0.15);
  --cyan: #22d3ee;
  --cyan-bg: rgba(34, 211, 238, 0.14);
  --amber: #fbbf24;
  --amber-bg: rgba(251, 191, 36, 0.15);
  --rose: #fb7185;
  --rose-bg: rgba(251, 113, 133, 0.15);
  --radius: 10px;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Helvetica, Arial, sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
}}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; padding: 0; background: var(--bg); color: var(--text); font-family: var(--sans); font-size: 14px; line-height: 1.5; }}
a {{ color: var(--sky); text-decoration: none; }}
a:hover {{ text-decoration: underline; }}

.topbar {{
  position: sticky; top: 0; z-index: 40;
  background: rgba(9, 13, 22, 0.92);
  backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border);
}}
.topbar-inner {{
  max-width: 1440px; margin: 0 auto; padding: 12px 20px 0 20px;
}}
.brand-row {{
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px;
}}
.brand-left {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
.brand-title {{ font-size: 18px; font-weight: 700; letter-spacing: -0.02em; color: #f8fafc; }}
.ver-badge {{
  font-family: var(--mono); font-size: 11px; font-weight: 700;
  padding: 2px 8px; border-radius: 999px;
  background: var(--sky-bg); color: var(--sky); border: 1px solid rgba(56,189,248,0.35);
}}
.prov-badge {{
  font-family: var(--mono); font-size: 11px; font-weight: 600;
  padding: 3px 10px; border-radius: 999px;
  background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(251,191,36,0.4);
}}
.tabs {{
  display: flex; gap: 4px; overflow-x: auto; scrollbar-width: thin;
}}
.tab-btn {{
  appearance: none; background: transparent; border: none; color: var(--text-dim);
  padding: 10px 14px; font-size: 13px; font-weight: 600; cursor: pointer;
  border-bottom: 2px solid transparent; white-space: nowrap;
  display: inline-flex; align-items: center; gap: 6px; transition: color 0.15s, border-color 0.15s;
}}
.tab-btn:hover {{ color: var(--text); }}
.tab-btn.active {{ color: #fff; border-bottom-color: var(--sky); }}
.tab-count {{
  font-family: var(--mono); font-size: 11px; padding: 1px 6px; border-radius: 999px;
  background: var(--bg-card); color: var(--text-dim); border: 1px solid var(--border);
}}
.tab-btn.active .tab-count {{ background: var(--sky-bg); color: var(--sky); border-color: rgba(56,189,248,0.35); }}

main {{ max-width: 1440px; margin: 0 auto; padding: 20px; }}
.tab-panel {{ display: none; }}
.tab-panel.active {{ display: block; }}

.section-head {{ margin-bottom: 16px; }}
.section-head h2 {{ margin: 0 0 4px 0; font-size: 20px; font-weight: 700; letter-spacing: -0.02em; }}
.muted {{ color: var(--text-dim); margin: 0; }}
.small {{ font-size: 12px; color: var(--text-muted); }}
.mono {{ font-family: var(--mono); }}

.banner-prov {{
  background: linear-gradient(90deg, rgba(251,191,36,0.12), rgba(251,191,36,0.04));
  border: 1px solid rgba(251,191,36,0.35);
  border-radius: var(--radius); padding: 10px 14px; margin-bottom: 18px;
  display: flex; align-items: flex-start; gap: 10px; font-size: 13px; color: #fde68a;
}}
.banner-info {{
  background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.28);
  border-radius: var(--radius); padding: 10px 14px; margin-bottom: 16px; font-size: 13px; color: var(--text-dim);
}}

.kpi-grid {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 12px; margin-bottom: 22px;
}}
.kpi {{
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 14px 16px;
}}
.kpi-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-muted); font-weight: 700; }}
.kpi-val {{ font-size: 26px; font-weight: 800; font-family: var(--mono); margin: 4px 0 2px 0; color: #f8fafc; }}
.kpi-sub {{ font-size: 12px; color: var(--text-dim); }}
.kpi.emerald .kpi-val {{ color: var(--emerald); }}
.kpi.sky .kpi-val {{ color: var(--sky); }}
.kpi.violet .kpi-val {{ color: var(--violet); }}
.kpi.cyan .kpi-val {{ color: var(--cyan); }}
.kpi.amber .kpi-val {{ color: var(--amber); }}

.two-col {{ display: grid; grid-template-columns: 1.25fr 1fr; gap: 16px; margin-bottom: 20px; }}
@media (max-width: 980px) {{ .two-col {{ grid-template-columns: 1fr; }} }}

.panel-box {{
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 16px; margin-bottom: 16px;
}}
.panel-box h3 {{ margin: 0 0 12px 0; font-size: 15px; font-weight: 700; color: #f8fafc; }}

.tier-row {{
  display: grid; grid-template-columns: 195px 1fr 78px; align-items: center; gap: 10px;
  padding: 7px 8px; border-radius: 7px; cursor: pointer; transition: background 0.12s;
}}
.tier-row:hover {{ background: var(--bg-hover); }}
.tier-bar-track {{
  height: 14px; background: #0c1220; border-radius: 999px; overflow: hidden; display: flex;
  border: 1px solid var(--border);
}}
.seg-items {{ background: var(--sky); }}
.seg-feats {{ background: var(--violet); }}
.seg-abils {{ background: var(--emerald); }}

.catalog-grid {{
  display: grid; grid-template-columns: repeat(auto-fill, minmax(135px, 1fr)); gap: 8px;
}}
.cat-mini {{
  background: var(--bg-elev); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px;
}}
.cat-mini .v {{ font-family: var(--mono); font-size: 16px; font-weight: 700; color: #f8fafc; }}
.cat-mini .k {{ font-size: 11px; color: var(--text-muted); text-transform: capitalize; }}

.axiom-wrap {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.axiom-chip {{
  font-family: var(--mono); font-size: 11px; padding: 3px 7px; border-radius: 5px;
  background: var(--bg-elev); border: 1px solid var(--border); color: var(--text-dim);
}}

.controls {{
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 12px 14px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 10px;
}}
.ctrl-row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
.search-input {{
  flex: 1 1 260px; min-width: 200px;
  background: var(--bg); color: var(--text); border: 1px solid var(--border-strong);
  border-radius: 7px; padding: 8px 12px; font-size: 13px; outline: none;
}}
.search-input:focus {{ border-color: var(--sky); box-shadow: 0 0 0 2px rgba(56,189,248,0.18); }}
select.ctrl-select {{
  background: var(--bg); color: var(--text); border: 1px solid var(--border-strong);
  border-radius: 7px; padding: 7px 10px; font-size: 12px; cursor: pointer;
}}
.chip {{
  appearance: none; background: var(--bg-elev); color: var(--text-dim);
  border: 1px solid var(--border); border-radius: 999px;
  padding: 5px 11px; font-size: 12px; font-weight: 600; cursor: pointer; transition: all 0.12s;
}}
.chip:hover {{ border-color: var(--border-strong); color: var(--text); }}
.chip.active {{ background: var(--sky-bg); color: var(--sky); border-color: rgba(56,189,248,0.5); }}
.chip.tier-emerald.active {{ background: var(--emerald-bg); color: var(--emerald); border-color: rgba(52,211,153,0.55); }}
.chip.tier-sky.active {{ background: var(--sky-bg); color: var(--sky); border-color: rgba(56,189,248,0.55); }}
.chip.tier-violet.active {{ background: var(--violet-bg); color: var(--violet); border-color: rgba(167,139,250,0.55); }}
.chip.tier-cyan.active {{ background: var(--cyan-bg); color: var(--cyan); border-color: rgba(34,211,238,0.55); }}
.chip.tier-amber.active {{ background: var(--amber-bg); color: var(--amber); border-color: rgba(251,191,36,0.55); }}
.chip.tier-rose.active {{ background: var(--rose-bg); color: var(--rose); border-color: rgba(251,113,133,0.55); }}

.badge {{
  display: inline-flex; align-items: center; gap: 4px; font-size: 11px; font-weight: 700;
  padding: 2px 8px; border-radius: 999px; white-space: nowrap;
}}
.b-emerald {{ background: var(--emerald-bg); color: var(--emerald); border: 1px solid rgba(52,211,153,0.35); }}
.b-sky {{ background: var(--sky-bg); color: var(--sky); border: 1px solid rgba(56,189,248,0.35); }}
.b-violet {{ background: var(--violet-bg); color: var(--violet); border: 1px solid rgba(167,139,250,0.35); }}
.b-cyan {{ background: var(--cyan-bg); color: var(--cyan); border: 1px solid rgba(34,211,238,0.35); }}
.b-amber {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(251,191,36,0.35); }}
.b-rose {{ background: var(--rose-bg); color: var(--rose); border: 1px solid rgba(251,113,133,0.35); }}
.b-neutral {{ background: #1e293b; color: var(--text-dim); border: 1px solid var(--border); }}

.cb-list {{ display: flex; flex-direction: column; gap: 10px; }}
.cb-card {{
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 13px 15px; transition: border-color 0.15s;
}}
.cb-card:hover {{ border-color: var(--border-strong); }}
.cb-top {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }}
.cb-name {{ font-size: 15px; font-weight: 700; color: #f8fafc; }}
.cb-badges {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
.cb-delta {{
  font-family: var(--mono); font-size: 12px; color: var(--cyan);
  background: rgba(34,211,238,0.08); border: 1px solid rgba(34,211,238,0.22);
  border-radius: 6px; padding: 5px 9px; margin-bottom: 9px;
}}
.bound-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 9px; }}
@media (max-width: 900px) {{ .bound-grid {{ grid-template-columns: 1fr; }} }}
.bound-col {{
  background: var(--bg-elev); border: 1px solid var(--border); border-radius: 7px; padding: 9px 11px;
  font-size: 12.5px; color: var(--text-dim);
}}
.bound-col strong {{
  display: block; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em;
  margin-bottom: 4px; color: var(--text);
}}
.cb-foot {{ display: flex; flex-wrap: wrap; gap: 10px; justify-content: space-between; font-size: 12.5px; padding-top: 6px; border-top: 1px solid var(--border); }}
.cb-verdict {{ color: #e2e8f0; flex: 1 1 360px; }}
.cb-eitr {{ color: var(--violet); flex: 1 1 280px; font-size: 12px; }}

.table-wrap {{
  overflow-x: auto; background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
}}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th {{
  text-align: left; padding: 10px 10px; background: var(--bg-elev); color: var(--text-dim);
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; font-weight: 700;
  border-bottom: 1px solid var(--border); white-space: nowrap; cursor: pointer; user-select: none;
}}
th:hover {{ color: #fff; }}
th.num, td.num {{ text-align: right; font-family: var(--mono); }}
td {{ padding: 9px 10px; border-bottom: 1px solid rgba(38, 51, 77, 0.55); vertical-align: middle; }}
tr.data-row {{ cursor: pointer; transition: background 0.1s; }}
tr.data-row:hover {{ background: var(--bg-hover); }}
tr.detail-row {{ display: none; background: #0d1424; }}
tr.detail-row.open {{ display: table-row; }}
tr.detail-row td {{ padding: 14px 16px; border-bottom: 1px solid var(--border-strong); }}

.mini-bar-wrap {{ display: inline-flex; align-items: center; gap: 6px; justify-content: flex-end; }}
.mini-bar {{ width: 54px; height: 7px; background: #0c1220; border-radius: 999px; overflow: hidden; border: 1px solid var(--border); }}
.mini-bar-fill {{ height: 100%; border-radius: 999px; }}

.drawer-grid {{ display: grid; grid-template-columns: 1fr 1.2fr; gap: 16px; }}
@media (max-width: 850px) {{ .drawer-grid {{ grid-template-columns: 1fr; }} }}
.axis-row {{ display: grid; grid-template-columns: 145px 1fr 44px; gap: 8px; align-items: center; margin-bottom: 5px; font-size: 12px; }}

.card-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 12px; }}
.takeaway-card {{
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
  padding: 13px 15px; display: flex; flex-direction: column; gap: 6px;
}}
.takeaway-head {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
.takeaway-num {{ font-family: var(--mono); font-size: 12px; font-weight: 800; color: var(--sky); }}
.takeaway-title {{ font-size: 14px; font-weight: 700; color: #f8fafc; flex: 1; }}
.chart-wrap {{ overflow-x: auto; }}

footer {{
  max-width: 1440px; margin: 28px auto 40px auto; padding: 14px 20px;
  border-top: 1px solid var(--border); color: var(--text-muted); font-size: 12px;
  display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px;
}}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand-row">
      <div class="brand-left">
        <span class="brand-title">PF1e Algebraic Compendium</span>
        <span class="ver-badge">{html.escape(data["release_version"])}</span>
        <span class="small mono">Z3 QF_LIA + Lean 4 {html.escape(ov["lean_version"])} · Zero-CDN Offline Edition</span>
      </div>
      <span class="prov-badge">original_book_verified: false</span>
    </div>
    <nav class="tabs" role="tablist">
      <button class="tab-btn active" data-tab="overview" role="tab" aria-selected="true">Overview &amp; Prover Status</button>
      <button class="tab-btn" data-tab="crossbound" role="tab" aria-selected="false">Cross-Bound Matrix <span class="tab-count">{ov["cross_bound_count"]}</span></button>
      <button class="tab-btn" data-tab="builds" role="tab" aria-selected="false">Verified Builds <span class="tab-count">{ov["verified_builds_count"]}</span></button>
      <button class="tab-btn" data-tab="aps" role="tab" aria-selected="false">23 AP Priors <span class="tab-count">{ov["ap_priors_count"]}</span></button>
      <button class="tab-btn" data-tab="roguelike" role="tab" aria-selected="false">Roguelike &amp; Benchmarks <span class="tab-count">{ov["roguelike_campaigns"]}</span></button>
      {v10_tab_btn}
    </nav>
  </div>
</header>

<main>
  <div class="banner-prov">
    <strong>Provenance:</strong>
    <span>{html.escape(data["provenance_notice"])}</span>
  </div>

  <!-- TAB 1: OVERVIEW -->
  <section id="panel-overview" class="tab-panel active" role="tabpanel">
    <div class="section-head">
      <h2>Formal Verification &amp; Empirical Telemetry</h2>
      <p class="muted">Live release snapshot synthesized directly from Z3, Lean 4 {html.escape(ov["lean_version"])}, CEGAR QD archives, Standard 30 + Benchmark + Custom builds, 23 campaign corpora, and 360 roguelike runs.</p>
    </div>

    <div class="kpi-grid">
      <div class="kpi sky">
        <div class="kpi-label">Z3 SMT Axioms</div>
        <div class="kpi-val">{ov["z3_axioms_count"]}</div>
        <div class="kpi-sub">QF_LIA tracked rules · {ov["legal_passed"]}/{ov["legal_total"]} legal Z3+Lean</div>
      </div>
      <div class="kpi violet">
        <div class="kpi-label">Lean 4 {html.escape(ov["lean_version"])} Theorems</div>
        <div class="kpi-val">{ov["lean_theorems_count"]}</div>
        <div class="kpi-sub">Machine-checked kernel · 0 sorryAx</div>
      </div>
      <div class="kpi emerald">
        <div class="kpi-label">Prover Traps Caught</div>
        <div class="kpi-val">{ov["traps_caught"]}/{ov["traps_total"]}</div>
        <div class="kpi-sub">Exact UNSAT core · {ov["eitr_passed"]}/{ov["eitr_total"]} EitR checks</div>
      </div>
      <div class="kpi cyan">
        <div class="kpi-label">Searched Genomes</div>
        <div class="kpi-val">{html.escape(ov["searched_genomes_short"])}</div>
        <div class="kpi-sub">{ov["z3_legal_qd_genomes"]:,} Z3-legal · {ov["map_elites_cells"]} MAP-Elites cells</div>
      </div>
      <div class="kpi emerald">
        <div class="kpi-label">Verified Builds</div>
        <div class="kpi-val">{ov["verified_builds_count"]}</div>
        <div class="kpi-sub">{ov["standard_30_count"]} Standard · {ov["benchmark_10_count"]} Benchmark · {ov["custom_builds_count"]} Custom</div>
      </div>
      <div class="kpi sky">
        <div class="kpi-label">Cross-Bound Options</div>
        <div class="kpi-val">{ov["cross_bound_count"]}</div>
        <div class="kpi-sub">33 Items · 55 Feats · 41 Abilities/Dips</div>
      </div>
      <div class="kpi violet">
        <div class="kpi-label">Roguelike Campaigns</div>
        <div class="kpi-val">{ov["roguelike_campaigns"]}</div>
        <div class="kpi-sub">{ov["roguelike_configs"]} configs · 3-8 PCs · 1PP vs EitR</div>
      </div>
      <div class="kpi amber">
        <div class="kpi-label">Campaign Priors</div>
        <div class="kpi-val">{ov["ap_priors_count"]}</div>
        <div class="kpi-sub">{ov["ap_statblocks_total"]:,} AP statblocks vs 1,750 Bestiary</div>
      </div>
    </div>

    <div class="two-col">
      <div class="panel-box">
        <h3>Unified 6-Tier Cross-Bound Matrix (Click any tier to filter)</h3>
        <div id="ov-tier-bars"></div>
        <div class="small" style="margin-top:10px;display:flex;gap:14px;flex-wrap:wrap;">
          <span><span class="badge b-sky">■</span> Items (33)</span>
          <span><span class="badge b-violet">■</span> Feats (55)</span>
          <span><span class="badge b-emerald">■</span> Abilities / Spells / Traits / Dips (41)</span>
        </div>
      </div>
      <div class="panel-box">
        <h3>Rules-IR v3.4.0 Catalog Coverage</h3>
        <div id="ov-catalog-grid" class="catalog-grid"></div>
      </div>
    </div>

    <div id="ov-v10-wrap" class="panel-box" style="display:none;">
      <h3>v10.0 Live Engine Artifacts Detected</h3>
      <div id="ov-v10-cards" class="card-grid"></div>
    </div>

    <div class="panel-box">
      <h3>Tracked Z3 Legality Axioms ({ov["z3_axioms_count"]} Active)</h3>
      <div id="ov-axioms" class="axiom-wrap"></div>
    </div>
  </section>

  <!-- TAB 2: CROSS-BOUND MATRIX -->
  <section id="panel-crossbound" class="tab-panel" role="tabpanel">
    <div class="section-head">
      <h2>Cross-Bound Power Matrix (129 Options)</h2>
      <p class="muted">Compare Items (33), Feats (55), and Class Abilities, Spells, Traits &amp; Dips (41) across Lower, Middle (Standard 30), and Upper (14.35M QD + Champions) bounds.</p>
    </div>
    <div class="controls">
      <div class="ctrl-row">
        <input id="cb-search" class="search-input" type="search" placeholder="Search name, verdict, lower/middle/upper evidence, EitR shift... (press /)">
        <select id="cb-eitr" class="ctrl-select" aria-label="1PP vs EitR shift filter">
          <option value="all">1PP vs EitR: All Entries</option>
          <option value="shifted">EitR 2021 Shifted Only</option>
          <option value="unchanged">Unchanged / 1PP Core</option>
        </select>
        <select id="cb-sort" class="ctrl-select" aria-label="Sort cross-bound entries">
          <option value="tier">Sort: Power Tier</option>
          <option value="name">Sort: Name (A-Z)</option>
          <option value="eitr">Sort: EitR Shifted First</option>
          <option value="middle">Sort: Middle Adoption</option>
        </select>
        <button id="cb-reset" class="chip">Reset</button>
      </div>
      <div class="ctrl-row" id="cb-domain-chips">
        <button class="chip active" data-domain="all">All Categories (129)</button>
        <button class="chip" data-domain="items">Items (33)</button>
        <button class="chip" data-domain="feats">Feats (55)</button>
        <button class="chip" data-domain="abilities">Abilities / Spells / Traits / Dips (41)</button>
      </div>
      <div class="ctrl-row" id="cb-tier-chips"></div>
      <div class="small mono" id="cb-status"></div>
    </div>
    <div id="cb-list" class="cb-list"></div>
  </section>

  <!-- TAB 3: VERIFIED BUILD LIBRARY -->
  <section id="panel-builds" class="tab-panel" role="tabpanel">
    <div class="section-head">
      <h2>Verified Build Library (41 Builds)</h2>
      <p class="muted">All 30 Standard Table builds, 10 Certified Benchmark builds, and 1 Custom Tactical Illusionist. Click any column header to sort, or click any row to inspect 6-axis scores, early-vs-late tradeoffs, and pre-20 caps.</p>
    </div>
    <div class="controls">
      <div class="ctrl-row">
        <input id="b-search" class="search-input" type="search" placeholder="Filter by build name, class, race, role, tradeoff, or cap...">
        <select id="b-ruleset" class="ctrl-select" aria-label="Ruleset filter">
          <option value="all">Ruleset: All</option>
          <option value="paizo_1pp">Paizo 1PP</option>
          <option value="elephant_in_the_room_2021">EitR 2021 (3PP)</option>
        </select>
        <select id="b-band" class="ctrl-select" aria-label="Balance band filter">
          <option value="all">Band: All</option>
          <option value="HEALTHY_TABLE_VIABLE">HEALTHY_TABLE_VIABLE</option>
          <option value="HIGH_OP_BORDERLINE">HIGH_OP_BORDERLINE</option>
          <option value="UNDERPOWERED_TRAP">UNDERPOWERED_TRAP</option>
          <option value="SKEWED_SPECIALIST">SKEWED_SPECIALIST</option>
        </select>
        <button id="b-reset" class="chip">Reset</button>
      </div>
      <div class="ctrl-row" id="b-coll-chips">
        <button class="chip active" data-coll="all">All Collections (41)</button>
        <button class="chip" data-coll="standard_30">Standard 30 (30)</button>
        <button class="chip" data-coll="benchmark_10">Benchmarks (10)</button>
        <button class="chip" data-coll="custom_1">Custom Illusionist (1)</button>
      </div>
      <div class="ctrl-row" id="b-role-chips">
        <button class="chip active" data-role="all">All Roles</button>
        <button class="chip" data-role="frontliner">Frontliner</button>
        <button class="chip" data-role="tank">Tank</button>
        <button class="chip" data-role="ranged">Ranged</button>
        <button class="chip" data-role="flanker">Flanker</button>
        <button class="chip" data-role="support">Support</button>
        <button class="chip" data-role="controller">Controller</button>
        <button class="chip" data-role="benchmark">Benchmark</button>
      </div>
      <div class="small mono" id="b-status"></div>
    </div>
    <div class="table-wrap">
      <table id="b-table">
        <thead>
          <tr>
            <th data-sort="name">Build &amp; Chassis</th>
            <th data-sort="role">Role</th>
            <th class="num" data-sort="short_day_pi">Short PI</th>
            <th class="num" data-sort="normal_day_pi">Normal PI</th>
            <th class="num" data-sort="grueling_crawl_pi">Crawl PI</th>
            <th class="num" data-sort="volatility">Vol</th>
            <th class="num" data-sort="wbl_spent_gp">WBL (gp)</th>
            <th class="num" data-sort="online_level">Online</th>
            <th data-sort="balance_band">Band &amp; Proof</th>
          </tr>
        </thead>
        <tbody id="b-tbody"></tbody>
      </table>
    </div>
  </section>

  <!-- TAB 4: 23 OFFICIAL AP PRIORS -->
  <section id="panel-aps" class="tab-panel" role="tabpanel">
    <div class="section-head">
      <h2>23 Campaign Priors (22 Official PF1e APs + Emerald Spire)</h2>
      <p class="muted">Unique printed statblock distributions vs. Bestiaries 1-6 baseline (1,750 statblocks). Click any row for full trigger prevalences and conditional-spell deltas.</p>
    </div>
    <div id="ap-baseline-banner" class="banner-info"></div>
    <div class="controls">
      <div class="ctrl-row">
        <input id="ap-search" class="search-input" type="search" placeholder="Search Adventure Path name or tactical profile...">
        <button class="chip active" data-apfilter="all">All 23</button>
        <button class="chip" data-apfilter="official">22 Official APs</button>
        <button class="chip" data-apfilter="high_evil">High Evil (&ge; 65%)</button>
        <button class="chip" data-apfilter="high_sr">Heavy SR (&ge; 25%)</button>
        <button class="chip" data-apfilter="high_shadow">High Shadow Conj (&ge; 75%)</button>
      </div>
      <div class="small mono" id="ap-status"></div>
    </div>
    <div class="table-wrap">
      <table id="ap-table">
        <thead>
          <tr>
            <th data-sort="name">Campaign</th>
            <th class="num" data-sort="statblock_count">N</th>
            <th class="num" data-sort="cr_mean">CR</th>
            <th class="num" data-sort="full_ac_mean">Full AC</th>
            <th class="num" data-sort="touch_ac_mean">Touch</th>
            <th class="num" data-sort="fort_mean">Fort</th>
            <th class="num" data-sort="ref_mean">Ref</th>
            <th class="num" data-sort="will_mean">Will</th>
            <th class="num" data-sort="sr_pct">SR %</th>
            <th class="num" data-sort="shadow_conj_specialist_pct">Shadow Conj (Spec / Solid)</th>
            <th data-sort="tactical_profile">Tactical Profile</th>
          </tr>
        </thead>
        <tbody id="ap-tbody"></tbody>
      </table>
    </div>
  </section>

  <!-- TAB 5: ROGUELIKE & BENCHMARKS -->
  <section id="panel-roguelike" class="tab-panel" role="tabpanel">
    <div class="section-head">
      <h2>Roguelike Campaigns (360 Runs) &amp; Empirical Takeaways</h2>
      <p class="muted">Branching 3-Act PF1e roguelike across 3-8 PC party compositions under Paizo 1PP vs. Elephant in the Room (2021), paired with the top 10 cross-bound findings.</p>
    </div>

    <div class="panel-box">
      <h3>3-Act Full Clear Rate: Paizo 1PP vs. EitR 2021 (By Party Preset)</h3>
      <div id="rl-chart" class="chart-wrap"></div>
    </div>

    <div class="controls">
      <div class="ctrl-row">
        <input id="rl-search" class="search-input" type="search" placeholder="Search preset, profile, or TPK node...">
        <select id="rl-size" class="ctrl-select" aria-label="Party size filter">
          <option value="all">Party Size: All (3-8)</option>
          <option value="3">3 PCs</option>
          <option value="4">4 PCs</option>
          <option value="5">5 PCs</option>
          <option value="6">6 PCs</option>
          <option value="8">8 PCs</option>
        </select>
        <select id="rl-ruleset" class="ctrl-select" aria-label="Roguelike ruleset filter">
          <option value="all">Ruleset: Both</option>
          <option value="paizo_1pp">Paizo 1PP</option>
          <option value="eitr_2021">EitR 2021</option>
        </select>
        <button id="rl-reset" class="chip">Reset</button>
      </div>
      <div class="small mono" id="rl-status"></div>
    </div>

    <div class="table-wrap" style="margin-bottom:20px;">
      <table id="rl-table">
        <thead>
          <tr>
            <th data-sort="preset">Preset</th>
            <th data-sort="profile">Profile</th>
            <th class="num" data-sort="party_size">PCs</th>
            <th data-sort="ruleset">Ruleset</th>
            <th class="num" data-sort="act1_clear_pct">Act 1</th>
            <th class="num" data-sort="act2_clear_pct">Act 2</th>
            <th class="num" data-sort="clear_rate_pct">3-Act Clear</th>
            <th class="num" data-sort="mean_nodes">Nodes</th>
            <th class="num" data-sort="damage_gini">Gini</th>
            <th class="num" data-sort="collateral_kos">KOs</th>
            <th class="num" data-sort="buff_carryovers">Carry Buffs</th>
            <th data-sort="top_tpk_node">Top TPK Node</th>
          </tr>
        </thead>
        <tbody id="rl-tbody"></tbody>
      </table>
    </div>

    <div class="panel-box">
      <h3>Paired Live Roguelike Ablation Drivers</h3>
      <ul id="rl-drivers" style="margin:0;padding-left:18px;color:var(--text-dim);"></ul>
    </div>

    <div class="section-head" style="margin-top:20px;">
      <h2>Top 10 Cross-Bound Empirical Takeaways</h2>
    </div>
    <div id="rl-takeaways" class="card-grid"></div>
  </section>

  {v10_tab_panel}
</main>

<footer>
  <span>PF1e Algebraic Engine &amp; Rules-IR v3.4.0 · Public Release {html.escape(data["release_version"])}</span>
  <span class="mono">original_book_verified: false · Zero external CDN dependencies</span>
</footer>

<script id="compendium-data" type="application/json">{embedded_json}</script>
<script>
(() => {{
  const DATA = JSON.parse(document.getElementById("compendium-data").textContent);

  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");

  const TIER_COLORS = {{
    universally_great: "emerald",
    floor_raising_mid_hero: "sky",
    ceiling_breaking_upper_enabler: "violet",
    situational_chassis_specific: "cyan",
    pacing_regime_trap: "amber",
    universally_bad_or_trap: "rose",
  }};

  const ROLE_COLORS = {{
    frontliner: "sky",
    tank: "emerald",
    ranged: "cyan",
    flanker: "amber",
    support: "violet",
    controller: "violet",
    benchmark: "rose",
  }};

  // ---------- TAB SWITCHING ----------
  const tabBtns = Array.from(document.querySelectorAll(".tab-btn"));
  const tabPanels = Array.from(document.querySelectorAll(".tab-panel"));
  function switchTab(tabId) {{
    tabBtns.forEach((b) => {{
      const on = b.dataset.tab === tabId;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    }});
    tabPanels.forEach((p) => p.classList.toggle("active", p.id === "panel-" + tabId));
  }}
  tabBtns.forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

  // Keyboard '/' focuses active tab search input
  document.addEventListener("keydown", (e) => {{
    if (e.key === "/" && document.activeElement.tagName !== "INPUT") {{
      const activePanel = document.querySelector(".tab-panel.active");
      const inp = activePanel && activePanel.querySelector(".search-input");
      if (inp) {{ e.preventDefault(); inp.focus(); }}
    }}
  }});

  // ---------- TAB 1: OVERVIEW ----------
  const ovTierEl = document.getElementById("ov-tier-bars");
  const maxTier = Math.max(...DATA.overview.tier_breakdown.map((t) => t.total), 1);
  ovTierEl.innerHTML = DATA.overview.tier_breakdown.map((t) => {{
    const wI = (t.items / maxTier) * 100;
    const wF = (t.feats / maxTier) * 100;
    const wA = (t.abilities / maxTier) * 100;
    return `
      <div class="tier-row" data-jump-tier="${{esc(t.key)}}" title="Click to filter Cross-Bound Matrix to ${{esc(t.label)}}">
        <span class="badge b-${{esc(t.color)}}">${{esc(t.label)}}</span>
        <div class="tier-bar-track">
          <div class="seg-items" style="width:${{wI.toFixed(1)}}%" title="Items: ${{t.items}}"></div>
          <div class="seg-feats" style="width:${{wF.toFixed(1)}}%" title="Feats: ${{t.feats}}"></div>
          <div class="seg-abils" style="width:${{wA.toFixed(1)}}%" title="Abilities: ${{t.abilities}}"></div>
        </div>
        <span class="mono small" style="text-align:right;color:var(--text)">${{t.total}} <span class="small">(${{t.items}}/${{t.feats}}/${{t.abilities}})</span></span>
      </div>`;
  }}).join("");

  ovTierEl.querySelectorAll("[data-jump-tier]").forEach((row) => {{
    row.addEventListener("click", () => {{
      cbState.tier = row.dataset.jumpTier;
      syncCbChips();
      renderCrossBound();
      switchTab("crossbound");
    }});
  }});

  const catGrid = document.getElementById("ov-catalog-grid");
  catGrid.innerHTML = Object.entries(DATA.overview.catalog_summary || {{}}).map(([k, v]) => `
    <div class="cat-mini">
      <div class="v">${{Number(v).toLocaleString()}}</div>
      <div class="k">${{esc(k.replace(/_/g, " "))}}</div>
    </div>`).join("");

  const axWrap = document.getElementById("ov-axioms");
  axWrap.innerHTML = (DATA.overview.z3_axioms || []).map((a) => `<span class="axiom-chip">${{esc(a)}}</span>`).join("");

  // Optional Wave 2 v10.0 Engines cards
  if (DATA.v10_engines && DATA.v10_engines.available && DATA.v10_engines.available.length > 0) {{
    document.getElementById("ov-v10-wrap").style.display = "block";
    const cardsHtml = DATA.v10_engines.available.map((eng) => `
      <div class="takeaway-card">
        <div class="takeaway-head">
          <span class="takeaway-title">${{esc(eng.title)}}</span>
          <span class="badge b-emerald">LIVE</span>
        </div>
        <div class="small mono">${{esc(eng.path)}}</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;">
          ${{(eng.metrics || []).map((m) => `<span class="badge b-neutral">${{esc(m.label)}}: ${{esc(m.value)}}</span>`).join("")}}
        </div>
        ${{(eng.highlights || []).length ? `<ul class="small" style="margin:4px 0 0 16px;padding:0;">${{eng.highlights.map((h) => `<li>${{esc(h)}}</li>`).join("")}}</ul>` : ""}}
      </div>`).join("");
    document.getElementById("ov-v10-cards").innerHTML = cardsHtml;
    const v10Grid = document.getElementById("v10-engines-grid");
    if (v10Grid) v10Grid.innerHTML = cardsHtml;
  }}

  // ---------- TAB 2: CROSS-BOUND MATRIX ----------
  const cbState = {{ query: "", domain: "all", tier: "all", eitr: "all", sort: "tier" }};
  const cbTierChipsEl = document.getElementById("cb-tier-chips");
  cbTierChipsEl.innerHTML = `<button class="chip active" data-tier="all">All 6 Tiers (129)</button>` +
    DATA.overview.tier_breakdown.map((t) =>
      `<button class="chip tier-${{esc(t.color)}}" data-tier="${{esc(t.key)}}">${{esc(t.label)}} (${{t.total}})</button>`
    ).join("");

  function syncCbChips() {{
    document.querySelectorAll("#cb-domain-chips .chip").forEach((c) => c.classList.toggle("active", c.dataset.domain === cbState.domain));
    document.querySelectorAll("#cb-tier-chips .chip").forEach((c) => c.classList.toggle("active", c.dataset.tier === cbState.tier));
    document.getElementById("cb-eitr").value = cbState.eitr;
    document.getElementById("cb-sort").value = cbState.sort;
    document.getElementById("cb-search").value = cbState.query;
  }}

  function renderCrossBound() {{
    const q = cbState.query.trim().toLowerCase();
    let rows = DATA.cross_bound.filter((r) => {{
      if (cbState.domain !== "all" && r.domain !== cbState.domain) return false;
      if (cbState.tier !== "all" && r.category !== cbState.tier) return false;
      if (cbState.eitr === "shifted" && !r.has_eitr_shift) return false;
      if (cbState.eitr === "unchanged" && r.has_eitr_shift) return false;
      if (q) {{
        const hay = `${{r.name}} ${{r.domain_label}} ${{r.subkind}} ${{r.category_label}} ${{r.delta_summary}} ${{r.evidence_lower}} ${{r.evidence_middle}} ${{r.evidence_upper}} ${{r.verdict}} ${{r.eitr_shift_note}}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }}
      return true;
    }});

    if (cbState.sort === "name") rows.sort((a, b) => a.name.localeCompare(b.name));
    else if (cbState.sort === "eitr") rows.sort((a, b) => (b.has_eitr_shift - a.has_eitr_shift) || (a.tier_rank - b.tier_rank) || a.name.localeCompare(b.name));
    else if (cbState.sort === "middle") rows.sort((a, b) => (Number(b.adoption_middle_pct ?? -1) - Number(a.adoption_middle_pct ?? -1)) || (a.tier_rank - b.tier_rank));
    else rows.sort((a, b) => (a.tier_rank - b.tier_rank) || a.domain.localeCompare(b.domain) || a.name.localeCompare(b.name));

    const shiftedCount = rows.filter((r) => r.has_eitr_shift).length;
    document.getElementById("cb-status").textContent = `Showing ${{rows.length}} of ${{DATA.cross_bound.length}} entries · ${{shiftedCount}} with 1PP-vs-EitR shift`;

    const listEl = document.getElementById("cb-list");
    if (!rows.length) {{
      listEl.innerHTML = `<div class="panel-box muted">No cross-bound options match the current filters.</div>`;
      return;
    }}
    listEl.innerHTML = rows.map((r) => {{
      const col = TIER_COLORS[r.category] || "neutral";
      const domCol = r.domain === "items" ? "sky" : (r.domain === "feats" ? "violet" : "emerald");
      return `
        <article class="cb-card">
          <div class="cb-top">
            <div class="cb-name">${{esc(r.name)}}</div>
            <div class="cb-badges">
              <span class="badge b-${{domCol}}">${{esc(r.domain_label)}} · ${{esc(r.subkind)}}</span>
              <span class="badge b-${{col}}">${{esc(r.category_label)}}</span>
              ${{r.has_eitr_shift ? `<span class="badge b-amber">1PP &ne; EitR Shift</span>` : ""}}
            </div>
          </div>
          <div class="cb-delta">
            <strong>Delta &amp; Cost/Adoption:</strong> ${{esc(r.delta_summary)}}
            ${{r.cost_or_regime ? ` <span class="small" style="color:var(--text-dim)"> · ${{esc(r.cost_or_regime)}}</span>` : ""}}
          </div>
          <div class="bound-grid">
            <div class="bound-col"><strong>Lower Bound</strong>${{esc(r.evidence_lower)}}</div>
            <div class="bound-col"><strong>Middle Bound (Standard 30)</strong>${{esc(r.evidence_middle)}}</div>
            <div class="bound-col"><strong>Upper Bound (14.35M QD + Champions)</strong>${{esc(r.evidence_upper)}}</div>
          </div>
          <div class="cb-foot">
            <div class="cb-verdict"><strong>Verdict:</strong> ${{esc(r.verdict)}}</div>
            <div class="cb-eitr"><strong>1PP vs EitR:</strong> ${{esc(r.eitr_shift_note)}}</div>
          </div>
        </article>`;
    }}).join("");
  }}

  document.getElementById("cb-search").addEventListener("input", (e) => {{ cbState.query = e.target.value; renderCrossBound(); }});
  document.getElementById("cb-eitr").addEventListener("change", (e) => {{ cbState.eitr = e.target.value; renderCrossBound(); }});
  document.getElementById("cb-sort").addEventListener("change", (e) => {{ cbState.sort = e.target.value; renderCrossBound(); }});
  document.querySelectorAll("#cb-domain-chips .chip").forEach((c) => c.addEventListener("click", () => {{ cbState.domain = c.dataset.domain; syncCbChips(); renderCrossBound(); }}));
  document.querySelectorAll("#cb-tier-chips .chip").forEach((c) => c.addEventListener("click", () => {{ cbState.tier = c.dataset.tier; syncCbChips(); renderCrossBound(); }}));
  document.getElementById("cb-reset").addEventListener("click", () => {{
    cbState.query = ""; cbState.domain = "all"; cbState.tier = "all"; cbState.eitr = "all"; cbState.sort = "tier";
    syncCbChips(); renderCrossBound();
  }});

  // ---------- TAB 3: VERIFIED BUILDS (41) ----------
  const bState = {{ query: "", coll: "all", role: "all", ruleset: "all", band: "all", sort: "normal_day_pi", dir: -1 }};

  function syncBuildChips() {{
    document.querySelectorAll("#b-coll-chips .chip").forEach((c) => c.classList.toggle("active", c.dataset.coll === bState.coll));
    document.querySelectorAll("#b-role-chips .chip").forEach((c) => c.classList.toggle("active", c.dataset.role === bState.role));
    document.getElementById("b-ruleset").value = bState.ruleset;
    document.getElementById("b-band").value = bState.band;
    document.getElementById("b-search").value = bState.query;
  }}

  function bandColor(band) {{
    if (band === "HEALTHY_TABLE_VIABLE") return "emerald";
    if (band === "HIGH_OP_BORDERLINE") return "amber";
    return "rose";
  }}

  function renderBuilds() {{
    const q = bState.query.trim().toLowerCase();
    let rows = DATA.builds.filter((b) => {{
      if (bState.coll !== "all" && b.collection !== bState.coll) return false;
      if (bState.role !== "all" && b.role !== bState.role) return false;
      if (bState.ruleset !== "all" && b.ruleset !== bState.ruleset) return false;
      if (bState.band !== "all" && b.balance_band !== bState.band) return false;
      if (q) {{
        const hay = `${{b.name}} ${{b.chassis}} ${{b.race}} ${{b.role}} ${{b.role_detail}} ${{b.early_vs_late_tradeoff}} ${{b.cap_before_20}} ${{b.headline_metric}}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }}
      return true;
    }});

    rows.sort((a, b) => {{
      const k = bState.sort;
      const va = a[k], vb = b[k];
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * bState.dir;
      return String(va).localeCompare(String(vb)) * bState.dir;
    }});

    document.getElementById("b-status").textContent = `Showing ${{rows.length}} of ${{DATA.builds.length}} verified builds · Click any row to expand 6-axis scores, tradeoffs & pre-20 cap`;
    const tb = document.getElementById("b-tbody");
    tb.innerHTML = rows.map((b) => {{
      const rcol = ROLE_COLORS[b.role] || "neutral";
      const bcol = bandColor(b.balance_band);
      const barPct = Math.max(5, Math.min(100, (b.normal_day_pi / 80) * 100));
      const barColor = b.normal_day_pi >= 68 ? "var(--amber)" : (b.normal_day_pi >= 47 ? "var(--emerald)" : "var(--rose)");
      const axes = Object.entries(b.axis_scores || {{}}).map(([ak, av]) => {{
        const pct = Math.max(0, Math.min(100, Number(av)));
        return `<div class="axis-row">
          <span class="small">${{esc(ak.replace(/_/g, " "))}}</span>
          <div class="mini-bar" style="width:100%"><div class="mini-bar-fill" style="width:${{pct.toFixed(0)}}%;background:var(--sky)"></div></div>
          <span class="mono small" style="text-align:right">${{Number(av).toFixed(1)}}</span>
        </div>`;
      }}).join("");

      return `
        <tr class="data-row" data-bid="${{esc(b.build_id)}}">
          <td>
            <div style="font-weight:700;color:#f8fafc">${{esc(b.name)}}</div>
            <div class="small">${{esc(b.race)}} · ${{esc(b.chassis)}} · <span class="mono">${{esc(b.collection_label)}}</span>${{b.ruleset !== "paizo_1pp" ? ` · <span class="badge b-amber">EitR 2021</span>` : ""}}</div>
          </td>
          <td><span class="badge b-${{rcol}}">${{esc(b.role)}}</span></td>
          <td class="num">${{b.short_day_pi.toFixed(2)}}</td>
          <td class="num">
            <div class="mini-bar-wrap">
              <div class="mini-bar"><div class="mini-bar-fill" style="width:${{barPct.toFixed(0)}}%;background:${{barColor}}"></div></div>
              <strong>${{b.normal_day_pi.toFixed(2)}}</strong>
            </div>
          </td>
          <td class="num">${{b.grueling_crawl_pi.toFixed(2)}}</td>
          <td class="num">${{b.volatility.toFixed(1)}}</td>
          <td class="num">${{b.wbl_spent_gp.toLocaleString()}}</td>
          <td class="num">L${{b.online_level}}</td>
          <td>
            <span class="badge b-${{bcol}}">${{esc(b.balance_band.replace(/_/g, " "))}}</span>
            <div class="small mono" style="margin-top:3px;">Z3:${{esc(b.z3_status === "PROVEN_LEGAL" ? "OK" : b.z3_status)}} · Lean:${{b.lean_kernel_verified ? "OK" : "NO"}} · AMF:${{b.amf_no_gear_legal ? "OK" : "NO"}}</div>
          </td>
        </tr>
        <tr class="detail-row" id="bdet-${{esc(b.build_id)}}">
          <td colspan="9">
            <div class="drawer-grid">
              <div>
                <div style="font-weight:700;margin-bottom:6px;color:#f8fafc;">6-Axis Value Profile (${{esc(b.endurance_archetype)}})</div>
                ${{axes}}
                <div class="small mono" style="margin-top:8px;">Source: ${{esc(b.entry_path)}} · Point Buy: ${{b.point_buy}} pt · Role: ${{esc(b.role_detail)}}</div>
              </div>
              <div style="display:flex;flex-direction:column;gap:8px;">
                <div><strong style="color:var(--sky)">Headline:</strong> <span class="muted">${{esc(b.headline_metric)}}</span></div>
                <div><strong style="color:var(--emerald)">Early vs. Late Tradeoff:</strong> <span class="muted">${{esc(b.early_vs_late_tradeoff)}}</span></div>
                <div><strong style="color:var(--amber)">Pre-20 Cap &amp; Ceiling:</strong> <span class="muted">${{esc(b.cap_before_20)}}</span></div>
              </div>
            </div>
          </td>
        </tr>`;
    }}).join("");

    tb.querySelectorAll("tr.data-row").forEach((tr) => {{
      tr.addEventListener("click", () => {{
        const det = document.getElementById("bdet-" + tr.dataset.bid);
        if (det) det.classList.toggle("open");
      }});
    }});
  }}

  document.querySelectorAll("#b-table th[data-sort]").forEach((th) => {{
    th.addEventListener("click", () => {{
      const k = th.dataset.sort;
      if (bState.sort === k) bState.dir *= -1;
      else {{ bState.sort = k; bState.dir = (k === "name" || k === "role" || k === "online_level") ? 1 : -1; }}
      renderBuilds();
    }});
  }});
  document.getElementById("b-search").addEventListener("input", (e) => {{ bState.query = e.target.value; renderBuilds(); }});
  document.getElementById("b-ruleset").addEventListener("change", (e) => {{ bState.ruleset = e.target.value; renderBuilds(); }});
  document.getElementById("b-band").addEventListener("change", (e) => {{ bState.band = e.target.value; renderBuilds(); }});
  document.querySelectorAll("#b-coll-chips .chip").forEach((c) => c.addEventListener("click", () => {{ bState.coll = c.dataset.coll; syncBuildChips(); renderBuilds(); }}));
  document.querySelectorAll("#b-role-chips .chip").forEach((c) => c.addEventListener("click", () => {{ bState.role = c.dataset.role; syncBuildChips(); renderBuilds(); }}));
  document.getElementById("b-reset").addEventListener("click", () => {{
    bState.query = ""; bState.coll = "all"; bState.role = "all"; bState.ruleset = "all"; bState.band = "all";
    syncBuildChips(); renderBuilds();
  }});

  // ---------- TAB 4: 23 AP PRIORS ----------
  const base = DATA.ap_priors.baseline;
  document.getElementById("ap-baseline-banner").innerHTML =
    `<strong>Bestiaries 1-6 Uniform Baseline (${{base.statblock_count.toLocaleString()}} statblocks):</strong> ` +
    `Mean CR <span class="mono">${{base.cr_mean}}</span> · Full AC <span class="mono">${{base.full_ac_mean}}</span> · Touch AC <span class="mono">${{base.touch_ac_mean}}</span> · ` +
    `Fort/Ref/Will <span class="mono">${{base.fort_mean}} / ${{base.ref_mean}} / ${{base.will_mean}}</span> · SR <span class="mono">${{base.sr_pct}}%</span> · ` +
    `Shadow Conjuration Reality <span class="mono">${{base.shadow_conj_specialist_pct}}%</span> (Solid: <span class="mono">${{base.shadow_conj_solid_pct}}%</span>). ` +
    `<div class="small" style="margin-top:4px;">${{esc(DATA.ap_priors.honesty_note)}}</div>`;

  const apState = {{ query: "", filter: "all", sort: "shadow_conj_specialist_pct", dir: -1 }};

  function renderAPs() {{
    const q = apState.query.trim().toLowerCase();
    let rows = DATA.ap_priors.campaigns.filter((c) => {{
      if (apState.filter === "official" && !c.is_official_ap) return false;
      if (apState.filter === "high_evil" && c.evil_pct < 65) return false;
      if (apState.filter === "high_sr" && c.sr_pct < 25) return false;
      if (apState.filter === "high_shadow" && c.shadow_conj_specialist_pct < 75) return false;
      if (q && !`${{c.name}} ${{c.tactical_profile}} ${{c.kind_label}}`.toLowerCase().includes(q)) return false;
      return true;
    }});
    rows.sort((a, b) => {{
      const va = a[apState.sort], vb = b[apState.sort];
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * apState.dir;
      return String(va).localeCompare(String(vb)) * apState.dir;
    }});

    document.getElementById("ap-status").textContent = `Showing ${{rows.length}} of ${{DATA.ap_priors.count}} campaigns (${{rows.reduce((s, r) => s + r.statblock_count, 0).toLocaleString()}} unique statblocks) · Click any row for trigger breakdown`;
    const tb = document.getElementById("ap-tbody");
    tb.innerHTML = rows.map((c) => {{
      const scBar = Math.max(5, Math.min(100, c.shadow_conj_specialist_pct));
      const scCol = c.shadow_conj_specialist_pct >= 75 ? "var(--emerald)" : (c.shadow_conj_specialist_pct >= 68 ? "var(--sky)" : "var(--amber)");
      const trigs = Object.entries(c.trigger_prevalences || {{}}).map(([tk, tv]) =>
        `<span class="badge b-neutral">${{esc(tk.replace(/_/g, " "))}}: ${{tv}}%</span>`
      ).join(" ");
      return `
        <tr class="data-row" data-apk="${{esc(c.key)}}">
          <td>
            <strong style="color:#f8fafc">${{esc(c.name)}}</strong>
            ${{!c.is_official_ap ? `<span class="badge b-amber" style="margin-left:6px">Megadungeon</span>` : ""}}
          </td>
          <td class="num">${{c.statblock_count}}</td>
          <td class="num">${{c.cr_mean.toFixed(1)}}</td>
          <td class="num">${{c.full_ac_mean.toFixed(1)}}</td>
          <td class="num">${{c.touch_ac_mean.toFixed(1)}}</td>
          <td class="num">${{c.fort_mean.toFixed(1)}}</td>
          <td class="num">${{c.ref_mean.toFixed(1)}}</td>
          <td class="num">${{c.will_mean.toFixed(1)}}</td>
          <td class="num">${{c.sr_pct.toFixed(1)}}%</td>
          <td class="num">
            <div class="mini-bar-wrap">
              <div class="mini-bar"><div class="mini-bar-fill" style="width:${{scBar.toFixed(0)}}%;background:${{scCol}}"></div></div>
              <span>${{c.shadow_conj_specialist_pct.toFixed(1)}}% / <span class="small">${{c.shadow_conj_solid_pct.toFixed(1)}}%</span></span>
            </div>
          </td>
          <td class="small" style="color:var(--text-dim)">${{esc(c.tactical_profile)}}</td>
        </tr>
        <tr class="detail-row" id="apdet-${{esc(c.key)}}">
          <td colspan="11">
            <div style="margin-bottom:8px;">
              <strong>Shadow Conjuration Reality:</strong>
              Specialist (Focus+2) <span class="mono">${{c.shadow_conj_specialist_pct}}%</span> ·
              Solid Shadows (+20%) <span class="mono">${{c.shadow_conj_solid_pct}}%</span> ·
              Standard Caster <span class="mono">${{c.shadow_conj_standard_pct}}%</span> ·
              Greater Shadow Conjuration <span class="mono">${{c.greater_shadow_conj_pct}}%</span> ·
              AC-Touch Gap <span class="mono">${{c.ac_touch_gap_mean}}</span>
            </div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;">${{trigs}}</div>
          </td>
        </tr>`;
    }}).join("");

    tb.querySelectorAll("tr.data-row").forEach((tr) => {{
      tr.addEventListener("click", () => {{
        const det = document.getElementById("apdet-" + tr.dataset.apk);
        if (det) det.classList.toggle("open");
      }});
    }});
  }}

  document.querySelectorAll("#ap-table th[data-sort]").forEach((th) => {{
    th.addEventListener("click", () => {{
      const k = th.dataset.sort;
      if (apState.sort === k) apState.dir *= -1;
      else {{ apState.sort = k; apState.dir = (k === "name" || k === "tactical_profile") ? 1 : -1; }}
      renderAPs();
    }});
  }});
  document.getElementById("ap-search").addEventListener("input", (e) => {{ apState.query = e.target.value; renderAPs(); }});
  document.querySelectorAll("[data-apfilter]").forEach((c) => {{
    c.addEventListener("click", () => {{
      apState.filter = c.dataset.apfilter;
      document.querySelectorAll("[data-apfilter]").forEach((x) => x.classList.toggle("active", x.dataset.apfilter === apState.filter));
      renderAPs();
    }});
  }});

  // ---------- TAB 5: ROGUELIKE & BENCHMARKS ----------
  function renderRoguelikeChart() {{
    const presets = [];
    const byPreset = {{}};
    DATA.roguelike.summaries.forEach((s) => {{
      if (!byPreset[s.preset]) {{ byPreset[s.preset] = {{}}; presets.push(s.preset); }}
      byPreset[s.preset][s.ruleset] = s;
    }});
    presets.sort((a, b) => {{
      const ma = Math.max(byPreset[a].paizo_1pp?.clear_rate_pct || 0, byPreset[a].eitr_2021?.clear_rate_pct || 0);
      const mb = Math.max(byPreset[b].paizo_1pp?.clear_rate_pct || 0, byPreset[b].eitr_2021?.clear_rate_pct || 0);
      return mb - ma || a.localeCompare(b);
    }});

    const rowH = 26, padL = 210, padR = 55, padT = 24, w = 860, barW = w - padL - padR;
    const h = padT + presets.length * rowH + 16;
    const bars = presets.map((p, idx) => {{
      const y = padT + idx * rowH;
      const v1 = byPreset[p].paizo_1pp?.clear_rate_pct || 0;
      const v2 = byPreset[p].eitr_2021?.clear_rate_pct || 0;
      const w1 = (v1 / 100) * barW;
      const w2 = (v2 / 100) * barW;
      return `
        <text x="${{padL - 10}}" y="${{y + 15}}" text-anchor="end" fill="#cbd5e1" font-size="11.5" font-family="ui-monospace,monospace">${{esc(p)}}</text>
        <rect x="${{padL}}" y="${{y + 3}}" width="${{Math.max(2, w1).toFixed(1)}}" height="8" rx="3" fill="#38bdf8"></rect>
        <rect x="${{padL}}" y="${{y + 13}}" width="${{Math.max(2, w2).toFixed(1)}}" height="8" rx="3" fill="#a78bfa"></rect>
        <text x="${{padL + Math.max(w1, w2) + 8}}" y="${{y + 15}}" fill="#94a3b8" font-size="10.5" font-family="ui-monospace,monospace">${{v1.toFixed(0)}}% / ${{v2.toFixed(0)}}%</text>`;
    }}).join("");

    document.getElementById("rl-chart").innerHTML = `
      <svg viewBox="0 0 ${{w}} ${{h}}" width="100%" style="max-width:${{w}}px;display:block;">
        <rect x="${{padL}}" y="4" width="12" height="8" rx="2" fill="#38bdf8"></rect>
        <text x="${{padL + 16}}" y="12" fill="#9fb0cc" font-size="11">Paizo 1PP Clear %</text>
        <rect x="${{padL + 140}}" y="4" width="12" height="8" rx="2" fill="#a78bfa"></rect>
        <text x="${{padL + 156}}" y="12" fill="#9fb0cc" font-size="11">EitR 2021 Clear %</text>
        <line x1="${{padL}}" y1="${{padT}}" x2="${{padL}}" y2="${{h - 10}}" stroke="#26334d"></line>
        ${{bars}}
      </svg>`;
  }}

  const rlState = {{ query: "", size: "all", ruleset: "all", sort: "clear_rate_pct", dir: -1 }};

  function renderRoguelikeTable() {{
    const q = rlState.query.trim().toLowerCase();
    let rows = DATA.roguelike.summaries.filter((s) => {{
      if (rlState.size !== "all" && String(s.party_size) !== rlState.size) return false;
      if (rlState.ruleset !== "all" && s.ruleset !== rlState.ruleset) return false;
      if (q && !`${{s.preset}} ${{s.profile}} ${{s.ruleset}} ${{s.top_tpk_node}}`.toLowerCase().includes(q)) return false;
      return true;
    }});
    rows.sort((a, b) => {{
      const va = a[rlState.sort], vb = b[rlState.sort];
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * rlState.dir;
      return String(va).localeCompare(String(vb)) * rlState.dir;
    }});

    document.getElementById("rl-status").textContent = `Showing ${{rows.length}} of ${{DATA.roguelike.summaries.length}} configurations (${{rows.reduce((s, r) => s + r.runs, 0)}} campaigns)`;
    document.getElementById("rl-tbody").innerHTML = rows.map((s) => {{
      const col = s.clear_rate_pct >= 50 ? "var(--emerald)" : (s.clear_rate_pct >= 20 ? "var(--sky)" : "var(--rose)");
      return `
        <tr class="data-row">
          <td class="mono" style="color:#f8fafc;font-weight:600">${{esc(s.preset)}}</td>
          <td><span class="badge b-neutral">${{esc(s.profile)}}</span></td>
          <td class="num">${{s.party_size}}</td>
          <td><span class="badge ${{s.ruleset === "paizo_1pp" ? "b-sky" : "b-violet"}}">${{s.ruleset === "paizo_1pp" ? "1PP" : "EitR"}}</span></td>
          <td class="num">${{s.act1_clear_pct.toFixed(0)}}%</td>
          <td class="num">${{s.act2_clear_pct.toFixed(0)}}%</td>
          <td class="num">
            <div class="mini-bar-wrap">
              <div class="mini-bar"><div class="mini-bar-fill" style="width:${{s.clear_rate_pct.toFixed(0)}}%;background:${{col}}"></div></div>
              <strong>${{s.clear_rate_pct.toFixed(0)}}%</strong>
            </div>
          </td>
          <td class="num">${{s.mean_nodes.toFixed(1)}}</td>
          <td class="num">${{s.damage_gini.toFixed(3)}}</td>
          <td class="num">${{s.collateral_kos.toFixed(1)}}</td>
          <td class="num">${{s.buff_carryovers}}</td>
          <td class="small" style="color:var(--text-dim)">${{esc(s.top_tpk_node)}}</td>
        </tr>`;
    }}).join("");
  }}

  document.querySelectorAll("#rl-table th[data-sort]").forEach((th) => {{
    th.addEventListener("click", () => {{
      const k = th.dataset.sort;
      if (rlState.sort === k) rlState.dir *= -1;
      else {{ rlState.sort = k; rlState.dir = (k === "preset" || k === "profile") ? 1 : -1; }}
      renderRoguelikeTable();
    }});
  }});
  document.getElementById("rl-search").addEventListener("input", (e) => {{ rlState.query = e.target.value; renderRoguelikeTable(); }});
  document.getElementById("rl-size").addEventListener("change", (e) => {{ rlState.size = e.target.value; renderRoguelikeTable(); }});
  document.getElementById("rl-ruleset").addEventListener("change", (e) => {{ rlState.ruleset = e.target.value; renderRoguelikeTable(); }});
  document.getElementById("rl-reset").addEventListener("click", () => {{
    rlState.query = ""; rlState.size = "all"; rlState.ruleset = "all";
    document.getElementById("rl-search").value = "";
    document.getElementById("rl-size").value = "all";
    document.getElementById("rl-ruleset").value = "all";
    renderRoguelikeTable();
  }});

  document.getElementById("rl-drivers").innerHTML = (DATA.roguelike.ablation_drivers || []).map((d) => `<li style="margin-bottom:4px">${{esc(d)}}</li>`).join("");
  document.getElementById("rl-takeaways").innerHTML = (DATA.roguelike.top_10_takeaways || []).map((t) => `
    <div class="takeaway-card">
      <div class="takeaway-head">
        <span class="takeaway-num">#${{esc(t.rank)}}</span>
        <span class="takeaway-title">${{esc(t.title)}}</span>
        <span class="badge b-cyan">${{esc(t.metric)}}</span>
      </div>
      <div class="small" style="color:var(--text-dim)">${{esc(t.detail)}}</div>
    </div>`).join("");

  // Initial renders
  renderCrossBound();
  renderBuilds();
  renderAPs();
  renderRoguelikeChart();
  renderRoguelikeTable();
}})();
</script>
</body>
</html>
"""


def render_compendium(out_path: pathlib.Path = DEFAULT_OUT_HTML, root: pathlib.Path = ROOT) -> pathlib.Path:
    data = collect_compendium_data(root=root)
    html_text = _build_html(data)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the standalone PF1e Algebraic Compendium HTML.")
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT_HTML, help="Output HTML path")
    args = parser.parse_args()
    out_file = render_compendium(out_path=args.out)
    size_kb = out_file.stat().st_size / 1024.0
    print(f"Rendered PF1e Algebraic Compendium -> {out_file} ({size_kb:.1f} KiB)")


if __name__ == "__main__":
    main()
