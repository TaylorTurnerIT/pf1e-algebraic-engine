#!/usr/bin/env python3
"""Comprehensive regression and unit tests for Tier 3 PF1e Systems:
- Group 1: Extracted Tier 3 Shards (`eidolon_evolutions_dag.json`,
  `alternate_racial_traits.json`, `drawbacks_and_fcb.json`).
- Group 2: Z3 SMT Tier 3 Evolution DAG, Modifier, Sacred Summons, and
  Exploit-Loop Guard Verification (`verify_build_z3`).
- Group 3: Pathfinder Unchained Fractional BAB & Base Saves Math.
- Group 4: Probabilistic Shadow Magic Disbelief & Toolbox Option-Value Engine.
- Group 5: 12 Adventure Path Campaign Priors & Shadow Magic Evaluation Report.
"""
from __future__ import annotations

import json
import pathlib
from collections import deque
from typing import Any, Dict, List, Set

from engine.shadow_magic import (
    SHADOW_SPELLS,
    evaluate_shadow_cast,
    simulate_shadow_trials,
    toolbox_expected_value,
)
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    EidolonClaim,
    ExploitClaim,
    PF1Catalog,
    SacredSummonsClaim,
    _compute_bab,
    _compute_saves,
    verify_build_z3 as verify_build,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARDS = ROOT / "dataset" / "pf1_ir_v1" / "shards"
AP_REPORT_PATH = ROOT / "out" / "pf1_tier3_campaign_priors_and_shadow_report.json"


def _assert_acyclic_evolution_dag(evolutions: List[Dict[str, Any]]) -> None:
    """Verify via Kahn's topological sort that all evolution prerequisites form an acyclic DAG."""
    by_slug: Dict[str, Dict[str, Any]] = {e["slug"]: e for e in evolutions}
    assert len(by_slug) == len(evolutions), "Duplicate evolution slugs found"

    in_deg: Dict[str, int] = {slug: 0 for slug in by_slug}
    children: Dict[str, List[str]] = {slug: [] for slug in by_slug}

    for slug, evo in by_slug.items():
        prereqs: Set[str] = set(evo.get("prerequisite_evolutions") or [])
        ov = evo.get("unchained_override")
        if isinstance(ov, dict):
            prereqs.update(ov.get("prerequisite_evolutions") or [])
        for pre in prereqs:
            assert pre in by_slug, f"Missing prerequisite evolution '{pre}' for '{slug}'"
            children[pre].append(slug)
            in_deg[slug] += 1

    queue = deque(s for s, d in in_deg.items() if d == 0)
    visited = 0
    while queue:
        cur = queue.popleft()
        visited += 1
        for nxt in children[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                queue.append(nxt)

    assert visited == len(by_slug), f"Cycle detected in eidolon_evolutions_dag ({visited}/{len(by_slug)} sorted)"


def test_tier3_extracted_shards() -> None:
    # 1. Eidolon Evolutions DAG
    evo_data = json.loads((SHARDS / "eidolon_evolutions_dag.json").read_text(encoding="utf-8"))
    evolutions = evo_data["evolutions"]
    assert len(evolutions) == 80, f"Expected 80 evolutions, got {len(evolutions)}"
    assert evo_data["summary"]["dag_acyclic_verified"] is True
    _assert_acyclic_evolution_dag(evolutions)

    pools = evo_data["evolution_pools"]
    for lvl in range(1, 21):
        apg_ep = int(pools["apg"][str(lvl)])
        unc_ep = int(pools["unchained"][str(lvl)])
        assert apg_ep >= unc_ep, f"Level {lvl}: APG pool {apg_ep} < Unchained pool {unc_ep}"

    by_slug = {e["slug"]: e for e in evolutions}
    huge = by_slug["huge"]
    assert "large" in huge["prerequisite_evolutions"]
    assert huge["min_summoner_level"] == 13

    pounce = by_slug["pounce"]
    unc_pounce = pounce["unchained_override"]
    assert unc_pounce["min_summoner_level"] == 7
    assert unc_pounce["point_cost"] == 2

    # 2. Alternate Racial Traits
    art_data = json.loads((SHARDS / "alternate_racial_traits.json").read_text(encoding="utf-8"))
    traits = art_data["traits"]
    assert len(traits) == 1642, f"Expected 1642 racial traits, got {len(traits)}"
    alt_traits = [t for t in traits if t.get("is_alternate")]
    assert len(alt_traits) == 641, f"Expected 641 alternate racial traits, got {len(alt_traits)}"

    dwarf_traits = {t["slug"]: t for t in traits if t.get("race_slug") == "dwarf"}
    assert dwarf_traits["ancient_enmity"]["replaces_traits"] == ["hatred"]
    assert dwarf_traits["barrow_scholar"]["replaces_traits"] == ["stonecunning"]

    # 3. Drawbacks, Racial FCBs, and Fractional Base Bonuses Rule Spec
    df_data = json.loads((SHARDS / "drawbacks_and_fcb.json").read_text(encoding="utf-8"))
    drawbacks = df_data["drawbacks"]
    assert len(drawbacks) == 67, f"Expected 67 drawbacks, got {len(drawbacks)}"
    core_uc = [d for d in drawbacks if d.get("core_ultimate_campaign") is True]
    assert len(core_uc) == 17, f"Expected 17 core Ultimate Campaign drawbacks, got {len(core_uc)}"

    fcbs = df_data["racial_favored_class_bonuses"]
    assert len(fcbs) == 341, f"Expected 341 racial FCBs, got {len(fcbs)}"

    frac_rule = df_data["fractional_base_bonuses_rule"]
    assert frac_rule["bab_quarters_per_level"] == {"full": 4, "med": 3, "low": 2}
    assert frac_rule["save_sixths_per_level"] == {"good": 3, "poor": 2}
    assert frac_rule["good_save_initial_bonus_once"] == 2
    assert frac_rule["rounding"] == "floor_after_summing_across_all_classes"


def test_z3_tier3_evolution_and_modifiers() -> None:
    cat = PF1Catalog()

    # Legal_14: Drawback 3 traits + Dwarf non-overlapping alternate racial traits + Unchained fractional BAB/saves
    legal_14 = BuildSpec(
        name="Legal_14_Dwarf_Fractional_Drawback_ART",
        level=6,
        class_levels={"class:fighter": 2, "class:rogue": 2, "class:wizard": 2},
        race="Dwarf",
        use_fractional_bonuses=True,
        drawbacks=["meticulous"],
        traits=["Reactionary", "Magical Lineage", "Fate's Favored"],
        alternate_racial_traits=["ancient_enmity", "barrow_scholar"],
        feats=["Power Attack", "Weapon Finesse", "Combat Reflexes", "Improved Initiative", "Toughness"],
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 14, "wis": 12, "cha": 8},
    )
    res_14 = verify_build(legal_14, cat, check_lean=False)
    assert res_14["status"] == "PROVEN_LEGAL", f"Legal_14 failed: {res_14.get('unsat_core')}"

    # Legal_15: Summoner 10 APG Large Quadruped Pounce + Rend + Claws + Sacred Summons match
    legal_15 = BuildSpec(
        name="Legal_15_APG_Summoner10_EidolonDAG_SacredSummons",
        level=10,
        class_levels={"class:summoner": 10},
        alignment="LG",
        base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
        eidolon=EidolonClaim(
            base_form="quadruped",
            ruleset="apg",
            natural_attacks=5,
            evolution_points_spent=10,
            has_pounce=True,
            evolutions=["large", "pounce", "claws", "rend", "flight"],
        ),
        sacred_summons_claim=SacredSummonsClaim(
            caster_aura_subtypes=["lawful", "good"],
            creature_alignment_subtypes=["lawful", "good"],
            claims_standard_action=True,
        ),
    )
    res_15 = verify_build(legal_15, cat, check_lean=False)
    assert res_15["status"] == "PROVEN_LEGAL", f"Legal_15 failed: {res_15.get('unsat_core')}"

    # Illegal edge cases & exact expected axiom tags
    illegal_cases = [
        (
            "Large_At_L5",
            "A_EVOLUTION_01",
            BuildSpec(
                "Trap_Large_L5", 5, {"class:summoner": 5},
                eidolon=EidolonClaim(base_form="quadruped", ruleset="apg", evolution_points_spent=4, evolutions=["large"]),
            ),
        ),
        (
            "Huge_Without_Large",
            "A_EVOLUTION_01",
            BuildSpec(
                "Trap_Huge_NoLarge", 14, {"class:summoner": 14},
                eidolon=EidolonClaim(base_form="quadruped", ruleset="apg", evolution_points_spent=6, evolutions=["huge"]),
            ),
        ),
        (
            "Unchained_Pounce_At_L4",
            "A_EVOLUTION_01",
            BuildSpec(
                "Trap_Unchained_Pounce_L4", 4, {"class:unchained_summoner": 4},
                eidolon=EidolonClaim(base_form="quadruped", ruleset="unchained", evolution_points_spent=2, evolutions=["pounce"]),
            ),
        ),
        (
            "Synthesist_Claiming_PC_Str",
            "A_EVOLUTION_01",
            BuildSpec(
                "Trap_Synthesist_PCStr", 8, {"class:summoner": 8},
                base_abilities={"str": 18, "dex": 10, "con": 10, "int": 14, "wis": 12, "cha": 18},
                eidolon=EidolonClaim(
                    base_form="quadruped", ruleset="apg", is_synthesist_fused=True,
                    eidolon_physical_stats=(14, 14, 13),
                    claimed_fused_physical_stats=(18, 14, 13),
                    claimed_fused_mental_stats=(14, 12, 18),
                ),
            ),
        ),
        (
            "Three_Traits_Without_Drawback",
            "A_MODIFIER_01",
            BuildSpec(
                "Trap_3Traits_NoDrawback", 5, {"class:fighter": 5},
                traits=["Reactionary", "Magical Lineage", "Fate's Favored"],
                drawbacks=[],
            ),
        ),
        (
            "Overlapping_Dwarf_ART_Stonecunning",
            "A_MODIFIER_01",
            BuildSpec(
                "Trap_Overlap_Dwarf_ART", 5, {"class:fighter": 5},
                race="Dwarf",
                alternate_racial_traits=["barrow_scholar", "conservative_diplomacy"],
            ),
        ),
        (
            "Sacred_Summons_Celestial_Dog_Mismatch",
            "A_EVOLUTION_01",
            BuildSpec(
                "Trap_SacredSummons_Dog", 5, {"class:cleric": 5},
                alignment="LG",
                sacred_summons_claim=SacredSummonsClaim(
                    caster_aura_subtypes=["lawful", "good"],
                    creature_alignment_subtypes=[],
                    claims_standard_action=True,
                ),
            ),
        ),
        (
            "Paragon_Surge_3_Feats_Per_Day",
            "A_EXPLOIT_01",
            BuildSpec(
                "Trap_ParagonSurge_3Feats", 7, {"class:sorcerer": 7},
                race="Half-Elf",
                exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=3),
            ),
        ),
        (
            "Blood_Money_Permanent_Crafting",
            "A_EXPLOIT_01",
            BuildSpec(
                "Trap_BloodMoney_PermCraft", 11, {"class:wizard": 11},
                exploit_claim=ExploitClaim(blood_money_permanent_crafting=True),
            ),
        ),
        (
            "Simulacrum_Recursion_Depth_GT_0",
            "A_EXPLOIT_01",
            BuildSpec(
                "Trap_Simulacrum_Depth", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(simulacrum_recursion_depth=1, simulacrum_claimed_hd=15, simulacrum_caster_level=15),
            ),
        ),
        (
            "Army_Across_Time_Coven_CL_12",
            "A_EXPLOIT_01",
            BuildSpec(
                "Trap_ArmyAcrossTime_Coven12", 15, {"class:wizard": 15},
                exploit_claim=ExploitClaim(army_across_time_coven_cl_bonus=12),
            ),
        ),
    ]

    for label, expected_axiom, spec in illegal_cases:
        res = verify_build(spec, cat, check_lean=False)
        assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected PROVEN_ILLEGAL_UNSAT, got {res['status']}"
        core_axioms = {c["axiom_id"] for c in res.get("unsat_core", [])}
        assert expected_axiom in core_axioms, f"{label}: expected {expected_axiom} in {sorted(core_axioms)}"


def test_fractional_bonuses_math() -> None:
    cat = PF1Catalog()

    # 1. Fighter 2 / Rogue 2 / Wizard 2: fractional BAB >= standard BAB, and fractional saves improve mixed saves
    frw_lvls = {"class:fighter": 2, "class:rogue": 2, "class:wizard": 2}
    frw_classes = {cid: cat.resolve_class(cid) for cid in frw_lvls}
    assert all(frw_classes.values())

    bab_std = _compute_bab(frw_lvls, frw_classes, use_fractional=False, frac_rule=cat.fractional_rule)
    bab_frac = _compute_bab(frw_lvls, frw_classes, use_fractional=True, frac_rule=cat.fractional_rule)
    assert bab_std == 4 and bab_frac == 4 and bab_frac >= bab_std

    # Also verify fractional BAB gains +1 on 3/4 + 3/4 + 3/4 (Rogue 2 / Cleric 2 / Bard 2)
    med_lvls = {"class:rogue": 2, "class:cleric": 2, "class:bard": 2}
    med_classes = {cid: cat.resolve_class(cid) for cid in med_lvls}
    assert _compute_bab(med_lvls, med_classes, use_fractional=False, frac_rule=cat.fractional_rule) == 3
    assert _compute_bab(med_lvls, med_classes, use_fractional=True, frac_rule=cat.fractional_rule) == 4

    saves_std = _compute_saves(frw_lvls, frw_classes, use_fractional=False, frac_rule=cat.fractional_rule)
    saves_frac = _compute_saves(frw_lvls, frw_classes, use_fractional=True, frac_rule=cat.fractional_rule)
    assert saves_std == {"fort": 3, "ref": 3, "will": 3}
    assert saves_frac == {"fort": 4, "ref": 4, "will": 4}

    # 2. Multi-dip good saves: Fighter 1 / Paladin 1 / Barbarian 1
    # Standard Fort dip-stacking gives 2 + 2 + 2 = +6; fractional applies one-time +2 -> 2 + floor(9/6) = +3
    dip_lvls = {"class:fighter": 1, "class:paladin": 1, "class:barbarian": 1}
    dip_classes = {cid: cat.resolve_class(cid) for cid in dip_lvls}
    dip_std = _compute_saves(dip_lvls, dip_classes, use_fractional=False, frac_rule=cat.fractional_rule)
    dip_frac = _compute_saves(dip_lvls, dip_classes, use_fractional=True, frac_rule=cat.fractional_rule)
    assert dip_std["fort"] == 6
    assert dip_frac["fort"] == 3
    assert dip_frac["fort"] < dip_std["fort"]


def test_shadow_magic_disbelief_engine() -> None:
    expected_keys = {
        "shadow_conjuration",
        "shadow_evocation",
        "greater_shadow_conjuration",
        "greater_shadow_evocation",
        "shades",
    }
    assert set(SHADOW_SPELLS.keys()) == expected_keys

    base_v = 50.0
    will_mod = 9

    for spell_key in sorted(expected_keys):
        res_base = evaluate_shadow_cast(
            spell_key=spell_key,
            target_will_mod=will_mod,
            base_value=base_v,
            caster_stat_mod=6,
            spell_focus_bonus=2,
            solid_shadows=False,
        )
        req_red = 1 if spell_key == "shades" else 0
        res_solid = evaluate_shadow_cast(
            spell_key=spell_key,
            target_will_mod=will_mod,
            base_value=base_v,
            caster_stat_mod=6,
            spell_focus_bonus=2,
            solid_shadows=True,
            metamagic_reducer=req_red,
        )
        if spell_key == "shades":
            # Shades (L9) + Solid Shadows (+1) without reducer/rod overflows 9th-level slot -> illegal, 0 EV
            res_illegal = evaluate_shadow_cast(
                spell_key="shades",
                target_will_mod=will_mod,
                base_value=base_v,
                caster_stat_mod=6,
                spell_focus_bonus=2,
                solid_shadows=True,
            )
            assert res_illegal["legal"] is False and res_illegal["expected_value"] == 0.0

        # Monotonicity in reality r
        assert res_solid["effective_reality"] >= res_base["effective_reality"]
        assert res_solid["expected_value"] >= res_base["expected_value"] - 1e-12

        for solid, res in [(False, res_base), (True, res_solid)]:
            r = res["effective_reality"]
            ev = res["expected_value"]
            assert r * base_v - 1e-9 <= ev <= base_v + 1e-9
            assert res["variance"] >= 0.0
            assert res["cvar_tail_10pct"] <= ev + 1e-9

            # Toolbox option value
            tb = toolbox_expected_value(
                spell_key=spell_key,
                target_will_mod=will_mod,
                base_value=base_v,
                k_tools=6,
                p_single=0.12,
                caster_stat_mod=6,
                spell_focus_bonus=2,
                solid_shadows=solid,
                metamagic_reducer=(req_red if solid else 0),
            )
            assert tb["p_applicable_toolbox"] > tb["p_single_reference"]
            assert abs(tb["toolbox_expected_value"] - tb["p_applicable_toolbox"] * ev) < 1e-9
            assert abs(tb["versatility_net_lift"] - (tb["toolbox_expected_value"] - tb["single_real_spell_ev"])) < 1e-9

            # Seeded Monte Carlo convergence
            mc = simulate_shadow_trials(
                spell_key=spell_key,
                target_will_mod=will_mod,
                base_value=base_v,
                caster_stat_mod=6,
                spell_focus_bonus=2,
                solid_shadows=solid,
                metamagic_reducer=(req_red if solid else 0),
                n_trials=50_000,
                seed=2026,
            )
            assert abs(mc["empirical_mean"] - mc["analytical_mean"]) < 0.02 * base_v


def test_adventure_path_campaign_priors() -> None:
    report = json.loads(AP_REPORT_PATH.read_text(encoding="utf-8"))

    assert report["original_book_verified"] is False
    assert report["baseline_bestiaries_1_6"]["statblock_count"] == 1750

    aps = report["adventure_paths"]
    expected_aps = {
        "tyrants_grasp",
        "carrion_crown",
        "mummys_mask",
        "hells_rebels",
        "hells_vengeance",
        "strange_aeons",
        "skull_shackles",
        "giantslayer",
        "iron_gods",
        "reign_of_winter",
        "kingmaker",
        "ironfang_invasion",
    }
    assert set(aps.keys()) == expected_aps

    flips = report["campaign_acquisition_mode_flips"]
    assert flips["total_flip_events"] > 0

    # Tyrant's Grasp has higher energy_drain_death prevalence than Giantslayer
    tg = aps["tyrants_grasp"]
    gs = aps["giantslayer"]
    assert tg["trigger_prevalences"]["energy_drain_death"] > gs["trigger_prevalences"]["energy_drain_death"]

    # Skull & Shackles has lower mean enemy Will save & higher Shadow Conjuration E[M] than Tyrant's Grasp / Strange Aeons
    ss = aps["skull_shackles"]
    sa = aps["strange_aeons"]
    assert ss["will_stats"]["mean"] < tg["will_stats"]["mean"]
    assert ss["will_stats"]["mean"] < sa["will_stats"]["mean"]

    for profile in ("shadow_specialist_focus2", "standard_caster_no_focus"):
        ss_em = ss["shadow_magic_evaluation"][profile]["shadow_conjuration"]["mean_effective_reality_multiplier"]
        tg_em = tg["shadow_magic_evaluation"][profile]["shadow_conjuration"]["mean_effective_reality_multiplier"]
        sa_em = sa["shadow_magic_evaluation"][profile]["shadow_conjuration"]["mean_effective_reality_multiplier"]
        assert ss_em > tg_em and ss_em > sa_em

    # Giantslayer swarm prevalence is lower than Carrion Crown and Mummy's Mask
    cc = aps["carrion_crown"]
    mm = aps["mummys_mask"]
    assert gs["trigger_prevalences"]["swarm"] < cc["trigger_prevalences"]["swarm"]
    assert gs["trigger_prevalences"]["swarm"] < mm["trigger_prevalences"]["swarm"]


if __name__ == "__main__":
    test_tier3_extracted_shards()
    print("PASS: test_tier3_extracted_shards")
    test_z3_tier3_evolution_and_modifiers()
    print("PASS: test_z3_tier3_evolution_and_modifiers")
    test_fractional_bonuses_math()
    print("PASS: test_fractional_bonuses_math")
    test_shadow_magic_disbelief_engine()
    print("PASS: test_shadow_magic_disbelief_engine")
    test_adventure_path_campaign_priors()
    print("PASS: test_adventure_path_campaign_priors")
    print("\nALL TIER 3 SYSTEM TESTS: 5/5 PASS")
