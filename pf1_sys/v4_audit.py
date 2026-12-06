#!/usr/bin/env python3
"""
Pathfinder 1e v4.0 Multi-Pillar Scientific Benchmark & Audit (`pf1_sys/v4_audit.py`).

Runs controlled experiments and whole-system benchmarks across all three v4.0 pillars:
  1. Official 3,564-Feat Prerequisite DAG & 10 Prestige Classes (Live Combat Lift)
  2. Live Multi-Stage Spells Ablation (Summon Monster + Polymorph + Exact Mirror Image)
  3. Full 8-AP Published Adventure Path Campaign Benchmark (5 Chapters / 10 Rooms, Lv 4 -> Lv 12)

Writes structured results to `out/pf1_v4_audit.json`.
"""
from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from engine.pf1_ingest import find_creature, load_bestiary_v2
from engine.sim import run_battle_v2
from engine.tactical_ai import V2TacticalController
from pf1_sys.campaign_runner import AP_CATALOG, run_ap_campaign
from pf1_sys.feats_prestige import (
    COMPILED_FEATS,
    PRESTIGE_CLASSES,
    build_prestige_hero,
    compile_multiclass_hero,
    load_or_build_feat_index,
)
from pf1_sys.rules_compiler import PF1SystemIndex, apply_template


def audit_feats_and_prestige(idx: PF1SystemIndex, best: Dict[str, Any]) -> Dict[str, Any]:
    feat_idx = load_or_build_feat_index()
    prestige_rows: List[Dict[str, Any]] = []
    for pname in PRESTIGE_CLASSES:
        h, rec = build_prestige_hero(pname, level=10, index=idx, optimize_wbl=True, optimize_feats=True)
        prestige_rows.append({
            "name": pname,
            "stack": " / ".join(f"{c} {lv}" for c, lv in rec["stack"]),
            "bab": rec["bab"],
            "cl": rec["caster_level"],
            "hp": h.hp,
            "ac": h.ac,
            "saves": rec["stats"]["saves"],
            "feats": rec["feats"],
            "signature": PRESTIGE_CLASSES[pname]["signature"],
            "summons": rec["stats"]["summons"],
            "polymorphs": rec["stats"]["polymorphs"],
            "combat_power": rec["combat_power"],
            "wasted_bonuses": len(rec["gear"].get("wasted_bonuses", [])),
        })

    # Controlled Level 10 Combat Proof: Raw (0 feats) vs Feat-DAG Party vs Prestige+Feat-DAG Party
    # True CR 13+ Apex Gauntlet (no ceiling clipping!): 2x Advanced Young Brine Dragon + 2x Giant Troll + 2x Advanced Drider!
    boss_squad = [
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Troll"), "Giant", idx),
        apply_template(find_creature(best, "Troll"), "Giant", idx),
        apply_template(find_creature(best, "Drider"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Drider"), "Advanced (Quick)", idx),
    ]
    base_roster = ["Fighter", "Rogue", "Cleric", "Wizard"]
    raw_party = [compile_multiclass_hero([(c, 10)], idx, optimize_wbl=True, optimize_feats=False)[0] for c in base_roster]
    feat_party = [compile_multiclass_hero([(c, 10)], idx, optimize_wbl=True, optimize_feats=True)[0] for c in base_roster]
    pres_party = [
        build_prestige_hero("Stalwart Defender", 10, idx)[0],
        build_prestige_hero("Dragon Disciple", 10, idx)[0],
        build_prestige_hero("Arcane Trickster", 10, idx)[0],
        build_prestige_hero("Mystic Theurge", 10, idx)[0],
    ]

    ctrl = V2TacticalController()
    n_seeds = 10
    arm_results: Dict[str, Dict[str, Any]] = {}
    for label, pty in (
        ("base_no_feats", raw_party),
        ("feat_dag_optimized", feat_party),
        ("prestige_plus_feats", pres_party),
    ):
        wins, kos, hp_rem, rnds, sums, polys = 0, 0, [], [], 0, 0
        for s in range(n_seeds):
            res = run_battle_v2(pty, boss_squad, ctrl, ctrl, seed=500 + s, max_rounds=14)
            wins += 1 if res["winner"] == 0 else 0
            kos += 4 - res["team0_alive"]
            hp_rem.append(res["team0_hp_pct"])
            rnds.append(res["stats"]["rounds"])
            sums += res["stats"]["summons_spawned"]
            polys += res["stats"]["polymorphs_cast"]
        arm_results[label] = {
            "win_pct": round(100.0 * wins / n_seeds, 1),
            "wins": wins,
            "n_fights": n_seeds,
            "avg_pc_kos": round(kos / n_seeds, 2),
            "party_hp_rem_pct": round(100.0 * float(np.mean(hp_rem)), 1),
            "avg_rounds": round(float(np.mean(rnds)), 2),
            "summons_spawned": sums,
            "polymorphs_cast": polys,
        }

    return {
        "total_feats_indexed": len(feat_idx),
        "compiled_tactical_feats": len(COMPILED_FEATS),
        "prestige_classes_count": len(PRESTIGE_CLASSES),
        "prestige_catalog": prestige_rows,
        "combat_proof": arm_results,
    }


def audit_multistage_spells(idx: PF1SystemIndex, best: Dict[str, Any]) -> Dict[str, Any]:
    """Controlled ablation: identical Level 10 Prestige party WITH vs WITHOUT Summon Monster / Polymorph / Mirror Image."""
    full_party = [
        build_prestige_hero("Eldritch Knight", 10, idx)[0],
        build_prestige_hero("Dragon Disciple", 10, idx)[0],
        build_prestige_hero("Arcane Trickster", 10, idx)[0],
        build_prestige_hero("Mystic Theurge", 10, idx)[0],
    ]
    stripped_party = [
        replace(
            h,
            summons=(),
            polymorphs=(),
            buffs=tuple(b for b in h.buffs if "mirror image" not in b.name.lower()),
        )
        for h in full_party
    ]

    # True CR 13+ Apex Opposition: 2x Advanced Young Brine Dragon + 2x Giant Troll + 2x Advanced Bralani Azata!
    enemies = [
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Troll"), "Giant", idx),
        apply_template(find_creature(best, "Troll"), "Giant", idx),
        apply_template(find_creature(best, "Bralani Azata"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Bralani Azata"), "Advanced (Quick)", idx),
    ]
    ctrl = V2TacticalController()
    n_seeds = 12
    out: Dict[str, Any] = {}
    for label, pty in (("without_multistage", stripped_party), ("with_multistage", full_party)):
        wins, kos, hp_rem, sums, polys, imgs = 0, 0, [], 0, 0, 0
        for s in range(n_seeds):
            res = run_battle_v2(pty, enemies, ctrl, ctrl, seed=700 + s, max_rounds=14)
            wins += 1 if res["winner"] == 0 else 0
            kos += 4 - res["team0_alive"]
            hp_rem.append(res["team0_hp_pct"])
            sums += res["stats"]["summons_spawned"]
            polys += res["stats"]["polymorphs_cast"]
            imgs += res["stats"]["images_popped"]
        out[label] = {
            "win_pct": round(100.0 * wins / n_seeds, 1),
            "wins": wins,
            "n_fights": n_seeds,
            "avg_pc_kos": round(kos / n_seeds, 2),
            "party_hp_rem_pct": round(100.0 * float(np.mean(hp_rem)), 1),
            "summons_spawned": sums,
            "polymorphs_cast": polys,
            "images_popped": imgs,
        }
    return out


def audit_ap_campaigns(idx: PF1SystemIndex) -> Dict[str, Any]:
    """Runs 3 seeded full 5-Chapter (10-Room) campaigns across all 8 published Paizo Adventure Paths."""
    seeds = [42, 108, 256]
    ap_rows: List[Dict[str, Any]] = []
    chokepoints: Dict[str, Dict[str, Any]] = {}
    total_rooms_run = 0
    total_summons = 0
    total_polys = 0
    total_imgs = 0
    total_traps_spot = 0
    total_traps_trig = 0

    for ap_key, meta in AP_CATALOG.items():
        clears = 0
        ch_list, rm_list, xp_list, gp_list = [], [], [], []
        ap_tpks: List[str] = []
        for s in seeds:
            res = run_ap_campaign(
                ap_key, idx, party_roster=["Fighter", "Rogue", "Cleric", "Wizard"],
                enable_prestige=True, enable_feats=True, seed=s,
            )
            clears += 1 if res["campaign_cleared"] else 0
            ch_list.append(res["chapters_cleared"])
            rm_list.append(res["rooms_cleared"])
            xp_list.append(res["total_xp"])
            gp_list.append(res["total_gold"])
            total_rooms_run += len(res["room_reports"])
            total_summons += res["summons_spawned"]
            total_polys += res["polymorphs_cast"]
            total_imgs += res["images_popped"]
            total_traps_spot += res["traps_spotted"]
            total_traps_trig += res["traps_triggered"]
            if res["tpk_room"]:
                ap_tpks.append(res["tpk_room"])
                ck = f"{meta['title']} :: {res['tpk_room']}"
                if ck not in chokepoints:
                    # Extract CR from last room report
                    last_rr = res["room_reports"][-1] if res["room_reports"] else {}
                    chokepoints[ck] = {
                        "ap": meta["title"],
                        "encounter": res["tpk_room"],
                        "chapter": last_rr.get("chapter", 1),
                        "cr": last_rr.get("cr", 0.0),
                        "party_lvl": last_rr.get("party_lvl", 4),
                        "tpk_hits": 0,
                    }
                chokepoints[ck]["tpk_hits"] += 1

        ap_rows.append({
            "ap_key": ap_key,
            "ap_title": meta["title"],
            "clear_pct": round(100.0 * clears / len(seeds), 1),
            "clears": clears,
            "runs": len(seeds),
            "avg_chapters": round(float(np.mean(ch_list)), 2),
            "avg_rooms": round(float(np.mean(rm_list)), 2),
            "avg_xp": int(round(float(np.mean(xp_list)))),
            "avg_gold": int(round(float(np.mean(gp_list)))),
            "primary_chokepoint": ap_tpks[0] if ap_tpks else "None (Full Clear)",
        })

    top_chokes = sorted(chokepoints.values(), key=lambda x: (-x["tpk_hits"], x["chapter"]))
    return {
        "aps_audited": len(ap_rows),
        "campaigns_simulated": len(ap_rows) * len(seeds),
        "total_encounters_simulated": total_rooms_run,
        "overall_clear_pct": round(100.0 * sum(r["clears"] for r in ap_rows) / max(1, len(ap_rows) * len(seeds)), 1),
        "summons_spawned": total_summons,
        "polymorphs_cast": total_polys,
        "images_popped": total_imgs,
        "traps_spotted": total_traps_spot,
        "traps_triggered": total_traps_trig,
        "ap_results": ap_rows,
        "deadliest_chokepoints": top_chokes[:8],
    }


def main() -> None:
    t0 = time.perf_counter()
    idx = PF1SystemIndex.load_or_build()
    best = load_bestiary_v2()

    print("[1/3] Auditing 3,564 Feats, 10 Prestige Classes & Live Combat Lift (30 fights)...")
    fp_res = audit_feats_and_prestige(idx, best)
    for k, v in fp_res["combat_proof"].items():
        print(f"   {k:22s} | Win={v['win_pct']:5.1f}% ({v['wins']}/{v['n_fights']}) | KOs={v['avg_pc_kos']:.2f} | HP={v['party_hp_rem_pct']:.1f}%")

    print("[2/3] Auditing Multi-Stage Spells Ablation (Summon + Polymorph + Mirror Image, 24 fights)...")
    ms_res = audit_multistage_spells(idx, best)
    for k, v in ms_res.items():
        print(f"   {k:22s} | Win={v['win_pct']:5.1f}% ({v['wins']}/{v['n_fights']}) | KOs={v['avg_pc_kos']:.2f} | Sum={v['summons_spawned']} Poly={v['polymorphs_cast']} Img={v['images_popped']}")

    print("[3/3] Simulating 24 Full 5-Chapter Paizo Adventure Path Campaigns (8 APs x 3 seeds, Lv 4 -> Lv 12)...")
    ap_res = audit_ap_campaigns(idx)
    for r in ap_res["ap_results"]:
        print(f"   {r['ap_title']:28s} | Clears={r['clear_pct']:5.1f}% ({r['clears']}/{r['runs']}) | Avg Rooms={r['avg_rooms']:4.1f}/10 | Choke={r['primary_chokepoint']}")

    elapsed = round(time.perf_counter() - t0, 2)
    payload = {
        "version": "4.0",
        "elapsed_s": elapsed,
        "feats_prestige": fp_res,
        "multistage_spells": ms_res,
        "ap_campaigns": ap_res,
    }
    out_p = Path("out/pf1_v4_audit.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved complete PF1e v4.0 audit to {out_p} in {elapsed:.2f}s.")


if __name__ == "__main__":
    main()
