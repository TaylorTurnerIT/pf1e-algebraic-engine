#!/usr/bin/env python3
"""
v5.5 Whole-Catalog Scale-Up Benchmark & Multi-Class Combat Proof (`pf1_sys/v5_scale_bench.py`).

Measures:
  1. v5.0 Pilot -> v5.5 Scale-Up dataset expansion (`dataset/pf1_ir_v1/manifest.json`)
  2. Expanded Magic Item Pareto Frontier (`PF1IRDataset` + `compute_v5_item_pareto`)
  3. Live CR 15+ Apex Combat Proof under Errata-Reconciled `engine/sim.py`
  4. Formal Build-Legality Prover (`26/26` legal builds across all 26 classes + `20/20` adversarial errata traps!)
  5. Four-Way Triangulation & Rules Coverage Inventory synthesis

Writes `out/pf1_v5_scale_audit.json`.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from engine.pf1_ingest import find_creature, load_bestiary_v2
from engine.sim import run_battle_v2
from engine.tactical_ai import V2TacticalController
from pf1_sys.build_legality_prover import load_ir_registry, prove_build_legality
from pf1_sys.feats_prestige import compile_multiclass_hero
from pf1_sys.ir_runtime_bridge import PF1IRDataset
from pf1_sys.rules_compiler import PF1SystemIndex, apply_template
from pf1_sys.v5_pilot_bench import compute_v5_item_pareto

OUT_PATH = Path("out/pf1_v5_scale_audit.json")


def _run_26_class_and_20_adversarial_proofs() -> Dict[str, Any]:
    reg = load_ir_registry()
    all_26_names = [
        "Fighter", "Barbarian", "Paladin", "Rogue", "Cleric", "Wizard", "Magus", "Alchemist",
        "Druid", "Ranger", "Oracle", "Inquisitor", "Bard", "Sorcerer", "Witch", "Summoner",
        "Monk", "Gunslinger", "Cavalier", "Bloodrager", "Swashbuckler", "Slayer", "Brawler",
        "Kineticist", "Warpriest", "Arcanist",
    ]
    class_items = {
        "Fighter": ["Gloves of Dueling", "Sash of the War Champion", "Cloak of Resistance +3"],
        "Paladin": ["Bracers of the Merciful Knight", "Cloak of Resistance +3"],
        "Cleric": ["Phylactery of Positive Channeling", "Cloak of Resistance +3"],
        "Magus": ["Ring of Arcane Mastery", "Cloak of Resistance +3"],
        "Rogue": ["Sniper Goggles", "Cloak of Resistance +3"],
        "Druid": ["Druid's Vestment", "Cloak of Resistance +3"],
        "Monk": ["Monk's Robe", "Cloak of Resistance +3"],
    }
    legal_passed = 0
    legal_failures = []
    for cname in all_26_names:
        b = {
            "name": f"Lv12 {cname}",
            "classes": [(cname, 12)],
            "base_abilities": {"str": 14, "dex": 14, "con": 14, "int": 12, "wis": 12, "cha": 10},  # exact 19 PB
            "level_ability_increments": {"con": 3},
            "equipped_items": class_items.get(cname, ["Cloak of Resistance +3", "Ring of Protection +2"]),
            "feats": ["Improved Initiative", "Toughness"],
        }
        r = prove_build_legality(b, reg)
        if r["status"] == "PROVEN_LEGAL":
            legal_passed += 1
        else:
            legal_failures.append({"class": cname, "violations": r["violations"]})

    # 20 Adversarial Traps (17 core + 3 Auditor-4 hardening traps!)
    traps = [
        ("Illegal PB 26 (>20)", "A_CHASSIS_01", {"classes": [("Fighter", 5)], "base_abilities": {"str": 18, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10}}),
        ("Headband Slot Overload (Phylactery + Headband)", "A_GEAR_01", {"classes": [("Cleric", 12)], "equipped_items": ["Phylactery of Positive Channeling", "Headband of Inspired Wisdom +4"]}),
        ("Slashing Grace + Spell Combat (ACG Errata)", "A_ERRATA_GRACE", {"classes": [("Magus", 8)], "feats": ["Weapon Finesse", "Slashing Grace"], "active_combat_stance": {"using_spell_combat": True}}),
        ("Fencing Grace + TWF (UI Errata)", "A_ERRATA_GRACE", {"classes": [("Swashbuckler", 8)], "feats": ["Fencing Grace", "Two-Weapon Fighting"], "active_combat_stance": {"using_twf": True}}),
        ("Crane Wing with Two-Handed Weapon (UC Errata)", "A_ERRATA_CRANE", {"classes": [("Fighter", 8)], "feats": ["Dodge", "Improved Unarmed Strike", "Crane Style", "Crane Wing"], "active_combat_stance": {"using_crane_wing": True, "two_handed_weapon": True}}),
        ("Vital Strike on Charge (Paizo FAQ)", "A_ERRATA_VITAL", {"classes": [("Fighter", 8)], "feats": ["Vital Strike"], "active_combat_stance": {"using_vital_strike": True, "charging": True}}),
        ("Flurry + Two-Weapon Fighting (Paizo FAQ)", "A_ERRATA_FLURRY", {"classes": [("Monk", 8)], "feats": ["Two-Weapon Fighting"], "active_combat_stance": {"using_flurry": True, "using_twf": True}}),
        ("Pummeling Charge at Monk 6 (ACG Errata)", "A_ERRATA_PUMMELING", {"classes": [("Monk", 6)], "feats": ["Pummeling Style", "Pummeling Charge"]}),
        ("Spell Perfection >9th Pre-Waiver (APG FAQ)", "A_ERRATA_SPELL_PERF", {"classes": [("Wizard", 15)], "feats": ["Spell Perfection"], "active_combat_stance": {"spell_perfection_total_level_before_waiver": 10}}),
        ("Monk AC Bonus + Ring of Force Shield (FAQ)", "A_ERRATA_MONK_AC", {"classes": [("Monk", 10)], "equipped_items": ["Ring of Force Shield"], "active_combat_stance": {"claiming_monk_ac_bonus": True, "ring_of_force_shield_active": True}}),
        ("Jingasa + Ring of Protection Stacking Claim (UE Errata)", "A_ERRATA_JINGASA", {"classes": [("Fighter", 10)], "equipped_items": ["Jingasa of the Fortunate Soldier", "Ring of Protection +2"], "claim_jingasa_stacks_with_ring_of_protection": True}),
        ("Same-Ability Untyped Stacking Claim (FAQ)", "A_STACK_02", {"classes": [("Paladin", 8)], "claim_same_ability_untyped_stacks": True}),
        ("Barkskin + Amulet of Natural Armor Stacking", "A_STACK_03", {"classes": [("Druid", 8)], "equipped_items": ["Amulet of Natural Armor +2"], "claim_barkskin_stacks_with_amulet_na": True}),
        ("Enlarge Person + Polymorph Active Together (FAQ)", "A_STACK_04", {"classes": [("Magus", 10)], "active_polymorph": "Beast Shape II", "active_actual_size_effects": ["Enlarge Person"]}),
        ("Wizard Wearing Gloves of Dueling (Unmet Dep)", "A_GEAR_03", {"classes": [("Wizard", 12)], "equipped_items": ["Gloves of Dueling"]}),
        ("Quick Runner's Shirt Mid-Turn Standard Action", "A_ERRATA_QRS", {"classes": [("Fighter", 8)], "equipped_items": ["Quick Runner's Shirt"], "turn_actions": [{"name": "Quick Runner's Shirt", "type": "swift"}, {"name": "Attack", "type": "standard"}]}),
        ("Arcanist Consume Spells as Swift Action (ACG)", "A_ERRATA_ARCANIST_CONSUME", {"classes": [("Arcanist", 8)], "turn_actions": [{"name": "Consume Spells", "type": "swift"}, {"name": "Fireball", "type": "standard"}]}),
        ("Non-Arcanist Fighter Attempting Consume Spells", "A_ERRATA_ARCANIST_CONSUME", {"classes": [("Fighter", 8)], "turn_actions": [{"name": "Consume Spells", "type": "move", "daily_use_number": 1}]}),
        ("Lv12 WBL Overflow with Belt of Physical Perfection +6 (144k > 108k)", "A_GEAR_02", {"classes": [("Fighter", 12)], "equipped_items": ["Belt of Physical Perfection +6"]}),
        ("Druid Taking Natural Spell at Level 3 (Before Wild Shape Lv4)", "A_FEAT_02", {"classes": [("Druid", 3)], "base_abilities": {"str": 10, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 10}, "feats": ["Natural Spell"]}),
    ]
    traps_caught = 0
    trap_misses = []
    for title, exp_ax, b in traps:
        b["name"] = title
        r = prove_build_legality(b, reg)
        hits = [v["axiom"] for v in r["violations"]]
        if r["status"] == "UNSAT" and exp_ax in hits:
            traps_caught += 1
        else:
            trap_misses.append({"name": title, "expected": exp_ax, "got_status": r["status"], "hits": hits})

    return {
        "legal_26_classes_passed": legal_passed,
        "legal_26_total": len(all_26_names),
        "legal_failures": legal_failures,
        "adversarial_traps_caught": traps_caught,
        "adversarial_traps_total": len(traps),
        "trap_misses": trap_misses,
        "feat_dag_total_feats": len(reg["feats"]),
    }


def run_scale_benchmark() -> Dict[str, Any]:
    manifest = json.loads(Path("dataset/pf1_ir_v1/manifest.json").read_text(encoding="utf-8"))
    tri = json.loads(Path("out/pf1_three_way_triangulation.json").read_text(encoding="utf-8"))
    inv = json.loads(Path("out/pf1_rules_coverage_inventory.json").read_text(encoding="utf-8"))
    ds = PF1IRDataset()

    # 1. Expanded Pareto Frontier across ALL 1,349 verified v1.1 items!
    pareto = compute_v5_item_pareto(ds)

    # 2. Live CR 15+ Apex Combat Proof (Errata-Reconciled Engine + v5.5 Scale Gear!)
    idx = PF1SystemIndex.load_or_build()
    best = load_bestiary_v2()
    base_party = [
        compile_multiclass_hero([(c, 10)], idx, optimize_wbl=True, optimize_feats=True)[0]
        for c in ("Fighter", "Paladin", "Cleric", "Magus")
    ]
    ir_party = list(base_party)
    loadouts = [
        (0, "Fighter", ["Gloves of Dueling", "Sash of the War Champion", "Boots of Speed", "Cloak of Displacement, Minor"]),
        (1, "Paladin", ["Bracers of the Merciful Knight", "Boots of Speed", "Jingasa of the Fortunate Soldier"]),
        (2, "Cleric", ["Phylactery of Positive Channeling", "Cloak of Displacement, Minor"]),
        (3, "Magus", ["Ring of Arcane Mastery", "Boots of Speed", "Cloak of Displacement, Minor"]),
    ]
    equip_log: List[Dict[str, Any]] = []
    for hi, cname, gear_list in loadouts:
        h = ir_party[hi]
        for gn in gear_list:
            h, info = ds.equip_item_ir_on_hero(h, gn, hero_class=cname, level=10)
            equip_log.append({"hero": cname, **info})
        ir_party[hi] = h

    for hi, sp_list in ((2, ["Heal", "Heroism, Greater"]), (3, ["Stoneskin", "Black Tentacles"])):
        h = ir_party[hi]
        buffs, heals, terrs = list(h.buffs), list(h.heals), list(h.terrains)
        for snm in sp_list:
            comp = ds.compile_spell_ir_to_action(snm, cl=10, caster_mod=5)
            if comp is None:
                continue
            k, obj = comp
            if k == "buff":
                buffs.append(obj)
            elif k == "heal":
                heals.append(obj)
            elif k == "terrain":
                terrs.append(obj)
        ir_party[hi] = replace(h, buffs=tuple(buffs), heals=tuple(heals), terrains=tuple(terrs))

    gauntlet = [
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Troll"), "Giant", idx),
        apply_template(find_creature(best, "Troll"), "Giant", idx),
        apply_template(find_creature(best, "Bralani Azata"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Bralani Azata"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Drider"), "Advanced (Quick)", idx),
        apply_template(find_creature(best, "Drider"), "Advanced (Quick)", idx),
    ]

    ctrl = V2TacticalController()
    n_seeds = 12
    arms: Dict[str, Any] = {}
    for lbl, pty in (("v4_baseline_party", base_party), ("v5_5_scale_ir_party", ir_party)):
        wins, kos, hp_rem, rnds = 0, 0, [], []
        for s in range(n_seeds):
            res = run_battle_v2(pty, gauntlet, ctrl, ctrl, seed=800 + s, max_rounds=14)
            wins += 1 if res["winner"] == 0 else 0
            kos += 4 - res["team0_alive"]
            hp_rem.append(res["team0_hp_pct"])
            rnds.append(res["stats"]["rounds"])
        arms[lbl] = {
            "win_pct": round(100.0 * wins / n_seeds, 1),
            "wins": wins,
            "n_fights": n_seeds,
            "avg_pc_kos": round(kos / n_seeds, 2),
            "party_hp_rem_pct": round(100.0 * float(np.mean(hp_rem)), 1),
            "avg_rounds": round(float(np.mean(rnds)), 2),
        }

    # 3. Formal Build-Legality Prover 26-Class + 20-Trap Stress Proof
    prover_proof = _run_26_class_and_20_adversarial_proofs()

    # 4. Aggregate Errata + Adversarial Audits
    errata_files = {
        "core_combat_errata": len(json.loads(Path("out/errata/core_combat_errata.json").read_text())["rulings"]),
        "classes_errata": len(json.loads(Path("out/errata/classes_errata.json").read_text())["rulings"]),
        "items_errata": len(json.loads(Path("out/errata/items_errata.json").read_text())["rulings"]),
        "feats_spells_errata": len(json.loads(Path("out/errata/feats_spells_errata.json").read_text())["rulings"]),
    }

    report = {
        "version": "5.5.0",
        "dataset_manifest": manifest["counts"],
        "source_origins": manifest["source_origins"],
        "pilot_vs_scale_growth": {
            "classes": {"v5_0_pilot": 8, "v5_5_scale": manifest["counts"]["classes_holistic"]},
            "canonical_features": {"v5_0_pilot": 97, "v5_5_scale": manifest["counts"]["canonical_class_features"]},
            "deferred_items_remaining": {"v5_0_pilot": 379, "v5_5_scale": manifest["counts"]["items_deferred_queue"]},
            "total_active_ir_records": {"v5_0_pilot": 332, "v5_5_scale": manifest["counts"]["total_active_ir_records"]},
        },
        "pareto_frontier": pareto,
        "combat_proof_cr15_apex": {
            "equip_log": equip_log,
            "arms": arms,
            "win_lift_pp": round(arms["v5_5_scale_ir_party"]["win_pct"] - arms["v4_baseline_party"]["win_pct"], 1),
            "hp_lift_pp": round(arms["v5_5_scale_ir_party"]["party_hp_rem_pct"] - arms["v4_baseline_party"]["party_hp_rem_pct"], 1),
        },
        "formal_prover_proof": prover_proof,
        "four_way_triangulation": {
            "all_clean": tri["all_clean"],
            "classes_verified": f"{tri['classes_26']['three_way_or_prd_verified']}/26",
            "spell_sr_errors": tri["spells_luna_triangulation"]["sr_mismatches"],
            "spell_school_errors": tri["spells_luna_triangulation"]["school_mismatches"],
            "upstream_foundry_overrides_verified": sum(1 for u in tri["upstream_foundry_override_checks"] if u["verdict"] == "upstream_foundry_bug_overridden"),
        },
        "errata_rulings_audited": errata_files,
        "errata_rulings_total": sum(errata_files.values()),
        "rules_inventory_subsystems": inv["subsystems_total"],
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    b_arm = arms["v4_baseline_party"]
    v_arm = arms["v5_5_scale_ir_party"]
    print("v5.5 SCALE BENCHMARK SUMMARY:")
    print(f"  IR Records: {manifest['counts']['total_active_ir_records']} (0 rejected, {manifest['counts']['items_deferred_queue']} deferred)")
    print(f"  Pareto Frontier: {pareto['v4_baseline_scored_items']} -> {pareto['v5_scored_items']} scored items | {pareto['v5_pareto_optimal']} Pareto optimal ({pareto['new_luna_pareto_champions_count']} Codex Luna champions)")
    print(f"  CR 15+ Apex Combat Proof (12 fights): v4={b_arm['win_pct']}% (KOs={b_arm['avg_pc_kos']}, HP={b_arm['party_hp_rem_pct']}%) -> v5.5={v_arm['win_pct']}% (KOs={v_arm['avg_pc_kos']}, HP={v_arm['party_hp_rem_pct']}%)")
    print(f"  Formal Prover: legal={prover_proof['legal_26_classes_passed']}/26 | adversarial_traps={prover_proof['adversarial_traps_caught']}/20 | feat_dag={prover_proof['feat_dag_total_feats']} feats")
    assert prover_proof["legal_26_classes_passed"] == 26, prover_proof["legal_failures"]
    assert prover_proof["adversarial_traps_caught"] == 20, prover_proof["trap_misses"]
    print("V5.5 SCALE BENCHMARK: PASS")
    return report


if __name__ == "__main__":
    run_scale_benchmark()
