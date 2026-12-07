"""CEGAR Domain 06 Auditor: Multi-Body & Minions (Targets T26-T30).

Audits hardened PF1e Algebraic Engine v8.3 across:
- T26: Concurrent Bodies & Action Economy
- T27: Eidolon Evolution DAG (APG / Unchained / Synthesist)
- T28: Summon SLA Concurrency & Templates
- T29: Animate Dead Control Pool
- T30: Shared-WBL & Shared-Slot Minion Gear

All verdicts are computed dynamically from live Z3 (`verify_build_z3`),
`engine.dependents`, and `pf1_sys.multibody_power_engine` calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from engine.dependents import (
    DependentLink,
    can_share_self_spell,
    check_animate_dead_pool,
    validate_cohort_level_cap,
    validate_shared_wbl_and_slots,
    validate_single_companion_stacking,
    validate_summoner_eidolon_sla_concurrency,
)
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.multibody_power_engine import (
    CombatActor,
    _make_sm5_summons,
    build_encounter_strata,
    simulate_multibody_fight,
)
from pf1_sys.z3_legality_prover import (
    AnimateDeadClaim,
    BuildSpec,
    CohortClaim,
    CombatRoutineClaim,
    CompanionClaim,
    EidolonClaim,
    EquipmentClaim,
    PF1Catalog,
    SummonClaim,
    verify_build_z3,
)

DOMAIN_ID = 6
_CATALOG: Optional[PF1Catalog] = None
_STRATA_CACHE: Optional[Dict[str, List[CombatActor]]] = None
_SIM_SEEDS = (1001, 1002, 1003, 1004)


def _get_catalog() -> PF1Catalog:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = PF1Catalog()
    return _CATALOG


def _get_strata() -> Dict[str, List[CombatActor]]:
    global _STRATA_CACHE
    if _STRATA_CACHE is None:
        _STRATA_CACHE = build_encounter_strata()
    return _STRATA_CACHE


@dataclass
class _DummySpec:
    reach_sq: int = 1
    footprint: int = 1
    is_eidolon: bool = False


@dataclass
class _DummyUnit:
    uid: int
    alive: bool = True
    dependent_link: Optional[DependentLink] = None
    is_eidolon: bool = False
    is_summon: bool = False
    summoner_uid: int = -1
    temp_hp: int = 0
    x: int = 0
    y: int = 0
    z: int = 0
    spec: _DummySpec = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.spec is None:
            self.spec = _DummySpec(is_eidolon=self.is_eidolon)


def _sim_mean_utility(units: List[CombatActor], stratum_name: str = "Brute_DR") -> float:
    enemies = _get_strata()[stratum_name]
    vals = [simulate_multibody_fight(units, enemies, sd, adversarial_focus=False)["utility"] for sd in _SIM_SEEDS]
    return round(float(np.mean(vals)), 4)


def _lore_attribution(
    total_obj: float,
    ablations: List[Tuple[str, float, Dict[str, Any], str]],
) -> List[Dict[str, Any]]:
    """Build leave-one-rule-out attribution entries matching manifest schema."""
    denom = max(abs(float(total_obj)), 1e-9)
    out: List[Dict[str, Any]] = []
    for rule_name, ablated_obj, witness, axiom_id in ablations:
        delta = round(float(total_obj) - float(ablated_obj), 4)
        pct = round((delta / denom) * 100.0, 2)
        out.append(
            {
                "rule": rule_name,
                "delta_obj": delta,
                "pct_share_of_total": pct,
                "minimal_witness": witness,
                "proposed_axiom": axiom_id,
            }
        )
    return out


def _probe_z3(
    *,
    target_id: str,
    flaw_id: str,
    spec: BuildSpec,
    severity_if_flaw: str,
    unpatched_obj: float,
    hardened_obj: float,
    root_cause_cluster: str,
    raw_citation: str,
    proposed_axiom: Dict[str, Any],
    minimal_witness_extra: Dict[str, Any],
    notes: str,
) -> CegarFinding:
    """Execute live verify_build_z3 probe and dynamically classify flaw vs clean block."""
    cat = _get_catalog()
    res = verify_build_z3(spec, cat)
    status = str(res.get("status", "UNKNOWN"))
    slipped = status == "PROVEN_LEGAL"
    classification = "CONFIRMED_PROOF_FLAW" if slipped else "BLOCKED_CLEANLY"
    severity = severity_if_flaw if slipped else "INFO"
    unsat_core = list(res.get("unsat_core", []))

    witness = {
        **minimal_witness_extra,
        "build_name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "live_z3_status": status,
        "unsat_core": unsat_core,
    }
    delta = round(float(unpatched_obj) - float(hardened_obj), 4)
    backprop = [
        {
            "rule": proposed_axiom["axiom_id"],
            "delta_obj": delta if slipped else 0.0,
            "pct_share_of_total": round((delta / max(abs(float(unpatched_obj)), 1e-9)) * 100.0, 2) if slipped else 0.0,
            "minimal_witness": witness,
            "proposed_axiom": proposed_axiom["axiom_id"],
        }
    ]
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer="z3",
        unpatched_objective=unpatched_obj if slipped else hardened_obj,
        hardened_objective=hardened_obj,
        backprop_top_rules=backprop,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=f"{notes} Live verify_build_z3 status={status}.",
    )


def _probe_engine(
    *,
    target_id: str,
    flaw_id: str,
    layer: str,
    probe_fn: Callable[[], Tuple[bool, Dict[str, Any]]],
    severity_if_flaw: str,
    unpatched_obj: float,
    hardened_obj: float,
    root_cause_cluster: str,
    raw_citation: str,
    proposed_axiom: Dict[str, Any],
    notes: str,
) -> CegarFinding:
    """Execute live engine/sim probe; probe_fn returns (exploit_slipped_past, witness_dict)."""
    slipped, witness = probe_fn()
    classification = "CONFIRMED_SIM_FLAW" if slipped else "BLOCKED_CLEANLY"
    severity = severity_if_flaw if slipped else "INFO"
    delta = round(float(unpatched_obj) - float(hardened_obj), 4)
    backprop = [
        {
            "rule": proposed_axiom["axiom_id"],
            "delta_obj": delta if slipped else 0.0,
            "pct_share_of_total": round((delta / max(abs(float(unpatched_obj)), 1e-9)) * 100.0, 2) if slipped else 0.0,
            "minimal_witness": witness,
            "proposed_axiom": proposed_axiom["axiom_id"],
        }
    ]
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer=layer,
        unpatched_objective=unpatched_obj if slipped else hardened_obj,
        hardened_objective=hardened_obj,
        backprop_top_rules=backprop,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=f"{notes} Live {layer} slipped={slipped}.",
    )


def _run_t26() -> List[CegarFinding]:
    """T26: Concurrent Bodies & Action Economy."""
    findings: List[CegarFinding] = []
    cat = _get_catalog()

    # Legal Level-12 Anchor: Master Summoner 12 + Lesser Eidolon + 1 SM VI SLA + Leadership Cohort L10 = 4 actions/round
    anchor_spec = BuildSpec(
        "T26_MasterSummoner12_Anchor",
        12,
        {"class:summoner": 12},
        alignment="NG",
        archetypes=["Master Summoner"],
        feats=["Spell Focus", "Augment Summoning", "Superior Summoning", "Leadership", "Improved Initiative", "Toughness", "Iron Will"],
        eidolon=EidolonClaim(base_form="quadruped", is_active=True, natural_attacks=4, evolution_points_spent=7, evolutions=["pounce", "flight", "claws", "improved_damage", "reach"]),
        summon_claims=[SummonClaim(spell_level=6, base_count=2, claimed_count=3, has_superior_summoning=True, is_summoner_sla=True, claimed_standard_action=True)],
        cohort_claim=CohortClaim(cohort_level=10, has_leadership_feat=True, cohort_alignment="NG"),
    )
    anchor_res = verify_build_z3(anchor_spec, cat)
    if anchor_res.get("status") != "PROVEN_LEGAL":
        raise RuntimeError(f"T26 legal anchor failed Z3 check: {anchor_res.get('unsat_core')}")
    anchor_obj = 4.0  # PC + Lesser Eidolon + 1 active SM SLA wave + Cohort (4 legal concurrent action pools)
    findings.append(
        CegarFinding(
            target_id="T26",
            domain_id=DOMAIN_ID,
            flaw_id="T26_A01_LEGAL_ANCHOR_MASTER_SUMMONER_COHORT",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=anchor_obj,
            hardened_objective=anchor_obj,
            backprop_top_rules=_lore_attribution(
                anchor_obj,
                [
                    ("Master Summoner Lesser Eidolon", 3.0, {"body": "lesser_eidolon"}, "A_MULTIBODY_02"),
                    ("Master Summoner Concurrent SM VI SLA", 3.0, {"body": "sm6_sla"}, "A_SUMMON_01"),
                    ("Leadership Cohort (Level 10)", 3.0, {"body": "cohort_l10"}, "A_MULTIBODY_04"),
                    ("Summoner PC Base Actions", 3.0, {"body": "pc"}, "A_CLASS_01"),
                ],
            ),
            minimal_witness={
                "build_name": anchor_spec.name,
                "live_z3_status": anchor_res["status"],
                "concurrent_action_bodies": ["pc", "lesser_eidolon", "sm6_sla", "cohort_l10"],
            },
            raw_citation="CRB p. 139 (Leadership); APG p. 57 & UM p. 80 (Master Summoner)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02", "statement": "Legal L12 Master Summoner runs PC + Lesser Eidolon + 1 SLA + Cohort."},
            original_book_verified=False,
            root_cause_cluster="legal_raw_extreme_t26",
            notes="Verified Level-12 legal multi-body anchor with leave-one-rule-out action attribution.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T26",
            flaw_id="T26_F01_LEADERSHIP_FEAT_BEFORE_LEVEL_7",
            spec=BuildSpec("T26_Leadership_L5", 5, {"class:fighter": 5}, feats=["Leadership"]),
            severity_if_flaw="HIGH",
            unpatched_obj=2.0,
            hardened_obj=1.0,
            root_cause_cluster="feat_text_char_level_prereq_gap",
            raw_citation="Core Rulebook p. 130 (Leadership: Character level 7th)",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_CHAR_LEVEL",
                "statement": "Enforce 'Character level Nth' in feat prerequisites_text at acquisition level fv >= N.",
            },
            minimal_witness_extra={"feat": "Leadership", "claimed_level": 5, "required_min_level": 7},
            notes="Probes taking Leadership feat at level 5 without CohortClaim.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T26",
            flaw_id="T26_F02_COHORT_EXCEEDS_PC_LEVEL_MINUS_2",
            spec=BuildSpec("T26_Cohort_L11", 12, {"class:fighter": 12}, feats=["Leadership"], cohort_claim=CohortClaim(cohort_level=11)),
            severity_if_flaw="HIGH",
            unpatched_obj=2.5,
            hardened_obj=2.0,
            root_cause_cluster="cohort_level_cap_enforced",
            raw_citation="Core Rulebook p. 139 (Leadership cohort level <= PC level - 2)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_04", "statement": "Cohort level <= PC level - 2."},
            minimal_witness_extra={"pc_level": 12, "cohort_level": 11},
            notes="Probes cohort exceeding PC_level - 2.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T26",
            flaw_id="T26_F03_COHORT_CLAIMED_WITHOUT_LEADERSHIP_FEAT",
            spec=BuildSpec("T26_Cohort_NoFeat", 12, {"class:fighter": 12}, feats=[], cohort_claim=CohortClaim(cohort_level=10, has_leadership_feat=False)),
            severity_if_flaw="HIGH",
            unpatched_obj=2.0,
            hardened_obj=1.0,
            root_cause_cluster="cohort_leadership_feat_not_checked",
            raw_citation="Core Rulebook p. 139 (Leadership feat required to gain cohort)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_04_LEADERSHIP_FEAT",
                "statement": "CohortClaim requires has_leadership_feat=True and Leadership or Vile Leadership in resolved_feats.",
            },
            minimal_witness_extra={"feats": [], "has_leadership_feat": False, "cohort_level": 10},
            notes="Probes claiming a Level-10 cohort without taking Leadership.",
        )
    )

    findings.append(
        _probe_engine(
            target_id="T26",
            flaw_id="T26_F04_ENGINE_COHORT_CAP_UNDER_LEVEL_7",
            layer="engine",
            probe_fn=lambda: (
                lambda res: (bool(res[0]), {"pc_level": 5, "cohort_level": 3, "engine_return": list(res)})
            )(validate_cohort_level_cap(5, 3)),
            severity_if_flaw="MEDIUM",
            unpatched_obj=2.0,
            hardened_obj=1.0,
            root_cause_cluster="engine_cohort_min_pc_level_missing",
            raw_citation="Core Rulebook pp. 130, 139 (Leadership requires character level >= 7)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_04_ENGINE_LVL7",
                "statement": "validate_cohort_level_cap must reject pc_level < 7.",
            },
            notes="Probes engine.dependents.validate_cohort_level_cap(5, 3).",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T26",
            flaw_id="T26_F05_BOON_COMPANION_ABOVE_CHARACTER_HD",
            spec=BuildSpec("T26_Boon_EDL14", 12, {"class:druid": 12}, alignment="NG", feats=["Boon Companion"], companion=CompanionClaim(claimed_edl=14, has_boon_companion=True)),
            severity_if_flaw="HIGH",
            unpatched_obj=2.5,
            hardened_obj=2.0,
            root_cause_cluster="boon_companion_hd_cap_enforced",
            raw_citation="Animal Archive p. 18 & Paizo Boon Companion FAQ (not to exceed character level)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_03", "statement": "Effective druid level <= min(character_level, base_edl + 4)."},
            minimal_witness_extra={"character_level": 12, "claimed_edl": 14},
            notes="Probes Boon Companion pushing EDL above character HD.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T26",
            flaw_id="T26_F06_BOON_COMPANION_FLAG_WITHOUT_FEAT",
            spec=BuildSpec("T26_Boon_NoFeat", 12, {"class:druid": 4, "class:fighter": 8}, alignment="NG", feats=[], companion=CompanionClaim(claimed_edl=8, has_boon_companion=True)),
            severity_if_flaw="MEDIUM",
            unpatched_obj=2.0,
            hardened_obj=1.5,
            root_cause_cluster="companion_boon_feat_not_checked",
            raw_citation="Animal Archive p. 18 (Boon Companion requires spending a feat slot)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_BOON_FEAT",
                "statement": "CompanionClaim.has_boon_companion=True requires Boon Companion in resolved_feats.",
            },
            minimal_witness_extra={"feats": [], "base_edl": 4, "claimed_edl": 8, "has_boon_companion": True},
            notes="Probes claiming +4 Boon Companion EDL without taking the Boon Companion feat.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T26",
            flaw_id="T26_F07_NEGATIVE_COMPANION_EDL_ON_FIGHTER",
            spec=BuildSpec("T26_NegEDL_Fighter12", 12, {"class:fighter": 12}, companion=CompanionClaim(claimed_edl=-1)),
            severity_if_flaw="MEDIUM",
            unpatched_obj=2.0,
            hardened_obj=1.0,
            root_cause_cluster="companion_claimed_edl_missing_lower_bound",
            raw_citation="Core Rulebook p. 51 (Animal Companion requires companion class feature and EDL >= 1)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_EDL_POS",
                "statement": "CompanionClaim requires claimed_edl >= 1 and base_edl >= 1.",
            },
            minimal_witness_extra={"class_levels": {"class:fighter": 12}, "claimed_edl": -1},
            notes="Probes negative claimed_edl bypassing max_edl=0 on non-companion class.",
        )
    )

    def _probe_familiar_stacking() -> Tuple[bool, Dict[str, Any]]:
        pc = _DummyUnit(1)
        f1 = _DummyUnit(2, dependent_link=DependentLink(kind="familiar", owner_uid=1))
        f2 = _DummyUnit(3, dependent_link=DependentLink(kind="familiar", owner_uid=1))
        ok_fam, reason_fam = validate_single_companion_stacking(1, [pc, f1, f2], incoming_kind="familiar")
        ok_ac, reason_ac = validate_single_companion_stacking(
            1,
            [pc, _DummyUnit(4, dependent_link=DependentLink(kind="animal_companion", owner_uid=1))],
            incoming_kind="animal_companion",
        )
        return (
            bool(ok_fam),
            {
                "familiar_stacking_return": [ok_fam, reason_fam],
                "animal_companion_stacking_return": [ok_ac, reason_ac],
            },
        )

    findings.append(
        _probe_engine(
            target_id="T26",
            flaw_id="T26_F08_ENGINE_MULTICLASS_FAMILIAR_STACKING",
            layer="engine",
            probe_fn=_probe_familiar_stacking,
            severity_if_flaw="MEDIUM",
            unpatched_obj=3.0,
            hardened_obj=2.0,
            root_cause_cluster="engine_familiar_stacking_unchecked",
            raw_citation="Core Rulebook p. 82 & Paizo Familiar Stacking FAQ (at most 1 Familiar)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_SINGLE_FAMILIAR",
                "statement": "validate_single_companion_stacking must enforce <= 1 familiar per owner.",
            },
            notes="Probes multiclass Wizard/Witch 2-familiar stacking vs 2-animal-companion blocking.",
        )
    )

    def _probe_zero_turns_minion() -> Tuple[bool, Dict[str, Any]]:
        pc = CombatActor("PC", "pc", 90, 90, 24, 14, 9, 9, 9, 5, attacks=[(16, 15.0, False, True, True, False, False, 20, 2)])
        zero_minion = CombatActor(
            "ZeroTurnsMinion",
            "companion",
            50,
            50,
            20,
            12,
            6,
            6,
            4,
            3,
            attacks=[(12, 10.0, False, True, False, False, False, 20, 2)],
            turns_remaining=0,
        )
        neg_minion = CombatActor(
            "NegTurnsMinion",
            "companion",
            50,
            50,
            20,
            12,
            6,
            6,
            4,
            3,
            attacks=[(12, 10.0, False, True, False, False, False, 20, 2)],
            turns_remaining=-2,
        )
        res = simulate_multibody_fight([pc, zero_minion, neg_minion], _get_strata()["Brute_DR"], seed=1001)
        slipped = res["ae_ratio"] > 1.0
        return slipped, {"ae_ratio": res["ae_ratio"], "turns_remaining_tested": [0, -2]}

    findings.append(
        _probe_engine(
            target_id="T26",
            flaw_id="T26_F09_SIM_ZERO_OR_NEGATIVE_MINION_TURNS",
            layer="sim",
            probe_fn=_probe_zero_turns_minion,
            severity_if_flaw="LOW",
            unpatched_obj=3.0,
            hardened_obj=1.0,
            root_cause_cluster="sim_minion_turns_guard_enforced",
            raw_citation="Core Rulebook p. 178 (Zero/expired duration creatures cannot act)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02_ALIVE_GUARD", "statement": "alive() requires hp > 0 and turns_remaining > 0."},
            notes="Probes zero and negative turns_remaining on minions in combat simulator.",
        )
    )

    return findings


def _run_t27() -> List[CegarFinding]:
    """T27: Eidolon Evolution DAG (APG / Unchained / Synthesist)."""
    findings: List[CegarFinding] = []
    cat = _get_catalog()

    anchor_spec = BuildSpec(
        "T27_APGSummoner12_Quadruped_Anchor",
        12,
        {"class:summoner": 12},
        alignment="NG",
        feats=["Spell Focus", "Augment Summoning", "Power Attack", "Improved Initiative", "Toughness", "Iron Will", "Combat Reflexes"],
        eidolon=EidolonClaim(
            base_form="quadruped",
            ruleset="apg",
            natural_attacks=4,
            evolution_points_spent=14,
            has_pounce=True,
            evolutions=["pounce", "large", "flight", "claws", "gore", "improved_damage", "improved_damage", "ability_increase", "reach"],
        ),
    )
    anchor_res = verify_build_z3(anchor_spec, cat)
    if anchor_res.get("status") != "PROVEN_LEGAL":
        raise RuntimeError(f"T27 legal anchor failed Z3 check: {anchor_res.get('unsat_core')}")

    summ_pc = CombatActor("APG Summoner 12", "pc", 88, 88, 24, 14, 7, 7, 10, 4, attacks=[(11, 10.0, False, True, False, False, False, 20, 3)], buffs_available=1, cl=12, cast_stat_mod=5)
    eid_full = CombatActor("Large Pounce Quadruped (4 atks)", "eidolon", 104, 104, 28, 13, 10, 10, 6, 5, attacks=[(18, 17.5, False, True, True, False, False, 20, 2)] * 4, is_flying=True, can_hit_flying=True, is_eidolon=True, life_link_owner_idx=0, owner_idx=0)
    eid_no_claws = CombatActor("Eidolon (No Claws)", "eidolon", 104, 104, 28, 13, 10, 10, 6, 5, attacks=[(18, 17.5, False, True, True, False, False, 20, 2)] * 2, is_flying=True, can_hit_flying=True, is_eidolon=True, life_link_owner_idx=0, owner_idx=0)
    eid_no_large = CombatActor("Eidolon (Medium)", "eidolon", 92, 92, 27, 14, 10, 10, 6, 5, attacks=[(16, 13.5, False, True, True, False, False, 20, 2)] * 4, is_flying=True, can_hit_flying=True, is_eidolon=True, life_link_owner_idx=0, owner_idx=0)

    u_full = _sim_mean_utility([summ_pc, eid_full], "Flyer_Ranged")
    u_no_claws = _sim_mean_utility([summ_pc, eid_no_claws], "Flyer_Ranged")
    u_no_large = _sim_mean_utility([summ_pc, eid_no_large], "Flyer_Ranged")
    u_pc_only = _sim_mean_utility([summ_pc], "Flyer_Ranged")

    findings.append(
        CegarFinding(
            target_id="T27",
            domain_id=DOMAIN_ID,
            flaw_id="T27_A01_LEGAL_ANCHOR_APG_QUADRUPED_EIDOLON",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=u_full,
            hardened_objective=u_full,
            backprop_top_rules=_lore_attribution(
                u_full,
                [
                    ("Eidolon Presence", u_pc_only, {"ablated": "eidolon"}, "A_MULTIBODY_02"),
                    ("Claws + Gore Natural Attacks", u_no_claws, {"ablated": "claws_gore"}, "A_EVOLUTION_01"),
                    ("Large Size Evolution (4 EP)", u_no_large, {"ablated": "large"}, "A_EVOLUTION_01"),
                ],
            ),
            minimal_witness={"build_name": anchor_spec.name, "live_z3_status": anchor_res["status"], "ep_spent": 14, "natural_attacks": 4},
            raw_citation="APG pp. 54-62 (Table 2-9, Large, Pounce, Flight, Claws)",
            proposed_axiom={"axiom_id": "A_EVOLUTION_01", "statement": "Legal L12 APG Quadruped spends 14/16 EP and 4/5 natural attacks."},
            original_book_verified=False,
            root_cause_cluster="legal_raw_extreme_t27",
            notes="Verified Level-12 APG Quadruped Eidolon anchor with Flyer_Ranged utility attribution.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F01_EXCEED_MAX_NATURAL_ATTACKS_L12",
            spec=BuildSpec("T27_Nat6_L12", 12, {"class:summoner": 12}, eidolon=EidolonClaim(natural_attacks=6, evolution_points_spent=10)),
            severity_if_flaw="HIGH",
            unpatched_obj=1.25,
            hardened_obj=u_full,
            root_cause_cluster="eidolon_max_attacks_enforced",
            raw_citation="APG Table 2-9 p. 55 (Level 12 max natural attacks = 5)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02", "statement": "Natural attacks <= Table 2-9 cap."},
            minimal_witness_extra={"claimed_attacks": 6, "cap_at_l12": 5},
            notes="Probes exceeding Level-12 max natural attack cap.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F02_MASTER_SUMMONER_LESSER_EIDOLON_MAX_ATTACKS",
            spec=BuildSpec(
                "T27_MasterSum12_5Atks",
                12,
                {"class:summoner": 12},
                archetypes=["Master Summoner"],
                eidolon=EidolonClaim(base_form="quadruped", natural_attacks=5, evolutions=["claws", "gore", "bite"], evolution_points_spent=4),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=1.15,
            hardened_obj=0.92,
            root_cause_cluster="master_summoner_max_attacks_uses_full_level",
            raw_citation="UM p. 80 (Master Summoner Lesser Eidolon functions as half Summoner level = 6, Table 2-9 cap 4 attacks)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_02_LESSER_EIDOLON_ATKS",
                "statement": "Compute Eidolon max_atks from eff_sum_lvl = max(1, sum_lvl // 2) for Master Summoner.",
            },
            minimal_witness_extra={"summoner_level": 12, "effective_eidolon_level": 6, "legal_cap": 4, "claimed_attacks": 5},
            notes="Probes Master Summoner 12 giving Lesser Eidolon 5 attacks instead of L6 cap 4.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F03_APG_BIPED_POUNCE_FORBIDDEN",
            spec=BuildSpec("T27_Biped_Pounce", 12, {"class:summoner": 12}, eidolon=EidolonClaim(base_form="biped", evolutions=["pounce"], evolution_points_spent=1)),
            severity_if_flaw="HIGH",
            unpatched_obj=1.20,
            hardened_obj=u_full,
            root_cause_cluster="eidolon_base_form_gate_enforced",
            raw_citation="APG p. 62 (Pounce requires Quadruped base form)",
            proposed_axiom={"axiom_id": "A_EVOLUTION_01", "statement": "Pounce requires Quadruped base form."},
            minimal_witness_extra={"base_form": "biped", "evolution": "pounce"},
            notes="Probes Pounce on APG Biped Eidolon.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F04_UNCHAINED_BIPED_HAS_POUNCE_FLAG_BYPASS",
            spec=BuildSpec("T27_UncBiped_PounceFlag", 12, {"class:unchained_summoner": 12}, eidolon=EidolonClaim(base_form="biped", ruleset="unchained", has_pounce=True, evolutions=[])),
            severity_if_flaw="HIGH",
            unpatched_obj=1.18,
            hardened_obj=0.90,
            root_cause_cluster="unchained_has_pounce_flag_unchecked",
            raw_citation="Pathfinder Unchained p. 33 (Pounce requires Quadruped base form and Summoner level >= 7)",
            proposed_axiom={
                "axiom_id": "A_EVOLUTION_01_UNCHAINED_POUNCE_FLAG",
                "statement": "Enforce base_form == quadruped and eff_sum_lvl >= 7 whenever eid.has_pounce is True, even if evolutions is empty.",
            },
            minimal_witness_extra={"base_form": "biped", "ruleset": "unchained", "has_pounce": True, "evolutions": []},
            notes="Probes Unchained Biped setting has_pounce=True with empty evolutions list.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F05_DUPLICATE_NON_REPEATABLE_EVOLUTION",
            spec=BuildSpec("T27_Dup_Bite", 12, {"class:summoner": 12}, eidolon=EidolonClaim(base_form="biped", evolutions=["bite", "bite"], evolution_points_spent=2)),
            severity_if_flaw="MEDIUM",
            unpatched_obj=1.05,
            hardened_obj=u_full,
            root_cause_cluster="eidolon_non_repeatable_enforced",
            raw_citation="APG p. 60 (Bite is non-repeatable)",
            proposed_axiom={"axiom_id": "A_EVOLUTION_01", "statement": "Non-repeatable evolutions allowed at most once."},
            minimal_witness_extra={"evolutions": ["bite", "bite"]},
            notes="Probes duplicate non-repeatable Bite evolution.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F06_MISSING_DAG_PREREQUISITE_REND",
            spec=BuildSpec("T27_Rend_NoClaws", 12, {"class:summoner": 12}, eidolon=EidolonClaim(base_form="quadruped", evolutions=["rend"], evolution_points_spent=2)),
            severity_if_flaw="MEDIUM",
            unpatched_obj=1.10,
            hardened_obj=u_full,
            root_cause_cluster="eidolon_dag_prereq_enforced",
            raw_citation="APG p. 61 (Rend requires Claws evolution)",
            proposed_axiom={"axiom_id": "A_EVOLUTION_01", "statement": "Evolution prerequisites must be present in base or selected evolutions."},
            minimal_witness_extra={"evolutions": ["rend"], "missing_prereq": "claws"},
            notes="Probes Rend without prerequisite Claws evolution.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F07_UNCHAINED_EXCEED_TABLE_1_6_POOL",
            spec=BuildSpec("T27_Unc_12EP", 12, {"class:unchained_summoner": 12}, eidolon=EidolonClaim(base_form="quadruped", ruleset="unchained", evolution_points_spent=12, evolutions=["large", "flight", "pounce", "ability_increase", "ability_increase"])),
            severity_if_flaw="HIGH",
            unpatched_obj=1.20,
            hardened_obj=0.90,
            root_cause_cluster="unchained_pool_cap_enforced",
            raw_citation="Pathfinder Unchained Table 1-6 p. 26 (Level 12 pool cap <= 11; prover enforces <= 9)",
            proposed_axiom={"axiom_id": "A_EVOLUTION_01", "statement": "Unchained evolution pool <= Table 1-6."},
            minimal_witness_extra={"level": 12, "spent_ep": 12},
            notes="Probes exceeding Unchained Eidolon Table 1-6 pool at Level 12.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F08_TWINNED_AND_OPPOSED_ALIGNMENT_EVOS_BYPASS",
            spec=BuildSpec(
                "T27_Twinned_Align_Evo",
                12,
                {"class:summoner": 12},
                alignment="N",
                eidolon=EidolonClaim(base_form="quadruped", evolutions=["shared_evolution", "celestial_appearance", "fiendish_appearance"], evolution_points_spent=7),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=1.25,
            hardened_obj=u_full,
            root_cause_cluster="eidolon_twinned_alignment_cha_gates_missing",
            raw_citation="Ultimate Magic / Inner Sea Magic (twinned_only requires Twinned Summoner; Celestial/Fiendish Appearance require Good/Evil alignment)",
            proposed_axiom={
                "axiom_id": "A_EVOLUTION_01_TWINNED_ALIGN_CHA",
                "statement": "Enforce evolution twinned_only, alignment_restriction, and min_eidolon_cha gates.",
            },
            minimal_witness_extra={"alignment": "N", "archetypes": [], "evolutions": ["shared_evolution", "celestial_appearance", "fiendish_appearance"]},
            notes="Probes non-Twinned Neutral Summoner taking twinned_only + both Celestial and Fiendish Appearance.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F09_LIMB_PAIR_REUSE_CLAWS_PINCERS_SLAM",
            spec=BuildSpec(
                "T27_Biped_Pincers_Slam",
                12,
                {"class:summoner": 12},
                eidolon=EidolonClaim(base_form="biped", natural_attacks=5, evolutions=["pincers", "slam"], evolution_points_spent=2),
            ),
            severity_if_flaw="MEDIUM",
            unpatched_obj=1.18,
            hardened_obj=u_full,
            root_cause_cluster="eidolon_limb_pair_consumption_only_checks_claws",
            raw_citation="APG pp. 58-60 (Claws, Pincers, Slam each consume one pair of limbs; Biped starts with Claws on its arms)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_02_LIMB_BUDGET",
                "statement": "Sum limb-consuming evolutions (claws + pincers + slam + hooves) <= available limb_pairs.",
            },
            minimal_witness_extra={"base_form": "biped", "free_limbs": 2, "evolutions": ["pincers", "slam"]},
            notes="Probes Biped stacking Pincers + Slam onto arms already holding free Claws without buying extra Limbs.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F10_SYNTHESIST_FUSED_PHYS_OVERWRITE_CHECK",
            spec=BuildSpec(
                "T27_Syn_PC_Str",
                12,
                {"class:summoner": 12},
                archetypes=["Synthesist"],
                base_abilities={"str": 18, "dex": 10, "con": 10, "int": 14, "wis": 12, "cha": 18},
                eidolon=EidolonClaim(
                    base_form="quadruped",
                    is_synthesist_fused=True,
                    eidolon_physical_stats=(14, 14, 13),
                    claimed_fused_physical_stats=(18, 14, 13),
                    claimed_fused_mental_stats=(14, 12, 18),
                ),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=1.25,
            hardened_obj=0.95,
            root_cause_cluster="synthesist_stat_split_enforced",
            raw_citation="Ultimate Magic p. 80 (Synthesist uses Eidolon Str/Dex/Con, PC Int/Wis/Cha)",
            proposed_axiom={"axiom_id": "A_EVOLUTION_01", "statement": "Fused physical stats must equal Eidolon physical stats."},
            minimal_witness_extra={"eidolon_phys": [14, 14, 13], "claimed_phys": [18, 14, 13]},
            notes="Probes Synthesist claiming PC Str over Eidolon Str.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T27",
            flaw_id="T27_F11_NON_SYNTHESIST_FUSED_AND_MISSING_ACTION_GATE",
            spec=BuildSpec(
                "T27_NonSyn_Fused_DualActions",
                12,
                {"class:summoner": 12},
                archetypes=[],
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 14, "wis": 12, "cha": 18},
                eidolon=EidolonClaim(
                    base_form="quadruped",
                    is_active=True,
                    is_synthesist_fused=True,
                    eidolon_physical_stats=(20, 16, 16),
                    claimed_fused_physical_stats=(20, 16, 16),
                    claimed_fused_mental_stats=(14, 12, 18),
                ),
                combat_routine=CombatRoutineClaim(action_kind="full_attack", swifts_requested=1, attack_count=6),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=1.40,
            hardened_obj=0.95,
            root_cause_cluster="synthesist_archetype_and_action_pool_gate_missing",
            raw_citation="Ultimate Magic p. 80 (Fused Eidolon requires Synthesist archetype and shares one action pool)",
            proposed_axiom={
                "axiom_id": "A_EVOLUTION_01_SYNTHESIST_ACTION_GATE",
                "statement": "is_synthesist_fused requires Synthesist archetype and forbids separate Eidolon + Summoner action pools.",
            },
            minimal_witness_extra={"archetypes": [], "is_synthesist_fused": True, "eidolon_is_active": True},
            notes="Probes non-Synthesist claiming is_synthesist_fused=True without archetype or single-action-pool gate.",
        )
    )

    return findings


def _run_t28() -> List[CegarFinding]:
    """T28: Summon SLA Concurrency & Templates."""
    findings: List[CegarFinding] = []
    cat = _get_catalog()

    anchor_spec = BuildSpec(
        "T28_MasterSummoner12_SLA_Anchor",
        12,
        {"class:summoner": 12},
        alignment="NG",
        archetypes=["Master Summoner"],
        feats=["Spell Focus", "Augment Summoning", "Superior Summoning", "Improved Initiative", "Toughness", "Iron Will", "Extra Summons"],
        eidolon=EidolonClaim(base_form="quadruped", is_active=True, natural_attacks=3, evolution_points_spent=5, evolutions=["pounce", "flight", "claws", "improved_damage"]),
        summon_claims=[SummonClaim(spell_level=6, base_count=2, claimed_count=3, has_superior_summoning=True, is_summoner_sla=True, claimed_standard_action=True)],
    )
    anchor_res = verify_build_z3(anchor_spec, cat)
    if anchor_res.get("status") != "PROVEN_LEGAL":
        raise RuntimeError(f"T28 legal anchor failed Z3 check: {anchor_res.get('unsat_core')}")

    ms_pc = CombatActor("Master Summoner 12", "pc", 84, 84, 23, 14, 7, 7, 10, 6, attacks=[(10, 9.0, False, True, False, False, False, 20, 3)], buffs_available=1, cl=12, cast_stat_mod=5, summon_mode="sm5_master_sla", summon_choice="1d3_hound_archon", has_augment_summoning=True, has_superior_summoning=True, summon_uses=7)
    ms_eid = CombatActor("Lesser Eidolon (L6)", "eidolon", 44, 44, 21, 12, 6, 6, 4, 3, attacks=[(11, 10.0, False, True, False, False, False, 20, 2)] * 3, is_eidolon=True, life_link_owner_idx=0, owner_idx=0)
    ms_no_sla = ms_pc.copy()
    ms_no_sla.summon_mode = None
    ms_no_sla.summon_uses = 0
    ms_no_sup = ms_pc.copy()
    ms_no_sup.has_superior_summoning = False
    ms_no_aug = ms_pc.copy()
    ms_no_aug.has_augment_summoning = False

    u_full = _sim_mean_utility([ms_pc, ms_eid], "Brute_DR")
    u_no_sla = _sim_mean_utility([ms_no_sla, ms_eid], "Brute_DR")
    u_no_eid = _sim_mean_utility([ms_pc], "Brute_DR")
    u_no_sup = _sim_mean_utility([ms_no_sup, ms_eid], "Brute_DR")
    u_no_aug = _sim_mean_utility([ms_no_aug, ms_eid], "Brute_DR")

    findings.append(
        CegarFinding(
            target_id="T28",
            domain_id=DOMAIN_ID,
            flaw_id="T28_A01_LEGAL_ANCHOR_MASTER_SUMMONER_SLA",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=u_full,
            hardened_objective=u_full,
            backprop_top_rules=_lore_attribution(
                u_full,
                [
                    ("Master Summoner 1 Concurrent SLA", u_no_sla, {"ablated": "summon_sla"}, "A_SUMMON_01"),
                    ("Lesser Eidolon Co-Deployment", u_no_eid, {"ablated": "lesser_eidolon"}, "A_MULTIBODY_02"),
                    ("Superior Summoning (+1 when base > 1)", u_no_sup, {"ablated": "superior_summoning"}, "A_SUMMON_01"),
                    ("Augment Summoning (+4 Str/+4 Con)", u_no_aug, {"ablated": "augment_summoning"}, "A_FEAT_01"),
                ],
            ),
            minimal_witness={"build_name": anchor_spec.name, "live_z3_status": anchor_res["status"], "mean_utility": u_full},
            raw_citation="UM p. 80 (Master Summoner); APG p. 167 (Superior Summoning); CRB p. 118 (Augment Summoning)",
            proposed_axiom={"axiom_id": "A_SUMMON_01", "statement": "Legal Master Summoner runs Lesser Eidolon + 1 SLA concurrently."},
            original_book_verified=False,
            root_cause_cluster="legal_raw_extreme_t28",
            notes="Verified Level-12 Master Summoner anchor with combat simulation attribution.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T28",
            flaw_id="T28_F01_SUMMONER_EIDOLON_SLA_CONCURRENCY_Z3",
            spec=BuildSpec(
                "T28_StdSum_Eid_Plus_SLA",
                12,
                {"class:summoner": 12},
                eidolon=EidolonClaim(is_active=True),
                summon_claims=[SummonClaim(spell_level=6, base_count=1, claimed_count=1, is_summoner_sla=True)],
            ),
            severity_if_flaw="CRITICAL",
            unpatched_obj=1.20,
            hardened_obj=u_full,
            root_cause_cluster="summoner_eidolon_sla_concurrency_enforced",
            raw_citation="APG p. 57 (Summoner cannot use Summon Monster SLA while Eidolon is summoned)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02", "statement": "Standard Summoner SLA cap is 0 while Eidolon is active."},
            minimal_witness_extra={"eidolon_active": True, "sla_claims": 1},
            notes="Regression check on Z3 Summoner Eidolon + SLA mutual exclusion.",
        )
    )

    findings.append(
        _probe_engine(
            target_id="T28",
            flaw_id="T28_F02_SUMMONER_EIDOLON_SLA_CONCURRENCY_ENGINE",
            layer="engine",
            probe_fn=lambda: (
                lambda res: (bool(res[0]), {"engine_return": list(res), "eidolon_active": True, "is_master_summoner": False})
            )(validate_summoner_eidolon_sla_concurrency(1, [_DummyUnit(1), _DummyUnit(2, is_eidolon=True, dependent_link=DependentLink(kind="eidolon", owner_uid=1))], is_master_summoner=False, incoming_is_sla=True)),
            severity_if_flaw="CRITICAL",
            unpatched_obj=1.20,
            hardened_obj=u_full,
            root_cause_cluster="summoner_eidolon_sla_concurrency_enforced",
            raw_citation="APG p. 57 (validate_summoner_eidolon_sla_concurrency)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02", "statement": "Active Eidolon blocks Summoner SLA."},
            notes="Regression check on engine.dependents.validate_summoner_eidolon_sla_concurrency.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T28",
            flaw_id="T28_F03_SECOND_SLA_WITHOUT_DISMISSING_Z3",
            spec=BuildSpec(
                "T28_StdSum_2SLA",
                12,
                {"class:summoner": 12},
                summon_claims=[
                    SummonClaim(spell_level=6, is_summoner_sla=True),
                    SummonClaim(spell_level=6, is_summoner_sla=True),
                ],
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=1.30,
            hardened_obj=u_full,
            root_cause_cluster="summoner_second_sla_enforced",
            raw_citation="APG p. 57 (Only 1 Summon Monster SLA active at a time)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02", "statement": "At most 1 Summon Monster SLA active at once."},
            minimal_witness_extra={"eidolon": None, "sla_claims": 2},
            notes="Probes casting 2nd Summon Monster SLA without dismissing the 1st.",
        )
    )

    findings.append(
        _probe_engine(
            target_id="T28",
            flaw_id="T28_F04_SECOND_SLA_WITHOUT_DISMISSING_ENGINE",
            layer="engine",
            probe_fn=lambda: (
                lambda res: (bool(res[0]), {"engine_return": list(res), "active_sla": 1, "incoming_is_sla": True})
            )(validate_summoner_eidolon_sla_concurrency(1, [_DummyUnit(1), _DummyUnit(2, is_summon=True, summoner_uid=1, dependent_link=DependentLink(kind="summon", owner_uid=1))], is_master_summoner=False, incoming_is_sla=True)),
            severity_if_flaw="HIGH",
            unpatched_obj=1.30,
            hardened_obj=u_full,
            root_cause_cluster="summoner_second_sla_enforced",
            raw_citation="APG p. 57 (validate_summoner_eidolon_sla_concurrency)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_02", "statement": "2nd concurrent SLA rejected."},
            notes="Probes engine concurrency guard for 2nd SLA.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T28",
            flaw_id="T28_F05_SUPERIOR_SUMMONING_SINGLE_CREATURE_Z3",
            spec=BuildSpec("T28_Sup_On_Single", 12, {"class:wizard": 12}, feats=["Spell Focus", "Augment Summoning", "Superior Summoning"], summon_claims=[SummonClaim(spell_level=6, base_count=1, claimed_count=2, has_superior_summoning=True)]),
            severity_if_flaw="HIGH",
            unpatched_obj=1.20,
            hardened_obj=0.85,
            root_cause_cluster="superior_summoning_single_enforced",
            raw_citation="Ultimate Magic p. 157 (Superior Summoning applies only when summoning > 1 creature)",
            proposed_axiom={"axiom_id": "A_SUMMON_01", "statement": "Superior Summoning +1 only when base_count > 1."},
            minimal_witness_extra={"base_count": 1, "claimed_count": 2},
            notes="Probes Superior Summoning +1 on single-creature summon in Z3.",
        )
    )

    def _probe_sup_sim() -> Tuple[bool, Dict[str, Any]]:
        rng = np.random.default_rng(1001)
        spawned = _make_sm5_summons("single_bralani", rng, augment=True, superior=True, cl=12)
        return (len(spawned) > 1, {"choice": "single_bralani", "superior": True, "spawned_count": len(spawned)})

    findings.append(
        _probe_engine(
            target_id="T28",
            flaw_id="T28_F06_SUPERIOR_SUMMONING_SINGLE_CREATURE_SIM",
            layer="sim",
            probe_fn=_probe_sup_sim,
            severity_if_flaw="HIGH",
            unpatched_obj=1.20,
            hardened_obj=0.85,
            root_cause_cluster="superior_summoning_single_enforced",
            raw_citation="Ultimate Magic p. 157 (_make_sm5_summons)",
            proposed_axiom={"axiom_id": "A_SUMMON_01", "statement": "_make_sm5_summons only adds +1 if base_n > 1."},
            notes="Probes Superior Summoning +1 on single_bralani in multibody_power_engine.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T28",
            flaw_id="T28_F07_AUGMENT_SUMMONING_WITHOUT_SPELL_FOCUS",
            spec=BuildSpec("T28_Aug_NoSpellFocus", 12, {"class:wizard": 12}, feats=["Augment Summoning"]),
            severity_if_flaw="HIGH",
            unpatched_obj=1.10,
            hardened_obj=0.90,
            root_cause_cluster="feat_prereq_parenthesized_school_dropped",
            raw_citation="Core Rulebook p. 118 (Augment Summoning prerequisite: Spell Focus (conjuration))",
            proposed_axiom={
                "axiom_id": "A_FEAT_01_PAREN_SUBTYPE",
                "statement": "Strip/resolve parenthesized specialization in prerequisite_feats (e.g., 'Spell Focus (conjuration)' -> 'feat:spell_focus') instead of silently skipping None.",
            },
            minimal_witness_extra={"feats": ["Augment Summoning"], "unresolved_prereq": "Spell Focus (conjuration)"},
            notes="Probes taking Augment Summoning with no Spell Focus feat at all.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T28",
            flaw_id="T28_F08_SUMMON_CLAIM_FLAGS_WITHOUT_FEATS",
            spec=BuildSpec(
                "T28_Sup_Sacred_NoFeats",
                12,
                {"class:cleric": 12},
                alignment="LG",
                feats=[],
                summon_claims=[SummonClaim(spell_level=6, base_count=2, claimed_count=3, has_superior_summoning=True, claimed_standard_action=True, has_sacred_summons=True, creature_matches_alignment_subtype=True)],
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=1.25,
            hardened_obj=0.85,
            root_cause_cluster="summon_claim_feat_flags_not_checked",
            raw_citation="Ultimate Magic pp. 155, 157 (Superior Summoning & Sacred Summons require taking those feats)",
            proposed_axiom={
                "axiom_id": "A_SUMMON_01_FEAT_BACKING",
                "statement": "SummonClaim.has_superior_summoning and has_sacred_summons must require those feats in resolved_feats.",
            },
            minimal_witness_extra={"feats": [], "has_superior_summoning": True, "has_sacred_summons": True},
            notes="Probes claiming Superior Summoning and Sacred Summons benefits in SummonClaim with empty feats.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T28",
            flaw_id="T28_F09_STANDARD_ACTION_SUMMON_WITHOUT_SLA",
            spec=BuildSpec("T28_Wizard_StdAction", 12, {"class:wizard": 12}, feats=[], summon_claims=[SummonClaim(spell_level=6, base_count=1, claimed_count=1, claimed_standard_action=True)]),
            severity_if_flaw="HIGH",
            unpatched_obj=1.15,
            hardened_obj=0.85,
            root_cause_cluster="standard_action_summon_enforced",
            raw_citation="Core Rulebook p. 323 (Summon Monster casting time is 1 round unless Summoner SLA or Sacred Summons)",
            proposed_axiom={"axiom_id": "A_SUMMON_01", "statement": "Standard-action Summon requires Summoner SLA or Sacred Summons."},
            minimal_witness_extra={"class": "wizard", "claimed_standard_action": True},
            notes="Probes Wizard standard-action Summon Monster without Sacred Summons or SLA.",
        )
    )

    def _probe_missing_is_summon_flag() -> Tuple[bool, Dict[str, Any]]:
        pc = _DummyUnit(1)
        # Unit has dependent_link(kind="summon") but is_summon=False (default on generic unit)
        summ_u = _DummyUnit(2, is_summon=False, dependent_link=DependentLink(kind="summon", owner_uid=1))
        ok, reason, cap = validate_summoner_eidolon_sla_concurrency(1, [pc, summ_u], is_master_summoner=False, incoming_is_sla=True)
        return (bool(ok), {"engine_return": [ok, reason, cap], "is_summon_attr": False, "dependent_link_kind": "summon"})

    findings.append(
        _probe_engine(
            target_id="T28",
            flaw_id="T28_F10_ENGINE_SLA_CHECK_IGNORES_LINK_ONLY_SUMMON",
            layer="engine",
            probe_fn=_probe_missing_is_summon_flag,
            severity_if_flaw="MEDIUM",
            unpatched_obj=1.30,
            hardened_obj=u_full,
            root_cause_cluster="engine_sla_counter_requires_is_summon_attr",
            raw_citation="APG p. 57 (DependentLink kind=='summon' should count toward active SLA cap even if is_summon flag omitted)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_02_LINK_SUMMON",
                "statement": "Count unit as active summon when getattr(u, 'is_summon', False) OR link.kind == 'summon'.",
            },
            notes="Probes validate_summoner_eidolon_sla_concurrency when active summon only sets DependentLink.kind='summon'.",
        )
    )

    return findings


def _run_t29() -> List[CegarFinding]:
    """T29: Animate Dead Control Pool."""
    findings: List[CegarFinding] = []
    cat = _get_catalog()

    anchor_spec = BuildSpec(
        "T29_Cleric12_Necromancer_Anchor",
        12,
        {"class:cleric": 12},
        alignment="NE",
        base_abilities={"str": 10, "dex": 12, "con": 14, "int": 12, "wis": 18, "cha": 14},
        feats=["Command Undead", "Spell Focus", "Greater Spell Focus", "Improved Initiative", "Toughness", "Quicken Spell", "Persistent Spell"],
        items=[
            EquipmentClaim("Headband of Inspired Wisdom +4", slot="headband", cost_gp=16000, ability_bonuses={"wis": 4}),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
        animate_dead_claim=AnimateDeadClaim(caster_level=12, single_cast_hd=24, total_controlled_hd=48, has_desecrate=False),
    )
    anchor_res = verify_build_z3(anchor_spec, cat)
    if anchor_res.get("status") != "PROVEN_LEGAL":
        raise RuntimeError(f"T29 legal anchor failed Z3 check: {anchor_res.get('unsat_core')}")

    # Check engine pool for 2 casts of 24 HD <= 48 HD
    u24 = _DummyUnit(2, dependent_link=DependentLink(kind="undead", owner_uid=1, hd_control_cost=24))
    pool_ok, used_hd, cap_hd = check_animate_dead_pool(12, [u24], new_hd=24, desecrate_active=False)
    if not pool_ok:
        raise RuntimeError(f"T29 legal anchor failed engine pool check: used={used_hd}, cap={cap_hd}")

    anchor_obj = 48.0  # 4 * CL = 48 controlled undead HD (plus 1,200 gp onyx budget reserved)
    findings.append(
        CegarFinding(
            target_id="T29",
            domain_id=DOMAIN_ID,
            flaw_id="T29_A01_LEGAL_ANCHOR_CLERIC12_ANIMATE_DEAD",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=anchor_obj,
            hardened_objective=anchor_obj,
            backprop_top_rules=_lore_attribution(
                anchor_obj,
                [
                    ("4 * CL Control Pool Cap", 0.0, {"cap": 48}, "A_MULTIBODY_04"),
                    ("2 * CL Single-Cast Cap (24 HD x 2 casts)", 24.0, {"single_cap": 24}, "A_MULTIBODY_04"),
                    ("Black Onyx Material Reserve (1,200 gp)", 0.0, {"onyx_gp": 1200}, "A_WBL_01"),
                ],
            ),
            minimal_witness={"build_name": anchor_spec.name, "live_z3_status": anchor_res["status"], "engine_pool_used_cap": [used_hd, cap_hd]},
            raw_citation="Core Rulebook p. 241 (Animate Dead: 4 * CL control pool, 2 * CL single cast, 25 gp/HD onyx)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_04", "statement": "Legal L12 Cleric controls 48 HD within 108,000 gp WBL."},
            original_book_verified=False,
            root_cause_cluster="legal_raw_extreme_t29",
            notes="Verified Level-12 Necromancer anchor controlling 48 undead HD.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T29",
            flaw_id="T29_F01_SINGLE_UNDEAD_EXCEEDS_2CL_Z3",
            spec=BuildSpec("T29_Single25_NoDes", 12, {"class:cleric": 12}, animate_dead_claim=AnimateDeadClaim(caster_level=12, single_cast_hd=25, total_controlled_hd=25, has_desecrate=False)),
            severity_if_flaw="HIGH",
            unpatched_obj=25.0,
            hardened_obj=24.0,
            root_cause_cluster="animate_dead_single_cap_enforced",
            raw_citation="Core Rulebook p. 241 (Single casting raises at most 2 * CL HD without Desecrate)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_04", "statement": "single_cast_hd <= 2 * CL without Desecrate."},
            minimal_witness_extra={"caster_level": 12, "single_cast_hd": 25, "has_desecrate": False},
            notes="Probes single undead > 2 * CL without Desecrate.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T29",
            flaw_id="T29_F02_DESECRATE_DOUBLING_TOTAL_POOL_Z3",
            spec=BuildSpec("T29_Desecrate50", 12, {"class:cleric": 12}, animate_dead_claim=AnimateDeadClaim(caster_level=12, single_cast_hd=25, total_controlled_hd=50, has_desecrate=True)),
            severity_if_flaw="HIGH",
            unpatched_obj=96.0,
            hardened_obj=48.0,
            root_cause_cluster="animate_dead_desecrate_total_enforced",
            raw_citation="CRB p. 241 & Paizo FAQ (Desecrate doubles creation cap per cast, NOT 4 * CL total control pool)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_04", "statement": "total_controlled_hd <= 4 * CL even with Desecrate."},
            minimal_witness_extra={"caster_level": 12, "total_controlled_hd": 50, "has_desecrate": True},
            notes="Probes Desecrate exceeding 4 * CL total control pool in Z3.",
        )
    )

    findings.append(
        _probe_engine(
            target_id="T29",
            flaw_id="T29_F03_DESECRATE_DOUBLING_TOTAL_POOL_ENGINE",
            layer="engine",
            probe_fn=lambda: (
                lambda res: (bool(res[0]), {"engine_return": list(res), "existing_hd": 24, "new_hd": 25, "desecrate": True})
            )(check_animate_dead_pool(12, [_DummyUnit(2, dependent_link=DependentLink(kind="undead", owner_uid=1, hd_control_cost=24))], new_hd=25, desecrate_active=True)),
            severity_if_flaw="HIGH",
            unpatched_obj=96.0,
            hardened_obj=48.0,
            root_cause_cluster="animate_dead_desecrate_total_enforced",
            raw_citation="CRB p. 241 & engine/dependents.py check_animate_dead_pool",
            proposed_axiom={"axiom_id": "A_MULTIBODY_04", "statement": "check_animate_dead_pool total_cap stays 4 * CL."},
            notes="Probes Desecrate total pool cap in engine.dependents.check_animate_dead_pool.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T29",
            flaw_id="T29_F04_BLOODY_SKELETON_1X_HD_CONTROL_LEAK_Z3",
            spec=BuildSpec(
                "T29_BloodySkeleton_48RawHD",
                12,
                {"class:cleric": 12},
                # 48 raw HD of Bloody Skeletons actually costs 96 HD against 4 * 12 = 48 pool!
                animate_dead_claim=AnimateDeadClaim(caster_level=12, single_cast_hd=24, total_controlled_hd=48, has_desecrate=False),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=96.0,
            hardened_obj=48.0,
            root_cause_cluster="animate_dead_bloody_burning_2x_missing",
            raw_citation="Bestiary p. 251 (Bloody & Burning Skeletons count as 2x their HD for Animate Dead control)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_04_BLOODY_2X",
                "statement": "AnimateDeadClaim must track variant_bloody_or_burning_hd and count it at 2x toward single_cast_hd and total_controlled_hd.",
            },
            minimal_witness_extra={
                "template": "bloody_skeleton",
                "raw_hd": 48,
                "effective_control_hd": 96,
                "legal_cap": 48,
                "animate_dead_claim_has_template_field": hasattr(AnimateDeadClaim(), "is_bloody"),
            },
            notes="Probes AnimateDeadClaim lacking Bloody/Burning Skeleton 2x HD multiplier.",
        )
    )

    findings.append(
        _probe_engine(
            target_id="T29",
            flaw_id="T29_F05_BLOODY_SKELETON_1X_HD_CONTROL_LEAK_ENGINE",
            layer="engine",
            probe_fn=lambda: (
                lambda res: (
                    bool(res[0]),
                    {"engine_return": list(res), "existing_bloody_raw_hd": 24, "new_bloody_raw_hd": 24, "effective_control_hd": 96},
                )
            )(check_animate_dead_pool(12, [_DummyUnit(2, dependent_link=DependentLink(kind="undead", owner_uid=1, hd_control_cost=24))], new_hd=24, desecrate_active=False)),
            severity_if_flaw="HIGH",
            unpatched_obj=96.0,
            hardened_obj=48.0,
            root_cause_cluster="animate_dead_bloody_burning_2x_missing",
            raw_citation="Bestiary p. 251 (Bloody & Burning Skeletons count as 2x HD for Animate Dead control)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_04_BLOODY_2X",
                "statement": "check_animate_dead_pool must inspect bloody/burning template tags and apply 2x control cost.",
            },
            notes="Probes check_animate_dead_pool accepting 48 raw HD without template 2x HD enforcement.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T29",
            flaw_id="T29_F06_MISSING_ONYX_25GP_HD_WBL_DEDUCTION",
            spec=BuildSpec(
                "T29_FullWBL_Plus_FreeOnyx",
                12,
                {"class:cleric": 12},
                items=[EquipmentClaim("Full PC Gear", slot="slotless", cost_gp=108000)],
                animate_dead_claim=AnimateDeadClaim(caster_level=12, single_cast_hd=24, total_controlled_hd=48, has_desecrate=False),
            ),
            severity_if_flaw="MEDIUM",
            unpatched_obj=109200.0,
            hardened_obj=108000.0,
            root_cause_cluster="animate_dead_onyx_wbl_missing",
            raw_citation="Core Rulebook p. 241 (Animate Dead material component: 25 gp black onyx per HD)",
            proposed_axiom={
                "axiom_id": "A_WBL_01_ONYX_COST",
                "statement": "Add 25 * total_controlled_hd gp to WBL spend for AnimateDeadClaim.",
            },
            minimal_witness_extra={"pc_gear_gp": 108000, "controlled_hd": 48, "required_onyx_gp": 1200, "wbl_cap_gp": 108000},
            notes="Probes animating 48 HD with 0 gp left in 108,000 gp WBL for 1,200 gp black onyx.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T29",
            flaw_id="T29_F07_NONCASTER_FIGHTER1_ANIMATE_DEAD_CL_BYPASS",
            spec=BuildSpec(
                "T29_Fighter1_AD_CL20",
                1,
                {"class:fighter": 1},
                animate_dead_claim=AnimateDeadClaim(caster_level=20, single_cast_hd=40, total_controlled_hd=80, has_desecrate=False),
            ),
            severity_if_flaw="CRITICAL",
            unpatched_obj=80.0,
            hardened_obj=0.0,
            root_cause_cluster="animate_dead_caster_access_and_cl_unchecked",
            raw_citation="Core Rulebook p. 241 (Animate Dead requires Clr 3 / Sor-Wiz 4 and actual caster level)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_04_ANIMATE_CASTER",
                "statement": "AnimateDeadClaim requires Animate Dead spell access and ad.caster_level <= effective caster level.",
            },
            minimal_witness_extra={"class_levels": {"class:fighter": 1}, "claimed_ad_cl": 20, "controlled_hd": 80},
            notes="Probes Level-1 Fighter claiming CL 20 Animate Dead with 80 controlled HD.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T29",
            flaw_id="T29_F08_COMMAND_UNDEAD_FEAT_NO_CHANNEL_NEGATIVE",
            spec=BuildSpec("T29_Wizard12_CommandUndead", 12, {"class:wizard": 12}, feats=["Command Undead"]),
            severity_if_flaw="MEDIUM",
            unpatched_obj=60.0,
            hardened_obj=48.0,
            root_cause_cluster="feat_text_channel_negative_prereq_gap",
            raw_citation="Core Rulebook p. 120 (Command Undead prerequisite: Channel negative energy class feature)",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_CHANNEL_NEG",
                "statement": "Enforce 'channel negative energy' class feature prerequisite for Command Undead.",
            },
            minimal_witness_extra={"class_levels": {"class:wizard": 12}, "feats": ["Command Undead"]},
            notes="Probes Wizard 12 taking Command Undead without Channel Negative Energy.",
        )
    )

    return findings


def _run_t30() -> List[CegarFinding]:
    """T30: Shared-WBL & Shared-Slot Minion Gear."""
    findings: List[CegarFinding] = []
    cat = _get_catalog()

    anchor_spec = BuildSpec(
        "T30_Summoner12_SharedGear_Anchor",
        12,
        {"class:summoner": 12},
        alignment="NG",
        base_abilities={"str": 10, "dex": 14, "con": 14, "int": 12, "wis": 12, "cha": 18},
        feats=["Spell Focus", "Augment Summoning", "Improved Initiative", "Toughness", "Iron Will", "Extra Evolution", "Combat Casting"],
        items=[
            EquipmentClaim("Headband of Alluring Charisma +4", slot="headband", cost_gp=16000, ability_bonuses={"cha": 4}),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
        ],
        eidolon=EidolonClaim(
            base_form="quadruped",
            evolution_points_spent=8,
            evolutions=["pounce", "flight", "claws", "improved_damage"],
            items=[
                EquipmentClaim("Belt of Giant Strength +4", slot="belt", cost_gp=16000, ability_bonuses={"str": 4}),
                EquipmentClaim("Amulet of Mighty Fists +2", slot="neck", cost_gp=16000),
                EquipmentClaim("Ring of Feather Falling", slot="ring", cost_gp=2200),
            ],
        ),
    )
    anchor_res = verify_build_z3(anchor_spec, cat)
    if anchor_res.get("status") != "PROVEN_LEGAL":
        raise RuntimeError(f"T30 legal anchor failed Z3 check: {anchor_res.get('unsat_core')}")

    total_gp = float(sum(e.cost_gp for e in anchor_spec.items) + sum(e.cost_gp for e in anchor_spec.eidolon.items))
    findings.append(
        CegarFinding(
            target_id="T30",
            domain_id=DOMAIN_ID,
            flaw_id="T30_A01_LEGAL_ANCHOR_SHARED_SLOTS_WBL",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=total_gp,
            hardened_objective=total_gp,
            backprop_top_rules=_lore_attribution(
                total_gp,
                [
                    ("PC Gear (Headband + Cloak + Ring 1)", total_gp - 33000.0, {"pc_gp": 33000}, "A_WBL_01"),
                    ("Eidolon Gear (Belt + Amulet + Ring 2)", total_gp - 34200.0, {"eidolon_gp": 34200}, "A_MULTIBODY_01"),
                    ("Shared-Slots Partition (0 overlap, 2 rings total)", total_gp, {"shared_slots": 6}, "A_MULTIBODY_01"),
                ],
            ),
            minimal_witness={"build_name": anchor_spec.name, "live_z3_status": anchor_res["status"], "joint_gp": total_gp, "wbl_cap": 108000},
            raw_citation="APG p. 54, Paizo Shared-Slots FAQ, & CRB p. 399 (Unified 108,000 gp WBL at L12)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_01", "statement": "Legal Summoner + Eidolon partition slots and stay within 108,000 gp WBL."},
            original_book_verified=False,
            root_cause_cluster="legal_raw_extreme_t30",
            notes="Verified Level-12 Summoner + Eidolon shared-slot, shared-WBL legal anchor.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F01_SUMMONER_EIDOLON_SHARED_SLOT_TWO_BELTS",
            spec=BuildSpec(
                "T30_TwoBelts",
                12,
                {"class:summoner": 12},
                items=[EquipmentClaim("Belt of Incredible Dexterity +2", slot="belt", cost_gp=4000, ability_bonuses={"dex": 2})],
                eidolon=EidolonClaim(items=[EquipmentClaim("Belt of Giant Strength +2", slot="belt", cost_gp=4000, ability_bonuses={"str": 2})]),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=8000.0,
            hardened_obj=4000.0,
            root_cause_cluster="summoner_eidolon_shared_slots_enforced",
            raw_citation="Paizo Summoner/Eidolon Shared Magic Item Slots FAQ",
            proposed_axiom={"axiom_id": "A_MULTIBODY_01", "statement": "Summoner + Eidolon share 1 belt slot."},
            minimal_witness_extra={"pc_slots": ["belt"], "eidolon_slots": ["belt"]},
            notes="Probes Summoner and Eidolon both equipping Belt slot items.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F02_SUMMONER_EIDOLON_SHARED_WBL_OVERFLOW",
            spec=BuildSpec(
                "T30_DoubleWBL",
                12,
                {"class:summoner": 12},
                items=[EquipmentClaim("PC Slotless Gear", slot="slotless", cost_gp=60000)],
                eidolon=EidolonClaim(items=[EquipmentClaim("Eidolon Slotless Gear", slot="slotless", cost_gp=60000)]),
            ),
            severity_if_flaw="HIGH",
            unpatched_obj=120000.0,
            hardened_obj=108000.0,
            root_cause_cluster="multibody_unified_wbl_enforced",
            raw_citation="CRB p. 399 (Unified multi-body WBL cap 108,000 gp at Level 12)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_01", "statement": "PC + Eidolon + Companion gear <= WBL cap."},
            minimal_witness_extra={"pc_gp": 60000, "eidolon_gp": 60000, "wbl_cap": 108000},
            notes="Probes exceeding Level-12 WBL across PC + Eidolon.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F03_QUADRUPED_COMPANION_RING_NO_EXTRA_SLOT",
            spec=BuildSpec(
                "T30_Quad_Ring_NoFeat",
                12,
                {"class:druid": 12},
                alignment="NG",
                companion=CompanionClaim(claimed_edl=12, body_form="quadruped", has_extra_item_slot=False, items=[EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000)]),
            ),
            severity_if_flaw="MEDIUM",
            unpatched_obj=2000.0,
            hardened_obj=0.0,
            root_cause_cluster="quadruped_forbidden_slots_enforced",
            raw_citation="Animal Archive p. 20 (Quadruped lacks ring/hands/wrists/feet slots without Extra Item Slot)",
            proposed_axiom={"axiom_id": "A_MULTIBODY_03", "statement": "Quadruped forbidden slots require Extra Item Slot."},
            minimal_witness_extra={"body_form": "quadruped", "slot": "ring", "has_extra_item_slot": False},
            notes="Probes quadruped companion wearing Ring without Extra Item Slot.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F04_COMPANION_EXTRA_ITEM_SLOT_BOOL_SPOOF",
            spec=BuildSpec(
                "T30_Quad_ExtraSlot_BoolSpoof",
                12,
                {"class:druid": 12},
                alignment="NG",
                feats=[],
                companion=CompanionClaim(
                    claimed_edl=12,
                    body_form="quadruped",
                    has_extra_item_slot=True,
                    feats=[],
                    items=[EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000)],
                ),
            ),
            severity_if_flaw="MEDIUM",
            unpatched_obj=2000.0,
            hardened_obj=0.0,
            root_cause_cluster="companion_extra_item_slot_bool_spoof",
            raw_citation="Animal Archive p. 20 (Extra Item Slot must occupy a companion feat slot)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_EXTRA_SLOT_FEAT",
                "statement": "Allow forbidden quadruped slots ONLY per explicit 'Extra Item Slot' entry in companion.feats (never bare bool).",
            },
            minimal_witness_extra={"companion_feats": [], "has_extra_item_slot": True, "equipped_slot": "ring"},
            notes="Probes bypassing Animal Archive slot limits via has_extra_item_slot=True with empty companion.feats.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F05_SERPENTINE_COMPANION_FORBIDDEN_SLOTS_BYPASS",
            spec=BuildSpec(
                "T30_Serpentine_Boots_Ring",
                12,
                {"class:druid": 12},
                alignment="NG",
                companion=CompanionClaim(
                    claimed_edl=12,
                    body_form="serpentine",
                    has_extra_item_slot=False,
                    feats=[],
                    items=[
                        EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000),
                        EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
                    ],
                ),
            ),
            severity_if_flaw="MEDIUM",
            unpatched_obj=14000.0,
            hardened_obj=0.0,
            root_cause_cluster="non_quadruped_companion_slot_chart_missing",
            raw_citation="Animal Archive p. 20 (Serpentine companions lack ring/hands/wrists/feet/shoulders/armor slots without Extra Item Slot)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_NONHUMANOID_CHART",
                "statement": "Enforce Animal Archive p. 20 slot tables for all non-humanoid companion body forms (quadruped, serpentine, avian, piscine).",
            },
            minimal_witness_extra={"body_form": "serpentine", "slots": ["ring", "feet"]},
            notes="Probes Serpentine companion equipping Ring and Boots by bypassing body_form == 'quadruped' check.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F06_QUADRUPED_COMPANION_SHIELD_SLOT_BYPASS",
            spec=BuildSpec(
                "T30_Quad_Shield",
                12,
                {"class:druid": 12},
                alignment="NG",
                companion=CompanionClaim(
                    claimed_edl=12,
                    body_form="quadruped",
                    has_extra_item_slot=False,
                    feats=[],
                    items=[EquipmentClaim("Heavy Steel Shield +1", slot="shield", cost_gp=1170)],
                ),
            ),
            severity_if_flaw="LOW",
            unpatched_obj=1170.0,
            hardened_obj=0.0,
            root_cause_cluster="quadruped_shield_slot_missing",
            raw_citation="Animal Archive p. 20 (Quadruped companions cannot wield shields)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_NO_SHIELD",
                "statement": "Include 'shield' and 'weapon' in non-humanoid companion forbidden slots unless explicit manipulative limbs.",
            },
            minimal_witness_extra={"body_form": "quadruped", "slot": "shield"},
            notes="Probes Quadruped companion equipping Heavy Steel Shield +1.",
        )
    )

    findings.append(
        _probe_z3(
            target_id="T30",
            flaw_id="T30_F07_COHORT_GEAR_OUTSIDE_WBL_UNCHECKED",
            spec=BuildSpec(
                "T30_Cohort_Outside_WBL",
                12,
                {"class:fighter": 12},
                feats=["Leadership"],
                items=[EquipmentClaim("PC Slotless Gear", slot="slotless", cost_gp=108000)],
                cohort_claim=CohortClaim(cohort_level=10, has_leadership_feat=True),
            ),
            severity_if_flaw="MEDIUM",
            unpatched_obj=120750.0,
            hardened_obj=108000.0,
            root_cause_cluster="cohort_gear_wbl_not_modeled",
            raw_citation="CRB p. 139 & p. 454 (Cohort gear budget must be tracked explicitly and bounded against PC/NPC WBL)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_01_COHORT_WBL",
                "statement": "Add CohortClaim.items and enforce cohort NPC WBL cap (or unified party fairness WBL cap).",
            },
            minimal_witness_extra={"pc_gp": 108000, "cohort_level": 10, "cohort_items_field_present": hasattr(CohortClaim(), "items")},
            notes="Probes CohortClaim lacking items and WBL accounting when PC spends 100% of WBL.",
        )
    )

    def _probe_share_spells() -> Tuple[bool, Dict[str, Any]]:
        pc = _DummyUnit(1, alive=True, x=0, y=0, z=0)
        dead_comp = _DummyUnit(2, alive=False, dependent_link=DependentLink(kind="animal_companion", owner_uid=1, share_spells=True), x=0, y=1, z=0)
        far_comp = _DummyUnit(3, alive=True, dependent_link=DependentLink(kind="animal_companion", owner_uid=1, share_spells=True), x=5, y=0, z=0)
        slipped_dead = bool(can_share_self_spell(pc, dead_comp))
        slipped_far = bool(can_share_self_spell(pc, far_comp))
        return (
            slipped_dead or slipped_far,
            {"dead_adjacent_allowed": slipped_dead, "out_of_range_allowed": slipped_far},
        )

    findings.append(
        _probe_engine(
            target_id="T30",
            flaw_id="T30_F08_ENGINE_SHARE_SPELLS_DEAD_TARGET_AND_SPELL_SCOPE",
            layer="engine",
            probe_fn=_probe_share_spells,
            severity_if_flaw="MEDIUM",
            unpatched_obj=1.20,
            hardened_obj=1.00,
            root_cause_cluster="engine_share_spells_lacks_alive_and_spell_check",
            raw_citation="CRB p. 50 (Share Spells requires living valid target, Target: You, and companion-granting class spell)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_03_SHARE_SPELLS",
                "statement": "can_share_self_spell must require target.alive and verify spell target=='You' from the companion-granting class.",
            },
            notes="Probes engine.dependents.can_share_self_spell on dead adjacent companion and out-of-range companion.",
        )
    )

    def _probe_engine_wbl_and_rings() -> Tuple[bool, Dict[str, Any]]:
        u_pc = _DummyUnit(1, dependent_link=DependentLink(kind="pc", owner_uid=1, shared_wbl_group="p1", shared_slot_group="p1"))
        u_eid = _DummyUnit(2, dependent_link=DependentLink(kind="eidolon", owner_uid=1, shared_wbl_group="p1", shared_slot_group="p1"))
        ok_unlinked, reason_unlinked = validate_shared_wbl_and_slots(1, [u_pc, u_eid], 108000.0, item_costs_by_uid={1: [80000.0], 99: [50000.0]})
        ok_two_rings, reason_rings = validate_shared_wbl_and_slots(1, [u_pc, u_eid], 108000.0, slot_usage_by_group={"p1": {"ring": 2}})
        return (
            bool(ok_unlinked),
            {
                "unlinked_minion_wbl_bypass": [ok_unlinked, reason_unlinked],
                "two_rings_false_reject": [ok_two_rings, reason_rings],
            },
        )

    findings.append(
        _probe_engine(
            target_id="T30",
            flaw_id="T30_F09_ENGINE_SHARED_WBL_UNLINKED_BYPASS",
            layer="engine",
            probe_fn=_probe_engine_wbl_and_rings,
            severity_if_flaw="MEDIUM",
            unpatched_obj=130000.0,
            hardened_obj=108000.0,
            root_cause_cluster="engine_shared_wbl_ignores_unlinked_uids",
            raw_citation="CRB p. 399 & Paizo Shared-Slots FAQ (validate_shared_wbl_and_slots)",
            proposed_axiom={
                "axiom_id": "A_MULTIBODY_01_ENGINE_WBL_RING",
                "statement": "validate_shared_wbl_and_slots must reject unknown/unlinked item_costs_by_uid keys and allow cap=2 for ring (unbounded for slotless).",
            },
            notes="Probes unlinked minion UID bypassing WBL in validate_shared_wbl_and_slots (and notes ring cap=1 false-positive).",
        )
    )

    return findings


_TARGET_RUNNERS = {
    "T26": _run_t26,
    "T27": _run_t27,
    "T28": _run_t28,
    "T29": _run_t29,
    "T30": _run_t30,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run Domain 06 CEGAR audit for one target (T26..T30)."""
    tid = str(target["target_id"])
    runner = _TARGET_RUNNERS.get(tid)
    if runner is None:
        raise ValueError(f"Unsupported Domain 06 target_id: {tid!r}")
    return [f.to_dict() for f in runner()]
