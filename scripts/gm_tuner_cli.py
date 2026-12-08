#!/usr/bin/env python3
"""CLI for the Party-Aware GM Encounter & Campaign Balance Tuner (`scripts/gm_tuner_cli.py`).

Examples:
  # List all 23 Adventure Paths or 41 indexed verified builds
  PYTHONPATH=. .venv/bin/python scripts/gm_tuner_cli.py --list-aps
  PYTHONPATH=. .venv/bin/python scripts/gm_tuner_cli.py --list-builds

  # Audit & auto-tune a custom mixed table against an official AP
  PYTHONPATH=. .venv/bin/python scripts/gm_tuner_cli.py \
    --party std_01_fighter_greatsword_2h,std_10_urogue_twf_finesse,std_25_cleric_reach_buffer,custom_01_gnome_illusionist_tactician \
    --ap skull_and_shackles --level 12 --trials 8

  # Run the full 4-table showcase and write out/pf1_gm_encounter_tuner_showcase.{json,md}
  PYTHONPATH=. .venv/bin/python scripts/gm_tuner_cli.py --showcase --trials 8
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict

from pf1_sys.gm_encounter_tuner import (
    ORIGINAL_BOOK_VERIFIED,
    REPO_ROOT,
    CampaignPriorsCatalog,
    discover_verified_build_files,
    format_showcase_markdown,
    load_table_party,
    run_four_table_showcase,
    tune_encounter_day,
)
from pf1_sys.roguelike.party_factory import PARTY_PRESETS

DEFAULT_SHOWCASE_JSON = REPO_ROOT / "out" / "pf1_gm_encounter_tuner_showcase.json"
DEFAULT_SHOWCASE_MD = REPO_ROOT / "out" / "pf1_gm_encounter_tuner_showcase.md"


def _print_single_report(rep: Dict[str, Any]) -> None:
    bm = rep["before"]["metrics"]
    am = rep["after"]["metrics"]
    audit = rep["ap_threat_audit"]
    print(f"=== Party-Aware GM Encounter Tuner ({rep['ap_name']}) ===")
    print(f"Party: {rep['party']['party_name']} ({rep['party']['party_size']} PCs, Lv {rep['party']['party_level']}, APL {rep['party']['effective_apl']:.1f})")
    print(f"Diagnosis: {rep['diagnosis']} | Selected Tweak: {rep['after']['tweak']['label']} ({rep['after']['tweak']['tweak_id']})")
    print(
        f"  BEFORE: Win={bm['win_rate']*100:.0f}% TPK={bm['tpk_rate']*100:.0f}% "
        f"Cakewalk={bm['cakewalk_rate']*100:.0f}% Attrition={bm['mean_hp_attrition_pct']*100:.1f}% "
        f"Rounds={bm['mean_rounds']:.1f} Gini={bm['spotlight_gini']:.3f} (dist={rep['before']['zone_distance']:.3f})"
    )
    print(
        f"  AFTER : Win={am['win_rate']*100:.0f}% TPK={am['tpk_rate']*100:.0f}% "
        f"Cakewalk={am['cakewalk_rate']*100:.0f}% Attrition={am['mean_hp_attrition_pct']*100:.1f}% "
        f"Rounds={am['mean_rounds']:.1f} Gini={am['spotlight_gini']:.3f} (dist={rep['after']['zone_distance']:.3f}, in_zone={rep['after']['in_target_zone']})"
    )
    if audit["weak_link_flags"]:
        print(f"Weak-Link Flags ({len(audit['weak_link_flags'])}):")
        for fl in audit["weak_link_flags"][:6]:
            print(f"  [{fl['severity']}] {fl['message']}")
    if rep["spotlight_equalization_tips"]:
        print("Spotlight Equalization Tips:")
        for tip in rep["spotlight_equalization_tips"]:
            print(f"  - {tip}")
    print(f"original_book_verified: {ORIGINAL_BOOK_VERIFIED}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Party-Aware PF1e GM Encounter & Campaign Balance Tuner")
    parser.add_argument("--list-aps", action="store_true", help="List all 23 available Adventure Paths / campaign priors.")
    parser.add_argument("--list-builds", action="store_true", help="List all indexed verified builds and party presets.")
    parser.add_argument("--showcase", action="store_true", help="Run the 4-table showcase and write JSON + Markdown reports.")
    parser.add_argument("--party", type=str, default="role_balanced_4", help="Preset name or comma-separated verified build IDs / custom specs.")
    parser.add_argument("--ap", type=str, default="rise_of_the_runelords", help="Adventure Path key or display name.")
    parser.add_argument("--level", type=int, default=12, help="Target party level (4-16, default 12).")
    parser.add_argument("--ruleset", type=str, default="paizo_1pp", choices=("paizo_1pp", "eitr_2021"), help="PF1e ruleset.")
    parser.add_argument("--trials", type=int, default=8, help="Number of seeded 4-encounter adventuring days per evaluation.")
    parser.add_argument("--seed", type=int, default=202605, help="Base deterministic RNG seed.")
    parser.add_argument("--out-json", type=str, default="", help="Optional output JSON path.")
    parser.add_argument("--out-md", type=str, default="", help="Optional output Markdown path (for --showcase).")
    args = parser.parse_args()

    if args.list_aps:
        cat = CampaignPriorsCatalog()
        print(f"Available Adventure Paths ({len(cat.list_ap_keys())}):")
        for k in cat.list_ap_keys():
            ap = cat.get_ap(k)
            print(f"  {k:24s} | {ap.get('name', k):30s} | n={ap.get('statblock_count', 0):3d} | SR={ap.get('trigger_prevalences', {}).get('sr', 0)*100:4.1f}%")
        return 0

    if args.list_builds:
        bmap = discover_verified_build_files()
        unique_paths = sorted(set(bmap.values()))
        print(f"Verified Build Files ({len(unique_paths)}):")
        for fp in unique_paths:
            rel = fp.relative_to(REPO_ROOT)
            print(f"  {fp.stem:46s} | {rel}")
        print(f"\nParty Presets ({len(PARTY_PRESETS)}):")
        for k, v in PARTY_PRESETS.items():
            print(f"  {k:28s} | {v['desc']}")
        return 0

    if args.showcase:
        showcase = run_four_table_showcase(n_trials=args.trials, ruleset=args.ruleset)
        out_json = Path(args.out_json) if args.out_json else DEFAULT_SHOWCASE_JSON
        out_md = Path(args.out_md) if args.out_md else DEFAULT_SHOWCASE_MD
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_md.parent.mkdir(parents=True, exist_ok=True)

        out_json.write_text(json.dumps(showcase, indent=2) + "\n", encoding="utf-8")
        md_text = format_showcase_markdown(showcase)
        out_md.write_text(md_text, encoding="utf-8")

        print(f"Wrote showcase JSON -> {out_json}")
        print(f"Wrote showcase MD   -> {out_md}\n")
        for sc in showcase["scenarios"]:
            _print_single_report(sc["report"])
            print()
        return 0

    party = load_table_party(args.party, level=args.level, ruleset=args.ruleset)
    rep = tune_encounter_day(party, args.ap, n_trials=args.trials, seed=args.seed)
    _print_single_report(rep)
    if args.out_json:
        out_p = Path(args.out_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote report JSON -> {out_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
