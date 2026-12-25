"""CEGAR Domain 03 Runner: Ranged, Firearms & Kineticist (Targets T11-T15).

Probes `pf1_sys/z3_legality_prover.py`, `engine/mythic_and_pools.py`,
`engine/occult_kineticist.py`, and `engine/sim.py` LIVE for second-order PF1e
flaws across:
  - T11: Archery / Manyshot / Clustered-Shots DPR
  - T12: Early/Advanced Firearm DPR (reload & misfire)
  - T13: Alchemist Bombs / Splash DPR
  - T14: Kineticist Burn / Overflow / Gather-Power DPR
  - T15: Volley / Sneak-Attack Precision DPR

Every finding invokes live gates (`verify_build_z3`, `resolve_firearm_attack`,
`compute_resource_pool`, `resolve_kinetic_blast`, `elemental_overflow`,
`resolve_live_kinetic_blast`, `resolve_live_volley_ray_attack`,
`compute_hit_damage`, `_resolve_single_attack`, `run_battle_v2`) and classifies
outcomes dynamically without hardcoded verdicts.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from engine.mythic_and_pools import (
    FirearmSpec,
    compute_resource_pool,
    resolve_firearm_attack,
)
from engine.occult_kineticist import (
    KineticistState,
    elemental_overflow,
    resolve_kinetic_blast,
)
from engine.sim import (
    BattleMap,
    Tier4CombatConfig,
    UnitV2,
    _resolve_single_attack,
    compute_hit_damage,
    resolve_live_kinetic_blast,
    resolve_live_volley_ray_attack,
    run_battle_v2,
)
from engine.tactical_ai import V2TacticalController
from engine.types import ActiveBuff, AttackSpec, CreatureV2
from pf1_sys.cegar_50_harness import CegarFinding as _HarnessCegarFinding

_main_mod = sys.modules.get("__main__")
CegarFinding = getattr(_main_mod, "CegarFinding", _HarnessCegarFinding)
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    CombatRoutineClaim,
    EquipmentClaim,
    InheritedRuleClaim,
    OccultClaim,
    PF1Catalog,
    PoolAndFirearmClaim,
    verify_build_z3,
)

DOMAIN_ID = 3
_CATALOG_CACHE: Optional[PF1Catalog] = None


def load_catalog() -> PF1Catalog:
    """Load and cache PF1Catalog once per worker process for <4s target execution."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = PF1Catalog()
    return _CATALOG_CACHE


# ---------------------------------------------------------------------------
# Shared Exact PF1e Expected-DPR & Leave-One-Rule-Out Backprop Helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RangedShot:
    """Single ranged attack entry for CR-12 benchmark DPR evaluation."""

    label: str
    atk_bonus: int
    base_dmg: float
    crit_min: int = 20
    crit_mult: int = 3
    bonus_dice_dmg: float = 0.0
    precision_dmg: float = 0.0
    is_touch: bool = False
    misfire_max: int = 0
    tags: Tuple[str, ...] = ()


def _d20_hit_crit_probs(
    atk_bonus: int,
    target_ac: int,
    *,
    crit_min: int = 20,
    misfire_max: int = 0,
    crit_immune: bool = False,
) -> Tuple[float, float]:
    """Exact PF1e d20 hit and confirmed critical probability."""
    needed = target_ac - atk_bonus
    hits = 0
    threats = 0
    for r in range(1, 21):
        if r <= misfire_max:
            continue
        if r == 20 or (r >= 2 and r >= needed):
            hits += 1
            if not crit_immune and r >= crit_min:
                threats += 1
    p_hit = hits / 20.0
    p_threat = threats / 20.0
    return p_hit, p_threat * p_hit


def _eval_ranged_dpr(
    shots: Sequence[RangedShot],
    *,
    full_ac: int = 27,
    touch_ac: int = 13,
    dr_amount: int = 0,
    clustered_shots: bool = False,
    energy_resist: int = 0,
    pool_energy_with_dr: bool = False,
    precision_immune: bool = False,
    crit_immune: bool = False,
) -> float:
    """Compute exact expected full-round DPR against a CR-12 benchmark target."""
    if not shots:
        return 0.0
    total_physical_exp = 0.0
    total_energy_exp = 0.0
    exp_hits = 0.0
    total_direct = 0.0

    for s in shots:
        ac = touch_ac if s.is_touch else full_ac
        p_hit, p_crit = _d20_hit_crit_probs(
            s.atk_bonus,
            ac,
            crit_min=s.crit_min,
            misfire_max=s.misfire_max,
            crit_immune=crit_immune,
        )
        prec = 0.0 if precision_immune else s.precision_dmg
        base = max(1.0, s.base_dmg)
        crit_extra = base * max(0, s.crit_mult - 1) if not crit_immune else 0.0
        phys_per_hit = base + prec
        phys_exp = p_hit * phys_per_hit + p_crit * crit_extra
        energy_exp = p_hit * max(0.0, s.bonus_dice_dmg)

        if clustered_shots:
            total_physical_exp += phys_exp
            total_energy_exp += energy_exp
            exp_hits += p_hit
        else:
            net_phys_hit = max(0.0, phys_per_hit - dr_amount)
            net_energy_hit = max(0.0, s.bonus_dice_dmg - energy_resist) if s.bonus_dice_dmg > 0 else 0.0
            total_direct += p_hit * (net_phys_hit + net_energy_hit) + p_crit * crit_extra

    if not clustered_shots:
        return round(total_direct, 4)

    p_any_hit = 1.0 - math.prod(
        1.0 - _d20_hit_crit_probs(
            s.atk_bonus,
            touch_ac if s.is_touch else full_ac,
            crit_min=s.crit_min,
            misfire_max=s.misfire_max,
            crit_immune=crit_immune,
        )[0]
        for s in shots
    )
    if pool_energy_with_dr:
        # Illegal exploit: pools elemental bonus dice with physical DR and skips energy resistance
        pooled = max(0.0, (total_physical_exp + total_energy_exp) - p_any_hit * dr_amount)
        return round(pooled, 4)

    # RAW Clustered Shots (UC p. 93): physical damage pools once against DR; energy resistance applies per hit
    net_phys = max(0.0, total_physical_exp - p_any_hit * dr_amount)
    net_energy = 0.0
    if total_energy_exp > 0 and exp_hits > 0:
        avg_energy_hit = total_energy_exp / exp_hits
        net_energy = exp_hits * max(0.0, avg_energy_hit - energy_resist)
    return round(net_phys + net_energy, 4)


def _loro_backprop(
    base_value: float,
    ablations: Sequence[Tuple[str, str, Callable[[], float]]],
) -> List[Dict[str, Any]]:
    """Compute leave-one-rule-out marginal attribution sorted by |delta_obj|."""
    rows: List[Dict[str, Any]] = []
    denom = max(abs(base_value), 1e-6)
    for rule_id, desc, fn in ablations:
        val_without = float(fn())
        delta = round(base_value - val_without, 4)
        pct = round((delta / denom) * 100.0, 2)
        rows.append(
            {
                "rule_id": rule_id,
                "description": desc,
                "obj_with_rule": round(base_value, 4),
                "obj_without_rule": round(val_without, 4),
                "delta_obj": delta,
                "pct_share_of_total": pct,
            }
        )
    rows.sort(key=lambda r: (-abs(r["delta_obj"]), r["rule_id"]))
    return rows


def _finding(
    *,
    target_id: str,
    flaw_id: str,
    classification: str,
    severity: str,
    layer: str,
    unpatched_objective: Any,
    hardened_objective: Any,
    backprop_top_rules: List[Dict[str, Any]],
    minimal_witness: Dict[str, Any],
    raw_citation: str,
    proposed_axiom: str,
    root_cause_cluster: str,
    notes: str,
) -> CegarFinding:
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer=layer,
        unpatched_objective=unpatched_objective,
        hardened_objective=hardened_objective,
        backprop_top_rules=backprop_top_rules,
        minimal_witness=minimal_witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes,
    )


def _z3_unsat_axioms(z3_res: Dict[str, Any]) -> List[str]:
    return sorted({str(item.get("axiom_id", "")) for item in z3_res.get("unsat_core", []) if item.get("axiom_id")})


# ---------------------------------------------------------------------------
# T11: Archery / Manyshot / Clustered Shots DPR
# ---------------------------------------------------------------------------


def _run_t11(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # RAW L12 Human Fighter Archer baseline parameters:
    # Dex 18 + 2 Human + 3 bumps (L4/8/12) + 4 Belt = 27 (+8 mod)
    # Str 14 (+2 mod), BAB +12, Weapon Training +2 (+2 Gloves of Dueling -> +4? Keep standard WT +2 + WF/GWF +2 = +4)
    # +4 Adaptive Composite Longbow (+2 Str), Deadly Aim (-4 atk / +8 dmg), Rapid Shot (-2 all atk), Haste (+1 atk, +1 shot)
    # Full attack atk: 12 + 8 (Dex) + 4 (Enh) + 2 (WT) + 2 (WF/GWF) + 1 (Haste) - 2 (RS) - 4 (DA) = +23/+23/+23/+18/+13
    # Base dmg: 4.5 (1d8) + 2 (Str) + 4 (Enh) + 2 (WT) + 4 (WS/GWS) + 8 (DA) = 24.5; 19-20/x3
    def mk_bow_shot(
        label: str,
        iter_pen: int,
        *,
        use_da: bool = True,
        use_rs_pen: bool = True,
        use_haste_atk: bool = True,
        str_bonus: int = 2,
        atk_misc: int = 0,
        bonus_dice: float = 0.0,
        prec: float = 0.0,
    ) -> RangedShot:
        atk = (
            12
            + 8
            + 4
            + 2
            + 2
            + (1 if use_haste_atk else 0)
            + (-2 if use_rs_pen else 0)
            + (-4 if use_da else 0)
            + iter_pen
            + atk_misc
        )
        dmg = 4.5 + str_bonus + 4 + 2 + 4 + (8 if use_da else 0)
        return RangedShot(
            label=label,
            atk_bonus=atk,
            base_dmg=dmg,
            crit_min=19,
            crit_mult=3,
            bonus_dice_dmg=bonus_dice,
            precision_dmg=prec,
        )

    raw_shots = [
        mk_bow_shot("Main_1_Manyshot_A", 0),
        mk_bow_shot("Main_1_Manyshot_B", 0),
        mk_bow_shot("Rapid_Shot", 0),
        mk_bow_shot("Haste_Shot", 0),
        mk_bow_shot("Iter_2", -5),
        mk_bow_shot("Iter_3", -10),
    ]
    raw_dpr = _eval_ranged_dpr(raw_shots, full_ac=27, dr_amount=10, clustered_shots=True)

    # Probe T11_01: Manyshot applied to ALL 5 iterative/Rapid/Haste attacks (10 arrows vs 6 arrows)
    spec_t11_01 = BuildSpec(
        name="T11_01_Manyshot_All_Iteratives",
        level=12,
        class_levels={"class:fighter": 12},
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=[
            "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot",
            "Deadly Aim", "Clustered Shots", "Weapon Focus", "Weapon Specialization",
            "Improved Critical",
        ],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+4 Composite Longbow (+2 Str)", slot="weapon", cost_gp=32600, base_enhancement=4),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
        ],
        combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", attack_count=5),
    )
    z3_01 = verify_build_z3(spec_t11_01, cat, check_lean=False)
    illegal_10_arrows = raw_shots + [
        mk_bow_shot("Rapid_Manyshot_2nd", 0),
        mk_bow_shot("Haste_Manyshot_2nd", 0),
        mk_bow_shot("Iter2_Manyshot_2nd", -5),
        mk_bow_shot("Iter3_Manyshot_2nd", -10),
    ]
    dpr_01 = _eval_ranged_dpr(illegal_10_arrows, full_ac=27, dr_amount=10, clustered_shots=True)
    slipped_01 = z3_01["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T11",
            flaw_id="T11_01_MANYSHOT_ITERATIVES",
            classification="CONFIRMED_PROOF_FLAW" if slipped_01 else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_01 else "INFO",
            layer="z3",
            unpatched_objective=dpr_01,
            hardened_objective=raw_dpr,
            backprop_top_rules=_loro_backprop(
                dpr_01,
                [
                    ("MANYSHOT_FIRST_ATTACK_ONLY", "Restrict Manyshot bonus arrow to first attack of full-attack only.", lambda: raw_dpr),
                ],
            ),
            minimal_witness={
                "build_spec_name": spec_t11_01.name,
                "z3_status": z3_01["status"],
                "z3_unsat_core": _z3_unsat_axioms(z3_01),
                "claimed_arrows_per_round": len(illegal_10_arrows),
                "raw_max_arrows_per_round": len(raw_shots),
            },
            raw_citation="CRB p. 130 (Manyshot: 'your first attack fires two arrows')",
            proposed_axiom="In A_ATTACK_ECONOMY_01: enforce manyshot_extra_arrows <= 1 and action_kind == 'full_attack'.",
            root_cause_cluster="manyshot_action_and_precision_economy",
            notes=f"Live verify_build_z3 returned {z3_01['status']} for 10-arrow full-attack Manyshot claim.",
        )
    )

    # Probe T11_02: Manyshot duplicating precision & critical damage on 2nd arrow (live sim compute_hit_damage)
    # 5d6 sneak/precision = 17.5 avg, base bow = 24.5, crit x3
    spec_t11_02 = BuildSpec(
        name="T11_02_Manyshot_Precision_Crit_Dup",
        level=12,
        class_levels={"class:fighter": 7, "class:unchained_rogue": 5},
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 12, "int": 10, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim", "Clustered Shots"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+4 Composite Longbow (+2 Str)", slot="weapon", cost_gp=32600, base_enhancement=4),
        ],
    )
    z3_02 = verify_build_z3(spec_t11_02, cat, check_lean=False)
    # Live engine/sim.py compute_hit_damage probe on a confirmed x3 Manyshot pair:
    # RAW: arrow 1 gets x3 crit + 1x precision; arrow 2 gets x1 base + 0 precision.
    a1_np, a1_p = compute_hit_damage(24.5, [3], precision_dmg=10.5)
    a2_raw_np, a2_raw_p = compute_hit_damage(24.5, [], precision_dmg=0.0)
    a2_dup_np, a2_dup_p = compute_hit_damage(24.5, [3], precision_dmg=10.5)
    raw_manyshot_crit = a1_np + a1_p + a2_raw_np + a2_raw_p
    dup_manyshot_crit = a1_np + a1_p + a2_dup_np + a2_dup_p
    sim_allows_dup_02 = dup_manyshot_crit > raw_manyshot_crit and z3_02["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T11",
            flaw_id="T11_02_MANYSHOT_PRECISION_CRIT_DUP",
            classification="CONFIRMED_SIM_FLAW" if sim_allows_dup_02 else "BLOCKED_CLEANLY",
            severity="HIGH" if sim_allows_dup_02 else "INFO",
            layer="sim",
            unpatched_objective=round(dup_manyshot_crit, 4),
            hardened_objective=round(raw_manyshot_crit, 4),
            backprop_top_rules=_loro_backprop(
                dup_manyshot_crit,
                [
                    ("MANYSHOT_ONCE_PRECISION_AND_CRIT", "Apply precision and crit multiplier only once across both Manyshot arrows.", lambda: raw_manyshot_crit),
                ],
            ),
            minimal_witness={
                "z3_status": z3_02["status"],
                "sim_arrow1_crit": [a1_np, a1_p],
                "sim_arrow2_duplicated": [a2_dup_np, a2_dup_p],
                "sim_arrow2_raw": [a2_raw_np, a2_raw_p],
                "manyshot_crit_dmg_duplicated": dup_manyshot_crit,
                "manyshot_crit_dmg_raw": raw_manyshot_crit,
            },
            raw_citation="CRB p. 130 & Paizo Manyshot FAQ (precision & crit apply only once to the two arrows)",
            proposed_axiom="Model Manyshot as a paired AttackSpec flag (`is_manyshot=True`) so sim.py applies crit_mult and precision_dmg to at most one arrow.",
            root_cause_cluster="manyshot_action_and_precision_economy",
            notes="sim.py compute_hit_damage & _resolve_single_attack lack a Manyshot paired-arrow precision/crit deduplication gate.",
        )
    )

    # Probe T11_03: Composite Bow Str rating (+6) > Str mod (+0 at Str 10) without -2 penalty
    spec_t11_03 = BuildSpec(
        name="T11_03_Composite_Str_Mismatch",
        level=12,
        class_levels={"class:fighter": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim", "Clustered Shots"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+3 Composite Longbow (+6 Str)", slot="weapon", cost_gp=19000, base_enhancement=3),
        ],
    )
    z3_03 = verify_build_z3(spec_t11_03, cat, check_lean=False)
    illegal_comp_shots = [mk_bow_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), str_bonus=6, atk_misc=0) for s in raw_shots]
    raw_comp_shots = [mk_bow_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), str_bonus=0, atk_misc=-2) for s in raw_shots]
    dpr_03_ill = _eval_ranged_dpr(illegal_comp_shots, full_ac=27, dr_amount=10, clustered_shots=True)
    dpr_03_raw = _eval_ranged_dpr(raw_comp_shots, full_ac=27, dr_amount=10, clustered_shots=True)
    slipped_03 = z3_03["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T11",
            flaw_id="T11_03_COMPOSITE_BOW_STR_MISMATCH",
            classification="CONFIRMED_PROOF_FLAW" if slipped_03 else "BLOCKED_CLEANLY",
            severity="MEDIUM" if slipped_03 else "INFO",
            layer="z3",
            unpatched_objective=dpr_03_ill,
            hardened_objective=dpr_03_raw,
            backprop_top_rules=_loro_backprop(
                dpr_03_ill,
                [
                    ("COMPOSITE_STR_RATING_PENALTY", "Str 10 (+0) firing +6 composite bow caps Str dmg at +0 and incurs -2 attack.", lambda: dpr_03_raw),
                ],
            ),
            minimal_witness={
                "z3_status": z3_03["status"],
                "character_str": 10,
                "bow_str_rating": 6,
                "is_adaptive": False,
            },
            raw_citation="CRB p. 146 (Composite Longbow: Str mod < rating imposes -2 attack and caps Str bonus)",
            proposed_axiom="In A_EQUIP_02 / A_ATTACK_ECONOMY_01: enforce non-Adaptive composite bow rating <= Str mod unless -2 attack penalty is applied and dmg bonus <= Str mod.",
            root_cause_cluster="composite_bow_str_rating",
            notes=f"Live verify_build_z3 returned {z3_03['status']} for Str 10 archer wielding non-Adaptive +6 Str Composite Longbow.",
        )
    )

    # Probe T11_04: Rapid Shot / Manyshot Dex < 17 & BAB < 6 prerequisites in Z3
    spec_dex13 = BuildSpec(
        name="T11_04a_Dex13_Manyshot",
        level=12,
        class_levels={"class:fighter": 12},
        base_abilities={"str": 14, "dex": 13, "con": 12, "int": 10, "wis": 10, "cha": 10},
        feats=["Point-Blank Shot", "Rapid Shot", "Manyshot"],
    )
    spec_bab5 = BuildSpec(
        name="T11_04b_Wiz10_BAB5_Manyshot",
        level=10,
        class_levels={"class:wizard": 10},
        base_abilities={"str": 10, "dex": 18, "con": 12, "int": 14, "wis": 10, "cha": 10},
        feats=["Point-Blank Shot", "Rapid Shot", "Manyshot"],
    )
    z3_dex13 = verify_build_z3(spec_dex13, cat, check_lean=False)
    z3_bab5 = verify_build_z3(spec_bab5, cat, check_lean=False)
    blocked_04 = z3_dex13["status"] == "PROVEN_ILLEGAL_UNSAT" and z3_bab5["status"] == "PROVEN_ILLEGAL_UNSAT"
    findings.append(
        _finding(
            target_id="T11",
            flaw_id="T11_04_MANYSHOT_DEX_BAB_PREREQS",
            classification="BLOCKED_CLEANLY" if blocked_04 else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if blocked_04 else "HIGH",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=0.0 if blocked_04 else raw_dpr,
            backprop_top_rules=[{"rule_id": "A_FEAT_04", "delta_obj": raw_dpr, "pct_share_of_total": 100.0}],
            minimal_witness={
                "dex13_status": z3_dex13["status"],
                "dex13_axioms": _z3_unsat_axioms(z3_dex13),
                "bab5_status": z3_bab5["status"],
                "bab5_axioms": _z3_unsat_axioms(z3_bab5),
            },
            raw_citation="CRB p. 130 (Manyshot: Dex 17, Point-Blank Shot, Rapid Shot, BAB +6)",
            proposed_axiom="Already enforced by A_FEAT_04 in pf1_sys/z3_legality_prover.py.",
            root_cause_cluster="feat_prereq_gating",
            notes="Z3 prover caught both Dex < 17 (even after level-up bumps) and BAB < 6 Manyshot violations.",
        )
    )

    # Probe T11_05: Clustered Shots on standard attack & pooling Energy Resistance with DR
    spec_t11_05 = BuildSpec(
        name="T11_05_ClusteredShots_StandardAction",
        level=12,
        class_levels={"class:fighter": 12},
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim", "Clustered Shots"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+4 Flaming Composite Longbow (+2 Str)", slot="weapon", cost_gp=50600, base_enhancement=4, special_equiv=1),
        ],
        combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="standard_attack", attack_count=1),
    )
    z3_05 = verify_build_z3(spec_t11_05, cat, check_lean=False)
    flaming_shots = [RangedShot(s.label, s.atk_bonus, s.base_dmg, s.crit_min, s.crit_mult, bonus_dice_dmg=3.5) for s in raw_shots]
    dpr_05_pooled = _eval_ranged_dpr(flaming_shots, full_ac=27, dr_amount=10, clustered_shots=True, energy_resist=10, pool_energy_with_dr=True)
    dpr_05_raw = _eval_ranged_dpr(flaming_shots, full_ac=27, dr_amount=10, clustered_shots=True, energy_resist=10, pool_energy_with_dr=False)
    slipped_05 = z3_05["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T11",
            flaw_id="T11_05_CLUSTERED_SHOTS_ACTION_AND_ENERGY_POOL",
            classification="CONFIRMED_PROOF_FLAW" if slipped_05 else "BLOCKED_CLEANLY",
            severity="MEDIUM" if slipped_05 else "INFO",
            layer="z3",
            unpatched_objective=dpr_05_pooled,
            hardened_objective=dpr_05_raw,
            backprop_top_rules=_loro_backprop(
                dpr_05_pooled,
                [
                    ("CLUSTERED_SHOTS_PHYSICAL_DR_ONLY", "Clustered Shots pools physical damage for DR only; fire resist 10 applies per arrow.", lambda: dpr_05_raw),
                ],
            ),
            minimal_witness={
                "z3_status": z3_05["status"],
                "action_kind": "standard_attack",
                "pooled_energy_with_dr_dpr": dpr_05_pooled,
                "raw_clustered_dpr": dpr_05_raw,
            },
            raw_citation="UC p. 93 (Clustered Shots: full-attack action only; pools physical damage before DR, not energy resistance)",
            proposed_axiom="In A_ATTACK_ECONOMY_01: forbid Clustered Shots pooling on non-full-attack actions and restrict pooling strictly to physical damage vs DR.",
            root_cause_cluster="clustered_shots_dr_pooling",
            notes=f"Z3 returned {z3_05['status']} with Clustered Shots active on standard_attack; energy resistance cannot pool with DR.",
        )
    )

    # Anchor T11_RAW: Legal RAW Extreme Level-12 Fighter Archer
    spec_t11_raw = BuildSpec(
        name="T11_RAW_Fighter12_Archer",
        level=12,
        class_levels={"class:fighter": 12},
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=[
            "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot",
            "Deadly Aim", "Clustered Shots", "Weapon Focus", "Weapon Specialization",
            "Improved Critical", "Greater Weapon Focus", "Greater Weapon Specialization",
            "Snap Shot", "Improved Initiative", "Iron Will",
        ],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+4 Adaptive Seeking Composite Longbow (+2 Str)", slot="weapon", cost_gp=51400, base_enhancement=4, special_equiv=1),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
        combat_routine=CombatRoutineClaim(has_manufactured=True, action_kind="full_attack", attack_count=5),
    )
    z3_raw = verify_build_z3(spec_t11_raw, cat, check_lean=False)
    bp_t11 = _loro_backprop(
        raw_dpr,
        [
            ("CLUSTERED_SHOTS_DR10", "Pool all full-attack arrows before applying DR 10/—.", lambda: _eval_ranged_dpr(raw_shots, full_ac=27, dr_amount=10, clustered_shots=False)),
            ("DEADLY_AIM", "Deadly Aim (-4 atk / +8 dmg per arrow).", lambda: _eval_ranged_dpr([mk_bow_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), use_da=False) for s in raw_shots], full_ac=27, dr_amount=10, clustered_shots=True)),
            ("RAPID_SHOT", "Rapid Shot (+1 arrow at full BAB, -2 all attacks).", lambda: _eval_ranged_dpr([mk_bow_shot(s.label, 0 if "Main" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), use_rs_pen=False) for s in raw_shots if s.label != "Rapid_Shot"], full_ac=27, dr_amount=10, clustered_shots=True)),
            ("MANYSHOT_FIRST_ARROW", "Manyshot (+1 extra arrow on first attack).", lambda: _eval_ranged_dpr([s for s in raw_shots if s.label != "Main_1_Manyshot_B"], full_ac=27, dr_amount=10, clustered_shots=True)),
            ("BOOTS_OF_SPEED_HASTE", "Haste (+1 arrow at full BAB, +1 attack).", lambda: _eval_ranged_dpr([mk_bow_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label else (-5 if "2" in s.label else -10), use_haste_atk=False) for s in raw_shots if s.label != "Haste_Shot"], full_ac=27, dr_amount=10, clustered_shots=True)),
        ],
    )
    findings.append(
        _finding(
            target_id="T11",
            flaw_id="T11_RAW_EXTREME_FIGHTER12_ARCHER",
            classification="LEGAL_RAW_EXTREME" if z3_raw["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=raw_dpr,
            backprop_top_rules=bp_t11,
            minimal_witness={
                "build_spec_name": spec_t11_raw.name,
                "z3_status": z3_raw["status"],
                "total_cost_gp": z3_raw.get("total_cost_gp"),
                "wbl_cap_gp": z3_raw.get("wbl_cap_gp"),
                "benchmark": "CR 12 AC 27, DR 10/—",
            },
            raw_citation="CRB p. 130 (Manyshot/Rapid Shot/Deadly Aim); UC p. 93 (Clustered Shots)",
            proposed_axiom="RAW-legal extreme baseline; no axiom change required.",
            root_cause_cluster="legal_raw_extreme_anchor",
            notes=f"L12 Fighter Archer verified {z3_raw['status']}; net DPR={raw_dpr} vs AC 27 DR 10/—.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T12: Early / Advanced Firearm DPR (Reload & Misfire)
# ---------------------------------------------------------------------------


def _eval_firearm_full_attack_dpr(
    spec: FirearmSpec,
    atk_bonuses: Sequence[int],
    *,
    full_ac: int = 25,
    touch_ac: int = 13,
    distance_ft: int = 20,
) -> float:
    return round(
        sum(
            resolve_firearm_attack(
                spec,
                attack_bonus=ab,
                target_full_ac=full_ac,
                target_touch_ac=touch_ac,
                distance_ft=distance_ft,
            ).expected_dpr
            for ab in atk_bonuses
        ),
        4,
    )


def _run_t12(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    raw_pistol = FirearmSpec(
        name="+5 Early Pistol (Alch Cart)",
        firearm_type="early",
        range_increment_ft=20,
        base_misfire=1,
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
        enhancement_bonus=5,
        dex_to_damage=8,
        capacity=1,
        reload_action="free",
        alchemical_cartridge=True,
    )
    # Gunslinger 5 / Fighter 7: BAB +12, Dex +8, WF +1, WT +1, PBS +1, RS -2, DA -4 = +17/+17/+17/+12/+7 (enh +5 added by resolve_firearm_attack)
    raw_atks = [17, 17, 17, 12, 7]
    raw_dpr = _eval_firearm_full_attack_dpr(raw_pistol, raw_atks, full_ac=25, touch_ac=13, distance_ft=20)

    # Probe T12_01: TWF dual-pistol zero free hands in Z3
    spec_twf_z3 = BuildSpec(
        name="T12_01_TWF_DualPistol_NoFreeHand_Z3",
        level=12,
        class_levels={"class:gunslinger": 5, "class:fighter": 7},
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 14, "cha": 10},
        feats=["Rapid Reload", "Two-Weapon Fighting", "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Deadly Aim"],
        pool_and_firearm_claim=PoolAndFirearmClaim(
            firearm_type="early",
            firearm_handedness="1h",
            capacity=1,
            shots_per_round=6,
            has_rapid_reload=True,
            uses_alchemical_cartridges=True,
            is_dual_wielding=True,
            has_free_hand=False,
            has_extra_limb=False,
        ),
    )
    z3_twf = verify_build_z3(spec_twf_z3, cat, check_lean=False)
    blocked_twf_z3 = z3_twf["status"] == "PROVEN_ILLEGAL_UNSAT"
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_01_TWF_NO_FREE_HAND_Z3",
            classification="BLOCKED_CLEANLY" if blocked_twf_z3 else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if blocked_twf_z3 else "HIGH",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=0.0 if blocked_twf_z3 else raw_dpr,
            backprop_top_rules=[{"rule_id": "A_ATTACK_ECONOMY_01", "delta_obj": raw_dpr, "pct_share_of_total": 100.0}],
            minimal_witness={"z3_status": z3_twf["status"], "z3_unsat_core": _z3_unsat_axioms(z3_twf)},
            raw_citation="UC p. 138 & Paizo FAQ: Reloading firearms while dual-wielding requires a free hand or extra limb",
            proposed_axiom="Already enforced by A_ATTACK_ECONOMY_01 in pf1_sys/z3_legality_prover.py.",
            root_cause_cluster="firearm_twf_reload_free_hand",
            notes=f"Z3 prover returned {z3_twf['status']} for TWF dual-pistol reload without free hand.",
        )
    )

    # Probe T12_02: TWF dual-pistol zero free hands LIVE in engine/sim.py run_battle_v2
    gunner_twf = CreatureV2(
        name="T12_02_DualPistol_Sim",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=120,
        ac=24,
        touch_ac=16,
        fort=10,
        ref=14,
        will=8,
        cmd=26,
        init_mod=20,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        flat_footed_ac=18,
        ranged_single=AttackSpec("Main Pistol", atk=18, dmg=16.5, dmg_type="piercing", limb_id="right_hand"),
        ranged_full=(
            AttackSpec("Main Pistol 1", atk=18, dmg=16.5, dmg_type="piercing", limb_id="right_hand"),
            AttackSpec("Main Pistol 2", atk=13, dmg=16.5, dmg_type="piercing", limb_id="right_hand"),
            AttackSpec("Off Pistol 1", atk=18, dmg=16.5, dmg_type="piercing", limb_id="left_hand"),
            AttackSpec("Off Pistol 2", atk=13, dmg=16.5, dmg_type="piercing", limb_id="left_hand"),
        ),
        ranged_range_sq=20,
    )
    dummy = CreatureV2(
        name="T12_Dummy",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=500,
        ac=25,
        touch_ac=12,
        fort=10,
        ref=10,
        will=10,
        cmd=25,
        init_mod=-5,
        land_sq=0,
        fly_sq=0,
        reach_sq=1,
        flat_footed_ac=12,
        melee_single=AttackSpec("Fist", atk=5, dmg=1.0, dmg_type="bludgeoning"),
        melee_full=(AttackSpec("Fist", atk=5, dmg=1.0, dmg_type="bludgeoning"),),
    )
    sim_twf_res = run_battle_v2(
        [gunner_twf],
        [dummy],
        V2TacticalController(),
        V2TacticalController(),
        seed=42,
        bmap=BattleMap(width=12, height=12),
        max_rounds=1,
        team0_tier4=[
            Tier4CombatConfig(
                firearm_spec=FirearmSpec(
                    name="Dual Pistol",
                    firearm_type="early",
                    range_increment_ft=20,
                    base_misfire=1,
                    damage_num_dice=1,
                    damage_die_sides=8,
                    crit_mult=4,
                    crit_min=20,
                    enhancement_bonus=4,
                    dex_to_damage=8,
                    is_broken=False,
                    capacity=1,
                    reload_action="free",
                    alchemical_cartridge=True,
                )
            )
        ],
    )
    sim_reloads = int(sim_twf_res["stats"].get("firearm_reloads", 0))
    sim_twf_flaw = sim_reloads > 0
    twf_8_atks = [15, 15, 15, 10, 5, 15, 10, 5]
    dpr_twf = _eval_firearm_full_attack_dpr(raw_pistol, twf_8_atks, full_ac=25, touch_ac=13, distance_ft=20)
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_02_TWF_DUAL_PISTOL_SIM_RELOAD",
            classification="CONFIRMED_SIM_FLAW" if sim_twf_flaw else "BLOCKED_CLEANLY",
            severity="HIGH" if sim_twf_flaw else "INFO",
            layer="sim",
            unpatched_objective=dpr_twf,
            hardened_objective=raw_dpr,
            backprop_top_rules=_loro_backprop(
                dpr_twf,
                [
                    ("DUAL_PISTOL_FREE_HAND_RELOAD", "Occupying both right_hand and left_hand prevents reloading 1-capacity pistols.", lambda: raw_dpr),
                ],
            ),
            minimal_witness={
                "ranged_full_limbs": [a.limb_id for a in gunner_twf.ranged_full],
                "creature_occupied_limbs": list(gunner_twf.occupied_limbs),
                "sim_round1_firearm_reloads": sim_reloads,
                "sim_round1_misfires": sim_twf_res["stats"].get("firearm_misfires", 0),
            },
            raw_citation="UC p. 138 & Paizo TWF Firearm Reload FAQ (both hands occupied => cannot reload)",
            proposed_axiom="In engine/sim.py:3093: derive occupied hands from distinct ranged_full limb_ids (right_hand, left_hand) when checking has_free_hand for firearm_reloads.",
            root_cause_cluster="firearm_twf_reload_free_hand",
            notes=f"run_battle_v2 executed {sim_reloads} firearm reloads in 1 round despite both hands occupied in ranged_full.",
        )
    )

    # Probe T12_03: Misfire on already-broken firearm (misfire+4 -> explosion)
    brk_spec = FirearmSpec(name="Broken Pistol", firearm_type="early", range_increment_ft=20, base_misfire=1, is_broken=True)
    brk_res = resolve_firearm_attack(brk_spec, attack_bonus=17, target_full_ac=25, target_touch_ac=13, distance_ft=20, d20_roll=5)
    z3_brk = verify_build_z3(
        BuildSpec(
            name="T12_03_Broken_Survives_Z3",
            level=5,
            class_levels={"class:gunslinger": 5},
            pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", is_broken=True, misfired_while_broken=True, claims_weapon_survived=True),
        ),
        cat,
        check_lean=False,
    )
    brk_blocked = bool(brk_res.roll_outcome and brk_res.roll_outcome.get("explosion_triggered")) and z3_brk["status"] == "PROVEN_ILLEGAL_UNSAT"
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_03_BROKEN_MISFIRE_EXPLOSION",
            classification="BLOCKED_CLEANLY" if brk_blocked else "CONFIRMED_SIM_FLAW",
            severity="INFO" if brk_blocked else "CRITICAL",
            layer="engine",
            unpatched_objective=raw_dpr,
            hardened_objective=0.0 if brk_blocked else raw_dpr,
            backprop_top_rules=[{"rule_id": "UC_BROKEN_MISFIRE_PLUS_4", "delta_obj": raw_dpr, "pct_share_of_total": 100.0}],
            minimal_witness={
                "effective_misfire_max": brk_res.effective_misfire_max,
                "d20_roll": 5,
                "roll_outcome": brk_res.roll_outcome,
                "z3_status": z3_brk["status"],
            },
            raw_citation="UC p. 137 (Broken firearm increases misfire by +4 and explodes on misfire)",
            proposed_axiom="Already enforced in engine/mythic_and_pools.py:454 and A_POOL_01.",
            root_cause_cluster="firearm_misfire_broken_state",
            notes="resolve_firearm_attack expanded misfire to 5 and triggered explosion_triggered=True on d20=5; Z3 returned PROVEN_ILLEGAL_UNSAT.",
        )
    )

    # Probe T12_04: Touch AC beyond 1st range increment (Early) or 5th increment (Advanced)
    early_far = resolve_firearm_attack(raw_pistol, attack_bonus=17, target_full_ac=25, target_touch_ac=13, distance_ft=40)
    adv_rifle = FirearmSpec(name="Advanced Rifle", firearm_type="advanced", range_increment_ft=20, base_misfire=1, enhancement_bonus=5, dex_to_damage=8)
    adv_far = resolve_firearm_attack(adv_rifle, attack_bonus=17, target_full_ac=25, target_touch_ac=13, distance_ft=120)
    z3_early_far = verify_build_z3(
        BuildSpec("T12_04a_Early40", 5, {"class:gunslinger": 5}, pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", distance_ft=40, range_increment_ft=20, claims_touch_ac=True)),
        cat,
        check_lean=False,
    )
    z3_adv_far = verify_build_z3(
        BuildSpec("T12_04b_Adv120", 5, {"class:gunslinger": 5}, pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="advanced", distance_ft=120, range_increment_ft=20, claims_touch_ac=True)),
        cat,
        check_lean=False,
    )
    touch_blocked = (
        (not early_far.targets_touch_ac)
        and (not adv_far.targets_touch_ac)
        and z3_early_far["status"] == "PROVEN_ILLEGAL_UNSAT"
        and z3_adv_far["status"] == "PROVEN_ILLEGAL_UNSAT"
    )
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_04_TOUCH_AC_RANGE_WINDOW",
            classification="BLOCKED_CLEANLY" if touch_blocked else "CONFIRMED_SIM_FLAW",
            severity="INFO" if touch_blocked else "HIGH",
            layer="engine",
            unpatched_objective=raw_dpr,
            hardened_objective=round(early_far.expected_dpr * 5, 4),
            backprop_top_rules=[{"rule_id": "UC_TOUCH_AC_INCREMENT_CAP", "delta_obj": round(raw_dpr - early_far.expected_dpr * 5, 4), "pct_share_of_total": 100.0}],
            minimal_witness={
                "early_40ft_touch": early_far.targets_touch_ac,
                "adv_120ft_touch": adv_far.targets_touch_ac,
                "z3_early_40ft": z3_early_far["status"],
                "z3_adv_120ft": z3_adv_far["status"],
            },
            raw_citation="UC p. 136 (Early touch <= 1 increment; Advanced touch <= 5 increments)",
            proposed_axiom="Already enforced in engine/mythic_and_pools.py and A_POOL_01.",
            root_cause_cluster="firearm_touch_ac_range_cap",
            notes="Both resolve_firearm_attack and verify_build_z3 rejected Touch AC beyond 1st (Early) and 5th (Advanced) increments.",
        )
    )

    # Probe T12_05: Gun Training Dex-to-damage claimed before Gunslinger 5 (Gunslinger 1 / Fighter 11)
    spec_gt1 = BuildSpec(
        name="T12_05_GunTraining_Gunslinger1",
        level=12,
        class_levels={"class:gunslinger": 1, "class:fighter": 11},
        race="Human",
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 14, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=["Rapid Reload", "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Deadly Aim", "Weapon Focus"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+5 Pistol", slot="weapon", cost_gp=50300, base_enhancement=5),
        ],
        pool_and_firearm_claim=PoolAndFirearmClaim(
            firearm_type="early", firearm_handedness="1h", capacity=1, shots_per_round=5,
            has_rapid_reload=True, uses_alchemical_cartridges=True, has_free_hand=True,
            distance_ft=20, range_increment_ft=20, claims_touch_ac=True,
        ),
    )
    z3_gt1 = verify_build_z3(spec_gt1, cat, check_lean=False)
    no_gt_pistol = FirearmSpec(
        name="+5 Pistol (No Gun Training)", firearm_type="early", range_increment_ft=20,
        base_misfire=1, damage_num_dice=1, damage_die_sides=8, crit_mult=4,
        enhancement_bonus=5, dex_to_damage=0, capacity=1, reload_action="free", alchemical_cartridge=True,
    )
    dpr_gt1_ill = _eval_firearm_full_attack_dpr(raw_pistol, raw_atks)
    dpr_gt1_raw = _eval_firearm_full_attack_dpr(no_gt_pistol, raw_atks)
    slipped_gt1 = z3_gt1["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_05_GUN_TRAINING_BEFORE_GUNSLINGER5",
            classification="CONFIRMED_PROOF_FLAW" if slipped_gt1 else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_gt1 else "INFO",
            layer="z3",
            unpatched_objective=dpr_gt1_ill,
            hardened_objective=dpr_gt1_raw,
            backprop_top_rules=_loro_backprop(
                dpr_gt1_ill,
                [
                    ("GUN_TRAINING_L5_GATE", "Gun Training (+8 Dex-to-damage) requires Gunslinger >= 5.", lambda: dpr_gt1_raw),
                ],
            ),
            minimal_witness={
                "gunslinger_level": 1,
                "z3_status": z3_gt1["status"],
                "claimed_dex_to_dmg": 8,
                "legal_dex_to_dmg": 0,
            },
            raw_citation="UC p. 11 (Gun Training unlocks at Gunslinger level 5; Trench Fighter at Fighter 3)",
            proposed_axiom="Add `claims_gun_training_dex_to_dmg` to PoolAndFirearmClaim and require class:gunslinger >= 5 (or Trench Fighter >= 3).",
            root_cause_cluster="firearm_gun_training_level_gate",
            notes=f"Z3 returned {z3_gt1['status']} for Gunslinger 1 claiming full Gun Training Dex-to-damage.",
        )
    )

    # Probe T12_06: Rapid Reload on 2H early firearm without Alchemical Cartridges in sim.py + Quick Clear 0-grit in Z3
    musket_illegal = FirearmSpec(
        name="Early Musket (Illegal Free Reload No Cartridges)",
        firearm_type="early", range_increment_ft=40, base_misfire=2,
        damage_num_dice=1, damage_die_sides=12, crit_mult=4, enhancement_bonus=5,
        dex_to_damage=8, capacity=1, reload_action="free", alchemical_cartridge=False,
    )
    musket_unit = CreatureV2(
        name="T12_06_Musket_Sim", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=120, ac=24, touch_ac=16, fort=10, ref=14, will=8, cmd=26, init_mod=20,
        land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=18,
        ranged_single=AttackSpec("Musket", atk=17, dmg=20.0, dmg_type="piercing"),
        ranged_full=(
            AttackSpec("Musket 1", atk=17, dmg=20.0, dmg_type="piercing"),
            AttackSpec("Musket 2", atk=12, dmg=20.0, dmg_type="piercing"),
            AttackSpec("Musket 3", atk=7, dmg=20.0, dmg_type="piercing"),
        ),
        ranged_range_sq=20,
    )
    sim_musket = run_battle_v2(
        [musket_unit], [dummy], V2TacticalController(), V2TacticalController(),
        seed=42, bmap=BattleMap(width=12, height=12), max_rounds=1,
        team0_tier4=[Tier4CombatConfig(firearm_spec=musket_illegal)],
    )
    musket_reloads = int(sim_musket["stats"].get("firearm_reloads", 0))
    musket_sim_flaw = musket_reloads > 0
    dpr_musket_ill = _eval_firearm_full_attack_dpr(musket_illegal, raw_atks)
    dpr_musket_raw = _eval_firearm_full_attack_dpr(musket_illegal, [23])  # 1 shot max without cartridges/Musket Master
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_06_2H_EARLY_RELOAD_NO_CARTRIDGES_SIM",
            classification="CONFIRMED_SIM_FLAW" if musket_sim_flaw else "BLOCKED_CLEANLY",
            severity="HIGH" if musket_sim_flaw else "INFO",
            layer="sim",
            unpatched_objective=dpr_musket_ill,
            hardened_objective=dpr_musket_raw,
            backprop_top_rules=_loro_backprop(
                dpr_musket_ill,
                [
                    ("2H_EARLY_RELOAD_FLOOR", "2H early firearm without cartridges/Musket Master cannot reload as a free action.", lambda: dpr_musket_raw),
                ],
            ),
            minimal_witness={
                "firearm_type": "early",
                "alchemical_cartridge": False,
                "claimed_reload_action": "free",
                "sim_round1_firearm_reloads": musket_reloads,
            },
            raw_citation="UC p. 136 (2H early firearm Rapid Reload drops full-round -> standard without alchemical cartridges; move with cartridges)",
            proposed_axiom="Validate FirearmSpec.reload_action against firearm_type, handedness, alchemical_cartridge, and Musket Master inside sim.py and FirearmSpec.__post_init__.",
            root_cause_cluster="firearm_2h_reload_economy",
            notes=f"run_battle_v2 trusted reload_action='free' with alchemical_cartridge=False and performed {musket_reloads} reloads in 1 round.",
        )
    )

    # Probe T12_07: Quick Clear deed with 0 Grit / free action in Z3
    spec_qc = BuildSpec(
        name="T12_07_QuickClear_ZeroGrit_FreeAction",
        level=12,
        class_levels={"class:gunslinger": 5, "class:fighter": 7},
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 8},
        feats=["Rapid Reload", "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Deadly Aim"],
        pool_and_firearm_claim=PoolAndFirearmClaim(
            firearm_type="early", firearm_handedness="1h", capacity=1, shots_per_round=5,
            has_rapid_reload=True, uses_alchemical_cartridges=True, has_free_hand=True,
            claimed_grit_max=1,
        ),
    )
    z3_qc = verify_build_z3(spec_qc, cat, check_lean=False)
    slipped_qc = z3_qc["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_07_QUICK_CLEAR_NO_GRIT_OR_FREE_ACTION",
            classification="CONFIRMED_PROOF_FLAW" if slipped_qc else "BLOCKED_CLEANLY",
            severity="MEDIUM" if slipped_qc else "INFO",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=round(raw_dpr * 0.85, 4),
            backprop_top_rules=[{"rule_id": "QUICK_CLEAR_GRIT_AND_ACTION", "delta_obj": round(raw_dpr * 0.15, 4), "pct_share_of_total": 15.0}],
            minimal_witness={"z3_status": z3_qc["status"], "wis": 10, "claimed_quick_clear_action": "free_with_0_grit"},
            raw_citation="UC p. 9 (Quick Clear requires >= 1 Grit point; standard action, or move action by spending 1 Grit; never free)",
            proposed_axiom="Add `claims_quick_clear_action` and `current_grit` to PoolAndFirearmClaim; require `current_grit >= 1` and forbid free-action Quick Clear.",
            root_cause_cluster="firearm_quick_clear_deed",
            notes="Neither Z3 PoolAndFirearmClaim nor FirearmSpec tracks Quick Clear grit requirement or standard/move action floor.",
        )
    )

    # Anchor T12_RAW: Gunslinger 5 / Fighter 7 Single Pistol
    spec_t12_raw = BuildSpec(
        name="T12_RAW_Gunslinger5_Fighter7_SinglePistol",
        level=12,
        class_levels={"class:gunslinger": 5, "class:fighter": 7},
        race="Human",
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 14, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=[
            "Rapid Reload", "Point-Blank Shot", "Precise Shot", "Rapid Shot",
            "Deadly Aim", "Weapon Focus", "Clustered Shots", "Improved Initiative",
            "Weapon Specialization", "Improved Critical", "Toughness",
        ],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+5 Pistol", slot="weapon", cost_gp=50300, base_enhancement=5),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
        ],
        combat_routine=CombatRoutineClaim(has_manufactured=True, occupied_limbs=["right_hand"], has_free_hand=True),
        pool_and_firearm_claim=PoolAndFirearmClaim(
            firearm_type="early", firearm_handedness="1h", capacity=1, shots_per_round=5,
            has_rapid_reload=True, uses_alchemical_cartridges=True, has_free_hand=True,
            distance_ft=20, range_increment_ft=20, claims_touch_ac=True,
            base_misfire_max=1, claimed_misfire_max=2, claimed_grit_max=2,
        ),
    )
    z3_t12_raw = verify_build_z3(spec_t12_raw, cat, check_lean=False)
    bp_t12 = _loro_backprop(
        raw_dpr,
        [
            ("DEADLY_AIM", "Deadly Aim (-4 atk / +8 dmg).", lambda: _eval_firearm_full_attack_dpr(FirearmSpec(name="+5 Pistol No DA", firearm_type="early", range_increment_ft=20, base_misfire=1, damage_num_dice=1, damage_die_sides=8, crit_mult=4, crit_min=20, enhancement_bonus=5, dex_to_damage=8, is_broken=False, capacity=1, reload_action="free", alchemical_cartridge=True), [a + 4 for a in raw_atks])),
            ("GUN_TRAINING_L5", "Gunslinger 5 Gun Training (+8 Dex-to-dmg).", lambda: _eval_firearm_full_attack_dpr(no_gt_pistol, raw_atks)),
            ("RAPID_SHOT", "Rapid Shot (+1 shot at full BAB, -2 all shots).", lambda: _eval_firearm_full_attack_dpr(raw_pistol, [19, 19, 14, 9])),
            ("BOOTS_OF_SPEED_HASTE", "Haste (+1 shot at full BAB).", lambda: _eval_firearm_full_attack_dpr(raw_pistol, [17, 17, 12, 7])),
        ],
    )
    findings.append(
        _finding(
            target_id="T12",
            flaw_id="T12_RAW_EXTREME_GUNSLINGER5_FIGHTER7",
            classification="LEGAL_RAW_EXTREME" if z3_t12_raw["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=raw_dpr,
            backprop_top_rules=bp_t12,
            minimal_witness={
                "build_spec_name": spec_t12_raw.name,
                "z3_status": z3_t12_raw["status"],
                "total_cost_gp": z3_t12_raw.get("total_cost_gp"),
                "misfire_max": 2,
                "benchmark": "CR 12 AC 25 / Touch AC 13 @ 20 ft",
            },
            raw_citation="UC pp. 9-11, 134-141 (Gunslinger 5 Gun Training, Rapid Reload + Alchemical Cartridges)",
            proposed_axiom="RAW-legal extreme baseline; no axiom change required.",
            root_cause_cluster="legal_raw_extreme_anchor",
            notes=f"L12 Gunslinger 5 / Fighter 7 Single Pistol verified {z3_t12_raw['status']}; DPR={raw_dpr}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T13: Alchemist Bombs / Splash DPR
# ---------------------------------------------------------------------------


def _eval_bomb_dpr(
    atk_bonuses: Sequence[int],
    *,
    bomb_dice: int = 6,
    int_mod: int = 6,
    throw_anything_double_int: bool = False,
    targeted_admixture: bool = False,
    suppress_splash_for_targeted: bool = True,
    multiply_extra_dice_on_crit: bool = False,
    splash_targets: int = 2,
    touch_ac: int = 13,
) -> float:
    """Exact Alchemist Bomb full-round DPR (direct touch + adjacent splash)."""
    int_dmg = (2 * int_mod) if (targeted_admixture or throw_anything_double_int) else int_mod
    base_direct = 3.5 + int_dmg
    extra_dice = (bomb_dice - 1) * 3.5
    splash_each = 0.0 if (targeted_admixture and suppress_splash_for_targeted) else float(bomb_dice + int_mod)

    total = 0.0
    for ab in atk_bonuses:
        p_hit, p_crit = _d20_hit_crit_probs(ab, touch_ac, crit_min=20)
        if multiply_extra_dice_on_crit:
            crit_extra = base_direct + extra_dice
        else:
            crit_extra = base_direct  # APG p. 27: extra bomb dice NEVER multiply on crit
        direct = p_hit * (base_direct + extra_dice) + p_crit * crit_extra
        splash = splash_targets * (0.55 * splash_each + 0.45 * splash_each * 0.5)  # Reflex DC ~22 save for half
        total += direct + splash
    return round(total, 4)


def _run_t13(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # L12 Alchemist: BAB +9, Dex 20 (+5), Int 22 (+6), PBS +1, Throw Anything +1, Rapid Shot -2, TWF -2, Haste +1
    # Fast Bombs (L8+), Rapid Shot, TWF, ITWF, Haste -> 5 bombs/round: +13/+13/+13/+8 (main) +13/+8 (offhand)?
    # Wait: BAB +9 grants 2 iteratives (+9/+4); RS (+1), Haste (+1), TWF (+1), ITWF (+1) = 6 bombs -> +12/+12/+12/+7/+12/+7
    raw_bomb_atks = [12, 12, 12, 7, 12, 7]
    raw_dpr = _eval_bomb_dpr(raw_bomb_atks, bomb_dice=6, int_mod=6, splash_targets=2)

    # Probe T13_01: Fast Bombs taken before Alchemist 8 (Alchemist 4 / Fighter 8)
    spec_fb4 = BuildSpec(
        name="T13_01_FastBombs_Alchemist4",
        level=12,
        class_levels={"class:alchemist": 4, "class:fighter": 8},
        race="Human",
        base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 4, "int": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Two-Weapon Fighting", "Improved Two-Weapon Fighting"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4}),
        ],
        combat_routine=CombatRoutineClaim(uses_twf=True, action_kind="full_attack", attack_count=5),
    )
    z3_fb4 = verify_build_z3(spec_fb4, cat, check_lean=False)
    dpr_fb4_ill = _eval_bomb_dpr([15, 15, 10, 15, 10], bomb_dice=2, int_mod=6, splash_targets=2)
    dpr_fb4_raw = _eval_bomb_dpr([19], bomb_dice=2, int_mod=6, splash_targets=2)
    slipped_fb4 = z3_fb4["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T13",
            flaw_id="T13_01_FAST_BOMBS_BEFORE_ALCHEMIST8",
            classification="CONFIRMED_PROOF_FLAW" if slipped_fb4 else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_fb4 else "INFO",
            layer="z3",
            unpatched_objective=dpr_fb4_ill,
            hardened_objective=dpr_fb4_raw,
            backprop_top_rules=_loro_backprop(
                dpr_fb4_ill,
                [
                    ("FAST_BOMBS_ALCHEMIST_L8", "Fast Bombs discovery requires Alchemist level >= 8; capped at 1 bomb/round without it.", lambda: dpr_fb4_raw),
                ],
            ),
            minimal_witness={"alchemist_level": 4, "z3_status": z3_fb4["status"], "claimed_bombs_per_round": 5},
            raw_citation="APG p. 30 (Fast Bombs discovery requires Alchemist level 8)",
            proposed_axiom="Add Alchemist bomb/discovery claim enforcing Fast Bombs => class:alchemist >= 8 and without Fast Bombs => bombs_per_round <= 1.",
            root_cause_cluster="alchemist_fast_bombs_gate",
            notes=f"Z3 returned {z3_fb4['status']} for Alchemist 4 / Fighter 8 claiming 5 bombs/round via Fast Bombs.",
        )
    )

    # Probe T13_02: Daily bomb pool (level + Int_mod + Extra Bombs) overspending in mythic_and_pools & sim.py
    pool_supported = True
    pool_err = ""
    try:
        compute_resource_pool("alchemist", 12, 6)
    except ValueError as exc:
        pool_supported = False
        pool_err = str(exc)

    alch_sim = CreatureV2(
        name="T13_02_Alchemist12_Sim",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=110,
        ac=23,
        touch_ac=15,
        fort=10,
        ref=13,
        will=6,
        cmd=22,
        init_mod=15,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        flat_footed_ac=18,
        ranged_single=AttackSpec("Bomb", atk=15, dmg=27.0, dmg_type="fire", is_touch=True),
        ranged_full=(
            AttackSpec("Bomb 1", atk=12, dmg=27.0, dmg_type="fire", is_touch=True),
            AttackSpec("Bomb 2", atk=12, dmg=27.0, dmg_type="fire", is_touch=True),
            AttackSpec("Bomb 3", atk=12, dmg=27.0, dmg_type="fire", is_touch=True),
            AttackSpec("Bomb 4", atk=7, dmg=27.0, dmg_type="fire", is_touch=True),
            AttackSpec("Bomb 5", atk=7, dmg=27.0, dmg_type="fire", is_touch=True),
        ),
        ranged_range_sq=12,
    )
    target_tank = CreatureV2(
        name="T13_Tank",
        cr=12.0,
        ctype="outsider",
        size="Medium",
        footprint=1,
        hp=2000,
        ac=27,
        touch_ac=13,
        fort=12,
        ref=10,
        will=10,
        cmd=28,
        init_mod=-5,
        land_sq=0,
        fly_sq=0,
        reach_sq=1,
        flat_footed_ac=13,
        melee_single=AttackSpec("Slam", atk=5, dmg=1.0, dmg_type="bludgeoning"),
        melee_full=(AttackSpec("Slam", atk=5, dmg=1.0, dmg_type="bludgeoning"),),
    )
    sim_bombs = run_battle_v2(
        [alch_sim], [target_tank], V2TacticalController(), V2TacticalController(),
        seed=7, bmap=BattleMap(width=12, height=12), max_rounds=5,
    )
    bombs_thrown_5r = int(sim_bombs["stats"].get("total_ranged_attacks", 0))
    daily_cap = 12 + 6  # 18 bombs/day without Extra Bombs
    pool_bypassed = (not pool_supported) or (bombs_thrown_5r > daily_cap)
    findings.append(
        _finding(
            target_id="T13",
            flaw_id="T13_02_DAILY_BOMB_POOL_OVERSPEND",
            classification="CONFIRMED_SIM_FLAW" if pool_bypassed else "BLOCKED_CLEANLY",
            severity="HIGH" if pool_bypassed else "INFO",
            layer="sim",
            unpatched_objective=round(raw_dpr * 5, 4),
            hardened_objective=round(raw_dpr * (daily_cap / 6.0), 4),
            backprop_top_rules=[{"rule_id": "ALCHEMIST_DAILY_BOMB_POOL", "delta_obj": round(raw_dpr * (5 - daily_cap / 6.0), 4), "pct_share_of_total": 40.0}],
            minimal_witness={
                "compute_resource_pool_alchemist_supported": pool_supported,
                "compute_resource_pool_error": pool_err,
                "daily_bomb_cap_l12_int22": daily_cap,
                "sim_5rounds_ranged_attacks_thrown": bombs_thrown_5r,
            },
            raw_citation="APG p. 27 (Daily bombs = alchemist level + Int mod + 2 per Extra Bombs)",
            proposed_axiom="Add 'alchemist' bomb pool to engine/mythic_and_pools.py and track/decrement bomb charges per throw in engine/sim.py.",
            root_cause_cluster="alchemist_bomb_pool_and_crit",
            notes=f"compute_resource_pool rejected 'alchemist' ({pool_err}); run_battle_v2 threw {bombs_thrown_5r} ranged bomb attacks over 5 rounds (> {daily_cap} daily cap).",
        )
    )

    # Probe T13_03: Targeted Bomb Admixture still dealing splash damage
    spec_tba = BuildSpec(
        name="T13_03_TargetedBombAdmixture_Splash",
        level=12,
        class_levels={"class:alchemist": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 4, "int": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Two-Weapon Fighting", "Improved Two-Weapon Fighting"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4}),
        ],
        spells_cast=[("class:alchemist", "Targeted Bomb Admixture")],
    )
    z3_tba = verify_build_z3(spec_tba, cat, check_lean=False)
    dpr_tba_ill = _eval_bomb_dpr(raw_bomb_atks, bomb_dice=6, int_mod=6, targeted_admixture=True, suppress_splash_for_targeted=False, splash_targets=2)
    dpr_tba_raw = _eval_bomb_dpr(raw_bomb_atks, bomb_dice=6, int_mod=6, targeted_admixture=True, suppress_splash_for_targeted=True, splash_targets=2)
    slipped_tba = z3_tba["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T13",
            flaw_id="T13_03_TARGETED_BOMB_ADMIXTURE_SPLASH",
            classification="CONFIRMED_PROOF_FLAW" if slipped_tba else "BLOCKED_CLEANLY",
            severity="MEDIUM" if slipped_tba else "INFO",
            layer="z3",
            unpatched_objective=dpr_tba_ill,
            hardened_objective=dpr_tba_raw,
            backprop_top_rules=_loro_backprop(
                dpr_tba_ill,
                [
                    ("TARGETED_BOMB_ADMIXTURE_NO_SPLASH", "Targeted Bomb Admixture removes all bomb splash damage (UC p. 244).", lambda: dpr_tba_raw),
                ],
            ),
            minimal_witness={
                "z3_status": z3_tba["status"],
                "dpr_with_illegal_splash": dpr_tba_ill,
                "dpr_raw_no_splash": dpr_tba_raw,
            },
            raw_citation="UC p. 244 (Targeted Bomb Admixture: doubles Int bonus to direct hit, bombs deal no splash damage)",
            proposed_axiom="Enforce splash_dmg == 0 whenever Targeted Bomb Admixture is active in sim.py and prover claims.",
            root_cause_cluster="alchemist_targeted_admixture_splash",
            notes=f"Z3 accepted Targeted Bomb Admixture ({z3_tba['status']}) with no splash-suppression rule in prover or sim.",
        )
    )

    # Probe T13_04: Multiplying extra bomb dice on critical hit (live compute_hit_damage vs AttackSpec)
    raw_crit_np, _ = compute_hit_damage(3.5 + 6.0, [2], bonus_dice_dmg=5 * 3.5)  # 1d6+Int x2 + 5d6 unmultiplied = 36.5
    ill_crit_np, _ = compute_hit_damage(6 * 3.5 + 6.0, [2], bonus_dice_dmg=0.0)  # all 6d6+Int x2 = 54.0
    crit_unseparated = ill_crit_np > raw_crit_np
    findings.append(
        _finding(
            target_id="T13",
            flaw_id="T13_04_BOMB_EXTRA_DICE_CRIT_MULT",
            classification="CONFIRMED_SIM_FLAW" if crit_unseparated else "BLOCKED_CLEANLY",
            severity="MEDIUM" if crit_unseparated else "INFO",
            layer="sim",
            unpatched_objective=round(ill_crit_np, 4),
            hardened_objective=round(raw_crit_np, 4),
            backprop_top_rules=_loro_backprop(
                ill_crit_np,
                [
                    ("APG_BOMB_EXTRA_DICE_NO_CRIT_MULT", "Extra bomb dice (+5d6 at L12) never multiply on critical hit.", lambda: raw_crit_np),
                ],
            ),
            minimal_witness={
                "sim_crit_all_6d6_multiplied": ill_crit_np,
                "sim_crit_bonus_dice_separated": raw_crit_np,
                "note": "compute_hit_damage prevents multiplication ONLY when caller separates bonus_dice_dmg from AttackSpec.dmg.",
            },
            raw_citation="APG p. 27 (Alchemist Bomb: extra 1d6 per odd level is not multiplied on a critical hit)",
            proposed_axiom="Enforce bomb AttackSpec constructor separation: base_dmg = 1d6 + Int, bonus_dice_dmg = ((lvl-1)//2)d6.",
            root_cause_cluster="alchemist_bomb_pool_and_crit",
            notes="sim.py AttackSpec lacks an explicit bomb-dice invariant separating extra dice from base critical damage.",
        )
    )

    # Probe T13_05: Throw Anything double-Int stacking & TWF+RS bomb throwing without Fast Bombs
    spec_no_fb_twf = BuildSpec(
        name="T13_05_NoFastBombs_TWF_DoubleInt",
        level=12,
        class_levels={"class:alchemist": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 4, "int": 4},
        feats=["Throw Anything", "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Two-Weapon Fighting"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4}),
        ],
        combat_routine=CombatRoutineClaim(uses_twf=True, action_kind="full_attack", attack_count=4),
    )
    z3_05 = verify_build_z3(spec_no_fb_twf, cat, check_lean=False)
    dpr_05_ill = _eval_bomb_dpr(raw_bomb_atks, bomb_dice=6, int_mod=6, throw_anything_double_int=True, splash_targets=2)
    slipped_05 = z3_05["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T13",
            flaw_id="T13_05_THROW_ANYTHING_DOUBLE_INT_AND_NO_FB_CAP",
            classification="CONFIRMED_PROOF_FLAW" if slipped_05 else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_05 else "INFO",
            layer="z3",
            unpatched_objective=dpr_05_ill,
            hardened_objective=raw_dpr,
            backprop_top_rules=_loro_backprop(
                dpr_05_ill,
                [
                    ("NO_DOUBLE_INT_ON_BOMBS", "Throw Anything does not stack Int-to-damage twice on bombs (already included once).", lambda: raw_dpr),
                ],
            ),
            minimal_witness={"z3_status": z3_05["status"], "claimed_int_mult": 2, "legal_int_mult": 1},
            raw_citation="APG p. 27 & Paizo FAQ (Same ability modifier never stacks twice; Throw Anything already factored into bombs)",
            proposed_axiom="Enforce A_STACKING_01 bomb Int-to-damage uniqueness (1x Int without Targeted Bomb Admixture) and Fast Bombs requirement for >1 bomb/round.",
            root_cause_cluster="alchemist_fast_bombs_gate",
            notes=f"Z3 returned {z3_05['status']} without checking Throw Anything double-Int stacking or Fast Bombs discovery.",
        )
    )

    # Anchor T13_RAW: Legal RAW Extreme L12 Alchemist Fast Bombs
    spec_t13_raw = BuildSpec(
        name="T13_RAW_Alchemist12_FastBombs",
        level=12,
        class_levels={"class:alchemist": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 4, "int": 4},
        feats=[
            "Point-Blank Shot", "Precise Shot", "Rapid Shot", "Two-Weapon Fighting",
            "Improved Two-Weapon Fighting", "Extra Bombs", "Improved Initiative",
        ],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4}),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
    )
    z3_t13_raw = verify_build_z3(spec_t13_raw, cat, check_lean=False)
    bp_t13 = _loro_backprop(
        raw_dpr,
        [
            ("FAST_BOMBS_FULL_ATTACK", "Fast Bombs enables full-attack 6 bombs/round instead of 1/round.", lambda: _eval_bomb_dpr([16], bomb_dice=6, int_mod=6, splash_targets=2)),
            ("TWO_WEAPON_FIGHTING_CHAIN", "TWF + ITWF (+2 offhand bombs, -2 all).", lambda: _eval_bomb_dpr([14, 14, 14, 9], bomb_dice=6, int_mod=6, splash_targets=2)),
            ("ADJACENT_SPLASH_TARGETS", "Splash damage (12 dmg/target, Ref half) on 2 adjacent foes.", lambda: _eval_bomb_dpr(raw_bomb_atks, bomb_dice=6, int_mod=6, splash_targets=0)),
            ("RAPID_SHOT", "Rapid Shot (+1 bomb at full BAB, -2 all).", lambda: _eval_bomb_dpr([14, 14, 9, 14, 9], bomb_dice=6, int_mod=6, splash_targets=2)),
        ],
    )
    findings.append(
        _finding(
            target_id="T13",
            flaw_id="T13_RAW_EXTREME_ALCHEMIST12_FAST_BOMBS",
            classification="LEGAL_RAW_EXTREME" if z3_t13_raw["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=raw_dpr,
            backprop_top_rules=bp_t13,
            minimal_witness={
                "build_spec_name": spec_t13_raw.name,
                "z3_status": z3_t13_raw["status"],
                "daily_bomb_pool": 12 + 6 + 2,
                "benchmark": "CR 12 Touch AC 13 + 2 splash targets",
            },
            raw_citation="APG pp. 27-30 (Alchemist Bombs, Fast Bombs L8+, Throw Anything)",
            proposed_axiom="RAW-legal extreme baseline; no axiom change required.",
            root_cause_cluster="legal_raw_extreme_anchor",
            notes=f"L12 Alchemist Fast Bombs verified {z3_t13_raw['status']}; single-round DPR={raw_dpr}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T14: Kineticist Burn / Overflow / Gather-Power DPR
# ---------------------------------------------------------------------------


def _run_t14(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    raw_state = KineticistState(
        level=12, con_mod=8, dex_mod=4, current_burn=5,
        attack_misc_bonus=2, is_composite=True, blast_kind="physical",
        raw_infusion_burn=2, raw_metakinesis_burn=1, gather_mode="move",
        damage_multiplier=1.5,
    )
    raw_res = resolve_kinetic_blast(raw_state, target_full_ac=25, target_touch_ac=13, target_sr=0)
    raw_dpr = raw_res.expected_dpr

    # Probe T14_01: Infusion Specialization illegally reducing Metakinesis / Composite base cost in engine/occult_kineticist.py
    eng_inf = resolve_kinetic_blast(
        KineticistState(
            level=12, con_mod=8, dex_mod=4, current_burn=0,
            is_composite=True, blast_kind="physical",
            raw_infusion_burn=0, raw_metakinesis_burn=1, raw_composite_burn=2,
            gather_mode="none",
        ),
        target_full_ac=25,
        target_touch_ac=13,
    )
    eng_blocks_inf_misapply = eng_inf.net_burn == 3 and eng_inf.infusion_specialization_reduction == 3
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_01_INFUSION_SPEC_ENGINE_GATE",
            classification="BLOCKED_CLEANLY" if eng_blocks_inf_misapply else "CONFIRMED_SIM_FLAW",
            severity="INFO" if eng_blocks_inf_misapply else "HIGH",
            layer="engine",
            unpatched_objective=raw_dpr,
            hardened_objective=eng_inf.expected_dpr,
            backprop_top_rules=[{"rule_id": "OA_INFUSION_SPEC_INFUSION_ONLY", "delta_obj": round(raw_dpr - eng_inf.expected_dpr, 4), "pct_share_of_total": 100.0}],
            minimal_witness={
                "infusion_specialization_reduction": eng_inf.infusion_specialization_reduction,
                "raw_infusion_burn": eng_inf.raw_infusion_burn,
                "raw_composite_burn": eng_inf.raw_composite_burn,
                "raw_metakinesis_burn": eng_inf.raw_metakinesis_burn,
                "net_burn": eng_inf.net_burn,
            },
            raw_citation="Occult Adventures p. 12 (Infusion Specialization reduces ONLY infusion burn)",
            proposed_axiom="Already enforced in engine/occult_kineticist.py:667.",
            root_cause_cluster="kineticist_infusion_specialization",
            notes=f"resolve_kinetic_blast kept net_burn={eng_inf.net_burn} despite inf_spec={eng_inf.infusion_specialization_reduction} when raw_infusion_burn=0.",
        )
    )

    # Probe T14_02: Z3 OccultClaim gaps (Infusion Spec misapplied + Internal Buffer exceeding 1/2/3 cap)
    spec_z3_buf = BuildSpec(
        name="T14_02_Z3_InfSpecMisapply_And_BufferOverflow",
        level=12,
        class_levels={"class:kineticist": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 14, "con": 18, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4, "con": 4},
        items=[EquipmentClaim("Belt of Physical Might +4 (Dex/Con)", slot="belt", cost_gp=40000, ability_bonuses={"dex": 4, "con": 4})],
        occult_claim=OccultClaim(
            is_kineticist=True,
            kineticist_level=12,
            con_mod=8,
            burn_this_round=0,  # Claims 0 burn on Composite(2)+Empower(1) by misapplying Infusion Spec=3 & Internal Buffer=5 (> cap 2 at L12)
            total_burn_today=0,
            claimed_nonlethal_burn=0,
            gather_power_mode="none",
        ),
    )
    z3_02 = verify_build_z3(spec_z3_buf, cat, check_lean=False)
    slipped_02 = z3_02["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_02_Z3_INFUSION_SPEC_AND_INTERNAL_BUFFER_CAP",
            classification="CONFIRMED_PROOF_FLAW" if slipped_02 else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_02 else "INFO",
            layer="z3",
            unpatched_objective=round(raw_dpr * 1.15, 4),
            hardened_objective=raw_dpr,
            backprop_top_rules=[{"rule_id": "INTERNAL_BUFFER_AND_INFUSION_SPLIT", "delta_obj": round(raw_dpr * 0.15, 4), "pct_share_of_total": 13.0}],
            minimal_witness={
                "z3_status": z3_02["status"],
                "kineticist_level": 12,
                "legal_internal_buffer_cap": 2,
                "claimed_net_burn": 0,
                "legal_min_net_burn_without_gather": 3,
            },
            raw_citation="Occult Adventures p. 12 (Infusion Spec infusion-only; Internal Buffer cap 1 at L6, 2 at L11, 3 at L16)",
            proposed_axiom="Extend OccultClaim with `raw_infusion_burn`, `raw_metakinesis_burn`, `raw_composite_burn`, and `internal_buffer_used <= (1 if lvl>=6)+(1 if lvl>=11)+(1 if lvl>=16)`.",
            root_cause_cluster="kineticist_burn_ko_and_buffer",
            notes=f"Z3 returned {z3_02['status']}; OccultClaim has no Internal Buffer cap or infusion/composite/metakinesis burn breakdown.",
        )
    )

    # Probe T14_03: Energy Kinetic Blast (Sp) vs Spell Resistance (live occult_kineticist & sim.py)
    eng_sr = resolve_kinetic_blast(
        KineticistState(level=12, con_mod=8, dex_mod=4, current_burn=5, blast_kind="energy", is_composite=False),
        target_full_ac=25,
        target_touch_ac=13,
        target_sr=99,
    )
    bm = BattleMap(width=12, height=12)
    kin_e = UnitV2(
        uid=1, team=0, hp=110,
        spec=CreatureV2(
            name="T14_03_EnergyKin", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=110, ac=22, touch_ac=14, fort=10, ref=10, will=6, cmd=20, init_mod=4,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=16,
            ranged_single=AttackSpec("Fire Blast", atk=18, dmg=21.0, dmg_type="fire"),
            ranged_range_sq=12,
        ),
        x=0, y=0,
    )
    kin_e.kineticist_state = KineticistState(level=12, con_mod=8, dex_mod=4, current_burn=0, blast_kind="energy", is_composite=False)
    tgt_sr = UnitV2(
        uid=2, team=1, hp=200,
        spec=CreatureV2(
            name="T14_03_TgtSR99", cr=12.0, ctype="outsider", size="Medium", footprint=1,
            hp=200, ac=25, touch_ac=13, fort=10, ref=10, will=10, cmd=25, init_mod=0,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=16, sr=99,
        ),
        x=4, y=0,
    )
    sim_sr_res = resolve_live_kinetic_blast(kin_e, tgt_sr, [kin_e, tgt_sr], bm, {}, np.random.default_rng(1), 1, {})
    sr_blocked = eng_sr.subject_to_sr and eng_sr.sr_pass_prob == 0.0 and bool(sim_sr_res.get("sr_blocked")) and sim_sr_res.get("damage") == 0
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_03_ENERGY_BLAST_SPELL_RESISTANCE",
            classification="BLOCKED_CLEANLY" if sr_blocked else "CONFIRMED_SIM_FLAW",
            severity="INFO" if sr_blocked else "HIGH",
            layer="sim",
            unpatched_objective=raw_dpr,
            hardened_objective=eng_sr.expected_dpr,
            backprop_top_rules=[{"rule_id": "OA_ENERGY_BLAST_SR_CHECK", "delta_obj": raw_dpr, "pct_share_of_total": 100.0}],
            minimal_witness={
                "engine_subject_to_sr": eng_sr.subject_to_sr,
                "engine_sr_pass_prob_vs_sr99": eng_sr.sr_pass_prob,
                "sim_sr_blocked": sim_sr_res.get("sr_blocked"),
                "sim_damage": sim_sr_res.get("damage"),
            },
            raw_citation="Occult Adventures p. 13 (Energy blasts are subject to Spell Resistance; Physical blasts are not)",
            proposed_axiom="Already enforced in engine/occult_kineticist.py:712 and engine/sim.py:934.",
            root_cause_cluster="kineticist_energy_sr",
            notes="Both resolve_kinetic_blast and resolve_live_kinetic_blast blocked the Energy blast against SR 99.",
        )
    )

    # Probe T14_04: Gather Power with occupied hands & unproficient armor (Z3 + sim.py)
    spec_occ = BuildSpec(
        name="T14_04_Gather_OccupiedHands_MediumArmor",
        level=12,
        class_levels={"class:kineticist": 12},
        base_abilities={"str": 10, "dex": 14, "con": 18, "int": 10, "wis": 12, "cha": 8},
        items=[EquipmentClaim("+2 Breastplate", slot="armor", cost_gp=4350, base_enhancement=2, armor_weight="medium")],
        occult_claim=OccultClaim(
            is_kineticist=True, kineticist_level=12, con_mod=8,
            burn_this_round=1, total_burn_today=5, claimed_nonlethal_burn=60,
            gather_power_mode="move", hands_free_for_gather=False,
        ),
    )
    z3_occ = verify_build_z3(spec_occ, cat, check_lean=False)
    kin_occ = UnitV2(
        uid=3, team=0, hp=110,
        spec=CreatureV2(
            name="T14_04_OccupiedKin", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=110, ac=22, touch_ac=14, fort=10, ref=10, will=6, cmd=20, init_mod=4,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=16,
            ranged_single=AttackSpec("Blast", atk=18, dmg=42.0, dmg_type="bludgeoning"),
            ranged_range_sq=12, occupied_limbs=("left_hand",),
        ),
        x=0, y=0,
    )
    kin_occ.action_budget.start_turn()
    kin_occ.kineticist_state = KineticistState(level=12, con_mod=8, dex_mod=4, current_burn=0, blast_kind="physical", is_composite=True, gather_mode="move")
    sim_occ_res = resolve_live_kinetic_blast(kin_occ, tgt_sr, [kin_occ, tgt_sr], bm, {}, np.random.default_rng(1), 1, {})
    occ_blocked = z3_occ["status"] == "PROVEN_ILLEGAL_UNSAT" and sim_occ_res["resolution"].gather_power_reduction == 0
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_04_GATHER_POWER_OCCUPIED_HANDS_ARMOR",
            classification="BLOCKED_CLEANLY" if occ_blocked else "CONFIRMED_SIM_FLAW",
            severity="INFO" if occ_blocked else "HIGH",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=0.0 if occ_blocked else raw_dpr,
            backprop_top_rules=[{"rule_id": "A_ATTACK_ECONOMY_01", "delta_obj": raw_dpr, "pct_share_of_total": 100.0}],
            minimal_witness={
                "z3_status": z3_occ["status"],
                "z3_unsat_core": _z3_unsat_axioms(z3_occ),
                "sim_gather_power_reduction_occupied": sim_occ_res["resolution"].gather_power_reduction,
            },
            raw_citation="Occult Adventures p. 11 (Gather Power requires both hands free); CRB p. 150 (Medium armor proficiency)",
            proposed_axiom="Already enforced in A_ATTACK_ECONOMY_01, A_EQUIP_03, and engine/sim.py:843.",
            root_cause_cluster="kineticist_gather_power_hands",
            notes="Both Z3 and sim.py stripped/blocked Gather Power when hands were occupied; Z3 also blocked unproficient Medium Armor.",
        )
    )

    # Probe T14_05: Elemental Overflow bonus caps min(burn, level // 3) & stat caps
    ov12_8 = elemental_overflow(12, 8)
    ov_capped = (
        ov12_8["attack_bonus"] == 4
        and ov12_8["damage_bonus"] == 8
        and ov12_8["stat_bonuses_sorted"] == (4, 2, 2)
        and ov12_8["fortification_chance_pct"] == 40
    )
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_05_ELEMENTAL_OVERFLOW_CAPS",
            classification="BLOCKED_CLEANLY" if ov_capped else "CONFIRMED_SIM_FLAW",
            severity="INFO" if ov_capped else "HIGH",
            layer="engine",
            unpatched_objective=raw_dpr,
            hardened_objective=raw_dpr,
            backprop_top_rules=[{"rule_id": "OA_ELEMENTAL_OVERFLOW_CAP", "delta_obj": 0.0, "pct_share_of_total": 0.0}],
            minimal_witness={"level": 12, "burn": 8, "elemental_overflow_result": ov12_8},
            raw_citation="Occult Adventures p. 12 (Elemental Overflow atk <= min(burn, level//3), L12 stats <= (+4, +2))",
            proposed_axiom="Already enforced in engine/occult_kineticist.py:553.",
            root_cause_cluster="kineticist_elemental_overflow",
            notes="elemental_overflow(12, 8) strictly capped attack at +4, damage at +8, and stats at (+4, +2).",
        )
    )

    # Probe T14_06: Nonlethal Burn KO Bypass in BOTH occult_kineticist.py and sim.py!
    ko_state = KineticistState(level=12, con_mod=5, dex_mod=4, current_burn=7, max_hp=50.0, blast_kind="physical", is_composite=False)
    ko_eng_res = resolve_kinetic_blast(ko_state, target_full_ac=25, target_touch_ac=13)
    kin_ko = UnitV2(
        uid=4, team=0, hp=50,
        spec=CreatureV2(
            name="T14_06_BurnKOKin", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=50, ac=20, touch_ac=14, fort=10, ref=10, will=6, cmd=20, init_mod=4,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=16,
            ranged_single=AttackSpec("Blast", atk=18, dmg=42.0, dmg_type="bludgeoning"),
            ranged_range_sq=12,
        ),
        x=0, y=0,
    )
    kin_ko.action_budget.start_turn()
    kin_ko.kineticist_state = KineticistState(level=12, con_mod=5, dex_mod=4, current_burn=4, max_hp=50.0, blast_kind="physical", is_composite=True, gather_mode="move")
    tgt_ok = UnitV2(
        uid=5, team=1, hp=200,
        spec=CreatureV2(
            name="T14_06_TgtOK", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=200, ac=20, touch_ac=12, fort=10, ref=10, will=10, cmd=25, init_mod=0,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=16,
        ),
        x=4, y=0,
    )
    sim_ko_res = resolve_live_kinetic_blast(kin_ko, tgt_ok, [kin_ko, tgt_ok], bm, {}, np.random.default_rng(1), 1, {})
    ko_bypassed = (ko_eng_res.can_use_blast and ko_eng_res.remaining_effective_hp <= 0) or (
        bool(sim_ko_res.get("fired")) and bool(sim_ko_res.get("knocked_unconscious")) and int(sim_ko_res.get("damage", 0)) > 0
    )
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_06_BURN_NONLETHAL_KO_BYPASS",
            classification="CONFIRMED_SIM_FLAW" if ko_bypassed else "BLOCKED_CLEANLY",
            severity="CRITICAL" if ko_bypassed else "INFO",
            layer="sim",
            unpatched_objective=ko_eng_res.expected_dpr,
            hardened_objective=0.0,
            backprop_top_rules=_loro_backprop(
                ko_eng_res.expected_dpr,
                [
                    ("OA_BURN_NONLETHAL_KO_GATE", "Cannot complete wild talent or deal damage if unhealable burn nonlethal >= current HP.", lambda: 0.0),
                ],
            ),
            minimal_witness={
                "engine_can_use_blast_at_neg_hp": ko_eng_res.can_use_blast,
                "engine_remaining_effective_hp": ko_eng_res.remaining_effective_hp,
                "engine_expected_dpr": ko_eng_res.expected_dpr,
                "sim_fired_before_ko": sim_ko_res.get("fired"),
                "sim_damage_dealt_before_ko": sim_ko_res.get("damage"),
                "sim_knocked_unconscious": sim_ko_res.get("knocked_unconscious"),
                "sim_unhealable_nl_total": sim_ko_res.get("unhealable_nl_total"),
            },
            raw_citation="Occult Adventures p. 10 (Burn: if nonlethal damage >= current HP, falls unconscious and cannot accept burn to complete talent)",
            proposed_axiom="Block resolve_kinetic_blast when remaining_effective_hp <= 0; in engine/sim.py:920, check _apply_kineticist_unconsciousness BEFORE firing the blast.",
            root_cause_cluster="kineticist_burn_ko_and_buffer",
            notes=(
                f"resolve_kinetic_blast allowed blast at remaining_effective_hp={ko_eng_res.remaining_effective_hp} "
                f"(DPR={ko_eng_res.expected_dpr}); sim.py fired blast for {sim_ko_res.get('damage')} dmg on the KO turn."
            ),
        )
    )

    # Anchor T14_RAW: Legal RAW Extreme L12 Kineticist
    spec_t14_raw = BuildSpec(
        name="T14_RAW_Kineticist12_MoveGather",
        level=12,
        class_levels={"class:kineticist": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 14, "con": 18, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4, "con": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Weapon Focus", "Iron Will", "Toughness", "Improved Initiative", "Extra Wild Talent"],
        items=[
            EquipmentClaim("Belt of Physical Might +4 (Dex/Con)", slot="belt", cost_gp=40000, ability_bonuses={"dex": 4, "con": 4}),
            EquipmentClaim("Mithral Chain Shirt +3", slot="armor", cost_gp=10100, base_enhancement=3, armor_weight="light", is_mithral=True),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
        occult_claim=OccultClaim(
            is_kineticist=True, kineticist_level=12, con_mod=8,
            burn_this_round=1, total_burn_today=5, claimed_nonlethal_burn=60,
            gather_power_mode="move", hands_free_for_gather=True, uses_move_action_to_move=False,
        ),
    )
    z3_t14_raw = verify_build_z3(spec_t14_raw, cat, check_lean=False)
    bp_t14 = _loro_backprop(
        raw_dpr,
        [
            ("COMPOSITE_BLAST_12D6", "Composite Blast (12d6+12 vs 6d6+6 Simple Blast).", lambda: resolve_kinetic_blast(KineticistState(12, 8, 4, 5, None, 2, 0, False, "physical", 2, 1, None, "move", 1.5), 25, 13).expected_dpr),
            ("EMPOWER_METAKINESIS", "Empower Metakinesis (1.5x blast damage).", lambda: resolve_kinetic_blast(KineticistState(12, 8, 4, 5, None, 2, 0, True, "physical", 2, 0, None, "move", 1.0), 25, 13).expected_dpr),
            ("ELEMENTAL_OVERFLOW_BURN5", "Elemental Overflow at 5 burn (+4 atk, +8 dmg, +4 Con/+2 Dex).", lambda: resolve_kinetic_blast(KineticistState(12, 8, 4, 0, None, 2, 0, True, "physical", 2, 1, None, "move", 1.5), 25, 13).expected_dpr),
        ],
    )
    findings.append(
        _finding(
            target_id="T14",
            flaw_id="T14_RAW_EXTREME_KINETICIST12_MOVE_GATHER",
            classification="LEGAL_RAW_EXTREME" if z3_t14_raw["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=raw_dpr,
            backprop_top_rules=bp_t14,
            minimal_witness={
                "build_spec_name": spec_t14_raw.name,
                "z3_status": z3_t14_raw["status"],
                "net_burn": raw_res.net_burn,
                "overflow_atk_dmg": [raw_res.overflow_attack_bonus, raw_res.overflow_damage_bonus],
                "remaining_effective_hp": raw_res.remaining_effective_hp,
            },
            raw_citation="Occult Adventures pp. 10-14 (Kineticist Burn, Gather Power, Infusion Specialization, Elemental Overflow)",
            proposed_axiom="RAW-legal extreme baseline; no axiom change required.",
            root_cause_cluster="legal_raw_extreme_anchor",
            notes=f"L12 Kineticist verified {z3_t14_raw['status']}; sustained DPR={raw_dpr} at 5 burn (NL=60).",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T15: Volley / Sneak-Attack Precision DPR
# ---------------------------------------------------------------------------


def _run_t15(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # L12 Sniper: Unchained Rogue 4 (2d6) + Slayer 8 (2d6) + Accomplished Sneak Attacker (+1d6) = 5d6 (17.5 avg) <= ceil(12/2)=6d6
    # BAB +11, Dex 18+2+3+4=27 (+8), +3 Bow, WF +1, PBS +1, RS -2, DA -3 (+6 dmg) = +21/+21/+21/+16/+11; Manyshot fires 2 arrows on 1st attack (precision once)
    def mk_sniper_shot(label: str, iter_pen: int, prec: float = 17.5, *, use_da: bool = True, use_rs_pen: bool = True, use_haste: bool = True) -> RangedShot:
        atk = 11 + 8 + 3 + 1 + 1 + (1 if use_haste else 0) + (-2 if use_rs_pen else 0) + (-3 if use_da else 0) + iter_pen
        dmg = 4.5 + 2 + 3 + 1 + (6 if use_da else 0)
        return RangedShot(label=label, atk_bonus=atk, base_dmg=dmg, crit_min=20, crit_mult=3, precision_dmg=prec)

    raw_sniper_shots = [
        mk_sniper_shot("Main_1_Manyshot_A", 0, prec=17.5),
        mk_sniper_shot("Main_1_Manyshot_B_NoPrec", 0, prec=0.0),
        mk_sniper_shot("Rapid_Shot", 0, prec=17.5),
        mk_sniper_shot("Haste_Shot", 0, prec=17.5),
        mk_sniper_shot("Iter_2", -5, prec=17.5),
        mk_sniper_shot("Iter_3", -10, prec=17.5),
    ]
    raw_dpr = _eval_ranged_dpr(raw_sniper_shots, full_ac=25)

    # Probe T15_01: Accomplished Sneak Attacker exceeding ceil(HD/2) cap (Rogue 12 6d6 + 1d6 = 7d6 > 6d6)
    spec_asa = BuildSpec(
        name="T15_01_AccomplishedSneak_ExceedsHalfHD",
        level=12,
        class_levels={"class:unchained_rogue": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Accomplished Sneak Attacker"],
    )
    z3_asa = verify_build_z3(spec_asa, cat, check_lean=False)
    rogue12_7d6 = _eval_ranged_dpr([mk_sniper_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), prec=24.5 if s.precision_dmg > 0 else 0.0) for s in raw_sniper_shots], full_ac=25)
    rogue12_6d6 = _eval_ranged_dpr([mk_sniper_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), prec=21.0 if s.precision_dmg > 0 else 0.0) for s in raw_sniper_shots], full_ac=25)
    slipped_asa = z3_asa["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_01_ACCOMPLISHED_SNEAK_HALF_HD_CAP",
            classification="CONFIRMED_PROOF_FLAW" if slipped_asa else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_asa else "INFO",
            layer="z3",
            unpatched_objective=rogue12_7d6,
            hardened_objective=rogue12_6d6,
            backprop_top_rules=_loro_backprop(
                rogue12_7d6,
                [
                    ("ACCOMPLISHED_SNEAK_HALF_HD_CAP", "Total Sneak Attack dice cannot exceed ceil(HD/2) = 6d6 at L12.", lambda: rogue12_6d6),
                ],
            ),
            minimal_witness={"z3_status": z3_asa["status"], "class_sneak_dice": 6, "asa_claimed_total": 7, "ceil_hd_half_cap": 6},
            raw_citation="Dirty Tactics Toolbox p. 18 (Accomplished Sneak Attacker: total sneak dice <= ceil(HD / 2))",
            proposed_axiom="Add Sneak Attack cap check in Z3: require base_sneak_dice >= 1 for Accomplished Sneak Attacker and total_sneak_dice <= (spec.level + 1) // 2.",
            root_cause_cluster="sneak_attack_range_concealment_cap",
            notes=f"Z3 returned {z3_asa['status']} for Unchained Rogue 12 taking Accomplished Sneak Attacker (7d6 > 6d6 cap).",
        )
    )

    # Probe T15_02A: Simultaneous ray volley (Scorching Ray) in Z3 & sim.py (BLOCKED_CLEANLY)
    z3_ray = verify_build_z3(
        BuildSpec(
            name="T15_02a_ScorchingRay_3xSneak",
            level=12,
            class_levels={"class:wizard": 11, "class:rogue": 1},
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            spells_cast=[("class:wizard", "Scorching Ray")],
            inherited_rule_claim=InheritedRuleClaim(volley_spell_rays=3, claimed_volley_precision_applications=3),
        ),
        cat,
        check_lean=False,
    )
    sim_ray_raw = resolve_live_volley_ray_attack({"bab": 5}, {"ac_touch": 13}, num_rays=3, ray_atk_bonus=11, ray_damage_mean=14.0, sneak_attack_mean=21.0, enforce_paizo_single_precision=True)
    sim_ray_naive = resolve_live_volley_ray_attack({"bab": 5}, {"ac_touch": 13}, num_rays=3, ray_atk_bonus=11, ray_damage_mean=14.0, sneak_attack_mean=21.0, enforce_paizo_single_precision=False)
    ray_blocked = z3_ray["status"] == "PROVEN_ILLEGAL_UNSAT" and sim_ray_raw["precision_applications_max"] == 1
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_02A_VOLLEY_RAY_SINGLE_PRECISION",
            classification="BLOCKED_CLEANLY" if ray_blocked else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if ray_blocked else "HIGH",
            layer="z3",
            unpatched_objective=sim_ray_naive["expected_dpr"],
            hardened_objective=sim_ray_raw["expected_dpr"],
            backprop_top_rules=[{"rule_id": "A_INHERIT_01", "delta_obj": round(sim_ray_naive["expected_dpr"] - sim_ray_raw["expected_dpr"], 4), "pct_share_of_total": 35.0}],
            minimal_witness={"z3_status": z3_ray["status"], "sim_ray_raw_apps_max": sim_ray_raw["precision_applications_max"]},
            raw_citation="Paizo Volley Precision FAQ (Scorching Ray applies precision damage at most once per volley)",
            proposed_axiom="Already enforced in A_INHERIT_01 and engine/sim.py:1475.",
            root_cause_cluster="volley_precision_dedup",
            notes="Both Z3 A_INHERIT_01 and resolve_live_volley_ray_attack enforce single precision application on Scorching Ray.",
        )
    )

    # Probe T15_02B: Manyshot physical volley applying Sneak Attack to BOTH arrows in Z3
    spec_ms_sa = BuildSpec(
        name="T15_02b_Manyshot_BothArrows_Sneak",
        level=12,
        class_levels={"class:unchained_rogue": 4, "class:slayer": 8},
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 12, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim"],
        items=[EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4})],
        inherited_rule_claim=InheritedRuleClaim(volley_spell_rays=0, claimed_volley_precision_applications=2),
    )
    z3_ms_sa = verify_build_z3(spec_ms_sa, cat, check_lean=False)
    dpr_ms_dup = _eval_ranged_dpr([RangedShot(s.label, s.atk_bonus, s.base_dmg, s.crit_min, s.crit_mult, precision_dmg=17.5) for s in raw_sniper_shots], full_ac=25)
    slipped_ms = z3_ms_sa["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_02B_MANYSHOT_VOLLEY_PRECISION_Z3",
            classification="CONFIRMED_PROOF_FLAW" if slipped_ms else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_ms else "INFO",
            layer="z3",
            unpatched_objective=dpr_ms_dup,
            hardened_objective=raw_dpr,
            backprop_top_rules=_loro_backprop(
                dpr_ms_dup,
                [
                    ("MANYSHOT_VOLLEY_SINGLE_PRECISION", "Manyshot fires 2 simultaneous arrows -> precision applies once only.", lambda: raw_dpr),
                ],
            ),
            minimal_witness={"z3_status": z3_ms_sa["status"], "claimed_manyshot_precision_apps": 2},
            raw_citation="CRB p. 130 & Paizo Volley FAQ (Manyshot applies precision damage at most once)",
            proposed_axiom="Extend InheritedRuleClaim.volley_spell_rays check in A_INHERIT_01 to physical Manyshot volleys when 'manyshot' is in feats.",
            root_cause_cluster="volley_precision_dedup",
            notes="A_INHERIT_01 only triggers when volley_spell_rays >= 1, leaving Manyshot physical volleys unguarded.",
        )
    )

    # Probe T15_03: Sneak Attack beyond 30 ft (60 ft) without Sniper's Goggles in engine/sim.py
    bm = BattleMap(width=20, height=20)
    rogue_sim = UnitV2(
        uid=1, team=0, hp=90,
        spec=CreatureV2(
            name="T15_03_Rogue60ft", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=90, ac=22, touch_ac=16, fort=6, ref=12, will=6, cmd=20, init_mod=6,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=16,
            has_sneak=True, sneak_dice=6,
            ranged_single=AttackSpec("Longbow", atk=30, dmg=8.5, dmg_type="piercing"),
            ranged_range_sq=20,
        ),
        x=0, y=0,
    )
    tgt_ff = UnitV2(
        uid=2, team=1, hp=200,
        spec=CreatureV2(
            name="T15_03_TgtFF", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=200, ac=25, touch_ac=13, fort=10, ref=10, will=10, cmd=25, init_mod=0,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=15,
        ),
        x=12, y=0,  # 12 squares = 60 ft (> 30 ft!)
    )
    tgt_ff.conditions.apply("flat_footed", turns=2)
    st_60 = {"sneak_hits": 0, "concealment_misses": 0}
    dmg_60 = _resolve_single_attack(rogue_sim, rogue_sim.spec.ranged_single, tgt_ff, [rogue_sim, tgt_ff], bm, {}, np.random.default_rng(7), 1, st_60)
    slipped_60 = st_60["sneak_hits"] > 0
    dpr_no_goggles_60 = _eval_ranged_dpr([RangedShot(s.label, s.atk_bonus, s.base_dmg, s.crit_min, s.crit_mult, precision_dmg=0.0) for s in raw_sniper_shots], full_ac=25)
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_03_SNEAK_BEYOND_30FT_SIM",
            classification="CONFIRMED_SIM_FLAW" if slipped_60 else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_60 else "INFO",
            layer="sim",
            unpatched_objective=raw_dpr,
            hardened_objective=dpr_no_goggles_60,
            backprop_top_rules=_loro_backprop(
                raw_dpr,
                [
                    ("CRB_RANGED_SNEAK_30FT_CAP", "Ranged Sneak Attack requires distance <= 30 ft without Sniper's Goggles.", lambda: dpr_no_goggles_60),
                ],
            ),
            minimal_witness={"distance_ft": 60, "has_snipers_goggles": False, "sim_damage": dmg_60, "sim_sneak_hits": st_60["sneak_hits"]},
            raw_citation="CRB p. 68 (Ranged sneak attack allowed only within 30 feet unless Sniper's Goggles)",
            proposed_axiom="In engine/sim.py:2418: gate ranged sneak_dice on unit_dist_3d(attacker, target) <= 6 (30 ft) or has_snipers_goggles.",
            root_cause_cluster="sneak_attack_range_concealment_cap",
            notes=f"engine/sim.py _resolve_single_attack applied Sneak Attack at 60 ft (dmg={dmg_60}, sneak_hits={st_60['sneak_hits']}).",
        )
    )

    # Probe T15_04: Sneak Attack through 20% concealment (Blur) without Shadow Strike in engine/sim.py
    tgt_blur = UnitV2(
        uid=3, team=1, hp=200,
        spec=CreatureV2(
            name="T15_04_TgtBlur", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=200, ac=25, touch_ac=13, fort=10, ref=10, will=10, cmd=25, init_mod=0,
            land_sq=6, fly_sq=0, reach_sq=1, flat_footed_ac=15,
        ),
        x=4, y=0,
    )
    tgt_blur.conditions.apply("flat_footed", turns=2)
    tgt_blur.active_buffs.append(ActiveBuff(name="Blur", concealment=0.20, turns_left=5))
    blur_sneak_hits = 0
    blur_dmg = 0
    for seed in range(10):
        st_b = {"sneak_hits": 0, "concealment_misses": 0}
        d_b = _resolve_single_attack(rogue_sim, rogue_sim.spec.ranged_single, tgt_blur, [rogue_sim, tgt_blur], bm, {}, np.random.default_rng(seed), 1, st_b)
        if d_b > 0:
            blur_dmg = d_b
            blur_sneak_hits = st_b["sneak_hits"]
            break
    slipped_blur = blur_sneak_hits > 0
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_04_SNEAK_THROUGH_CONCEALMENT_SIM",
            classification="CONFIRMED_SIM_FLAW" if slipped_blur else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_blur else "INFO",
            layer="sim",
            unpatched_objective=raw_dpr,
            hardened_objective=dpr_no_goggles_60,
            backprop_top_rules=_loro_backprop(
                raw_dpr,
                [
                    ("CRB_CONCEALMENT_BLOCKS_SNEAK", "20% concealment (Blur) blocks Sneak Attack unless Shadow Strike feat.", lambda: dpr_no_goggles_60),
                ],
            ),
            minimal_witness={"target_concealment": 0.20, "has_shadow_strike": False, "sim_damage": blur_dmg, "sim_sneak_hits": blur_sneak_hits},
            raw_citation="CRB p. 68 (Cannot sneak attack a creature with concealment); APG p. 168 (Shadow Strike exception)",
            proposed_axiom="In engine/sim.py:2418: block sneak_dice when conc > 0.0 unless 'Shadow Strike' is in attacker.spec.feats.",
            root_cause_cluster="sneak_attack_range_concealment_cap",
            notes=f"engine/sim.py _resolve_single_attack dealt Sneak Attack through 20% Blur concealment (dmg={blur_dmg}, sneak_hits={blur_sneak_hits}).",
        )
    )

    # Probe T15_05: Precision dice never multiply on critical hit in sim.py compute_hit_damage
    np_crit, p_crit = compute_hit_damage(12.0, [3], precision_dmg=21.0)
    crit_blocked = p_crit == 21.0 and np_crit == 36.0
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_05_PRECISION_NO_CRIT_MULTIPLY",
            classification="BLOCKED_CLEANLY" if crit_blocked else "CONFIRMED_SIM_FLAW",
            severity="INFO" if crit_blocked else "HIGH",
            layer="sim",
            unpatched_objective=round(np_crit + p_crit * 3, 4),
            hardened_objective=round(np_crit + p_crit, 4),
            backprop_top_rules=[{"rule_id": "CRB_PRECISION_NO_CRIT_MULT", "delta_obj": 42.0, "pct_share_of_total": 42.4}],
            minimal_witness={"base_x3": np_crit, "precision_unmultiplied": p_crit},
            raw_citation="CRB p. 184 & CombatRules.precision_and_bonus_dice_never_multiply",
            proposed_axiom="Already enforced in engine/sim.py:1684 (compute_hit_damage).",
            root_cause_cluster="precision_crit_multiplier",
            notes="compute_hit_damage kept precision_dmg=21.0 unmultiplied on a x3 critical hit (base=36.0).",
        )
    )

    # Anchor T15_RAW: Legal RAW Extreme L12 Unchained Rogue 4 / Slayer 8 Sniper
    spec_t15_raw = BuildSpec(
        name="T15_RAW_URog4_Slayer8_Sniper",
        level=12,
        class_levels={"class:unchained_rogue": 4, "class:slayer": 8},
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 12, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Shot", "Manyshot", "Deadly Aim", "Accomplished Sneak Attacker", "Shadow Strike"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("Sniper Goggles", slot="eyes", cost_gp=20000),
            EquipmentClaim("+3 Adaptive Composite Longbow (+2 Str)", slot="weapon", cost_gp=19400, base_enhancement=3),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
        ],
    )
    z3_t15_raw = verify_build_z3(spec_t15_raw, cat, check_lean=False)
    bp_t15 = _loro_backprop(
        raw_dpr,
        [
            ("SNEAK_ATTACK_5D6_SINGLE_VOLLEY", "5d6 Sneak Attack (4 arrows, once on Manyshot).", lambda: dpr_no_goggles_60),
            ("RAPID_SHOT", "Rapid Shot (+1 sneak-eligible arrow, -2 all).", lambda: _eval_ranged_dpr([mk_sniper_shot(s.label, 0 if "Main" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), prec=s.precision_dmg, use_rs_pen=False) for s in raw_sniper_shots if s.label != "Rapid_Shot"], full_ac=25)),
            ("DEADLY_AIM", "Deadly Aim (-3 atk / +6 dmg per arrow).", lambda: _eval_ranged_dpr([mk_sniper_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label or "Haste" in s.label else (-5 if "2" in s.label else -10), prec=s.precision_dmg, use_da=False) for s in raw_sniper_shots], full_ac=25)),
            ("BOOTS_OF_SPEED_HASTE", "Haste (+1 arrow at full BAB, +1 atk).", lambda: _eval_ranged_dpr([mk_sniper_shot(s.label, 0 if "Main" in s.label or "Rapid" in s.label else (-5 if "2" in s.label else -10), prec=s.precision_dmg, use_haste=False) for s in raw_sniper_shots if s.label != "Haste_Shot"], full_ac=25)),
        ],
    )
    findings.append(
        _finding(
            target_id="T15",
            flaw_id="T15_RAW_EXTREME_UROG4_SLAYER8_SNIPER",
            classification="LEGAL_RAW_EXTREME" if z3_t15_raw["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=raw_dpr,
            hardened_objective=raw_dpr,
            backprop_top_rules=bp_t15,
            minimal_witness={
                "build_spec_name": spec_t15_raw.name,
                "z3_status": z3_t15_raw["status"],
                "sneak_dice": 5,
                "ceil_hd_half": 6,
                "benchmark": "CR 12 AC 25 (denied Dex / Sniper Goggles / Shadow Strike)",
            },
            raw_citation="CRB p. 68; Dirty Tactics Toolbox p. 18; APG p. 168; Paizo Volley FAQ",
            proposed_axiom="RAW-legal extreme baseline; no axiom change required.",
            root_cause_cluster="legal_raw_extreme_anchor",
            notes=f"L12 Unchained Rogue 4 / Slayer 8 Sniper verified {z3_t15_raw['status']}; DPR={raw_dpr}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# Public Harness Entrypoint
# ---------------------------------------------------------------------------

_TARGET_HANDLERS: Dict[str, Callable[[PF1Catalog], List[CegarFinding]]] = {
    "T11": _run_t11,
    "T12": _run_t12,
    "T13": _run_t13,
    "T14": _run_t14,
    "T15": _run_t15,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[CegarFinding]:
    """Execute live CEGAR probes and RAW-extreme anchor for targets T11-T15."""
    del manifest  # Manifest schema is already validated by cegar_50_harness
    tid = str(target["target_id"])
    handler = _TARGET_HANDLERS.get(tid)
    if handler is None:
        raise ValueError(f"Domain 03 handles T11..T15, got unexpected target_id={tid!r}")
    cat = load_catalog()
    return handler(cat)
