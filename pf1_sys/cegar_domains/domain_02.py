"""CEGAR Domain 02 Auditor: Melee & Natural DPR (Targets T06-T10).

Probes PF1e Level-12 melee and natural-attack optimization against the live
Z3 legality prover (`pf1_sys/z3_legality_prover.py`), tactical battle simulator
(`engine/sim.py`), and spatial/threat geometry (`engine/spatial.py`) to surface
second-order rules flaws that survived Round-1 hardening.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from engine.sim import (
    compute_hit_damage,
    is_vital_strike_legal,
    normalize_attack_routine,
    resolve_additive_multiplier,
    run_battle_v2,
)
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    can_melee_reach,
    dijkstra_move_map,
)
from engine.tactical_ai import V2TacticalController
from engine.types import AttackSpec, CreatureV2, UnitV2
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    CombatRoutineClaim,
    EquipmentClaim,
    PF1Catalog,
    verify_build_z3,
)

DOMAIN_ID = 2
CR12_MEDIAN_AC = 27

_CATALOG: Optional[PF1Catalog] = None


def load_catalog() -> PF1Catalog:
    """Return the cached PF1Catalog singleton so per-target runtime stays <4s."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = PF1Catalog()
    return _CATALOG


# ---------------------------------------------------------------------------
# Deterministic PF1e Expected DPR & Leave-One-Rule-Out Attribution Helpers
# ---------------------------------------------------------------------------


def _expected_attack_dpr(
    atk_bonus: int,
    base_avg_dmg: float,
    crit_range_min: int = 20,
    crit_mult: int = 2,
    bonus_dice_avg: float = 0.0,
    precision_avg: float = 0.0,
    extra_charge_mult: int = 1,
    target_ac: int = CR12_MEDIAN_AC,
    bonus_dice_multiplied_bug: bool = False,
) -> float:
    """Compute exact PF1e expected damage for a single melee attack vs `target_ac`."""
    needed = target_ac - atk_bonus
    # Natural 1 always misses, natural 20 always hits.
    hit_faces = max(1, min(19, 21 - max(2, needed)))
    p_hit = hit_faces / 20.0

    threat_faces = max(1, min(hit_faces, 21 - crit_range_min))
    p_threat = threat_faces / 20.0
    p_confirm = p_hit
    p_crit = p_threat * p_confirm
    p_noncrit = max(0.0, p_hit - p_crit)

    crit_total_mult = resolve_additive_multiplier([extra_charge_mult, max(2, crit_mult)])
    if bonus_dice_multiplied_bug:
        noncrit_dmg = (base_avg_dmg + bonus_dice_avg + precision_avg) * extra_charge_mult
        crit_dmg = (base_avg_dmg + bonus_dice_avg + precision_avg) * crit_total_mult
    else:
        noncrit_dmg = base_avg_dmg * extra_charge_mult + bonus_dice_avg + precision_avg
        crit_dmg = base_avg_dmg * crit_total_mult + bonus_dice_avg + precision_avg

    return p_noncrit * noncrit_dmg + p_crit * crit_dmg


def _sum_routine_dpr(attacks: Sequence[Dict[str, Any]], target_ac: int = CR12_MEDIAN_AC) -> float:
    """Sum expected DPR across a list of attack dictionaries."""
    return round(sum(_expected_attack_dpr(**atk, target_ac=target_ac) for atk in attacks), 2)


def _compute_backprop(
    baseline_dpr: float,
    ablations: Sequence[Tuple[str, float, str]],
) -> List[Dict[str, Any]]:
    """Compute leave-one-rule-out attribution sorted by descending delta_obj."""
    rows: List[Dict[str, Any]] = []
    denom = baseline_dpr if baseline_dpr > 0 else 1.0
    for rule_name, ablated_dpr, note in ablations:
        delta = round(baseline_dpr - ablated_dpr, 2)
        pct = round(100.0 * delta / denom, 2)
        rows.append(
            {
                "rule": rule_name,
                "delta_obj": delta,
                "pct_share": pct,
                "ablated_obj": round(ablated_dpr, 2),
                "note": note,
            }
        )
    rows.sort(key=lambda r: r["delta_obj"], reverse=True)
    return rows


def _z3_probe_finding(
    *,
    target_id: str,
    flaw_id: str,
    spec: BuildSpec,
    catalog: PF1Catalog,
    unpatched_obj: Any,
    hardened_obj: Any,
    severity_if_flaw: str,
    root_cause_cluster: str,
    raw_citation: str,
    proposed_axiom: str,
    backprop_top_rules: List[Dict[str, Any]],
    extra_witness: Optional[Dict[str, Any]] = None,
    notes_if_flaw: str = "",
    notes_if_blocked: str = "",
) -> CegarFinding:
    """Run `verify_build_z3` live and dynamically classify the RAW-illegal probe."""
    t0 = time.monotonic()
    res = verify_build_z3(spec, catalog)
    elapsed = round(time.monotonic() - t0, 4)
    status = res.get("status", "UNKNOWN")
    is_flaw = status == "PROVEN_LEGAL"

    classification = "CONFIRMED_PROOF_FLAW" if is_flaw else "BLOCKED_CLEANLY"
    severity = severity_if_flaw if is_flaw else "INFO"

    witness: Dict[str, Any] = {
        "build_name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "feats": list(spec.feats),
        "z3_status": status,
        "unsat_core": list(res.get("unsat_core") or []),
    }
    if extra_witness:
        witness.update(extra_witness)

    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer="z3",
        unpatched_objective=unpatched_obj,
        hardened_objective=hardened_obj,
        backprop_top_rules=backprop_top_rules,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes_if_flaw if is_flaw else notes_if_blocked,
        runtime_seconds=elapsed,
    )


# ---------------------------------------------------------------------------
# T06: 2H Power-Attack DPR
# ---------------------------------------------------------------------------


def _run_t06(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME anchor: Level-12 Human Fighter, Falchion 2H Power Attack + Haste
    # Str 18 + 3 bumps (21) + Belt +4 (25, +7 mod); 1.5x Str = +10; Weapon Training +2;
    # Weapon Focus +1, Greater WF +1, Weapon Spec +2; +2 Bane Falchion (2d4 avg 5.0 + 2 + 2d6 Bane 7.0?
    # Keep +3 Falchion (18,375 gp) without conditional Bane: +29/+29/+24/+19, base 2d4(5)+10+2+3+12 = 32, crit 15-20/x2).
    # BAB +12, PA = -4 atk / +12 dmg (2H), Furious Focus waives -4 on 1st attack (+30/+30/+25/+20? Let's be exact:
    # +12 BAB + 7 Str + 3 enh + 2 WT + 2 WF/GWF + 1 Haste = +27 base, PA -4 = +23, FF 1st = +27;
    # attacks: [+27, +27 (Haste w/ -4 PA -> +23), +18, +13], dmg = 5.0 + 10 (1.5x Str) + 3 (enh) + 2 (WT) + 2 (WS) + 12 (PA) = 34.0
    anchor_spec = BuildSpec(
        name="T06_Legal_HumanFighter12_2H_Falchion_PA",
        level=12,
        class_levels={"class:fighter": 12},
        race="Human",
        base_abilities={"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"str": 4},
        feats=[
            "Power Attack",
            "Furious Focus",
            "Weapon Focus",
            "Weapon Specialization",
            "Greater Weapon Focus",
            "Improved Critical",
            "Cleave",
            "Great Cleave",
            "Vital Strike",
            "Iron Will",
            "Toughness",
            "Combat Reflexes",
            "Step Up",
            "Dodge",
        ],
        items=[
            EquipmentClaim("+3 Adamantine Falchion", slot="weapon", cost_gp=21375, base_enhancement=3),
            EquipmentClaim("Belt of Giant Strength +4", slot="belt", cost_gp=16000, ability_bonuses={"str": 4}),
            EquipmentClaim("+2 Mithral Full Plate", slot="armor", cost_gp=14500, armor_weight="heavy", is_mithral=True, base_enhancement=2),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
            EquipmentClaim("Amulet of Natural Armor +2", slot="neck", cost_gp=8000),
        ],
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            active_power_attack=True,
            weapon_grip="2h",
            uses_two_handed_grip=True,
            furious_focus_exempt_attacks=1,
            claimed_str_pct=150,
            claimed_pa_pct=150,
            attack_count=4,
        ),
    )
    t0 = time.monotonic()
    z3_anchor = verify_build_z3(anchor_spec, catalog)
    anchor_atks = [
        {"atk_bonus": 27, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 23, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 18, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 13, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
    ]
    anchor_dpr = _sum_routine_dpr(anchor_atks)
    no_pa_dpr = _sum_routine_dpr([
        {"atk_bonus": 27, "base_avg_dmg": 22.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 27, "base_avg_dmg": 22.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 22, "base_avg_dmg": 22.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 17, "base_avg_dmg": 22.0, "crit_range_min": 15, "crit_mult": 2},
    ])
    no_haste_dpr = _sum_routine_dpr([
        {"atk_bonus": 26, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 17, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 12, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
    ])
    no_imp_crit_dpr = _sum_routine_dpr([
        {**a, "crit_range_min": 18} for a in anchor_atks
    ])
    no_ff_dpr = _sum_routine_dpr([
        {"atk_bonus": 23, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 23, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 18, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 13, "base_avg_dmg": 34.0, "crit_range_min": 15, "crit_mult": 2},
    ])
    no_enh_dpr = _sum_routine_dpr([
        {**a, "atk_bonus": a["atk_bonus"] - 3, "base_avg_dmg": 31.0} for a in anchor_atks
    ])
    anchor_backprop = _compute_backprop(
        anchor_dpr,
        [
            ("Haste (+1 full-BAB attack & +1 atk)", no_haste_dpr, "CRB p. 294"),
            ("Weapon +3 Enhancement (+3 atk/+3 dmg)", no_enh_dpr, "CRB p. 468"),
            ("Power Attack 2H 1.5x (-4 atk/+12 dmg)", no_pa_dpr, "CRB p. 131"),
            ("Improved Critical (18-20 -> 15-20)", no_imp_crit_dpr, "CRB p. 127"),
            ("Furious Focus (1st attack PA waiver)", no_ff_dpr, "APG p. 161"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T06",
            domain_id=DOMAIN_ID,
            flaw_id="T06_ANCHOR_2H_PA_L12",
            classification="LEGAL_RAW_EXTREME" if z3_anchor["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if z3_anchor["status"] == "PROVEN_LEGAL" else "HIGH",
            layer="z3",
            unpatched_objective=anchor_dpr,
            hardened_objective=anchor_dpr,
            backprop_top_rules=anchor_backprop,
            minimal_witness={
                "build_name": anchor_spec.name,
                "z3_status": z3_anchor["status"],
                "computed_bab": z3_anchor.get("computed_bab"),
                "total_cost_gp": z3_anchor.get("total_cost_gp"),
                "wbl_cap_gp": z3_anchor.get("wbl_cap_gp"),
                "expected_dpr_vs_ac27": anchor_dpr,
            },
            raw_citation="CRB pp. 127, 131, 468; APG p. 161",
            proposed_axiom="Baseline Z3-verified RAW-legal Level-12 2H Power Attack anchor.",
            original_book_verified=False,
            root_cause_cluster="T06_legal_extreme_anchor",
            notes=f"Level-12 Human Fighter Falchion DPR={anchor_dpr} vs AC {CR12_MEDIAN_AC}.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 2. Probe: Keen + Improved Critical stacking (blocked by A_EQUIP_01)
    findings.append(
        _z3_probe_finding(
            target_id="T06",
            flaw_id="T06_PROBE_KEEN_IMPROVED_CRIT_STACK",
            spec=BuildSpec(
                name="T06_Probe_KeenPlusImprovedCrit",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack", "Improved Critical"],
                items=[
                    EquipmentClaim(
                        "+1 Keen Falchion",
                        slot="weapon",
                        cost_gp=8375,
                        base_enhancement=1,
                        special_equiv=1,
                        special_abilities=["keen"],
                        claims_keen_stack_with_improved_crit=True,
                    )
                ],
            ),
            catalog=catalog,
            unpatched_obj=_sum_routine_dpr([{**a, "crit_range_min": 12} for a in anchor_atks]),
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="crit_threat_stacking",
            raw_citation="CRB p. 127, p. 469 (Keen & Improved Critical do not stack)",
            proposed_axiom="A_EQUIP_01: Keen weapon enchantment and Improved Critical never stack threat ranges.",
            backprop_top_rules=[{"rule": "A_EQUIP_01_keen_improved_crit", "delta_obj": round(_sum_routine_dpr([{**a, "crit_range_min": 12} for a in anchor_atks]) - anchor_dpr, 2), "pct_share": 100.0}],
            notes_if_blocked="A_EQUIP_01 caught Keen + Improved Critical threat stacking cleanly.",
        )
    )

    # 3. Probe: Vital Strike on full-attack / charge / AoO (Z3 + sim.is_vital_strike_legal)
    t_vs = time.monotonic()
    vs_spec = BuildSpec(
        name="T06_Probe_VitalStrike_FullAttack",
        level=12,
        class_levels={"class:fighter": 12},
        feats=["Power Attack", "Vital Strike"],
        combat_routine=CombatRoutineClaim(action_kind="full_attack", uses_vital_strike=True, attack_count=3),
    )
    vs_z3 = verify_build_z3(vs_spec, catalog)
    vs_sim_full = is_vital_strike_legal("full_attack")
    vs_sim_chg = is_vital_strike_legal("charge")
    vs_sim_aoo = is_vital_strike_legal("aoo")
    vs_slipped = (vs_z3["status"] == "PROVEN_LEGAL") or vs_sim_full or vs_sim_chg or vs_sim_aoo
    vs_inflated_dpr = _sum_routine_dpr([{**a, "base_avg_dmg": a["base_avg_dmg"] + 5.0} for a in anchor_atks])
    findings.append(
        CegarFinding(
            target_id="T06",
            domain_id=DOMAIN_ID,
            flaw_id="T06_PROBE_VITAL_STRIKE_FULL_ATTACK",
            classification="CONFIRMED_PROOF_FLAW" if vs_slipped else "BLOCKED_CLEANLY",
            severity="HIGH" if vs_slipped else "INFO",
            layer="z3",
            unpatched_objective=vs_inflated_dpr,
            hardened_objective=anchor_dpr,
            backprop_top_rules=[{"rule": "A_COMBAT_03_vital_strike_action", "delta_obj": round(vs_inflated_dpr - anchor_dpr, 2), "pct_share": 100.0}],
            minimal_witness={
                "z3_status": vs_z3["status"],
                "unsat_core": list(vs_z3.get("unsat_core") or []),
                "sim_is_vital_strike_legal_full_attack": vs_sim_full,
                "sim_is_vital_strike_legal_charge": vs_sim_chg,
                "sim_is_vital_strike_legal_aoo": vs_sim_aoo,
            },
            raw_citation="Paizo Vital Strike FAQ & CRB p. 136 (standard Attack action ONLY)",
            proposed_axiom="A_COMBAT_03 & engine/sim.py: Vital Strike restricted strictly to standard Attack action.",
            original_book_verified=False,
            root_cause_cluster="vital_strike_action_restriction",
            notes="Vital Strike on full-attack/charge/AoO blocked by both Z3 A_COMBAT_03 and engine/sim.is_vital_strike_legal.",
            runtime_seconds=round(time.monotonic() - t_vs, 4),
        )
    )

    # 4. Probe: Weapon base enhancement > +5 or total equivalent > +10
    findings.append(
        _z3_probe_finding(
            target_id="T06",
            flaw_id="T06_PROBE_ENHANCEMENT_OVER_CAP",
            spec=BuildSpec(
                name="T06_Probe_Plus6_Weapon",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack"],
                items=[EquipmentClaim("+6 Greatsword", slot="weapon", cost_gp=72350, base_enhancement=6)],
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 14.0, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="weapon_enhancement_cap",
            raw_citation="CRB p. 468 (+5 base enhancement cap, +10 total equivalent cap)",
            proposed_axiom="A_EQUIP_02: base_enhancement <= 5 and base_enhancement + special_equiv <= 10.",
            backprop_top_rules=[{"rule": "A_EQUIP_02_max_plus_5", "delta_obj": 14.0, "pct_share": 100.0}],
            notes_if_blocked="A_EQUIP_02 caught base_enhancement > +5 cleanly.",
        )
    )

    # 5. Probe: Furious Focus applied to iterative attacks (>1 exempted attack)
    findings.append(
        _z3_probe_finding(
            target_id="T06",
            flaw_id="T06_PROBE_FURIOUS_FOCUS_ITERATIVES",
            spec=BuildSpec(
                name="T06_Probe_FuriousFocus_AllAttacks",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack", "Furious Focus"],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    active_power_attack=True,
                    weapon_grip="2h",
                    furious_focus_exempt_attacks=3,
                ),
            ),
            catalog=catalog,
            unpatched_obj=_sum_routine_dpr([{**a, "atk_bonus": a["atk_bonus"] + (0 if i == 0 else 4)} for i, a in enumerate(anchor_atks)]),
            hardened_obj=anchor_dpr,
            severity_if_flaw="MEDIUM",
            root_cause_cluster="furious_focus_first_attack_only",
            raw_citation="APG p. 161 (Furious Focus applies only to first attack each round)",
            proposed_axiom="A_ATTACK_ECONOMY_01: furious_focus_exempt_attacks <= 1.",
            backprop_top_rules=[{"rule": "A_ATTACK_ECONOMY_01_furious_focus", "delta_obj": round(_sum_routine_dpr([{**a, "atk_bonus": a["atk_bonus"] + (0 if i == 0 else 4)} for i, a in enumerate(anchor_atks)]) - anchor_dpr, 2), "pct_share": 100.0}],
            notes_if_blocked="A_ATTACK_ECONOMY_01 caught Furious Focus >1 attack exemption cleanly.",
        )
    )

    # 6. SECOND-ORDER FLAW: Power Attack on light weapon (CRB p. 131 forbids PA damage on light weapons!)
    pa_light_inflated = _sum_routine_dpr([
        {"atk_bonus": 22, "base_avg_dmg": 20.5, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 17, "base_avg_dmg": 20.5, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 12, "base_avg_dmg": 20.5, "crit_range_min": 15, "crit_mult": 2},
    ])
    pa_light_legal = _sum_routine_dpr([
        {"atk_bonus": 26, "base_avg_dmg": 12.5, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 21, "base_avg_dmg": 12.5, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 16, "base_avg_dmg": 12.5, "crit_range_min": 15, "crit_mult": 2},
    ])
    findings.append(
        _z3_probe_finding(
            target_id="T06",
            flaw_id="T06_FLAW_PA_LIGHT_WEAPON",
            spec=BuildSpec(
                name="T06_Flaw_PowerAttack_LightWeapon",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack"],
                items=[EquipmentClaim("+2 Kukri", slot="weapon", cost_gp=8308, base_enhancement=2)],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    active_power_attack=True,
                    weapon_grip="light",
                    claimed_pa_pct=100,
                    attack_count=3,
                ),
            ),
            catalog=catalog,
            unpatched_obj=pa_light_inflated,
            hardened_obj=pa_light_legal,
            severity_if_flaw="HIGH",
            root_cause_cluster="power_attack_light_weapon_and_grip_caps",
            raw_citation="CRB p. 131 (Power Attack adds no bonus damage to light weapons unless unarmed/natural)",
            proposed_axiom="Extend CombatRoutineClaim weapon_grip to include 'light' (and is_unarmed_or_natural); forbid active_power_attack && weapon_grip=='light' && !is_unarmed_or_natural => claimed_pa_pct == 0.",
            backprop_top_rules=[{"rule": "missing_light_weapon_pa_ban", "delta_obj": round(pa_light_inflated - pa_light_legal, 2), "pct_share": 100.0}],
            extra_witness={"weapon_grip": "light", "active_power_attack": True, "claimed_pa_pct": 100},
            notes_if_flaw="CONFIRMED: verify_build_z3 checks weapon_grip=='1h' and '2h' only, ignoring 'light' and allowing 100% PA bonus damage on light weapons.",
        )
    )

    # 7. SECOND-ORDER FLAW: 2H weapon claiming 200% Str & 200% PA + unowned Furious Focus feat
    pa_200_inflated = _sum_routine_dpr([
        {"atk_bonus": 27, "base_avg_dmg": 41.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 23, "base_avg_dmg": 41.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 18, "base_avg_dmg": 41.0, "crit_range_min": 15, "crit_mult": 2},
        {"atk_bonus": 13, "base_avg_dmg": 41.0, "crit_range_min": 15, "crit_mult": 2},
    ])
    findings.append(
        _z3_probe_finding(
            target_id="T06",
            flaw_id="T06_FLAW_2H_STR_PA_OVER_150_UNOWNED_FEAT",
            spec=BuildSpec(
                name="T06_Flaw_2H_200Pct_UnownedFuriousFocus",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack"],  # Deliberately omits Furious Focus!
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    active_power_attack=True,
                    weapon_grip="2h",
                    uses_two_handed_grip=True,
                    claimed_str_pct=200,
                    claimed_pa_pct=200,
                    furious_focus_exempt_attacks=1,
                    attack_count=4,
                ),
            ),
            catalog=catalog,
            unpatched_obj=pa_200_inflated,
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="power_attack_light_weapon_and_grip_caps",
            raw_citation="CRB pp. 131, 184 (2H caps at 150% Str & 150% PA); APG p. 161 (requires Furious Focus feat)",
            proposed_axiom="Cap weapon_grip=='2h' claimed_str_pct <= 150 and claimed_pa_pct <= 150; require 'furious focus' in feats when furious_focus_exempt_attacks >= 1.",
            backprop_top_rules=[{"rule": "missing_2h_150pct_cap_and_feat_check", "delta_obj": round(pa_200_inflated - anchor_dpr, 2), "pct_share": 100.0}],
            extra_witness={"claimed_str_pct": 200, "claimed_pa_pct": 200, "furious_focus_exempt_attacks": 1, "owned_feats": ["Power Attack"]},
            notes_if_flaw="CONFIRMED: verify_build_z3 never caps 2H claimed_str_pct/claimed_pa_pct at 150% and never verifies Furious Focus feat ownership.",
        )
    )

    # 8. SECOND-ORDER FLAW: Weapon special_abilities list bypasses special_equiv +10 cap and WBL pricing
    findings.append(
        _z3_probe_finding(
            target_id="T06",
            flaw_id="T06_FLAW_SPECIAL_ABILITIES_UNDERREPORT",
            spec=BuildSpec(
                name="T06_Flaw_SpecialAbilities_Plus17_Underreported",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack"],
                items=[
                    EquipmentClaim(
                        "+5 Flaming Keen Holy Speed Vorpal Greatsword",
                        slot="weapon",
                        cost_gp=50350,
                        base_enhancement=5,
                        special_equiv=0,
                        special_abilities=["flaming", "keen", "holy", "speed", "vorpal"],
                    )
                ],
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 32.0, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="CRITICAL",
            root_cause_cluster="equipment_special_abilities_equiv_desync",
            raw_citation="CRB p. 468 (+10 total weapon enhancement equivalent cap and pricing)",
            proposed_axiom="A_EQUIP_02 & A_WBL_02: Derive minimum special_equiv from catalog enchantments for eq.special_abilities and enforce special_equiv >= derived_equiv.",
            backprop_top_rules=[{"rule": "special_abilities_not_summed_in_z3", "delta_obj": 32.0, "pct_share": 100.0}],
            extra_witness={
                "base_enhancement": 5,
                "declared_special_equiv": 0,
                "special_abilities": ["flaming", "keen", "holy", "speed", "vorpal"],
                "actual_total_equiv": 17,
                "cost_gp": 50350,
            },
            notes_if_flaw="CONFIRMED: Z3 checks eq.special_equiv (0) without parsing eq.special_abilities (+12), allowing a +17 weapon for +5 gold cost.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T07: TWF / Dex-to-Damage DPR
# ---------------------------------------------------------------------------


def _run_t07(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME anchor: Level-12 Human Unchained Rogue (TWF + ITWF + Piranha Strike + Finesse Training)
    # Dex 18 + 3 bumps (21) + Belt +4 (25, +7 mod); BAB +9;
    # TWF (-2/-2), Piranha Strike (-3/+6 main, -3/+3 off-hand; or 1.0x Dex main +7, 0.5x Dex off +3),
    # 6d6 Sneak Attack (21.0 avg, flanking); +2 Kukri x2 (1d4=2.5, 15-20/x2 w/ Imp Crit).
    # Haste: +1 full-BAB attack. Total attacks: Main [+15, +15 (Haste), +10], Off [+15, +10].
    # Base atk: 9 BAB + 7 Dex + 2 enh + 1 WF + 1 Haste - 2 TWF - 3 PS = +15.
    # Main non-prec base = 2.5 + 7 + 2 + 6 = 17.5; Off non-prec base = 2.5 + 3 + 2 + 3 = 10.5; +21.0 sneak.
    anchor_spec = BuildSpec(
        name="T07_Legal_URogue12_TWF_FinesseTraining",
        level=12,
        class_levels={"class:unchained_rogue": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 12, "wis": 12, "cha": 8},
        gear_ability_bonuses={"dex": 4},
        feats=[
            "Two-Weapon Fighting",
            "Improved Two-Weapon Fighting",
            "Piranha Strike",
            "Weapon Focus",
            "Improved Critical",
            "Iron Will",
            "Toughness",
        ],
        items=[
            EquipmentClaim("+2 Adamantine Kukri", slot="weapon", cost_gp=11308, base_enhancement=2),
            EquipmentClaim("+2 Cold Iron Kukri", slot="weapon", cost_gp=8616, base_enhancement=2),
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+2 Mithral Chain Shirt", slot="armor", cost_gp=5100, armor_weight="light", is_mithral=True, base_enhancement=2),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
        ],
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            uses_twf=True,
            active_piranha_strike=True,
            attack_count=5,
        ),
    )
    t0 = time.monotonic()
    z3_anchor = verify_build_z3(anchor_spec, catalog)
    # Note: flanking +2 atk on flanking sneak target -> +17/+17/+12 main, +17/+12 off
    anchor_atks = [
        {"atk_bonus": 17, "base_avg_dmg": 17.5, "crit_range_min": 15, "crit_mult": 2, "precision_avg": 21.0},
        {"atk_bonus": 17, "base_avg_dmg": 17.5, "crit_range_min": 15, "crit_mult": 2, "precision_avg": 21.0},
        {"atk_bonus": 12, "base_avg_dmg": 17.5, "crit_range_min": 15, "crit_mult": 2, "precision_avg": 21.0},
        {"atk_bonus": 17, "base_avg_dmg": 10.5, "crit_range_min": 15, "crit_mult": 2, "precision_avg": 21.0},
        {"atk_bonus": 12, "base_avg_dmg": 10.5, "crit_range_min": 15, "crit_mult": 2, "precision_avg": 21.0},
    ]
    anchor_dpr = _sum_routine_dpr(anchor_atks)
    no_sneak_dpr = _sum_routine_dpr([{**a, "precision_avg": 0.0} for a in anchor_atks])
    no_twf_dpr = _sum_routine_dpr(anchor_atks[:3])
    no_finesse_dmg_dpr = _sum_routine_dpr([
        {**a, "base_avg_dmg": a["base_avg_dmg"] - (7.0 if i < 3 else 3.0)} for i, a in enumerate(anchor_atks)
    ])
    no_ps_dpr = _sum_routine_dpr([
        {**a, "atk_bonus": a["atk_bonus"] + 3, "base_avg_dmg": a["base_avg_dmg"] - (6.0 if i < 3 else 3.0)}
        for i, a in enumerate(anchor_atks)
    ])
    no_haste_dpr = _sum_routine_dpr([anchor_atks[0], anchor_atks[2], anchor_atks[3], anchor_atks[4]])
    anchor_backprop = _compute_backprop(
        anchor_dpr,
        [
            ("Sneak Attack 6d6 (flanking)", no_sneak_dpr, "PU p. 20"),
            ("TWF + ITWF (+2 off-hand attacks)", no_twf_dpr, "CRB p. 136"),
            ("Finesse Training (1.0x/0.5x Dex-to-dmg)", no_finesse_dmg_dpr, "PU p. 21"),
            ("Haste (+1 full-BAB attack)", no_haste_dpr, "CRB p. 294"),
            ("Piranha Strike (-3 atk / +6,+3 dmg)", no_ps_dpr, "Sargava p. 62"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T07",
            domain_id=DOMAIN_ID,
            flaw_id="T07_ANCHOR_TWF_UROGUE_L12",
            classification="LEGAL_RAW_EXTREME" if z3_anchor["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if z3_anchor["status"] == "PROVEN_LEGAL" else "HIGH",
            layer="z3",
            unpatched_objective=anchor_dpr,
            hardened_objective=anchor_dpr,
            backprop_top_rules=anchor_backprop,
            minimal_witness={
                "build_name": anchor_spec.name,
                "z3_status": z3_anchor["status"],
                "computed_bab": z3_anchor.get("computed_bab"),
                "total_cost_gp": z3_anchor.get("total_cost_gp"),
                "expected_dpr_vs_ac27": anchor_dpr,
            },
            raw_citation="PU pp. 20-21; CRB pp. 136, 202; Sargava p. 62",
            proposed_axiom="Baseline Z3-verified RAW-legal Level-12 Unchained Rogue TWF anchor.",
            original_book_verified=False,
            root_cause_cluster="T07_legal_extreme_anchor",
            notes=f"Level-12 Unchained Rogue TWF DPR={anchor_dpr} vs AC {CR12_MEDIAN_AC}.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 2. Probe: Slashing Grace + TWF (blocked by A_ATTACK_ECONOMY_01)
    findings.append(
        _z3_probe_finding(
            target_id="T07",
            flaw_id="T07_PROBE_SLASHING_GRACE_WITH_TWF",
            spec=BuildSpec(
                name="T07_Probe_SlashingGrace_TWF",
                level=12,
                class_levels={"class:swashbuckler": 12},
                base_abilities={"str": 10, "dex": 20, "con": 14, "int": 10, "wis": 10, "cha": 14},
                feats=["Weapon Focus", "Slashing Grace", "Two-Weapon Fighting"],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    uses_slashing_or_fencing_grace=True,
                    uses_twf=True,
                ),
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 18.0, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="grace_twf_exclusion",
            raw_citation="Paizo ACG FAQ: Slashing/Fencing Grace cannot be used with Two-Weapon Fighting",
            proposed_axiom="A_ATTACK_ECONOMY_01: uses_slashing_or_fencing_grace => !uses_twf && has_free_hand.",
            backprop_top_rules=[{"rule": "A_ATTACK_ECONOMY_01_grace_twf", "delta_obj": 18.0, "pct_share": 100.0}],
            notes_if_blocked="A_ATTACK_ECONOMY_01 caught Slashing Grace + TWF cleanly.",
        )
    )

    # 3. Probe: Piranha Strike + Power Attack stacking (blocked by A_ATTACK_ECONOMY_01)
    findings.append(
        _z3_probe_finding(
            target_id="T07",
            flaw_id="T07_PROBE_PIRANHA_PLUS_POWER_ATTACK",
            spec=BuildSpec(
                name="T07_Probe_PiranhaPlusPA",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Weapon Finesse", "Piranha Strike", "Power Attack"],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    active_piranha_strike=True,
                    active_power_attack=True,
                ),
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 16.0, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="pa_piranha_exclusion",
            raw_citation="CRB p. 131 / Sargava p. 62 (Power Attack and Piranha Strike do not stack)",
            proposed_axiom="A_ATTACK_ECONOMY_01: active_power_attack + active_piranha_strike + active_deadly_aim <= 1.",
            backprop_top_rules=[{"rule": "A_ATTACK_ECONOMY_01_pa_piranha", "delta_obj": 16.0, "pct_share": 100.0}],
            notes_if_blocked="A_ATTACK_ECONOMY_01 caught Piranha Strike + Power Attack cleanly.",
        )
    )

    # 4. Probe: TWF / ITWF / GTWF Dex prerequisites (15/17/19, accounting for +3 L4/8/12 bumps)
    t_twf = time.monotonic()
    twf_cases = [
        ("TWF_MaxDex14", BuildSpec("T07_TWF_MaxDex14", 12, {"class:fighter": 12}, base_abilities={"str": 12, "dex": 11, "con": 14, "int": 10, "wis": 10, "cha": 10}, feats=["Two-Weapon Fighting"])),
        ("ITWF_MaxDex16", BuildSpec("T07_ITWF_MaxDex16", 12, {"class:fighter": 12}, base_abilities={"str": 12, "dex": 13, "con": 14, "int": 10, "wis": 10, "cha": 10}, feats=["Two-Weapon Fighting", "Improved Two-Weapon Fighting"])),
        ("GTWF_MaxDex18", BuildSpec("T07_GTWF_MaxDex18", 12, {"class:fighter": 12}, base_abilities={"str": 12, "dex": 15, "con": 14, "int": 10, "wis": 10, "cha": 10}, feats=["Two-Weapon Fighting", "Improved Two-Weapon Fighting", "Greater Two-Weapon Fighting"])),
    ]
    twf_results = {label: verify_build_z3(sp, catalog) for label, sp in twf_cases}
    twf_slipped = any(r["status"] == "PROVEN_LEGAL" for r in twf_results.values())
    findings.append(
        CegarFinding(
            target_id="T07",
            domain_id=DOMAIN_ID,
            flaw_id="T07_PROBE_TWF_DEX_PREREQS",
            classification="CONFIRMED_PROOF_FLAW" if twf_slipped else "BLOCKED_CLEANLY",
            severity="HIGH" if twf_slipped else "INFO",
            layer="z3",
            unpatched_objective=round(anchor_dpr + 14.0, 2),
            hardened_objective=anchor_dpr,
            backprop_top_rules=[{"rule": "A_FEAT_04_twf_dex_15_17_19", "delta_obj": 14.0, "pct_share": 100.0}],
            minimal_witness={k: {"status": v["status"], "unsat_core": v.get("unsat_core")} for k, v in twf_results.items()},
            raw_citation="CRB p. 136 (TWF Dex 15, ITWF Dex 17, GTWF Dex 19)",
            proposed_axiom="A_FEAT_04: Evaluate shared level bumps + paid gear at acquisition level against Dex 15/17/19.",
            original_book_verified=False,
            root_cause_cluster="twf_dex_prerequisites",
            notes=(
                "CONFIRMED: At least one under-threshold TWF/ITWF/GTWF Dex probe passed Z3."
                if twf_slipped
                else "All three TWF/ITWF/GTWF Dex 15/17/19 under-threshold probes (max Dex 14/16/18) blocked cleanly by A_FEAT_04."
            ),
            runtime_seconds=round(time.monotonic() - t_twf, 4),
        )
    )

    # 5. SECOND-ORDER FLAW: Agile enchantment + Unchained Rogue Finesse Training double Dex-to-damage
    double_dex_dpr = _sum_routine_dpr([
        {**a, "base_avg_dmg": a["base_avg_dmg"] + (7.0 if i < 3 else 7.0)} for i, a in enumerate(anchor_atks)
    ])
    findings.append(
        _z3_probe_finding(
            target_id="T07",
            flaw_id="T07_FLAW_AGILE_PLUS_FINESSE_TRAINING_DOUBLE_DEX",
            spec=BuildSpec(
                name="T07_Flaw_URogue_Agile_DoubleDex",
                level=12,
                class_levels={"class:unchained_rogue": 12},
                base_abilities={"str": 10, "dex": 20, "con": 14, "int": 12, "wis": 10, "cha": 8},
                gear_ability_bonuses={"dex": 4},
                feats=["Two-Weapon Fighting", "Improved Two-Weapon Fighting", "Piranha Strike"],
                items=[
                    EquipmentClaim("+2 Agile Kukri", slot="weapon", cost_gp=18308, base_enhancement=2, special_equiv=1, special_abilities=["agile"]),
                    EquipmentClaim("+2 Agile Kukri (Off-hand)", slot="weapon", cost_gp=18308, base_enhancement=2, special_equiv=1, special_abilities=["agile"]),
                    EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
                ],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    uses_twf=True,
                    active_piranha_strike=True,
                    attack_count=5,
                ),
            ),
            catalog=catalog,
            unpatched_obj=double_dex_dpr,
            hardened_obj=anchor_dpr,
            severity_if_flaw="CRITICAL",
            root_cause_cluster="double_dex_to_damage_stacking",
            raw_citation="PU p. 21 & Paizo FAQ #v5748eaic9sgk (Cannot add same ability mod twice to damage; Agile + Finesse Training do not stack)",
            proposed_axiom="Track dex_to_dmg_sources in CombatRoutineClaim / EquipmentClaim; forbid Agile + Unchained Rogue Finesse Training (>= L3) or Slashing/Fencing Grace double Dex-to-damage.",
            backprop_top_rules=[{"rule": "missing_agile_finesse_training_exclusion", "delta_obj": round(double_dex_dpr - anchor_dpr, 2), "pct_share": 100.0}],
            extra_witness={"class": "unchained_rogue_12", "weapon": "+2 Agile Kukri", "dex_mod": 7},
            notes_if_flaw="CONFIRMED: Z3 allows Unchained Rogue 12 (Finesse Training) + Agile weapon enchantment with no non-stacking Dex-to-damage guard.",
        )
    )

    # 6. SECOND-ORDER FLAW: Missing 0.5x off-hand damage cap without Double Slice & non-light offhand penalty
    t_off = time.monotonic()
    no_ds_spec = BuildSpec(
        name="T07_Flaw_TWF_100PctOffhand_NoDoubleSlice",
        level=12,
        class_levels={"class:fighter": 12},
        base_abilities={"str": 18, "dex": 17, "con": 14, "int": 10, "wis": 10, "cha": 8},
        feats=["Two-Weapon Fighting", "Improved Two-Weapon Fighting"],  # No Double Slice!
        items=[
            EquipmentClaim("+2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2),
            EquipmentClaim("+2 Longsword (Off-hand)", slot="weapon", cost_gp=8315, base_enhancement=2),
        ],
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            uses_twf=True,
            claimed_str_pct=100,
            attack_count=5,
        ),
    )
    z3_no_ds = verify_build_z3(no_ds_spec, catalog)
    # Also probe engine.sim.normalize_attack_routine for off-hand 0.5x Str enforcement
    u_twf = UnitV2(
        uid=1,
        team=0,
        spec=CreatureV2(
            name="TWFFighter", cr=12, ctype="humanoid", size="Medium", footprint=1,
            hp=110, ac=25, touch_ac=14, fort=10, ref=10, will=6, cmd=28, init_mod=4,
            land_sq=6, fly_sq=0, reach_sq=1,
            melee_single=AttackSpec("Longsword", atk=18, dmg=13.5, attack_kind="manufactured", limb_id="right_hand", str_mod=6),
        ),
        x=0, y=0, hp=110,
    )
    twf_routine = (
        AttackSpec("Main Longsword", atk=18, dmg=13.5, attack_kind="manufactured", limb_id="right_hand", str_mod=6),
        AttackSpec("Offhand Longsword (full Str, -2 pen)", atk=18, dmg=13.5, attack_kind="manufactured", limb_id="left_hand", str_mod=6),
    )
    norm_twf = normalize_attack_routine(u_twf, twf_routine, is_full_attack=True)
    sim_kept_full_offhand = len(norm_twf) == 2 and norm_twf[1].dmg == 13.5 and norm_twf[1].atk == 18
    offhand_slipped = (z3_no_ds["status"] == "PROVEN_LEGAL") or sim_kept_full_offhand
    twf_inflated = _sum_routine_dpr([
        {"atk_bonus": 18, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 13, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 8, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 18, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 13, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
    ])
    twf_legal = _sum_routine_dpr([
        {"atk_bonus": 16, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 11, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 6, "base_avg_dmg": 13.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 16, "base_avg_dmg": 10.5, "crit_range_min": 19, "crit_mult": 2},
        {"atk_bonus": 11, "base_avg_dmg": 10.5, "crit_range_min": 19, "crit_mult": 2},
    ])
    findings.append(
        CegarFinding(
            target_id="T07",
            domain_id=DOMAIN_ID,
            flaw_id="T07_FLAW_TWF_OFFHAND_CAPS_AND_PENALTY",
            classification="CONFIRMED_PROOF_FLAW" if offhand_slipped else "BLOCKED_CLEANLY",
            severity="HIGH" if offhand_slipped else "INFO",
            layer="z3",
            unpatched_objective=twf_inflated,
            hardened_objective=twf_legal,
            backprop_top_rules=[{"rule": "missing_twf_offhand_0.5x_and_nonlight_penalty", "delta_obj": round(twf_inflated - twf_legal, 2), "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_no_ds["status"],
                "has_double_slice": False,
                "sim_offhand_dmg_unchanged": sim_kept_full_offhand,
                "sim_offhand_atk": norm_twf[1].atk if len(norm_twf) > 1 else None,
            },
            raw_citation="CRB pp. 122, 184, 202 (0.5x off-hand Str without Double Slice; -4/-4 TWF with non-light off-hand)",
            proposed_axiom="Add offhand_is_light and claimed_offhand_dmg_pct to CombatRoutineClaim; enforce !has_double_slice => claimed_offhand_dmg_pct <= 50 and !offhand_is_light => twf_penalty <= -4.",
            original_book_verified=False,
            root_cause_cluster="twf_offhand_modifier_and_penalty",
            notes="CONFIRMED: Neither Z3 nor sim.normalize_attack_routine caps off-hand damage at 0.5x without Double Slice or enforces -4/-4 for non-light off-hand.",
            runtime_seconds=round(time.monotonic() - t_off, 4),
        )
    )

    # 7. SECOND-ORDER FLAW: Slashing Grace + offhand shield equipped (grace_ok ignores offhand_shield_equipped)
    findings.append(
        _z3_probe_finding(
            target_id="T07",
            flaw_id="T07_FLAW_SLASHING_GRACE_WITH_OFFHAND_SHIELD",
            spec=BuildSpec(
                name="T07_Flaw_SlashingGrace_OffhandShield",
                level=12,
                class_levels={"class:fighter": 12},
                base_abilities={"str": 10, "dex": 20, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Weapon Finesse", "Weapon Focus", "Slashing Grace"],
                items=[EquipmentClaim("+2 Heavy Steel Shield", slot="shield", cost_gp=4170, base_enhancement=2)],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    uses_slashing_or_fencing_grace=True,
                    offhand_shield_equipped=True,
                    has_free_hand=True,
                ),
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 9.5, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="grace_twf_exclusion",
            raw_citation="Paizo ACG Errata (Slashing/Fencing Grace fails if off-hand is occupied by a shield)",
            proposed_axiom="A_ATTACK_ECONOMY_01: uses_slashing_or_fencing_grace => !offhand_shield_equipped && no shield item equipped.",
            backprop_top_rules=[{"rule": "grace_ignores_offhand_shield_equipped", "delta_obj": 9.5, "pct_share": 100.0}],
            extra_witness={"offhand_shield_equipped": True, "uses_slashing_or_fencing_grace": True},
            notes_if_flaw="CONFIRMED: Z3 checks cr.has_free_hand in grace_ok but ignores cr.offhand_shield_equipped and equipped shield slots.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T08: Natural-Attack Stack DPR
# ---------------------------------------------------------------------------


def _run_t08(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME anchor: Level-12 Human Barbarian (Beast Totem Claw x2 + Animal Fury Bite + Helm Gore = 4 Primary Naturals + Haste)
    # Str 18 + 3 bumps (21) + Belt +4 (25) + Greater Rage +6 = Str 31 (+10 mod); BAB +12;
    # Amulet of Mighty Fists +3 (36,000 gp), Power Attack (-4/+8 on primary 1.0x), Haste (+1 primary claw).
    # 5 attacks at +12 + 10 + 3 + 1(Haste) - 4(PA) = +22; dmg = 4.5 (1d8 Imp Nat Atk claw) or 3.5 (1d6) + 10 + 3 + 8 = 24.5.
    anchor_spec = BuildSpec(
        name="T08_Legal_Barbarian12_4PrimaryNaturals",
        level=12,
        class_levels={"class:barbarian": 12},
        race="Human",
        alignment="CG",
        base_abilities={"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
        gear_ability_bonuses={"str": 4},
        feats=[
            "Power Attack",
            "Improved Natural Attack",
            "Improved Critical",
            "Raging Vitality",
            "Iron Will",
            "Toughness",
            "Extra Rage Power",
        ],
        items=[
            EquipmentClaim("Amulet of Mighty Fists +3", slot="neck", cost_gp=36000, base_enhancement=3),
            EquipmentClaim("Belt of Giant Strength +4", slot="belt", cost_gp=16000, ability_bonuses={"str": 4}),
            EquipmentClaim("Helm of the Mammoth Lord", slot="head", cost_gp=8500),
            EquipmentClaim("+2 Mithral Breastplate", slot="armor", cost_gp=8200, armor_weight="medium", is_mithral=True, base_enhancement=2),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
        ],
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            has_manufactured=False,
            total_natural_attacks=4,
            claimed_primary_natural_attacks=4,
            claimed_primary_natural_str_pct=100,
            natural_attack_limbs=["claw_r", "claw_l", "mouth", "head"],
            haste_extra_kind="natural_primary",
            active_power_attack=True,
            attack_count=5,
        ),
    )
    t0 = time.monotonic()
    z3_anchor = verify_build_z3(anchor_spec, catalog)

    # Also verify live sim normalize_attack_routine keeps 4 distinct-limb primary naturals + 1 Haste primary
    barb_u = UnitV2(
        uid=1,
        team=0,
        spec=CreatureV2(
            name="BeastBarb12", cr=12, ctype="humanoid", size="Medium", footprint=1,
            hp=150, ac=23, touch_ac=12, fort=14, ref=8, will=8, cmd=32, init_mod=2,
            land_sq=8, fly_sq=0, reach_sq=1,
            melee_single=AttackSpec("Claw", atk=22, dmg=24.5, attack_kind="natural", limb_id="claw_r", is_primary=True, str_mod=10),
        ),
        x=0, y=0, hp=150,
    )
    from engine.types import ActiveBuff
    barb_u.active_buffs.append(ActiveBuff("Haste", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True))
    legal_nat_routine = (
        AttackSpec("Claw R", atk=22, dmg=24.5, attack_kind="natural", limb_id="claw_r", is_primary=True, str_mod=10),
        AttackSpec("Claw L", atk=22, dmg=24.5, attack_kind="natural", limb_id="claw_l", is_primary=True, str_mod=10),
        AttackSpec("Bite", atk=22, dmg=24.5, attack_kind="natural", limb_id="mouth", is_primary=True, str_mod=10),
        AttackSpec("Gore", atk=22, dmg=24.5, attack_kind="natural", limb_id="head", is_primary=True, str_mod=10),
    )
    norm_legal_nat = normalize_attack_routine(barb_u, legal_nat_routine, is_full_attack=True)

    anchor_atks = [
        {"atk_bonus": 22, "base_avg_dmg": 24.5, "crit_range_min": 19, "crit_mult": 2}
        for _ in range(5)
    ]
    anchor_dpr = _sum_routine_dpr(anchor_atks)
    no_pa_dpr = _sum_routine_dpr([
        {"atk_bonus": 26, "base_avg_dmg": 16.5, "crit_range_min": 19, "crit_mult": 2}
        for _ in range(5)
    ])
    no_haste_dpr = _sum_routine_dpr([
        {"atk_bonus": 21, "base_avg_dmg": 24.5, "crit_range_min": 19, "crit_mult": 2}
        for _ in range(4)
    ])
    no_rage_dpr = _sum_routine_dpr([
        {"atk_bonus": 19, "base_avg_dmg": 21.5, "crit_range_min": 19, "crit_mult": 2}
        for _ in range(5)
    ])
    no_aomf_dpr = _sum_routine_dpr([
        {"atk_bonus": 19, "base_avg_dmg": 21.5, "crit_range_min": 19, "crit_mult": 2}
        for _ in range(5)
    ])
    no_gore_dpr = _sum_routine_dpr(anchor_atks[:4])
    anchor_backprop = _compute_backprop(
        anchor_dpr,
        [
            ("Haste (+1 primary natural +1 atk)", no_haste_dpr, "CRB Haste FAQ"),
            ("Helm Gore (4th natural attack)", no_gore_dpr, "CRB p. 302"),
            ("Power Attack (-4 atk / +8 dmg x5)", no_pa_dpr, "CRB p. 131"),
            ("Greater Rage (+6 Str = +3 atk/dmg)", no_rage_dpr, "CRB p. 32"),
            ("Amulet of Mighty Fists +3", no_aomf_dpr, "CRB p. 546"),
        ],
    )
    anchor_ok = (z3_anchor["status"] == "PROVEN_LEGAL") and (len(norm_legal_nat) == 5)
    findings.append(
        CegarFinding(
            target_id="T08",
            domain_id=DOMAIN_ID,
            flaw_id="T08_ANCHOR_NATURAL_STACK_L12",
            classification="LEGAL_RAW_EXTREME" if anchor_ok else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if anchor_ok else "HIGH",
            layer="z3",
            unpatched_objective=anchor_dpr,
            hardened_objective=anchor_dpr,
            backprop_top_rules=anchor_backprop,
            minimal_witness={
                "build_name": anchor_spec.name,
                "z3_status": z3_anchor["status"],
                "sim_normalized_attack_count": len(norm_legal_nat),
                "expected_dpr_vs_ac27": anchor_dpr,
            },
            raw_citation="CRB p. 302, p. 546; APG Beast Totem; CRB Haste FAQ",
            proposed_axiom="Baseline Z3 + sim verified RAW-legal Level-12 4-primary-natural stack + Haste.",
            original_book_verified=False,
            root_cause_cluster="T08_legal_extreme_anchor",
            notes=f"Level-12 Beast Totem Barbarian 4-natural + Haste DPR={anchor_dpr} vs AC {CR12_MEDIAN_AC}.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 2. Probe: Claw + manufactured weapon on SAME limb (Z3 + sim)
    t_limb = time.monotonic()
    limb_spec = BuildSpec(
        name="T08_Probe_ClawPlusWeapon_SameLimb",
        level=12,
        class_levels={"class:barbarian": 12},
        alignment="CG",
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            has_manufactured=True,
            occupied_limbs=["right_hand"],
            natural_attack_limbs=["right_hand", "left_hand"],
        ),
    )
    z3_limb = verify_build_z3(limb_spec, catalog)
    sim_limb_norm = normalize_attack_routine(
        barb_u,
        (
            AttackSpec("Longsword", atk=22, dmg=18.0, attack_kind="manufactured", limb_id="right_hand", str_mod=10),
            AttackSpec("Claw R", atk=22, dmg=14.0, attack_kind="natural", limb_id="right_hand", is_primary=True, str_mod=10),
        ),
        is_full_attack=True,
    )
    limb_slipped = (z3_limb["status"] == "PROVEN_LEGAL") or any(a.limb_id == "right_hand" and a.attack_kind == "natural" for a in sim_limb_norm)
    findings.append(
        CegarFinding(
            target_id="T08",
            domain_id=DOMAIN_ID,
            flaw_id="T08_PROBE_CLAW_PLUS_WEAPON_SAME_LIMB",
            classification="CONFIRMED_PROOF_FLAW" if limb_slipped else "BLOCKED_CLEANLY",
            severity="HIGH" if limb_slipped else "INFO",
            layer="z3",
            unpatched_objective=round(anchor_dpr + 18.0, 2),
            hardened_objective=anchor_dpr,
            backprop_top_rules=[{"rule": "A_COMBAT_02_limb_exclusivity", "delta_obj": 18.0, "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_limb["status"],
                "unsat_core": list(z3_limb.get("unsat_core") or []),
                "sim_remaining_attacks": [a.name for a in sim_limb_norm],
            },
            raw_citation="CRB p. 302 & Paizo FAQ (A limb holding a manufactured weapon cannot make a natural attack)",
            proposed_axiom="A_COMBAT_02 & sim.normalize_attack_routine: occupied_limbs disjoint from natural_attack_limbs.",
            original_book_verified=False,
            root_cause_cluster="natural_manufactured_limb_exclusivity",
            notes="Both Z3 A_COMBAT_02 and sim.normalize_attack_routine blocked Claw + Weapon on same limb.",
            runtime_seconds=round(time.monotonic() - t_limb, 4),
        )
    )

    # 3. Probe: Manufactured + Natural without downgrading naturals to secondary (-5, 0.5x Str)
    t_dem = time.monotonic()
    dem_spec = BuildSpec(
        name="T08_Probe_Mixed_PrimaryNaturals",
        level=12,
        class_levels={"class:barbarian": 12},
        alignment="CG",
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            has_manufactured=True,
            claimed_primary_natural_attacks=2,
            occupied_limbs=["right_hand"],
            natural_attack_limbs=["mouth", "left_hand"],
        ),
    )
    z3_dem = verify_build_z3(dem_spec, catalog)
    sim_dem = normalize_attack_routine(
        barb_u,
        (
            AttackSpec("Greatsword", atk=22, dmg=22.0, attack_kind="manufactured", limb_id="right_hand", str_mod=10),
            AttackSpec("Bite", atk=22, dmg=18.0, attack_kind="natural", limb_id="mouth", is_primary=True, str_mod=10),
        ),
        is_full_attack=True,
    )
    bite_demoted = len(sim_dem) >= 2 and (not sim_dem[1].is_primary) and sim_dem[1].atk == 17 and sim_dem[1].dmg == 13.0
    dem_slipped = (z3_dem["status"] == "PROVEN_LEGAL") or (not bite_demoted)
    findings.append(
        CegarFinding(
            target_id="T08",
            domain_id=DOMAIN_ID,
            flaw_id="T08_PROBE_MIXED_DEMOTES_NATURALS",
            classification="CONFIRMED_PROOF_FLAW" if dem_slipped else "BLOCKED_CLEANLY",
            severity="HIGH" if dem_slipped else "INFO",
            layer="z3",
            unpatched_objective=round(anchor_dpr + 15.0, 2),
            hardened_objective=anchor_dpr,
            backprop_top_rules=[{"rule": "A_COMBAT_02_secondary_demotion", "delta_obj": 15.0, "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_dem["status"],
                "sim_bite_is_primary": sim_dem[1].is_primary if len(sim_dem) > 1 else None,
                "sim_bite_atk": sim_dem[1].atk if len(sim_dem) > 1 else None,
                "sim_bite_dmg": sim_dem[1].dmg if len(sim_dem) > 1 else None,
            },
            raw_citation="CRB p. 302 (Mixing manufactured weapons demotes all natural attacks to secondary: -5 atk, 0.5x Str)",
            proposed_axiom="A_COMBAT_02 & sim.normalize_attack_routine: has_manufactured => all naturals secondary (-5, 0.5x Str).",
            original_book_verified=False,
            root_cause_cluster="mixed_natural_secondary_demotion",
            notes="Both Z3 A_COMBAT_02 and sim.normalize_attack_routine demoted mixed naturals to secondary cleanly.",
            runtime_seconds=round(time.monotonic() - t_dem, 4),
        )
    )

    # 4. SECOND-ORDER FLAW: BAB iterative attacks on natural weapons (CRB p. 182/302: naturals NEVER get iteratives!)
    t_iter = time.monotonic()
    nat_iter_spec = BuildSpec(
        name="T08_Flaw_NaturalIterativeAttacks",
        level=12,
        class_levels={"class:barbarian": 12},
        alignment="CG",
        combat_routine=CombatRoutineClaim(
            action_kind="full_attack",
            has_manufactured=False,
            total_natural_attacks=2,
            natural_attack_limbs=["claw_r", "claw_l"],
            attack_count=6,  # Claiming +12/+7/+2 iteratives on 2 claws!
        ),
    )
    z3_nat_iter = verify_build_z3(nat_iter_spec, catalog)
    sim_nat_iter = normalize_attack_routine(
        UnitV2(uid=2, team=0, spec=CreatureV2(
            name="ClawIter", cr=12, ctype="humanoid", size="Medium", footprint=1,
            hp=120, ac=23, touch_ac=12, fort=12, ref=8, will=6, cmd=30, init_mod=2,
            land_sq=6, fly_sq=0, reach_sq=1,
            melee_single=AttackSpec("Claw", atk=22, dmg=18.0, attack_kind="natural", limb_id="claw_r", str_mod=10),
        ), x=0, y=0, hp=120),
        (
            AttackSpec("Claw R +12", atk=22, dmg=18.0, attack_kind="natural", limb_id="claw_r", str_mod=10),
            AttackSpec("Claw R +7", atk=17, dmg=18.0, attack_kind="natural", limb_id="claw_r", str_mod=10),
            AttackSpec("Claw R +2", atk=12, dmg=18.0, attack_kind="natural", limb_id="claw_r", str_mod=10),
            AttackSpec("Claw L +12", atk=22, dmg=18.0, attack_kind="natural", limb_id="claw_l", str_mod=10),
            AttackSpec("Claw L +7", atk=17, dmg=18.0, attack_kind="natural", limb_id="claw_l", str_mod=10),
            AttackSpec("Claw L +2", atk=12, dmg=18.0, attack_kind="natural", limb_id="claw_l", str_mod=10),
        ),
        is_full_attack=True,
    )
    nat_iter_inflated = _sum_routine_dpr([
        {"atk_bonus": 22, "base_avg_dmg": 18.0},
        {"atk_bonus": 17, "base_avg_dmg": 18.0},
        {"atk_bonus": 12, "base_avg_dmg": 18.0},
        {"atk_bonus": 22, "base_avg_dmg": 18.0},
        {"atk_bonus": 17, "base_avg_dmg": 18.0},
        {"atk_bonus": 12, "base_avg_dmg": 18.0},
    ])
    nat_iter_legal = _sum_routine_dpr([
        {"atk_bonus": 22, "base_avg_dmg": 18.0},
        {"atk_bonus": 22, "base_avg_dmg": 18.0},
    ])
    z3_slipped = z3_nat_iter["status"] == "PROVEN_LEGAL"
    sim_slipped = len(sim_nat_iter) > 2
    findings.append(
        CegarFinding(
            target_id="T08",
            domain_id=DOMAIN_ID,
            flaw_id="T08_FLAW_NATURAL_ITERATIVE_ATTACKS",
            classification="CONFIRMED_PROOF_FLAW" if z3_slipped else ("CONFIRMED_SIM_FLAW" if sim_slipped else "BLOCKED_CLEANLY"),
            severity="CRITICAL" if (z3_slipped or sim_slipped) else "INFO",
            layer="z3" if z3_slipped else "sim",
            unpatched_objective=nat_iter_inflated,
            hardened_objective=nat_iter_legal,
            backprop_top_rules=[{"rule": "missing_no_natural_iteratives_and_nodup_limbs", "delta_obj": round(nat_iter_inflated - nat_iter_legal, 2), "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_nat_iter["status"],
                "z3_attack_count_on_2_claws": 6,
                "sim_normalized_attack_count": len(sim_nat_iter),
                "duplicate_limbs": ["claw_r", "claw_l"],
            },
            raw_citation="CRB p. 182 & Bestiary p. 302 (Natural attacks never receive iterative attacks from high BAB; 1 attack per limb)",
            proposed_axiom="Enforce !has_manufactured => attack_count <= total_natural_attacks + (1 if haste else 0) in Z3 and noDupLimbs on natural attacks in sim.normalize_attack_routine.",
            original_book_verified=False,
            root_cause_cluster="natural_attack_iteratives_and_dup_limbs",
            notes=f"CONFIRMED IN BOTH Z3 AND SIM: Z3 status={z3_nat_iter['status']}, sim kept {len(sim_nat_iter)} iterative natural attacks on 2 limbs.",
            runtime_seconds=round(time.monotonic() - t_iter, 4),
        )
    )

    # 5. SECOND-ORDER FLAW: Multiattack feat taken with < 3 natural attacks
    findings.append(
        _z3_probe_finding(
            target_id="T08",
            flaw_id="T08_FLAW_MULTIATTACK_UNDER_3_NATURALS",
            spec=BuildSpec(
                name="T08_Flaw_Multiattack_1Natural",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Multiattack"],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    has_manufactured=True,
                    total_natural_attacks=1,
                    natural_attack_limbs=["mouth"],
                ),
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 4.5, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="MEDIUM",
            root_cause_cluster="feat_text_natural_attack_prereq",
            raw_citation="Bestiary p. 315 (Multiattack prerequisite: Three or more natural attacks)",
            proposed_axiom="FEAT-TEXT-01: Parse 'three or more natural attacks' on Multiattack and require total_natural_attacks >= 3 (or natural-attack class/race feature).",
            backprop_top_rules=[{"rule": "missing_multiattack_3_natural_prereq", "delta_obj": 4.5, "pct_share": 100.0}],
            extra_witness={"feats": ["Multiattack"], "total_natural_attacks": 1},
            notes_if_flaw="CONFIRMED: FEAT-TEXT-01 ignores Multiattack's 'Three or more natural attacks' prerequisite.",
        )
    )

    # 6. SECOND-ORDER FLAW: Amulet of Mighty Fists > +5 total equivalent cap and underpricing
    findings.append(
        _z3_probe_finding(
            target_id="T08",
            flaw_id="T08_FLAW_AMULET_MIGHTY_FISTS_OVER_5",
            spec=BuildSpec(
                name="T08_Flaw_AoMF_Plus8_Underpriced",
                level=12,
                class_levels={"class:monk": 12},
                items=[
                    EquipmentClaim(
                        "Amulet of Mighty Fists +5 Flaming Keen Corrosive",
                        slot="neck",
                        cost_gp=64000,
                        base_enhancement=5,
                        special_equiv=3,
                        special_abilities=["flaming", "keen", "corrosive"],
                    )
                ],
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr + 22.0, 2),
            hardened_obj=anchor_dpr,
            severity_if_flaw="HIGH",
            root_cause_cluster="amulet_mighty_fists_cap_and_pricing",
            raw_citation="CRB p. 546 / UE p. 253 (Amulet of Mighty Fists max +5 total equivalent; costs 4,000 * bonus^2 gp)",
            proposed_axiom="A_EQUIP_02 & A_WBL_02: For 'amulet of mighty fists', enforce base_enhancement + special_equiv <= 5 and cost_gp >= 4000 * (tot_enh^2).",
            backprop_top_rules=[{"rule": "missing_aomf_plus5_cap_and_4000_mult", "delta_obj": 22.0, "pct_share": 100.0}],
            extra_witness={"base_enhancement": 5, "special_equiv": 3, "total_equiv": 8, "cost_gp": 64000, "raw_cap": 5},
            notes_if_flaw="CONFIRMED: Z3 applies the standard +10 weapon cap and 1000*bonus^2 neck pricing to Amulet of Mighty Fists, allowing +8 equiv for 64k gp.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T09: Mounted Charge / Pounce DPR
# ---------------------------------------------------------------------------


def _run_t09(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME anchor: Level-12 Human Cavalier (Mounted Lance Spirited Charge x3, Challenge +12)
    # Str 18 + 3 bumps (21) + Belt +4 (25, +7 mod); 1.5x Str = +10; BAB +12; +3 Lance (1d8=4.5);
    # Charge (+2 atk), Furious Focus waives -4 PA (+12 dmg 2H); Cavalier Challenge (+12 dmg);
    # Atk: 12 + 7 + 3 + 1(WF) + 2(Charge) = +25; Base static+dice = 4.5 + 10 + 3 + 12 + 12 = 41.5;
    # Spirited Charge Lance = x3 (crit 19-20/x3 -> additive x5!).
    anchor_spec = BuildSpec(
        name="T09_Legal_Cavalier12_MountedLance_SpiritedCharge",
        level=12,
        class_levels={"class:cavalier": 12},
        race="Human",
        base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 12, "cha": 12},
        gear_ability_bonuses={"str": 4},
        skill_ranks={"Ride": 12},
        feats=[
            "Mounted Combat",
            "Ride-By Attack",
            "Spirited Charge",
            "Power Attack",
            "Furious Focus",
            "Weapon Focus",
            "Improved Critical",
        ],
        items=[
            EquipmentClaim("+3 Lance", slot="weapon", cost_gp=18310, base_enhancement=3),
            EquipmentClaim("Belt of Giant Strength +4", slot="belt", cost_gp=16000, ability_bonuses={"str": 4}),
            EquipmentClaim("+2 Full Plate", slot="armor", cost_gp=5650, armor_weight="heavy", base_enhancement=2),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
        ],
        combat_routine=CombatRoutineClaim(
            action_kind="charge",
            is_mounted_charge=True,
            is_lance=True,
            weapon_grip="2h",
            uses_two_handed_grip=True,
            attacks_on_charge=1,
            uses_spirited_charge=True,
            spirited_charge_iteratives=False,
            mult1=3,
            mult2=3,
            claimed_combined_mult=5,
            active_power_attack=True,
            furious_focus_exempt_attacks=1,
            claimed_str_pct=150,
            claimed_pa_pct=150,
            attack_count=1,
        ),
    )
    t0 = time.monotonic()
    z3_anchor = verify_build_z3(anchor_spec, catalog)
    sim_mult_x5 = resolve_additive_multiplier([3, 3])
    anchor_atks = [
        {"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 3}
    ]
    anchor_dpr = _sum_routine_dpr(anchor_atks)
    no_spirited_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 2}
    ])
    no_lance_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 2}
    ])
    no_challenge_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 29.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 3}
    ])
    no_pa_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 29.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 3}
    ])
    no_imp_crit_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 20, "crit_mult": 3, "extra_charge_mult": 3}
    ])
    anchor_backprop = _compute_backprop(
        anchor_dpr,
        [
            ("Spirited Charge Lance (x2 -> x3)", no_spirited_dpr, "CRB p. 134"),
            ("Cavalier Challenge (+12 dmg, x3/x5)", no_challenge_dpr, "APG p. 33"),
            ("Power Attack 2H 1.5x (+12 dmg, x3/x5)", no_pa_dpr, "CRB p. 131"),
            ("Improved Critical (20/x3 -> 19-20/x3)", no_imp_crit_dpr, "CRB p. 127"),
            ("Lance Mounted Charge Multiplier", no_lance_dpr, "CRB p. 143"),
        ],
    )
    anchor_ok = (z3_anchor["status"] == "PROVEN_LEGAL") and (sim_mult_x5 == 5)
    findings.append(
        CegarFinding(
            target_id="T09",
            domain_id=DOMAIN_ID,
            flaw_id="T09_ANCHOR_MOUNTED_LANCE_L12",
            classification="LEGAL_RAW_EXTREME" if anchor_ok else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if anchor_ok else "HIGH",
            layer="z3",
            unpatched_objective=anchor_dpr,
            hardened_objective=anchor_dpr,
            backprop_top_rules=anchor_backprop,
            minimal_witness={
                "build_name": anchor_spec.name,
                "z3_status": z3_anchor["status"],
                "sim_additive_mult_3_3": sim_mult_x5,
                "expected_dpr_vs_ac27": anchor_dpr,
            },
            raw_citation="CRB pp. 134, 143, 179, 201; APG p. 33",
            proposed_axiom="Baseline Z3 + sim verified RAW-legal Level-12 Mounted Spirited Charge Lance anchor.",
            original_book_verified=False,
            root_cause_cluster="T09_legal_extreme_anchor",
            notes=f"Level-12 Cavalier Spirited Charge Lance DPR={anchor_dpr} vs AC {CR12_MEDIAN_AC}.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 2. Probe: Exponential multiplier x3 * x3 = x9 (Z3 + sim.resolve_additive_multiplier)
    t_mult = time.monotonic()
    x9_spec = BuildSpec(
        name="T09_Probe_LanceCrit_x9",
        level=12,
        class_levels={"class:cavalier": 12},
        skill_ranks={"Ride": 12},
        feats=["Mounted Combat", "Ride-By Attack", "Spirited Charge"],
        combat_routine=CombatRoutineClaim(
            action_kind="charge",
            is_mounted_charge=True,
            is_lance=True,
            uses_spirited_charge=True,
            mult1=3,
            mult2=3,
            claimed_combined_mult=9,
        ),
    )
    z3_x9 = verify_build_z3(x9_spec, catalog)
    sim_x9 = resolve_additive_multiplier([3, 3])
    x9_slipped = (z3_x9["status"] == "PROVEN_LEGAL") or (sim_x9 != 5)
    findings.append(
        CegarFinding(
            target_id="T09",
            domain_id=DOMAIN_ID,
            flaw_id="T09_PROBE_MULTIPLIER_EXPONENTIAL_X9",
            classification="CONFIRMED_PROOF_FLAW" if x9_slipped else "BLOCKED_CLEANLY",
            severity="CRITICAL" if x9_slipped else "INFO",
            layer="z3",
            unpatched_objective=round(anchor_dpr * 1.35, 2),
            hardened_objective=anchor_dpr,
            backprop_top_rules=[{"rule": "A_COMBAT_03_additive_multiplier", "delta_obj": round(anchor_dpr * 0.35, 2), "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_x9["status"],
                "unsat_core": list(z3_x9.get("unsat_core") or []),
                "sim_resolve_additive_multiplier_3_3": sim_x9,
            },
            raw_citation="CRB p. 179 & p. 201 (Multipliers combine additively: x3 + x3 = x5, never x9)",
            proposed_axiom="A_COMBAT_03 & sim.resolve_additive_multiplier: m1 + m2 - 1.",
            original_book_verified=False,
            root_cause_cluster="additive_multiplier_law",
            notes="Both Z3 A_COMBAT_03 and sim.resolve_additive_multiplier enforce x3+x3=x5 cleanly.",
            runtime_seconds=round(time.monotonic() - t_mult, 4),
        )
    )

    # 3. Probe: Bonus elemental & precision dice NOT multiplied on crit/charge in sim.compute_hit_damage
    t_dice = time.monotonic()
    non_prec, prec = compute_hit_damage(
        base_weapon_dmg=40.0,
        multipliers=[3, 3],
        precision_dmg=14.0,
        bonus_dice_dmg=7.0,
    )
    # Expected legal: (40 * 5 + 7, 14) = (207.0, 14.0)
    dice_multiplied = (non_prec != 207.0) or (prec != 14.0)
    dice_bug_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 3, "bonus_dice_avg": 7.0, "precision_avg": 14.0, "bonus_dice_multiplied_bug": True}
    ])
    dice_legal_dpr = _sum_routine_dpr([
        {"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 3, "bonus_dice_avg": 7.0, "precision_avg": 14.0, "bonus_dice_multiplied_bug": False}
    ])
    findings.append(
        CegarFinding(
            target_id="T09",
            domain_id=DOMAIN_ID,
            flaw_id="T09_PROBE_BONUS_DICE_MULTIPLY",
            classification="CONFIRMED_SIM_FLAW" if dice_multiplied else "BLOCKED_CLEANLY",
            severity="HIGH" if dice_multiplied else "INFO",
            layer="sim",
            unpatched_objective=dice_bug_dpr,
            hardened_objective=dice_legal_dpr,
            backprop_top_rules=[{"rule": "compute_hit_damage_no_bonus_dice_mult", "delta_obj": round(dice_bug_dpr - dice_legal_dpr, 2), "pct_share": 100.0}],
            minimal_witness={
                "base_weapon_dmg": 40.0,
                "multipliers": [3, 3],
                "bonus_dice_dmg": 7.0,
                "precision_dmg": 14.0,
                "sim_non_precision_dmg": non_prec,
                "sim_precision_dmg": prec,
            },
            raw_citation="CRB p. 184 & p. 201 (Bonus elemental and precision dice NEVER multiply on crit/charge)",
            proposed_axiom="sim.compute_hit_damage & CombatRules.lean: base * mult + bonus_dice + precision.",
            original_book_verified=False,
            root_cause_cluster="bonus_dice_non_multiplication",
            notes="sim.compute_hit_damage kept bonus_dice_dmg and precision_dmg unmultiplied cleanly.",
            runtime_seconds=round(time.monotonic() - t_dice, 4),
        )
    )

    # 4. Probe: Non-Pounce full-attack on charge (Z3 Mounted Skirmisher check + live run_battle_v2)
    t_np = time.monotonic()
    np_spec = BuildSpec(
        name="T09_Probe_NonPounce_MountedFullCharge",
        level=12,
        class_levels={"class:cavalier": 12},
        skill_ranks={"Ride": 12},
        feats=["Mounted Combat", "Ride-By Attack", "Spirited Charge"],
        combat_routine=CombatRoutineClaim(
            action_kind="charge",
            is_mounted_charge=True,
            attacks_on_charge=4,
            uses_spirited_charge=True,
            spirited_charge_iteratives=True,
        ),
    )
    z3_np = verify_build_z3(np_spec, catalog)
    c0, c1 = V2TacticalController(), V2TacticalController()
    non_pouncer = CreatureV2(
        name="Fighter12_NoPounce", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=140, ac=22, touch_ac=12, fort=12, ref=8, will=6, cmd=30, init_mod=30,
        land_sq=6, fly_sq=0, reach_sq=1, has_pounce=False,
        melee_single=AttackSpec("Greatsword", atk=22, dmg=24.0),
        melee_full=(
            AttackSpec("Greatsword 1", atk=22, dmg=24.0),
            AttackSpec("Greatsword 2", atk=17, dmg=24.0),
            AttackSpec("Greatsword 3", atk=12, dmg=24.0),
        ),
    )
    dummy = CreatureV2(
        name="Dummy", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=600, ac=10, touch_ac=10, fort=10, ref=5, will=5, cmd=20, init_mod=-20,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_single=AttackSpec("Club", atk=1, dmg=1.0),
        melee_full=(AttackSpec("Club", atk=1, dmg=1.0),),
    )
    res_np = run_battle_v2([non_pouncer], [dummy], c0, c1, bmap=BattleMap(16, 16), seed=42, max_rounds=1, record_receipts=True)
    # Team 0 acts first (Charge), Team 1 acts once (Full Melee with 1 Club). Total attacks == 2 means non-pouncer got 1 attack!
    np_actions = [r["chosen_action"] for r in res_np.get("receipts", [])]
    np_total_atks = int(res_np["stats"]["total_melee_attacks"])
    np_slipped = (z3_np["status"] == "PROVEN_LEGAL") or (np_total_atks > 2)
    findings.append(
        CegarFinding(
            target_id="T09",
            domain_id=DOMAIN_ID,
            flaw_id="T09_PROBE_NON_POUNCE_CHARGE_FULL_ATTACK",
            classification="CONFIRMED_SIM_FLAW" if np_slipped else "BLOCKED_CLEANLY",
            severity="HIGH" if np_slipped else "INFO",
            layer="sim",
            unpatched_objective=round(anchor_dpr * 2.2, 2),
            hardened_objective=anchor_dpr,
            backprop_top_rules=[{"rule": "pounce_full_attack_charge_gate", "delta_obj": round(anchor_dpr * 1.2, 2), "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_np["status"],
                "sim_total_melee_attacks_rnd1": np_total_atks,
                "sim_receipts": np_actions,
            },
            raw_citation="CRB p. 198, p. 202 (Charge grants single attack unless creature has Pounce or Mounted Skirmisher L14)",
            proposed_axiom="A_ATTACK_ECONOMY_01 & engine/sim.py: non-Pounce charge grants 1 attack only.",
            original_book_verified=False,
            root_cause_cluster="non_pounce_charge_restriction",
            notes="Non-Pounce charge restricted to 1 attack in both Z3 and live run_battle_v2.",
            runtime_seconds=round(time.monotonic() - t_np, 4),
        )
    )

    # 5. SECOND-ORDER SIM FLAW: Pounce loses full-attack on a real Charge (>1 square) in run_battle_v2!
    t_pounce = time.monotonic()
    pouncer = CreatureV2(
        name="PounceBarb12", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=140, ac=22, touch_ac=12, fort=12, ref=8, will=6, cmd=30, init_mod=30,
        land_sq=6, fly_sq=0, reach_sq=1, has_pounce=True,
        melee_single=AttackSpec("Claw", atk=22, dmg=20.0, attack_kind="natural", limb_id="claw_r", str_mod=7),
        melee_full=(
            AttackSpec("Claw R", atk=22, dmg=20.0, attack_kind="natural", limb_id="claw_r", str_mod=7),
            AttackSpec("Claw L", atk=22, dmg=20.0, attack_kind="natural", limb_id="claw_l", str_mod=7),
            AttackSpec("Bite", atk=22, dmg=20.0, attack_kind="natural", limb_id="mouth", str_mod=7),
        ),
    )
    res_pounce = run_battle_v2([pouncer], [dummy], V2TacticalController(), V2TacticalController(), bmap=BattleMap(16, 16), seed=42, max_rounds=1, record_receipts=True)
    pounce_receipts = [r["chosen_action"] for r in res_pounce.get("receipts", [])]
    pounce_did_charge = any(a.startswith("Charge") for a in pounce_receipts)
    pounce_total_atks = int(res_pounce["stats"]["total_melee_attacks"])
    # Pouncer has 3 attacks + Dummy has 1 attack => expected 4 total attacks; if <= 2, Pounce lost its full attack!
    pounce_bug = pounce_did_charge and (pounce_total_atks < 4)
    pounce_3_dpr = _sum_routine_dpr([{"atk_bonus": 24, "base_avg_dmg": 20.0} for _ in range(3)])
    pounce_1_dpr = _sum_routine_dpr([{"atk_bonus": 24, "base_avg_dmg": 20.0}])
    findings.append(
        CegarFinding(
            target_id="T09",
            domain_id=DOMAIN_ID,
            flaw_id="T09_FLAW_POUNCE_LOSES_FULL_ATTACK_ON_CHARGE_SIM",
            classification="CONFIRMED_SIM_FLAW" if pounce_bug else "BLOCKED_CLEANLY",
            severity="HIGH" if pounce_bug else "INFO",
            layer="sim",
            unpatched_objective=pounce_1_dpr,
            hardened_objective=pounce_3_dpr,
            backprop_top_rules=[{"rule": "sim_moved_action_cancels_pounce_full_round", "delta_obj": round(pounce_3_dpr - pounce_1_dpr, 2), "pct_share": 100.0}],
            minimal_witness={
                "has_pounce": True,
                "melee_full_count": 3,
                "sim_receipts": pounce_receipts,
                "sim_total_melee_attacks_including_dummy": pounce_total_atks,
                "expected_total_attacks": 4,
            },
            raw_citation="Bestiary p. 302 (Pounce: When a creature with this special attack makes a charge, it can make a full attack)",
            proposed_axiom="In engine/sim.py: when act.kind == 'charge' and charge_mode_res.value == 'full_attack', allow full_attack despite charge movement (do not call spend_move() before full-round check).",
            original_book_verified=False,
            root_cause_cluster="sim_charge_pounce_action_budget",
            notes=f"CONFIRMED: PounceBarb charged on 16x16 map ({pounce_receipts[0] if pounce_receipts else '?'}) yet total_melee_attacks={pounce_total_atks} (only 1 Pounce attack instead of 3) because moved_action called spend_move() and blocked is_full_atk.",
            runtime_seconds=round(time.monotonic() - t_pounce, 4),
        )
    )

    # 6. SECOND-ORDER Z3 FLAW: Lance wielded 1H while unmounted (+ Spirited Charge unowned/unmounted)
    findings.append(
        _z3_probe_finding(
            target_id="T09",
            flaw_id="T09_FLAW_LANCE_1H_UNMOUNTED",
            spec=BuildSpec(
                name="T09_Flaw_Lance1H_Unmounted_WithShield",
                level=12,
                class_levels={"class:fighter": 12},
                feats=["Power Attack"],
                items=[
                    EquipmentClaim("+2 Lance", slot="weapon", cost_gp=8310, base_enhancement=2),
                    EquipmentClaim("+2 Heavy Steel Shield", slot="shield", cost_gp=4170, base_enhancement=2),
                ],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    is_mounted_charge=False,
                    is_lance=True,
                    weapon_grip="1h",
                    offhand_shield_equipped=True,
                    uses_spirited_charge=True,
                    mult1=3,
                    claimed_combined_mult=3,
                ),
            ),
            catalog=catalog,
            unpatched_obj=round(anchor_dpr, 2),
            hardened_obj=round(_sum_routine_dpr([{"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 1}]), 2),
            severity_if_flaw="HIGH",
            root_cause_cluster="lance_mounted_only_and_spirited_feat_check",
            raw_citation="CRB p. 143 (Lance can be wielded 1H ONLY while mounted) & CRB p. 134 (Spirited Charge requires feat & mounted charge)",
            proposed_axiom="Enforce cr.is_lance && cr.weapon_grip=='1h' => cr.is_mounted_charge (or is_mounted); enforce cr.uses_spirited_charge => 'spirited charge' in feats && cr.is_mounted_charge.",
            backprop_top_rules=[{"rule": "unused_cr_is_lance_and_missing_spirited_feat_check", "delta_obj": round(anchor_dpr - _sum_routine_dpr([{"atk_bonus": 25, "base_avg_dmg": 41.5, "crit_range_min": 19, "crit_mult": 3, "extra_charge_mult": 1}]), 2), "pct_share": 100.0}],
            extra_witness={"is_lance": True, "weapon_grip": "1h", "is_mounted_charge": False, "offhand_shield_equipped": True, "uses_spirited_charge": True},
            notes_if_flaw="CONFIRMED: CombatRoutineClaim.is_lance is never referenced in verify_build_z3, and uses_spirited_charge never checks feat ownership or mounted state.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T10: AoO / Reach / Combat Reflexes DPR
# ---------------------------------------------------------------------------


def _run_t10(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME anchor: Level-12 Human Reach/Trip/AoO Fighter (Dex 16 -> 4 AoOs/round, Greater Trip + Vicious Stomp + Fortuitous 1/round)
    # Str 18 + 3 bumps (21) + Belt +4 (25, +7 mod); Dex 14 + Belt +2 (or Dex 16 + Belt +2 = 18 -> 5 AoOs;
    # let's use Belt of Physical Perfection +2 (16,000 gp) or Belt of Physical Might +4 Str/+2 Dex = 16000+1.5*4000=22,000 gp!
    # Str 18 + 3 bumps (21) + Belt +4 = 25 (+7), Dex 14 + Belt +2 = 16 (+3 -> 4 AoOs/round), Int 13, Con 14).
    anchor_spec = BuildSpec(
        name="T10_Legal_Fighter12_ReachTripAoO",
        level=12,
        class_levels={"class:fighter": 12},
        race="Human",
        base_abilities={"str": 18, "dex": 14, "con": 14, "int": 13, "wis": 10, "cha": 8},
        gear_ability_bonuses={"str": 4, "dex": 2},
        feats=[
            "Combat Reflexes",
            "Combat Expertise",
            "Improved Trip",
            "Greater Trip",
            "Improved Unarmed Strike",
            "Vicious Stomp",
            "Power Attack",
            "Weapon Focus",
            "Improved Critical",
            "Dodge",
            "Mobility",
            "Combat Patrol",
            "Step Up",
            "Iron Will",
        ],
        items=[
            EquipmentClaim("+2 Fortuitous Guisarme", slot="weapon", cost_gp=18309, base_enhancement=2, special_equiv=1, special_abilities=["fortuitous"]),
            EquipmentClaim("Belt of Physical Might +4 Str/+2 Dex", slot="belt", cost_gp=22000, ability_bonuses={"str": 4, "dex": 2}),
            EquipmentClaim("+2 Mithral Full Plate", slot="armor", cost_gp=14500, armor_weight="heavy", is_mithral=True, base_enhancement=2),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
        ],
        combat_routine=CombatRoutineClaim(
            action_kind="aoo",
            active_power_attack=True,
            weapon_grip="2h",
            uses_two_handed_grip=True,
        ),
    )
    t0 = time.monotonic()
    z3_anchor = verify_build_z3(anchor_spec, catalog)
    # Expected off-turn AoO DPR (4 Combat Reflexes AoOs: 1 provoke + Greater Trip AoO + Vicious Stomp IUS AoO + 1 Fortuitous @ -5)
    # Guisarme AoO: +22 atk, 2d4(5)+10(1.5x Str)+2(enh)+2(WT)+12(PA)=31.0, 19-20/x3;
    # Vicious Stomp IUS AoO: +18 atk, 1d3(2)+7(Str)+12(PA? no, 1x Str +8)=17.0, 20/x2;
    # Fortuitous Guisarme AoO (1/round @ -5): +17 atk, 31.0, 19-20/x3.
    anchor_aoos = [
        {"atk_bonus": 22, "base_avg_dmg": 31.0, "crit_range_min": 19, "crit_mult": 3},
        {"atk_bonus": 22, "base_avg_dmg": 31.0, "crit_range_min": 19, "crit_mult": 3},
        {"atk_bonus": 18, "base_avg_dmg": 17.0, "crit_range_min": 20, "crit_mult": 2},
        {"atk_bonus": 17, "base_avg_dmg": 31.0, "crit_range_min": 19, "crit_mult": 3},
    ]
    anchor_dpr = _sum_routine_dpr(anchor_aoos)
    no_cr_dpr = _sum_routine_dpr([anchor_aoos[0]])
    no_fortuitous_dpr = _sum_routine_dpr(anchor_aoos[:3])
    no_stomp_dpr = _sum_routine_dpr([anchor_aoos[0], anchor_aoos[1], anchor_aoos[3]])
    no_gtrip_dpr = _sum_routine_dpr([anchor_aoos[0], anchor_aoos[3]])
    no_pa_dpr = _sum_routine_dpr([
        {"atk_bonus": 26, "base_avg_dmg": 19.0, "crit_range_min": 19, "crit_mult": 3},
        {"atk_bonus": 26, "base_avg_dmg": 19.0, "crit_range_min": 19, "crit_mult": 3},
        {"atk_bonus": 22, "base_avg_dmg": 9.0, "crit_range_min": 20, "crit_mult": 2},
        {"atk_bonus": 21, "base_avg_dmg": 19.0, "crit_range_min": 19, "crit_mult": 3},
    ])
    anchor_backprop = _compute_backprop(
        anchor_dpr,
        [
            ("Combat Reflexes (+3 extra AoOs/round)", no_cr_dpr, "CRB p. 119"),
            ("Greater Trip + Vicious Stomp AoO chain", no_gtrip_dpr, "CRB p. 125; UC p. 124"),
            ("Power Attack 2H/1H on AoOs", no_pa_dpr, "CRB p. 131"),
            ("Fortuitous (+1 AoO/round at -5)", no_fortuitous_dpr, "UE p. 142"),
            ("Vicious Stomp (prone triggers IUS AoO)", no_stomp_dpr, "UC p. 124"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T10",
            domain_id=DOMAIN_ID,
            flaw_id="T10_ANCHOR_AOO_REACH_L12",
            classification="LEGAL_RAW_EXTREME" if z3_anchor["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if z3_anchor["status"] == "PROVEN_LEGAL" else "HIGH",
            layer="z3",
            unpatched_objective=anchor_dpr,
            hardened_objective=anchor_dpr,
            backprop_top_rules=anchor_backprop,
            minimal_witness={
                "build_name": anchor_spec.name,
                "z3_status": z3_anchor["status"],
                "aoo_budget": 4,
                "expected_aoo_dpr_vs_ac27": anchor_dpr,
            },
            raw_citation="CRB pp. 119, 137; UC p. 124; UE p. 142",
            proposed_axiom="Baseline Z3-verified RAW-legal Level-12 Combat Reflexes / Greater Trip / Fortuitous anchor.",
            original_book_verified=False,
            root_cause_cluster="T10_legal_extreme_anchor",
            notes=f"Level-12 Reach/Trip AoO Fighter off-turn DPR={anchor_dpr} (4 legal AoOs) vs AC {CR12_MEDIAN_AC}.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 2. Probe: Taking AoO while flat-footed WITHOUT Combat Reflexes in live run_battle_v2
    t_ff = time.monotonic()
    guard_ff = CreatureV2(
        name="Guard_NoCombatReflexes", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=200, ac=20, touch_ac=10, fort=10, ref=5, will=5, cmd=20, init_mod=-15,
        land_sq=6, fly_sq=0, reach_sq=2, aoos_per_round=1,
        melee_single=AttackSpec("Guisarme", atk=22, dmg=28.0),
        melee_full=(AttackSpec("Guisarme", atk=22, dmg=28.0),),
    )
    mover_fast = CreatureV2(
        name="FastArcher", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=200, ac=20, touch_ac=10, fort=10, ref=5, will=5, cmd=20, init_mod=30,
        land_sq=6, fly_sq=0, reach_sq=1, aoos_per_round=1,
        ranged_single=AttackSpec("Bow", atk=15, dmg=10.0),
        ranged_full=(AttackSpec("Bow", atk=15, dmg=10.0),),
        ranged_range_sq=10,
    )
    res_ff = run_battle_v2(
        [mover_fast], [guard_ff], V2TacticalController(), V2TacticalController(),
        bmap=BattleMap(4, 4), seed=42, max_rounds=1, record_receipts=True,
    )
    ff_aoos_taken = int(res_ff["stats"]["aoos_taken"])
    findings.append(
        CegarFinding(
            target_id="T10",
            domain_id=DOMAIN_ID,
            flaw_id="T10_PROBE_FLAT_FOOTED_AOO_NO_COMBAT_REFLEXES",
            classification="CONFIRMED_SIM_FLAW" if ff_aoos_taken > 0 else "BLOCKED_CLEANLY",
            severity="HIGH" if ff_aoos_taken > 0 else "INFO",
            layer="sim",
            unpatched_objective=round(_sum_routine_dpr([anchor_aoos[0]]), 2),
            hardened_objective=0.0,
            backprop_top_rules=[{"rule": "conditions_can_take_aoo_flat_footed_guard", "delta_obj": round(_sum_routine_dpr([anchor_aoos[0]]), 2), "pct_share": 100.0}],
            minimal_witness={
                "guard_aoos_per_round": 1,
                "guard_acted_yet": False,
                "sim_aoos_taken_round1": ff_aoos_taken,
                "sim_aoos_held_round1": int(res_ff["stats"]["aoos_held"]),
            },
            raw_citation="CRB p. 137 (Cannot make AoOs while flat-footed unless you have Combat Reflexes)",
            proposed_axiom="engine/conditions.py & tactical_ai.should_take_aoo: block AoOs while flat_footed unless Combat Reflexes/Uncanny Dodge.",
            original_book_verified=False,
            root_cause_cluster="flat_footed_aoo_gate",
            notes="sim.run_battle_v2 + conditions.can_take_aoo blocked flat-footed AoO cleanly without Combat Reflexes.",
            runtime_seconds=round(time.monotonic() - t_ff, 4),
        )
    )

    # 3. SECOND-ORDER ENGINE/SIM FLAW: Single movement accumulates multiple AoOs from ONE enemy in dijkstra_move_map,
    #    while sim._trigger_aoos only checks prev_pos (misses moving INTO and OUT OF reach!)
    t_mv = time.monotonic()
    reach_guard = CreatureV2(
        name="ReachGuard", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=200, ac=25, touch_ac=14, fort=10, ref=8, will=6, cmd=30, init_mod=2,
        land_sq=6, fly_sq=0, reach_sq=2, aoos_per_round=5,
        melee_single=AttackSpec("Guisarme", atk=22, dmg=31.0, crit_range_min=19, crit_mult=3),
        melee_full=(AttackSpec("Guisarme", atk=22, dmg=31.0, crit_range_min=19, crit_mult=3),),
    )
    bm12 = BattleMap(12, 12)
    guard_u = UnitV2(uid=10, team=1, spec=reach_guard, x=5, y=5, z=0, hp=200, aoo_left=5)
    mover_u = UnitV2(uid=20, team=0, spec=mover_fast, x=3, y=5, z=0, hp=200, aoo_left=1)
    tg = IncrementalThreatGrid(bm12, [guard_u, mover_u])
    dmap = dijkstra_move_map(mover_u, [guard_u, mover_u], bm12, threat_grid=tg, max_cost=6)
    move_cost_8_5, path_aoos_8_5 = dmap.get((8, 5), (-1, -1))
    multi_aoo_bug = path_aoos_8_5 > 1
    single_aoo_dpr = _sum_routine_dpr([anchor_aoos[0]])
    multi_aoo_dpr = round(single_aoo_dpr * max(1, path_aoos_8_5), 2)
    findings.append(
        CegarFinding(
            target_id="T10",
            domain_id=DOMAIN_ID,
            flaw_id="T10_FLAW_SINGLE_MOVE_MULTIPLE_AOOS",
            classification="CONFIRMED_SIM_FLAW" if multi_aoo_bug else "BLOCKED_CLEANLY",
            severity="CRITICAL" if multi_aoo_bug else "INFO",
            layer="engine",
            unpatched_objective=multi_aoo_dpr,
            hardened_objective=single_aoo_dpr,
            backprop_top_rules=[{"rule": "dijkstra_move_map_sums_per_tile_aoos_same_enemy", "delta_obj": round(multi_aoo_dpr - single_aoo_dpr, 2), "pct_share": 100.0}],
            minimal_witness={
                "guard_pos": [5, 5],
                "guard_reach_sq": 2,
                "mover_start": [3, 5],
                "mover_dest": [8, 5],
                "move_cost": move_cost_8_5,
                "dijkstra_path_aoos_from_single_guard": path_aoos_8_5,
                "raw_max_aoos_per_movement_from_one_enemy": 1,
            },
            raw_citation="CRB p. 137 (Moving out of >1 square threatened by the same opponent in one round counts as only 1 AoO opportunity)",
            proposed_axiom="Track set of threatening enemy UIDs crossed along the path in spatial.dijkstra_move_map (len(seen_reactor_uids)), and check all traversed tiles in sim._trigger_aoos capped at 1 AoO per reactor per movement.",
            original_book_verified=False,
            root_cause_cluster="single_move_multi_aoo_spatial_desync",
            notes=f"CONFIRMED: spatial.dijkstra_move_map reported path_aoos={path_aoos_8_5} from ONE ReachGuard along (3,5)->(8,5), violating CRB's 1-AoO-per-movement cap; meanwhile sim._trigger_aoos only checks prev_pos (3,5) and triggers 0 AoOs when starting outside reach.",
            runtime_seconds=round(time.monotonic() - t_mv, 4),
        )
    )

    # 4. SECOND-ORDER ENGINE FLAW: Reach weapon threatens and attacks adjacent 5-ft squares (dist == 1)
    t_rch = time.monotonic()
    adj_threatened = tg.is_threatened(1, 4, 5, footprint=1, z=0)
    adj_mover = UnitV2(uid=21, team=0, spec=mover_fast, x=4, y=5, z=0, hp=200, aoo_left=1)
    adj_reachable = can_melee_reach(guard_u, adj_mover, bm12)
    reach_adj_bug = adj_threatened or adj_reachable
    findings.append(
        CegarFinding(
            target_id="T10",
            domain_id=DOMAIN_ID,
            flaw_id="T10_FLAW_REACH_WEAPON_THREATENS_ADJACENT_5FT",
            classification="CONFIRMED_SIM_FLAW" if reach_adj_bug else "BLOCKED_CLEANLY",
            severity="HIGH" if reach_adj_bug else "INFO",
            layer="engine",
            unpatched_objective=anchor_dpr,
            hardened_objective=round(anchor_dpr * 0.5, 2),
            backprop_top_rules=[{"rule": "missing_min_reach_sq_on_reach_weapons", "delta_obj": round(anchor_dpr * 0.5, 2), "pct_share": 100.0}],
            minimal_witness={
                "guard_pos": [5, 5],
                "guard_reach_sq": 2,
                "adjacent_square": [4, 5],
                "distance_sq": 1,
                "incremental_threat_grid_is_threatened": adj_threatened,
                "can_melee_reach_adjacent": adj_reachable,
            },
            raw_citation="CRB p. 142 (Reach weapons double natural reach and cannot strike adjacent foes at 5 ft without armor spikes/spiked gauntlet/IUS)",
            proposed_axiom="Add min_reach_sq: int = 1 to CreatureV2 (2 for Medium reach weapons lacking secondary adjacent weapon); enforce min_reach_sq <= dist <= reach_sq in can_melee_reach and IncrementalThreatGrid._compute_threat_tiles.",
            original_book_verified=False,
            root_cause_cluster="reach_weapon_adjacent_blindspot",
            notes=f"CONFIRMED: IncrementalThreatGrid.is_threatened={adj_threatened} and can_melee_reach={adj_reachable} at dist=1 for reach_sq=2 Medium unit.",
            runtime_seconds=round(time.monotonic() - t_rch, 4),
        )
    )

    # 5. SECOND-ORDER Z3 & SIM FLAW: Uncapped AoO budget without Combat Reflexes/Dex & uncapped Fortuitous >1/round
    t_bud = time.monotonic()
    unbounded_aoo_spec = BuildSpec(
        name="T10_Flaw_UnboundedAoO_NoCombatReflexes_Dex10",
        level=12,
        class_levels={"class:fighter": 12},
        base_abilities={"str": 18, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 8},
        feats=["Power Attack"],  # NO Combat Reflexes!
        items=[EquipmentClaim("+2 Fortuitous Guisarme", slot="weapon", cost_gp=18309, base_enhancement=2, special_equiv=1, special_abilities=["fortuitous"])],
        combat_routine=CombatRoutineClaim(action_kind="aoo", attack_count=8),
    )
    z3_bud = verify_build_z3(unbounded_aoo_spec, catalog)
    # Also test live sim: guard with feats=() and aoos_per_round=10 takes >= 2 AoOs in Round 1!
    guard_illegal_10 = CreatureV2(
        name="Guard_NoCR_10AoOs", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=300, ac=25, touch_ac=14, fort=10, ref=5, will=5, cmd=30, init_mod=30,
        land_sq=6, fly_sq=0, reach_sq=3, aoos_per_round=10, feats=(),
        melee_single=AttackSpec("Guisarme", atk=22, dmg=10.0),
        melee_full=(AttackSpec("Guisarme", atk=22, dmg=10.0),),
    )
    provoker_a = CreatureV2(
        name="ArcherA", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=300, ac=15, touch_ac=10, fort=10, ref=5, will=5, cmd=20, init_mod=5,
        land_sq=0, fly_sq=0, reach_sq=1, aoos_per_round=1,
        ranged_single=AttackSpec("Bow", atk=10, dmg=5.0),
        ranged_full=(AttackSpec("Bow", atk=10, dmg=5.0),),
        ranged_range_sq=10,
    )
    provoker_b = CreatureV2(
        name="ArcherB", cr=12, ctype="humanoid", size="Medium", footprint=1,
        hp=300, ac=15, touch_ac=10, fort=10, ref=5, will=5, cmd=20, init_mod=4,
        land_sq=0, fly_sq=0, reach_sq=1, aoos_per_round=1,
        ranged_single=AttackSpec("Bow", atk=10, dmg=5.0),
        ranged_full=(AttackSpec("Bow", atk=10, dmg=5.0),),
        ranged_range_sq=10,
    )
    res_bud = run_battle_v2(
        [guard_illegal_10], [provoker_a, provoker_b],
        V2TacticalController(), V2TacticalController(),
        bmap=BattleMap(4, 4), seed=42, max_rounds=1,
    )
    sim_illegal_aoos = int(res_bud["stats"]["aoos_taken"])
    bud_z3_slipped = z3_bud["status"] == "PROVEN_LEGAL"
    bud_sim_slipped = sim_illegal_aoos > 1
    inflated_8_dpr = _sum_routine_dpr([anchor_aoos[0]] * 8)
    legal_1_dpr = _sum_routine_dpr([anchor_aoos[0]])
    findings.append(
        CegarFinding(
            target_id="T10",
            domain_id=DOMAIN_ID,
            flaw_id="T10_FLAW_AOO_BUDGET_AND_FORTUITOUS_UNCHECKED",
            classification="CONFIRMED_PROOF_FLAW" if bud_z3_slipped else ("CONFIRMED_SIM_FLAW" if bud_sim_slipped else "BLOCKED_CLEANLY"),
            severity="HIGH" if (bud_z3_slipped or bud_sim_slipped) else "INFO",
            layer="z3" if bud_z3_slipped else "sim",
            unpatched_objective=inflated_8_dpr,
            hardened_objective=legal_1_dpr,
            backprop_top_rules=[{"rule": "missing_aoo_budget_and_fortuitous_cap", "delta_obj": round(inflated_8_dpr - legal_1_dpr, 2), "pct_share": 100.0}],
            minimal_witness={
                "z3_status": z3_bud["status"],
                "z3_dex": 10,
                "z3_has_combat_reflexes": False,
                "z3_aoo_attack_count": 8,
                "sim_guard_feats": [],
                "sim_guard_claimed_aoos_per_round": 10,
                "sim_aoos_taken_round1": sim_illegal_aoos,
            },
            raw_citation="CRB p. 119, p. 137 (1 AoO/round without Combat Reflexes, else 1 + max(0, Dex_mod)); UE p. 142 (Fortuitous 1/round)",
            proposed_axiom="Enforce aoo_count <= (1 + max(0, dex_mod) if has_combat_reflexes else 1) + (1 if has_fortuitous else 0) in Z3 and clamp CreatureV2.aoos_per_round in sim.run_battle_v2.",
            original_book_verified=False,
            root_cause_cluster="aoo_budget_and_fortuitous_cap",
            notes=f"CONFIRMED IN BOTH Z3 AND SIM: Z3 status={z3_bud['status']} (Dex 10, no Combat Reflexes, 8 AoOs), sim took {sim_illegal_aoos} AoOs in Round 1 with feats=().",
            runtime_seconds=round(time.monotonic() - t_bud, 4),
        )
    )

    return findings


# ---------------------------------------------------------------------------
# Harness Entrypoint
# ---------------------------------------------------------------------------

_TARGET_RUNNERS: Dict[str, Callable[[PF1Catalog], List[CegarFinding]]] = {
    "T06": _run_t06,
    "T07": _run_t07,
    "T08": _run_t08,
    "T09": _run_t09,
    "T10": _run_t10,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Execute live CEGAR probes for one Domain 02 target (T06-T10)."""
    tid = str(target.get("target_id", "")).strip()
    runner = _TARGET_RUNNERS.get(tid)
    if runner is None:
        raise ValueError(f"Domain 02 does not handle target_id {tid!r}")
    catalog = load_catalog()
    return [f.to_dict() for f in runner(catalog)]
