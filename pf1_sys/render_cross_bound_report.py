#!/usr/bin/env python3
"""Render unified Cross-Bound PF1e Power Analysis Report (`out/pf1_cross_bound_power_analysis.md`).

Synthesizes:
  - Middle Bound: 30 Z3+Lean verified Standard Table Builds (`builds/standard_30/registry.json`)
  - Cross-Bound Items (`33`), Feats (`55`), and Class Abilities/Spells/Traits/Dips (`41`)
    across Lower, Middle, and Upper bounds (`out/cross_bound/*_analysis.json`)
  - 14.35M-evaluation CEGAR QD search + 360-campaign multi-fight roguelike telemetry
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, List

ROOT = pathlib.Path(__file__).resolve().parent.parent
STD_REG = ROOT / "builds" / "standard_30" / "registry.json"
CB_DIR = ROOT / "out" / "cross_bound"
OUT_MD = ROOT / "out" / "pf1_cross_bound_power_analysis.md"

CATEGORY_ORDER = (
    ("universally_great", "Universally Great (All Bounds)"),
    ("floor_raising_mid_hero", "Floor-Raising & Middle-Bound Heroes"),
    ("ceiling_breaking_upper_enabler", "Ceiling-Breaking Upper Enablers"),
    ("situational_chassis_specific", "Situational / Chassis-Specific Powerhouses"),
    ("pacing_regime_trap", "Pacing / Regime Traps (Short-Day Stars, Crawl Burnouts)"),
    ("universally_bad_or_trap", "Universally Bad / Trap Options"),
)


def _group_names(rows: List[Dict[str, Any]], cat: str) -> List[str]:
    return [str(r["name"]) for r in rows if r.get("category") == cat]


def render_report() -> pathlib.Path:
    reg = json.loads(STD_REG.read_text(encoding="utf-8"))
    items_d = json.loads((CB_DIR / "items_analysis.json").read_text(encoding="utf-8"))
    feats_d = json.loads((CB_DIR / "feats_analysis.json").read_text(encoding="utf-8"))
    abils_d = json.loads((CB_DIR / "abilities_analysis.json").read_text(encoding="utf-8"))

    items = items_d["items"]
    feats = feats_d["feats"]
    abils = abils_d["entries"]
    mb = reg["middle_bound_summary"]

    lines: List[str] = [
        "# PF1e Cross-Bound Power Analysis: Items, Feats, and Class Abilities",
        "",
        "This report compares Pathfinder 1e items (`33`), feats (`55`), and class abilities, spells, traits, and dips (`41`) across three empirical power bounds (`129` total analyzed entries):",
        "",
        f"- **Lower Bound:** Undertuned 15-point-buy roguelike parties (`0%` 3-Act clear), `UNDERPOWERED_TRAP` anchors (`Fast Bombs` `39.3`, `Franken-Dip` `36.3`), and bottom-quartile MAP-Elites cells (`< 50` Normal Day index).",
        f"- **Middle Bound (Standard 30):** `{reg['build_count']}` single-class Level 12 Paizo 1PP builds in [INDEX.md](../builds/standard_30/INDEX.md) (`20-point-buy`, `<= 108,000 gp` WBL, `30/30` Z3 `PROVEN_LEGAL`, Lean 4 `v1.3.0`, AMF legal, `HEALTHY_TABLE_VIABLE`, Normal Day `{mb['normal_day_min']}`–`{mb['normal_day_max']}`, median `{mb['normal_day_median']}`, mean `{mb['normal_day_mean']}`).",
        "- **Upper Bound:** `14,352,000` cumulative CEGAR QD search evaluations (`7,176,500` Paizo 1PP + `7,175,500` EitR 2021, `610` MAP-Elites cells, Top-50 Hall of Fame, Top-50 Healthy Workhorses), certified high-op anchors (`builds/entries/`), and `360` multi-fight 3-Act roguelike campaigns.",
        "",
        "> `original_book_verified: false` across all data sources and findings because printed Paizo sourcebooks are not on disk.",
        "",
        "## 1. Unified 6-Tier Taxonomy Across All 129 Entries",
        "",
        "| Power Tier | Items (`33`) | Feats (`55`) | Abilities, Spells, Traits & Dips (`41`) | Total |",
        "|---|---:|---:|---:|---:|",
    ]

    for key, label in CATEGORY_ORDER:
        ni = len(_group_names(items, key))
        nf = len(_group_names(feats, key))
        na = len(_group_names(abils, key))
        lines.append(f"| **{label}** | {ni} | {nf} | {na} | **{ni + nf + na}** |")

    lines.extend(["", "## 2. Tier-by-Tier Breakdown", ""])
    for key, label in CATEGORY_ORDER:
        gi = _group_names(items, key)
        gf = _group_names(feats, key)
        ga = _group_names(abils, key)
        lines.append(f"### {label}")
        lines.append(f"- **Items ({len(gi)}):** {', '.join(gi) if gi else 'None'}")
        lines.append(f"- **Feats ({len(gf)}):** {', '.join(gf) if gf else 'None'}")
        lines.append(f"- **Abilities / Spells / Traits / Dips ({len(ga)}):** {', '.join(ga) if ga else 'None'}")
        lines.append("")

    lines.extend([
        "## 3. Top 10 Cross-Bound Empirical Findings",
        "",
        "1. **Level 12 Quadratic WBL Cliff:** In fixed `108,000 gp` WBL, pushing `Ring + Amulet` from `+2` to `+3` drops Upper QD Normal Power Index by `-3.75`, and pushing a martial `Belt` from `+4` to `+6` drops Upper Normal by `-4.09`. Even the final `+4 -> +5` step of `Cloak of Resistance` (`+0.085` per `1k gp`) beats `Ring +2 -> +3` (`+0.061` per `1k gp`) by `38%`.",
        "2. **40,000 gp Dual-Stat Belt Substitution:** Across `9` Standard-30 martials wearing a `40k` dual-stat Belt + `9k` Cloak `+3`, switching to a `16k` single-stat Belt `+4` + `25k` Cloak `+5` raises mean Normal Power Index by `+0.12` while leaving `8,000 gp` unspent.",
        "3. **21.3-Point Consumable Economy Chasm:** Reusable master potions via `Alchemical Allocation` add `+12.49` Upper Normal (`+13.57` on Certified Champions, `#1` DNA driver `+5.41` 1PP / `+4.19` EitR), whereas non-AA one-shot potion spam drops Upper Normal by `-8.81` and flags `134/134` builds as `GOLD_BLEED_BURNER`.",
        "4. **Cross-Room Buff Clocks Drive Multi-Fight Survival:** In paired live roguelike ablations on `role_balanced_4`, stripping cross-room `Barkskin` and `Mage Armor` collapses 3-Act clear rate from `50%` to `0%` (`-50 pp`). Stripping `Dispel Magic` drops clear rate from `50%` to `30%` (`-20 pp`).",
        "5. **EitR 2021 Flips the Melee Ceiling:** Free `Risky Strike` on Rapiers lifts `Fencing Grace` Swashbucklers from `14%` Hall of Fame (`0%` Workhorses) in 1PP to `100%` of both in EitR (`73.30` PI). `Savage Charge` flips `Improved Vital Strike + Spring Attack` from a `-9.81` 1PP weapon trap to a `+5.03` EitR flagship.",
        "6. **Second-Order EitR Crafting Boom:** Removing 1PP combat feat taxes frees slots for `Master Craftsman` (`-0.76` 1PP -> `+0.89` EitR DNA delta; `40% -> 88%` Healthy Workhorses) and `Craft Wondrous Item` (`42% -> 76%` Healthy Workhorses).",
        "7. **Endurance Splits Standard 30 into Two Regimes:** The `22` Standard-30 `ALL_DAY_WORKHORSE` builds average `59.18 / 59.00 / 58.57` (`0.61` pt drop), while the `8` full 9th-level casters average `52.98 / 49.16 / 43.01` (`9.97` pt drop). Paced Standard Bombs (`52.9 / 47.4`) beats Fast Bombs Nova (`39.3 / 35.8`) by `+13.6` Normal and `+11.6` Crawl PI.",
        "8. **Simpson's Paradox & Execution Cliffs:** Raw archive deltas make `Natural Spell` (`-6.69`) and `Cave Druid` (`-10.23`) look bad because naive unoptimized genomes fail without synergy, yet live ablation gives `Natural Spell` `+2.80` and properly assembled `Cave Ooze Druid` reaches `69.3` PI (`+13.6` jump).",
        "9. **Bimodal Multiclass Dips:** High-synergy 1–2 level dips deliver `+2.0` to `+7.2` PI (`Paladin 2` on Oracle `+7.17` and Swashbuckler `+5.31`, `Fighter 2` on Barbarian `+3.33`), while mismatched dips crater builds (`Unchained Rogue 3` `-7.45 / -6.93`, `Scaled Fist 1` on armored martials `-6.61` to `-7.21`).",
        "10. **BonusLedger & Errata Traps Inside Normal Play:** Seven of the 30 Standard builds contained real table overlap or errata traps (`Amulet of Natural Armor` shadowed by `Barkskin` in 5 builds, post-2016 errata `Jingasa` giving `+0.00` AC on `std_15`, `AoMF +1` shadowed by `Greater Magic Fang` on `std_27`, and `Piranha Strike` losing `-7.64` DPR if left on during 6d6 Rogue Sneak Attack).",
        "",
        "## 4. Source Data Files",
        "",
        "- Standard 30 Registry & Sheets Index: [registry.json](../builds/standard_30/registry.json), [INDEX.md](../builds/standard_30/INDEX.md)",
        "- Items & WBL Economy Data (`33` entries): [items_analysis.json](cross_bound/items_analysis.json)",
        "- Feats 1PP & EitR Data (`55` entries): [feats_analysis.json](cross_bound/feats_analysis.json)",
        "- Abilities, Spells, Traits & Dips Data (`41` entries): [abilities_analysis.json](cross_bound/abilities_analysis.json)",
        "- 360-Campaign Roguelike Benchmark: [pf1_roguelike_benchmark_report.json](pf1_roguelike_benchmark_report.json)",
    ])

    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return OUT_MD


if __name__ == "__main__":
    p = render_report()
    print(f"Rendered cross-bound power analysis report -> {p}")
