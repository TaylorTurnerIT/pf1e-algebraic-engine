#!/usr/bin/env python3
"""Tier-1 Discovery Test Suite (Exploit-DNA Hypergraph & QD Build Illumination).

(`tests/test_discovery_tier1.py`):
- Group 1: `test_exploit_dna_hypergraph_census_and_hubs`
  Verifies `out/pf1_exploit_dna_hypergraph.json` metadata scale, all 8 Exploit-DNA
  primitives, 40 descending brokenness hubs, and `Smite Evil` in the top 5.
- Group 2: `test_hypergraph_3hop_cliques_and_cli_queries`
  Verifies 30 cross-subsystem 3-hop cliques (diversity, bonus stacking, orthogonal
  action slots, max 2 node appearances), 15 rule-conflict watchlist items, 20 macro-genes,
  and `--search ooze` / `--dna action_downgrade,non_consumable_reuse` CLI invocations.
- Group 3: `test_qd_unsat_repair_beats_blind_search_1pp`
  Verifies `out/pf1_qd_build_archive.json` (paizo_1pp, Level 12) repair telemetry,
  MAP-Elites vs. blind random search ablation, and 100% Z3 + Lean certification.
- Group 4: `test_qd_eitr_2021_archive_and_a_eitr_01_repairs`
  Verifies `out/pf1_qd_build_archive_eitr.json` (elephant_in_the_room_2021, Level 12)
  A_EITR_01 repairs, yield ablation, 10 chassis, and 100% Z3 + Lean elite certification.
- Group 5: `test_cross_class_brokenness_dna_convergence`
  Verifies cross-class brokenness DNA convergence across both rulesets (`alchemical_allocation`
  and `feral_mutagen_vivisectionist` flagged `TWEAK_OR_BAN_CANDIDATE`) plus Z3 + Lean
  certification of `top_5_surprising_discoveries` and `top_5_healthy_all_day_workhorses`.
- Group 6: `test_cegar_sealed_axiom_cracks_and_zero_archive_leaks`
  Verifies the 3 newly sealed Z3 prover axiom cracks (`Druid_MetalArmor -> A_EQUIP_03`,
  `Fighter_BoroBead -> A_ITEM_01`, `Kensai_Armor -> A_EQUIP_03`) return `PROVEN_ILLEGAL_UNSAT`
  and asserts zero rule-crack leaks across every elite in both hardened MAP-Elites archives.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
from collections import Counter
from typing import Any, Dict, List

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "out"
MINER_SCRIPT = ROOT / "pf1_sys" / "ir_hypergraph_miner.py"

DNA_PRIMITIVES = (
    "stat_substitution",
    "action_downgrade",
    "non_consumable_reuse",
    "cost_compression",
    "multiplier_or_dice_scaling",
    "trigger_chain",
    "body_multiplication",
    "defeasible_exception",
)


def _load_json(path: pathlib.Path) -> Dict[str, Any]:
    assert path.exists(), f"Missing output JSON: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_exploit_dna_hypergraph_census_and_hubs() -> None:
    data = _load_json(OUT_DIR / "pf1_exploit_dna_hypergraph.json")
    assert data["original_book_verified"] is False

    meta = data["metadata"]
    assert meta["total_entities"] >= 10000, f"Expected >= 10000 entities, got {meta['total_entities']}"
    assert meta["psrd_prose_matches"]["total"] >= 2500, (
        f"Expected >= 2500 PSRD prose matches, got {meta['psrd_prose_matches']['total']}"
    )
    assert meta["total_edges"] >= 10000, f"Expected >= 10000 edges, got {meta['total_edges']}"
    assert len(data["edges"]) == meta["total_edges"]

    primitive_totals = data["dna_census"]["primitive_totals"]
    for prim in DNA_PRIMITIVES:
        assert prim in primitive_totals, f"Missing DNA primitive {prim} in dna_census"
        assert primitive_totals[prim] > 0, f"DNA primitive {prim} count must be > 0, got {primitive_totals[prim]}"

    hubs: List[Dict[str, Any]] = data["brokenness_hubs"]
    assert len(hubs) == 40, f"Expected 40 brokenness hubs, got {len(hubs)}"

    for i in range(len(hubs) - 1):
        cur, nxt = hubs[i], hubs[i + 1]
        cur_score = (
            cur["dna_count"],
            len(cur["structured_hooks"]),
            cur["degree"],
            len(cur["target_domains"]),
        )
        nxt_score = (
            nxt["dna_count"],
            len(nxt["structured_hooks"]),
            nxt["degree"],
            len(nxt["target_domains"]),
        )
        assert cur["dna_count"] >= nxt["dna_count"], (
            f"Hub rank {cur['rank']} dna_count {cur['dna_count']} < rank {nxt['rank']} {nxt['dna_count']}"
        )
        assert cur_score >= nxt_score, f"Hub ordering violation between rank {cur['rank']} and {nxt['rank']}"

    top5_names = [h["name"] for h in hubs[:5]]
    assert "Smite Evil" in top5_names, f"Expected 'Smite Evil' in top 5 brokenness hubs, got {top5_names}"


def test_hypergraph_3hop_cliques_and_cli_queries() -> None:
    data = _load_json(OUT_DIR / "pf1_exploit_dna_hypergraph.json")

    cliques: List[Dict[str, Any]] = data["cross_subsystem_cliques"]
    assert len(cliques) == 30, f"Expected 30 cross_subsystem_cliques, got {len(cliques)}"

    node_appearances: Counter[str] = Counter()
    for clique in cliques:
        assert clique["distinct_subsystems"] == 3, f"Clique {clique['rank']} distinct_subsystems != 3"
        assert len(clique["nodes"]) == 3, f"Clique {clique['rank']} nodes len != 3"
        assert len(clique["dna_primitives"]) >= 2, f"Clique {clique['rank']} dna_primitives < 2"
        assert clique["disjoint_bonus_stack"] is True, f"Clique {clique['rank']} disjoint_bonus_stack is not True"
        assert clique["orthogonal_action_slots"] is True, (
            f"Clique {clique['rank']} orthogonal_action_slots is not True"
        )
        for node in clique["nodes"]:
            node_appearances[node["id"]] += 1

    over_used = {nid: cnt for nid, cnt in node_appearances.items() if cnt > 2}
    assert not over_used, f"Nodes appeared > 2 times across 30 cliques: {over_used}"

    assert len(data["rule_conflict_watchlist"]) == 15, (
        f"Expected 15 rule_conflict_watchlist entries, got {len(data['rule_conflict_watchlist'])}"
    )
    assert len(data["macro_genes"]) == 20, f"Expected 20 macro_genes, got {len(data['macro_genes'])}"

    res_search = subprocess.run(
        [sys.executable, str(MINER_SCRIPT), "--search", "ooze"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_search.returncode == 0, f"--search ooze failed ({res_search.returncode}): {res_search.stderr}"
    assert "Cave Druid" in res_search.stdout, (
        f"Expected 'Cave Druid' in --search ooze output, got:\n{res_search.stdout[:500]}"
    )

    res_dna = subprocess.run(
        [sys.executable, str(MINER_SCRIPT), "--dna", "action_downgrade,non_consumable_reuse"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_dna.returncode == 0, f"--dna filter failed ({res_dna.returncode}): {res_dna.stderr}"
    assert "DNA Filter:" in res_dna.stdout, f"Unexpected --dna stdout:\n{res_dna.stdout[:500]}"


def test_qd_unsat_repair_beats_blind_search_1pp() -> None:
    data = _load_json(OUT_DIR / "pf1_qd_build_archive.json")
    assert data["ruleset"] == "paizo_1pp"
    assert data["level"] == 12
    assert data["original_book_verified"] is False

    rt = data["repair_telemetry"]
    assert rt["repair_success_rate_pct"] >= 90.0, f"Expected >= 90% repair rate, got {rt['repair_success_rate_pct']}"
    assert rt["repaired_to_legal"] >= 100, f"Expected >= 100 repaired_to_legal, got {rt['repaired_to_legal']}"

    ab = data["ablation_comparison"]
    blind = ab["blind_random_search"]
    qd = ab["unsat_repaired_map_elites"]
    assert qd["legal_yield_pct"] - blind["legal_yield_pct"] >= 60.0, (
        f"Expected >= 60pt yield gain, got qd={qd['legal_yield_pct']} vs blind={blind['legal_yield_pct']}"
    )
    assert qd["archive_cells_filled"] >= 2 * blind["archive_cells_filled"], (
        f"Expected >= 2x cells filled, got qd={qd['archive_cells_filled']} vs blind={blind['archive_cells_filled']}"
    )
    assert qd["distinct_chassis_discovered"] >= 8, (
        f"Expected >= 8 distinct chassis, got {qd['distinct_chassis_discovered']}"
    )

    lc = data["lean_certification"]
    assert lc["all_elites_z3_verified"] is True
    assert lc["all_elites_lean_verified"] is True

    archive = data["map_elites_archive"]
    assert len(archive) == qd["archive_cells_filled"]
    assert len(archive) >= 20, f"Expected >= 20 elites in 1PP archive, got {len(archive)}"
    for elite in archive:
        assert elite["z3_status"] == "PROVEN_LEGAL", f"{elite['build_id']} z3_status={elite['z3_status']}"
        assert elite["lean_kernel_verified"] is True, f"{elite['build_id']} lean_kernel_verified is not True"


def test_qd_eitr_2021_archive_and_a_eitr_01_repairs() -> None:
    data = _load_json(OUT_DIR / "pf1_qd_build_archive_eitr.json")
    assert data["ruleset"] == "elephant_in_the_room_2021"
    assert data["level"] == 12
    assert data["original_book_verified"] is False

    rt = data["repair_telemetry"]
    a_eitr_01_repairs = rt["repaired_axioms_histogram"].get("A_EITR_01", 0)
    assert a_eitr_01_repairs >= 50, f"Expected A_EITR_01 repairs >= 50, got {a_eitr_01_repairs}"

    ab = data["ablation_comparison"]
    blind = ab["blind_random_search"]
    qd = ab["unsat_repaired_map_elites"]
    assert qd["legal_yield_pct"] >= 95.0, f"Expected EITR QD yield >= 95%, got {qd['legal_yield_pct']}"
    assert blind["legal_yield_pct"] <= 15.0, f"Expected EITR blind yield <= 15%, got {blind['legal_yield_pct']}"
    assert qd["distinct_chassis_discovered"] == 10, (
        f"Expected 10 distinct chassis in EITR archive, got {qd['distinct_chassis_discovered']}"
    )

    lc = data["lean_certification"]
    assert lc["all_elites_z3_verified"] is True
    assert lc["all_elites_lean_verified"] is True

    archive = data["map_elites_archive"]
    assert len(archive) >= 20, f"Expected >= 20 elites in EITR archive, got {len(archive)}"
    for elite in archive:
        assert elite["z3_status"] == "PROVEN_LEGAL", f"{elite['build_id']} z3_status={elite['z3_status']}"
        assert elite["lean_kernel_verified"] is True, f"{elite['build_id']} lean_kernel_verified is not True"


def test_cross_class_brokenness_dna_convergence() -> None:
    archive_files = (
        OUT_DIR / "pf1_qd_build_archive.json",
        OUT_DIR / "pf1_qd_build_archive_eitr.json",
    )
    for path in archive_files:
        data = _load_json(path)
        by_ability = {row["ability"]: row for row in data["cross_class_brokenness_dna"]}
        for ability in ("alchemical_allocation", "feral_mutagen_vivisectionist"):
            assert ability in by_ability, f"{path.name}: missing {ability} in cross_class_brokenness_dna"
            row = by_ability[ability]
            assert row["governance_tier"] == "TWEAK_OR_BAN_CANDIDATE", (
                f"{path.name} {ability}: expected TWEAK_OR_BAN_CANDIDATE, got {row['governance_tier']}"
            )
            assert row["mean_delta_power_index"] > 4.0, (
                f"{path.name} {ability}: expected mean_delta_power_index > 4.0, got {row['mean_delta_power_index']}"
            )
        assert by_ability["alchemical_allocation"]["mean_delta_power_index"] > 10.0, (
            f"{path.name}: expected alchemical_allocation dIdx > 10.0, "
            f"got {by_ability['alchemical_allocation']['mean_delta_power_index']}"
        )

        surprising = data["top_5_surprising_discoveries"]
        workhorses = data["top_5_healthy_all_day_workhorses"]
        assert len(surprising) == 5, f"{path.name}: expected 5 surprising discoveries, got {len(surprising)}"
        assert len(workhorses) == 5, f"{path.name}: expected 5 healthy workhorses, got {len(workhorses)}"
        for row in surprising + workhorses:
            assert row["z3_status"] == "PROVEN_LEGAL", f"{path.name} {row['build_id']} z3_status={row['z3_status']}"
            assert row["lean_kernel_verified"] is True, (
                f"{path.name} {row['build_id']} lean_kernel_verified is not True"
            )


def test_cegar_sealed_axiom_cracks_and_zero_archive_leaks() -> None:
    from pf1_sys.qd_build_illuminator import BuildGenome, _build_items_and_economy
    from pf1_sys.z3_legality_prover import (
        AlchemistBombClaim,
        BuildSpec,
        EquipmentClaim,
        PF1Catalog,
        verify_build_z3,
    )

    cat = PF1Catalog()
    traps = [
        (
            "Druid_MetalArmor",
            "A_EQUIP_03",
            BuildSpec(
                "Trap_Druid_MetalArmor",
                12,
                {"class:druid": 12},
                alignment="N",
                items=[
                    EquipmentClaim(
                        "+2 Mithral Breastplate",
                        slot="armor",
                        cost_gp=8350,
                        base_enhancement=2,
                        armor_weight="medium",
                        is_mithral=True,
                    )
                ],
            ),
        ),
        (
            "Fighter_BoroBead",
            "A_ITEM_01",
            BuildSpec(
                "Trap_Fighter_BoroBead",
                12,
                {"class:fighter": 12},
                alignment="N",
                items=[EquipmentClaim("Boro Bead (2nd)", slot="slotless", cost_gp=4000)],
            ),
        ),
        (
            "Kensai_Armor",
            "A_EQUIP_03",
            BuildSpec(
                "Trap_Kensai_Armor",
                12,
                {"class:magus": 12},
                alignment="N",
                archetypes=["Kensai"],
                items=[
                    EquipmentClaim(
                        "+2 Mithral Chain Shirt",
                        slot="armor",
                        cost_gp=5100,
                        base_enhancement=2,
                        armor_weight="light",
                        is_mithral=True,
                    )
                ],
            ),
        ),
        (
            "Alchemist4_Int8_BoroBead2",
            "A_SPELL_02",
            BuildSpec(
                "Trap_Alch4_Int8_BoroBead2",
                12,
                {"class:paladin": 8, "class:alchemist": 4},
                alignment="LG",
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 8, "wis": 10, "cha": 16},
                items=[EquipmentClaim("Boro Bead (2nd)", slot="slotless", cost_gp=4000)],
            ),
        ),
        (
            "Grenadier12_5Bombs_NoTWF_NoRS",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "Trap_Gren12_5Bombs_NoTWF_NoRS",
                12,
                {"class:alchemist": 12},
                alignment="N",
                archetypes=["Grenadier"],
                base_abilities={"str": 10, "dex": 18, "con": 12, "int": 16, "wis": 10, "cha": 8},
                feats=["Toughness", "Iron Will"],
                alchemist_bomb_claim=AlchemistBombClaim(bombs_per_round=5, uses_fast_bombs=True),
            ),
        ),
        (
            "Paladin11_Alch1_GreaterWeaponFocus",
            "A_FEAT_04",
            BuildSpec(
                "Trap_Paladin11_Alch1_GWF",
                12,
                {"class:paladin": 11, "class:alchemist": 1},
                alignment="LG",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
                feats=["Weapon Focus", "Greater Weapon Focus"],
            ),
        ),
        (
            "Paladin12_WeaponSpecialization",
            "A_FEAT_04",
            BuildSpec(
                "Trap_Paladin12_WS",
                12,
                {"class:paladin": 12},
                alignment="LG",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
                feats=["Weapon Focus", "Weapon Specialization"],
            ),
        ),
        (
            "CaveDruid5_NaturalSpell_DelayedWildShape",
            "A_FEAT_04",
            BuildSpec(
                "Trap_CaveDruid5_NaturalSpell",
                5,
                {"class:druid": 5},
                alignment="N",
                archetypes=["Cave Druid"],
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 10},
                feats=["Natural Spell"],
            ),
        ),
        (
            "Vivisectionist12_ExtraBombs",
            "A_FEAT_04",
            BuildSpec(
                "Trap_Vivisectionist12_ExtraBombs",
                12,
                {"class:alchemist": 12},
                alignment="N",
                archetypes=["Vivisectionist"],
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 14, "wis": 10, "cha": 8},
                feats=["Extra Bombs"],
            ),
        ),
        (
            "Fighter12_ExtraRage",
            "A_FEAT_04",
            BuildSpec(
                "Trap_Fighter12_ExtraRage",
                12,
                {"class:fighter": 12},
                alignment="N",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Extra Rage"],
            ),
        ),
    ]
    for label, expected_axiom, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res.get("unsat_core") or []}
        assert expected_axiom in core_ids, f"{label}: expected {expected_axiom} in {core_ids}"

    # Positive Fighter-level equivalence checks (Fighter 8 and Swashbuckler 8 legally qualify for GWF!)
    for label, spec in (
        (
            "Fighter8_Paladin4_GWF",
            BuildSpec(
                "Legal_Fighter8_Paladin4_GWF",
                12,
                {"class:fighter": 8, "class:paladin": 4},
                alignment="LG",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 14},
                feats=["Weapon Focus", "Weapon Specialization", "Greater Weapon Focus"],
            ),
        ),
        (
            "Swashbuckler8_Paladin4_GWF",
            BuildSpec(
                "Legal_Swash8_Paladin4_GWF",
                12,
                {"class:swashbuckler": 8, "class:paladin": 4},
                alignment="LG",
                base_abilities={"str": 12, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 14},
                feats=["Weapon Focus", "Weapon Specialization", "Greater Weapon Focus"],
            ),
        ),
    ):
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"

    # Verify zero rule-crack leaks across every elite in both hardened archives
    for path in (OUT_DIR / "pf1_qd_build_archive.json", OUT_DIR / "pf1_qd_build_archive_eitr.json"):
        data = _load_json(path)
        for elite in data["map_elites_archive"]:
            g = elite["genome"]
            ch = g["chassis"]
            dip = g["dip_module"]
            align = g["alignment"]
            tags = set(elite["abilities_used"])
            clvls = elite["class_levels"]

            if "alchemical_allocation" in tags:
                assert ch.startswith("alchemist"), f"{path.name}: non-Alchemist AA leak in {elite['build_id']}"
            if ch == "paladin_oath_vengeance" or dip == "dip_paladin2":
                assert align == "LG", f"{path.name}: non-LG Paladin leak in {elite['build_id']}"
            if ch == "monk_zen_archer" or dip == "dip_monk_scaled_fist1":
                assert align.startswith("L"), f"{path.name}: non-Lawful Monk leak in {elite['build_id']}"
            if ch == "druid_cave_ooze":
                assert "N" in align, f"{path.name}: non-Neutral Druid leak in {elite['build_id']}"

            obj = BuildGenome(
                chassis=ch,
                dip_module=dip,
                alignment=align,
                trait_pair=tuple(g["trait_pair"]),
                feat_package=g["feat_package"],
                consumable_mode=g["consumable_mode"],
                wbl_profile=g["wbl_profile"],
                level=g["level"],
                ruleset=g["ruleset"],
            )
            econ = _build_items_and_economy(obj, clvls, elite["feats"], overbudget_override=True)
            item_names = [it.name for it in econ["items"]]
            armor_items = [it.name for it in econ["items"] if it.slot == "armor"]

            if not ch.startswith("alchemist"):
                assert not any("boro bead" in n.lower() for n in item_names), (
                    f"{path.name}: non-Alchemist Boro Bead leak in {elite['build_id']}"
                )
            if "class:druid" in clvls:
                for an in armor_items:
                    al = an.lower()
                    assert any(nm in al for nm in ("dragonhide", "darkleaf", "ironwood", "wooden", "leather", "hide")), (
                        f"{path.name}: Druid metal armor leak in {elite['build_id']} -> {an}"
                    )
            if ch == "magus_kensai":
                assert not armor_items, f"{path.name}: Kensai armor leak in {elite['build_id']} -> {armor_items}"
            if ch == "monk_zen_archer" or dip == "dip_monk_scaled_fist1":
                assert not armor_items, f"{path.name}: Monk/Scaled Fist armor leak in {elite['build_id']} -> {armor_items}"


def test_generalized_ir_rule_shapes() -> None:
    """Verify the 4 data-driven generalized IR prerequisite rule-shape engines across unrelated classes."""
    from pf1_sys.z3_legality_prover import (
        BuildSpec,
        CombatRoutineClaim,
        EquipmentClaim,
        InheritedRuleClaim,
        PF1Catalog,
        verify_build_z3,
    )

    cat = PF1Catalog()

    # Negative traps (expected UNSAT + exact axiom_id)
    traps = [
        # Shape 1: Generic "<class> level Nth"
        (
            "Wizard12_SplitHex_RequiresWitch10",
            "A_FEAT_04",
            BuildSpec(
                "Trap_GenShape1_Wizard12_SplitHex",
                12,
                {"class:wizard": 12},
                alignment="N",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
                feats=["Split Hex"],
            ),
        ),
        (
            "Druid5_WildSpeech_RequiresDruid6",
            "A_FEAT_04",
            BuildSpec(
                "Trap_GenShape1_Druid5_WildSpeech",
                5,
                {"class:druid": 5},
                alignment="N",
                base_abilities={"str": 12, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 10},
                feats=["Wild Speech"],
            ),
        ),
        # Shape 2: Generic "<X> class feature" + IR archetype replaces_features / alters_features
        (
            "TwoHandedFighter12_AdvancedArmorTraining_ReplacedFeature",
            "A_FEAT_04",
            BuildSpec(
                "Trap_GenShape2_THF12_AdvArmorTraining",
                12,
                {"class:fighter": 12},
                alignment="N",
                archetypes=["Two-Handed Fighter"],
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Advanced Armor Training"],
            ),
        ),
        (
            "StandardCleric12_LingeringPerformance_NoBardicPerf",
            "A_FEAT_04",
            BuildSpec(
                "Trap_GenShape2_Cleric12_LingeringPerf",
                12,
                {"class:cleric": 12},
                alignment="NG",
                base_abilities={"str": 12, "dex": 10, "con": 14, "int": 10, "wis": 18, "cha": 12},
                feats=["Lingering Performance"],
            ),
        ),
        # Shape 3: Generic "ability to cast Nth-level [arcane|divine|psychic] spells" (excludes Alchemist!)
        (
            "Alchemist12_MinorSpellExpertise_ExtractsNotSpells",
            "A_FEAT_04",
            BuildSpec(
                "Trap_GenShape3_Alch12_MinorSpellExp",
                12,
                {"class:alchemist": 12},
                alignment="N",
                base_abilities={"str": 12, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 8},
                feats=["Minor Spell Expertise"],
            ),
        ),
        (
            "Wizard12_BlessedHammer_RequiresDivineSpells",
            "A_FEAT_04",
            BuildSpec(
                "Trap_GenShape3_Wizard12_BlessedHammer",
                12,
                {"class:wizard": 12},
                alignment="LG",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
                feats=["Blessed Hammer"],
            ),
        ),
        # Shape 4: Generic "<X> alignment" feat prerequisite
        (
            "LE_Fighter6_ChargeOfTheRighteous_RequiresGood",
            "A_ALIGN_01",
            BuildSpec(
                "Trap_GenShape4_LE_ChargeRighteous",
                6,
                {"class:fighter": 6},
                alignment="LE",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Charge Of The Righteous"],
            ),
        ),
        (
            "NG_Wizard6_Verify_RequiresLawfulEvil",
            "A_ALIGN_01",
            BuildSpec(
                "Trap_GenShape4_NG_Wizard6_Verify",
                6,
                {"class:wizard": 6},
                alignment="NG",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
                feats=["Verify"],
            ),
        ),
        # Polymorph Melded-Item Activation (CRB p. 212) & Natural-Attack Furious Focus (APG p. 161 FAQ)
        (
            "CaveDruid12_MeldedActivatedItem_BootsOfSpeed",
            "A_INHERIT_01",
            BuildSpec(
                "Trap_GenShape5_MeldedActivatedItem",
                12,
                {"class:druid": 12},
                alignment="N",
                archetypes=["Cave Druid"],
                items=[EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)],
                inherited_rule_claim=InheritedRuleClaim(
                    is_polymorphed_melded_gear=True,
                    claims_activated_melded_item=True,
                ),
            ),
        ),
        (
            "CaveDruid12_FuriousFocus_OnNaturalSlam",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "Trap_GenShape6_FuriousFocusNaturalSlam",
                12,
                {"class:druid": 12},
                alignment="N",
                archetypes=["Cave Druid"],
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 15, "cha": 7},
                feats=["Power Attack", "Furious Focus"],
                combat_routine=CombatRoutineClaim(
                    has_manufactured=False,
                    total_natural_attacks=1,
                    furious_focus_exempt_attacks=1,
                ),
            ),
        ),
    ]
    for label, expected_axiom, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res.get("unsat_core") or []}
        assert expected_axiom in core_ids, f"{label}: expected {expected_axiom} in {core_ids}"

    # Positive boundary, class-equivalence, and IR archetype-grant tests (must be PROVEN_LEGAL!)
    legals = [
        (
            "Witch10_Fighter2_SplitHex",
            BuildSpec(
                "Legal_GenShape1_Witch10_SplitHex",
                12,
                {"class:witch": 10, "class:fighter": 2},
                alignment="N",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
                feats=["Split Hex"],
            ),
        ),
        (
            "StandardFighter12_AdvancedArmorTraining",
            BuildSpec(
                "Legal_GenShape2_Fighter12_AdvArmorTraining",
                12,
                {"class:fighter": 12},
                alignment="N",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Advanced Armor Training"],
            ),
        ),
        (
            "EvangelistCleric12_LingeringPerformance_ArchetypeGrant",
            BuildSpec(
                "Legal_GenShape2_EvangelistCleric12_LingeringPerf",
                12,
                {"class:cleric": 12},
                alignment="NG",
                archetypes=["Evangelist"],
                base_abilities={"str": 12, "dex": 10, "con": 14, "int": 10, "wis": 18, "cha": 12},
                feats=["Lingering Performance"],
            ),
        ),
        (
            "CaveDruid7_NaturalSpell_AtL7",
            BuildSpec(
                "Legal_GenShape2_CaveDruid7_NaturalSpell",
                7,
                {"class:druid": 7},
                alignment="N",
                archetypes=["Cave Druid"],
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 10},
                feats=["Natural Spell"],
            ),
        ),
        (
            "Wizard8_MinorSpellExpertise",
            BuildSpec(
                "Legal_GenShape3_Wizard8_MinorSpellExp",
                8,
                {"class:wizard": 8},
                alignment="N",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
                feats=["Minor Spell Expertise"],
            ),
        ),
        (
            "Cleric6_BlessedHammer",
            BuildSpec(
                "Legal_GenShape3_Cleric6_BlessedHammer",
                6,
                {"class:cleric": 6},
                alignment="LG",
                base_abilities={"str": 12, "dex": 10, "con": 14, "int": 10, "wis": 18, "cha": 12},
                feats=["Blessed Hammer"],
            ),
        ),
        (
            "LG_Fighter6_ChargeOfTheRighteous",
            BuildSpec(
                "Legal_GenShape4_LG_ChargeRighteous",
                6,
                {"class:fighter": 6},
                alignment="LG",
                base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Charge Of The Righteous"],
            ),
        ),
        (
            "LE_Wizard6_Verify",
            BuildSpec(
                "Legal_GenShape4_LE_Wizard6_Verify",
                6,
                {"class:wizard": 6},
                alignment="LE",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
                feats=["Verify"],
            ),
        ),
        (
            "UMonk1_CaveDruid11_MonksRobe_UnchainedAlias",
            BuildSpec(
                "Legal_GenShape5_UMonk1_CaveDruid11_MonksRobe",
                12,
                {"class:unchained_monk": 1, "class:druid": 11},
                alignment="LN",
                race="Half-Orc",
                archetypes=["Cave Druid"],
                base_abilities={"str": 17, "dex": 14, "con": 14, "int": 10, "wis": 15, "cha": 7},
                items=[EquipmentClaim("Monk's Robe", slot="body", cost_gp=13000)],
                inherited_rule_claim=InheritedRuleClaim(
                    is_polymorphed_melded_gear=True,
                    claims_activated_melded_item=False,
                    claims_continuous_non_armor_item=True,
                ),
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_generalized_class_proficiency_auto_grants() -> None:
    """Verify generalized class-proficiency feat auto-grants (1PP, EitR, chrono, archetypes)."""
    from pf1_sys.z3_legality_prover import BuildSpec, PF1Catalog, verify_build_z3
    from pf1_sys.build_inventory import entry_to_build_spec

    cat = PF1Catalog()
    traps = [
        (
            "Wizard6_ShieldFocus_NoShieldProf",
            "A_FEAT_01",
            BuildSpec("T_Wiz_SF", 6, {"class:wizard": 6}, feats=["Shield Focus"]),
        ),
        (
            "Paladin11_TowerShieldSpecialist_NoTowerProf",
            "A_FEAT_01",
            BuildSpec("T_Pal_TSS", 11, {"class:paladin": 11}, alignment="LG", feats=["Shield Focus", "Tower Shield Specialist"]),
        ),
        (
            "Chrono_Wiz5Ftr1_ShieldFocus_L3",
            "A_FEAT_01",
            BuildSpec(
                "T_Chrono_SF",
                6,
                {"class:wizard": 5, "class:fighter": 1},
                class_progression=["class:wizard"] * 5 + ["class:fighter"],
                feats=["Shield Focus"],
                pinned_feat_levels={"Shield Focus": 3},
            ),
        ),
        (
            "EcclesitheurgeCleric6_ShieldFocus",
            "A_FEAT_01",
            BuildSpec(
                "T_Eccl_SF",
                6,
                {"class:cleric": 6},
                alignment="NG",
                archetypes=["archetype:cleric:ecclesitheurge"],
                feats=["Shield Focus"],
            ),
        ),
        (
            "Magus6_ArcaneArmorMastery_PreL7",
            "A_FEAT_01",
            BuildSpec("T_Mag6_AAM", 6, {"class:magus": 6}, feats=["Arcane Armor Training", "Arcane Armor Mastery"]),
        ),
        (
            "KensaiMagus7_ArcaneArmorTraining",
            "A_FEAT_01",
            BuildSpec(
                "T_Kensai_AAT",
                7,
                {"class:magus": 7},
                archetypes=["archetype:magus:kensai"],
                feats=["Arcane Armor Training"],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        (
            "Fighter8_ShieldFocus_AutoGranted_1PP",
            BuildSpec("P_Ftr8_SF", 8, {"class:fighter": 8}, feats=["Shield Focus", "Greater Shield Focus"]),
        ),
        (
            "Fighter11_TowerShieldSpecialist_AutoGranted",
            BuildSpec("P_Ftr11_TSS", 11, {"class:fighter": 11}, feats=["Shield Focus", "Tower Shield Specialist"]),
        ),
        (
            "Fighter8_ShieldFocus_AutoGranted_EitR",
            BuildSpec(
                "P_Ftr8_SF_EitR",
                8,
                {"class:fighter": 8},
                feats=["Shield Focus", "Greater Shield Focus"],
                use_elephant_in_the_room=True,
            ),
        ),
        (
            "Magus7_ArcaneArmorMastery_Boundary",
            BuildSpec(
                "P_Mag7_AAM",
                7,
                {"class:magus": 7},
                feats=["Arcane Armor Training", "Arcane Armor Mastery"],
                pinned_feat_levels={"Arcane Armor Training": 3, "Arcane Armor Mastery": 7},
            ),
        ),
        (
            "Chrono_Wiz5Ftr1_ShieldFocus_L6",
            BuildSpec(
                "P_Chrono_SF",
                6,
                {"class:wizard": 5, "class:fighter": 1},
                class_progression=["class:wizard"] * 5 + ["class:fighter"],
                feats=["Shield Focus"],
                pinned_feat_levels={"Shield Focus": 6},
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=True)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        assert res["lean_kernel_verified"] is True, f"{label}: Lean failed ({res.get('lean_kernel_message')})"

    import json as _json
    import pathlib as _pathlib

    std03_path = _pathlib.Path(__file__).resolve().parent.parent / "builds" / "standard_30" / "entries" / "std_03_fighter_sword_and_board.json"
    std03_spec = entry_to_build_spec(_json.loads(std03_path.read_text(encoding="utf-8")))
    std03_res = verify_build_z3(std03_spec, cat, check_lean=False)
    assert std03_res["status"] == "PROVEN_LEGAL", f"std_03 backcompat failed: {std03_res.get('unsat_core')}"


def test_round1_luna_hardening_traps_and_boundaries() -> None:
    """Round-1 Luna Proof-vs-RAW hardening: paired negative traps + positive boundary checks."""
    from pf1_sys.z3_legality_prover import (
        AbilityTypeClaim,
        BuildSpec,
        EidolonClaim,
        EquipmentClaim,
        ExploitClaim,
        InheritedRuleClaim,
        OccultClaim,
        PF1Catalog,
        PoolAndFirearmClaim,
        SummonClaim,
        verify_build_z3,
    )

    cat = PF1Catalog()
    traps = [
        (
            "R1_Kineticist_NegCon_DailyBurnOverflow",
            "A_OCCULT_01",
            BuildSpec(
                "R1_T1", 5, {"class:kineticist": 5},
                base_abilities={"str": 10, "dex": 16, "con": 6, "int": 10, "wis": 12, "cha": 10},
                occult_claim=OccultClaim(is_kineticist=True, kineticist_level=5, con_mod=-2, burn_this_round=1, total_burn_today=2, claimed_nonlethal_burn=10),
            ),
        ),
        (
            "R1_Kineticist_Multiclass_UnderreportsNonlethal",
            "A_OCCULT_01",
            BuildSpec(
                "R1_T2", 10, {"class:fighter": 5, "class:kineticist": 5},
                base_abilities={"str": 14, "dex": 16, "con": 16, "int": 10, "wis": 12, "cha": 10},
                occult_claim=OccultClaim(is_kineticist=True, kineticist_level=5, con_mod=3, burn_this_round=1, total_burn_today=2, claimed_nonlethal_burn=10),
            ),
        ),
        (
            "R1_EarlyFirearm_BrokenMisfire_ClaimsSurvived",
            "A_POOL_01",
            BuildSpec(
                "R1_T3", 5, {"class:gunslinger": 5},
                pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", is_broken=True, misfired_while_broken=True, claims_weapon_survived=True),
            ),
        ),
        (
            "R1_Eidolon_UnchainedRuleset_OverBudget",
            "A_MULTIBODY_02",
            BuildSpec(
                "R1_T4", 4, {"class:summoner": 4},
                eidolon=EidolonClaim(base_form="quadruped", natural_attacks=3, evolution_points_spent=4, ruleset="unchained"),
            ),
        ),
        (
            "R1_Summoner_TwoActiveSLAs_Rejected",
            "A_MULTIBODY_02",
            BuildSpec(
                "R1_T5", 5, {"class:summoner": 5},
                eidolon=EidolonClaim(base_form="quadruped", natural_attacks=3, evolution_points_spent=4, is_active=False),
                summon_claims=[
                    SummonClaim(spell_level=3, is_summoner_sla=True, is_active=True),
                    SummonClaim(spell_level=3, is_summoner_sla=True, is_active=True),
                ],
            ),
        ),
        (
            "R1_PfE_EvilSummon_HedgedOut",
            "A_SUMMON_01",
            BuildSpec(
                "R1_T6", 5, {"class:wizard": 5},
                summon_claims=[SummonClaim(spell_level=3, target_has_pfe=True, is_eidolon=False, is_evil_summon=True, beats_sr=False)],
            ),
        ),
        (
            "R1_SacredSummons_PartialSubtypeMismatch",
            "A_SUMMON_01",
            BuildSpec(
                "R1_T7", 5, {"class:cleric": 5},
                alignment="LG",
                feats=["Sacred Summons"],
                summon_claims=[
                    SummonClaim(
                        spell_level=3,
                        claimed_standard_action=True,
                        has_sacred_summons=True,
                        creature_matches_alignment_subtype=True,
                        caster_aura_subtypes=["lawful", "good"],
                        creature_alignment_subtypes=["good"],
                    )
                ],
            ),
        ),
        (
            "R1_ParagonSurge_NonHalfElf_Rejected",
            "A_EXPLOIT_01",
            BuildSpec(
                "R1_T8", 7, {"class:sorcerer": 7},
                race="Human",
                exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=1),
            ),
        ),
        (
            "R1_Simulacrum_ExceedsHalfSubjectHD",
            "A_EXPLOIT_01",
            BuildSpec(
                "R1_T9", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(simulacrum_recursion_depth=0, simulacrum_claimed_hd=12, simulacrum_subject_hd=20, simulacrum_caster_level=15),
            ),
        ),
        (
            "R1_NamedSLA_WrongSpell_Rejected",
            "A_ABILITY_TYPE_01",
            BuildSpec(
                "R1_T10", 5, {"class:wizard": 5},
                ability_type_claim=AbilityTypeClaim(
                    ability_kind="sp",
                    uses_for_named_spell_prereq=True,
                    required_named_spell="Mage Hand",
                    granted_sla_spells=["Dancing Lights"],
                ),
            ),
        ),
        (
            "R1_ASF_SomaticArcane_WithoutStill",
            "A_ABILITY_TYPE_01",
            BuildSpec(
                "R1_T11", 5, {"class:wizard": 5},
                ability_type_claim=AbilityTypeClaim(ability_kind="spell_arcane", has_somatic=True, is_still=False, casts_in_armor_with_asf=True),
            ),
        ),
        (
            "R1_Silence_VerbalDivine_WithoutSilent",
            "A_ABILITY_TYPE_01",
            BuildSpec(
                "R1_T12", 5, {"class:cleric": 5},
                ability_type_claim=AbilityTypeClaim(ability_kind="spell_divine", has_verbal=True, is_silent=False, casts_in_silence=True),
            ),
        ),
        (
            "R1_AMF_NonExemptSpell_Rejected",
            "A_ABILITY_TYPE_01",
            BuildSpec(
                "R1_T13", 9, {"class:wizard": 9},
                ability_type_claim=AbilityTypeClaim(ability_kind="spell_arcane", uses_inside_antimagic_field=True, amf_exempt=False),
            ),
        ),
        (
            "R1_NonMonk_Unarmed_MagicWeapon_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R1_T14", 5, {"class:fighter": 5},
                inherited_rule_claim=InheritedRuleClaim(casts_magic_weapon_on_unarmed=True, is_monk_unarmed=False),
            ),
        ),
        (
            "R1_Unarmed_Disarm_ClaimsWeaponBonus_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R1_T15", 5, {"class:fighter": 5},
                items=[EquipmentClaim("+2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2)],
                inherited_rule_claim=InheritedRuleClaim(maneuver_name="disarm", claims_weapon_specific_bonus_on_maneuver=True, uses_weapon_for_maneuver=False),
            ),
        ),
        (
            "R1_TripTraitWeapon_OnBullRush_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R1_T16", 5, {"class:fighter": 5},
                inherited_rule_claim=InheritedRuleClaim(
                    maneuver_name="bull_rush",
                    claims_weapon_specific_bonus_on_maneuver=True,
                    weapon_has_maneuver_quality=True,
                    weapon_maneuver_traits=["trip"],
                ),
            ),
        ),
    ]
    for label, expected_axiom, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected PROVEN_ILLEGAL_UNSAT, got {res['status']}"
        core = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert expected_axiom in core, f"{label}: expected {expected_axiom} in {sorted(core)}"

    legals = [
        (
            "R1_Kineticist_NegCon_DailyBurnBoundary",
            BuildSpec(
                "R1_P1", 5, {"class:kineticist": 5},
                base_abilities={"str": 10, "dex": 16, "con": 6, "int": 10, "wis": 12, "cha": 10},
                occult_claim=OccultClaim(is_kineticist=True, kineticist_level=5, con_mod=-2, burn_this_round=1, total_burn_today=1, claimed_nonlethal_burn=5),
            ),
        ),
        (
            "R1_Kineticist_Multiclass_CharLevelNonlethal",
            BuildSpec(
                "R1_P2", 10, {"class:fighter": 5, "class:kineticist": 5},
                base_abilities={"str": 14, "dex": 16, "con": 16, "int": 10, "wis": 12, "cha": 10},
                occult_claim=OccultClaim(is_kineticist=True, kineticist_level=5, con_mod=3, burn_this_round=1, total_burn_today=2, claimed_nonlethal_burn=20),
            ),
        ),
        (
            "R1_AdvancedFirearm_BrokenMisfire_Survives",
            BuildSpec(
                "R1_P3", 5, {"class:gunslinger": 5},
                pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="advanced", is_broken=True, misfired_while_broken=True, claims_weapon_survived=True),
            ),
        ),
        (
            "R1_Eidolon_UnchainedRuleset_ExactBudget3EP",
            BuildSpec(
                "R1_P4", 4, {"class:summoner": 4},
                eidolon=EidolonClaim(base_form="quadruped", natural_attacks=3, evolution_points_spent=3, ruleset="unchained"),
            ),
        ),
        (
            "R1_Summoner_SequentialInactiveSLA_Legal",
            BuildSpec(
                "R1_P5", 5, {"class:summoner": 5},
                eidolon=EidolonClaim(base_form="quadruped", natural_attacks=3, evolution_points_spent=4, is_active=False),
                summon_claims=[
                    SummonClaim(spell_level=3, is_summoner_sla=True, is_active=True),
                    SummonClaim(spell_level=3, is_summoner_sla=True, is_active=False),
                ],
            ),
        ),
        (
            "R1_PfE_GoodSummon_NotHedged",
            BuildSpec(
                "R1_P6", 5, {"class:wizard": 5},
                summon_claims=[SummonClaim(spell_level=3, target_has_pfe=True, is_eidolon=False, is_evil_summon=False, beats_sr=False)],
            ),
        ),
        (
            "R1_SacredSummons_ExactSubtypeMatch",
            BuildSpec(
                "R1_P7", 5, {"class:cleric": 5},
                alignment="LG",
                feats=["Sacred Summons"],
                summon_claims=[
                    SummonClaim(
                        spell_level=3,
                        claimed_standard_action=True,
                        has_sacred_summons=True,
                        creature_matches_alignment_subtype=True,
                        caster_aura_subtypes=["lawful", "good"],
                        creature_alignment_subtypes=["lawful", "good"],
                    )
                ],
            ),
        ),
        (
            "R1_ParagonSurge_HalfElf_SingleFeat",
            BuildSpec(
                "R1_P8", 7, {"class:sorcerer": 7},
                race="Half-Elf",
                exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=1),
            ),
        ),
        (
            "R1_Simulacrum_ExactHalfSubjectHD",
            BuildSpec(
                "R1_P9", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(simulacrum_recursion_depth=0, simulacrum_claimed_hd=10, simulacrum_subject_hd=20, simulacrum_caster_level=15),
            ),
        ),
        (
            "R1_NamedSLA_ExactMatch_Legal",
            BuildSpec(
                "R1_P10", 5, {"class:wizard": 5},
                ability_type_claim=AbilityTypeClaim(
                    ability_kind="sp",
                    uses_for_named_spell_prereq=True,
                    required_named_spell="Mage Hand",
                    granted_sla_spells=["Mage Hand"],
                ),
            ),
        ),
        (
            "R1_ASF_StillSpell_And_Silence_SilentSpell_And_AMF_WallOfForce",
            BuildSpec(
                "R1_P11", 9, {"class:wizard": 9},
                ability_type_claims=[
                    AbilityTypeClaim(ability_kind="spell_arcane", has_somatic=True, is_still=True, casts_in_armor_with_asf=True),
                    AbilityTypeClaim(ability_kind="spell_arcane", has_verbal=True, is_silent=True, casts_in_silence=True),
                    AbilityTypeClaim(ability_kind="spell_arcane", uses_inside_antimagic_field=True, amf_exempt=True),
                ],
            ),
        ),
        (
            "R1_Monk_Unarmed_MagicWeapon_And_BullRushTrait_Legal",
            BuildSpec(
                "R1_P12", 5, {"class:monk": 5},
                alignment="LG",
                inherited_rule_claims=[
                    InheritedRuleClaim(casts_magic_weapon_on_unarmed=True, is_monk_unarmed=True),
                    InheritedRuleClaim(
                        maneuver_name="bull_rush",
                        claims_weapon_specific_bonus_on_maneuver=True,
                        weapon_has_maneuver_quality=True,
                        weapon_maneuver_traits=["bull_rush"],
                    ),
                ],
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_round2_luna_hardening_traps_and_boundaries() -> None:
    """Round-2 Luna Proof-vs-RAW hardening: engine parity + Z3 generalized rule traps & boundaries."""
    from engine.maneuvers import compute_effective_maneuver_cmb
    from engine.mythic_and_pools import FirearmSpec, resolve_firearm_attack
    from engine.occult_kineticist import KineticistState, daily_burn_cap, resolve_kinetic_blast
    from pf1_sys.z3_legality_prover import (
        BuildSpec,
        CombatRoutineClaim,
        EquipmentClaim,
        ExploitClaim,
        MetamagicClaim,
        PF1Catalog,
        ShadowMagicClaim,
        verify_build_z3,
    )

    # 1. Python engine cross-layer parity with Lean/Z3 (R2-10)
    assert daily_burn_cap(-2) == 1
    assert daily_burn_cap(-4) == 0
    assert daily_burn_cap(4) == 7
    kb_multi = resolve_kinetic_blast(
        KineticistState(level=5, character_level=10, con_mod=3, dex_mod=3, current_burn=1, max_hp=90, raw_infusion_burn=2)
    )
    assert kb_multi.unhealable_nonlethal_damage == 20  # 10 char lvl * (1 prior + 1 net burn)

    adv_broken = resolve_firearm_attack(
        FirearmSpec(name="Revolver", firearm_type="advanced", is_broken=True),
        attack_bonus=10,
        target_full_ac=20,
        target_touch_ac=12,
        distance_ft=20,
        d20_roll=1,
    )
    assert adv_broken.explosion_if_misfire is False
    assert adv_broken.explosion_prob == 0.0
    assert adv_broken.roll_outcome is not None and adv_broken.roll_outcome["explosion_triggered"] is False

    early_broken = resolve_firearm_attack(
        FirearmSpec(name="Pistol", firearm_type="early", is_broken=True),
        attack_bonus=10,
        target_full_ac=20,
        target_touch_ac=12,
        distance_ft=20,
        d20_roll=1,
    )
    assert early_broken.explosion_if_misfire is True
    assert early_broken.roll_outcome is not None and early_broken.roll_outcome["explosion_triggered"] is True

    unarmed_disarm = compute_effective_maneuver_cmb(
        10, "disarm", weapon_specific_bonus=4, uses_weapon_for_maneuver=False
    )
    assert unarmed_disarm["weapon_bonus_applied"] == 0
    trip_on_grapple = compute_effective_maneuver_cmb(
        10, "grapple", weapon_specific_bonus=4, weapon_maneuver_traits=["trip"]
    )
    assert trip_on_grapple["weapon_bonus_applied"] == 0
    grapple_on_grapple = compute_effective_maneuver_cmb(
        10, "grapple", weapon_specific_bonus=4, weapon_maneuver_traits=["grapple"]
    )
    assert grapple_on_grapple["weapon_bonus_applied"] == 4

    # 2. Z3 Round-2 paired negative traps & positive boundaries
    cat = PF1Catalog()
    traps = [
        (
            "R2_MetamagicRod_4UsesExceeds3PerDay",
            "A_METAMAGIC_04",
            BuildSpec(
                "R2_T1", 9, {"class:wizard": 9},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Lesser Metamagic Rod (Empower)", slot="slotless", cost_gp=9000)],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=2, rod_used="Lesser Metamagic Rod (Empower)")
                    for _ in range(4)
                ],
            ),
        ),
        (
            "R2_MagicalLineage_AppliedToTwoDifferentSpells",
            "A_METAMAGIC_03",
            BuildSpec(
                "R2_T2", 9, {"class:wizard": 9},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                traits=["Magical Lineage"],
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=1),
                    MetamagicClaim(class_id="class:wizard", spell_name="Lightning Bolt", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=1),
                ],
            ),
        ),
        (
            "R2_ShadowConjuration_MimicLevel4_Rejected",
            "A_SPELL_01",
            BuildSpec(
                "R2_T3", 9, {"class:wizard": 9},
                shadow_magic_claims=[ShadowMagicClaim(spell_key="shadow_conjuration", mimicked_spell_level=4)],
            ),
        ),
        (
            "R2_Shades_MimicLevel9_Rejected",
            "A_SPELL_01",
            BuildSpec(
                "R2_T4", 17, {"class:wizard": 17},
                shadow_magic_claims=[ShadowMagicClaim(spell_key="shades", mimicked_spell_level=9)],
            ),
        ),
        (
            "R2_KeenSpecialAbility_AutoDetectedWithImprovedCrit",
            "A_EQUIP_01",
            BuildSpec(
                "R2_T5", 8, {"class:fighter": 8},
                feats=["Improved Critical"],
                items=[EquipmentClaim("+1 Keen Falchion", slot="weapon", cost_gp=8375, base_enhancement=1, special_abilities=["Keen"])],
            ),
        ),
        (
            "R2_TWF_LightOffhand_ZeroPenalty_Rejected",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "R2_T6", 6, {"class:fighter": 6},
                base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Two-Weapon Fighting"],
                combat_routine=CombatRoutineClaim(has_manufactured=True, uses_twf=True, offhand_is_light=True, twf_penalty=0, attack_count=3),
            ),
        ),
        (
            "R2_ParagonSurge_BareRacialHeritage_Rejected",
            "A_EXPLOIT_01",
            BuildSpec(
                "R2_T7", 7, {"class:sorcerer": 7},
                race="Human",
                feats=["Racial Heritage"],
                exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=1),
            ),
        ),
        (
            "R2_Simulacrum_ZeroSubjectHD_Rejected",
            "A_EXPLOIT_01",
            BuildSpec(
                "R2_T8", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(simulacrum_recursion_depth=0, simulacrum_claimed_hd=1, simulacrum_subject_hd=1, simulacrum_caster_level=15),
            ),
        ),
    ]
    for label, expected_axiom, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected PROVEN_ILLEGAL_UNSAT, got {res['status']}"
        core = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert expected_axiom in core, f"{label}: expected {expected_axiom} in {sorted(core)}"

    legals = [
        (
            "R2_MetamagicRod_3UsesDailyBoundary",
            BuildSpec(
                "R2_P1", 9, {"class:wizard": 9},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Lesser Metamagic Rod (Empower)", slot="slotless", cost_gp=9000)],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=2, rod_used="Lesser Metamagic Rod (Empower)")
                    for _ in range(3)
                ],
            ),
        ),
        (
            "R2_MagicalLineage_And_Wayang_TwoDistinctSpells",
            BuildSpec(
                "R2_P2", 9, {"class:wizard": 9},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                traits=["Magical Lineage", "Wayang Spellhunter"],
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=1),
                    MetamagicClaim(class_id="class:wizard", spell_name="Lightning Bolt", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=1),
                ],
            ),
        ),
        (
            "R2_ShadowSpells_All5AtExactCaps",
            BuildSpec(
                "R2_P3", 17, {"class:wizard": 17},
                shadow_magic_claims=[
                    ShadowMagicClaim(spell_key="shadow_conjuration", mimicked_spell_level=3),
                    ShadowMagicClaim(spell_key="shadow_evocation", mimicked_spell_level=4),
                    ShadowMagicClaim(spell_key="greater_shadow_conjuration", mimicked_spell_level=6),
                    ShadowMagicClaim(spell_key="greater_shadow_evocation", mimicked_spell_level=7),
                    ShadowMagicClaim(spell_key="shades", mimicked_spell_level=8),
                ],
            ),
        ),
        (
            "R2_AdditionalTraits_4TraitsLegal",
            BuildSpec(
                "R2_P4", 3, {"class:fighter": 3},
                feats=["Additional Traits"],
                traits=["Reactionary", "Indomitable Faith", "Magical Knack", "Rich Parents"],
            ),
        ),
        (
            "R2_TWF_LightOffhand_Minus2_And_BrawlerFlurry_Legal",
            BuildSpec(
                "R2_P5", 6, {"class:brawler": 6},
                base_abilities={"str": 16, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
                combat_routine=CombatRoutineClaim(has_manufactured=True, uses_flurry=True, uses_twf=True, offhand_is_light=True, twf_penalty=-2, attack_count=3),
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_round3_luna_hardening_traps_and_boundaries() -> None:
    """Round-3 Luna hardening: Lean cert soundness, fail-closed exporter, Gather Power & Amazing Initiative engine parity, Keen name, Simulacrum subject_hd, CRB Table 8-7 TWF, maneuver traits, Paragon Surge exact race."""
    from engine.occult_kineticist import KineticistState, resolve_kinetic_blast
    from engine.mythic_and_pools import MythicProfile, resolve_mythic_turn
    from pf1_sys.z3_legality_prover import (
        BuildSpec,
        CombatRoutineClaim,
        EquipmentClaim,
        ExploitClaim,
        InheritedRuleClaim,
        MetamagicClaim,
        PF1Catalog,
        _lean_slot,
        _lean_trait_cat,
        verify_build_z3,
    )

    # 1. Python engine parity checks (R3-10)
    occupied_hands = resolve_kinetic_blast(
        KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=2, gather_mode="move", hands_free=False)
    )
    assert occupied_hands.can_use_blast is False
    assert occupied_hands.blocked_reason == "gather_power_requires_both_hands_free"

    move_conflict = resolve_kinetic_blast(
        KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=2, gather_mode="move", hands_free=True, used_move_action_this_turn=True)
    )
    assert move_conflict.can_use_blast is False
    assert move_conflict.blocked_reason is not None and "conflicts_with_move_action" in move_conflict.blocked_reason

    free_gather = resolve_kinetic_blast(
        KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=2, gather_mode="move", hands_free=True, used_move_action_this_turn=False)
    )
    assert free_gather.can_use_blast is True
    assert free_gather.gather_power_reduction == 1

    ai_first = resolve_mythic_turn(MythicProfile(tier=2, mythic_power_remaining=5), use_amazing_initiative=True)
    assert ai_first.amazing_initiative_used is True and ai_first.extra_action_legal is True
    ai_second = resolve_mythic_turn(
        MythicProfile(tier=2, mythic_power_remaining=4, amazing_initiative_used_this_round=True),
        use_amazing_initiative=True,
    )
    assert ai_second.amazing_initiative_used is False
    assert ai_second.extra_action_legal is False
    assert ai_second.extra_action_blocked_reason == "amazing_initiative_already_used_this_round"

    # 2. Fail-closed Lean exporter checks (R3-03)
    for bad_slot in ("beltt", "unknown_slot"):
        raised = False
        try:
            _lean_slot(bad_slot)
        except ValueError:
            raised = True
        assert raised, f"_lean_slot({bad_slot!r}) must raise ValueError"
    assert _lean_slot("belt") == ".belt"
    bad_trait_raised = False
    try:
        _lean_trait_cat("forged_category")
    except ValueError:
        bad_trait_raised = True
    assert bad_trait_raised

    # 3. Z3 Round-3 paired negative traps & positive boundaries
    cat = PF1Catalog()
    traps = [
        (
            "R3_UnknownEquipSlot_TypoBeltt",
            "A_SLOT_01",
            BuildSpec(
                "R3_T1", 6, {"class:fighter": 6},
                items=[EquipmentClaim("Belt of Giant Strength +2", slot="beltt", cost_gp=4000)],
            ),
        ),
        (
            "R3_KeenNamedInWeaponName_WithImprovedCritical",
            "A_EQUIP_01",
            BuildSpec(
                "R3_T2", 8, {"class:fighter": 8},
                feats=["Improved Critical (Falchion)"],
                items=[EquipmentClaim("+1 Keen Falchion", slot="weapon", cost_gp=8375, base_enhancement=1, special_equiv=1)],
            ),
        ),
        (
            "R3_Simulacrum_MissingSubjectHD",
            "A_EXPLOIT_01",
            BuildSpec(
                "R3_T3", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(simulacrum_recursion_depth=0, simulacrum_claimed_hd=20, simulacrum_caster_level=15, simulacrum_subject_hd=None),
            ),
        ),
        (
            "R3_ParagonSurge_SubstringNotHalfElf",
            "A_EXPLOIT_01",
            BuildSpec(
                "R3_T4", 7, {"class:sorcerer": 7},
                race="not-half-elf",
                exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=1),
            ),
        ),
        (
            "R3_TWF_NoFeat_Minus2LightPenaltyTooLenient",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "R3_T5", 6, {"class:fighter": 6},
                combat_routine=CombatRoutineClaim(has_manufactured=True, uses_twf=True, offhand_is_light=True, twf_penalty=-2, attack_count=2),
            ),
        ),
        (
            "R3_TWF_NoFeat_Minus4NonLightPenaltyTooLenient",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "R3_T6", 6, {"class:fighter": 6},
                combat_routine=CombatRoutineClaim(has_manufactured=True, uses_twf=True, offhand_is_light=False, twf_penalty=-4, attack_count=2),
            ),
        ),
        (
            "R3_ManufacturedFullAttack_ExplicitNoHaste_ExceedsBAB",
            "A_ATTACK_ECONOMY_02",
            BuildSpec(
                "R3_T7", 1, {"class:fighter": 1},
                combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", haste_extra_kind="none", attack_count=2),
            ),
        ),
        (
            "R3_NamedRodInstance_4UsesOnOneNamedRod_TwoOwned",
            "A_METAMAGIC_04",
            BuildSpec(
                "R3_T8", 9, {"class:wizard": 9},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                items=[
                    EquipmentClaim("Lesser Metamagic Rod (Empower) A", slot="slotless", cost_gp=9000),
                    EquipmentClaim("Lesser Metamagic Rod (Empower) B", slot="slotless", cost_gp=9000),
                ],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=2, rod_used="Lesser Metamagic Rod (Empower) A")
                    for _ in range(4)
                ],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        (
            "R3_ExplicitManeuverTraits_BullRush_LegacyFlagFalse",
            BuildSpec(
                "R3_P1", 6, {"class:fighter": 6},
                inherited_rule_claim=InheritedRuleClaim(
                    claims_weapon_specific_bonus_on_maneuver=True,
                    maneuver_name="bull_rush",
                    weapon_has_maneuver_quality=False,
                    uses_weapon_for_maneuver=True,
                    weapon_maneuver_traits=["bull_rush"],
                ),
            ),
        ),
        (
            "R3_TWF_NoFeat_LegalMinus4LightPenalty",
            BuildSpec(
                "R3_P2", 6, {"class:fighter": 6},
                combat_routine=CombatRoutineClaim(has_manufactured=True, uses_twf=True, offhand_is_light=True, twf_penalty=-4, attack_count=2),
            ),
        ),
        (
            "R3_TWF_WithFeat_LegalMinus2LightPenalty",
            BuildSpec(
                "R3_P3", 6, {"class:fighter": 6},
                base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Two-Weapon Fighting"],
                combat_routine=CombatRoutineClaim(has_manufactured=True, uses_twf=True, offhand_is_light=True, twf_penalty=-2, attack_count=3),
            ),
        ),
        (
            "R3_TwoDistinctNamedRods_3UsesEachLegal",
            BuildSpec(
                "R3_P4", 11, {"class:wizard": 11},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                items=[
                    EquipmentClaim("Lesser Metamagic Rod (Empower) A", slot="slotless", cost_gp=9000),
                    EquipmentClaim("Lesser Metamagic Rod (Empower) B", slot="slotless", cost_gp=9000),
                ],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=2, rod_used="Lesser Metamagic Rod (Empower) A")
                    for _ in range(3)
                ] + [
                    MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], reducer_total=2, rod_used="Lesser Metamagic Rod (Empower) B")
                    for _ in range(3)
                ],
            ),
        ),
        (
            "R3_Simulacrum_LegalHalfSubjectHD",
            BuildSpec(
                "R3_P5", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(simulacrum_recursion_depth=0, simulacrum_claimed_hd=10, simulacrum_caster_level=15, simulacrum_subject_hd=20),
            ),
        ),
        (
            "R3_ParagonSurge_CanonicalHalfElf",
            BuildSpec(
                "R3_P6", 7, {"class:sorcerer": 7},
                race="Half-Elf",
                exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=1),
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_round4_luna_hardening_traps_and_boundaries() -> None:
    """Round-4 Luna hardening: free_hands >= 2 Gather Power, rules_compiler non-ability inherent zeroing, unranked skill prereq preservation, Eldritch Knight Diverse Training, Share Spells ownership, Extra Item Slot per-slot grant, Bloody mixed per-creature HD, Create Undead independent pool, Wildwood vs Wild Armor, Adopted single cross-race cap."""
    from engine.occult_kineticist import KineticistState, resolve_kinetic_blast
    from pf1_sys.rules_compiler import BonusLedger
    from pf1_sys.z3_legality_prover import (
        AnimateDeadClaim,
        BonusLedgerEntry,
        BuildSpec,
        CombatRoutineClaim,
        CompanionClaim,
        DefenseLedgerClaim,
        EquipmentClaim,
        PF1Catalog,
        ShareSpellsClaim,
        _parse_prereq_skills,
        verify_build_z3,
    )

    # 1. Engine & parser checks
    one_hand = resolve_kinetic_blast(
        KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=2, gather_mode="move", hands_free=True, free_hands=1)
    )
    assert one_hand.can_use_blast is False
    assert one_hand.blocked_reason == "gather_power_requires_both_hands_free"

    bl = BonusLedger()
    bl.add("ac", "inherent", 5, "Wish AC")
    bl.add("str", "inherent", 5, "Wish Str")
    assert bl.total("ac") == 0.0
    assert bl.total("str") == 5.0

    parsed_cm = _parse_prereq_skills("Knowledge (engineering) | Profession (siege engineer) 7")
    assert parsed_cm == [[("Knowledge (engineering)", 1), ("Profession (siege engineer)", 7)]]
    assert _parse_prereq_skills("Linguistics") == [[("Linguistics", 1)]]

    # 2. Z3 Round-4 paired negative traps & positive boundaries
    cat = PF1Catalog()
    traps = [
        (
            "R4_ShareSpells_SummonRejected",
            "A_MULTIBODY_03",
            BuildSpec(
                "R4_T1", 5, {"class:wizard": 5},
                share_spells_claims=[ShareSpellsClaim(spell_name="Shield", target_kind="summon", target_owned_by_caster=True, in_touch_range=True)],
            ),
        ),
        (
            "R4_ShareSpells_UnownedFamiliarRejected",
            "A_MULTIBODY_03",
            BuildSpec(
                "R4_T2", 5, {"class:wizard": 5},
                share_spells_claims=[ShareSpellsClaim(spell_name="Shield", target_kind="familiar", target_owned_by_caster=False, in_touch_range=True)],
            ),
        ),
        (
            "R4_ExtraItemSlot_HandsGrantCannotUnlockFeet",
            "A_MULTIBODY_03",
            BuildSpec(
                "R4_T3", 7, {"class:druid": 7},
                companion=CompanionClaim(
                    claimed_edl=7,
                    companion_int=3,
                    body_form="quadruped",
                    has_extra_item_slot=True,
                    feats=["Extra Item Slot (Hands)"],
                    items=[EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)],
                ),
            ),
        ),
        (
            "R4_BloodyMixedUndead_PerCreatureOverflow",
            "A_MULTIBODY_04",
            BuildSpec(
                "R4_T4", 6, {"class:cleric": 6},
                animate_dead_claim=AnimateDeadClaim(
                    caster_level=6,
                    single_cast_hd=6,
                    total_controlled_hd=20,
                    undead_creatures=[(6, "bloody"), (14, "standard")],  # 12 + 14 = 26 > 24
                ),
            ),
        ),
        (
            "R4_CreateUndead_SeparatePoolOverflow",
            "A_MULTIBODY_04",
            BuildSpec(
                "R4_T5", 11, {"class:cleric": 11},
                animate_dead_claim=AnimateDeadClaim(
                    caster_level=11,
                    single_cast_hd=10,
                    total_controlled_hd=40,
                    create_undead_hd=30,
                    create_undead_cap=22,
                ),
            ),
        ),
        (
            "R4_WildwoodArmor_DoesNotAuthorizePolymorphArmor",
            "A_INHERIT_01",
            BuildSpec(
                "R4_T6", 8, {"class:druid": 8},
                items=[EquipmentClaim("+1 Wildwood Breastplate", slot="armor", cost_gp=2000, base_enhancement=1, armor_weight="medium")],
                combat_routine=CombatRoutineClaim(polymorph_active=True),
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[BonusLedgerEntry(target="ac", btype="armor", source="wildwood_breastplate", value=6)],
                ),
            ),
        ),
        (
            "R4_Cavalier8_DoesNotCountAsFighterForGreaterWeaponFocus",
            "A_FEAT_04",
            BuildSpec(
                "R4_T7", 8, {"class:cavalier": 8},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Weapon Focus (Longsword)", "Greater Weapon Focus (Longsword)"],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        (
            "R4_ShareSpells_OwnedCompanionLegal",
            BuildSpec(
                "R4_P1", 5, {"class:druid": 5},
                companion=CompanionClaim(claimed_edl=5, companion_int=2),
                share_spells_claims=[ShareSpellsClaim(spell_name="Barkskin", target_kind="animal_companion", target_owned_by_caster=True, in_touch_range=True)],
            ),
        ),
        (
            "R4_ExtraItemSlot_HandsGrantUnlocksHands",
            BuildSpec(
                "R4_P2", 7, {"class:druid": 7},
                companion=CompanionClaim(
                    claimed_edl=7,
                    companion_int=3,
                    body_form="quadruped",
                    has_extra_item_slot=True,
                    feats=["Extra Item Slot (Hands)"],
                    items=[EquipmentClaim("Gloves of Reconnaissance", slot="hands", cost_gp=2000)],
                ),
            ),
        ),
        (
            "R4_BloodyMixedUndead_AtExactCapPlusCreateUndead",
            BuildSpec(
                "R4_P3", 11, {"class:cleric": 11},
                animate_dead_claim=AnimateDeadClaim(
                    caster_level=11,
                    single_cast_hd=10,
                    total_controlled_hd=38,
                    undead_creatures=[(6, "bloody"), (32, "standard")],  # 12 + 32 = 44 == 4*11
                    create_undead_hd=22,
                    create_undead_cap=22,
                ),
            ),
        ),
        (
            "R4_EldritchKnight_DiverseTrainingCountsAsFighterForGWF",
            BuildSpec(
                "R4_P4", 14, {"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 8},
                class_progression=["class:wizard"] * 5 + ["class:fighter"] + ["class:eldritch_knight"] * 8,
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 8},
                feats=["Weapon Focus (Longsword)", "Greater Weapon Focus (Longsword)"],
                pinned_feat_levels={"Weapon Focus (Longsword)": 7, "Greater Weapon Focus (Longsword)": 13},
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_round5_luna_hardening_traps_and_boundaries() -> None:
    """Round-5 Luna hardening: Extra Item Slot named-slot requirement, Create Undead spell access,
    Share Spells spell-target validation, Unchained Monk archetype feature canonicalization,
    canonical limb alias collision + Multiattack secondary penalty, Synthesist physical tuple requirement,
    Leadership Table 7-5 cohort cap, canonical armor proficiency weight vs explicit downgrade,
    spontaneous metamagic omitted casting time, Brew Potion CRB p. 549 claim, shadow_magic rod tier/charges,
    Kineticist Internal Buffer, and Mythic Amazing Initiative explicit feature ownership."""
    from pf1_sys.z3_legality_prover import (
        AnimateDeadClaim,
        BrewPotionClaim,
        BuildSpec,
        CohortClaim,
        CombatRoutineClaim,
        CompanionClaim,
        EidolonClaim,
        EquipmentClaim,
        MetamagicClaim,
        PF1Catalog,
        ShareSpellsClaim,
        verify_build_z3,
    )
    from engine.shadow_magic import effective_slot_level
    from engine.occult_kineticist import KineticistState, internal_buffer_cap, resolve_kinetic_blast
    from engine.mythic_and_pools import MythicProfile, resolve_mythic_turn

    # Engine checks: Shadow Magic rod tier/charge validation (R5-07 #4 & Wave 10A)
    try:
        effective_slot_level("shades", solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="lesser", metamagic_rod_charges=3)
        raise AssertionError("Expected ValueError for lesser rod on Shades")
    except ValueError as exc:
        assert "metamagic_rod_tier_lesser" in str(exc)
    try:
        effective_slot_level("shades", solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="greater", metamagic_rod_charges=0)
        raise AssertionError("Expected ValueError for 0-charge rod")
    except ValueError as exc:
        assert "metamagic_rod_no_charges" in str(exc)
    assert effective_slot_level("shades", solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="lesser", metamagic_rod_charges=3, strict_rod=False) == 10
    assert effective_slot_level("shades", solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="greater", metamagic_rod_charges=0, strict_rod=False) == 10
    assert effective_slot_level("shades", solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="greater", metamagic_rod_charges=1) == 9

    # Engine checks: Kineticist Internal Buffer cap & burn reduction (R5-10 #1)
    assert internal_buffer_cap(5) == 0 and internal_buffer_cap(6) == 1 and internal_buffer_cap(16) == 3
    k_over = resolve_kinetic_blast(KineticistState(level=6, con_mod=3, dex_mod=3, raw_infusion_burn=2, internal_buffer_spent=2))
    assert not k_over.can_use_blast and "internal_buffer_exceeds_cap" in (k_over.blocked_reason or "")
    k_ok = resolve_kinetic_blast(KineticistState(level=6, con_mod=3, dex_mod=3, raw_infusion_burn=2, internal_buffer_spent=1))
    assert k_ok.can_use_blast and k_ok.net_burn == 0

    # Engine checks: Mythic Amazing Initiative explicit feature ownership (R5-10 #3)
    m_no_feat = resolve_mythic_turn(MythicProfile(tier=2, has_amazing_initiative=False), use_amazing_initiative=True, extra_action_type="attack")
    assert not m_no_feat.extra_action_legal and m_no_feat.extra_action_blocked_reason == "amazing_initiative_feature_not_owned"
    m_with_feat = resolve_mythic_turn(MythicProfile(tier=2, has_amazing_initiative=True), use_amazing_initiative=True, extra_action_type="attack")
    assert m_with_feat.extra_action_legal

    cat = PF1Catalog()
    traps = [
        (
            "R5_GenericExtraItemSlot_CannotUnlockQuadrupedFeet",
            "A_MULTIBODY_03",
            BuildSpec(
                "R5_T1", 7, {"class:druid": 7},
                companion=CompanionClaim(
                    claimed_edl=7,
                    companion_int=3,
                    body_form="quadruped",
                    has_extra_item_slot=True,
                    feats=["Extra Item Slot"],
                    items=[EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)],
                ),
            ),
        ),
        (
            "R5_CreateUndead_WithoutSpellAccess_Rejected",
            "A_MULTIBODY_04",
            BuildSpec(
                "R5_T2", 7, {"class:cleric": 7},
                animate_dead_claim=AnimateDeadClaim(
                    caster_level=7,
                    single_cast_hd=4,
                    total_controlled_hd=10,
                    create_undead_hd=6,
                    create_undead_cap=100,
                ),
            ),
        ),
        (
            "R5_ShareSpells_NonShareableAreaSpellFireball_Rejected",
            "A_MULTIBODY_03",
            BuildSpec(
                "R5_T3", 5, {"class:wizard": 5},
                share_spells_claims=[ShareSpellsClaim(spell_name="Fireball", target_kind="familiar", target_owned_by_caster=True, in_touch_range=True)],
            ),
        ),
        (
            "R5_LimbAliasCollision_RHandVsRightHand_Rejected",
            "A_COMBAT_02",
            BuildSpec(
                "R5_T4", 5, {"class:fighter": 5},
                combat_routine=CombatRoutineClaim(
                    occupied_limbs=["r_hand"],
                    natural_attack_limbs=["right_hand"],
                ),
            ),
        ),
        (
            "R5_SecondaryNaturalPenaltyMinus2WithoutMultiattack_Rejected",
            "A_COMBAT_02",
            BuildSpec(
                "R5_T5", 5, {"class:fighter": 5},
                combat_routine=CombatRoutineClaim(
                    total_natural_attacks=3,
                    claimed_secondary_natural_penalty=-2,
                ),
            ),
        ),
        (
            "R5_LeadershipCohortAboveTable75Cap_Rejected",
            "A_MULTIBODY_04",
            BuildSpec(
                "R5_T6", 12, {"class:fighter": 12},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=10, has_leadership_feat=True, leadership_score=9),
            ),
        ),
        (
            "R5_FullPlateExplicitLightArmorDowngrade_Rejected",
            "A_EQUIP_03",
            BuildSpec(
                "R5_T7", 5, {"class:rogue": 5},
                items=[EquipmentClaim("+1 Full Plate", slot="armor", cost_gp=2650, armor_weight="light", base_enhancement=1)],
            ),
        ),
        (
            "R5_SpontaneousMetamagicOmittedCastingTime_Rejected",
            "A_METAMAGIC_01",
            BuildSpec(
                "R5_T8", 10, {"class:sorcerer": 10},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 20},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:sorcerer",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        claimed_casting_time=None,
                    )
                ],
            ),
        ),
        (
            "R5_BrewPotion_PersonalSpellShield_Rejected",
            "A_SPELL_02",
            BuildSpec(
                "R5_T9", 5, {"class:wizard": 5},
                feats=["Brew Potion"],
                brew_potion_claims=[BrewPotionClaim(spell_name="Shield", class_id="class:wizard")],
            ),
        ),
        (
            "R5_BrewPotion_Level4Spell_Rejected",
            "A_SPELL_02",
            BuildSpec(
                "R5_T10", 7, {"class:wizard": 7},
                feats=["Brew Potion"],
                brew_potion_claims=[BrewPotionClaim(spell_name="Dimension Door", class_id="class:wizard")],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        (
            "R5_LeadershipCohortAtExactTable75Cap",
            BuildSpec(
                "R5_P1", 12, {"class:fighter": 12},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=8, has_leadership_feat=True, leadership_score=12),
            ),
        ),
        (
            "R5_SpontaneousMetamagicFullRoundCastingTime",
            BuildSpec(
                "R5_P2", 10, {"class:sorcerer": 10},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 20},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:sorcerer",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        claimed_casting_time="full_round",
                    )
                ],
            ),
        ),
        (
            "R5_BrewPotion_3rdLevelNonPersonalHasteLegal",
            BuildSpec(
                "R5_P3", 5, {"class:wizard": 5},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                feats=["Brew Potion"],
                brew_potion_claims=[BrewPotionClaim(spell_name="Haste", class_id="class:wizard")],
            ),
        ),
        (
            "R5_MultiattackSecondaryMinus2Legal",
            BuildSpec(
                "R5_P4", 5, {"class:fighter": 5},
                feats=["Multiattack"],
                combat_routine=CombatRoutineClaim(
                    total_natural_attacks=3,
                    occupied_limbs=["two_hands"],
                    natural_attack_limbs=["mouth"],
                    claimed_secondary_natural_penalty=-2,
                ),
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_round6_luna_hardening_traps_and_boundaries() -> None:
    """Round-6 Luna hardening: Exact 25-row CRB Table 7-5 Leadership, non-overridable Brew Potion Personal check,
    Alchemical Allocation daily 2nd-level extract slot budget, Vermin body-form forbidden slots,
    exact subtype skill matching & Artistry/Lore unranked prereqs, unified action_kind='spring_attack' conflicts,
    1PP parameterized feat distinct-choice repeatability + Lean choiceGroup/classProgression export,
    evaluate_shadow_cast rod tier/charges, passive Blindsight zero-action illusion bypass,
    spell_slots finite hour-buff decay, and CreatureV2 explicit dex_val AoO limit."""
    import numpy as np
    from pf1_sys.z3_legality_prover import (
        BrewPotionClaim,
        BuildSpec,
        CohortClaim,
        CombatRoutineClaim,
        CompanionClaim,
        EquipmentClaim,
        InheritedRuleClaim,
        PF1Catalog,
        _parse_prereq_skills,
        verify_build_z3,
    )
    from engine.shadow_magic import evaluate_shadow_cast
    from engine.illusion_runtime import IllusionBoard, IllusoryEffect, SensoryProfile
    from engine.types import CreatureV2, UnitV2
    from engine.sim import effective_aoos_per_round
    from pf1_sys.adventuring_day_regimes import (
        GRUELING_CRAWL,
        ResourceEnduranceSpec,
        simulate_regime,
    )

    # 1. Shadow Magic evaluate_shadow_cast rod tier/charge forwarding (R6-01 #5, R6-07 #3)
    ev_bad_tier = evaluate_shadow_cast("shades", target_will_mod=5, solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="lesser", metamagic_rod_charges=3)
    assert not ev_bad_tier["legal"] and ev_bad_tier["effective_slot_level"] == 10
    ev_no_charges = evaluate_shadow_cast("shades", target_will_mod=5, solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="greater", metamagic_rod_charges=0)
    assert not ev_no_charges["legal"] and ev_no_charges["effective_slot_level"] == 10
    ev_ok_rod = evaluate_shadow_cast("shades", target_will_mod=5, solid_shadows=True, metamagic_rod=True, metamagic_rod_tier="greater", metamagic_rod_charges=1)
    assert ev_ok_rod["legal"] and ev_ok_rod["effective_slot_level"] == 9

    # 2. Passive Blindsight illusion bypass consumes ZERO actions (R6-08 #1)
    board = IllusionBoard()
    eff = IllusoryEffect(
        effect_id="ill_r6",
        spell_name="Silent Image",
        subschool="figment",
        spell_level=1,
        slot_level=1,
        caster_uid=1,
        caster_team=0,
        dc=20,
        cells={(2, 0)},
        kind="fake_creature",
    )
    board.effects["ill_r6"] = eff
    obs_spec = CreatureV2(
        name="Dragon", cr=8, ctype="dragon", size="Medium", footprint=1,
        hp=100, ac=20, touch_ac=12, fort=8, ref=8, will=8, cmd=22,
        init_mod=2, land_sq=6, fly_sq=12, reach_sq=1,
    )
    obs = UnitV2(uid=2, team=1, spec=obs_spec, x=0, y=0, hp=100)
    res_blind = board.interact_with_illusion(
        obs, "ill_r6", "study", np.random.default_rng(7),
        senses=SensoryProfile(blindsight_sq=12),
    )
    assert res_blind.disbelieved and res_blind.action_spent == "none"
    assert obs.action_budget.move_left == 1 and obs.action_budget.standard_left == 1

    # 3. Adventuring day spell_slots finite hour-buff decay (R6-10 #1)
    sp_no_decay = ResourceEnduranceSpec(
        offense_pool_kind="spell_slots", high_tier_slots=12, mid_tier_slots=12, low_tier_slots=12,
        full_tempo_dpr=100.0, nova_dpr=140.0, fallback_dpr=20.0,
        hour_buff_duration_hours=0.5, hour_buff_daily_charges=1.0, hour_buff_dpr_fraction=0.0,
    )
    sp_with_decay = ResourceEnduranceSpec(
        offense_pool_kind="spell_slots", high_tier_slots=12, mid_tier_slots=12, low_tier_slots=12,
        full_tempo_dpr=100.0, nova_dpr=140.0, fallback_dpr=20.0,
        hour_buff_duration_hours=0.5, hour_buff_daily_charges=1.0, hour_buff_dpr_fraction=0.40,
    )
    sim_base = simulate_regime(level=12, base_ac=25, base_miss_chance=0.0, spec=sp_no_decay, regime=GRUELING_CRAWL)
    sim_decay = simulate_regime(level=12, base_ac=25, base_miss_chance=0.0, spec=sp_with_decay, regime=GRUELING_CRAWL)
    assert sim_decay.effective_dpr < sim_base.effective_dpr, "spell_slots hour_buff_dpr_fraction must decay DPR"

    # 4. Combat Reflexes AoO count uses explicit dex_val over inflated init_mod (R6-04 #4)
    cr_spec = CreatureV2(
        name="Diviner", cr=10, ctype="humanoid", size="Medium", footprint=1,
        hp=70, ac=18, touch_ac=14, fort=6, ref=6, will=10, cmd=18,
        init_mod=15, land_sq=6, fly_sq=0, reach_sq=1,
        aoos_per_round=10, feats=("Combat Reflexes",), dex_val=12,
    )
    assert effective_aoos_per_round(cr_spec) == 2, f"Expected 1+1=2 AoOs for Dex 12, got {effective_aoos_per_round(cr_spec)}"

    # 5. Unranked Artistry / Lore skill prerequisite parser (R6-06 #4)
    assert _parse_prereq_skills("Artistry (philosophy) | Lore (elven)") == [[("Artistry (philosophy)", 1), ("Lore (elven)", 1)]]

    cat = PF1Catalog()
    traps = [
        (
            "R6_LeadershipScore9_Cohort7_AboveExactTable75_Rejected",
            "A_MULTIBODY_04",
            BuildSpec(
                "R6_T1", 12, {"class:fighter": 12},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=7, has_leadership_feat=True, leadership_score=9),
            ),
        ),
        (
            "R6_LeadershipScore1_Cohort1_Rejected",
            "A_MULTIBODY_04",
            BuildSpec(
                "R6_T2", 12, {"class:fighter": 12},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=1, has_leadership_feat=True, leadership_score=1),
            ),
        ),
        (
            "R6_BrewPotion_PersonalShieldWithFalseOverride_Rejected",
            "A_SPELL_02",
            BuildSpec(
                "R6_T3", 5, {"class:wizard": 5},
                feats=["Brew Potion"],
                brew_potion_claims=[BrewPotionClaim(spell_name="Shield", class_id="class:wizard", is_personal_range=False)],
            ),
        ),
        (
            "R6_AlchemicalAllocation_Level3Alchemist_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R6_T4", 3, {"class:alchemist": 3},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(alchemical_allocation_uses=1),
            ),
        ),
        (
            "R6_AlchemicalAllocation_ExceedsDaily2ndLevelSlots_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R6_T5", 4, {"class:alchemist": 4},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(alchemical_allocation_uses=3),
            ),
        ),
        (
            "R6_VerminCompanion_ForbiddenRingSlot_Rejected",
            "A_MULTIBODY_03",
            BuildSpec(
                "R6_T6", 7, {"class:druid": 7},
                companion=CompanionClaim(
                    claimed_edl=7,
                    companion_int=3,
                    body_form="vermin",
                    items=[EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000)],
                ),
            ),
        ),
        (
            "R6_ActionKindSpringAttack_WithCleave_Rejected",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "R6_T7", 6, {"class:fighter": 6},
                feats=["Power Attack", "Cleave"],
                combat_routine=CombatRoutineClaim(action_kind="spring_attack", uses_cleave=True),
            ),
        ),
        (
            "R6_ActionKindSpringAttack_WithVitalStrike1PP_Rejected",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "R6_T8", 6, {"class:fighter": 6},
                feats=["Vital Strike"],
                combat_routine=CombatRoutineClaim(action_kind="spring_attack", uses_vital_strike=True),
            ),
        ),
        (
            "R6_DuplicateParameterizedFeatSameChoice_Rejected",
            "A_FEAT_02",
            BuildSpec(
                "R6_T9", 4, {"class:fighter": 4},
                feats=["Weapon Focus (Longsword)", "Weapon Focus (Longsword)"],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        (
            "R6_LeadershipScore9_Cohort6_ExactTable75_Legal",
            False,
            BuildSpec(
                "R6_P1", 12, {"class:fighter": 12},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=6, has_leadership_feat=True, leadership_score=9),
            ),
        ),
        (
            "R6_AlchemicalAllocation_WithinDaily2ndLevelSlots_Legal",
            False,
            BuildSpec(
                "R6_P2", 4, {"class:alchemist": 4},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(alchemical_allocation_uses=2),
            ),
        ),
        (
            "R6_VerminCompanion_WithExtraItemSlotRing_Legal",
            False,
            BuildSpec(
                "R6_P3", 7, {"class:druid": 7},
                companion=CompanionClaim(
                    claimed_edl=7,
                    companion_int=3,
                    body_form="vermin",
                    has_extra_item_slot=True,
                    feats=["Extra Item Slot (ring)"],
                    items=[EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000)],
                ),
            ),
        ),
        (
            "R6_ParameterizedFeatDistinctChoices_1PP_Z3AndLeanLegal",
            True,
            BuildSpec(
                "R6_P4", 4, {"class:fighter": 4},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Weapon Focus (Longsword)", "Weapon Focus (Dagger)"],
            ),
        ),
        (
            "R6_PrestigeChronologyExportedToLean_Legal",
            True,
            BuildSpec(
                "R6_P5", 7, {"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 1},
                class_progression=["class:wizard"] * 5 + ["class:fighter", "class:eldritch_knight"],
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10},
            ),
        ),
    ]
    for label, run_lean, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=run_lean)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        if run_lean:
            assert res.get("lean_kernel_verified") is True, f"{label}: Lean kernel failed ({res.get('lean_kernel_message')})"


def test_round7_luna_hardening_traps_and_boundaries() -> None:
    """Round-7 Proof-vs-RAW hardening: FCB range, Brawler L2 flurry, Create Undead CL,
    Wand <= 4th / Scroll CL check, Wizard opposition schools (2 slots), Slotless 2x pricing,
    Lean certificate export of Alchemical Allocation / Leadership / Skill Budget, and engine parity."""
    from pf1_sys.z3_legality_prover import (
        AnimateDeadClaim,
        BuildSpec,
        CohortClaim,
        CombatRoutineClaim,
        EquipmentClaim,
        InheritedRuleClaim,
        PF1Catalog,
        verify_build_z3,
    )
    from engine.occult_kineticist import KineticistState, resolve_kinetic_blast
    from engine.shadow_magic import evaluate_shadow_cast
    from engine.illusion_runtime import IllusionBoard, build_gnome_illusionist_unit
    from engine.maneuvers import compute_effective_maneuver_cmb
    import numpy as np

    cat = PF1Catalog()
    traps = [
        (
            "R7_OutOfRangeFcbLevel_Rejected",
            "A_MODIFIER_01",
            BuildSpec(
                "R7_T1", 4, {"class:fighter": 4},
                fcb_selections=[{"level": 99, "choice": "skill"}],
            ),
        ),
        (
            "R7_BrawlerLevel1_FlurryPlusTwf_Rejected",
            "A_ATTACK_ECONOMY_03",
            BuildSpec(
                "R7_T2", 5, {"class:brawler": 1, "class:fighter": 4},
                feats=["Two-Weapon Fighting"],
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    uses_flurry=True,
                    uses_twf=True,
                    attack_count=2,
                ),
            ),
        ),
        (
            "R7_CreateUndeadUnboundCL99_Rejected",
            "A_MULTIBODY_04",
            BuildSpec(
                "R7_T3", 11, {"class:wizard": 11},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                animate_dead_claim=AnimateDeadClaim(caster_level=99, create_undead_hd=24),
            ),
        ),
        (
            "R7_Wand5thLevelSpell_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R7_T4", 9, {"class:wizard": 9},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(item_kind="wand", item_spell_level=5),
            ),
        ),
        (
            "R7_ScrollSkipCLCheckBelowItemCL_Rejected",
            "A_INHERIT_01",
            BuildSpec(
                "R7_T5", 3, {"class:wizard": 3},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(
                    item_kind="scroll",
                    item_caster_level=9,
                    claims_no_scroll_cl_check=True,
                ),
            ),
        ),
        (
            "R7_WizardOppositionSchoolDoubleSlotOverflow_Rejected",
            "A_SPELL_05",
            BuildSpec(
                "R7_T6", 5, {"class:wizard": 5},
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 14, "wis": 10, "cha": 10},
                opposition_schools=["Evocation"],
                # L5 Wizard Int 14 has 1 base + 0 bonus (need Int 16 for 3rd-lvl bonus) = 1 slot (2 w/ school spec);
                # 2 Evocation 3rd-level spells cost 2 * 2 = 4 slots -> UNSAT!
                spells_cast=[("class:wizard", "Fireball"), ("class:wizard", "Fireball")],
            ),
        ),
        (
            "R7_SlotlessCustomEnhancementUnderpriced_Rejected",
            "A_WBL_02",
            BuildSpec(
                "R7_T7", 6, {"class:fighter": 6},
                items=[EquipmentClaim("Custom +2 Lucky Stone", slot="slotless", cost_gp=4000, base_enhancement=2)],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        (
            "R7_BrawlerLevel2_FlurryPlusTwf_Legal",
            False,
            BuildSpec(
                "R7_P1", 5, {"class:brawler": 2, "class:fighter": 3},
                feats=["Two-Weapon Fighting"],
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    uses_flurry=True,
                    uses_twf=True,
                    attack_count=2,
                ),
            ),
        ),
        (
            "R7_AlchemicalAllocation_Z3AndLeanCert_Legal",
            True,
            BuildSpec(
                "R7_P2", 4, {"class:alchemist": 4},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                inherited_rule_claim=InheritedRuleClaim(alchemical_allocation_uses=2),
            ),
        ),
        (
            "R7_LeadershipAndSkills_Z3AndLeanCert_Legal",
            True,
            BuildSpec(
                "R7_P3", 12, {"class:fighter": 12},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 12},
                feats=["Leadership"],
                skill_ranks={"Perception": 12, "Climb": 12},
                cohort_claim=CohortClaim(cohort_level=6, has_leadership_feat=True, leadership_score=9),
            ),
        ),
        (
            "R7_CreateUndeadWandScrollOppositionWithinBudget_Legal",
            False,
            BuildSpec(
                "R7_P4", 11, {"class:wizard": 11},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                opposition_schools=["Evocation"],
                spells_cast=[("class:wizard", "Fireball")],
                animate_dead_claim=AnimateDeadClaim(caster_level=11, create_undead_hd=22),
                inherited_rule_claims=[
                    InheritedRuleClaim(item_kind="wand", item_spell_level=4),
                    InheritedRuleClaim(item_kind="scroll", item_caster_level=11, claims_no_scroll_cl_check=True),
                ],
                items=[EquipmentClaim("Custom +2 Lucky Stone", slot="slotless", cost_gp=8000, base_enhancement=2)],
            ),
        ),
    ]
    for label, run_lean, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=run_lean)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        if run_lean:
            assert res.get("lean_kernel_verified") is True, f"{label}: Lean kernel failed ({res.get('lean_kernel_message')})"

    # Engine parity checks (R7-10 #1, R7-10 #3, R7-07 #1/#2, R7-04 #4)
    k_move = resolve_kinetic_blast(KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=2, gather_mode="move"))
    k_alias = resolve_kinetic_blast(KineticistState(level=5, con_mod=4, dex_mod=3, raw_infusion_burn=2, gather_mode="move_action"))
    assert k_alias.can_use_blast is True and k_alias.expected_dpr == k_move.expected_dpr

    sh_overflow = evaluate_shadow_cast(
        spell_key="shades",
        target_will_mod=10,
        base_value=100.0,
        caster_stat_mod=6,
        solid_shadows=True,
        mimicked_spell_level=None,
    )
    assert sh_overflow["legal"] is False and sh_overflow["expected_value"] == 0.0

    board = IllusionBoard()
    wiz, _ = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    blaster, _ = build_gnome_illusionist_unit(uid=1, team=0, x=2, y=5, naive_blaster=True)
    glamer = board.add_illusion(wiz, "Greater Invisibility", cells={(7, 5)}, dc=20, threatening_illusion=True)
    assert glamer.threatening_illusion is False
    untrained_fig = board.add_illusion(blaster, "Silent Image", cells={(7, 5)}, dc=20, kind="fake_creature", threatening_illusion=True)
    assert untrained_fig.threatening_illusion is False
    sg_no_feat = board.trigger_shadow_gambit(blaster, untrained_fig.effect_id, wiz, np.random.default_rng(1))
    assert sg_no_feat.succeeded is False and sg_no_feat.reason == "missing_shadow_gambit_feat"

    c_trip = compute_effective_maneuver_cmb(12, "trip", weapon_specific_bonus=3)
    c_br = compute_effective_maneuver_cmb(12, "bull_rush", weapon_specific_bonus=3)
    c_br_q = compute_effective_maneuver_cmb(12, "bull_rush", weapon_specific_bonus=3, weapon_maneuver_traits=["bull_rush"])
    assert c_trip["effective_cmb"] == 15 and c_br["effective_cmb"] == 12 and c_br_q["effective_cmb"] == 15


def test_round8_luna_hardening_traps_and_boundaries() -> None:
    """Round-8 Luna hardening: Alchemical Allocation claim sum, Scroll missing CL fail-closed, textual feat proficiencies, shared-suffix class OR, mixed-OR feat prereqs, Headband associated_skills separation, FCB class validation, Synthesist fused HP/armor/actions, FamiliarClaim Z3+Lean, Leadership Table 7-5 followers Z3+Lean, track-specific prestige casting & Eldritch Scion, opposition-school metamagic slots, Brew Potion level binding, Kineticist L11 Supercharge, Illusion communicate_proof dedup / Blindsense / physical_proof figment-only / study action cost, shadow will-dist reducer forwarding."""
    import numpy as np
    from engine.illusion_runtime import IllusionBoard, SensoryProfile, build_gnome_illusionist_unit
    from engine.occult_kineticist import KineticistState, gather_power_reduction, resolve_kinetic_blast
    from engine.shadow_magic import evaluate_against_will_distribution
    from pf1_sys.z3_legality_prover import (
        BrewPotionClaim,
        BuildSpec,
        CohortClaim,
        CombatRoutineClaim,
        DefenseLedgerClaim,
        EidolonClaim,
        EquipmentClaim,
        FamiliarClaim,
        InheritedRuleClaim,
        MetamagicClaim,
        PF1Catalog,
        verify_build_z3,
    )

    cat = PF1Catalog()

    traps = [
        # R8-01 #1: Split Alchemical Allocation claims exceeding total daily 2nd-level extract slots (2 + 2 = 4 > 2 at Alch 4 Int 14)
        (
            "R8_AlchemicalAllocation_SplitClaimsSumOverCap",
            "A_INHERIT_01",
            BuildSpec(
                "R8_T1", 4, {"class:alchemist": 4},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 14, "wis": 10, "cha": 10},
                inherited_rule_claims=[
                    InheritedRuleClaim(alchemical_allocation_uses=2),
                    InheritedRuleClaim(alchemical_allocation_uses=2),
                ],
            ),
        ),
        # R8-01 #3: Scroll claims_no_scroll_cl_check=True with missing item_caster_level fails closed
        (
            "R8_Scroll_MissingCL_FailClosed",
            "A_INHERIT_01",
            BuildSpec(
                "R8_T2", 5, {"class:wizard": 5},
                inherited_rule_claim=InheritedRuleClaim(item_kind="scroll", claims_no_scroll_cl_check=True, item_caster_level=None),
            ),
        ),
        # R8-02 #1: Parameterized Weapon Focus (Longsword) on non-proficient Wizard
        (
            "R8_WeaponFocusLongsword_WizardUnproficient",
            "A_FEAT_04",
            BuildSpec(
                "R8_T3", 5, {"class:wizard": 5},
                feats=["Weapon Focus (Longsword)"],
            ),
        ),
        # R8-03 #1: Headband of Vast Intelligence +4 associated_skills cannot inflate general skill budget
        (
            "R8_HeadbandInt_CannotInflateGeneralSkillBudget",
            "A_SKILL_02",
            BuildSpec(
                "R8_T4", 4, {"class:fighter": 4},
                race="Dwarf",
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 12, "cha": 8},
                items=[EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4}, associated_skills=["Perception", "Diplomacy"])],
                # General budget = 4 * 2 = 8 ranks; Climb(4) + Swim(4) + Ride(4) = 12 > 8!
                skill_ranks={"Perception": 4, "Diplomacy": 4, "Climb": 4, "Swim": 4, "Ride": 4},
                wbl_override_gp=30000,
            ),
        ),
        # R8-03 #2: FCB naming a class the build does not take
        (
            "R8_FCB_UntakenClassRejected",
            "A_MODIFIER_01",
            BuildSpec(
                "R8_T5", 3, {"class:fighter": 3},
                fcb_selections=[{"level": 1, "class": "class:wizard", "choice": "hp"}],
            ),
        ),
        # R8-04 #3: manufactured_weapon_limbs colliding with natural_attack_limbs
        (
            "R8_ManufacturedWeaponLimbs_ClawCollision",
            "A_COMBAT_02",
            BuildSpec(
                "R8_T6", 5, {"class:fighter": 5},
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    manufactured_weapon_limbs=["r_hand"],
                    natural_attack_limbs=["right_hand"],
                ),
            ),
        ),
        # R8-04 #4: Monk Flurry + TWF rejected even on Monk/Brawler 2 when flurry_source=='monk'
        (
            "R8_MonkFlurryPlusTwf_ExplicitMonkSourceRejected",
            "A_ATTACK_ECONOMY_03",
            BuildSpec(
                "R8_T7", 5, {"class:monk": 3, "class:brawler": 2},
                alignment="LN",
                feats=["Two-Weapon Fighting"],
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    uses_flurry=True,
                    flurry_source="monk",
                    uses_twf=True,
                    attack_count=2,
                ),
            ),
        ),
        # R8-04 #5: Fortuitous non-weapon item cannot grant extra AoO
        (
            "R8_FortuitousNonWeapon_NoExtraAoO",
            "A_ATTACK_ECONOMY_01",
            BuildSpec(
                "R8_T8", 5, {"class:fighter": 5},
                base_abilities={"str": 16, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Fortuitous Cloak", slot="shoulders", cost_gp=4000)],
                combat_routine=CombatRoutineClaim(action_kind="aoo", attack_count=2),
            ),
        ),
        # R8-05 #1: Synthesist fused adding eidolon HP to permanent HP / wearing armor
        (
            "R8_SynthesistFused_PermanentHpAndArmorRejected",
            "A_EVOLUTION_01",
            BuildSpec(
                "R8_T9", 8, {"class:summoner": 8},
                archetypes=["Synthesist"],
                eidolon=EidolonClaim(
                    base_form="quadruped",
                    is_synthesist_fused=True,
                    pc_max_hp=45,
                    eidolon_max_hp=35,
                    claimed_permanent_hp=80,
                    claimed_temp_hp=0,
                    wears_armor_while_fused=True,
                    claimed_standard_actions_per_round=2,
                ),
            ),
        ),
        # R8-05 #2: Familiar claiming > half master HP or summed skill ranks
        (
            "R8_Familiar_OverHalfHpAndSummedSkillsRejected",
            "A_MULTIBODY_03",
            BuildSpec(
                "R8_T10", 10, {"class:wizard": 10},
                familiar=FamiliarClaim(master_max_hp=60, claimed_familiar_hp=31, familiar_own_ranks=2, master_ranks=10, claimed_skill_ranks=12),
            ),
        ),
        # R8-05 #5: Leadership Table 7-5 follower overflow (score 15 -> max 20 1st-level followers)
        (
            "R8_Leadership_Table75FollowersOverflow",
            "A_MULTIBODY_04",
            BuildSpec(
                "R8_T11", 15, {"class:fighter": 15},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=10, leadership_score=15, follower_counts=[21, 2, 1, 0, 0, 0]),
            ),
        ),
        # R8-09 #1: Wizard opposition-school metamagic spell doubles adjusted slot cost (L5 Wiz Int 13 has max 2 3rd-level slots; Haste(1) + Silent Scorching Ray(2) = 3 > 2!)
        (
            "R8_OppositionSchool_MetamagicDoublesAdjustedSlot",
            "A_SPELL_05",
            BuildSpec(
                "R8_T12", 5, {"class:wizard": 5},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 13, "wis": 10, "cha": 10},
                feats=["Silent Spell"],
                opposition_schools=["Evocation"],
                spells_cast=[("class:wizard", "Haste")],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Scorching Ray", original_level=2, metamagic_feats=["Silent Spell"])
                ],
            ),
        ),
        # R8-09 #2: Brew Potion omitted class_id with spoofed lower spell_level (Haste is 3rd on Wizard, cannot claim spell_level=1)
        (
            "R8_BrewPotion_OmittedClassId_SpoofedSpellLevel",
            "A_SPELL_02",
            BuildSpec(
                "R8_T13", 5, {"class:wizard": 5},
                feats=["Brew Potion"],
                brew_potion_claims=[BrewPotionClaim(spell_name="Haste", class_id="", spell_level=1)],
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        # Positive Z3 + Lean certificates covering FamiliarClaim, Leadership Table 7-5 followers, Monk AC, Headband associated_skills, gearAbilities
        (
            "R8_FamiliarAndGearAbilities_Z3AndLeanCert_Legal",
            True,
            BuildSpec(
                "R8_P1", 10, {"class:wizard": 10},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Headband of Vast Intelligence +2", slot="headband", cost_gp=4000, ability_bonuses={"int": 2}, associated_skills=["Perception"])],
                familiar=FamiliarClaim(master_max_hp=60, claimed_familiar_hp=30, familiar_own_ranks=2, master_ranks=10, claimed_skill_ranks=10),
            ),
        ),
        (
            "R8_LeadershipFollowersAndMonkAc_Z3AndLeanCert_Legal",
            True,
            BuildSpec(
                "R8_P2", 15, {"class:monk": 15},
                alignment="LN",
                base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 16, "cha": 12},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=10, leadership_score=15, follower_counts=[20, 2, 1, 0, 0, 0]),
                defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True, wearing_armor=False, using_shield=False, encumbrance_load="light"),
            ),
        ),
        (
            "R8_SynthesistFusedCombat_Legal",
            False,
            BuildSpec(
                "R8_P3", 8, {"class:summoner": 8},
                archetypes=["Synthesist"],
                eidolon=EidolonClaim(
                    base_form="quadruped",
                    is_synthesist_fused=True,
                    pc_max_hp=45,
                    eidolon_max_hp=35,
                    claimed_permanent_hp=45,
                    claimed_temp_hp=35,
                    wears_armor_while_fused=False,
                    claimed_standard_actions_per_round=1,
                ),
            ),
        ),
        (
            "R8_WeaponFocusLongsword_FighterProficient_Legal",
            False,
            BuildSpec(
                "R8_P4", 5, {"class:fighter": 5},
                feats=["Weapon Focus (Longsword)"],
            ),
        ),
        (
            "R8_HeadbandInt_GeneralPlusAssociated_Legal",
            False,
            BuildSpec(
                "R8_P5", 4, {"class:fighter": 4},
                race="Dwarf",
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 12, "cha": 8},
                items=[EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4}, associated_skills=["Perception", "Diplomacy"])],
                # General = Climb(4) + Swim(4) = 8 <= 8; Perception(4) & Diplomacy(4) covered by Headband!
                skill_ranks={"Perception": 4, "Diplomacy": 4, "Climb": 4, "Swim": 4},
                wbl_override_gp=30000,
            ),
        ),
    ]
    for label, run_lean, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=run_lean)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        if run_lean:
            assert res.get("lean_kernel_verified") is True, f"{label}: Lean kernel failed ({res.get('lean_kernel_message')})"

    # Engine parity checks (R8-10 #1, R8-01 #2, R8-07 #1..#4, R8-09 #3)
    assert gather_power_reduction("move", level=10) == 1
    assert gather_power_reduction("move", level=11) == 2
    assert gather_power_reduction("full_round", level=11) == 3
    assert gather_power_reduction("full_plus_move", level=11) == 5
    k11 = resolve_kinetic_blast(KineticistState(level=11, con_mod=5, dex_mod=4, raw_infusion_burn=4, raw_metakinesis_burn=2, gather_mode="full_plus_move"))
    assert k11.gather_power_reduction == 5 and k11.net_burn == 0

    sh_dist_ill = evaluate_against_will_distribution("shades", [8, 12], base_value=100.0, solid_shadows=True, metamagic_reducer=0)
    sh_dist_ok = evaluate_against_will_distribution("shades", [8, 12], base_value=100.0, solid_shadows=True, metamagic_reducer=1)
    assert sh_dist_ill["legal"] is False and sh_dist_ill["mean_expected_value"] == 0.0
    assert sh_dist_ok["legal"] is True and sh_dist_ok["mean_expected_value"] > 0.0

    board = IllusionBoard()
    wiz, _ = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    ally1, _ = build_gnome_illusionist_unit(uid=1, team=1, x=2, y=5)
    ally2, _ = build_gnome_illusionist_unit(uid=2, team=1, x=3, y=5)
    # R8-01 #2: Explicit slot_level=1 disables Threatening Illusion (+1 metamagic)
    cheap_fig = board.add_illusion(wiz, "Silent Image", cells={(6, 5)}, dc=25, kind="fake_creature", threatening_illusion=True, slot_level=1)
    assert cheap_fig.threatening_illusion is False
    # R8-07 #4: study with action_cost='free' rejected
    bad_study = board.interact_with_illusion(ally1, cheap_fig.effect_id, "study", np.random.default_rng(1), action_cost="free")
    assert bad_study.action_succeeded is False and bad_study.reason == "invalid_action_cost_for_study"
    # R8-07 #1: communicate_proof does not grant unlimited repeated saves to same observer
    cheap_fig.disbelieved_by.add(str(ally1.uid))
    c1 = board.communicate_proof(cheap_fig.effect_id, ally1, [ally2], np.random.default_rng(1))
    c2 = board.communicate_proof(cheap_fig.effect_id, ally1, [ally2], np.random.default_rng(2))
    assert str(ally2.uid) in c1 and len(c2) == 0
    # R8-07 #2: move_through does NOT auto-disbelieve an Invisibility glamer
    inv_eff = board.add_illusion(wiz, "Greater Invisibility", cells={(1, 5)}, dc=20)
    mt_inv = board.interact_with_illusion(ally1, inv_eff.effect_id, "move_through", np.random.default_rng(3))
    assert mt_inv.disbelieved is False and mt_inv.reason == "physical_proof_requires_figment"
    # R8-07 #3: Blindsense pinpoints invisible creature square without negating concealment
    bs_res = board.evaluate_senses(ally1, inv_eff, SensoryProfile(blindsense_sq=6), target_unit=wiz)
    assert bs_res.bypassed is False and bs_res.pinpointed_only is True and bs_res.sense_triggered == "blindsense"


def test_round9_luna_hardening_traps_and_boundaries() -> None:
    """Round-9 Luna 10-scout hardening regression traps + positive boundaries + RAW false-positive checks."""
    import numpy as np
    from engine.illusion_runtime import (
        IllusionBoard,
        SensoryProfile,
        build_gnome_illusionist_unit,
    )
    from engine.spatial import BattleMap
    from engine.occult_kineticist import KineticistState, resolve_kinetic_blast
    from engine.shadow_magic import evaluate_shadow_cast
    from pf1_sys.z3_legality_prover import (
        BrewPotionClaim,
        BuildSpec,
        CohortClaim,
        CombatRoutineClaim,
        CompanionClaim,
        DefenseLedgerClaim,
        EidolonClaim,
        EquipmentClaim,
        FamiliarClaim,
        InheritedRuleClaim,
        MetamagicClaim,
        PF1Catalog,
        ShareSpellsClaim,
        verify_build_z3,
    )

    cat = PF1Catalog()

    traps = [
        # R9-02 #1: Mixed class-feature OR feat prerequisite (Extra Grit requires Grit OR Amateur Gunslinger)
        (
            "R9_ExtraGrit_NoGritNoAmateurGunslinger_Unsat",
            "A_FEAT_04",
            BuildSpec("R9_T1", 5, {"class:fighter": 5}, feats=["Extra Grit"]),
        ),
        # R9-02 negated class-feature shape: Gunslinger cannot take Amateur Gunslinger ("no levels in a class that has the grit class feature")
        (
            "R9_AmateurGunslinger_OnGunslinger_Unsat",
            "A_FEAT_04",
            BuildSpec("R9_T1b", 5, {"class:gunslinger": 5}, feats=["Amateur Gunslinger"]),
        ),
        # R9-02 #2: Generic armor-or-shield proficiency (Fortified Armor Training on unproficient Wizard)
        (
            "R9_FortifiedArmorTraining_WizardUnproficient_Unsat",
            "A_FEAT_04",
            BuildSpec("R9_T2", 5, {"class:wizard": 5}, feats=["Fortified Armor Training"]),
        ),
        # R9-03 #1/#2: Non-Int headband or fabricated associated skill name
        (
            "R9_Headband_FabricatedAssociatedSkill_Unsat",
            "A_SKILL_02",
            BuildSpec(
                "R9_T3", 6, {"class:fighter": 6},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Headband of Vast Intelligence +2", slot="headband", cost_gp=4000, ability_bonuses={"int": 2}, associated_skills=["Quantum Basketweaving"])],
            ),
        ),
        (
            "R9_Headband_ArbitraryName_NoIntIdentity_Unsat",
            "A_SKILL_02",
            BuildSpec(
                "R9_T4", 6, {"class:fighter": 6},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Circlet of Sneaky Tricks", slot="headband", cost_gp=4000, ability_bonuses={"int": 2}, associated_skills=["Perception"])],
            ),
        ),
        # R9-03 #3: Per-class FCB count exceeds taken levels even without class_progression
        (
            "R9_FCB_PerClassExceedsLevels_NoProgression_Unsat",
            "A_MODIFIER_01",
            BuildSpec(
                "R9_T5", 5, {"class:fighter": 1, "class:wizard": 4},
                fcb_selections=[
                    {"level": 1, "class": "fighter", "choice": "hp"},
                    {"level": 2, "class": "fighter", "choice": "hp"},
                ],
            ),
        ),
        # R9-04 #1: Explicit Haste extra attack with has_haste_source=False rejected
        (
            "R9_HasteExtraAttack_Unsourced_Unsat",
            "A_COMBAT_02",
            BuildSpec(
                "R9_T6", 1, {"class:fighter": 1},
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    haste_extra_kind="manufactured",
                    has_haste_source=False,
                    attack_count=2,
                ),
            ),
        ),
        # R9-04 #3: Duplicate natural attacks on the SAME canonical limb rejected
        (
            "R9_DuplicateNaturalAttackSameLimb_Unsat",
            "A_COMBAT_02",
            BuildSpec(
                "R9_T7", 6, {"class:barbarian": 6},
                combat_routine=CombatRoutineClaim(
                    has_manufactured=False,
                    total_natural_attacks=2,
                    natural_attack_limbs=["right_hand", "r_hand"],
                ),
            ),
        ),
        # R9-04 #5: Substring "Tripwire" must NOT satisfy maneuver quality for "trip" / bull_rush
        (
            "R9_ManeuverSubstringTripwire_BullRush_Unsat",
            "A_INHERIT_01",
            BuildSpec(
                "R9_T8", 6, {"class:fighter": 6},
                items=[EquipmentClaim("+1 Bullrushy Club", slot="weapon", cost_gp=2300, base_enhancement=1)],
                inherited_rule_claim=InheritedRuleClaim(
                    maneuver_name="bull_rush",
                    claims_weapon_specific_bonus_on_maneuver=True,
                    weapon_has_maneuver_quality=True,
                ),
            ),
        ),
        # R9-05 #1: Leadership score inflated above level + Cha mod + max reputation bonus
        (
            "R9_LeadershipScore_InflatedAboveLevelPlusCha_Unsat",
            "A_MULTIBODY_04",
            BuildSpec(
                "R9_T9", 7, {"class:fighter": 7},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=5, has_leadership_feat=True, leadership_score=24),
            ),
        ),
        # R9-05 #2: Companion claimed_tricks exceeds CRB Table 3-8 cap (Int 2 -> 6 + 2 bonus = 8 at EDL 5)
        (
            "R9_CompanionTricks_ExceedsCap_Unsat",
            "A_MULTIBODY_03",
            BuildSpec(
                "R9_T10", 8, {"class:ranger": 8},
                companion=CompanionClaim(claimed_edl=5, companion_int=2, claimed_tricks=15),
            ),
        ),
        # R9-05 #4: Share Spells targeting a Leadership cohort rejected
        (
            "R9_ShareSpells_CohortTarget_Unsat",
            "A_MULTIBODY_03",
            BuildSpec(
                "R9_T11", 8, {"class:wizard": 8},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=6, has_leadership_feat=True),
                share_spells_claims=[ShareSpellsClaim(spell_name="Shield", target_kind="cohort", target_owned_by_caster=True, in_touch_range=True)],
            ),
        ),
        # R9-07 #1: Brew Potion declared spell_level disagrees with catalog level (4th-level spell declared as 1st)
        (
            "R9_BrewPotion_DeclaredLevelMismatch_Unsat",
            "A_SPELL_02",
            BuildSpec(
                "R9_T12", 8, {"class:wizard": 8},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                feats=["Brew Potion"],
                brew_potion_claims=[BrewPotionClaim(spell_name="Dimension Door", class_id="class:wizard", spell_level=1)],
            ),
        ),
        # R9-07 #3: Combined ordinary + metamagic casts at the same slot level exceed daily slots
        (
            "R9_CombinedOrdinaryAndMetamagic_ExceedsDailySlots_Unsat",
            "A_SPELL_05",
            BuildSpec(
                "R9_T13", 3, {"class:wizard": 3},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 10},
                feats=["Extend Spell"],
                # Level 3 Wizard with Int 12 gets max 1 base + 1 specialist + 0 Int bonus = 2 2nd-level slots!
                spells_cast=[("class:wizard", "Mirror Image"), ("class:wizard", "Mirror Image")],
                metamagic_claims=[
                    MetamagicClaim(class_id="class:wizard", spell_name="Mage Armor", original_level=1, metamagic_feats=["Extend Spell"]),
                ],
            ),
        ),
        # R9-08 #1: Weapon base price missing (+1 Greatsword costs 2000 + 300 + 50 = 2350 gp; 2303 gp rejected!)
        (
            "R9_WeaponBasePriceFloor_Greatsword2303gp_Unsat",
            "A_WBL_02",
            BuildSpec(
                "R9_T14", 5, {"class:fighter": 5},
                items=[EquipmentClaim("+1 Greatsword", slot="weapon", cost_gp=2303, base_enhancement=1)],
            ),
        ),
        # R9-08 #2: Adamantine weapon material surcharge missing (+1 Adamantine Greatsword requires >= 5050 gp)
        (
            "R9_AdamantineWeaponMaterialSurcharge_Unsat",
            "A_WBL_02",
            BuildSpec(
                "R9_T15", 6, {"class:fighter": 6},
                items=[EquipmentClaim("+1 Adamantine Greatsword", slot="weapon", cost_gp=2350, base_enhancement=1, material="adamantine")],
            ),
        ),
        # R9-08 #5: Non-Monk Fighter claiming Monk AC Bonus rejected in Z3
        (
            "R9_NonMonk_ClaimsMonkAcBonus_Unsat",
            "A_STACKING_01",
            BuildSpec(
                "R9_T16", 6, {"class:fighter": 6},
                defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True, wearing_armor=False, using_shield=False, encumbrance_load="light"),
            ),
        ),
    ]
    for label, expected_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res["unsat_core"]}
        assert expected_ax in core_ids, f"{label}: expected {expected_ax} in {core_ids}"

    legals = [
        # R9-02 #1 positive: Extra Grit with Amateur Gunslinger feat
        (
            "R9_ExtraGrit_ViaAmateurGunslinger_Legal",
            False,
            BuildSpec("R9_P1", 5, {"class:fighter": 5}, feats=["Amateur Gunslinger", "Extra Grit"]),
        ),
        # R9-01 #2 RAW false-positive guard: +2 Headband of Vast Intelligence grants full HD (20) ranks at L20 (CRB p. 517)!
        (
            "R9_HeadbandVastInt_FullHDRanksAtL20_Z3AndLean_Legal",
            True,
            BuildSpec(
                "R9_P2", 20, {"class:fighter": 20},
                race="Dwarf",
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
                items=[EquipmentClaim("Headband of Vast Intelligence +2", slot="headband", cost_gp=4000, ability_bonuses={"int": 2}, associated_skills=["Perception"])],
                skill_ranks={"Perception": 20, "Climb": 20, "Swim": 20},
            ),
        ),
        # R9-05 #2 RAW false-positive guard: Ranger 8 Animal Companion at EDL 5 without Boon Companion IS legal (CRB p. 64)!
        (
            "R9_Ranger8_CompanionEDL5_NoBoon_Legal",
            False,
            BuildSpec(
                "R9_P3", 8, {"class:ranger": 8},
                companion=CompanionClaim(claimed_edl=5, has_boon_companion=False, companion_int=2, claimed_tricks=8),
            ),
        ),
        # R9-06 #2/#3 RAW false-positive guard: Bard 5 -> Dragon Disciple 4 (spontaneous arcane without Sorcerer!) IS legal (CRB p. 380)!
        (
            "R9_Bard5_DragonDisciple4_Legal",
            False,
            BuildSpec(
                "R9_P4", 9, {"class:bard": 5, "class:dragon_disciple": 4},
                class_progression=["class:bard"] * 5 + ["class:dragon_disciple"] * 4,
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
                skill_ranks={"Knowledge (arcana)": 5},
                special_prereq_evidence=["draconic_language"],
                spells_cast=[("class:bard", "Haste")],
            ),
        ),
        # R9-06 #4 positive: Prestigious Spellcaster recovers Eldritch Knight level-1 dead casting level!
        (
            "R9_PrestigiousSpellcaster_RecoversEKDeadLevel_Legal",
            False,
            BuildSpec(
                "R9_P5", 7, {"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 1},
                class_progression=["class:wizard"] * 5 + ["class:fighter", "class:eldritch_knight"],
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 8},
                feats=["Favored Prestige Class", "Prestigious Spellcaster"],
                # Effective Wizard CL = 5 + 1 (recovered EK1) = 6 -> still casts 3rd-level spells legally
                spells_cast=[("class:wizard", "Fireball")],
            ),
        ),
        # R9-05 #5 / R9-01 #3 / R9-07 #4 positive: Synthesist + Metamagic + Exclusive Prestige Target full Lean kernel verification!
        (
            "R9_SynthesistFusedCombat_Z3AndLeanCert_Legal",
            True,
            BuildSpec(
                "R9_P6", 8, {"class:summoner": 8},
                archetypes=["Synthesist"],
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 14, "wis": 12, "cha": 18},
                eidolon=EidolonClaim(
                    base_form="quadruped",
                    is_synthesist_fused=True,
                    pc_max_hp=45,
                    eidolon_max_hp=35,
                    claimed_permanent_hp=45,
                    claimed_temp_hp=35,
                    wears_armor_while_fused=False,
                    claimed_standard_actions_per_round=1,
                ),
            ),
        ),
        # R9-08 #1/#2 positive: Properly priced +1 Adamantine Greatsword (2000 + 3000 + 50 = 5050 gp)
        (
            "R9_AdamantineGreatsword5050gp_Legal",
            False,
            BuildSpec(
                "R9_P7", 6, {"class:fighter": 6},
                items=[EquipmentClaim("+1 Adamantine Greatsword", slot="weapon", cost_gp=5050, base_enhancement=1, material="adamantine")],
            ),
        ),
    ]
    for label, run_lean, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=run_lean)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        if run_lean:
            assert res.get("lean_kernel_verified") is True, f"{label}: Lean kernel failed ({res.get('lean_kernel_message')})"

    # Stage 9A Engine parity checks (R9-10 #1/#2, R9-07 #5, R9-09 #2/#3, R9-01 #5)
    # R9-10 #1: nonlethal == HP is staggered & legal (matching Tier5Unified.lean:99), > HP is blocked
    kin_eq = resolve_kinetic_blast(KineticistState(level=5, con_mod=3, dex_mod=3, max_hp=25, current_burn=4, raw_infusion_burn=2))
    assert kin_eq.can_use_blast is True and kin_eq.unhealable_nonlethal_damage == 25
    kin_over = resolve_kinetic_blast(KineticistState(level=5, con_mod=3, dex_mod=3, max_hp=25, current_burn=5, raw_infusion_burn=2))
    assert kin_over.can_use_blast is False and kin_over.unhealable_nonlethal_damage == 30 and "burn_nonlethal_ko" in (kin_over.blocked_reason or "")

    # R9-07 #5: Non-finite or negative base_value rejected in shadow_magic
    for bad_val in (-1.0, float("nan"), float("inf")):
        raised = False
        try:
            evaluate_shadow_cast("shadow_evocation", target_will_mod=5, base_value=bad_val)
        except ValueError:
            raised = True
        assert raised, f"evaluate_shadow_cast must reject base_value={bad_val}"

    # R9-09 #2/#3 & R9-01 #5: Casting another spell drops active concentration; solid wall blocks Scent LoS; move_through spends move action
    board = IllusionBoard()
    wiz, _ = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    obs, _ = build_gnome_illusionist_unit(uid=1, team=1, x=4, y=5)
    eff1 = board.add_illusion(wiz, "Silent Image", cells={(2, 5)}, dc=20, kind="fake_creature")
    assert eff1.is_concentrating is True
    board.add_illusion(wiz, "Mirror Image", cells={(1, 5)}, dc=20, kind="glamer")
    assert eff1.is_concentrating is False

    bmap = BattleMap(width=10, height=10, walls=frozenset((3, wy) for wy in range(10)))
    fig_wall = board.add_illusion(wiz, "Silent Image", cells={(2, 5)}, dc=20, kind="fake_creature")
    scent_blocked = board.evaluate_senses(obs, fig_wall, SensoryProfile(scent=True, scent_range_sq=6), bmap=bmap)
    assert scent_blocked.bypassed is False and scent_blocked.provides_evidence is False and scent_blocked.reason == "illusion_holds"
    scent_open = board.evaluate_senses(obs, fig_wall, SensoryProfile(scent=True, scent_range_sq=6), bmap=BattleMap(width=10, height=10))
    assert scent_open.bypassed is False and scent_open.provides_evidence is True and scent_open.sense_triggered == "scent"
    bad_mt = board.interact_with_illusion(obs, fig_wall.effect_id, "move_through", np.random.default_rng(1), action_cost="free")
    assert bad_mt.action_succeeded is False and bad_mt.reason == "invalid_action_cost_for_move_through"


def test_round10_luna_hardening_traps_and_boundaries():
    """Round-10 Luna Proof-vs-RAW hardening regression traps, positive boundaries, Lean parity & engine checks."""
    import numpy as np
    from engine.illusion_runtime import IllusionBoard, SensoryProfile, build_gnome_illusionist_unit
    from engine.maneuvers import resolve_combat_maneuver
    from engine.shadow_magic import evaluate_shadow_cast
    from engine.sim import BattleMap
    from pf1_sys.z3_legality_prover import (
        BuildSpec,
        CohortClaim,
        CombatRoutineClaim,
        DefenseLedgerClaim,
        EquipmentClaim,
        MetamagicClaim,
        PF1Catalog,
        ShareSpellsClaim,
        verify_build_z3,
    )

    cat = PF1Catalog()
    traps = [
        # R10-03 #1: Dict FCB omitting 'class' in multiclass build cannot bypass class validation
        (
            "R10_DictFcbOmitsClassMulticlass_Unsat",
            "A_MODIFIER_01",
            BuildSpec(
                "R10_T1", 6, {"class:fighter": 3, "class:wizard": 3},
                fcb_selections=[{"level": 1, "choice": "skill"}],
            ),
        ),
        # R10-04 #1/#2: Explicit Haste extra attack with no Haste source rejected even when has_haste_source=None
        (
            "R10_HasteExtraManufacturedNoSource_Unsat",
            "A_COMBAT_02",
            BuildSpec(
                "R10_T2", 1, {"class:fighter": 1},
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    haste_extra_kind="manufactured",
                    attack_count=2,
                ),
            ),
        ),
        # R10-04 #1: Unrelated item containing substring 'haste' does not count as Haste source
        (
            "R10_HasteExtraUnrelatedItemName_Unsat",
            "A_COMBAT_02",
            BuildSpec(
                "R10_T3", 4, {"class:fighter": 4},
                items=[EquipmentClaim("Ring of Haste-Resistance", slot="ring", cost_gp=4000)],
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    haste_extra_kind="manufactured",
                    attack_count=2,
                ),
            ),
        ),
        # R10-05 #1: Ranger level 1 does not yet have an Animal Companion for Share Spells (unlocks at level 4)
        (
            "R10_ShareSpellsRangerLvl1_Unsat",
            "A_MULTIBODY_03",
            BuildSpec(
                "R10_T4", 1, {"class:ranger": 1},
                share_spells_claims=[ShareSpellsClaim(spell_name="Longstrider", target_kind="animal_companion")],
            ),
        ),
        # R10-05 #1: Paladin level 4 does not yet have Divine Bond mount for Share Spells (unlocks at level 5)
        (
            "R10_ShareSpellsPaladinLvl4_Unsat",
            "A_MULTIBODY_03",
            BuildSpec(
                "R10_T5", 4, {"class:paladin": 4}, alignment="LG",
                share_spells_claims=[ShareSpellsClaim(spell_name="Divine Favor", target_kind="mount")],
            ),
        ),
        # R10-05 #2: Leadership cohort level 18 rejected even when leadership_score is omitted (CRB Table 7-5 max 17)
        (
            "R10_CohortLevel18NoScore_Unsat",
            "A_MULTIBODY_04",
            BuildSpec(
                "R10_T6", 20, {"class:fighter": 20},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=18, leadership_score=None),
            ),
        ),
        # R10-06 #1: Prestigious Spellcaster bound to favored prestige class (Eldritch Knight has only 1 dead level)
        (
            "R10_PrestigiousSpellcasterWrongFavoredClass_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "R10_T7", 8,
                {"class:wizard": 5, "class:eldritch_knight": 2, "class:dragon_disciple": 1},
                base_abilities={"str": 10, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 12},
                feats=["Martial Weapon Proficiency", "Favored Prestige Class (Eldritch Knight)", "Prestigious Spellcaster", "Prestigious Spellcaster"],
            ),
        ),
        # R10-06 #1: Unparameterized Favored Prestige Class only favors ONE prestige class (max single dead = 1)
        (
            "R10_PrestigiousSpellcasterSplitAcrossTwoPrestige_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "R10_T8", 8,
                {"class:wizard": 5, "class:eldritch_knight": 2, "class:dragon_disciple": 1},
                base_abilities={"str": 10, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 12},
                feats=["Martial Weapon Proficiency", "Favored Prestige Class", "Prestigious Spellcaster", "Prestigious Spellcaster"],
            ),
        ),
        # R10-07 #1: metamagic_adjustments cannot undercut catalog Empower (+2) via [] or [0]
        (
            "R10_MetamagicAdjustmentsUndercut_Unsat",
            "A_METAMAGIC_01",
            BuildSpec(
                "R10_T9", 5, {"class:wizard": 5},
                base_abilities={"str": 8, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 10},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        metamagic_adjustments=[],
                    )
                ],
            ),
        ),
        # R10-07 #2: Sorcerer cannot bypass spontaneous full-round casting time via is_spontaneous_caster=False
        (
            "R10_SorcererSuppressesSpontaneousCastingTime_Unsat",
            "A_METAMAGIC_01",
            BuildSpec(
                "R10_T10", 10, {"class:sorcerer": 10},
                base_abilities={"str": 8, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 20},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:sorcerer",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        is_spontaneous_caster=False,
                        claimed_casting_time="standard",
                    )
                ],
            ),
        ),
        # R10-08 #3: Z3 enforces parity with Lean's 2,000,000 gp WBL override ceiling
        (
            "R10_WblOverrideAbove2M_Unsat",
            "A_WBL_01",
            BuildSpec("R10_T11", 20, {"class:fighter": 20}, wbl_override_gp=5_000_000),
        ),
        # R10-06 #2: Dragon Disciple cannot advance Bloodrager 1 before Bloodrager unlocks 1st-level casting at level 4
        (
            "R10_DragonDiscipleCannotAdvanceBloodrager1_Unsat",
            "A_SPELL_03",
            BuildSpec(
                "R10_T12", 10,
                {"class:bloodrager": 1, "class:bard": 5, "class:dragon_disciple": 4},
                class_progression=["class:bard"] * 5 + ["class:bloodrager"] + ["class:dragon_disciple"] * 4,
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 18},
                skill_ranks={"Knowledge (arcana)": 5},
                special_prereq_evidence={"draconic_language"},
                spells_cast=[("class:bloodrager", "Shield")],
            ),
        ),
    ]
    for label, exp_ax, spec in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert exp_ax in core_ids, f"{label}: expected {exp_ax}, got {core_ids}"

    legals = [
        # R10-03 #1 positive: Single-class Fighter dict FCB omitting 'class' auto-resolves cleanly
        (
            "R10_DictFcbAutoResolvesSingleClass_Legal",
            False,
            BuildSpec("R10_P1", 3, {"class:fighter": 3}, fcb_selections=[{"level": 1, "choice": "skill"}]),
        ),
        # R10-04 #1/#2 positive: Verified Boots of Speed grants +1 manufactured Haste attack
        (
            "R10_HasteWithBootsOfSpeed_Legal",
            False,
            BuildSpec(
                "R10_P2", 1, {"class:fighter": 1},
                wbl_override_gp=20000,
                items=[EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)],
                combat_routine=CombatRoutineClaim(
                    has_manufactured=True,
                    action_kind="full_attack",
                    haste_extra_kind="manufactured",
                    attack_count=2,
                ),
            ),
        ),
        # R10-05 #1 positive: Ranger 4 unlocks Animal Companion and passes Share Spells
        (
            "R10_ShareSpellsRangerLvl4_Legal",
            False,
            BuildSpec(
                "R10_P3", 4, {"class:ranger": 4},
                share_spells_claims=[ShareSpellsClaim(spell_name="Longstrider", target_kind="animal_companion")],
            ),
        ),
        # R10-05 #2 positive + Lean: Level 20 Fighter with Leadership cohort level 17 passes both Z3 and Lean
        (
            "R10_CohortLevel17NoScore_Legal",
            True,
            BuildSpec(
                "R10_P4", 20, {"class:fighter": 20},
                feats=["Leadership"],
                cohort_claim=CohortClaim(cohort_level=17, leadership_score=None),
            ),
        ),
        # R10-06 #1 positive: Parameterized Favored Prestige Class (Eldritch Knight) + 1x Prestigious Spellcaster
        (
            "R10_PrestigiousSpellcasterBoundToFavored_Legal",
            False,
            BuildSpec(
                "R10_P5", 7,
                {"class:wizard": 5, "class:eldritch_knight": 2},
                class_progression=["class:wizard"] * 5 + ["class:eldritch_knight"] * 2,
                base_abilities={"str": 10, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 10},
                feats=["Martial Weapon Proficiency", "Favored Prestige Class (Eldritch Knight)", "Prestigious Spellcaster"],
            ),
        ),
        # R10-07 #2 positive + Lean: Sorcerer spontaneous metamagic with explicit full_round passes both Z3 and Lean
        (
            "R10_SorcererSpontaneousMetamagicFullRound_Legal",
            True,
            BuildSpec(
                "R10_P6", 10, {"class:sorcerer": 10},
                base_abilities={"str": 8, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 20},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:sorcerer",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        claimed_casting_time="full_round",
                    )
                ],
            ),
        ),
        # R10-08 #4 positive + Lean: Brawler 4 AC Bonus passes both Z3 and Lean
        (
            "R10_Brawler4MonkAc_Legal",
            True,
            BuildSpec(
                "R10_P7", 4, {"class:brawler": 4},
                defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True, wearing_armor=False, using_shield=False, encumbrance_load="light"),
            ),
        ),
        # R10-01 #1 / R10-08 #1 positive + Lean: Properly priced +6/+6 Belt of Physical Might (90,000 gp)
        (
            "R10_MultiStatBelt90k_Legal",
            True,
            BuildSpec(
                "R10_P8", 12, {"class:fighter": 12},
                gear_ability_bonuses={"str": 6, "dex": 6},
                items=[EquipmentClaim("Belt of Physical Might +6 (Str, Dex)", slot="belt", cost_gp=90000, ability_bonuses={"str": 6, "dex": 6})],
            ),
        ),
        # RAW false-positive guard (R10-02 #2 rejected per UC p. 88): Amateur Gunslinger at L1 before Gunslinger at L2 is LEGAL!
        (
            "R10_AmateurGunslingerThenGunslingerLater_Legal",
            False,
            BuildSpec(
                "R10_P9", 2, {"class:fighter": 1, "class:gunslinger": 1},
                class_progression=["class:fighter", "class:gunslinger"],
                feats=["Amateur Gunslinger"],
            ),
        ),
    ]
    for label, run_lean, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=run_lean)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        if run_lean:
            assert res.get("lean_kernel_verified") is True, f"{label}: Lean kernel failed ({res.get('lean_kernel_message')})"

    # Stage 10B Engine parity checks (R10-09 #1, R10-01 #2, R10-04 #3, R10-07 #4)
    # R10-09 #1: Attempting physical_proof on Invisibility rejects WITHOUT burning observer's move action!
    board = IllusionBoard()
    wiz, _ = build_gnome_illusionist_unit(uid=0, team=0, x=1, y=5)
    obs, _ = build_gnome_illusionist_unit(uid=1, team=1, x=4, y=5)
    invis_eff = board.add_illusion(wiz, "Greater Invisibility", cells={(1, 5)}, dc=18, kind="invisibility", target_uid=wiz.uid)
    res_invis = board.interact_with_illusion(obs, invis_eff.effect_id, "physical_proof", np.random.default_rng(1))
    assert res_invis.action_succeeded is False and res_invis.action_spent == "none" and res_invis.reason == "physical_proof_requires_figment"
    assert obs.action_budget.can_spend_move() is True, "Rejected physical_proof on glamer must NOT consume move action!"

    # R10-01 #2: is_disbelieved_or_bypassed forwards bmap so solid walls block Blindsight/True Seeing,
    # while Scent provides open-LoE sensory evidence without auto-disbelieving visual figments (Wave 10A)
    fig_scent = board.add_illusion(wiz, "Silent Image", cells={(2, 5)}, dc=20, kind="fake_creature")
    wall_bmap = BattleMap(width=10, height=10, walls=frozenset((3, wy) for wy in range(10)))
    open_bmap = BattleMap(width=10, height=10)
    assert board.is_disbelieved_or_bypassed(obs, fig_scent, SensoryProfile(blindsight_sq=6), bmap=wall_bmap) is False
    assert board.is_disbelieved_or_bypassed(obs, fig_scent, SensoryProfile(blindsight_sq=6), bmap=open_bmap) is True
    assert board.is_disbelieved_or_bypassed(obs, fig_scent, SensoryProfile(scent=True, scent_range_sq=6), bmap=wall_bmap) is False
    assert board.is_disbelieved_or_bypassed(obs, fig_scent, SensoryProfile(scent=True, scent_range_sq=6), bmap=open_bmap) is False
    assert board.evaluate_senses(obs, fig_scent, SensoryProfile(scent=True, scent_range_sq=6), bmap=wall_bmap).provides_evidence is False
    assert board.evaluate_senses(obs, fig_scent, SensoryProfile(scent=True, scent_range_sq=6), bmap=open_bmap).provides_evidence is True

    # R10-04 #3: resolve_combat_maneuver forwards uses_weapon_for_maneuver=False (strips weapon-specific bonus even on trip)
    m_with = resolve_combat_maneuver(wiz, obs, "trip", np.random.default_rng(7), weapon_specific_bonus=5, uses_weapon_for_maneuver=True)
    m_without = resolve_combat_maneuver(wiz, obs, "trip", np.random.default_rng(7), weapon_specific_bonus=5, uses_weapon_for_maneuver=False)
    assert m_with.roll_total - m_without.roll_total == 5

    # R10-07 #4: shadow_magic caps trait reducer at 1 for 4th-9th level Shadow spells and rejects negative reducer
    sh_over = evaluate_shadow_cast("shadow_evocation", target_will_mod=5, base_value=100.0, solid_shadows=True, metamagic_reducer=2)
    assert sh_over["legal"] is False and sh_over["expected_value"] == 0.0
    neg_raised = False
    try:
        evaluate_shadow_cast("shadow_evocation", target_will_mod=5, metamagic_reducer=-1)
    except ValueError:
        neg_raised = True
    assert neg_raised, "evaluate_shadow_cast must reject negative metamagic_reducer"


def test_non_ordinal_spellcasting_prereq_seal() -> None:
    """Verify generalized non-ordinal spellcasting prereqs (Shape 3b: A_FEAT_04, Paizo FAQ 2013)."""
    from pf1_sys.z3_legality_prover import BuildSpec, PF1Catalog, verify_build_z3

    cat = PF1Catalog()
    traps = [
        (
            "Alchemist5_ArcaneStrike_Trap",
            BuildSpec(
                "Trap_Alch5_AS", 5, {"class:alchemist": 5},
                class_progression=["class:alchemist"] * 5,
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 5},
                base_abilities={"str": 12, "dex": 14, "con": 12, "int": 16, "wis": 10, "cha": 10},
            ),
            "A_FEAT_04",
        ),
        (
            "Fighter1_ArcaneStrike_Trap",
            BuildSpec(
                "Trap_Ftr1_AS", 1, {"class:fighter": 1},
                class_progression=["class:fighter"],
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 1},
                base_abilities={"str": 16, "dex": 14, "con": 12, "int": 10, "wis": 10, "cha": 10},
            ),
            "A_FEAT_04",
        ),
        (
            "Cleric1_ArcaneStrike_Trap",
            BuildSpec(
                "Trap_Clr1_AS", 1, {"class:cleric": 1},
                class_progression=["class:cleric"],
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 1},
                base_abilities={"str": 12, "dex": 12, "con": 12, "int": 10, "wis": 16, "cha": 10},
            ),
            "A_FEAT_04",
        ),
        (
            "SlaOnly_ArcaneStrike_Trap",
            BuildSpec(
                "Trap_Sla_AS", 1, {"class:fighter": 1},
                class_progression=["class:fighter"],
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 1},
                sla_only_spell_level=3,
                base_abilities={"str": 14, "dex": 14, "con": 12, "int": 10, "wis": 10, "cha": 12},
            ),
            "A_FEAT_04",
        ),
        (
            "Bloodrager3_ArcaneStrike_Trap",
            BuildSpec(
                "Trap_Br3_AS", 3, {"class:bloodrager": 3},
                class_progression=["class:bloodrager"] * 3,
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 3},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 14},
            ),
            "A_FEAT_04",
        ),
        (
            "Fighter10_DivineInterference_Trap",
            BuildSpec(
                "Trap_Ftr10_DI", 10, {"class:fighter": 10},
                class_progression=["class:fighter"] * 10,
                feats=["Divine Interference"],
                pinned_feat_levels={"Divine Interference": 9},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 12, "cha": 10},
            ),
            "A_FEAT_04",
        ),
        (
            "Fighter1_SpiritSense_NoPsychic_Trap",
            BuildSpec(
                "Trap_Ftr1_SS", 1, {"class:fighter": 1},
                class_progression=["class:fighter"],
                feats=["Spirit Sense"],
                pinned_feat_levels={"Spirit Sense": 1},
                base_abilities={"str": 14, "dex": 14, "con": 12, "int": 10, "wis": 12, "cha": 10},
            ),
            "A_FEAT_04",
        ),
    ]
    for label, spec, expected_ax in traps:
        res = verify_build_z3(spec, cat, check_lean=False)
        ax_ids = {e["axiom_id"] for e in (res.get("unsat_core") or [])}
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected PROVEN_ILLEGAL_UNSAT, got {res['status']}"
        assert expected_ax in ax_ids, f"{label}: expected {expected_ax} in unsat_core, got {sorted(ax_ids)}"

    legals = [
        (
            "Wizard1_ArcaneStrike_Legal",
            BuildSpec(
                "Legal_Wiz1_AS", 1, {"class:wizard": 1},
                class_progression=["class:wizard"],
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 1},
                base_abilities={"str": 10, "dex": 14, "con": 12, "int": 16, "wis": 10, "cha": 10},
            ),
        ),
        (
            "Sorcerer1_ArcaneStrike_Legal",
            BuildSpec(
                "Legal_Sor1_AS", 1, {"class:sorcerer": 1},
                class_progression=["class:sorcerer"],
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 1},
                base_abilities={"str": 10, "dex": 14, "con": 12, "int": 10, "wis": 10, "cha": 16},
            ),
        ),
        (
            "Bloodrager5_ArcaneStrike_Legal",
            BuildSpec(
                "Legal_Br5_AS", 5, {"class:bloodrager": 5},
                class_progression=["class:bloodrager"] * 5,
                feats=["Arcane Strike"],
                pinned_feat_levels={"Arcane Strike": 5},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 14},
            ),
        ),
        (
            "Cleric1_WarriorPriest_Legal",
            BuildSpec(
                "Legal_Clr1_WP", 1, {"class:cleric": 1},
                class_progression=["class:cleric"],
                feats=["Warrior Priest"],
                pinned_feat_levels={"Warrior Priest": 1},
                base_abilities={"str": 14, "dex": 10, "con": 12, "int": 10, "wis": 16, "cha": 12},
            ),
        ),
        (
            "Psychic1_SpiritSense_Legal",
            BuildSpec(
                "Legal_Psy1_SS", 1, {"class:psychic": 1},
                class_progression=["class:psychic"],
                feats=["Spirit Sense"],
                pinned_feat_levels={"Spirit Sense": 1},
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 16, "wis": 12, "cha": 10},
            ),
        ),
        (
            "HumanFighter1_PsychicSensitivity_SpiritSense_Legal",
            BuildSpec(
                "Legal_Ftr1_PS_SS", 1, {"class:fighter": 1},
                class_progression=["class:fighter"],
                race="Human",
                feats=["Psychic Sensitivity", "Spirit Sense"],
                base_abilities={"str": 14, "dex": 14, "con": 12, "int": 10, "wis": 12, "cha": 10},
            ),
        ),
    ]
    for label, spec in legals:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"


def test_wave1_core_sim_maneuvers_shadow_raw_fixes() -> None:
    """Wave 1 P0 RAW regression traps & positive boundaries across sim.py, maneuvers.py, and shadow_magic.py."""
    import numpy as np
    from engine.maneuvers import resolve_combat_maneuver
    from engine.shadow_magic import evaluate_shadow_cast
    from engine.sim import (
        _apply_damage_and_emit,
        compute_hit_damage,
        expand_enhancement_materials,
        is_crit_immune,
        resolve_crit_confirmation,
        resolve_live_spell_cast_precheck,
    )
    from engine.types import AttackSpec, CreatureV2, UnitV2

    def mk(uid: int, team: int, name: str, **kw):
        sp = CreatureV2(
            name=name,
            cr=kw.pop("cr", 6.0),
            ctype=kw.pop("ctype", "humanoid"),
            size=kw.pop("size", "Medium"),
            footprint=1,
            hp=kw.pop("hp", 100),
            ac=kw.pop("ac", 18),
            touch_ac=kw.pop("touch_ac", 12),
            fort=kw.pop("fort", 6),
            ref=kw.pop("ref", 6),
            will=kw.pop("will", 6),
            cmd=kw.pop("cmd", 20),
            init_mod=2,
            land_sq=6,
            fly_sq=kw.pop("fly_sq", 0),
            reach_sq=1,
            **kw,
        )
        return UnitV2(uid=uid, team=team, spec=sp, hp=sp.hp, x=0 if team == 0 else 1, y=0)

    rng = np.random.default_rng(2026)
    stats = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}

    # 1. Swarms: CRB p.12 floor(17*1.5)=25 (not 26); Tiny swarm 50% slashing/piercing, 100% bludgeoning; Diminutive immune
    atk = mk(1, 0, "Hero")
    dim_sw = mk(2, 1, "Diminutive Swarm", size="Diminutive", is_swarm=True)
    tiny_sw = mk(3, 1, "Tiny Swarm", size="Tiny", is_swarm=True)
    assert _apply_damage_and_emit(atk, dim_sw, 17.0, "fire", frozenset(), 0.0, 1, {}, rng, stats, is_aoe=True, is_spell=True) == 25
    assert _apply_damage_and_emit(atk, dim_sw, 20.0, "bludgeoning", frozenset({"magic"}), 0.0, 1, {}, rng, stats) == 0
    assert _apply_damage_and_emit(atk, tiny_sw, 15.0, "slashing", frozenset({"magic"}), 0.0, 1, {}, rng, stats) == 7
    assert _apply_damage_and_emit(atk, tiny_sw, 15.0, "piercing", frozenset({"magic"}), 0.0, 1, {}, rng, stats) == 7
    assert _apply_damage_and_emit(atk, tiny_sw, 15.0, "bludgeoning", frozenset({"magic"}), 0.0, 1, {}, rng, stats) == 15

    # 2. Incorporeal: physical spell deals floor(dmg/2), raw=1 floors to 0, channel positive 100%, incorp-vs-incorp 100%
    wraith = mk(4, 1, "Wraith", ctype="undead", is_incorporeal=True)
    incorp_atk = mk(5, 0, "GhostAlly", ctype="undead", is_incorporeal=True)
    assert _apply_damage_and_emit(atk, wraith, 15.0, "bludgeoning", frozenset(), 0.0, 1, {}, rng, stats, is_spell=True) == 7
    assert _apply_damage_and_emit(atk, wraith, 1.0, "fire", frozenset(), 0.0, 1, {}, rng, stats, is_spell=True) == 0
    assert _apply_damage_and_emit(atk, wraith, 20.0, "positive", frozenset(), 0.0, 1, {}, rng, stats, is_channel=True) == 20
    assert _apply_damage_and_emit(incorp_atk, wraith, 15.0, "slashing", frozenset(), 0.0, 1, {}, rng, stats) == 15

    # 3. DR enhancement bypass auto-expansion (+3 cold_iron/silver, +4 adamantine, +5 alignment)
    assert {"magic", "cold_iron", "silver"}.issubset(expand_enhancement_materials(frozenset(), 3))
    assert "adamantine" not in expand_enhancement_materials(frozenset(), 3)
    assert "adamantine" in expand_enhancement_materials(frozenset(), 4)
    assert {"good", "evil", "lawful", "chaotic"}.issubset(expand_enhancement_materials(frozenset(), 5))
    demon = mk(6, 1, "Demon", dr_entries=((10, frozenset({"cold_iron", "good"}), True),))
    assert _apply_damage_and_emit(atk, demon, 20.0, "slashing", frozenset(), 0.0, 1, {}, rng, stats, weapon_enhancement_bonus=4) == 10
    assert _apply_damage_and_emit(atk, demon, 20.0, "slashing", frozenset(), 0.0, 1, {}, rng, stats, weapon_enhancement_bonus=5) == 20

    # 4. Regeneration: drops to negative HP (unconscious, not hp=1); suppression lasts 1 round (not 2)
    troll = mk(7, 1, "Troll", hp=12, con_val=16, regen_amount=5, regen_suppress=frozenset({"fire", "acid"}))
    _apply_damage_and_emit(atk, troll, 25.0, "slashing", frozenset(), 0.0, 1, {}, rng, stats)
    assert troll.hp == -13 and troll.regen_suppressed_turns == 0 and troll.__dict__.get("is_dead") is False
    troll2 = mk(8, 1, "Troll2", hp=12, con_val=16, regen_amount=5, regen_suppress=frozenset({"fire", "acid"}))
    _apply_damage_and_emit(atk, troll2, 30.0, "fire", frozenset(), 0.0, 1, {}, rng, stats, is_spell=True)
    assert troll2.hp == -18 and troll2.regen_suppressed_turns == 1 and troll2.__dict__.get("is_dead") is True

    # 5. Vital Strike: multiplies weapon dice only (never static Str/enhancement/Power Attack; never multiplied by crit)
    # 1d8 (4.5) + 10 static = 14.5 base; x2 crit -> 29.0; Vital Strike (2x) adds +4.5 (1 extra weapon die) -> 33.5 (NOT 43.5!)
    non_prec_vs, _ = compute_hit_damage(14.5, [2], vital_strike_mult=2, weapon_dice_dmg=4.5)
    assert abs(non_prec_vs - 33.5) < 1e-9

    # 6. Crit confirmation: nat 1 auto-fail, nat 20 auto-confirm, crit immunity (Ooze, Elemental, Swarm, Incorporeal w/o Ghost Touch)
    assert resolve_crit_confirmation(20, 20, 1, 50, 10) is False
    assert resolve_crit_confirmation(20, 20, 20, -5, 40) is True
    ooze = mk(9, 1, "Ooze", ctype="ooze")
    elem = mk(10, 1, "Elemental", ctype="elemental")
    assert is_crit_immune(ooze) is True
    assert is_crit_immune(elem) is True
    assert is_crit_immune(dim_sw) is True
    assert is_crit_immune(wraith, frozenset({"magic"})) is True
    assert is_crit_immune(wraith, frozenset({"ghost_touch"})) is False

    # 7. Grappled concentration DC uses grappler's CMD (not caster's own CMD)
    wiz = mk(11, 0, "Wiz", cr=5.0, int_val=16, cmd=12)
    grappler = mk(12, 1, "GiantGrappler", cr=10.0, cmd=32)
    wiz.grappled_turns = 2
    wiz.grappler_uid = grappler.uid
    _, _, pre_res = resolve_live_spell_cast_precheck(
        wiz, 3, np.random.default_rng(1), 1, {}, stats, units=[wiz, grappler], spell_name="Fireball"
    )
    assert pre_res is not None and pre_res.concentration_dc == 10 + 32 + 3

    # 8. Maneuvers: Incorporeal immune, 1PP Overrun + Improved/Greater +2/+2, Tiny Dex CMB, Grapple/Trip/Disarm/Feint
    tiny_rog = mk(20, 0, "TinyRogue", size="Tiny", bab=4, str_val=8, dex_val=18, feats=("Improved Overrun",))
    med_tgt = mk(21, 1, "Guard", size="Medium", bab=4, cmd=20, int_val=10)
    col_tgt = mk(22, 1, "Colossal", size="Colossal", bab=10, cmd=30)
    assert resolve_combat_maneuver(tiny_rog, wraith, "trip", np.random.default_rng(1)).detail == "immune_incorporeal"
    ov_res = resolve_combat_maneuver(tiny_rog, med_tgt, "overrun", np.random.default_rng(1), use_elephant_in_the_room=False)
    assert ov_res.detail != "unknown_maneuver_overrun" and ov_res.provoked_aoo is False
    # Tiny CMB: BAB 4 + Dex (+4) + Tiny (-2) + Improved Overrun (+2) = +8
    d20_ov = int(np.random.default_rng(1).integers(1, 21))
    assert ov_res.roll_total == d20_ov + 8

    # 1PP Improved Trip gives +2 CMB and +2 CMD
    ftr_trip = mk(23, 0, "Tripper", bab=6, str_val=16, feats=("Improved Trip", "Greater Trip"))
    tgt_trip_def = mk(24, 1, "Defender", bab=4, cmd=18, feats=("Improved Trip",))
    tr_1pp = resolve_combat_maneuver(ftr_trip, tgt_trip_def, "trip", np.random.default_rng(2), use_elephant_in_the_room=False)
    d20_tr = int(np.random.default_rng(2).integers(1, 21))
    assert tr_1pp.roll_total == d20_tr + 6 + 3 + 4  # BAB 6 + Str 3 + Imp 2 + Grt 2
    assert tr_1pp.target_dc == 20                  # CMD 18 + Imp Trip 2
    # Trip size limit: Medium cannot trip Colossal
    assert resolve_combat_maneuver(ftr_trip, col_tgt, "trip", np.random.default_rng(2)).detail == "trip_target_too_large"

    # Grapple: 1 occupied hand -> -4; grappled -2 exempt; +5 maintain; attacker becomes grappled
    one_hand_atk = mk(25, 0, "SwordGuy", bab=6, str_val=16, occupied_limbs=frozenset({"right_hand"}))
    one_hand_atk.conditions.apply("grappled", turns=2, is_magical=False)
    g_maint = resolve_combat_maneuver(one_hand_atk, med_tgt, "grapple", np.random.default_rng(3), is_maintain=True)
    d20_gm = int(np.random.default_rng(3).integers(1, 21))
    # BAB 6 + Str 3 + (-4 one hand) + (+5 maintain) + (0 grappled exempt!) = +10
    assert g_maint.roll_total == d20_gm + 10

    # Disarm: unarmed -4
    unarmed_d = resolve_combat_maneuver(ftr_trip, med_tgt, "disarm", np.random.default_rng(4), uses_weapon_for_maneuver=False)
    d20_ud = int(np.random.default_rng(4).integers(1, 21))
    assert unarmed_d.roll_total == d20_ud + 6 + 3 - 4

    # Feint: does NOT set flat_footed (target can still take AoOs); mindless immune; nonhumanoid -4; animal Int -8
    feint_tgt = mk(28, 1, "Guard2", size="Medium", bab=4, cmd=20, int_val=10)
    f_ok = resolve_combat_maneuver(ftr_trip, feint_tgt, "feint", np.random.default_rng(5), bluff_mod=30)
    assert f_ok.success is True and feint_tgt.conditions.flat_footed is False and feint_tgt.conditions.can_take_aoo() is True
    assert feint_tgt.__dict__.get("feinted_by_uid") == ftr_trip.uid
    mindless_tgt = mk(26, 1, "Zombie", ctype="undead", is_mindless=True, int_val=0)
    assert resolve_combat_maneuver(ftr_trip, mindless_tgt, "feint", np.random.default_rng(5), bluff_mod=30).detail == "feint_immune_mindless"
    wolf_tgt = mk(27, 1, "Wolf", ctype="animal", int_val=2, bab=2)
    f_wolf = resolve_combat_maneuver(ftr_trip, wolf_tgt, "feint", np.random.default_rng(5), bluff_mod=20)
    d20_fw = int(np.random.default_rng(5).integers(1, 21))
    assert f_wolf.roll_total == d20_fw + 20 - 8

    # 9. Shadow Magic: illegal rod (0 charges or tier too low) rejected with legal=False even for L5 spell;
    #    nondamaging disbelieved Shadow Evocation has 0% effect (CRB p. 341)
    sh_bad_tier = evaluate_shadow_cast(
        "shadow_evocation", target_will_mod=5, base_value=40.0, solid_shadows=True,
        metamagic_rod=True, metamagic_rod_tier="lesser", metamagic_rod_charges=3,
    )
    assert sh_bad_tier["legal"] is False and sh_bad_tier["expected_value"] == 0.0
    sh_zero_chg = evaluate_shadow_cast(
        "shadow_evocation", target_will_mod=5, base_value=40.0, solid_shadows=True,
        metamagic_rod=True, metamagic_rod_tier="normal", metamagic_rod_charges=0,
    )
    assert sh_zero_chg["legal"] is False and sh_zero_chg["expected_value"] == 0.0
    sh_nondmg_evoc = evaluate_shadow_cast(
        "shadow_evocation", target_will_mod=5, base_value=10.0, is_damaging=False,
    )
    assert sh_nondmg_evoc["disbelieved_multiplier"] == 0.0 and sh_nondmg_evoc["disbelieved_floor_value"] == 0.0
    sh_nondmg_conj = evaluate_shadow_cast(
        "shadow_conjuration", target_will_mod=5, base_value=10.0, is_damaging=False,
    )
    assert abs(sh_nondmg_conj["disbelieved_multiplier"] - 0.20) < 1e-9 and abs(sh_nondmg_conj["disbelieved_floor_value"] - 2.0) < 1e-9


def test_wave4a_z3_lean_eitr_and_rule_shapes():
    """Wave-4A regression suite: Z3 crashes, Shifter/Stalwart Defender & 6 feature levels,
    5 Lean kernel cracks, prestige casting-stat time-travel, Eldritch Scion & Arcanist,
    unified alignment parser, Unchained archetypes, Scaled Fist, Bloodrager L1, Beastmorph,
    Oracle/Shaman Channel, Brawler/Warpriest/auto-grants, EitR 2021, and generalized rule shapes."""
    from pf1_sys.z3_legality_prover import (
        BuildSpec,
        EquipmentClaim,
        PF1Catalog,
        _parse_alignment_clause_allowed,
        _strip_sourcebook_tags,
        alignment_req_to_lean,
        parse_alignment_req,
        verify_build_z3,
    )

    cat = PF1Catalog()

    # ------------------------------------------------------------------
    # 1. Unified word-boundary alignment parser (#22.7)
    # ------------------------------------------------------------------
    assert parse_alignment_req("Any good") == {"LG", "NG", "CG"}
    assert parse_alignment_req("Any chaotic") == {"CG", "CN", "CE"}
    assert parse_alignment_req("Non-evil") == {"LG", "NG", "CG", "LN", "N", "CN"}
    assert parse_alignment_req("Lawful evil alignment") == {"LE"}
    assert parse_alignment_req("True neutral") == {"N"}
    assert parse_alignment_req("Neutral good") == {"NG"}
    assert parse_alignment_req("Non-good, non-chaotic alignment") == {"LN", "N", "LE", "NE"}
    assert _parse_alignment_clause_allowed("Non-good, non-chaotic alignment") == {"LN", "N", "LE", "NE"}
    assert _parse_alignment_clause_allowed("lawful neutral, neutral, or chaotic neutral alignment") == {"LN", "N", "CN"}
    assert parse_alignment_req("unrecognized_gibberish_xyz") == set()
    assert alignment_req_to_lean("Any good") == ".anyGood"
    assert alignment_req_to_lean("Any chaotic") == ".anyChaotic"
    assert alignment_req_to_lean("Non-evil") == ".nonEvil"
    assert alignment_req_to_lean("Lawful evil alignment").startswith("(.mask ")
    assert alignment_req_to_lean("Non-good, non-chaotic alignment").startswith("(.mask ")

    # ------------------------------------------------------------------
    # 2. IR class-feature unlock levels (#22.13) & sourcebook tag stripper (#22.14)
    # ------------------------------------------------------------------
    assert {f["id"]: f["min_level"] for f in cat.resolve_class("class:unchained_monk")["features"]}["class_feature:unchained_monk:ki_pool"] == 3
    assert {f["id"]: f["min_level"] for f in cat.resolve_class("class:shaman")["features"]}["class_feature:shaman:hexes"] == 2
    inv_feats = {f["id"]: f["min_level"] for f in cat.resolve_class("class:investigator")["features"]}
    assert inv_feats["class_feature:investigator:investigator_talents"] == 3
    assert inv_feats["class_feature:investigator:keen_recollection"] == 3
    assert {f["id"]: f["min_level"] for f in cat.resolve_class("class:skald")["features"]}["class_feature:skald:uncanny_dodge"] == 4
    assert {f["id"]: f["min_level"] for f in cat.resolve_class("class:slayer")["features"]}["class_feature:slayer:quarry"] == 14
    assert {f["id"]: f["min_level"] for f in cat.resolve_class("class:medium")["features"]}["class_feature:medium:spirit_surge"] == 1
    assert _strip_sourcebook_tags("brawler's cunningACG, BodyguardAPG, Amateur GunslingerUC") == "brawler's cunning, Bodyguard, Amateur Gunslinger"

    # ------------------------------------------------------------------
    # 3. Negative Traps (PROVEN_ILLEGAL_UNSAT + exact axiom_id)
    # ------------------------------------------------------------------
    traps = [
        # #22.1: Dimensional Agility pinned at L1 on Wizard 7
        (
            "W4A_DimensionalAgility_PinnedL1_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T1", 7, {"class:wizard": 7},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                feats=["Dimensional Agility"],
                pinned_feat_levels={"Dimensional Agility": 1},
                spells_cast=[("class:wizard", "Dimension Door")],
            ),
        ),
        # #22.2: Shifter LG rejected; Stalwart Defender CG rejected
        (
            "W4A_Shifter_LG_Unsat",
            "A_ALIGN_01",
            BuildSpec("W4A_T2", 5, {"class:shifter": 5}, alignment="LG"),
        ),
        (
            "W4A_StalwartDefender_CG_Unsat",
            "A_ALIGN_01",
            BuildSpec(
                "W4A_T3", 8, {"class:fighter": 7, "class:stalwart_defender": 1},
                alignment="CG",
                feats=["Dodge", "Endurance", "Toughness"],
                base_abilities={"str": 16, "dex": 14, "con": 16, "int": 10, "wis": 10, "cha": 10},
            ),
        ),
        # #22.3: Multiclass unsequenced bonus-slot double counting (Elf Fighter 1 / Monk 1 with 3 feats at L1)
        (
            "W4A_Elf_Fighter1_Monk1_3FeatsAtL1_Unsat",
            "A_FEAT_02",
            BuildSpec(
                "W4A_T4", 2, {"class:fighter": 1, "class:monk": 1},
                race="Elf", alignment="LN",
                feats=["Dodge", "Combat Reflexes", "Toughness"],
                pinned_feat_levels={"Dodge": 1, "Combat Reflexes": 1, "Toughness": 1},
                base_abilities={"str": 14, "dex": 14, "con": 12, "int": 12, "wis": 14, "cha": 8},
            ),
        ),
        # #22.3: Multiclass unsequenced Fighter 1 / Wizard 5 pinning L1 Fighter bonus + L5 Wizard bonus at L1 & L5
        (
            "W4A_Fighter1_Wizard5_ConcurrentBonusSlots_Unsat",
            "A_FEAT_02",
            BuildSpec(
                "W4A_T5", 6, {"class:fighter": 1, "class:wizard": 5},
                race="Elf",
                feats=["Toughness", "Weapon Focus", "Improved Initiative", "Iron Will", "Extend Spell"],
                pinned_feat_levels={"Toughness": 1, "Weapon Focus": 1, "Improved Initiative": 3, "Iron Will": 5, "Extend Spell": 5},
            ),
        ),
        # #22.4: Prestige entry casting-stat time-travel (Wizard 5 / Fighter 1 / EK 10, Int 11, 0 gear)
        (
            "W4A_PrestigeEntry_CastingStatTimeTravel_Unsat",
            "A_PRESTIGE_02",
            BuildSpec(
                "W4A_T6", 16, {"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 10},
                class_progression=["class:wizard"] * 5 + ["class:fighter"] + ["class:eldritch_knight"] * 10,
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 11, "wis": 10, "cha": 10},
            ),
        ),
        # #22.4: Eldritch Scion Magus 5 / Dragon Disciple 1 with Cha 8
        (
            "W4A_EldritchScion_Cha8_DragonDisciple_Unsat",
            "A_PRESTIGE_02",
            BuildSpec(
                "W4A_T7", 6, {"class:magus": 5, "class:dragon_disciple": 1},
                archetypes=["archetype:magus:eldritch-scion"],
                class_progression=["class:magus"] * 5 + ["class:dragon_disciple"],
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 14, "wis": 10, "cha": 8},
                skill_ranks={"Knowledge (arcana)": 5},
                special_prereq_evidence=["draconic_language"],
            ),
        ),
        # #22.10: Arcanist 3 cannot cast 2nd-level spells (2*sl = 4 cadence)
        (
            "W4A_Arcanist3_2ndLevelSpell_Unsat",
            "A_SPELL_03",
            BuildSpec(
                "W4A_T8", 3, {"class:arcanist": 3},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 12},
                spells_cast=[("class:arcanist", "Invisibility")],
            ),
        ),
        # #22.8: Non-Life Oracle 1 cannot take Selective Channeling
        (
            "W4A_NonLifeOracle1_SelectiveChanneling_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T9", 1, {"class:oracle": 1},
                base_abilities={"str": 10, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
                feats=["Selective Channeling"],
            ),
        ),
        # #22.12: Warpriest 5 cannot take Weapon Specialization in general L5 slot
        (
            "W4A_Warpriest5_WeaponSpecGeneralSlot_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T10", 5, {"class:warpriest": 5},
                feats=["Weapon Focus", "Weapon Specialization"],
                pinned_feat_levels={"Weapon Focus": 3, "Weapon Specialization": 5},
            ),
        ),
        # #22.11: EitR Wizard 3 + Weapon Focus (Polearms) with 0 polearm proficiency
        (
            "W4A_EitR_Wizard3_WeaponFocusPolearms_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T11", 3, {"class:wizard": 3},
                use_elephant_in_the_room=True,
                feats=["Weapon Focus (Polearms)"],
            ),
        ),
        # #22.14: Racial prerequisite — Human taking Elven Accuracy
        (
            "W4A_Human_ElvenAccuracy_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T12", 3, {"class:fighter": 3},
                race="Human",
                feats=["Elven Accuracy"],
            ),
        ),
        # #22.14: Numeric Sneak Attack dice — Rogue 5 (+3d6) taking Dastardly Finish (+5d6)
        (
            "W4A_Rogue5_DastardlyFinish_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T13", 5, {"class:rogue": 5},
                feats=["Dastardly Finish"],
            ),
        ),
        # #22.14: Numeric Channel Energy dice — Cleric 5 (3d6) taking Channeled Revival (6d6)
        (
            "W4A_Cleric5_ChanneledRevival_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T14", 5, {"class:cleric": 5},
                alignment="NG",
                feats=["Channeled Revival"],
            ),
        ),
        # #22.14: Base save prerequisite — Fighter 3 (Fort +3) with Endurance+Diehard taking Heroic Recovery (base Fort +4)
        (
            "W4A_Fighter3_HeroicRecovery_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T15", 3, {"class:fighter": 3},
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Endurance", "Diehard", "Heroic Recovery"],
            ),
        ),
        # #22.14: Feat-type count — Fighter 14 with only 1 critical feat taking Critical Mastery (needs 2)
        (
            "W4A_Fighter14_CriticalMastery_Only1CritFeat_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T16", 14, {"class:fighter": 14},
                feats=["Critical Focus", "Sickening Critical", "Critical Mastery"],
            ),
        ),
        # #22.14: Expanded GENERALIZED_CLASS_FEATURES — Fighter 5 taking Extra Revelation
        (
            "W4A_Fighter5_ExtraRevelation_Unsat",
            "A_FEAT_04",
            BuildSpec("W4A_T17", 5, {"class:fighter": 5}, feats=["Extra Revelation"]),
        ),
        # #22.14: "able to prepare 5th-level spells" — Sorcerer 11 cannot prepare spells for Greater Spell Specialization
        (
            "W4A_Sorcerer11_GreaterSpellSpec_Unsat",
            "A_FEAT_04",
            BuildSpec(
                "W4A_T18", 11, {"class:sorcerer": 11},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 14, "wis": 10, "cha": 18},
                feats=["Spell Focus", "Spell Specialization", "Greater Spell Specialization"],
            ),
        ),
    ]
    for label, exp_ax, sp in traps:
        res = verify_build_z3(sp, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        core_ids = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert exp_ax in core_ids, f"{label}: expected {exp_ax}, got {core_ids}"

    # ------------------------------------------------------------------
    # 4. Positive Boundary Tests (PROVEN_LEGAL, + Lean cross-check where applicable)
    # ------------------------------------------------------------------
    legals = [
        # #22.1: Fighter 3 with Usurper's Guard (formerly crashed NameError bab_at_lvl)
        (
            "W4A_Fighter3_UsurpersGuard_Legal",
            False,
            BuildSpec("W4A_P1", 3, {"class:fighter": 3}, feats=["Usurper's Guard"]),
        ),
        # #22.1: Wizard 7 with Dimensional Agility at L7
        (
            "W4A_Wizard7_DimensionalAgilityL7_Legal",
            False,
            BuildSpec(
                "W4A_P2", 7, {"class:wizard": 7},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                feats=["Dimensional Agility"],
                pinned_feat_levels={"Dimensional Agility": 7},
                spells_cast=[("class:wizard", "Dimension Door")],
            ),
        ),
        # #22.2: True Neutral Shifter 5 (Z3 + Lean parity!)
        (
            "W4A_Shifter5_TrueNeutral_Z3AndLean_Legal",
            True,
            BuildSpec("W4A_P3", 5, {"class:shifter": 5}, alignment="N"),
        ),
        # #22.2: Lawful Neutral Fighter 7 / Stalwart Defender 1 (Z3 + Lean!)
        (
            "W4A_StalwartDefender_LN_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P4", 8, {"class:fighter": 7, "class:stalwart_defender": 1},
                alignment="LN",
                feats=["Dodge", "Endurance", "Toughness"],
                base_abilities={"str": 16, "dex": 14, "con": 16, "int": 10, "wis": 10, "cha": 10},
            ),
        ),
        # #22.4 & #22.10: Eldritch Scion Magus 5 (Cha 14) & Arcanist 5 entering Dragon Disciple 1 (Z3 + Lean!)
        (
            "W4A_EldritchScion_Cha14_DragonDisciple_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P5", 6, {"class:magus": 5, "class:dragon_disciple": 1},
                archetypes=["archetype:magus:eldritch-scion"],
                class_progression=["class:magus"] * 5 + ["class:dragon_disciple"],
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 14},
                skill_ranks={"Knowledge (arcana)": 5},
                special_prereq_evidence=["draconic_language"],
            ),
        ),
        (
            "W4A_Arcanist5_DragonDisciple_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P6", 6, {"class:arcanist": 5, "class:dragon_disciple": 1},
                class_progression=["class:arcanist"] * 5 + ["class:dragon_disciple"],
                base_abilities={"str": 12, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 12},
                skill_ranks={"Knowledge (arcana)": 5},
                special_prereq_evidence=["draconic_language"],
            ),
        ),
        # #22.8: Unchained Barbarian + Invulnerable Rager & Unchained Rogue + Knife Master (Z3 + Lean!)
        (
            "W4A_UnchainedBarbarian_InvulnerableRager_Z3AndLean_Legal",
            True,
            BuildSpec("W4A_P7", 2, {"class:unchained_barbarian": 2}, alignment="CN", archetypes=["archetype:barbarian:invulnerable-rager"]),
        ),
        (
            "W4A_UnchainedRogue_KnifeMaster_Z3AndLean_Legal",
            True,
            BuildSpec("W4A_P8", 2, {"class:unchained_rogue": 2}, alignment="N", archetypes=["archetype:rogue:knife-master"]),
        ),
        # #22.8: Bloodrager 1 + Extra Rage
        (
            "W4A_Bloodrager1_ExtraRage_Legal",
            False,
            BuildSpec("W4A_P9", 1, {"class:bloodrager": 1}, feats=["Extra Rage"]),
        ),
        # #22.8: Scaled Fist Unchained Monk 6 using its Draconic bonus feat slots (Z3 + Lean!)
        (
            "W4A_ScaledFist6_DraconicBonusSlots_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P10", 6, {"class:unchained_monk": 6},
                alignment="LN", race="Elf",
                archetypes=["archetype:monk:scaled-fist"],
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 16},
                skill_ranks={"Acrobatics": 3},
                feats=["Power Attack", "Dodge", "Combat Reflexes", "Dragon Style", "Intimidating Prowess", "Toughness"],
            ),
        ),
        # #22.8: Beastmorph Alchemist 1 (Mutagen unlocks at L1, NOT falsely delayed to L3 by Beastform Mutagen!)
        (
            "W4A_Beastmorph1_MutagenNotDelayed_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P11", 1, {"class:alchemist": 1},
                archetypes=["archetype:alchemist:beastmorph"],
                items=[EquipmentClaim("Alchemical Mutagen Focus", slot="slotless", cost_gp=100, required_class_features=["class_feature:alchemist:mutagen"])],
            ),
        ),
        # #22.8: Life Oracle 1 taking Selective Channeling
        (
            "W4A_LifeOracle1_SelectiveChanneling_Legal",
            False,
            BuildSpec(
                "W4A_P12", 1, {"class:oracle": 1},
                base_abilities={"str": 10, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
                special_prereq_evidence=["life_mystery"],
                feats=["Selective Channeling"],
            ),
        ),
        # #22.12: Brawler 1 Int 8 Combat Expertise (Brawler's Cunning, Z3 + Lean!)
        (
            "W4A_Brawler1_Int8_CombatExpertise_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P13", 1, {"class:brawler": 1},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 8, "wis": 12, "cha": 8},
                feats=["Combat Expertise"],
            ),
        ),
        # #22.12: Warpriest 6 taking Vital Strike (BAB +6) & Weapon Specialization in bonus combat slot (Z3 + Lean!)
        (
            "W4A_Warpriest6_VitalStrikeInBonusSlot_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P14", 6, {"class:warpriest": 6},
                base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 14, "cha": 10},
                feats=["Vital Strike"],
                pinned_feat_levels={"Vital Strike": 6},
            ),
        ),
        (
            "W4A_Warpriest6_WeaponSpecInBonusSlot_Legal",
            False,
            BuildSpec(
                "W4A_P15", 6, {"class:warpriest": 6},
                feats=["Weapon Focus", "Weapon Specialization"],
                pinned_feat_levels={"Weapon Focus": 3, "Weapon Specialization": 6},
            ),
        ),
        # #22.12: Ranger 3 taking Diehard via auto-granted Endurance
        (
            "W4A_Ranger3_DiehardViaAutoEndurance_Legal",
            False,
            BuildSpec("W4A_P16", 3, {"class:ranger": 3}, feats=["Diehard"]),
        ),
        # #22.11: EitR 2021 — Deft Maneuvers + Greater Dirty Trick (Int 8), Powerful Maneuvers + Greater Drag,
        # Wizard 3 + Weapon Focus (Crossbows), and Wizard 5 + Natural Spell!
        (
            "W4A_EitR_DeftManeuvers_GreaterDirtyTrick_Z3AndLean_Legal",
            True,
            BuildSpec(
                "W4A_P17", 6, {"class:fighter": 6},
                use_elephant_in_the_room=True,
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 8, "wis": 10, "cha": 10},
                feats=["Deft Maneuvers", "Greater Dirty Trick"],
            ),
        ),
        (
            "W4A_EitR_PowerfulManeuvers_GreaterDrag_Legal",
            False,
            BuildSpec(
                "W4A_P18", 6, {"class:fighter": 6},
                use_elephant_in_the_room=True,
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Powerful Maneuvers", "Greater Drag"],
            ),
        ),
        (
            "W4A_EitR_Wizard3_WeaponFocusCrossbows_Legal",
            False,
            BuildSpec("W4A_P19", 3, {"class:wizard": 3}, use_elephant_in_the_room=True, feats=["Weapon Focus (Crossbows)"]),
        ),
        (
            "W4A_EitR_Wizard5_NaturalSpell_Legal",
            False,
            BuildSpec(
                "W4A_P20", 5, {"class:wizard": 5},
                use_elephant_in_the_room=True,
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 13, "cha": 10},
                feats=["Natural Spell"],
            ),
        ),
        # #22.14: Positive boundaries for Racial, Sneak Attack dice, Channel dice, Base Save, Feat-Type Count, Prepare Spell
        (
            "W4A_HalfElf_ElvenAccuracy_Legal",
            False,
            BuildSpec("W4A_P21", 3, {"class:fighter": 3}, race="Half-Elf", feats=["Elven Accuracy"]),
        ),
        (
            "W4A_Rogue9_DastardlyFinish_Legal",
            False,
            BuildSpec("W4A_P22", 9, {"class:rogue": 9}, feats=["Dastardly Finish"]),
        ),
        (
            "W4A_Cleric11_ChanneledRevival_Legal",
            False,
            BuildSpec("W4A_P23", 11, {"class:cleric": 11}, alignment="NG", feats=["Channeled Revival"]),
        ),
        (
            "W4A_Fighter5_HeroicRecovery_Legal",
            False,
            BuildSpec(
                "W4A_P24", 5, {"class:fighter": 5},
                base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Endurance", "Diehard", "Heroic Recovery"],
            ),
        ),
        (
            "W4A_Fighter14_CriticalMastery_2CritFeats_Legal",
            False,
            BuildSpec(
                "W4A_P25", 14, {"class:fighter": 14},
                feats=["Critical Focus", "Sickening Critical", "Staggering Critical", "Critical Mastery"],
            ),
        ),
        (
            "W4A_Arcanist11_GreaterSpellSpec_Legal",
            False,
            BuildSpec(
                "W4A_P26", 11, {"class:arcanist": 11},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 12},
                feats=["Spell Focus", "Spell Specialization", "Greater Spell Specialization"],
            ),
        ),
    ]
    for label, run_lean, sp in legals:
        res = verify_build_z3(sp, cat, check_lean=run_lean)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res['status']} ({res.get('unsat_core')})"
        if run_lean:
            assert res.get("lean_kernel_verified") is True, f"{label}: Lean kernel failed ({res.get('lean_kernel_message')})"


def test_wave6_alg_engine_deep_hardening() -> None:
    """Wave 6 Algebraic Engine Deep Hardening regression traps & positive boundaries:
    - engine/conditions.py (#4.3, #26.5, #26.6, #26.P1.4)
    - engine/ability_types.py (#4.10)
    - engine/sim.py & engine/maneuvers.py (#4.7, #4.11, #4.12)
    """
    import numpy as np
    from engine.conditions import ActiveAffliction, ConditionTracker
    from engine.ability_types import (
        AbilityKind,
        resolve_ability_interaction,
        resolve_psychic_thought_concentration_dc_delta,
    )
    from engine.types import ActiveBuff, AttackSpec, CreatureV2, PolymorphSpec, UnitV2
    from engine.spatial import BattleMap, IncrementalThreatGrid
    from engine.sim import (
        apply_polymorph_to_unit,
        apply_reflex_evasion_multiplier,
        end_polymorph_on_unit,
        normalize_attack_routine,
        resolve_live_magic_item_use,
        resolve_live_polymorph_ac,
        resolve_targeted_dispel,
    )
    from engine.maneuvers import (
        resolve_combat_maneuver,
        resolve_umr_engulf,
        resolve_umr_gaze,
        resolve_umr_grab_and_constrict,
        resolve_umr_swallow_whole,
        resolve_umr_trample,
    )

    # ---- 1. engine/conditions.py ----
    # 1a. Duration-preserving escalation + same-source non-escalation
    ct_fat = ConditionTracker()
    assert ct_fat.apply("exhausted", turns=10, source="spell_a") == "exhausted"
    assert ct_fat.apply("fatigued", turns=1, source="spell_b") == "exhausted"
    assert ct_fat.durations["exhausted"] == 10
    ct_fat.tick()
    assert ct_fat.fatigue_level() == "exhausted" and ct_fat.durations["exhausted"] == 9

    ct_fear = ConditionTracker()
    assert ct_fear.apply("shaken", turns=10, source="aura_a") == "shaken"
    assert ct_fear.apply("shaken", turns=1, source="demoralize_b") == "frightened"
    assert ct_fear.track_max_duration("fear") == 10
    ct_fear.tick()
    assert ct_fear.fear_level() == "shaken" and ct_fear.durations["shaken"] == 9

    # Same-source shaken/fatigued NEVER escalates
    ct_same = ConditionTracker()
    assert ct_same.apply("shaken", turns=5, source="same_aura") == "shaken"
    assert ct_same.apply("shaken", turns=3, source="same_aura") == "shaken"
    assert ct_same.fear_level() == "shaken" and ct_same.durations["shaken"] == 5
    assert ct_same.apply("fatigued", turns=5, source="same_rage") == "fatigued"
    assert ct_same.apply("fatigued", turns=2, source="same_rage") == "fatigued"
    assert ct_same.fatigue_level() == "fatigued" and ct_same.durations["fatigued"] == 5

    # Pinned(5) + Grappled(1) preserves Pinned(5)
    ct_grp = ConditionTracker()
    assert ct_grp.apply("pinned", turns=5, source="g1") == "pinned"
    assert ct_grp.apply("grappled", turns=1, source="g2") == "pinned"
    assert ct_grp.durations["pinned"] == 5

    # 1b. Helpless (Dex 0 -> -7 AC for Dex 14) & Paralyzed (Str 0 & Dex 0)
    ct_help = ConditionTracker()
    ct_help.apply("helpless", turns=3)
    pens_help = ct_help.combat_penalties(base_dex=14)
    assert pens_help["ac"] == -7 and pens_help["ref"] == -7 and pens_help["melee_ac"] == -11
    assert ct_help.effective_ability_score("dex", 14) == 0

    ct_para = ConditionTracker()
    ct_para.apply("paralyzed", turns=3)
    pens_para = ct_para.combat_penalties(base_str=18, base_dex=14)
    assert ct_para.effective_ability_score("str", 18) == 0 and ct_para.effective_ability_score("dex", 14) == 0
    assert pens_para["cmd"] == (-7) + (-9)  # Dex 14->0 (-7) + Str 18->0 (-9) = -16

    # 1c. Split Undead (physical ability dmg only) vs Construct (all 6 + necromancy) + Plant/Elemental/Vermin/Ooze + cowering
    ct_und = ConditionTracker(ctype="undead")
    assert ct_und.apply_ability_damage("str", 4) == 0
    assert ct_und.apply_ability_damage("wis", 4) == 4  # Undead DO take mental ability damage!
    assert ct_und.combat_penalties()["will"] == -2
    assert ct_und.apply("cowering", turns=2) == "immune"

    ct_con = ConditionTracker(ctype="construct")
    assert ct_con.apply_ability_damage("wis", 4) == 0
    assert "necromancy" in ct_con._effective_immunities()

    ct_ooze = ConditionTracker(ctype="ooze")
    assert ct_ooze.apply("blinded", turns=2) == "immune"
    assert "gaze" in ct_ooze._effective_immunities() and "trip" in ct_ooze._effective_immunities()
    assert "polymorph" in ConditionTracker(ctype="plant")._effective_immunities()
    assert "bleed" in ConditionTracker(ctype="elemental")._effective_immunities()
    assert "mind_affecting" in ConditionTracker(ctype="vermin")._effective_immunities()
    assert ConditionTracker().apply("cowering", turns=2, immune_fear=True) == "immune"

    # 1d. Structured combat_penalties (Con/Dex/Wis/neg levels/grapple_cmb) + can_take_aoo
    ct_pen = ConditionTracker()
    ct_pen.apply_ability_damage("con", 4)
    ct_pen.apply_ability_damage("dex", 2)
    ct_pen.apply_ability_damage("wis", 6)
    ct_pen.apply_negative_levels(2)
    ct_pen.apply("grappled", turns=3, is_magical=False)
    p = ct_pen.combat_penalties(hit_dice=10)
    assert p["fort"] == -4      # -2 neg lvl -2 Con dmg
    assert p["ref"] == -5       # -2 neg lvl -2 grappled Dex -1 Dex dmg
    assert p["will"] == -5      # -2 neg lvl -3 Wis dmg
    assert p["cl"] == -2
    assert p["skills"] == -2
    assert p["hp_per_hd"] == 2 and p["hp_penalty"] == 30  # 10 neg-lvl HP + 20 Con HP
    assert p["grapple_cmb"] == p["cmb"] + 2  # Grappled exempts -2 attack on grapple checks

    for aoo_blk in ("confused", "blinded", "fascinated"):
        ct_a = ConditionTracker()
        ct_a.apply(aoo_blk, turns=2)
        assert ct_a.can_take_aoo() is False

    # 1e. Afflictions: immediate save on onset expiry, poison dose stacking (+2 DC, +50% duration), drain/HP/condition
    ct_aff = ConditionTracker()
    p1 = ActiveAffliction(
        name="Wyvern Poison", kind="poison", dc=17, onset_left=1, frequency_turns=6, turns_until_tick=6,
        effect_ability="con", ability_dmg=4, max_ticks=6,
    )
    assert ct_aff.add_affliction(p1) is True
    # Second dose stacks +2 DC (19) and +50% duration (6 + 3 = 9), NOT duplicate affliction!
    assert ct_aff.add_affliction(ActiveAffliction(name="Wyvern Poison", kind="poison", dc=17, max_ticks=6)) is True
    assert len(ct_aff.afflictions) == 1 and ct_aff.afflictions[0].dc == 19 and ct_aff.afflictions[0].max_ticks == 9
    # Onset=1 expires on tick 1 -> triggers save IMMEDIATELY (not 6 rounds later!)
    evs = ct_aff.tick_afflictions({"fort": -10}, np.random.default_rng(1))
    assert len(evs) == 1 and evs[0][0] == "Wyvern Poison" and evs[0][1] is False and evs[0][2] == 4
    # Condition + ability drain affliction support
    ct_aff2 = ConditionTracker()
    ct_aff2.add_affliction(ActiveAffliction(
        name="Ghoul Fever", kind="disease", dc=40, onset_left=0, frequency_turns=1, turns_until_tick=1,
        effect_ability="con", effect_kind="ability_drain", ability_drain=2, condition_effect="sickened", condition_turns=2,
    ))
    evs2 = ct_aff2.tick_afflictions({"fort": 0}, np.random.default_rng(2))
    assert evs2[0][1] is False and ct_aff2.ability_drain.get("con") == 2 and "sickened" in ct_aff2.active_set()

    # ---- 2. engine/ability_types.py (#4.10) ----
    assert resolve_ability_interaction(AbilityKind.SPELL_LIKE, "accepts_effect_feats").allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_LIKE, "accepts_effect_feats", specific_overrides=("summoner_summon_monster_sla",)
    ).allowed is True
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "legal_for_spell_combat", specific_overrides={"casting_time": "1_round"}
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "legal_for_spell_combat", specific_overrides={"has_free_hand": False}
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "subject_to_asf", specific_overrides=("still_spell",)
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "provokes_aoo", specific_overrides=("quicken_spell",)
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "suppressed_by_amf", specific_overrides=("instantaneous_conjuration",)
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "suppressed_by_amf", specific_overrides={"spell_name": "Prismatic Wall"}
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_ARCANE, "suppressed_by_amf", specific_overrides=("artifact",)
    ).allowed is False
    assert resolve_ability_interaction(
        AbilityKind.SPELL_PSYCHIC, "blocked_by_fear_or_emotion", specific_overrides=("harmless_emotion_effect",)
    ).allowed is False
    assert resolve_psychic_thought_concentration_dc_delta(AbilityKind.SPELL_PSYCHIC) == 10
    assert resolve_psychic_thought_concentration_dc_delta(AbilityKind.SPELL_PSYCHIC, centered_self=True) == 0

    # ---- 3. engine/sim.py & engine/maneuvers.py (#4.7, #4.11, #4.12) ----
    # 3a. ActiveBuff ability_kind: AMF preserves (Ex), Dispel skips (Ex)/(Su), sorts highest CL first, strips active_wards
    sp_m = CreatureV2(
        name="Barb", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=100, ac=20, touch_ac=12,
        fort=10, ref=6, will=6, cmd=22, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
        melee_single=AttackSpec("Greataxe", 18, 20.0, materials=frozenset({"adamantine"})),
        feats=("Evasion",),
    )
    u_barb = UnitV2(uid=1, team=0, spec=sp_m, x=1, y=1, hp=100)
    u_barb.active_buffs.append(ActiveBuff(name="Rage", atk_bonus=2, ability_kind="ex", caster_level=10, turns_left=5))
    u_barb.active_buffs.append(ActiveBuff(name="Blessing", atk_bonus=3, ability_kind="su", caster_level=10, turns_left=5))
    u_barb.active_buffs.append(ActiveBuff(name="Heroism", atk_bonus=2, ability_kind="spell", caster_level=6, turns_left=5))
    u_barb.active_wards.add("freedom_of_movement")
    u_barb.__dict__["ward_caster_levels"] = {"freedom_of_movement": 12}

    # In AMF: (Ex) Rage (+2) stays active; (Su) and spell buffs suppressed!
    u_barb.in_antimagic_field = True
    assert u_barb.buff_atk_bonus() == 2
    u_barb.in_antimagic_field = False

    # Targeted Dispel (single strip): highest CL target is ward freedom_of_movement (CL 12 > Heroism CL 6), skips (Ex)/(Su)
    u_disp = UnitV2(uid=2, team=1, spec=CreatureV2(name="Dispeller", cr=20.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=16, touch_ac=12, fort=6, ref=6, will=10, cmd=18, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1), x=2, y=1, hp=80)
    stripped = resolve_targeted_dispel(u_disp, u_barb, np.random.default_rng(1), is_greater=False, caster_cl=25)
    assert stripped == ["freedom_of_movement"]
    assert "freedom_of_movement" not in u_barb.active_wards
    assert any(b.name == "Rage" for b in u_barb.active_buffs)
    assert any(b.name == "Blessing" for b in u_barb.active_buffs)

    # 3b. Polymorph subtracts gained Con HP when ending
    bm = BattleMap(8, 8)
    tgrid = IncrementalThreatGrid(bm, [u_barb])
    poly_s = PolymorphSpec(name="Beast Shape II", form_name="Bear", spell_level=4, target_size="Large", str_bonus=4, dex_bonus=-2, con_bonus=4, nac_bonus=4, duration=5)
    assert apply_polymorph_to_unit(u_barb, poly_s, [u_barb], bm, {}, tgrid, 1, {}) is True
    assert u_barb.polymorph_hp_bonus == 20 and u_barb.hp == 120
    u_barb.hp = 80  # Took 40 dmg while polymorphed
    hp_lost = end_polymorph_on_unit(u_barb)
    assert hp_lost == 20 and u_barb.hp == 60

    # 3c. Evasion / Improved Evasion helper
    assert apply_reflex_evasion_multiplier(u_barb, True, half_on_save=True) == 0.0
    assert apply_reflex_evasion_multiplier(u_barb, False, half_on_save=True) == 1.0
    u_ie = UnitV2(uid=3, team=0, spec=CreatureV2(name="Monk", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=20, touch_ac=16, fort=8, ref=10, will=8, cmd=24, init_mod=4, land_sq=8, fly_sq=0, reach_sq=1, feats=("Improved Evasion",)), x=3, y=1, hp=80)
    assert apply_reflex_evasion_multiplier(u_ie, False, half_on_save=True) == 0.5

    # 3d. Scroll CL mishap check & arcane/divine type mismatch
    scr_mishap = resolve_live_magic_item_use(
        "scroll", 5, item_cl=9, user_cl=5, user_stat_mod=4, scroll_type="arcane", user_casting_type="arcane", user_wis_mod=0
    )
    assert scr_mishap["usable"] is True and scr_mishap["requires_cl_check"] is True and scr_mishap["cl_check_dc"] == 10
    assert scr_mishap["mishap_prob"] is not None and scr_mishap["mishap_prob"] > 0.0
    scr_wrong_type = resolve_live_magic_item_use(
        "scroll", 3, item_cl=5, user_cl=10, user_stat_mod=5, scroll_type="divine", user_casting_type="arcane"
    )
    assert scr_wrong_type["usable"] is False and scr_wrong_type["type_mismatch"] is True

    # 3e. Sunder odd-HP broken threshold & Adamantine hardness < 20 bypass
    u_tgt = UnitV2(uid=4, team=1, spec=CreatureV2(name="Dummy", cr=5.0, ctype="humanoid", size="Medium", footprint=1, hp=50, ac=15, touch_ac=10, fort=5, ref=5, will=5, cmd=10, init_mod=0, land_sq=6, fly_sq=0, reach_sq=1), x=2, y=1, hp=50)
    u_non_adam = UnitV2(uid=5, team=0, spec=CreatureV2(name="Steel", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=18, touch_ac=12, fort=8, ref=6, will=5, cmd=20, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1, melee_single=AttackSpec("Sword", 30, 10.0)), x=1, y=1, hp=80)
    # Odd HP=5: 2 dmg leaves 3 HP (> 5//2=2) -> damaged (NOT broken!); 3 dmg leaves 2 HP -> broken!
    s_odd_not_broken = resolve_combat_maneuver(u_non_adam, u_tgt, "sunder", np.random.default_rng(1), sunder_dmg=2.0, item_hardness=0, item_hp=5)
    assert s_odd_not_broken.detail == "sunder_damaged"
    s_odd_broken = resolve_combat_maneuver(u_non_adam, u_tgt, "sunder", np.random.default_rng(1), sunder_dmg=3.0, item_hardness=0, item_hp=5)
    assert s_odd_broken.detail == "sunder_broken"
    # Adamantine bypasses hardness 10 (< 20)
    u_adam = UnitV2(uid=6, team=0, spec=CreatureV2(name="Adam", cr=10.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=18, touch_ac=12, fort=8, ref=6, will=5, cmd=20, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1, melee_single=AttackSpec("AdamAxe", 30, 10.0, materials=frozenset({"adamantine"}))), x=1, y=1, hp=80)
    s_adam = resolve_combat_maneuver(u_adam, u_tgt, "sunder", np.random.default_rng(1), sunder_dmg=10.0, item_hardness=10, item_hp=15)
    assert s_adam.damage_dealt == 10 and s_adam.detail == "sunder_broken"

    # 3f. UMR size checks, Trample floor, Gaze suppressed_pfe + ref save mapping
    u_big = UnitV2(uid=7, team=1, spec=CreatureV2(name="Giant", cr=8.0, ctype="humanoid", size="Large", footprint=2, hp=100, ac=18, touch_ac=10, fort=8, ref=4, will=4, cmd=22, init_mod=0, land_sq=8, fly_sq=0, reach_sq=2), x=3, y=3, hp=100)
    g_too_big, _ = resolve_umr_grab_and_constrict(u_non_adam, u_big, np.random.default_rng(1), constrict_dmg=10.0)
    assert g_too_big.success is False and g_too_big.detail == "grab_target_too_large"
    assert resolve_umr_swallow_whole(u_non_adam, u_tgt, np.random.default_rng(1))["reason"] == "target_too_large_for_swallow_whole"
    assert resolve_umr_trample(u_non_adam, [u_tgt], np.random.default_rng(1), 15.0, 20)[0]["reason"] == "target_too_large_for_trample"
    assert resolve_umr_engulf(u_non_adam, [u_tgt], np.random.default_rng(1), 20, 10.0)[0]["reason"] == "target_too_large_for_engulf"
    # Gaze suppressed_pfe -> affected must be False!
    u_pfe = UnitV2(uid=8, team=0, spec=CreatureV2(name="Warded", cr=8.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=18, touch_ac=12, fort=0, ref=0, will=0, cmd=18, init_mod=0, land_sq=6, fly_sq=0, reach_sq=1, initial_wards=frozenset({"protection_from_evil"})), x=1, y=1, hp=80)
    gz_pfe = resolve_umr_gaze(u_big, u_pfe, np.random.default_rng(1), dc=40, save_type="will", effect_condition="confused", is_compulsion=True)
    assert gz_pfe["reason"] == "suppressed_pfe" and gz_pfe["affected"] is False


def test_wave10a_occult_kineticist_shadow_magic():
    """Wave 10A (#39.1, #39.3, #39.6, #39.7): Shadow Magic propagation & rod signaling,
    Psychic Logical/Intuitive Spell & emotion tags, and Kineticist Overflow/Buffer/Nonlethal."""
    from engine.shadow_magic import (
        effective_slot_level,
        evaluate_against_will_distribution,
        evaluate_shadow_cast,
        resolve_effective_slot_level,
        simulate_shadow_trials,
        toolbox_expected_value,
    )
    from engine.occult_kineticist import (
        EMOTION_BLOCKING_CONDITIONS,
        KineticistState,
        PsychicCastContext,
        elemental_overflow,
        resolve_kinetic_blast,
        resolve_psychic_cast,
    )

    # 1. Shadow Magic: standalone effective_slot_level rejects illegal rod tier / 0 charges cleanly
    for kw, expected_substr in [
        ({"spell_key": "shadow_evocation", "solid_shadows": True, "metamagic_rod": True, "metamagic_rod_tier": "lesser", "metamagic_rod_charges": 3}, "metamagic_rod_tier_lesser"),
        ({"spell_key": "shadow_evocation", "solid_shadows": True, "metamagic_rod": True, "metamagic_rod_tier": "normal", "metamagic_rod_charges": 0}, "metamagic_rod_no_charges"),
    ]:
        try:
            effective_slot_level(**kw)
            raise AssertionError(f"Expected ValueError for {kw}")
        except ValueError as exc:
            assert expected_substr in str(exc)
        r_info = resolve_effective_slot_level(**kw)
        assert r_info["legal"] is False and expected_substr in (r_info["blocked_reason"] or "")

    # 2. Shadow Magic: is_damaging, is_object_target (p_disbelieve = 1.0), and sr_applies = True
    #    propagated across evaluate_shadow_cast, toolbox_expected_value, evaluate_against_will_distribution, simulate_shadow_trials
    ev_obj_dmg = evaluate_shadow_cast("shadow_evocation", target_will_mod=-5, base_value=50.0, is_damaging=True, is_object_target=True)
    assert ev_obj_dmg["p_disbelieve"] == 1.0 and ev_obj_dmg["sr_applies"] is True and ev_obj_dmg["is_object_target"] is True
    assert abs(ev_obj_dmg["expected_value"] - 10.0) < 1e-9

    ev_obj_nondmg = evaluate_shadow_cast("shadow_evocation", target_will_mod=-5, base_value=50.0, is_damaging=False, is_object_target=True)
    assert ev_obj_nondmg["p_disbelieve"] == 1.0 and ev_obj_nondmg["expected_value"] == 0.0

    ev_sr = evaluate_shadow_cast("shadow_conjuration", target_will_mod=5, base_value=40.0, target_sr=21, caster_level=10)
    assert ev_sr["sr_applies"] is True and abs(ev_sr["sr_pass_prob"] - 0.50) < 1e-9
    ev_no_sr = evaluate_shadow_cast("shadow_conjuration", target_will_mod=5, base_value=40.0, target_sr=0, caster_level=10)
    assert abs(ev_sr["expected_value"] - 0.50 * ev_no_sr["expected_value"]) < 1e-9

    tb_nondmg_obj = toolbox_expected_value(
        "shadow_evocation", target_will_mod=-5, base_value=50.0, is_damaging=False, is_object_target=True,
    )
    assert tb_nondmg_obj["is_damaging"] is False and tb_nondmg_obj["is_object_target"] is True and tb_nondmg_obj["sr_applies"] is True
    assert tb_nondmg_obj["toolbox_expected_value"] == 0.0

    dist_nondmg_obj = evaluate_against_will_distribution(
        "shadow_evocation", will_mods=[-5, 0, 5], base_value=50.0, is_damaging=False, is_object_target=True, target_sr=21, caster_level=10,
    )
    assert dist_nondmg_obj["is_damaging"] is False and dist_nondmg_obj["is_object_target"] is True and dist_nondmg_obj["sr_applies"] is True
    assert dist_nondmg_obj["mean_p_disbelieve"] == 1.0 and dist_nondmg_obj["mean_expected_value"] == 0.0

    mc_sr_obj = simulate_shadow_trials(
        "shadow_conjuration", target_will_mod=-5, base_value=40.0, is_object_target=True, target_sr=21, caster_level=10, n_trials=20_000, seed=101,
    )
    assert mc_sr_obj["analytical_p_disbelieve"] == 1.0 and abs(mc_sr_obj["mean_abs_err"]) < 0.35

    # 3. Psychic Logical vs Intuitive Spell & EMOTION_BLOCKING_CONDITIONS
    assert "cowering" in EMOTION_BLOCKING_CONDITIONS
    assert "confused" not in EMOTION_BLOCKING_CONDITIONS and "rage" not in EMOTION_BLOCKING_CONDITIONS
    p_log = resolve_psychic_cast(PsychicCastContext(active_conditions=("cowering",), cast_defensively=True, has_logical_spell=True))
    assert p_log.can_cast is True and p_log.thought_dc_penalty == 10
    p_int = resolve_psychic_cast(PsychicCastContext(active_conditions=("cowering",), cast_defensively=True, has_intuitive_spell=True))
    assert p_int.can_cast is False and p_int.thought_dc_penalty == 0

    # 4. Kineticist Overflow + Internal Buffer <= 1/talent + nonlethal immunity
    assert elemental_overflow(6, 3)["stat_bonuses_sorted"] == (2, 2)
    assert elemental_overflow(11, 5)["stat_bonuses_sorted"] == (4, 2, 2)
    assert elemental_overflow(11, 5)["fortification_chance_pct"] == 25
    assert resolve_kinetic_blast(KineticistState(level=11, con_mod=5, dex_mod=4, raw_metakinesis_burn=2, internal_buffer_spent=2)).can_use_blast is False
    assert resolve_kinetic_blast(KineticistState(level=11, con_mod=5, dex_mod=4, raw_metakinesis_burn=1, immune_nonlethal=True)).can_use_blast is False


def test_wave18_cegar_size_prereqs_and_combat_cracks() -> None:
    """Wave 18 CEGAR refinement: generalized creature-size feat prereqs (Shape 9, 25 IR feats)
    and combat model fixes (EitR Savage Charge gate + non-multiplied precision/bonus dice on crit)."""
    from pf1_sys.z3_legality_prover import BuildSpec, PF1Catalog, verify_build_z3
    from pf1_sys.overnight_qd_search import (
        MODEL_VERSION,
        OpenBuildGenome,
        _compile_spec_fast,
        _evaluate_combat_and_value,
    )
    from pf1_sys.build_value_function import load_cr_benchmark

    cat = PF1Catalog()

    # 1. Negative traps: creature-size feat prerequisites (Shape 9, A_FEAT_04)
    # Trap A: Medium Human taking Go Unnoticed (Small size or smaller)
    r_med_go = verify_build_z3(
        BuildSpec(
            name="W18_Trap_Medium_GoUnnoticed",
            level=5,
            class_levels={"class:fighter": 5},
            race="Human",
            base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Go Unnoticed"],
        ),
        cat,
        check_lean=False,
    )
    assert r_med_go["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_FEAT_04" in {c["axiom_id"] for c in r_med_go.get("unsat_core", [])}

    # Trap B: Medium Human taking Snatch (Size Huge or larger)
    r_med_snatch = verify_build_z3(
        BuildSpec(
            name="W18_Trap_Medium_Snatch",
            level=5,
            class_levels={"class:fighter": 5},
            race="Human",
            base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Snatch"],
        ),
        cat,
        check_lean=False,
    )
    assert r_med_snatch["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_FEAT_04" in {c["axiom_id"] for c in r_med_snatch.get("unsat_core", [])}

    # Trap C: Small Halfling taking Dwarven Hatred Style (Medium size)
    r_sm_dhs = verify_build_z3(
        BuildSpec(
            name="W18_Trap_Small_DwarvenHatredStyle",
            level=5,
            class_levels={"class:fighter": 5},
            race="Halfling",
            base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Dwarven Hatred Style"],
        ),
        cat,
        check_lean=False,
    )
    assert r_sm_dhs["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_FEAT_04" in {c["axiom_id"] for c in r_sm_dhs.get("unsat_core", [])}

    # 2. Positive boundary checks: exact matching sizes prove PROVEN_LEGAL
    r_sm_go = verify_build_z3(
        BuildSpec(
            name="W18_Legal_Halfling_GoUnnoticed",
            level=5,
            class_levels={"class:fighter": 5},
            race="Halfling",
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 12},
            feats=["Go Unnoticed"],
        ),
        cat,
        check_lean=False,
    )
    assert r_sm_go["status"] == "PROVEN_LEGAL", f"Expected Halfling Go Unnoticed legal, got {r_sm_go}"

    r_sm_taunt = verify_build_z3(
        BuildSpec(
            name="W18_Legal_Gnome_Taunt",
            level=5,
            class_levels={"class:bard": 5},
            race="Gnome",
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 16},
            feats=["Taunt"],
        ),
        cat,
        check_lean=False,
    )
    assert r_sm_taunt["status"] == "PROVEN_LEGAL", f"Expected Gnome Taunt legal, got {r_sm_taunt}"

    r_med_dwarf = verify_build_z3(
        BuildSpec(
            name="W18_Legal_Dwarf_DwarvenHatredStyle",
            level=5,
            class_levels={"class:fighter": 5},
            race="Dwarf",
            base_abilities={"str": 16, "dex": 12, "con": 16, "int": 10, "wis": 14, "cha": 8},
            feats=["Dwarven Hatred Style"],
        ),
        cat,
        check_lean=False,
    )
    assert r_med_dwarf["status"] == "PROVEN_LEGAL", f"Expected Dwarf Dwarven Hatred Style legal, got {r_med_dwarf}"

    # 3. Combat model fixes: MODEL_VERSION bumped, EitR Vital Strike+Spring Attack requires Savage Charge,
    #    and Swashbuckler Precise Strike does not multiply on crits.
    assert MODEL_VERSION.startswith(("v2.5_", "v2.6_")), f"Unexpected MODEL_VERSION: {MODEL_VERSION}"
    bm = load_cr_benchmark(12)
    g_eitr_no_sc = OpenBuildGenome(
        chassis="fighter_two_handed",
        dip_split="pure",
        alignment="N",
        trait_pair=("Reactionary", "Indomitable Faith"),
        feat_genes=("Dodge", "Spring Attack", "Vital Strike", "Improved Vital Strike", "Weapon Focus", "Improved Critical"),
        belt_tier=4,
        headband_tier=2,
        cloak_tier=4,
        weapon_tier=3,
        armor_tier=2,
        ring_tier=2,
        boots_of_speed=True,
        consumable_strategy="none_standard",
        craft_mode="none",
        level=12,
        ruleset="elephant_in_the_room_2021",
    )
    spec_nsc, meta_nsc = _compile_spec_fast(g_eitr_no_sc, cat)
    ev_nsc = _evaluate_combat_and_value(g_eitr_no_sc, spec_nsc, meta_nsc, bm)
    meta_wsc = dict(meta_nsc, feats=list(meta_nsc["feats"]) + ["Savage Charge"])
    ev_wsc = _evaluate_combat_and_value(g_eitr_no_sc, spec_nsc, meta_wsc, bm)
    assert ev_nsc["fitness"] < ev_wsc["fitness"], (
        f"EitR Improved Vital Strike + Spring Attack without Savage Charge must score strictly below with Savage Charge: {ev_nsc['fitness']} vs {ev_wsc['fitness']}"
    )

    g_swash = OpenBuildGenome(
        chassis="swashbuckler_inspired",
        dip_split="pure",
        alignment="N",
        trait_pair=("Reactionary", "Indomitable Faith"),
        feat_genes=("Fencing Grace", "Weapon Focus", "Improved Critical", "Iron Will", "Toughness", "Dodge"),
        belt_tier=4,
        headband_tier=4,
        cloak_tier=4,
        weapon_tier=3,
        armor_tier=2,
        ring_tier=2,
        boots_of_speed=True,
        consumable_strategy="none_standard",
        craft_mode="none",
        level=12,
        ruleset="paizo_1pp",
    )
    spec_sw, meta_sw = _compile_spec_fast(g_swash, cat)
    ev_sw = _evaluate_combat_and_value(g_swash, spec_sw, meta_sw, bm)
    # With Precise Strike (+12) NOT multiplied by 1.30x on crit, Swashbuckler DPR stays strictly honest
    assert ev_sw["combat_stats"]["expected_dpr_vs_ac"] < 145.0, f"Unexpectedly inflated Swashbuckler DPR: {ev_sw['combat_stats']}"

    # 4. Trait ID collision fix (#74): Secret-Keeper (social, PZO9433 p.21) vs Secret Keeper (faith, PZO9472 p.9)
    #    Negative trap: two faith traits (Secret Keeper + Covert Channeler) -> PROVEN_ILLEGAL_UNSAT (A_TRAIT_01)
    r_double_faith = verify_build_z3(
        BuildSpec(
            name="W18_Trap_SecretKeeperFaith_Plus_CovertChanneler",
            level=5,
            class_levels={"class:fighter": 5},
            race="Human",
            traits=["Secret Keeper", "Covert Channeler"],
        ),
        cat,
        check_lean=False,
    )
    assert r_double_faith["status"] == "PROVEN_ILLEGAL_UNSAT"
    assert "A_TRAIT_01" in {c["axiom_id"] for c in r_double_faith.get("unsat_core", [])}

    #    Positive boundary: Secret-Keeper (social) + Covert Channeler (faith) -> PROVEN_LEGAL
    r_social_faith = verify_build_z3(
        BuildSpec(
            name="W18_Legal_SecretKeeperSocial_Plus_CovertChanneler",
            level=5,
            class_levels={"class:fighter": 5},
            race="Human",
            traits=["Secret-Keeper", "Covert Channeler"],
        ),
        cat,
        check_lean=False,
    )
    assert r_social_faith["status"] == "PROVEN_LEGAL", f"Expected Secret-Keeper (social) + Covert Channeler (faith) legal, got {r_social_faith}"

    #    Ensure zero duplicate trait IDs remain in dataset/pf1_ir_v1/traits.jsonl
    import json as _json
    from pathlib import Path as _Path
    _tids: set[str] = set()
    for _ln in (_Path(__file__).resolve().parent.parent / "dataset" / "pf1_ir_v1" / "traits.jsonl").read_text(encoding="utf-8").splitlines():
        if not _ln.strip():
            continue
        _tid = _json.loads(_ln)["id"]
        assert _tid not in _tids, f"Duplicate trait id in traits.jsonl: {_tid}"
        _tids.add(_tid)


def test_wave_a_oracle_z3_lean_ir_hardening() -> None:
    """Wave-A Oracle, Z3, Lean 4 & IR hardening: negative traps (PROVEN_ILLEGAL_UNSAT) +
    positive boundaries (PROVEN_LEGAL) for every newly sealed axiom and catalog fix."""
    from pf1_sys.z3_legality_prover import (
        AlchemistBombClaim,
        BonusLedgerEntry,
        BuildSpec,
        CombatRoutineClaim,
        CompanionClaim,
        DefenseLedgerClaim,
        EquipmentClaim,
        FamiliarClaim,
        InheritedRuleClaim,
        MetamagicClaim,
        OccultClaim,
        PF1Catalog,
        COMPANION_OR_FAMILIAR_CLASSES,
        SIMPLE_WEAPON_CLASSES,
        verify_build_z3,
    )

    cat = PF1Catalog()

    # 1. IR Catalog & Shards: Samurai levels, 12 missing casting blocks, 10 PrC real features, Vigilante specs
    sam = cat.resolve_class("class:samurai")
    assert sam is not None
    sam_fmap = {f["id"]: int(f["min_level"]) for f in sam.get("features", [])}
    assert sam_fmap.get("class_feature:samurai:mounted_archer") == 4, f"Expected mounted_archer@4, got {sam_fmap}"
    assert sam_fmap.get("class_feature:samurai:greater_resolve") == 9, f"Expected greater_resolve@9, got {sam_fmap}"

    for cast_cid in (
        "class:paladin", "class:unchained_summoner", "class:antipaladin", "class:hunter",
        "class:investigator", "class:shaman", "class:skald", "class:medium",
        "class:mesmerist", "class:occultist", "class:psychic", "class:spiritualist",
    ):
        crec = cat.resolve_class(cast_cid)
        assert crec is not None and isinstance(crec.get("spellcasting"), dict), f"Missing spellcasting block on {cast_cid}"

    for prc_cid in (
        "class:arcane_trickster", "class:assassin", "class:dragon_disciple", "class:duelist",
        "class:eldritch_knight", "class:hellknight", "class:horizon_walker", "class:mystic_theurge",
        "class:shadowdancer", "class:stalwart_defender",
    ):
        prec = cat.resolve_class(prc_cid)
        assert prec is not None and len(prec.get("features", [])) >= 2
        for fobj in prec.get("features", []):
            assert not str(fobj.get("name", "")).startswith("Level "), f"Stub feature left on {prc_cid}: {fobj}"

    vig_rec = cat.resolve_class("class:vigilante")
    assert vig_rec is not None and isinstance(vig_rec.get("specializations"), dict)
    assert vig_rec["specializations"]["avenger"]["bab_rate"] == "high"
    assert vig_rec["specializations"]["stalker"]["bab_rate"] == "med"

    # 2. SIMPLE_WEAPON_CLASSES & COMPANION_OR_FAMILIAR_CLASSES
    for sc in ("class:rogue", "class:unchained_rogue", "class:ninja"):
        assert sc in SIMPLE_WEAPON_CLASSES
    assert "class:antipaladin" in COMPANION_OR_FAMILIAR_CLASSES

    def _assert_unsat(label: str, spec: BuildSpec, expected_ax: str) -> None:
        r = verify_build_z3(spec, cat, check_lean=False)
        assert r["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {r['status']}"
        core = {c["axiom_id"] for c in r.get("unsat_core", [])}
        assert expected_ax in core, f"{label}: expected {expected_ax} in {core}"

    def _assert_legal(label: str, spec: BuildSpec, check_lean: bool = False) -> dict:
        r = verify_build_z3(spec, cat, check_lean=check_lean)
        assert r["status"] == "PROVEN_LEGAL", f"{label}: expected LEGAL, got {r.get('unsat_core')}"
        if check_lean:
            assert r.get("lean_kernel_verified") is True, f"{label}: Lean cert failed: {r.get('lean_message')}"
        return r

    # 3. Phantom auto-feature removals (negative traps + positive boundaries)
    _assert_unsat(
        "Ninja3_NoAutoEvasion",
        BuildSpec("WA_T1", 3, {"class:ninja": 3}, race="Tiefling", base_abilities={"str": 10, "dex": 14, "con": 12, "int": 10, "wis": 10, "cha": 14}, feats=["Fiendish Resilience"]),
        "A_FEAT_04",
    )
    _assert_legal(
        "Rogue3_HasEvasion",
        BuildSpec("WA_P1", 3, {"class:rogue": 3}, race="Tiefling", base_abilities={"str": 10, "dex": 14, "con": 12, "int": 10, "wis": 10, "cha": 14}, feats=["Fiendish Resilience"]),
    )
    _assert_unsat(
        "Antipaladin3_NoAutoPoisonUse",
        BuildSpec("WA_T2", 3, {"class:antipaladin": 3}, alignment="CE", skill_ranks={"Craft (alchemy)": 1}, feats=["Improved Unarmed Strike", "Adder Strike"]),
        "A_FEAT_04",
    )
    _assert_legal(
        "Ninja1_HasPoisonUse",
        BuildSpec("WA_P2", 1, {"class:ninja": 1}, skill_ranks={"Craft (alchemy)": 1}, feats=["Improved Unarmed Strike", "Adder Strike"]),
    )
    _assert_unsat(
        "UMonk5_NoAutoSlowFall",
        BuildSpec("WA_T3", 5, {"class:unchained_monk": 5}, alignment="LN", feats=["Slow Faller"]),
        "A_FEAT_04",
    )
    _assert_legal(
        "ChainedMonk5_HasSlowFall",
        BuildSpec("WA_P3", 5, {"class:monk": 5}, alignment="LN", feats=["Slow Faller"]),
    )
    _assert_unsat(
        "UMonk13_NoAutoAbundantStep",
        BuildSpec("WA_T4", 13, {"class:unchained_monk": 13}, alignment="LN", feats=["Dimensional Agility"]),
        "A_FEAT_04",
    )
    _assert_legal(
        "ChainedMonk13_HasAbundantStep",
        BuildSpec("WA_P4", 13, {"class:monk": 13}, alignment="LN", feats=["Dimensional Agility"]),
    )
    _assert_unsat(
        "UMonk17_NoAutoQuiveringPalm",
        BuildSpec("WA_T5", 17, {"class:unchained_monk": 17}, alignment="LN", feats=["Quivering Palm Adept"]),
        "A_FEAT_04",
    )
    _assert_legal(
        "ChainedMonk15_HasQuiveringPalm",
        BuildSpec("WA_P5", 15, {"class:monk": 15}, alignment="LN", feats=["Quivering Palm Adept"]),
    )
    _assert_unsat(
        "Skald1_RagingSong_NotRageFeature",
        BuildSpec("WA_T6", 1, {"class:skald": 1}, feats=["Extra Rage"]),
        "A_FEAT_04",
    )
    _assert_legal(
        "Barbarian1_HasRageFeature",
        BuildSpec("WA_P6", 1, {"class:barbarian": 1}, alignment="CN", feats=["Extra Rage"]),
    )

    # 4. Bonus feat slots (Cavalier, Samurai, Sorcerer, Inquisitor, Magus metamagic, Gunslinger grit, Ranger Combat Style bypass)
    _assert_legal(
        "Cavalier6_TeamworkAndCombatSlots",
        BuildSpec("WA_P7", 6, {"class:cavalier": 6}, race="Dwarf", feats=["Power Attack", "Weapon Focus", "Iron Will", "Paired Opportunists", "Cleave"]),
    )
    _assert_legal(
        "Samurai6_CombatBonusSlot",
        BuildSpec("WA_P8", 6, {"class:samurai": 6}, race="Dwarf", feats=["Power Attack", "Weapon Focus", "Iron Will", "Cleave"]),
    )
    _assert_legal(
        "Sorcerer7_BloodlineBonusSlot",
        BuildSpec("WA_P9", 7, {"class:sorcerer": 7}, race="Dwarf", feats=["Spell Focus", "Toughness", "Iron Will", "Improved Initiative", "Empower Spell"]),
    )
    _assert_legal(
        "Inquisitor6_TeamworkSlots",
        BuildSpec("WA_P10", 6, {"class:inquisitor": 6}, race="Dwarf", feats=["Toughness", "Iron Will", "Weapon Focus", "Outflank", "Precise Strike"]),
    )
    _assert_legal(
        "Magus5_MetamagicBonusSlot",
        BuildSpec("WA_P11", 5, {"class:magus": 5}, race="Dwarf", feats=["Toughness", "Iron Will", "Weapon Focus", "Empower Spell"]),
    )
    _assert_legal(
        "Gunslinger4_GritBonusSlot",
        BuildSpec("WA_P12", 4, {"class:gunslinger": 4}, race="Dwarf", feats=["Point-Blank Shot", "Precise Shot", "Extra Grit"]),
    )
    _assert_legal(
        "Ranger6_CombatStyle_BypassesPrereqs_Z3AndLean",
        BuildSpec(
            "WA_P13", 6, {"class:ranger": 6},
            base_abilities={"str": 14, "dex": 13, "con": 14, "int": 10, "wis": 14, "cha": 10},
            feats=["Improved Precise Shot"],
        ),
        check_lean=True,
    )
    _assert_unsat(
        "Fighter6_NoRangerStyle_ImprovedPreciseShot_Rejected",
        BuildSpec(
            "WA_T7", 6, {"class:fighter": 6},
            base_abilities={"str": 14, "dex": 13, "con": 14, "int": 10, "wis": 14, "cha": 10},
            feats=["Improved Precise Shot"],
        ),
        "A_FEAT_04",
    )

    # 5. Warpriest Fighter-level slot scoping, Vivisectionist Sneak Attack stacking, Class Mutual Exclusions
    _assert_unsat(
        "Warpriest4_WeaponSpec_GeneralSlotOnly_Rejected",
        BuildSpec(
            "WA_T8", 4, {"class:warpriest": 4},
            feats=["Weapon Focus", "Weapon Specialization"],
            pinned_feat_levels={"Weapon Focus": 3, "Weapon Specialization": 1},
        ),
        "A_FEAT_04",
    )
    _assert_legal(
        "Warpriest6_WeaponSpec_BonusSlot_Legal",
        BuildSpec(
            "WA_P14", 6, {"class:warpriest": 6},
            feats=["Weapon Focus", "Weapon Specialization"],
            pinned_feat_levels={"Weapon Focus": 3, "Weapon Specialization": 6},
        ),
    )
    _assert_unsat(
        "Rogue1_Vivi1_AT_SneakAttackDoubleDip_Blocked",
        BuildSpec(
            "WA_T9", 6,
            {"class:rogue": 1, "class:alchemist": 1, "class:wizard": 3, "class:arcane_trickster": 1},
            archetypes=["Vivisectionist"],
            base_abilities={"str": 10, "dex": 14, "con": 12, "int": 16, "wis": 10, "cha": 10},
            skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4},
            spells_cast=[("class:wizard", "Mage Hand")],
            class_progression=["class:rogue", "class:alchemist", "class:wizard", "class:wizard", "class:wizard", "class:arcane_trickster"],
        ),
        "A_CHRONO_01",
    )
    _assert_legal(
        "Rogue1_Vivi2_AT_StackedSneak2d6_Legal",
        BuildSpec(
            "WA_P15", 7,
            {"class:rogue": 1, "class:alchemist": 2, "class:wizard": 3, "class:arcane_trickster": 1},
            archetypes=["Vivisectionist"],
            base_abilities={"str": 10, "dex": 14, "con": 12, "int": 16, "wis": 10, "cha": 10},
            skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4},
            spells_cast=[("class:wizard", "Mage Hand")],
            class_progression=["class:rogue", "class:alchemist", "class:alchemist", "class:wizard", "class:wizard", "class:wizard", "class:arcane_trickster"],
        ),
    )
    for ex_lbl, ex_cls in (
        ("Rogue_Plus_URogue", {"class:rogue": 1, "class:unchained_rogue": 1}),
        ("Monk_Plus_UMonk", {"class:monk": 1, "class:unchained_monk": 1}),
        ("Summoner_Plus_USummoner", {"class:summoner": 1, "class:unchained_summoner": 1}),
    ):
        _assert_unsat(f"MutualExclusion_{ex_lbl}", BuildSpec(f"WA_ME_{ex_lbl}", 2, ex_cls, alignment="LN"), "A_CLASS_01")

    # 6. A_ATTACK_ECONOMY_02: Flurry (UMonk/Monk/Brawler L2+), Feral Combat Training, Haste Bomb
    _assert_legal(
        "UMonk1_Flurry2Attacks_Legal",
        BuildSpec("WA_P16", 1, {"class:unchained_monk": 1}, alignment="LN", combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", uses_flurry=True, attack_count=2)),
    )
    _assert_legal(
        "UMonk11_Flurry5Attacks_Legal",
        BuildSpec("WA_P17", 11, {"class:unchained_monk": 11}, alignment="LN", combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", uses_flurry=True, attack_count=5)),
    )
    _assert_unsat(
        "Brawler1_FlurryTooEarly_Blocked",
        BuildSpec("WA_T10", 1, {"class:brawler": 1}, combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", uses_flurry=True, attack_count=2)),
        "A_ATTACK_ECONOMY_02",
    )
    _assert_legal(
        "Brawler2_Flurry2Attacks_Legal",
        BuildSpec("WA_P18", 2, {"class:brawler": 2}, combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", uses_flurry=True, attack_count=2)),
    )
    _assert_unsat(
        "MonkFlurry_NaturalWithoutFCT_Blocked",
        BuildSpec("WA_T11", 5, {"class:unchained_monk": 5}, alignment="LN", combat_routine=CombatRoutineClaim(has_manufactured=False, total_natural_attacks=2, action_kind="full_attack", uses_flurry=True, attack_count=2)),
        "A_ATTACK_ECONOMY_02",
    )
    _assert_legal(
        "MonkFlurry_NaturalWithFCT_Legal",
        BuildSpec("WA_P19", 5, {"class:unchained_monk": 5}, alignment="LN", feats=["Weapon Focus", "Feral Combat Training"], combat_routine=CombatRoutineClaim(has_manufactured=False, total_natural_attacks=2, action_kind="full_attack", uses_flurry=True, attack_count=2)),
    )
    _assert_unsat(
        "Alchemist8_HasteBomb_NoHasteSource_Blocked",
        BuildSpec("WA_T12", 8, {"class:alchemist": 8}, alchemist_bomb_claim=AlchemistBombClaim(bombs_per_round=3, uses_fast_bombs=True)),
        "A_ATTACK_ECONOMY_01",
    )
    _assert_legal(
        "Alchemist8_HasteBomb_WithBootsOfSpeed_Legal",
        BuildSpec(
            "WA_P20", 8, {"class:alchemist": 8},
            items=[EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)],
            alchemist_bomb_claim=AlchemistBombClaim(bombs_per_round=3, uses_fast_bombs=True),
        ),
    )

    # 7. A_OCCULT_01: Kineticist Supercharge=5, Buffer<=1, Composite Spec L16, immuneNonlethal, Rage lockout, Occultist/Medium/Mesmerist/Psychic/Spiritualist
    _assert_legal(
        "Kineticist11_Supercharge_FullPlusMove_5_Legal",
        BuildSpec("WA_P21", 11, {"class:kineticist": 11}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 10, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=11, con_mod=4, gather_power_mode="full_plus_move", raw_composite_burn=2, raw_metakinesis_burn=3, burn_this_round=0, total_burn_today=0, claimed_nonlethal_burn=0)),
    )
    _assert_unsat(
        "Kineticist16_InternalBuffer2_PerTalent_Blocked",
        BuildSpec("WA_T13", 16, {"class:kineticist": 16}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 10, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=16, con_mod=4, internal_buffer_used=2)),
        "A_OCCULT_01",
    )
    _assert_legal(
        "Kineticist16_CompositeSpec_Minus1_Legal",
        BuildSpec("WA_P22", 16, {"class:kineticist": 16}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 10, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=16, con_mod=4, raw_composite_burn=2, burn_this_round=1, total_burn_today=1, claimed_nonlethal_burn=16)),
    )
    _assert_unsat(
        "Kineticist_ImmuneNonlethal_BurnBlocked",
        BuildSpec("WA_T14", 6, {"class:kineticist": 6}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 10, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=6, con_mod=4, burn_this_round=1, total_burn_today=1, claimed_nonlethal_burn=6, immune_to_nonlethal=True)),
        "A_OCCULT_01",
    )
    _assert_unsat(
        "RageLockout_PsychicCasting_Blocked",
        BuildSpec("WA_T15", 5, {"class:barbarian": 1, "class:psychic": 4}, alignment="CN", occult_claim=OccultClaim(is_psychic_caster=True, casts_thought_spell=True, thought_centered=True, active_rage_mode="rage")),
        "A_OCCULT_01",
    )
    _assert_unsat(
        "Occultist5_MentalFocusOverflow_Blocked",
        BuildSpec("WA_T16", 5, {"class:occultist": 5}, occult_claim=OccultClaim(is_occultist=True, occultist_level=5, int_mod=4, mental_focus_allocated=10)),
        "A_OCCULT_01",
    )
    _assert_legal(
        "Occultist5_MentalFocusExactCap_Legal",
        BuildSpec("WA_P23", 5, {"class:occultist": 5}, occult_claim=OccultClaim(is_occultist=True, occultist_level=5, int_mod=4, mental_focus_allocated=9, claimed_implements=3)),
    )
    _assert_unsat(
        "Medium5_Influence5_PCControlBlocked",
        BuildSpec("WA_T17", 5, {"class:medium": 5}, occult_claim=OccultClaim(is_medium=True, medium_level=5, medium_spirit_channeled=True, medium_influence=5, medium_pc_in_control=True)),
        "A_OCCULT_01",
    )
    _assert_legal(
        "Medium5_Influence4_SpiritSurgeLegal",
        BuildSpec("WA_P24", 5, {"class:medium": 5}, occult_claim=OccultClaim(is_medium=True, medium_level=5, medium_spirit_channeled=True, medium_influence=4, medium_pc_in_control=True, medium_uses_spirit_surge=True)),
    )
    _assert_unsat(
        "Mesmerist5_StareWillPenalty3_TooEarly",
        BuildSpec("WA_T18", 5, {"class:mesmerist": 5}, occult_claim=OccultClaim(is_mesmerist=True, mesmerist_level=5, claimed_stare_will_penalty=3, claimed_active_stares=1)),
        "A_OCCULT_01",
    )
    _assert_legal(
        "Mesmerist8_StareWillPenalty3_Legal",
        BuildSpec("WA_P25", 8, {"class:mesmerist": 8}, occult_claim=OccultClaim(is_mesmerist=True, mesmerist_level=8, claimed_stare_will_penalty=3, claimed_painful_stare_bonus=4, claimed_active_stares=1)),
    )
    _assert_unsat(
        "Psychic6_PhrenicPoolOverflow_Blocked",
        BuildSpec("WA_T19", 6, {"class:psychic": 6}, occult_claim=OccultClaim(is_psychic_caster=True, psychic_level=6, phrenic_ability_mod=3, phrenic_pool_spent=7)),
        "A_OCCULT_01",
    )
    _assert_unsat(
        "Spiritualist5_SharedConsciousness_WhenEctoplasmic_Blocked",
        BuildSpec("WA_T20", 5, {"class:spiritualist": 5}, occult_claim=OccultClaim(is_spiritualist=True, spiritualist_level=5, phantom_mode="ectoplasmic", claims_shared_consciousness=True, claimed_phantom_hd=4)),
        "A_OCCULT_01",
    )
    _assert_legal(
        "Spiritualist5_SharedConsciousness_WhenHarbored_Legal",
        BuildSpec("WA_P26", 5, {"class:spiritualist": 5}, occult_claim=OccultClaim(is_spiritualist=True, spiritualist_level=5, phantom_mode="harbored", claims_shared_consciousness=True, claimed_phantom_hd=4)),
    )

    # 8. A_STACKING_01..03: FAQ deflection+untyped Cha, distinct-source Temp HP, cross-type same-source collapse, exact replaced ability, Wild armor
    _assert_legal(
        "FAQ2013_SmiteDeflectionCha_Plus_NaturesWhispersUntypedCha_Legal",
        BuildSpec(
            "WA_P27", 4, {"class:paladin": 2, "class:oracle": 2}, alignment="LG",
            base_abilities={"str": 14, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 18},
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[
                    BonusLedgerEntry("ac", "smite_evil", "deflection", 4, ability_mod="cha"),
                    BonusLedgerEntry("ac", "natures_whispers", "untyped", 4, ability_mod="cha", is_stat_replacement=True, replaces_ability="dex"),
                ],
                claimed_bonus_totals={"ac": 8},
            ),
        ),
    )
    _assert_legal(
        "TempHP_DistinctSources_AidPlusFalseLife_Legal",
        BuildSpec(
            "WA_P28", 5, {"class:cleric": 5},
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[
                    BonusLedgerEntry("temp_hp", "aid", "untyped", 10),
                    BonusLedgerEntry("temp_hp", "false_life", "untyped", 12),
                ],
                claimed_bonus_totals={"temp_hp": 22},
            ),
        ),
    )
    _assert_unsat(
        "TempHP_SameSource_FalseLifeDouble_Blocked",
        BuildSpec(
            "WA_T21", 5, {"class:wizard": 5},
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[
                    BonusLedgerEntry("temp_hp", "false_life #1", "untyped", 10),
                    BonusLedgerEntry("temp_hp", "false_life #2", "untyped", 12),
                ],
                claimed_bonus_totals={"temp_hp": 22},
            ),
        ),
        "A_STACKING_01",
    )
    _assert_unsat(
        "SameSource_CrossType_DodgePlusUntyped_Blocked",
        BuildSpec(
            "WA_T22", 5, {"class:fighter": 5},
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[
                    BonusLedgerEntry("ac", "single_buff", "dodge", 2),
                    BonusLedgerEntry("ac", "single_buff", "untyped", 3),
                ],
                claimed_bonus_totals={"ac": 5},
            ),
        ),
        "A_STACKING_01",
    )
    _assert_unsat(
        "ExactReplacedAbility_WisConflict_Blocked",
        BuildSpec(
            "WA_T23", 5, {"class:paladin": 5}, alignment="LG",
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[
                    BonusLedgerEntry("will", "wis_mod", "untyped", 2, ability_mod="wis"),
                    BonusLedgerEntry("will", "steadfast_personality", "untyped", 4, ability_mod="cha", is_stat_replacement=True, replaces_ability="wis"),
                ],
                claimed_bonus_totals={"will": 6},
            ),
        ),
        "A_STACKING_03",
    )
    _assert_unsat(
        "WildArmor_OnBeastShapeSpell_NotWildShape_Blocked",
        BuildSpec(
            "WA_T24", 8, {"class:wizard": 8},
            items=[EquipmentClaim("+1 Wild Full Plate", slot="armor", cost_gp=17650, armor_weight="heavy", base_enhancement=1, special_equiv=3, special_abilities=["wild"])],
            feats=["Light Armor Proficiency", "Medium Armor Proficiency", "Heavy Armor Proficiency"],
            combat_routine=CombatRoutineClaim(polymorph_active=True, polymorph_is_wild_shape=False),
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[BonusLedgerEntry("ac", "wild full plate", "armor", 9)],
                claimed_bonus_totals={"ac": 9},
            ),
        ),
        "A_INHERIT_01",
    )
    _assert_legal(
        "WildArmor_OnDruidWildShape_Legal",
        BuildSpec(
            "WA_P29", 8, {"class:druid": 8}, alignment="NG",
            items=[EquipmentClaim("+1 Wild Hide Armor", slot="armor", cost_gp=16165, armor_weight="medium", base_enhancement=1, special_equiv=3, special_abilities=["wild"])],
            combat_routine=CombatRoutineClaim(polymorph_active=True, polymorph_is_wild_shape=True),
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[BonusLedgerEntry("ac", "wild hide armor", "armor", 5)],
                claimed_bonus_totals={"ac": 5},
            ),
        ),
    )

    # 9. A_METAMAGIC_01 & Lean CharacterLegality.lean: Spontaneous Quicken+non-Quicken swift, Spell Perfection, Heighten, Warpriest Fervor
    _assert_legal(
        "Spontaneous_QuickenPlusEmpower_StandardSpell_Swift_Z3AndLean",
        BuildSpec(
            "WA_P30", 18, {"class:sorcerer": 18},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 20},
            feats=["Quicken Spell", "Empower Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:sorcerer",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Quicken Spell", "Empower Spell"],
                    claimed_casting_time="swift",
                    base_casting_time="standard",
                )
            ],
        ),
        check_lean=True,
    )
    _assert_unsat(
        "SpellPerfection_PreReductionOver9_Blocked",
        BuildSpec(
            "WA_T25", 15, {"class:wizard": 15},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
            skill_ranks={"Spellcraft": 15},
            feats=["Quicken Spell", "Empower Spell", "Maximize Spell", "Spell Perfection"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Chain Lightning",
                    original_level=6,
                    metamagic_feats=["Quicken Spell"],
                    reducer_total=4,
                    claimed_effective_slot=6,
                    uses_spell_perfection=True,
                    spell_perfection_free_feat="Quicken Spell",
                )
            ],
        ),
        "A_METAMAGIC_01",
    )
    _assert_legal(
        "SpellPerfection_PreReduction9_FreeQuicken_Legal",
        BuildSpec(
            "WA_P31", 15, {"class:wizard": 15},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
            skill_ranks={"Spellcraft": 15},
            feats=["Quicken Spell", "Empower Spell", "Maximize Spell", "Spell Perfection"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Cone of Cold",
                    original_level=5,
                    metamagic_feats=["Quicken Spell"],
                    reducer_total=4,
                    claimed_effective_slot=5,
                    uses_spell_perfection=True,
                    spell_perfection_free_feat="Quicken Spell",
                    claimed_perfection_feat_doubling=2,
                )
            ],
        ),
    )
    _assert_unsat(
        "Heighten_PlusReducer_DCExceedsSlot_Blocked",
        BuildSpec(
            "WA_T26", 10, {"class:wizard": 10},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            traits=["Magical Lineage"],
            feats=["Heighten Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Heighten Spell"],
                    metamagic_adjustments=[2],
                    reducer_total=1,
                    claimed_effective_slot=4,
                    heighten_target_level=5,
                    claimed_dc_level=5,
                )
            ],
        ),
        "A_METAMAGIC_02",
    )
    _assert_legal(
        "Warpriest2_FervorSwiftSelfCast_Legal",
        BuildSpec(
            "WA_P32", 4, {"class:warpriest": 4},
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 10},
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:warpriest",
                    spell_name="Divine Favor",
                    original_level=1,
                    metamagic_feats=[],
                    claimed_casting_time="swift",
                    uses_fervor_self_cast=True,
                    fervor_is_self_target=True,
                )
            ],
        ),
    )

    # 10. A_INHERIT_01: Magic Fang legal on non-Monk unarmed strike (CRB p. 308 / InheritedRules.lean:141)
    _assert_legal(
        "Druid5_MagicFang_OnNonMonkUnarmed_Legal",
        BuildSpec("WA_P33", 5, {"class:druid": 5}, alignment="NG", inherited_rule_claim=InheritedRuleClaim(casts_magic_fang_on_unarmed=True, is_monk_unarmed=False)),
    )
    _assert_unsat(
        "Fighter5_MagicWeapon_OnNonMonkUnarmed_Blocked",
        BuildSpec("WA_T27", 5, {"class:fighter": 5}, inherited_rule_claim=InheritedRuleClaim(casts_magic_weapon_on_unarmed=True, is_monk_unarmed=False)),
        "A_INHERIT_01",
    )

    # 11. FamiliarClaim strict feature gating & Animal Companion EDL
    _assert_unsat(
        "BaseSorcerer_NoFamiliarFeature_Blocked",
        BuildSpec("WA_T28", 5, {"class:sorcerer": 5}, familiar=FamiliarClaim(master_max_hp=30, claimed_familiar_hp=15)),
        "A_MULTIBODY_03",
    )
    _assert_unsat(
        "Wizard_BondedObject_FamiliarBlocked",
        BuildSpec("WA_T29", 5, {"class:wizard": 5}, familiar=FamiliarClaim(master_max_hp=30, claimed_familiar_hp=15, wizard_bond_choice="bonded_object")),
        "A_MULTIBODY_03",
    )
    _assert_legal(
        "Witch1_Sorcerer5_BoonCompanion_FamiliarEDL5_Legal",
        BuildSpec(
            "WA_P34", 6, {"class:witch": 1, "class:sorcerer": 5},
            feats=["Boon Companion"],
            familiar=FamiliarClaim(master_max_hp=36, claimed_familiar_hp=18, has_boon_companion=True, claimed_effective_master_level=5),
        ),
    )
    _assert_unsat(
        "Witch1_Sorcerer5_NoBoon_FamiliarEDL6_Blocked",
        BuildSpec(
            "WA_T30", 6, {"class:witch": 1, "class:sorcerer": 5},
            familiar=FamiliarClaim(master_max_hp=36, claimed_familiar_hp=18, claimed_effective_master_level=6),
        ),
        "A_MULTIBODY_03",
    )
    _assert_legal(
        "SylvanSorcerer1_CompanionEDL1_Legal",
        BuildSpec("WA_P35", 1, {"class:sorcerer": 1}, archetypes=["archetype:sorcerer:wildblooded-sylvan"], companion=CompanionClaim(claimed_edl=1)),
    )
    _assert_legal(
        "Paladin5_MountEDL5_Legal",
        BuildSpec("WA_P36", 5, {"class:paladin": 5}, alignment="LG", companion=CompanionClaim(claimed_edl=5)),
    )
    _assert_legal(
        "LunarOracle4_CompanionEDL4_Legal",
        BuildSpec("WA_P37", 4, {"class:oracle": 4}, companion=CompanionClaim(claimed_edl=4, companion_source="lunar_oracle")),
    )

    # 12. Vigilante Avenger (high BAB) vs Stalker (med BAB) in Z3 + Lean
    r_av = _assert_legal(
        "Vigilante4_Avenger_FullBAB_Z3AndLean",
        BuildSpec("WA_P38", 4, {"class:vigilante": 4}, vigilante_specialization="avenger"),
        check_lean=True,
    )
    assert r_av["computed_bab"] == 4, f"Expected Avenger L4 BAB 4, got {r_av['computed_bab']}"
    r_st = _assert_legal(
        "Vigilante4_Stalker_MedBAB_Z3AndLean",
        BuildSpec("WA_P39", 4, {"class:vigilante": 4}, vigilante_specialization="stalker"),
        check_lean=True,
    )
    assert r_st["computed_bab"] == 3, f"Expected Stalker L4 BAB 3, got {r_st['computed_bab']}"

    # 13. Runtime Oracle & Combat Engine Fixes (Vulnerability-before-ER, Polymorph NA=0, Dirge of Doom, Burn floor/KO, BonusLedger, Dragon Disciple)
    import numpy as _np
    from engine.sim import resolve_live_polymorph_ac, _apply_damage_and_emit
    from engine.types import CreatureV2, UnitV2
    from engine.conditions import ConditionTracker
    from engine.occult_kineticist import apply_nonlethal_healing, is_burn_ko
    from pf1_sys.differential_fuzz_oracle import _resolve_bonus_ledger
    from pf1_sys.feats_prestige import PRESTIGE_CLASSES

    # (a) Vulnerability (+50%) strictly BEFORE Energy Resistance (Bestiary p. 305)
    _base_c = dict(cr=5.0, ctype="humanoid", size="Medium", footprint=1, fort=4, ref=4, will=4, cmd=18, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1)
    atk_u = UnitV2(uid=1, team=0, spec=CreatureV2(name="Caster", hp=50, ac=15, touch_ac=12, **_base_c), x=0, y=0, hp=50)
    def_spec = CreatureV2(name="IceVuln", hp=100, ac=15, touch_ac=12, energy_resist=(("fire", 10),), energy_vulnerable=frozenset({"fire"}), **_base_c)
    u_v1 = UnitV2(uid=2, team=1, spec=def_spec, x=1, y=0, hp=100)
    dealt_10 = _apply_damage_and_emit(atk_u, u_v1, 10.0, "fire", frozenset(), 0.0, 1, {}, _np.random.default_rng(1), {}, is_spell=True)
    assert dealt_10 == 5, f"10 fire vs Resist 10 + Vuln must deal floor(10*1.5)-10 = 5, got {dealt_10}"
    u_v2 = UnitV2(uid=3, team=1, spec=def_spec, x=1, y=0, hp=100)
    dealt_20 = _apply_damage_and_emit(atk_u, u_v2, 20.0, "fire", frozenset(), 0.0, 1, {}, _np.random.default_rng(1), {}, is_spell=True)
    assert dealt_20 == 20, f"20 fire vs Resist 10 + Vuln must deal floor(20*1.5)-10 = 20, got {dealt_20}"

    # (b) Polymorph replaces racial NA even when form_natural_armor == 0 (CRB p. 212)
    poly_zero = resolve_live_polymorph_ac(
        10, racial_natural_armor=4, form_natural_armor=0, continuous_natural_bonus=2, polymorph_active=True,
    )
    assert poly_zero["active_natural_armor"] == 2, f"Expected 0 form NA + 2 amulet = 2, got {poly_zero}"

    # (c) Dirge of Doom + escalating fear (asymmetric: Dirge + escalating -> frightened; escalating + Dirge -> shaken)
    ct_a = ConditionTracker()
    ct_a.apply("shaken", turns=5, source="dirge_of_doom", allow_escalation=False)
    ct_a.apply("shaken", turns=3, source="cause_fear", allow_escalation=True)
    assert ct_a.active_set() == {"frightened"}, f"Dirge + escalating shaken must yield frightened, got {ct_a.active_set()}"
    ct_b = ConditionTracker()
    ct_b.apply("shaken", turns=3, source="cause_fear", allow_escalation=True)
    ct_b.apply("shaken", turns=5, source="dirge_of_doom", allow_escalation=False)
    assert ct_b.active_set() == {"shaken"}, f"Escalating shaken + Dirge must remain shaken, got {ct_b.active_set()}"

    # (d) Kineticist Burn unhealable floor & Temp HP nonlethal KO
    assert apply_nonlethal_healing(30, 25, burn_points=2, character_level=10, is_full_8h_rest=False) == 20
    assert apply_nonlethal_healing(30, 25, burn_points=2, character_level=10, is_full_8h_rest=True) == 5
    assert is_burn_ko(30, 20, 10) is False
    assert is_burn_ko(31, 20, 10) is True

    # (e) Differential oracle _resolve_bonus_ledger same-source cross-type dedup & +5 inherent cap
    res_led = _resolve_bonus_ledger([
        {"target": "ac", "source": "same_buff", "bonusType": "dodge", "value": 2},
        {"target": "ac", "source": "same_buff", "bonusType": "untyped", "value": 3},
        {"target": "str", "source": "wish", "bonusType": "inherent", "value": 8},
    ])
    assert res_led["ac"] == 3, f"Same-source dodge+untyped must collapse to 3, got {res_led}"
    assert res_led["str"] == 5, f"Inherent bonus must cap at +5, got {res_led}"

    # (f) Dragon Disciple default entry uses spontaneous arcane caster (not prepared base Magus)
    dd_entry = PRESTIGE_CLASSES["Dragon Disciple"]["default_entry"]
    assert all(cls_n.lower() != "magus" for cls_n, _ in dd_entry), f"Dragon Disciple default entry must not use prepared base Magus: {dd_entry}"


def test_wave_d_auto_granted_feat_prereq_lean_chronology() -> None:
    """Wave-D Crack 1: Z3-vs-Lean auto-granted feat prerequisite chronology across all auto-grants."""
    from pf1_sys.z3_legality_prover import BuildSpec, PF1Catalog, verify_build_z3

    cat = PF1Catalog()

    # Exact CEGAR witness build: Swashbuckler 9 [Inspired Blade] / Paladin 2 / Fighter 1
    # with explicit redundant Weapon Finesse alongside Fencing Grace.
    spec_swash_exact = BuildSpec(
        "L12_1pp_swashbuckler_inspired_dbl_pal2_ftr1_LG_c260a606d0",
        12,
        {"class:swashbuckler": 9, "class:paladin": 2, "class:fighter": 1},
        race="Human",
        alignment="LG",
        archetypes=["Inspired Blade"],
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 12, "wis": 10, "cha": 14},
        feats=[
            "Great Fortitude",
            "Weapon Focus",
            "Weapon Finesse",
            "Dodge",
            "Iron Will",
            "Toughness",
            "Fencing Grace",
            "Improved Initiative",
            "Combat Reflexes",
            "Improved Critical",
        ],
    )
    res_swash = verify_build_z3(spec_swash_exact, cat, check_lean=True)
    assert res_swash["status"] == "PROVEN_LEGAL", f"Swashbuckler exact build failed Z3: {res_swash}"
    assert res_swash["lean_kernel_verified"] is True, (
        f"Swashbuckler exact build failed Lean 4 kernel: {res_swash.get('lean_kernel_message')}"
    )

    # Also verify Swashbuckler WITHOUT redundant explicit Weapon Finesse certifies in Z3 + Lean 4
    spec_swash_no_wf = BuildSpec(
        "Legal_Swash9_Pal2_Ftr1_NoExplicitWF",
        12,
        {"class:swashbuckler": 9, "class:paladin": 2, "class:fighter": 1},
        race="Human",
        alignment="LG",
        archetypes=["Inspired Blade"],
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 12, "wis": 10, "cha": 14},
        feats=["Weapon Focus", "Fencing Grace", "Combat Reflexes", "Improved Critical"],
    )
    res_no_wf = verify_build_z3(spec_swash_no_wf, cat, check_lean=True)
    assert res_no_wf["status"] == "PROVEN_LEGAL", f"Swashbuckler no-WF failed Z3: {res_no_wf}"
    assert res_no_wf["lean_kernel_verified"] is True, (
        f"Swashbuckler no-WF failed Lean 4 kernel: {res_no_wf.get('lean_kernel_message')}"
    )

    # Generalized auto-grant check: Monk with explicit redundant Improved Unarmed Strike scheduled AFTER Deflect Arrows
    spec_monk_ius = BuildSpec(
        "Legal_Monk6_DeflectArrows_BeforeExplicitIUS",
        6,
        {"class:monk": 6},
        race="Human",
        alignment="LN",
        base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 16, "cha": 8},
        feats=["Deflect Arrows", "Improved Unarmed Strike"],
        pinned_feat_levels={"Deflect Arrows": 1, "Improved Unarmed Strike": 5},
    )
    res_monk = verify_build_z3(spec_monk_ius, cat, check_lean=True)
    assert res_monk["status"] == "PROVEN_LEGAL", f"Monk auto-IUS failed Z3: {res_monk}"
    assert res_monk["lean_kernel_verified"] is True, (
        f"Monk auto-IUS failed Lean 4 kernel: {res_monk.get('lean_kernel_message')}"
    )

    # Negative trap 1: Non-Swashbuckler taking Fencing Grace BEFORE explicit Weapon Finesse MUST be UNSAT
    trap_non_swash = BuildSpec(
        "Trap_Fighter6_FencingGrace_Before_WeaponFinesse",
        6,
        {"class:fighter": 6},
        race="Human",
        alignment="N",
        base_abilities={"str": 12, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Weapon Focus", "Fencing Grace", "Weapon Finesse"],
        pinned_feat_levels={"Weapon Focus": 1, "Fencing Grace": 2, "Weapon Finesse": 5},
    )
    res_trap1 = verify_build_z3(trap_non_swash, cat, check_lean=False)
    assert res_trap1["status"] == "PROVEN_ILLEGAL_UNSAT", f"Expected UNSAT for non-Swashbuckler FG before WF: {res_trap1}"
    core1 = {c["axiom_id"] for c in res_trap1.get("unsat_core") or []}
    assert "A_FEAT_01" in core1, f"Expected A_FEAT_01 in {core1}"

    # Negative trap 2: Fighter 5 / Swashbuckler 1 taking Fencing Grace at L3 BEFORE Swashbuckler dip at L6 MUST be UNSAT
    trap_late_swash = BuildSpec(
        "Trap_Ftr5_Swash1_FencingGrace_L3_BeforeDip",
        6,
        {"class:fighter": 5, "class:swashbuckler": 1},
        class_progression=["class:fighter"] * 5 + ["class:swashbuckler"],
        race="Human",
        alignment="N",
        base_abilities={"str": 12, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Weapon Focus", "Fencing Grace", "Weapon Finesse"],
        pinned_feat_levels={"Weapon Focus": 1, "Fencing Grace": 3, "Weapon Finesse": 5},
    )
    res_trap2 = verify_build_z3(trap_late_swash, cat, check_lean=False)
    assert res_trap2["status"] == "PROVEN_ILLEGAL_UNSAT", f"Expected UNSAT for late-dip Swashbuckler FG at L3: {res_trap2}"
    core2 = {c["axiom_id"] for c in res_trap2.get("unsat_core") or []}
    assert "A_FEAT_01" in core2, f"Expected A_FEAT_01 in {core2}"


def test_abp_formal_axioms_traps_and_boundaries() -> None:
    """Phase 5 ABP formal verification: paired negative traps (exact unsat_core axiom_id)
    and positive boundary tests for all 5 ABP Z3 axioms plus 1PP isolation & oracle vectors."""
    from pf1_sys.export_foundry_oracle import _build_abp_golden_vectors
    from pf1_sys.z3_legality_prover import (
        AXIOM_REGISTRY,
        AbpConfigClaim,
        BuildSpec,
        EquipmentClaim,
        PF1Catalog,
        verify_build_z3,
    )

    cat = PF1Catalog()
    for ax_id in (
        "A_ABP_PROWESS_BUDGET",
        "A_ABP_ATTUNEMENT_CAP",
        "A_ABP_SPECIAL_TAX",
        "A_ABP_LEGENDARY_GIFTS",
        "A_ABP_BIG_SIX_FORBIDDEN",
    ):
        assert ax_id in AXIOM_REGISTRY, f"Missing {ax_id} in AXIOM_REGISTRY"
        assert AXIOM_REGISTRY[ax_id].get("original_book_verified") is False

    def _assert_abp_trap(spec: BuildSpec, expected_axiom: str, label: str) -> None:
        res = verify_build_z3(spec, cat, check_lean=False)
        core = {c["axiom_id"] for c in res.get("unsat_core") or []}
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
        assert expected_axiom in core, f"{label}: expected {expected_axiom} in {sorted(core)}"

    def _assert_abp_legal(spec: BuildSpec, label: str) -> None:
        res = verify_build_z3(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_LEGAL", f"{label}: expected PROVEN_LEGAL, got {res}"

    # 0. Strict 1PP isolation: abp_config=None and mode="disabled" permit standard Big Six gear
    _assert_abp_legal(
        BuildSpec(
            "ABP_Isolation_Disabled",
            10,
            {"class:fighter": 10},
            abp_config=AbpConfigClaim(mode="disabled"),
            items=[
                EquipmentClaim("Cloak of Resistance +2", slot="shoulders", cost_gp=4000),
                EquipmentClaim("+2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2),
            ],
        ),
        "disabled ABP strict 1PP isolation",
    )

    # 1. A_ABP_PROWESS_BUDGET (negative traps + positive boundaries)
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_Prowess_PhysOverBudget_L10",
            10,
            {"class:fighter": 10},
            abp_config=AbpConfigClaim(mode="standard", physical_prowess={"str": 4}),
        ),
        "A_ABP_PROWESS_BUDGET",
        "L10 physical prowess +4 exceeds +2 budget",
    )
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_Prowess_PerStatCap_L13",
            13,
            {"class:wizard": 13},
            abp_config=AbpConfigClaim(mode="standard", mental_prowess={"int": 6}),
        ),
        "A_ABP_PROWESS_BUDGET",
        "L13 mental prowess +6 exceeds +4 per-stat cap",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_Prowess_L13_Split4_2",
            13,
            {"class:wizard": 13},
            abp_config=AbpConfigClaim(
                mode="standard",
                mental_prowess={"int": 4, "wis": 2},
                physical_prowess={"dex": 4, "con": 2},
            ),
        ),
        "L13 exact mental/physical prowess boundary",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_Prowess_UnifiedFlexiblePool_L13",
            13,
            {"class:fighter": 13},
            abp_config=AbpConfigClaim(
                mode="standard",
                prowess_allocation_mode="unified_flexible_pool",
                physical_prowess={"str": 4, "dex": 4, "con": 4},
                mental_prowess={},
            ),
        ),
        "L13 unified flexible prowess pool boundary",
    )

    # 2. A_ABP_ATTUNEMENT_CAP (negative traps + positive boundaries)
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_Attunement_SingleOver_L8",
            8,
            {"class:fighter": 8},
            abp_config=AbpConfigClaim(mode="standard", claimed_weapon_attunement=2),
        ),
        "A_ABP_ATTUNEMENT_CAP",
        "L8 single weapon attunement +2 exceeds +1 cap",
    )
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_Attunement_SplitOver_L9_Raw",
            9,
            {"class:fighter": 9},
            abp_config=AbpConfigClaim(
                mode="standard",
                weapon_attunement_scope="raw_single_or_split",
                weapon_attunement_split=True,
                claimed_weapon_attunement=2,
            ),
        ),
        "A_ABP_ATTUNEMENT_CAP",
        "L9 RAW split weapon attunement +2 exceeds +1 split cap",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_Attunement_L9_TwfAndShieldParity",
            9,
            {"class:fighter": 9},
            abp_config=AbpConfigClaim(
                mode="standard",
                weapon_attunement_scope="twf_full_parity",
                weapon_attunement_split=True,
                claimed_weapon_attunement=2,
                armor_shield_attunement_scope="shield_full_parity",
                armor_attunement_split=True,
                claimed_armor_attunement=2,
            ),
        ),
        "L9 twf_full_parity and shield_full_parity boundary",
    )

    # 3. A_ABP_SPECIAL_TAX (negative traps + positive boundaries)
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_SpecialTax_RawSubtract_Unreduced",
            9,
            {"class:fighter": 9},
            abp_config=AbpConfigClaim(
                mode="standard",
                special_ability_tax_mode="raw_subtract",
                claimed_weapon_attunement=2,
                claimed_weapon_special_equiv=1,
                claimed_effective_weapon_enh=2,
            ),
        ),
        "A_ABP_SPECIAL_TAX",
        "L9 raw_subtract must subtract +1 special from +2 attunement",
    )
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_SpecialTax_RawSubtract_OverflowSuppressed",
            9,
            {"class:fighter": 9},
            abp_config=AbpConfigClaim(
                mode="standard",
                special_ability_tax_mode="raw_subtract",
                claimed_weapon_attunement=2,
                claimed_weapon_special_equiv=3,
                claimed_effective_weapon_enh=0,
            ),
        ),
        "A_ABP_SPECIAL_TAX",
        "L9 raw_subtract +3 special exceeds +2 attunement",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_SpecialTax_RawSubtract_Plus0Flaming",
            9,
            {"class:fighter": 9},
            abp_config=AbpConfigClaim(
                mode="standard",
                special_ability_tax_mode="raw_subtract",
                claimed_weapon_attunement=2,
                claimed_weapon_special_equiv=1,
                claimed_effective_weapon_enh=1,
            ),
            items=[EquipmentClaim("Flaming Longsword", slot="weapon", cost_gp=2315, base_enhancement=0, special_equiv=1)],
        ),
        "L9 raw_subtract legal +0 Flaming Longsword with +1 effective enhancement",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_SpecialTax_SeparateBudget_Plus3Special",
            9,
            {"class:fighter": 9},
            abp_config=AbpConfigClaim(
                mode="standard",
                special_ability_tax_mode="separate_budget",
                claimed_weapon_attunement=2,
                claimed_weapon_special_equiv=3,
                claimed_effective_weapon_enh=2,
            ),
        ),
        "L9 separate_budget keeps full +2 flat enhancement alongside +3 special",
    )

    # 4. A_ABP_LEGENDARY_GIFTS (negative traps + positive boundaries)
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_LegendaryGifts_Early_L18",
            18,
            {"class:fighter": 18},
            abp_config=AbpConfigClaim(mode="standard", legendary_gifts=["legendary_shieldmaster"]),
        ),
        "A_ABP_LEGENDARY_GIFTS",
        "L18 standard ABP has 0 legendary gift budget",
    )
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_LegendaryGifts_OverBudget_L19",
            19,
            {"class:fighter": 19},
            abp_config=AbpConfigClaim(
                mode="standard",
                legendary_gifts=["legendary_twin_weapons", "legendary_shieldmaster", "legendary_body"],
            ),
        ),
        "A_ABP_LEGENDARY_GIFTS",
        "L19 4 gift points exceeds L19 budget of 3",
    )
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_LegendaryAbility_InherentPlus6",
            20,
            {"class:fighter": 20},
            abp_config=AbpConfigClaim(
                mode="standard",
                legendary_gifts=[{"gift_id": "legendary_ability", "target": "str"}] * 6,
            ),
        ),
        "A_ABP_LEGENDARY_GIFTS",
        "6 legendary_ability picks on Str exceeds inherent +5 clamp",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_LegendaryGifts_L18_NoMagicItems_Eff20",
            18,
            {"class:fighter": 18},
            abp_config=AbpConfigClaim(
                mode="no_magic_items",
                legendary_gifts=(
                    [{"gift_id": "legendary_ability", "target": "str"}] * 5
                    + [{"gift_id": "legendary_twin_weapons"}, {"gift_id": "legendary_shieldmaster"}]
                ),
                claimed_inherent_from_abp={"str": 5},
            ),
            inherent_bonuses={"str": 5},
        ),
        "L18 no_magic_items (eff L20) 8 gift points + +5 inherent backed by legendary_ability",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_LegendaryGifts_L20_NoMagicItems_Eff22_12Pts",
            20,
            {"class:fighter": 20},
            abp_config=AbpConfigClaim(
                mode="no_magic_items",
                legendary_gifts=(
                    [{"gift_id": "legendary_ability", "target": "str"}] * 5
                    + [{"gift_id": "legendary_ability", "target": "con"}] * 4
                    + [{"gift_id": "legendary_twin_weapons"}, {"gift_id": "legendary_shieldmaster"}]
                ),
                claimed_inherent_from_abp={"str": 5, "con": 4},
            ),
        ),
        "L20 no_magic_items (eff L22) 12 gift points boundary",
    )

    # 5. A_ABP_BIG_SIX_FORBIDDEN (negative traps + positive boundaries)
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_BigSix_Cloak_Forbidden",
            10,
            {"class:fighter": 10},
            abp_config=AbpConfigClaim(mode="standard", big_six_item_policy="forbid"),
            items=[EquipmentClaim("Cloak of Resistance +2", slot="shoulders", cost_gp=4000)],
        ),
        "A_ABP_BIG_SIX_FORBIDDEN",
        "RAW ABP forbids Cloak of Resistance",
    )
    _assert_abp_trap(
        BuildSpec(
            "Trap_ABP_BigSix_FlatWeaponEnh_Forbidden",
            10,
            {"class:fighter": 10},
            abp_config=AbpConfigClaim(mode="standard", big_six_item_policy="forbid"),
            items=[EquipmentClaim("+2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2)],
        ),
        "A_ABP_BIG_SIX_FORBIDDEN",
        "RAW ABP forbids flat +2 weapon enhancement",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_BigFourOnly_AllowsMagicWeapon",
            10,
            {"class:fighter": 10},
            abp_config=AbpConfigClaim(
                mode="standard",
                special_ability_tax_mode="no_weapon_armor_abp",
                big_six_item_policy="forbid",
            ),
            items=[EquipmentClaim("+2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2)],
        ),
        "no_weapon_armor_abp allows standard +2 Longsword",
    )
    _assert_abp_legal(
        BuildSpec(
            "Legal_ABP_StackingOnlyPolicy_AllowsLegacyCloak",
            10,
            {"class:fighter": 10},
            abp_config=AbpConfigClaim(mode="standard", big_six_item_policy="stacking_only"),
            items=[EquipmentClaim("Cloak of Resistance +2", slot="shoulders", cost_gp=4000)],
        ),
        "stacking_only policy allows legacy Cloak of Resistance",
    )

    # 6. Golden oracle ABP section sanity check
    abp_vec = _build_abp_golden_vectors(cat)
    assert abp_vec["original_book_verified"] is False
    assert len(abp_vec["table_5_2_levels_1_to_22"]) == 22
    assert len(abp_vec["z3_legal_boundaries"]) >= 2
    assert len(abp_vec["z3_negative_traps"]) == 5


if __name__ == "__main__":
    tests = [
        ("test_exploit_dna_hypergraph_census_and_hubs", test_exploit_dna_hypergraph_census_and_hubs),
        ("test_hypergraph_3hop_cliques_and_cli_queries", test_hypergraph_3hop_cliques_and_cli_queries),
        ("test_qd_unsat_repair_beats_blind_search_1pp", test_qd_unsat_repair_beats_blind_search_1pp),
        ("test_qd_eitr_2021_archive_and_a_eitr_01_repairs", test_qd_eitr_2021_archive_and_a_eitr_01_repairs),
        ("test_cross_class_brokenness_dna_convergence", test_cross_class_brokenness_dna_convergence),
        ("test_cegar_sealed_axiom_cracks_and_zero_archive_leaks", test_cegar_sealed_axiom_cracks_and_zero_archive_leaks),
        ("test_generalized_ir_rule_shapes", test_generalized_ir_rule_shapes),
        ("test_generalized_class_proficiency_auto_grants", test_generalized_class_proficiency_auto_grants),
        ("test_round1_luna_hardening_traps_and_boundaries", test_round1_luna_hardening_traps_and_boundaries),
        ("test_round2_luna_hardening_traps_and_boundaries", test_round2_luna_hardening_traps_and_boundaries),
        ("test_round3_luna_hardening_traps_and_boundaries", test_round3_luna_hardening_traps_and_boundaries),
        ("test_round4_luna_hardening_traps_and_boundaries", test_round4_luna_hardening_traps_and_boundaries),
        ("test_round5_luna_hardening_traps_and_boundaries", test_round5_luna_hardening_traps_and_boundaries),
        ("test_round6_luna_hardening_traps_and_boundaries", test_round6_luna_hardening_traps_and_boundaries),
        ("test_round7_luna_hardening_traps_and_boundaries", test_round7_luna_hardening_traps_and_boundaries),
        ("test_round8_luna_hardening_traps_and_boundaries", test_round8_luna_hardening_traps_and_boundaries),
        ("test_round9_luna_hardening_traps_and_boundaries", test_round9_luna_hardening_traps_and_boundaries),
        ("test_round10_luna_hardening_traps_and_boundaries", test_round10_luna_hardening_traps_and_boundaries),
        ("test_non_ordinal_spellcasting_prereq_seal", test_non_ordinal_spellcasting_prereq_seal),
        ("test_wave1_core_sim_maneuvers_shadow_raw_fixes", test_wave1_core_sim_maneuvers_shadow_raw_fixes),
        ("test_wave4a_z3_lean_eitr_and_rule_shapes", test_wave4a_z3_lean_eitr_and_rule_shapes),
        ("test_wave6_alg_engine_deep_hardening", test_wave6_alg_engine_deep_hardening),
        ("test_wave10a_occult_kineticist_shadow_magic", test_wave10a_occult_kineticist_shadow_magic),
        ("test_wave18_cegar_size_prereqs_and_combat_cracks", test_wave18_cegar_size_prereqs_and_combat_cracks),
        ("test_wave_a_oracle_z3_lean_ir_hardening", test_wave_a_oracle_z3_lean_ir_hardening),
        ("test_wave_d_auto_granted_feat_prereq_lean_chronology", test_wave_d_auto_granted_feat_prereq_lean_chronology),
        ("test_abp_formal_axioms_traps_and_boundaries", test_abp_formal_axioms_traps_and_boundaries),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL {len(tests)} TIER-1 DISCOVERY TEST GROUPS: PASS")
