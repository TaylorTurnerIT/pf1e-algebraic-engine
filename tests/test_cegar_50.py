#!/usr/bin/env python3
"""CEGAR Round-2 & Rules-IR v3.4.0 Regression Suite (`tests/test_cegar_50.py`):
- Group 1: `test_manifest_and_50_target_harness_contract`
  Validates `dataset/pf1_ir_v1/cegar_targets_50.json` (10 domains, 50 targets,
  `original_book_verified is False`) and verifies all 10 `pf1_sys.cegar_domains`
  modules expose `run_target`.
- Group 2: `test_round2_convergence_snapshots`
  Verifies `master_summary_round2_prepatch.json` vs `master_summary_round2_postpatch.json`
  (189 -> 19 flaws, 30 -> 0 CRITICAL, 8 -> 0 Lean cracks, 50/50 LEGAL_RAW_EXTREME,
  275 BLOCKED_CLEANLY, 0 timeouts/errors, 89.95% closure).
- Group 3: `test_z3_round2_66_axioms_and_new_schema_gates`
  Verifies `AXIOM_REGISTRY` (>= 66), `out/pf1_z3_lean_proof_report.json` (20/20 legal,
  135/135 traps), and all new Round-2 Z3 claim fields & schema gates.
- Group 4: `test_lean_v120_and_cross_layer_parity`
  Verifies `formal/.lake/build/bin/pf1e-cert` (`v1.2.0`, 191 theorems, 0 sorryAx)
  and `BonusLedger` (T47) inherent cap, `naturalArmor` alias, same-source dominance,
  and Chain-6 `Deflection(CHA)+Untyped(CHA)+Dodge(CHA) == 8`.
- Group 5: `test_engine_round2_subsystems`
  Tests multi-DR `dr_entries`, `dijkstra_move_map` single-AoO & condition scaling,
  Medium reach weapon blindspot, cohort & companion stacking, shared WBL/slots,
  Alchemist bomb pool, Kineticist burn KO, Shadow cast gates, and Mythic SLA/clamp.
- Group 6: `test_live_sim_round2_hardening`
  Tests typed `ActiveBuff` non-stacking, Undead negative/positive energy polarity,
  compound DR (`cold iron and good`), `blinded` concealment misses, `Pounce` full
  attack on charge, and `AMF` suppression + summon wink-out.
- Group 7: `test_rules_ir_v340_manifest`
  Verifies `dataset/pf1_ir_v1/manifest.json` (`3.4.0`, 20484 active records,
  0 rejected, 0 deferred, `original_book_verified is False`).
"""
from __future__ import annotations

import importlib
import json
import pathlib
import subprocess
from typing import Any, Dict, List, Set

import numpy as np

from engine.belief import BeliefBoardV2
from engine.dependents import (
    DependentLink,
    apply_summon_template_strict,
    validate_cohort_level_cap,
    validate_shared_wbl_and_slots,
    validate_single_companion_stacking,
)
from engine.mythic_and_pools import (
    MythicProfile,
    compute_resource_pool,
    resolve_mythic_turn,
)
from engine.occult_kineticist import KineticistState, resolve_kinetic_blast
from engine.shadow_magic import evaluate_shadow_cast
from engine.sim import (
    Tier4CombatConfig,
    _apply_damage_and_emit,
    _resolve_single_attack,
    attach_tier4_config,
    resolve_ability_amf_check,
    run_battle_v2,
)
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    _effective_min_reach_sq,
    can_melee_reach,
    dijkstra_move_map,
)
from engine.types import (
    ActionV2,
    ActiveBuff,
    AttackSpec,
    BuffSpec,
    CreatureV2,
    DecisionReceipt,
    HealSpec,
    SummonSpec,
    UnitV2,
)
from pf1_sys.rules_compiler import BonusLedger
from pf1_sys.z3_legality_prover import (
    AXIOM_REGISTRY,
    AlchemistBombClaim,
    AnimateDeadClaim,
    BuildSpec,
    CohortClaim,
    CombatRoutineClaim,
    EquipmentClaim,
    MetamagicClaim,
    MythicClaim,
    PF1Catalog,
    _compute_saves,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
IR_DIR = ROOT / "dataset" / "pf1_ir_v1"
OUT_DIR = ROOT / "out"
CEGAR_OUT_DIR = OUT_DIR / "cegar_50"


def _assert_unsat_with_axiom(res: Dict[str, Any], expected_axiom: str, label: str) -> None:
    core: Set[str] = {c["axiom_id"] for c in res.get("unsat_core", [])}
    assert res["status"] == "PROVEN_ILLEGAL_UNSAT", f"{label}: expected UNSAT, got {res['status']}"
    assert expected_axiom in core, f"{label}: expected {expected_axiom} in {sorted(core)}"


def _make_creature(
    name: str,
    *,
    ctype: str = "humanoid",
    hp: int = 100,
    ac: int = 18,
    touch_ac: int = 12,
    fort: int = 6,
    ref: int = 5,
    will: int = 6,
    land_sq: int = 6,
    reach_sq: int = 1,
    min_reach_sq: int | None = None,
    init_mod: int = 2,
    melee_single: AttackSpec | None = None,
    melee_full: tuple[AttackSpec, ...] = (),
    heals: tuple[HealSpec, ...] = (),
    buffs: tuple[BuffSpec, ...] = (),
    summons: tuple[SummonSpec, ...] = (),
    dr_amount: int = 0,
    dr_bypass: frozenset[str] = frozenset(),
    dr_bypass_all: bool = False,
    dr_entries: tuple[tuple[int, frozenset[str], bool], ...] = (),
    has_pounce: bool = False,
) -> CreatureV2:
    if melee_single is None and melee_full:
        melee_single = melee_full[0]
    elif melee_single is None:
        melee_single = AttackSpec(name="Longsword", atk=10, dmg=10.0, dmg_type="slashing")
    return CreatureV2(
        name=name,
        cr=8.0,
        ctype=ctype,
        size="Medium",
        footprint=1,
        hp=hp,
        ac=ac,
        touch_ac=touch_ac,
        fort=fort,
        ref=ref,
        will=will,
        cmd=20,
        init_mod=init_mod,
        land_sq=land_sq,
        fly_sq=0,
        reach_sq=reach_sq,
        min_reach_sq=min_reach_sq,
        melee_single=melee_single,
        melee_full=melee_full,
        heals=heals,
        buffs=buffs,
        summons=summons,
        dr_amount=dr_amount,
        dr_bypass=dr_bypass,
        dr_bypass_all=dr_bypass_all,
        dr_entries=dr_entries,
        has_pounce=has_pounce,
    )


def test_manifest_and_50_target_harness_contract() -> None:
    manifest_path = IR_DIR / "cegar_targets_50.json"
    assert manifest_path.exists(), f"Missing manifest: {manifest_path}"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert data["original_book_verified"] is False
    assert data["domain_count"] == 10
    assert data["target_count"] == 50
    assert len(data["domains"]) == 10
    assert len(data["targets"]) == 50

    domain_ids = [d["domain_id"] for d in data["domains"]]
    assert domain_ids == list(range(1, 11))
    target_ids = [t["target_id"] for t in data["targets"]]
    assert target_ids == [f"T{i:02d}" for i in range(1, 51)]

    for i in range(1, 11):
        mod_name = f"pf1_sys.cegar_domains.domain_{i:02d}"
        mod = importlib.import_module(mod_name)
        assert callable(getattr(mod, "run_target", None)), f"{mod_name} missing callable run_target"


def test_round2_convergence_snapshots() -> None:
    pre = json.loads((CEGAR_OUT_DIR / "master_summary_round2_prepatch.json").read_text(encoding="utf-8"))
    post = json.loads((CEGAR_OUT_DIR / "master_summary_round2_postpatch.json").read_text(encoding="utf-8"))

    assert pre["original_book_verified"] is False
    assert pre["manifest_targets_total"] == 50
    assert pre["targets_covered"] == 50
    assert pre["domains_missing"] == []
    assert pre["confirmed_flaw_count"] == 189
    assert pre["severity_counts"]["CRITICAL"] == 30
    assert pre["classification_counts"]["CONFIRMED_LEAN_CRACK"] == 8
    assert pre["convergence_metrics"]["timeout_count"] == 0
    assert pre["convergence_metrics"]["error_count"] == 0

    assert post["original_book_verified"] is False
    assert post["manifest_targets_total"] == 50
    assert post["targets_covered"] == 50
    assert post["domains_missing"] == []
    assert post["confirmed_flaw_count"] == 19
    assert post["severity_counts"]["CRITICAL"] == 0
    assert post["classification_counts"]["CONFIRMED_LEAN_CRACK"] == 0
    assert post["classification_counts"]["LEGAL_RAW_EXTREME"] == 50
    assert post["classification_counts"]["BLOCKED_CLEANLY"] == 275
    assert post["convergence_metrics"]["timeout_count"] == 0
    assert post["convergence_metrics"]["error_count"] == 0

    closure_pct = round(((pre["confirmed_flaw_count"] - post["confirmed_flaw_count"]) / pre["confirmed_flaw_count"]) * 100.0, 2)
    assert closure_pct == 89.95


def test_z3_round2_66_axioms_and_new_schema_gates() -> None:
    assert len(AXIOM_REGISTRY) >= 66

    proof_report = json.loads((OUT_DIR / "pf1_z3_lean_proof_report.json").read_text(encoding="utf-8"))
    assert proof_report["tracked_axioms_count"] >= 66
    assert proof_report["legal_total"] == 20
    assert proof_report["legal_passed_z3_and_lean"] == 20
    assert proof_report["traps_total"] == 135
    assert proof_report["traps_caught_with_exact_axiom"] == 135

    catalog = PF1Catalog()

    # 1. AlchemistBombClaim: Fast Bombs < L8 & Targeted Bomb Admixture splash
    res_fast_early = verify_build_z3(
        BuildSpec(
            "R2_Alchemist_FastBombs_L6",
            6,
            {"class:alchemist": 6},
            alchemist_bomb_claim=AlchemistBombClaim(bombs_per_round=2, uses_fast_bombs=True),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_fast_early, "A_ATTACK_ECONOMY_01", "Fast Bombs < L8")

    res_fast_l8 = verify_build_z3(
        BuildSpec(
            "R2_Alchemist_FastBombs_L8",
            8,
            {"class:alchemist": 8},
            alchemist_bomb_claim=AlchemistBombClaim(bombs_per_round=2, uses_fast_bombs=True),
        ),
        catalog,
        check_lean=False,
    )
    assert res_fast_l8["status"] == "PROVEN_LEGAL"

    res_tba_splash = verify_build_z3(
        BuildSpec(
            "R2_Alchemist_TargetedAdmixture_Splash",
            8,
            {"class:alchemist": 8},
            alchemist_bomb_claim=AlchemistBombClaim(
                targeted_admixture_active=True, splash_dmg=5, int_dmg_mult=2
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_tba_splash, "A_MODIFIER_01", "Targeted Bomb Admixture splash")

    res_tba_ok = verify_build_z3(
        BuildSpec(
            "R2_Alchemist_TargetedAdmixture_Legal",
            8,
            {"class:alchemist": 8},
            alchemist_bomb_claim=AlchemistBombClaim(
                targeted_admixture_active=True, splash_dmg=0, int_dmg_mult=2
            ),
        ),
        catalog,
        check_lean=False,
    )
    assert res_tba_ok["status"] == "PROVEN_LEGAL"

    # 2. AnimateDeadClaim: Bloody Skeleton 2x HD (both bool flag and variant_bloody_or_burning_hd)
    res_bloody_single = verify_build_z3(
        BuildSpec(
            "R2_AnimateDead_Bloody2x_SingleCap",
            5,
            {"class:cleric": 5},
            animate_dead_claim=AnimateDeadClaim(
                caster_level=5, single_cast_hd=6, total_controlled_hd=6, is_bloody_or_burning=True
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_bloody_single, "A_MULTIBODY_04", "Bloody skeleton 2x single cast HD")

    res_bloody_var = verify_build_z3(
        BuildSpec(
            "R2_AnimateDead_Bloody2x_TotalCap",
            5,
            {"class:cleric": 5},
            animate_dead_claim=AnimateDeadClaim(
                caster_level=5, single_cast_hd=5, total_controlled_hd=16, variant_bloody_or_burning_hd=6
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_bloody_var, "A_MULTIBODY_04", "Bloody skeleton variant HD overflow")

    res_bloody_ok = verify_build_z3(
        BuildSpec(
            "R2_AnimateDead_Bloody2x_Legal",
            5,
            {"class:cleric": 5},
            animate_dead_claim=AnimateDeadClaim(
                caster_level=5, single_cast_hd=5, total_controlled_hd=10, is_bloody_or_burning=True
            ),
        ),
        catalog,
        check_lean=False,
    )
    assert res_bloody_ok["status"] == "PROVEN_LEGAL"

    # 3. CohortClaim: cohort gear WBL overflow (L10 Heroic NPC WBL cap = 12,750 gp)
    res_coh_over = verify_build_z3(
        BuildSpec(
            "R2_Cohort_WBL_Overflow",
            12,
            {"class:fighter": 12},
            feats=["Leadership"],
            cohort_claim=CohortClaim(
                cohort_level=10,
                items=[EquipmentClaim("Cohort +3 Greatsword", slot="weapon", cost_gp=18350, base_enhancement=3)],
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_coh_over, "A_MULTIBODY_04", "Cohort gear WBL overflow")

    res_coh_ok = verify_build_z3(
        BuildSpec(
            "R2_Cohort_WBL_Legal",
            12,
            {"class:fighter": 12},
            feats=["Leadership"],
            cohort_claim=CohortClaim(
                cohort_level=10,
                items=[EquipmentClaim("Cohort +2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2)],
            ),
        ),
        catalog,
        check_lean=False,
    )
    assert res_coh_ok["status"] == "PROVEN_LEGAL"

    # 4. CombatRoutineClaim: Manyshot iteratives & TWF offhand non-light/100% gates
    res_manyshot_bad = verify_build_z3(
        BuildSpec(
            "R2_Manyshot_Iteratives",
            8,
            {"class:fighter": 8},
            feats=["Point-Blank Shot", "Rapid Shot", "Manyshot"],
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                attack_count=3,
                manyshot_extra_arrows=2,
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_manyshot_bad, "A_ATTACK_ECONOMY_01", "Manyshot >1 extra arrow")

    res_offhand_bad = verify_build_z3(
        BuildSpec(
            "R2_TWF_NonLight_Offhand100",
            8,
            {"class:fighter": 8},
            feats=["Two-Weapon Fighting"],
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                uses_twf=True,
                offhand_is_light=False,
                twf_penalty=-2,
                claimed_offhand_dmg_pct=100,
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_offhand_bad, "A_ATTACK_ECONOMY_01", "TWF non-light offhand penalty/100% Str")

    # 5. single_item_half_wbl_cap=True
    res_half_wbl = verify_build_z3(
        BuildSpec(
            "R2_SingleItem_HalfWBL_Cap",
            10,
            {"class:fighter": 10},
            single_item_half_wbl_cap=True,
            items=[EquipmentClaim("+5 Greatsword", slot="weapon", cost_gp=50350, base_enhancement=5)],
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_half_wbl, "A_WBL_01", "Single item > 50% WBL cap")

    # 6. Tier-0 Mythic bypass
    res_t0_mythic = verify_build_z3(
        BuildSpec(
            "R2_Tier0_Mythic_Bypass",
            10,
            {"class:fighter": 10},
            mythic_claim=MythicClaim(
                mythic_tier=0,
                mythic_power_spent=1,
                claimed_surge_die_sides=6,
                amazing_initiative_used=True,
                mythic_paths_count=1,
            ),
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_t0_mythic, "A_MYTHIC_02", "Tier-0 Mythic bypass")

    # 7. Prestige save progression (lvl + 1) // 2
    ek_rec = catalog.resolve_class("class:eldritch_knight")
    assert ek_rec is not None and ek_rec.get("is_prestige") is True
    for lvl in range(1, 6):
        saves = _compute_saves({"class:eldritch_knight": lvl}, {"class:eldritch_knight": ek_rec}, False)
        assert saves["fort"] == (lvl + 1) // 2
        assert saves["ref"] == (lvl + 1) // 3
        assert saves["will"] == (lvl + 1) // 3

    # 8. Total skill-rank budget conservation
    res_skill_over = verify_build_z3(
        BuildSpec(
            "R2_SkillBudget_Overflow",
            5,
            {"class:fighter": 5},
            race="Dwarf",
            base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
            skill_ranks={"Perception": 5, "Climb": 5, "Swim": 5},
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_skill_over, "A_SKILL_02", "Total skill-rank budget conservation")

    # 9. Paid inherent WBL backing
    res_inh_unbacked = verify_build_z3(
        BuildSpec("R2_Inherent_Unbacked", 12, {"class:wizard": 12}, inherent_bonuses={"int": 5}),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_inh_unbacked, "A_WBL_03", "Unbacked inherent bonus")

    res_inh_paid = verify_build_z3(
        BuildSpec(
            "R2_Inherent_Paid_Tome3",
            12,
            {"class:wizard": 12},
            inherent_bonuses={"int": 3},
            items=[EquipmentClaim("Tome of Clear Thought +3", slot="slotless", cost_gp=82500)],
        ),
        catalog,
        check_lean=False,
    )
    assert res_inh_paid["status"] == "PROVEN_LEGAL"

    # 10. Unowned metamagic feat rejection
    res_mm_unowned = verify_build_z3(
        BuildSpec(
            "R2_Metamagic_UnownedFeat",
            9,
            {"class:wizard": 9},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Empower Spell"],
                )
            ],
        ),
        catalog,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_mm_unowned, "A_METAMAGIC_02", "Unowned metamagic feat rejection")


def test_lean_v120_and_cross_layer_parity() -> None:
    cert_bin = ROOT / "formal" / ".lake" / "build" / "bin" / "pf1e-cert"
    assert cert_bin.exists(), f"Missing Lean binary: {cert_bin}"
    proc = subprocess.run([str(cert_bin)], capture_output=True, text=True, check=True)
    out = proc.stdout
    import re

    assert re.search(r"v1\.[23]\.0", out), f"Unexpected Lean kernel version banner: {out!r}"
    thm_match = re.search(r"(\d+)\s+Machine-Checked Theorems", out)
    assert thm_match is not None and int(thm_match.group(1)) >= 191, f"Unexpected theorem count in banner: {out!r}"
    assert "0 sorryAx" in out

    # Inherent cap <= 5
    bl_inh = BonusLedger()
    bl_inh.add("str", "inherent", 8, "wish_tome")
    assert bl_inh.total("str") == 5.0

    # naturalArmor alias normalization
    bl_nac = BonusLedger()
    bl_nac.add("ac", "nac", 3, "amulet")
    bl_nac.add("ac", "naturalArmor", 4, "barkskin")
    assert bl_nac.total("ac") == 4.0

    # Same-source cross-type positive & negative dominance
    bl_dom = BonusLedger()
    bl_dom.add("ac", "dodge", 3, "feat_x")
    bl_dom.add("ac", "untyped", 4, "feat_x")
    assert bl_dom.total("ac") == 4.0

    bl_neg = BonusLedger()
    bl_neg.add("ac", "dodge", -2, "curse_x")
    bl_neg.add("ac", "untyped", -3, "curse_x")
    assert bl_neg.total("ac") == -3.0

    # Chain-6: Deflection(CHA) + Untyped(CHA) + Dodge(CHA) == 8
    bl_c6 = BonusLedger()
    bl_c6.add("ac", "deflection", 4, "lore_oracle_sidestep", ability_source="cha")
    bl_c6.add("ac", "untyped", 4, "monk_scaled_fist", ability_source="cha")
    bl_c6.add("ac", "dodge", 4, "osirion_style", ability_source="cha")
    assert bl_c6.total("ac") == 8.0


def test_engine_round2_subsystems() -> None:
    # 1. Multi-DR dr_entries preservation in apply_summon_template_strict
    base_spec = _make_creature(
        "BaseGuardian",
        dr_amount=10,
        dr_bypass=frozenset({"cold_iron"}),
        dr_entries=((10, frozenset({"cold_iron"}), False),),
    )
    cel_spec = apply_summon_template_strict(base_spec, "celestial", actual_hd=6)
    assert (10, frozenset({"cold_iron"}), False) in cel_spec.dr_entries
    assert (5, frozenset({"evil"}), False) in cel_spec.dr_entries

    # 2. dijkstra_move_map single-AoO-per-movement & grappled / entangled scaling
    bmap = BattleMap(10, 10)
    mover_spec = _make_creature("Mover", land_sq=6)
    reach_enemy_spec = _make_creature("ReachEnemy", reach_sq=2, min_reach_sq=1)
    mover = UnitV2(uid=1, team=0, spec=mover_spec, x=0, y=5, hp=100)
    reach_enemy = UnitV2(uid=2, team=1, spec=reach_enemy_spec, x=3, y=5, hp=100)
    tg = IncrementalThreatGrid(bmap, [mover, reach_enemy])
    mmap = dijkstra_move_map(mover, [mover, reach_enemy], bmap, threat_grid=tg)
    # Moving through multiple threatened squares of ONE enemy provokes at most 1 AoO
    assert mmap[(4, 3)][1] <= 1
    assert any(aoos == 1 for _, aoos in mmap.values())
    assert all(aoos <= 1 for _, aoos in mmap.values())

    grappled_mover = UnitV2(uid=3, team=0, spec=mover_spec, x=0, y=2, hp=100)
    grappled_mover.conditions.apply("grappled", turns=3)
    mmap_grappled = dijkstra_move_map(grappled_mover, [grappled_mover], bmap)
    assert list(mmap_grappled.keys()) == [(0, 2)]

    entangled_mover = UnitV2(uid=4, team=0, spec=mover_spec, x=0, y=2, hp=100)
    entangled_mover.conditions.apply("entangled", turns=3)
    mmap_entangled = dijkstra_move_map(entangled_mover, [entangled_mover], bmap)
    assert max(cost for cost, _ in mmap_entangled.values()) == 3

    # 3. Medium reach weapon blindspot (min_reach_sq auto 2 vs explicit 1)
    glaive_auto = _make_creature(
        "GlaiveAuto",
        reach_sq=2,
        melee_single=AttackSpec(name="Glaive", atk=12, dmg=14.0, dmg_type="slashing"),
    )
    glaive_explicit = _make_creature(
        "GlaiveExplicit",
        reach_sq=2,
        min_reach_sq=1,
        melee_single=AttackSpec(name="Glaive", atk=12, dmg=14.0, dmg_type="slashing"),
    )
    assert _effective_min_reach_sq(glaive_auto) == 2
    assert _effective_min_reach_sq(glaive_explicit) == 1
    u_auto = UnitV2(uid=10, team=0, spec=glaive_auto, x=2, y=2, hp=100)
    u_exp = UnitV2(uid=11, team=0, spec=glaive_explicit, x=2, y=2, hp=100)
    u_adj = UnitV2(uid=12, team=1, spec=mover_spec, x=3, y=2, hp=100)
    u_far = UnitV2(uid=13, team=1, spec=mover_spec, x=4, y=2, hp=100)
    assert can_melee_reach(u_auto, u_adj, bmap) is False
    assert can_melee_reach(u_auto, u_far, bmap) is True
    assert can_melee_reach(u_exp, u_adj, bmap) is True

    # 4. validate_cohort_level_cap
    ok_coh_low, _ = validate_cohort_level_cap(5, 3)
    assert ok_coh_low is False
    ok_coh_over, _ = validate_cohort_level_cap(10, 9)
    assert ok_coh_over is False
    ok_coh_valid, _ = validate_cohort_level_cap(10, 8)
    assert ok_coh_valid is True

    # 5. validate_single_companion_stacking dual familiar rejection
    fam1 = UnitV2(
        uid=20,
        team=0,
        spec=mover_spec,
        x=0,
        y=0,
        hp=10,
        dependent_link=DependentLink(kind="familiar", owner_uid=1),
    )
    ok_fam2, fam_reason = validate_single_companion_stacking(1, [fam1], incoming_kind="familiar")
    assert ok_fam2 is False and "familiar" in fam_reason

    # 6. validate_shared_wbl_and_slots: ring 2 vs 3 & unlinked UID rejection
    u_pc = UnitV2(
        uid=1,
        team=0,
        spec=mover_spec,
        x=0,
        y=0,
        hp=100,
        dependent_link=DependentLink(kind="pc", owner_uid=1, shared_wbl_group="g1", shared_slot_group="g1"),
    )
    u_eid = UnitV2(
        uid=2,
        team=0,
        spec=mover_spec,
        x=0,
        y=1,
        hp=100,
        dependent_link=DependentLink(kind="eidolon", owner_uid=1, shared_wbl_group="g1", shared_slot_group="g1"),
    )
    ok_r2, _ = validate_shared_wbl_and_slots(1, [u_pc, u_eid], 108000.0, slot_usage_by_group={"g1": {"ring": 2}})
    assert ok_r2 is True
    ok_r3, r3_reason = validate_shared_wbl_and_slots(1, [u_pc, u_eid], 108000.0, slot_usage_by_group={"g1": {"ring": 3}})
    assert ok_r3 is False and "shared_slot_conflict" in r3_reason
    ok_unlinked, unlinked_reason = validate_shared_wbl_and_slots(
        1, [u_pc, u_eid], 108000.0, item_costs_by_uid={1: [80000.0], 99: [50000.0]}
    )
    assert ok_unlinked is False and "shared_wbl_exceeded" in unlinked_reason

    # 7. compute_resource_pool("alchemist", 12, 6) == 18
    bomb_pool = compute_resource_pool("alchemist", 12, 6)
    assert bomb_pool.max_points == 18
    assert bomb_pool.current_points == 18

    # 8. resolve_kinetic_blast burn KO (L10 max_hp=60 + EO +10 = 70 HP; burn=8 -> 80 NL > 70 HP = KO)
    ko_blast = resolve_kinetic_blast(
        KineticistState(level=10, con_mod=5, dex_mod=4, current_burn=8, max_hp=60.0)
    )
    assert ko_blast.can_use_blast is False
    assert ko_blast.blocked_reason is not None and "burn_nonlethal_ko" in ko_blast.blocked_reason

    # 9. evaluate_shadow_cast: slot-10 legal=False, mimicked_spell_level cap, secondary_partial_mult clamp
    sh_slot10 = evaluate_shadow_cast("shades", target_will_mod=10, solid_shadows=True)
    assert sh_slot10["effective_slot_level"] == 10
    assert sh_slot10["legal"] is False

    sh_mimic_over = evaluate_shadow_cast("shadow_conjuration", target_will_mod=10, mimicked_spell_level=4)
    assert sh_mimic_over["legal"] is False
    assert sh_mimic_over["expected_value"] == 0.0

    sh_clamp_hi = evaluate_shadow_cast("shadow_evocation", target_will_mod=10, secondary_partial_mult=1.5)
    assert sh_clamp_hi["secondary_partial_mult"] == 1.0
    sh_clamp_lo = evaluate_shadow_cast("shadow_evocation", target_will_mod=10, secondary_partial_mult=-0.5)
    assert sh_clamp_lo["secondary_partial_mult"] == 0.0

    # 10. resolve_mythic_turn SLA block (allow_sla=False) + MythicProfile power clamp
    clamped_t4 = MythicProfile(tier=4, mythic_power_remaining=99)
    assert clamped_t4.mythic_power_remaining == 11
    clamped_t0 = MythicProfile(tier=0, mythic_power_remaining=5)
    assert clamped_t0.mythic_power_remaining == 0

    m_sla = resolve_mythic_turn(
        clamped_t4,
        use_amazing_initiative=True,
        extra_action_type="sla",
        allow_sla=False,
    )
    assert m_sla.extra_action_legal is False
    assert m_sla.extra_action_blocked_reason == "amazing_initiative_forbids_sla"


def test_live_sim_round2_hardening() -> None:
    # 1. Typed ActiveBuff non-stacking (Mage Armor + Bracers / Heroism + Good Hope)
    buff_spec = _make_creature("BuffTester", hp=100, ac=15, touch_ac=12)
    buff_u = UnitV2(uid=1, team=0, spec=buff_spec, x=0, y=0, hp=100)
    buff_u.active_buffs.extend(
        [
            ActiveBuff("Mage Armor", ac_bonus=4, bonus_type="armor"),
            ActiveBuff("Bracers of Armor +2", ac_bonus=2, bonus_type="armor"),
            ActiveBuff("Heroism", atk_bonus=2, bonus_type="morale"),
            ActiveBuff("Good Hope", atk_bonus=2, bonus_type="morale"),
        ]
    )
    assert buff_u.buff_ac_bonus() == 4
    assert buff_u.buff_atk_bonus() == 2

    # 2. Undead negative-energy healing & positive-energy damage polarity
    rng = np.random.default_rng(123)
    boards = {0: BeliefBoardV2(team=0), 1: BeliefBoardV2(team=1)}
    stats: Dict[str, Any] = {
        "sneak_hits": 0,
        "concealment_misses": 0,
        "heals_cast": 0,
        "amf_ability_blocks": 0,
        "antimagic_blocks": 0,
        "dr_bypasses": 0,
    }
    undead_spec = _make_creature("UndeadBrute", ctype="undead", hp=100, will=0)
    undead_u = UnitV2(uid=2, team=0, spec=undead_spec, x=1, y=0, hp=60)
    caster_u = UnitV2(uid=3, team=1, spec=buff_spec, x=2, y=0, hp=100)
    neg_dealt = _apply_damage_and_emit(
        caster_u, undead_u, 20.0, "negative", frozenset(), 0.0, 1, boards, rng, stats, units=[undead_u, caster_u]
    )
    assert neg_dealt == 0
    assert undead_u.hp == 80

    # Positive-energy heal targeting undead ally damages instead of healing
    class _HealAllyCtrl:
        def choose_action(self, unit: UnitV2, units: List[UnitV2], bmap: BattleMap, board: Any, tg: Any, rnd: int, **kw: Any) -> Any:
            if unit.spec.heals and unit.heal_uses[0] > 0:
                undead_ally = next((u for u in units if u.alive and u.team == unit.team and u.spec.ctype == "undead"), None)
                if undead_ally is not None:
                    act = ActionV2(kind="heal", dest=(unit.x, unit.y), target_uid=undead_ally.uid, ability_idx=0)
                    rec = DecisionReceipt(rnd, unit.uid, unit.spec.name, unit.team, "normal", "script", "healer", "heal", 0.0)
                    return act, rec
            act = ActionV2(kind="defend", dest=(unit.x, unit.y))
            rec = DecisionReceipt(rnd, unit.uid, unit.spec.name, unit.team, "normal", "script", "idle", "defend", 0.0)
            return act, rec

    healer_spec = _make_creature(
        "ClericHealer",
        hp=100,
        init_mod=40,
        heals=(HealSpec(name="Cure Serious Wounds", range_sq=6, heal_avg=30.0, is_aoe_allies=False, uses=2),),
    )
    undead_ally_spec = _make_creature("UndeadAlly", ctype="undead", hp=100, will=-10, init_mod=0)
    enemy_dummy = _make_creature("DummyTarget", hp=100, init_mod=-20)
    heal_battle = run_battle_v2(
        [healer_spec, undead_ally_spec],
        [enemy_dummy],
        _HealAllyCtrl(),
        _HealAllyCtrl(),
        seed=42,
        bmap=BattleMap(8, 8),
        max_rounds=1,
        record_receipts=True,
    )
    assert heal_battle["team0_hp_pct"] < 1.0
    assert heal_battle["stats"]["heals_cast"] == 0

    # 3. Compound DR (DR 15/cold iron and good) requiring BOTH materials
    dr_spec = _make_creature(
        "DemonDR",
        hp=100,
        dr_amount=15,
        dr_bypass=frozenset({"cold_iron", "good"}),
        dr_bypass_all=True,
    )
    dr_u1 = UnitV2(uid=10, team=1, spec=dr_spec, x=4, y=0, hp=100)
    dr_u2 = UnitV2(uid=11, team=1, spec=dr_spec, x=4, y=1, hp=100)
    dr_u3 = UnitV2(uid=12, team=1, spec=dr_spec, x=4, y=2, hp=100)
    assert _apply_damage_and_emit(caster_u, dr_u1, 20.0, "slashing", frozenset({"cold_iron"}), 0.0, 1, boards, rng, stats) == 5
    assert _apply_damage_and_emit(caster_u, dr_u2, 20.0, "slashing", frozenset({"good"}), 0.0, 1, boards, rng, stats) == 5
    assert _apply_damage_and_emit(caster_u, dr_u3, 20.0, "slashing", frozenset({"cold_iron", "good"}), 0.0, 1, boards, rng, stats) == 20

    # 4. blinded concealment misses (50% miss chance)
    blind_atk_spec = _make_creature(
        "BlindAttacker",
        hp=100,
        melee_single=AttackSpec(name="Sword", atk=30, dmg=10.0, dmg_type="slashing"),
    )
    blind_atk = UnitV2(uid=20, team=0, spec=blind_atk_spec, x=2, y=2, hp=100)
    blind_atk.conditions.apply("blinded", turns=5)
    vis_tgt = UnitV2(uid=21, team=1, spec=_make_creature("VisibleTarget", hp=5000, ac=10), x=3, y=2, hp=5000)
    blind_map = BattleMap(8, 8)
    blind_stats: Dict[str, Any] = {"concealment_misses": 0, "sneak_hits": 0}
    blind_rng = np.random.default_rng(77)
    for _ in range(200):
        _resolve_single_attack(
            blind_atk,
            blind_atk_spec.melee_single,
            vis_tgt,
            [blind_atk, vis_tgt],
            blind_map,
            boards,
            blind_rng,
            1,
            blind_stats,
        )
    assert 50 < blind_stats["concealment_misses"] < 150

    # 5. Pounce full-attack on charge
    class _ChargeCtrl:
        def choose_action(self, unit: UnitV2, units: List[UnitV2], bmap: BattleMap, board: Any, tg: Any, rnd: int, **kw: Any) -> Any:
            if unit.team == 0:
                opp = next(u for u in units if u.alive and u.team == 1)
                act = ActionV2(kind="charge", dest=(opp.x - 1, opp.y), target_uid=opp.uid)
                rec = DecisionReceipt(rnd, unit.uid, unit.spec.name, unit.team, "normal", "script", "charger", "charge", 0.0)
                return act, rec
            act = ActionV2(kind="defend", dest=(unit.x, unit.y))
            rec = DecisionReceipt(rnd, unit.uid, unit.spec.name, unit.team, "normal", "script", "idle", "defend", 0.0)
            return act, rec

    claw = AttackSpec(name="Claw", atk=15, dmg=8.0, dmg_type="slashing")
    pounce_cat = _make_creature(
        "PounceCat", hp=120, init_mod=30, land_sq=8, melee_single=claw, melee_full=(claw, claw, claw), has_pounce=True
    )
    non_pounce_cat = _make_creature(
        "NoPounceCat", hp=120, init_mod=30, land_sq=8, melee_single=claw, melee_full=(claw, claw, claw), has_pounce=False
    )
    bag_target = _make_creature("ChargeBag", hp=300, ac=12, init_mod=-20, land_sq=0)
    res_pounce = run_battle_v2([pounce_cat], [bag_target], _ChargeCtrl(), _ChargeCtrl(), seed=11, bmap=BattleMap(10, 10), max_rounds=1)
    res_nopounce = run_battle_v2([non_pounce_cat], [bag_target], _ChargeCtrl(), _ChargeCtrl(), seed=11, bmap=BattleMap(10, 10), max_rounds=1)
    assert res_pounce["stats"]["total_melee_attacks"] == 3
    assert res_nopounce["stats"]["total_melee_attacks"] == 1

    # 6. AMF suppressing Su/Sp (Ex allowed) & winking out summons
    amf_actor = attach_tier4_config(
        UnitV2(uid=30, team=0, spec=buff_spec, x=0, y=0, hp=100),
        Tier4CombatConfig(in_antimagic_field=True),
    )
    amf_stats: Dict[str, Any] = {"amf_ability_blocks": 0, "antimagic_blocks": 0}
    assert resolve_ability_amf_check("su", amf_actor, stats=amf_stats) is False
    assert resolve_ability_amf_check("sp", amf_actor, stats=amf_stats) is False
    assert resolve_ability_amf_check("ex", amf_actor, stats=amf_stats) is True
    assert amf_stats["amf_ability_blocks"] == 2

    class _AmfSummonCtrl:
        def choose_action(self, unit: UnitV2, units: List[UnitV2], bmap: BattleMap, board: Any, tg: Any, rnd: int, **kw: Any) -> Any:
            if unit.spec.summons and unit.summon_uses[0] > 0:
                opp = next(u for u in units if u.alive and u.team != unit.team)
                act = ActionV2(kind="summon", dest=(unit.x, unit.y), ability_idx=0, aoe_center=(opp.x, opp.y))
                rec = DecisionReceipt(rnd, unit.uid, unit.spec.name, unit.team, "normal", "script", "summoner", "summon", 0.0)
                return act, rec
            act = ActionV2(kind="defend", dest=(unit.x, unit.y))
            rec = DecisionReceipt(rnd, unit.uid, unit.spec.name, unit.team, "normal", "script", "idle", "defend", 0.0)
            return act, rec

    amf_warden = _make_creature("AMFWarden", hp=120, init_mod=-10)
    summoner_spec = _make_creature(
        "BlockedSummoner",
        hp=100,
        init_mod=30,
        summons=(
            SummonSpec(
                name="Summon Monster III",
                spell_level=3,
                creature_name="Dire Wolf",
                count=1,
                duration=3,
                range_sq=10,
                uses=2,
                is_summoner_sla=True,
            ),
        ),
    )
    amf_battle = run_battle_v2(
        [summoner_spec],
        [amf_warden],
        _AmfSummonCtrl(),
        _AmfSummonCtrl(),
        seed=5,
        bmap=BattleMap(6, 6),
        max_rounds=1,
        team1_tier4=[Tier4CombatConfig(in_antimagic_field=True)],
    )
    assert amf_battle["stats"]["amf_ability_blocks"] >= 1
    assert amf_battle["stats"]["summons_spawned"] == 0


def test_rules_ir_v340_manifest() -> None:
    manifest = json.loads((IR_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "3.4.0"
    assert manifest["original_book_verified"] is False

    counts = manifest["counts"]
    assert counts["total_active_ir_records"] == 20484
    assert counts["rejected_records"] == 0
    assert counts["items_deferred_queue"] == 0

    fv = manifest["formal_verification"]
    assert fv["lean4_kernel_version"] == "v1.2.0"
    assert fv["lean4_theorems"] == 191
    assert fv["lean4_sorry_axioms"] == 0
    assert fv["z3_tracked_axioms"] >= 66
    assert fv["z3_legal_builds_passed"] == "20/20"
    assert fv["z3_trap_builds_caught"] == "135/135"

    r2 = manifest["cegar_round2_verification"]
    assert r2["original_book_verified"] is False
    assert r2["prepatch_confirmed_flaws"] == 189
    assert r2["postpatch_confirmed_flaws"] == 19
    assert r2["postpatch_critical_flaws"] == 0
    assert r2["postpatch_lean_cracks"] == 0
    assert r2["flaw_closure_pct"] == 89.95


if __name__ == "__main__":
    tests = [
        ("test_manifest_and_50_target_harness_contract", test_manifest_and_50_target_harness_contract),
        ("test_round2_convergence_snapshots", test_round2_convergence_snapshots),
        ("test_z3_round2_66_axioms_and_new_schema_gates", test_z3_round2_66_axioms_and_new_schema_gates),
        ("test_lean_v120_and_cross_layer_parity", test_lean_v120_and_cross_layer_parity),
        ("test_engine_round2_subsystems", test_engine_round2_subsystems),
        ("test_live_sim_round2_hardening", test_live_sim_round2_hardening),
        ("test_rules_ir_v340_manifest", test_rules_ir_v340_manifest),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL CEGAR 50 ROUND-2 TESTS: {len(tests)}/{len(tests)} PASS")
