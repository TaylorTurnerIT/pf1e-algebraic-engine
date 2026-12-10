#!/usr/bin/env python3
"""Elephant in the Room (2021, v2.2) Regression Suite (`tests/test_eitr_2021.py`):
- Group 1: `test_eitr_2021_override_catalog_integrity`
  Verifies `dataset/pf1_ir_v1/eitr_2021_overrides.json` metadata flags and exact
  override counts (19 removed, 13 merged/new, 50 altered, 8 class/archetype).
- Group 2: `test_lean_v130_eitr_branch_and_1pp_noninterference`
  Verifies `formal/.lake/build/bin/pf1e-cert` (`v1.3.0`, 215 Machine-Checked Theorems,
  `0 sorryAx`), checks `formal/AxiomAudit.lean` EitR theorem entries, and verifies
  a 1PP build vs an EitR build through `verify_build_z3(..., check_lean=True)`.
- Group 3: `test_z3_eitr_removed_feats_and_prereq_aliases`
  Verifies `use_elephant_in_the_room=True` rejections (`A_EITR_01`), reversed
  `Precise Shot -> Point-Blank Shot` ordering, `Dodge -> Spring Attack`,
  `Deft Maneuvers -> Greater Trip`, `Powerful Maneuvers -> Greater Sunder`,
  `Unarmed Combatant -> Greater Grapple`, `Greater Two-Weapon Fighting` at
  `Dex 15, BAB +6` and auto-scaling at `BAB +11`, and `Whirlwind Attack` without
  `Int 13`, `Combat Expertise`, or `Mobility`.
- Group 4: `test_z3_and_lean_savage_charge_vital_strike_spring_attack`
  Verifies Fighter 12 `Spring Attack` + `Vital Strike` + `Improved Vital Strike` +
  `Savage Charge` under EitR (`PROVEN_LEGAL` & `lean_kernel_verified=True`),
  and `PROVEN_ILLEGAL_UNSAT` without `Savage Charge` or under 1PP.
- Group 5: `test_engine_eitr_overrides_maneuvers_and_sim`
  Verifies `build_eitr_2021_override_engine()` leaves `build_pf1e_default_override_engine()`
  untouched; tests `"hamstring"` maneuver (AoO, `+2` CMB, `entangled`, immunities),
  `Deft Maneuvers`, `Unarmed Combatant`, `Agile Combatant`, and `sim.py` EitR helpers.
- Group 6: `test_1pp_default_completely_untouched`
  Verifies default `use_elephant_in_the_room=False` retains exact 1PP behavior.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
from typing import Any, Dict, Set

import numpy as np

from engine.maneuvers import (
    compute_effective_maneuver_cmb,
    resolve_combat_maneuver,
)
from engine.overrides import (
    build_eitr_2021_override_engine,
    build_pf1e_default_override_engine,
)
from engine.sim import (
    resolve_eitr_defensive_stance,
    resolve_eitr_dodge_aoo_ac,
    resolve_eitr_risky_strike,
    resolve_eitr_vital_strike_legality,
)
from engine.types import AttackSpec, CreatureV2, UnitV2
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    CombatRoutineClaim,
    PF1Catalog,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
IR_DIR = ROOT / "dataset" / "pf1_ir_v1"
FORMAL_DIR = ROOT / "formal"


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
    cmd: int = 15,
    atk: int = 25,
    str_val: int = 14,
    dex_val: int = 14,
    fly_sq: int = 0,
    precision_immune: bool = False,
    condition_immunities: frozenset[str] = frozenset(),
    feats: tuple[str, ...] = (),
    tags: frozenset[str] = frozenset(),
    weapon_name: str = "Longsword",
    str_mod: int = 2,
) -> CreatureV2:
    melee = AttackSpec(
        name=weapon_name,
        atk=atk,
        dmg=10.0,
        dmg_type="slashing",
        str_mod=str_mod,
    )
    return CreatureV2(
        name=name,
        cr=8.0,
        ctype=ctype,
        size="Medium",
        footprint=1,
        hp=hp,
        ac=ac,
        touch_ac=12,
        fort=6,
        ref=5,
        will=6,
        cmd=cmd,
        land_sq=6,
        fly_sq=fly_sq,
        reach_sq=1,
        init_mod=2,
        melee_single=melee,
        melee_full=(melee,),
        precision_immune=precision_immune,
        condition_immunities=condition_immunities,
        feats=feats,
        tags=tags,
        str_val=str_val,
        dex_val=dex_val,
    )


def test_eitr_2021_override_catalog_integrity() -> None:
    eitr_path = IR_DIR / "eitr_2021_overrides.json"
    assert eitr_path.exists(), f"Missing EitR catalog: {eitr_path}"
    data = json.loads(eitr_path.read_text(encoding="utf-8"))

    assert data["is_third_party_optional"] is True
    assert data["pdf_verified_from_local_file"] is True
    assert data["original_book_verified"] is False
    assert len(data["removed_feats"]) == 19
    assert len(data["merged_and_new_feats"]) == 13
    assert len(data["altered_feats"]) == 50
    assert len(data["class_and_archetype_overrides"]) == 8


def test_lean_v130_eitr_branch_and_1pp_noninterference() -> None:
    cert_bin = FORMAL_DIR / ".lake" / "build" / "bin" / "pf1e-cert"
    assert cert_bin.exists(), f"Missing Lean binary: {cert_bin}"
    proc = subprocess.run([str(cert_bin)], capture_output=True, text=True, check=True)
    out = proc.stdout
    assert "v1.3.0" in out, f"Expected v1.3.0 in pf1e-cert output: {out!r}"
    assert "215 Machine-Checked Theorems" in out, f"Expected 215 theorems in pf1e-cert output: {out!r}"
    assert "0 sorryAx" in out, f"Expected 0 sorryAx in pf1e-cert output: {out!r}"

    audit_text = (FORMAL_DIR / "AxiomAudit.lean").read_text(encoding="utf-8")
    for thm in (
        "eitr_disabled_preserves_1pp_exact",
        "eitr_rejects_all_19_removed_feats",
        "eitr_dodge_satisfies_spring_attack_without_mobility",
        "eitr_savage_charge_enables_vital_strike_spring_attack_only_under_eitr",
    ):
        assert thm in audit_text, f"Missing {thm} in formal/AxiomAudit.lean"

    cat = PF1Catalog()
    spec_1pp = BuildSpec(
        name="Parity_1PP_SpringAttack",
        level=6,
        class_levels={"class:fighter": 6},
        use_elephant_in_the_room=False,
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Dodge", "Mobility", "Spring Attack"],
    )
    res_1pp = verify_build_z3(spec_1pp, cat, check_lean=True)
    assert res_1pp["status"] == "PROVEN_LEGAL", f"1PP Spring Attack failed: {res_1pp}"
    assert res_1pp["lean_kernel_verified"] is True, f"1PP Lean verification failed: {res_1pp}"

    spec_eitr = BuildSpec(
        name="Parity_EitR_SpringAttack",
        level=6,
        class_levels={"class:fighter": 6},
        use_elephant_in_the_room=True,
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Dodge", "Spring Attack"],
    )
    res_eitr = verify_build_z3(spec_eitr, cat, check_lean=True)
    assert res_eitr["status"] == "PROVEN_LEGAL", f"EitR Spring Attack failed: {res_eitr}"
    assert res_eitr["lean_kernel_verified"] is True, f"EitR Lean verification failed: {res_eitr}"


def test_z3_eitr_removed_feats_and_prereq_aliases() -> None:
    cat = PF1Catalog()

    # 1. Removed feats rejected with A_EITR_01
    for removed_feat in (
        "Power Attack",
        "Mobility",
        "Combat Expertise",
        "Improved Two-Weapon Fighting",
        "Weapon Finesse",
    ):
        feats = ["Dodge", removed_feat] if removed_feat == "Mobility" else [removed_feat]
        res_rem = verify_build_z3(
            BuildSpec(
                name=f"EitR_Removed_{removed_feat.replace(' ', '_')}",
                level=6,
                class_levels={"class:fighter": 6},
                use_elephant_in_the_room=True,
                base_abilities={"str": 15, "dex": 17, "con": 14, "int": 14, "wis": 10, "cha": 10},
                feats=feats,
            ),
            cat,
            check_lean=False,
        )
        _assert_unsat_with_axiom(res_rem, "A_EITR_01", f"Removed feat {removed_feat}")

    # 2. Precise Shot before Point-Blank Shot succeeds; reversed order fails
    res_precise_first = verify_build_z3(
        BuildSpec(
            name="EitR_PreciseShot_Before_PBS",
            level=4,
            class_levels={"class:fighter": 4},
            use_elephant_in_the_room=True,
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Precise Shot", "Point-Blank Shot"],
            pinned_feat_levels={"Precise Shot": 1, "Point-Blank Shot": 3},
        ),
        cat,
        check_lean=False,
    )
    assert res_precise_first["status"] == "PROVEN_LEGAL", res_precise_first

    res_pbs_first = verify_build_z3(
        BuildSpec(
            name="EitR_PBS_Before_PreciseShot_Trap",
            level=4,
            class_levels={"class:fighter": 4},
            use_elephant_in_the_room=True,
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Point-Blank Shot", "Precise Shot"],
            pinned_feat_levels={"Point-Blank Shot": 1, "Precise Shot": 3},
        ),
        cat,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_pbs_first, "A_FEAT_01", "PBS before Precise Shot under EitR")

    # 3. Dodge satisfies Spring Attack
    res_dodge_sa = verify_build_z3(
        BuildSpec(
            name="EitR_Dodge_SpringAttack",
            level=4,
            class_levels={"class:fighter": 4},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Dodge", "Spring Attack"],
        ),
        cat,
        check_lean=False,
    )
    assert res_dodge_sa["status"] == "PROVEN_LEGAL", res_dodge_sa

    # 4. Deft Maneuvers satisfies Greater Trip
    res_deft_trip = verify_build_z3(
        BuildSpec(
            name="EitR_DeftManeuvers_GreaterTrip",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 8, "wis": 10, "cha": 10},
            feats=["Deft Maneuvers", "Greater Trip"],
        ),
        cat,
        check_lean=False,
    )
    assert res_deft_trip["status"] == "PROVEN_LEGAL", res_deft_trip

    # 5. Powerful Maneuvers satisfies Greater Sunder
    res_pow_sunder = verify_build_z3(
        BuildSpec(
            name="EitR_PowerfulManeuvers_GreaterSunder",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Powerful Maneuvers", "Greater Sunder"],
        ),
        cat,
        check_lean=False,
    )
    assert res_pow_sunder["status"] == "PROVEN_LEGAL", res_pow_sunder

    # 6. Unarmed Combatant satisfies Greater Grapple
    res_unarmed_grapple = verify_build_z3(
        BuildSpec(
            name="EitR_UnarmedCombatant_GreaterGrapple",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Unarmed Combatant", "Greater Grapple"],
        ),
        cat,
        check_lean=False,
    )
    assert res_unarmed_grapple["status"] == "PROVEN_LEGAL", res_unarmed_grapple

    # 7. Greater Two-Weapon Fighting at Dex 15, BAB +6 (2 iter + 2 offhand + 1 haste = 5 max)
    #    and auto-scales at BAB +11 (3 iter + 3 offhand + 1 haste = 7 max)
    res_gtwf_bab6 = verify_build_z3(
        BuildSpec(
            name="EitR_GTWF_Dex15_BAB6",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 15, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Two-Weapon Fighting", "Greater Two-Weapon Fighting"],
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                uses_twf=True,
                has_haste_source=True,
                attack_count=5,
            ),
        ),
        cat,
        check_lean=False,
    )
    assert res_gtwf_bab6["status"] == "PROVEN_LEGAL", res_gtwf_bab6

    res_gtwf_bab6_over = verify_build_z3(
        BuildSpec(
            name="EitR_GTWF_Dex15_BAB6_Overclaimed6",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 15, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Two-Weapon Fighting", "Greater Two-Weapon Fighting"],
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                uses_twf=True,
                has_haste_source=True,
                attack_count=6,
            ),
        ),
        cat,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_gtwf_bab6_over, "A_ATTACK_ECONOMY_02", "GTWF BAB +6 overclaimed 6 attacks")

    res_gtwf_bab11 = verify_build_z3(
        BuildSpec(
            name="EitR_GTWF_Dex15_BAB11_AutoScale",
            level=11,
            class_levels={"class:fighter": 11},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 15, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Two-Weapon Fighting", "Greater Two-Weapon Fighting"],
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                uses_twf=True,
                has_haste_source=True,
                attack_count=7,
            ),
        ),
        cat,
        check_lean=False,
    )
    assert res_gtwf_bab11["status"] == "PROVEN_LEGAL", res_gtwf_bab11

    # 8. Whirlwind Attack with Combat Reflexes + Dodge + Spring Attack (no Int 13, CE, Mobility)
    res_whirlwind = verify_build_z3(
        BuildSpec(
            name="EitR_Whirlwind_NoInt13_NoCE_NoMobility",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 8, "wis": 10, "cha": 10},
            feats=["Combat Reflexes", "Dodge", "Spring Attack", "Whirlwind Attack"],
        ),
        cat,
        check_lean=False,
    )
    assert res_whirlwind["status"] == "PROVEN_LEGAL", res_whirlwind


def test_z3_and_lean_savage_charge_vital_strike_spring_attack() -> None:
    cat = PF1Catalog()
    base_ab = {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8}
    routine = CombatRoutineClaim(
        action_kind="spring_attack",
        uses_vital_strike=True,
        active_power_attack=True,
    )

    res_legal = verify_build_z3(
        BuildSpec(
            name="EitR_Fighter12_SavageCharge_VitalStrike_SpringAttack",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=True,
            base_abilities=base_ab,
            feats=["Dodge", "Spring Attack", "Vital Strike", "Savage Charge", "Improved Vital Strike"],
            combat_routine=routine,
        ),
        cat,
        check_lean=True,
    )
    assert res_legal["status"] == "PROVEN_LEGAL", res_legal
    assert res_legal["lean_kernel_verified"] is True, res_legal

    res_no_savage = verify_build_z3(
        BuildSpec(
            name="EitR_Fighter12_NoSavageCharge_VitalStrike_SpringAttack",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=True,
            base_abilities=base_ab,
            feats=["Dodge", "Spring Attack", "Vital Strike", "Improved Vital Strike"],
            combat_routine=routine,
        ),
        cat,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_no_savage, "A_COMBAT_03", "Spring Attack + Vital Strike without Savage Charge")

    res_1pp = verify_build_z3(
        BuildSpec(
            name="1PP_Fighter12_SavageCharge_VitalStrike_SpringAttack",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=False,
            base_abilities=base_ab,
            feats=["Dodge", "Spring Attack", "Vital Strike", "Savage Charge", "Improved Vital Strike"],
            combat_routine=routine,
        ),
        cat,
        check_lean=False,
    )
    assert res_1pp["status"] == "PROVEN_ILLEGAL_UNSAT", res_1pp


def test_engine_eitr_overrides_maneuvers_and_sim() -> None:
    # 1. Override engine isolation: EitR engine adds optional domains without mutating 1PP default
    default_eng = build_pf1e_default_override_engine()
    eitr_eng = build_eitr_2021_override_engine()

    assert default_eng.resolve(
        "vital_strike_on_spring_attack_or_charge",
        {"has_savage_charge": True, "action_kind": "spring_attack"},
    ).status == "NO_APPLICABLE_RULE"
    assert default_eng.resolve("hamstring_maneuver", {}).status == "NO_APPLICABLE_RULE"

    eitr_vs_res = eitr_eng.resolve(
        "vital_strike_on_spring_attack_or_charge",
        {"has_savage_charge": True, "action_kind": "spring_attack"},
    )
    assert eitr_vs_res.status == "RESOLVED" and eitr_vs_res.value is True

    # 2. Hamstring maneuver: AoO without Powerful Maneuvers, no AoO +2 CMB with Powerful Maneuvers,
    #    entangled on hit, blocked vs crit-immune / undead / magical flight
    rng_no_pm = np.random.default_rng(7)
    atk_plain = UnitV2(uid=1, team=0, spec=_make_creature("PlainFighter", atk=25, cmd=15), x=0, y=0, hp=100)
    tgt_humanoid = UnitV2(uid=2, team=1, spec=_make_creature("Bandit", cmd=15), x=1, y=0, hp=100)
    out_plain = resolve_combat_maneuver(
        atk_plain,
        tgt_humanoid,
        "hamstring",
        rng_no_pm,
        override_engine=eitr_eng,
        use_elephant_in_the_room=True,
    )
    assert out_plain.provoked_aoo is True
    assert out_plain.success is True
    assert "entangled" in tgt_humanoid.conditions.active_set()

    atk_pm = UnitV2(
        uid=3,
        team=0,
        spec=_make_creature("PMFighter", atk=25, feats=("Powerful Maneuvers",)),
        x=0,
        y=0,
        hp=100,
    )
    tgt_humanoid2 = UnitV2(uid=4, team=1, spec=_make_creature("Bandit2", cmd=15), x=1, y=0, hp=100)
    out_pm = resolve_combat_maneuver(
        atk_pm,
        tgt_humanoid2,
        "hamstring",
        np.random.default_rng(7),
        override_engine=eitr_eng,
        use_elephant_in_the_room=True,
    )
    assert out_pm.provoked_aoo is False
    assert out_pm.success is True
    assert out_pm.roll_total - out_plain.roll_total == 2
    assert "entangled" in tgt_humanoid2.conditions.active_set()

    # Blocked vs crit-immune, undead, and magical flight
    tgt_crit_imm = UnitV2(
        uid=5,
        team=1,
        spec=_make_creature("Golem", ctype="construct", precision_immune=True, condition_immunities=frozenset({"critical_hits"})),
        x=1,
        y=0,
        hp=100,
    )
    out_crit = resolve_combat_maneuver(
        atk_pm, tgt_crit_imm, "hamstring", np.random.default_rng(7),
        override_engine=eitr_eng, use_elephant_in_the_room=True,
    )
    assert out_crit.success is False and out_crit.detail == "immune_crit_or_magical_flight"

    tgt_undead = UnitV2(uid=6, team=1, spec=_make_creature("Skeleton", ctype="undead"), x=1, y=0, hp=100)
    out_undead = resolve_combat_maneuver(
        atk_pm, tgt_undead, "hamstring", np.random.default_rng(7),
        override_engine=eitr_eng, use_elephant_in_the_room=True,
    )
    assert out_undead.success is False and out_undead.detail == "immune_crit_or_magical_flight"

    tgt_fly = UnitV2(
        uid=7,
        team=1,
        spec=_make_creature("Mage", fly_sq=12, tags=frozenset({"magical_flight"})),
        x=1,
        y=0,
        hp=100,
    )
    out_fly = resolve_combat_maneuver(
        atk_pm, tgt_fly, "hamstring", np.random.default_rng(7),
        override_engine=eitr_eng, use_elephant_in_the_room=True,
    )
    assert out_fly.success is False and out_fly.detail == "immune_crit_or_magical_flight"

    # 3. Deft Maneuvers, Unarmed Combatant, and Agile Combatant
    atk_deft = UnitV2(
        uid=8,
        team=0,
        spec=_make_creature("DeftDuelist", atk=25, feats=("Deft Maneuvers",), weapon_name="Rapier", str_val=10, dex_val=18, str_mod=0),
        x=0,
        y=0,
        hp=100,
    )
    tgt_trip = UnitV2(uid=9, team=1, spec=_make_creature("TargetTrip", cmd=15), x=1, y=0, hp=100)
    out_trip = resolve_combat_maneuver(
        atk_deft, tgt_trip, "trip", np.random.default_rng(7),
        override_engine=eitr_eng, use_elephant_in_the_room=True,
    )
    assert out_trip.provoked_aoo is False and out_trip.success is True
    # base_cmb 25 + 2 (Deft Maneuvers) + 4 (Dex 18 vs Str 10 on finesse weapon) = 31 + d20
    assert out_trip.roll_total - out_plain.roll_total == 6

    atk_unarmed = UnitV2(
        uid=10,
        team=0,
        spec=_make_creature("Monk", atk=25, feats=("Unarmed Combatant",)),
        x=0,
        y=0,
        hp=100,
    )
    tgt_grapple = UnitV2(uid=11, team=1, spec=_make_creature("TargetGrapple", cmd=15), x=1, y=0, hp=100)
    out_grapple = resolve_combat_maneuver(
        atk_unarmed, tgt_grapple, "grapple", np.random.default_rng(7),
        override_engine=eitr_eng, use_elephant_in_the_room=True,
    )
    assert out_grapple.provoked_aoo is False and out_grapple.success is True
    assert out_grapple.roll_total - out_plain.roll_total == 2

    agile_cmb = compute_effective_maneuver_cmb(
        base_cmb=10,
        maneuver_name="bull_rush",
        use_elephant_in_the_room=True,
        has_agile_combatant=True,
        dex_mod=5,
        str_mod=1,
    )
    assert agile_cmb["dex_to_cmb_applies"] is True
    assert agile_cmb["effective_cmb"] == 14

    atk_agile = UnitV2(
        uid=12,
        team=0,
        spec=_make_creature("AgileBrawler", atk=25, feats=("Agile Combatant",), str_val=10, dex_val=18, str_mod=0),
        x=0,
        y=0,
        hp=100,
    )
    tgt_br = UnitV2(uid=13, team=1, spec=_make_creature("TargetBullRush", cmd=15), x=1, y=0, hp=100)
    out_br = resolve_combat_maneuver(
        atk_agile, tgt_br, "bull_rush", np.random.default_rng(7),
        override_engine=eitr_eng, use_elephant_in_the_room=True,
    )
    assert out_br.success is True
    assert out_br.roll_total - out_plain.roll_total == 4

    # 4. sim.py EitR helpers
    assert resolve_eitr_risky_strike(0) == (0, 0)
    assert resolve_eitr_risky_strike(1, grip="1h") == (-1, 2)
    assert resolve_eitr_risky_strike(8, grip="2h") == (-3, 9)
    assert resolve_eitr_risky_strike(8, grip="1h", is_offhand=True) == (-3, 3)

    assert resolve_eitr_defensive_stance(0) == (0, 0)
    assert resolve_eitr_defensive_stance(1) == (-1, 1)
    assert resolve_eitr_defensive_stance(8) == (-3, 3)

    assert resolve_eitr_vital_strike_legality(True, False, "standard_attack") is True
    assert resolve_eitr_vital_strike_legality(True, False, "spring_attack") is False
    assert resolve_eitr_vital_strike_legality(True, True, "spring_attack") is True
    assert resolve_eitr_vital_strike_legality(True, True, "charge") is True
    assert resolve_eitr_vital_strike_legality(False, True, "spring_attack") is False

    assert resolve_eitr_dodge_aoo_ac(True, True, False, False) == 1
    assert resolve_eitr_dodge_aoo_ac(True, True, False, True) == 5
    assert resolve_eitr_dodge_aoo_ac(True, False, True, True) == 0
    assert resolve_eitr_dodge_aoo_ac(False, True, False, True) == 1
    assert resolve_eitr_dodge_aoo_ac(False, True, True, True) == 5


def test_1pp_default_completely_untouched() -> None:
    cat = PF1Catalog()
    base_ab = {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8}

    # 1. Default 1PP accepts Power Attack + Dodge + Mobility + Spring Attack
    res_1pp_legal = verify_build_z3(
        BuildSpec(
            name="1PP_Default_PA_Mobility_SpringAttack",
            level=6,
            class_levels={"class:fighter": 6},
            base_abilities=base_ab,
            feats=["Power Attack", "Dodge", "Mobility", "Spring Attack"],
        ),
        cat,
        check_lean=False,
    )
    assert res_1pp_legal["status"] == "PROVEN_LEGAL", res_1pp_legal

    # 2. Default 1PP rejects Spring Attack without Mobility
    res_1pp_no_mob = verify_build_z3(
        BuildSpec(
            name="1PP_Default_SpringAttack_Without_Mobility",
            level=6,
            class_levels={"class:fighter": 6},
            base_abilities=base_ab,
            feats=["Dodge", "Spring Attack"],
        ),
        cat,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_1pp_no_mob, "A_FEAT_01", "1PP Spring Attack without Mobility")

    # 3. Default 1PP rejects Vital Strike on spring_attack
    res_1pp_vs_sa = verify_build_z3(
        BuildSpec(
            name="1PP_Default_VitalStrike_On_SpringAttack",
            level=12,
            class_levels={"class:fighter": 12},
            base_abilities=base_ab,
            feats=["Dodge", "Mobility", "Spring Attack", "Vital Strike"],
            combat_routine=CombatRoutineClaim(
                action_kind="spring_attack",
                uses_vital_strike=True,
            ),
        ),
        cat,
        check_lean=False,
    )
    _assert_unsat_with_axiom(res_1pp_vs_sa, "A_COMBAT_03", "1PP Vital Strike on Spring Attack")


if __name__ == "__main__":
    tests = [
        ("test_eitr_2021_override_catalog_integrity", test_eitr_2021_override_catalog_integrity),
        ("test_lean_v130_eitr_branch_and_1pp_noninterference", test_lean_v130_eitr_branch_and_1pp_noninterference),
        ("test_z3_eitr_removed_feats_and_prereq_aliases", test_z3_eitr_removed_feats_and_prereq_aliases),
        ("test_z3_and_lean_savage_charge_vital_strike_spring_attack", test_z3_and_lean_savage_charge_vital_strike_spring_attack),
        ("test_engine_eitr_overrides_maneuvers_and_sim", test_engine_eitr_overrides_maneuvers_and_sim),
        ("test_1pp_default_completely_untouched", test_1pp_default_completely_untouched),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL EITR 2021 TESTS: {len(tests)}/{len(tests)} PASS")
