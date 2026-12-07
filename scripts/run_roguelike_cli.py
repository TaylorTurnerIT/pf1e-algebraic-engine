#!/usr/bin/env python3
"""Headless CLI & Multi-Core Monte Carlo Runner for the PF1e 3-Act Branching Roguelike.

Usage examples:
  # List all 18 party presets (3-8 players, role-balanced, undertuned, disproportionate, verified):
  PYTHONPATH=. .venv/bin/python scripts/run_roguelike_cli.py --list-presets

  # Run a single verbose seeded 3-Act run (Lv 4 -> Lv 12):
  PYTHONPATH=. .venv/bin/python scripts/run_roguelike_cli.py --preset role_balanced_4 --ruleset paizo_1pp --seed 42 --verbose

  # Run a custom 5-player disproportionate party under EitR 2021:
  PYTHONPATH=. .venv/bin/python scripts/run_roguelike_cli.py \
      --custom-party "carry:spring_heeled_reaper,optimized:Cleric:support,undertuned:Fighter,undertuned:Rogue,undertuned:Wizard" \
      --ruleset eitr_2021 --runs 8 --workers 4

  # Run the full comparative Monte Carlo matrix across party sizes (3-8), role compositions,
  # optimization tiers, disproportionate carries, and 1PP vs EitR 2021:
  PYTHONPATH=. .venv/bin/python scripts/run_roguelike_cli.py --matrix --runs 12 --workers 8 \
      --out out/pf1_roguelike_benchmark_report.json
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from pf1_sys.roguelike.encounter_director import EncounterDirector
from pf1_sys.roguelike.models import RoguelikeRunReport, RunConfig
from pf1_sys.roguelike.party_factory import PARTY_PRESETS, parse_custom_party_spec
from pf1_sys.roguelike.runner import run_roguelike_campaign
from pf1_sys.rules_compiler import PF1SystemIndex

# Worker-process globals (loaded once per process to avoid repeated Bestiary/IR I/O)
_WORKER_INDEX: Optional[PF1SystemIndex] = None
_WORKER_DIRECTOR: Optional[EncounterDirector] = None

DEFAULT_MATRIX_PRESETS: Tuple[str, ...] = (
    # Role composition comparison (4-6 PCs)
    "role_balanced_4",
    "role_balanced_5",
    "role_balanced_6",
    "role_skewed_all_martial_4",
    "role_skewed_no_frontline_4",
    # Party size scaling (3-8 PCs)
    "balanced_3",
    "balanced_4",
    "balanced_6",
    "balanced_8",
    # Optimization tier sweep
    "standard_4",
    "undertuned_4",
    "undertuned_6",
    # Disproportionate (1-carry & 2-carry surrounded by undertuned teammates)
    "disprop_1carry_4_ooze",
    "disprop_1carry_4_reaper",
    "disprop_1carry_6_ooze",
    "disprop_2carry_5",
    "disprop_2carry_8",
    # Ceiling benchmark
    "all_verified_4",
)


def _worker_init() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    global _WORKER_INDEX, _WORKER_DIRECTOR
    _WORKER_INDEX = PF1SystemIndex.load_or_build()
    _WORKER_DIRECTOR = EncounterDirector(sys_index=_WORKER_INDEX)


def _run_one_worker(cfg_dict: Dict[str, Any]) -> Dict[str, Any]:
    global _WORKER_INDEX, _WORKER_DIRECTOR
    if _WORKER_INDEX is None:
        _worker_init()
    custom = tuple(
        parse_custom_party_spec(cfg_dict["custom_spec"])
        if cfg_dict.get("custom_spec")
        else ()
    )
    cfg = RunConfig(
        preset_name=cfg_dict["preset_name"],
        ruleset=cfg_dict["ruleset"],
        route_policy=cfg_dict["route_policy"],
        enable_prestige=cfg_dict["enable_prestige"],
        seed=int(cfg_dict["seed"]),
        max_rounds_per_fight=int(cfg_dict["max_rounds_per_fight"]),
        belief_mode_party=cfg_dict["belief_mode_party"],
        belief_mode_enemy=cfg_dict["belief_mode_enemy"],
        custom_members=custom,
    )
    rep = run_roguelike_campaign(cfg, director=_WORKER_DIRECTOR, sys_index=_WORKER_INDEX, verbose=False)
    d = asdict(rep)
    # Keep compact per-run summary for multi-core aggregation (drop per-node detail unless requested)
    if not cfg_dict.get("keep_encounters", False):
        d["encounters"] = []
    return d


def aggregate_reports(reports: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute crisp Monte Carlo summary metrics across N seeded roguelike runs."""
    n = len(reports)
    if n == 0:
        return {}
    r0 = reports[0]
    clear_rate = sum(1 for r in reports if r["cleared_all_acts"]) / float(n)
    act1_rate = sum(1 for r in reports if r["acts_cleared"] >= 1) / float(n)
    act2_rate = sum(1 for r in reports if r["acts_cleared"] >= 2) / float(n)
    act3_rate = sum(1 for r in reports if r["acts_cleared"] >= 3) / float(n)
    mean_acts = float(np.mean([r["acts_cleared"] for r in reports]))
    mean_nodes = float(np.mean([r["nodes_cleared"] for r in reports]))
    mean_combats = float(np.mean([r["combats_won"] for r in reports]))
    mean_gini = float(np.mean([r["damage_gini"] for r in reports]))
    mean_top1 = float(np.mean([r["top1_damage_share"] for r in reports]))
    mean_carry = float(np.mean([r["carry_damage_share"] for r in reports]))
    mean_coll_kos = float(np.mean([r["total_collateral_kos"] for r in reports]))
    mean_ut_ko_rate = float(np.mean([r["undertuned_ko_rate_per_fight"] for r in reports]))
    mean_wand = float(np.mean([r["wand_charges_used"] for r in reports]))
    mean_potions = float(np.mean([r["potions_used"] for r in reports]))
    mean_clock_hr = float(np.mean([r["total_clock_minutes"] for r in reports])) / 60.0
    tot_maneuvers = sum(int(r["total_maneuvers_landed"]) for r in reports)
    tot_escapes = sum(int(r["total_grapple_escapes"]) for r in reports)
    tot_dispels = sum(int(r["total_dispels_landed"]) for r in reports)
    tot_springs = sum(int(r["total_spring_attacks"]) for r in reports)
    tot_buff_carry = sum(int(r["buff_carryover_events"]) for r in reports)

    # Top TPK bottlenecks
    tpk_counts: Dict[str, int] = {}
    for r in reports:
        if r.get("tpk_node"):
            key = str(r["tpk_node"]).split("(")[0].strip()
            tpk_counts[key] = tpk_counts.get(key, 0) + 1
    top_tpks = sorted(tpk_counts.items(), key=lambda x: x[1], reverse=True)[:3]

    return {
        "preset": r0["preset_name"],
        "profile": r0["party_profile"],
        "ruleset": r0["ruleset"],
        "route_policy": r0["route_policy"],
        "party_size": r0["party_size"],
        "role_balance_score": r0["role_balance_score"],
        "role_pillars_covered": r0["role_pillars_covered"],
        "runs": n,
        "clear_rate": round(clear_rate, 4),
        "act1_clear_rate": round(act1_rate, 4),
        "act2_clear_rate": round(act2_rate, 4),
        "act3_clear_rate": round(act3_rate, 4),
        "mean_acts_cleared": round(mean_acts, 2),
        "mean_nodes_cleared": round(mean_nodes, 2),
        "mean_combats_won": round(mean_combats, 2),
        "mean_damage_gini": round(mean_gini, 3),
        "mean_top1_dmg_share": round(mean_top1, 3),
        "mean_carry_dmg_share": round(mean_carry, 3),
        "mean_collateral_kos": round(mean_coll_kos, 2),
        "mean_undertuned_ko_rate": round(mean_ut_ko_rate, 3),
        "mean_wand_charges": round(mean_wand, 1),
        "mean_potions_used": round(mean_potions, 1),
        "mean_clock_hours": round(mean_clock_hr, 1),
        "total_maneuvers_landed": tot_maneuvers,
        "total_grapple_escapes": tot_escapes,
        "total_dispels_landed": tot_dispels,
        "total_spring_attacks": tot_springs,
        "total_buff_carryovers": tot_buff_carry,
        "top_tpk_nodes": top_tpks,
    }


def _print_single_verbose_summary(rep: RoguelikeRunReport) -> None:
    status = "CONQUERED (ALL 3 ACTS)" if rep.cleared_all_acts else f"TPK @ {rep.tpk_node}"
    print(f"\n=== PF1e 3-Act Roguelike Summary: {rep.preset_name} ({rep.ruleset}, policy={rep.route_policy}, seed={rep.seed}) ===")
    print(f"  Outcome        : {status} | Acts {rep.acts_cleared}/3 | Nodes {rep.nodes_cleared} | Combats {rep.combats_won}/{rep.combats_total}")
    print(f"  Party ({rep.party_size} PCs)  : profile={rep.party_profile} | role_score={rep.role_balance_score:.2f} ({', '.join(rep.role_pillars_covered)})")
    print(f"  Economy & Clock: {rep.total_clock_minutes/60.0:.1f}h elapsed | XP={rep.total_xp:,} | Gold +{rep.total_gold_earned:,}/-{rep.total_gold_spent:,} | Wand={rep.wand_charges_used}ch | Potions={rep.potions_used}")
    print(f"  Spotlight/Carry: Gini={rep.damage_gini:.3f} | Top1={rep.top1_damage_share*100:.1f}% | CarryShare={rep.carry_damage_share*100:.1f}% | Collateral KOs={rep.total_collateral_kos}")
    print(f"  Tactical Engine: Maneuvers={rep.total_maneuvers_landed} | GrappleEsc={rep.total_grapple_escapes} | Dispels={rep.total_dispels_landed} | SpringAtk={rep.total_spring_attacks} | BuffCarry={rep.buff_carryover_events}")
    print("  Per-Member Breakdown:")
    tot_d = max(1, sum(rep.member_total_damage.values()))
    for lbl, tier, role in zip(rep.member_labels, rep.member_tiers, rep.member_roles):
        d = rep.member_total_damage[lbl]
        k = rep.member_total_kills[lbl]
        h = rep.member_total_healing[lbl]
        ko = rep.member_ko_counts[lbl]
        print(f"    - {lbl:30s} [{tier:14s} | {role:10s}] Dmg={d:5d} ({100.0*d/tot_d:4.1f}%) | Kills={k:2d} | Heal={h:4d} | KOs={ko:2d}")


def _print_matrix_table(summaries: Sequence[Dict[str, Any]]) -> None:
    hdr = (
        f"{'Preset':26s} {'Rule':6s} {'PCs':>3s} {'Role':>4s} {'Clr%':>5s} "
        f"{'A1%':>4s} {'A2%':>4s} {'A3%':>4s} {'Gini':>5s} {'Top1%':>5s} "
        f"{'ColKO':>5s} {'Man':>4s} {'Dsp':>3s} {'Spr':>3s}"
    )
    print("\n" + hdr)
    print("-" * len(hdr))
    for s in summaries:
        r_tag = "EitR" if s["ruleset"] == "eitr_2021" else "1PP"
        print(
            f"{s['preset']:26s} {r_tag:6s} {s['party_size']:3d} {s['role_balance_score']:4.2f} "
            f"{s['clear_rate']*100:5.1f} {s['act1_clear_rate']*100:4.0f} "
            f"{s['act2_clear_rate']*100:4.0f} {s['act3_clear_rate']*100:4.0f} "
            f"{s['mean_damage_gini']:5.3f} {s['mean_top1_dmg_share']*100:5.1f} "
            f"{s['mean_collateral_kos']:5.2f} {s['total_maneuvers_landed']:4d} "
            f"{s['total_dispels_landed']:3d} {s['total_spring_attacks']:3d}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="PF1e 3-Act Branching Roguelike Headless CLI & Monte Carlo Runner")
    ap.add_argument("--list-presets", action="store_true", help="List all built-in party presets and exit.")
    ap.add_argument("--preset", type=str, default="role_balanced_4", help="Named party preset.")
    ap.add_argument("--custom-party", type=str, default="", help="Custom 3-8 PC spec, e.g. 'carry:cave_ooze_druid,undertuned:Rogue,undertuned:Cleric,undertuned:Wizard'.")
    ap.add_argument("--ruleset", type=str, default="paizo_1pp", choices=("paizo_1pp", "eitr_2021", "both"), help="Ruleset (or 'both' in --matrix mode).")
    ap.add_argument("--policy", type=str, default="balanced", choices=("balanced", "aggressive", "cautious"), help="Branching map route policy.")
    ap.add_argument("--no-prestige", action="store_true", help="Disable Level 8+ Prestige Class unlocks.")
    ap.add_argument("--seed", type=int, default=42, help="Base RNG seed.")
    ap.add_argument("--runs", type=int, default=1, help="Number of seeded runs per configuration.")
    ap.add_argument("--workers", type=int, default=1, help="Parallel worker processes for multi-run Monte Carlo.")
    ap.add_argument("--matrix", action="store_true", help="Run comparative Monte Carlo matrix across all 18 party presets.")
    ap.add_argument("--presets", type=str, default="", help="Comma-separated subset of presets for --matrix mode.")
    ap.add_argument("--verbose", action="store_true", help="Print per-node combat trace (single-run mode).")
    ap.add_argument("--out", type=str, default="", help="Optional JSON output path (`original_book_verified: false`).")
    args = ap.parse_args()

    if args.list_presets:
        print("Available PF1e Roguelike Party Presets (3-8 Players):")
        for k, v in PARTY_PRESETS.items():
            n_m = len(v["members"])
            print(f"  {k:28s} ({n_m} PCs, {v['profile']:16s}) — {v['desc']}")
        return

    t0 = time.perf_counter()

    if not args.matrix and args.runs == 1:
        rset = "paizo_1pp" if args.ruleset == "both" else args.ruleset
        custom = parse_custom_party_spec(args.custom_party) if args.custom_party else ()
        cfg = RunConfig(
            preset_name=args.preset,
            ruleset=rset,
            route_policy=args.policy,
            enable_prestige=not args.no_prestige,
            seed=args.seed,
            custom_members=custom,
        )
        rep = run_roguelike_campaign(cfg, verbose=args.verbose)
        _print_single_verbose_summary(rep)
        if args.out:
            out_p = Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(asdict(rep), indent=2), encoding="utf-8")
            print(f"\nWrote run report to {out_p} ({time.perf_counter() - t0:.2f}s).")
        return

    # Multi-run or Matrix Monte Carlo mode
    if args.matrix:
        presets = [p.strip() for p in args.presets.split(",") if p.strip()] if args.presets else list(DEFAULT_MATRIX_PRESETS)
        rulesets = ["paizo_1pp", "eitr_2021"] if args.ruleset == "both" else [args.ruleset]
    else:
        presets = [args.preset]
        rulesets = ["paizo_1pp", "eitr_2021"] if args.ruleset == "both" else [args.ruleset]

    tasks: List[Dict[str, Any]] = []
    for p_name in presets:
        for rset in rulesets:
            for r_i in range(args.runs):
                tasks.append(
                    {
                        "preset_name": p_name,
                        "custom_spec": args.custom_party if (not args.matrix and args.custom_party) else "",
                        "ruleset": rset,
                        "route_policy": args.policy,
                        "enable_prestige": not args.no_prestige,
                        "seed": args.seed + r_i * 97,
                        "max_rounds_per_fight": 16,
                        "belief_mode_party": "realistic",
                        "belief_mode_enemy": "realistic",
                        "keep_encounters": False,
                    }
                )

    results_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    n_workers = max(1, min(int(args.workers), len(tasks), os.cpu_count() or 1))
    print(f"Running {len(tasks)} 3-Act branching PF1e roguelike campaigns ({len(presets)} preset(s) x {len(rulesets)} ruleset(s) x {args.runs} run(s)) on {n_workers} worker(s)...")

    if n_workers == 1:
        _worker_init()
        for t in tasks:
            r = _run_one_worker(t)
            results_by_key.setdefault((r["preset_name"], r["ruleset"]), []).append(r)
    else:
        with ProcessPoolExecutor(max_workers=n_workers, initializer=_worker_init) as ex:
            futs = [ex.submit(_run_one_worker, t) for t in tasks]
            for fut in as_completed(futs):
                r = fut.result()
                results_by_key.setdefault((r["preset_name"], r["ruleset"]), []).append(r)

    summaries: List[Dict[str, Any]] = []
    for p_name in presets:
        key_name = "custom" if (not args.matrix and args.custom_party) else p_name
        for rset in rulesets:
            reps = results_by_key.get((key_name, rset), [])
            if reps:
                summaries.append(aggregate_reports(reps))

    _print_matrix_table(summaries)
    elapsed = time.perf_counter() - t0
    print(f"\nCompleted {len(tasks)} full 3-Act campaigns in {elapsed:.2f}s ({len(tasks)/max(0.01, elapsed):.2f} runs/s).")

    if args.out:
        payload = {
            "original_book_verified": False,
            "generated_elapsed_sec": round(elapsed, 2),
            "runs_per_config": args.runs,
            "route_policy": args.policy,
            "total_campaigns": len(tasks),
            "summaries": summaries,
        }
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Exported benchmark report to {out_p}.")


if __name__ == "__main__":
    main()
