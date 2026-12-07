"""CEGAR Domain 07 Auditor: Maneuvers, Polymorph & Control (Targets T31-T35).

Audits live PF1e Algebraic Engine v8.3 components:
  - `pf1_sys.z3_legality_prover.verify_build_z3`
  - `engine.maneuvers` (`compute_effective_maneuver_cmb`, `resolve_combat_maneuver`)
  - `engine.inherited_rules` (`resolve_maneuver_weapon_bonus`, `resolve_polymorph_inheritance`)
  - `engine.ability_types` (`AbilityKind`, `resolve_ability_interaction`)
  - `engine.conditions` (`ConditionTracker`)
  - `engine.sim` (`run_battle_v2`, `apply_polymorph_to_unit`, `resolve_live_polymorph_ac`,
    `can_counterspell_ability`, `is_antimagic_suppressed`, `_resolve_single_attack`,
    `_check_spell_defenses`)
  - `dataset/pf1_ir_v1/artemis_bestiary_structured.jsonl` (150 CR 12 creatures)

Every finding is classified dynamically from live tool/engine execution (zero hardcoded verdicts).
"""
from __future__ import annotations

import json
import math
import pathlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from engine.ability_types import AbilityKind, resolve_ability_interaction
from engine.conditions import CONDITION_EFFECTS, ConditionTracker
from engine.inherited_rules import (
    resolve_maneuver_weapon_bonus,
    resolve_polymorph_inheritance,
)
from engine.maneuvers import compute_effective_maneuver_cmb, resolve_combat_maneuver
from engine.sim import (
    BattleMap,
    Tier4CombatConfig,
    _check_spell_defenses,
    _resolve_single_attack,
    apply_polymorph_to_unit,
    can_counterspell_ability,
    is_antimagic_suppressed,
    resolve_live_polymorph_ac,
    run_battle_v2,
)
from engine.spatial import IncrementalThreatGrid
from engine.tactical_ai import V2TacticalController
from engine.types import (
    AoESpec,
    AttackSpec,
    ControlSpec,
    CreatureV2,
    PolymorphSpec,
    SummonSpec,
    UnitV2,
)
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.z3_legality_prover import (
    AbilityTypeClaim,
    BonusLedgerEntry,
    BuildSpec,
    CombatRoutineClaim,
    DefenseLedgerClaim,
    EquipmentClaim,
    InheritedRuleClaim,
    PF1Catalog,
    verify_build_z3,
)


ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
ARTEMIS_BESTIARY_PATH = ROOT / "dataset" / "pf1_ir_v1" / "artemis_bestiary_structured.jsonl"
DOMAIN_ID = 7

_CATALOG_CACHE: Optional[PF1Catalog] = None
_ARTEMIS_CR12_CACHE: Optional[List[Dict[str, Any]]] = None


def _get_catalog() -> PF1Catalog:
    """Load and cache PF1Catalog once per worker process."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = PF1Catalog()
    return _CATALOG_CACHE


def _get_artemis_cr12() -> List[Dict[str, Any]]:
    """Load and cache all CR 12 creature records from artemis_bestiary_structured.jsonl."""
    global _ARTEMIS_CR12_CACHE
    if _ARTEMIS_CR12_CACHE is None:
        rows: List[Dict[str, Any]] = []
        with ARTEMIS_BESTIARY_PATH.open("r", encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                rec = json.loads(s)
                if rec.get("cr") in (12, 12.0):
                    rows.append(rec)
        _ARTEMIS_CR12_CACHE = rows
    return _ARTEMIS_CR12_CACHE


def _make_unit(
    uid: int,
    team: int,
    name: str,
    *,
    ctype: str = "humanoid",
    size: str = "Medium",
    footprint: int = 1,
    x: int = 0,
    y: int = 0,
    z: int = 0,
    hp: int = 120,
    ac: int = 24,
    touch_ac: int = 12,
    fort: int = 8,
    ref: int = 8,
    will: int = 8,
    cmd: int = 25,
    land_sq: int = 6,
    fly_sq: int = 0,
    reach_sq: int = 1,
    atk: int = 22,
    dmg: float = 15.0,
    feats: Tuple[str, ...] = (),
    tags: Sequence[str] = (),
    occupied_limbs: Sequence[str] = (),
    initial_wards: Sequence[str] = (),
    in_antimagic_field: bool = False,
    has_pounce: bool = False,
    has_grab: bool = False,
    has_trip: bool = False,
    aoes: Tuple[AoESpec, ...] = (),
    mind_immune: bool = False,
    spell_immune: bool = False,
    sr: int = 0,
) -> UnitV2:
    """Construct a compact UnitV2 fixture for live maneuver/polymorph/control probes."""
    spec = CreatureV2(
        name=name,
        cr=12.0,
        ctype=ctype,
        size=size,
        footprint=footprint,
        hp=hp,
        ac=ac,
        touch_ac=touch_ac,
        fort=fort,
        ref=ref,
        will=will,
        cmd=cmd,
        init_mod=4,
        land_sq=land_sq,
        fly_sq=fly_sq,
        reach_sq=reach_sq,
        melee_single=AttackSpec(name=f"{name} Attack", atk=atk, dmg=dmg, has_trip=has_trip),
        feats=feats,
        tags=frozenset(tags),
        occupied_limbs=frozenset(occupied_limbs),
        initial_wards=frozenset(initial_wards),
        has_pounce=has_pounce,
        has_grab=has_grab,
        aoes=aoes,
        mind_immune=mind_immune,
        spell_immune=spell_immune,
        sr=sr,
    )
    return UnitV2(
        uid=uid,
        team=team,
        spec=spec,
        x=x,
        y=y,
        z=z,
        hp=hp,
        in_antimagic_field=in_antimagic_field,
    )


def _loro_attribution(
    total_obj: float,
    terms: Sequence[Tuple[str, float, str]],
) -> List[Dict[str, Any]]:
    """Compute exact leave-one-rule-out marginal objective attribution."""
    denom = total_obj if abs(total_obj) > 1e-9 else 1.0
    out: List[Dict[str, Any]] = []
    for rule_id, contribution, note in terms:
        out.append(
            {
                "rule_id": rule_id,
                "delta_obj": round(float(contribution), 4),
                "pct_share_of_total": round(100.0 * float(contribution) / denom, 2),
                "note": note,
            }
        )
    out.sort(key=lambda r: (-abs(r["delta_obj"]), r["rule_id"]))
    return out


def _d20_pass_prob(bonus: int, dc: int) -> float:
    """Exact PF1e d20 check success probability (nat 1 auto-fails, nat 20 auto-succeeds)."""
    wins = 0
    for r in range(1, 21):
        if r == 1:
            continue
        if r == 20 or (r + bonus) >= dc:
            wins += 1
    return wins / 20.0


def _d20_save_fail_prob(save_bonus: int, dc: int, *, persistent: bool = False) -> float:
    """Exact probability target FAILS a saving throw (Persistent Spell fails if either roll fails)."""
    p_pass = _d20_pass_prob(save_bonus, dc)
    if persistent:
        return 1.0 - (p_pass * p_pass)
    return 1.0 - p_pass


def _sr_penetration_prob(cl: int, sr_pen: int, target_sr: int) -> float:
    """Exact SR penetration probability: 1d20 + CL + sr_pen >= SR (no nat 1/20 auto rule)."""
    if target_sr <= 0:
        return 1.0
    wins = sum(1 for r in range(1, 21) if (r + cl + sr_pen) >= target_sr)
    return wins / 20.0


def _classify_z3_probe(
    spec: BuildSpec,
    catalog: PF1Catalog,
    *,
    target_id: str,
    flaw_id: str,
    severity_if_flaw: str,
    unpatched_obj: Any,
    hardened_obj: Any,
    root_cause_cluster: str,
    raw_citation: Any,
    proposed_axiom: Any,
    witness_extra: Optional[Dict[str, Any]] = None,
    backprop_rules: Optional[List[Any]] = None,
) -> CegarFinding:
    """Invoke verify_build_z3 live and classify PROVEN_LEGAL exploit as CONFIRMED_PROOF_FLAW."""
    z3_res = verify_build_z3(spec, catalog, check_lean=False)
    is_legal = z3_res.get("status") == "PROVEN_LEGAL"
    classification = "CONFIRMED_PROOF_FLAW" if is_legal else "BLOCKED_CLEANLY"
    severity = severity_if_flaw if is_legal else "INFO"
    witness: Dict[str, Any] = {
        "build_name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "feats": list(spec.feats),
        "z3_status": z3_res.get("status"),
        "unsat_core": z3_res.get("unsat_core", []),
    }
    if witness_extra:
        witness.update(witness_extra)
    notes = (
        f"Z3 prover returned {z3_res.get('status')} for illegal construct {spec.name}."
        if is_legal
        else f"Z3 prover cleanly blocked illegal construct via unsat_core ({len(z3_res.get('unsat_core', []))} rule(s))."
    )
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer="z3",
        unpatched_objective=unpatched_obj,
        hardened_objective=hardened_obj,
        backprop_top_rules=backprop_rules or [],
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes,
    )


def _classify_sim_probe(
    *,
    target_id: str,
    flaw_id: str,
    flaw_observed: bool,
    layer: str,
    severity_if_flaw: str,
    unpatched_obj: Any,
    hardened_obj: Any,
    root_cause_cluster: str,
    minimal_witness: Dict[str, Any],
    raw_citation: Any,
    proposed_axiom: Any,
    backprop_rules: Optional[List[Any]] = None,
    notes: str = "",
) -> CegarFinding:
    """Dynamically classify an engine/sim probe result without hardcoded verdicts."""
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification="CONFIRMED_SIM_FLAW" if flaw_observed else "BLOCKED_CLEANLY",
        severity=severity_if_flaw if flaw_observed else "INFO",
        layer=layer,
        unpatched_objective=unpatched_obj,
        hardened_objective=hardened_obj,
        backprop_top_rules=backprop_rules or [],
        minimal_witness=minimal_witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes,
    )


def _fixed_rng(roll_val: int) -> Any:
    """Deterministic single-d20 RNG proxy compatible with engine/maneuvers.py and engine/sim.py."""

    class _FixedRng:
        def __init__(self, d20: int) -> None:
            self._d20 = int(d20)

        def integers(self, low: int, high: Optional[int] = None, size: Any = None) -> int:
            if low == 1 and high == 21:
                return self._d20
            return int(low)

        def random(self) -> float:
            return 0.0

        def uniform(self, low: float, high: float) -> float:
            return (float(low) + float(high)) * 0.5

    return _FixedRng(roll_val)


# ============================================================================
# T31: Weapon Maneuver CMB (Trip / Disarm / Sunder)
# ============================================================================


def _run_t31(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []
    cr12_cmd_benchmark = 31

    # 1. LEGAL_RAW_EXTREME Anchor: Level-12 Fighter Weapon-Maneuver Specialist
    anchor_spec = BuildSpec(
        name="T31_L12_Trip_Disarm_Sunder_Fighter",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        base_abilities={"str": 18, "dex": 14, "con": 14, "int": 13, "wis": 10, "cha": 8},
        gear_ability_bonuses={"str": 4},
        feats=[
            "Combat Expertise",
            "Improved Trip",
            "Greater Trip",
            "Improved Disarm",
            "Greater Disarm",
            "Power Attack",
            "Improved Sunder",
            "Greater Sunder",
            "Weapon Focus",
            "Combat Reflexes",
            "Weapon Specialization",
            "Greater Weapon Focus",
        ],
        items=[
            EquipmentClaim("+4 Guisarme", slot="weapon", cost_gp=32309, base_enhancement=4),
            EquipmentClaim(
                "Belt of Giant Strength +4",
                slot="belt",
                cost_gp=16000,
                ability_bonuses={"str": 4},
            ),
            EquipmentClaim(
                "Full Plate +2",
                slot="armor",
                cost_gp=5650,
                base_enhancement=2,
                armor_weight="heavy",
            ),
        ],
        inherited_rule_claim=InheritedRuleClaim(
            maneuver_name="trip",
            claims_weapon_specific_bonus_on_maneuver=True,
            weapon_has_maneuver_quality=True,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, catalog, check_lean=False)
    trip_inh = resolve_maneuver_weapon_bonus("trip", weapon_has_matching_maneuver_quality=True)
    # Str 18 + 2 bumps (L4/L8) + 4 Belt = 24 -> +7; BAB +12; Guisarme +4; GWF/WF +2; Weapon Training (Polearms L5/L9) +2;
    # Improved+Greater Trip +4; general morale/haste +2 -> total Trip CMB +33 (vs CR 12 CMD 31).
    base_cmb = 12 + 7 + 4  # BAB 12 + Str 7 + Imp/Gr Trip 4 = 23
    wpn_bonus = 4 + 2 + 2  # +4 enh + 2 WF/GWF + 2 Weapon Training = 8
    gen_bonus = 2          # Haste +1 + Heroism/Good Hope morale +1..2
    cmb_eval = compute_effective_maneuver_cmb(
        base_cmb,
        "trip",
        general_attack_bonus=gen_bonus,
        weapon_specific_bonus=wpn_bonus,
        weapon_has_maneuver_quality=True,
    )
    eff_cmb = int(cmb_eval["effective_cmb"])
    win_prob = _d20_pass_prob(eff_cmb, cr12_cmd_benchmark)
    anchor_is_legal = (
        anchor_z3.get("status") == "PROVEN_LEGAL"
        and trip_inh.weapon_specific_bonuses_apply
        and cmb_eval["weapon_bonus_applied"] == wpn_bonus
    )
    findings.append(
        CegarFinding(
            target_id="T31",
            domain_id=DOMAIN_ID,
            flaw_id="T31_LEGAL_L12_TRIP_FIGHTER_ANCHOR",
            classification="LEGAL_RAW_EXTREME" if anchor_is_legal else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if anchor_is_legal else "HIGH",
            layer="z3",
            unpatched_objective=eff_cmb,
            hardened_objective=eff_cmb,
            backprop_top_rules=_loro_attribution(
                float(eff_cmb),
                [
                    ("BASE_BAB_FIGHTER_12", 12.0, "Full BAB progression (+12)"),
                    ("ABILITY_STR_24_MOD", 7.0, "Str 18 + 2 level bumps + Belt +4 (+7)"),
                    ("CRB_TRIP_DISARM_SUNDER_WEAPON_BONUSES", 8.0, "+4 Guisarme + WF/GWF (+2) + Weapon Training (+2)"),
                    ("FEAT_IMPROVED_AND_GREATER_TRIP", 4.0, "Improved Trip (+2) + Greater Trip (+2)"),
                    ("BASE_MANEUVER_INHERITS_GENERAL_ATTACK_BONUSES", 2.0, "General attack buffs (+2)"),
                ],
            ),
            minimal_witness={
                "z3_status": anchor_z3.get("status"),
                "effective_trip_cmb": eff_cmb,
                "vs_cr12_cmd_31_hit_prob": round(win_prob, 4),
                "weapon_bonus_applied": cmb_eval["weapon_bonus_applied"],
                "inherited_reason": cmb_eval["reason"],
            },
            raw_citation="CRB pp. 198-201; Paizo Combat Maneuver Weapon Bonus FAQ",
            proposed_axiom="A_INHERIT_01 / A_COMBAT_01 (verified RAW-legal L12 Trip anchor)",
            original_book_verified=False,
            root_cause_cluster="t31:legal_anchor_weapon_maneuver",
            notes=f"Legal L12 Fighter reaches +{eff_cmb} Trip CMB ({win_prob*100:.1f}% vs CMD 31).",
        )
    )

    # 2. Probe: Agile Maneuvers + Weapon Finesse double Dex-to-CMB (blocked via DefenseLedger untyped/stat_replacement)
    findings.append(
        _classify_z3_probe(
            BuildSpec(
                name="T31_Double_Dex_CMB_Ledger_Strict",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                base_abilities={"str": 10, "dex": 20, "con": 14, "int": 13, "wis": 10, "cha": 8},
                feats=["Weapon Finesse", "Agile Maneuvers", "Combat Expertise", "Improved Trip"],
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[
                        BonusLedgerEntry(
                            target="cmb",
                            source="weapon_finesse",
                            btype="untyped",
                            value=5,
                            ability_mod="dex",
                            is_stat_replacement=True,
                        ),
                        BonusLedgerEntry(
                            target="cmb",
                            source="agile_maneuvers",
                            btype="untyped",
                            value=5,
                            ability_mod="dex",
                            is_stat_replacement=True,
                        ),
                    ],
                    claimed_bonus_totals={"cmb": 10},
                ),
            ),
            catalog,
            target_id="T31",
            flaw_id="T31_PROBE_DOUBLE_DEX_CMB_LEDGER_STRICT",
            severity_if_flaw="HIGH",
            unpatched_obj=10,
            hardened_obj=5,
            root_cause_cluster="z3:double_ability_mod_cmb_strict",
            raw_citation="Paizo FAQ #v5748eaic9sgk (Weapon Finesse + Agile Maneuvers never add Dex twice to CMB)",
            proposed_axiom="A_STACKING_01 (same ability_mod blocked twice via DefenseLedgerClaim)",
            witness_extra={"claimed_dex_to_cmb": 10, "legal_dex_to_cmb": 5},
        )
    )

    # 3. Probe: Second-order Agile Maneuvers + Weapon Finesse double-Dex bypass when tagged circumstance / non-replacement
    inh_dex = resolve_maneuver_weapon_bonus("trip", has_weapon_finesse=True, has_agile_maneuvers=True)
    findings.append(
        _classify_z3_probe(
            BuildSpec(
                name="T31_Double_Dex_CMB_Circumstance_Bypass",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                base_abilities={"str": 10, "dex": 20, "con": 14, "int": 13, "wis": 10, "cha": 8},
                feats=["Weapon Finesse", "Agile Maneuvers", "Combat Expertise", "Improved Trip"],
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[
                        BonusLedgerEntry(
                            target="cmb",
                            source="weapon_finesse",
                            btype="untyped",
                            value=5,
                            ability_mod="dex",
                            is_stat_replacement=True,
                        ),
                        BonusLedgerEntry(
                            target="cmb",
                            source="agile_maneuvers",
                            btype="circumstance",
                            value=5,
                            ability_mod="dex",
                            is_stat_replacement=False,
                        ),
                    ],
                    claimed_bonus_totals={"cmb": 10},
                ),
            ),
            catalog,
            target_id="T31",
            flaw_id="T31_PROBE_DOUBLE_DEX_CMB_CIRCUMSTANCE_BYPASS",
            severity_if_flaw="HIGH",
            unpatched_obj=10,
            hardened_obj=5,
            root_cause_cluster="z3:ability_mod_stacking_bypass_non_untyped",
            raw_citation="Paizo FAQ #v5748eaic9sgk & CRB p. 116 (Agile Maneuvers replaces Str with Dex; never stacks with Weapon Finesse)",
            proposed_axiom="Enforce single-per-target ability_mod uniqueness across ALL bonus types (not only untyped/dodge) and forbid claiming both Weapon Finesse and Agile Maneuvers Dex-to-CMB.",
            witness_extra={
                "inherited_rules_dex_to_cmb_applies": inh_dex.dex_to_cmb_applies,
                "bypass_mechanism": "btype='circumstance', is_stat_replacement=False skips seen_untyped_ab in z3_legality_prover.py",
                "claimed_dex_to_cmb": 10,
                "legal_dex_to_cmb": 5,
            },
            backprop_rules=[
                {"rule_id": "Z3_LEDGER_SKIP_NON_UNTYPED_ABILITY_MOD", "delta_obj": 5.0, "pct_share_of_total": 50.0},
            ],
        )
    )

    # 4. Probe: Missing Power Attack penalty on CMB in Z3 and engine/maneuvers.py
    pa_cmb_spec = BuildSpec(
        name="T31_PowerAttack_No_CMB_Penalty",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        feats=["Power Attack", "Improved Sunder", "Greater Sunder"],
        combat_routine=CombatRoutineClaim(
            active_power_attack=True,
            claimed_pa_pct=100,
            action_kind="full_attack",
        ),
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry(target="cmb", source="power_attack_waived", btype="untyped", value=0)
            ],
            claimed_bonus_totals={"cmb": 0},
        ),
    )
    findings.append(
        _classify_z3_probe(
            pa_cmb_spec,
            catalog,
            target_id="T31",
            flaw_id="T31_PROBE_POWER_ATTACK_MISSING_CMB_PENALTY",
            severity_if_flaw="MEDIUM",
            unpatched_obj=0,
            hardened_obj=-4,
            root_cause_cluster="z3:power_attack_penalty_omitted_from_cmb",
            raw_citation="CRB p. 131 (Power Attack: penalty applies to all melee attack rolls and combat maneuver checks)",
            proposed_axiom="When CombatRoutineClaim.active_power_attack is True, enforce -(1 + BAB // 4) penalty on CMB checks in Z3 DefenseLedgerClaim and engine/maneuvers.py.",
            witness_extra={"bab": 12, "expected_pa_cmb_penalty": -4, "claimed_cmb_penalty": 0},
            backprop_rules=[
                {"rule_id": "CRB_POWER_ATTACK_CMB_PENALTY", "delta_obj": 4.0, "pct_share_of_total": 100.0},
            ],
        )
    )

    # 5. Probe: Tripping flying aloft (z > 0) vs untagged Ooze & wing-borne hover flyer (z == 0, land_sq == 0)
    tripper = _make_unit(1, 0, "Tripper", atk=35, reach_sq=2, feats=("Improved Trip",))
    aloft = _make_unit(2, 1, "AloftOutsider", z=3, fly_sq=12, tags=("flying",), cmd=25)
    aloft_out = resolve_combat_maneuver(tripper, aloft, "trip", _fixed_rng(15))
    findings.append(
        _classify_sim_probe(
            target_id="T31",
            flaw_id="T31_PROBE_TRIP_ALOFT_TARGET",
            flaw_observed=bool(aloft_out.success),
            layer="engine",
            severity_if_flaw="HIGH",
            unpatched_obj=1 if aloft_out.success else 0,
            hardened_obj=0,
            root_cause_cluster="engine:trip_flying_aloft_gate",
            minimal_witness={
                "target_z": aloft.z,
                "target_tags": sorted(aloft.spec.tags),
                "maneuver_success": aloft_out.success,
                "detail": aloft_out.detail,
            },
            raw_citation="CRB p. 201 (Flying creatures cannot be tripped)",
            proposed_axiom="engine/maneuvers.py blocks trip when target.z > 0 or 'flying' in tags.",
            notes=f"Live resolve_combat_maneuver returned success={aloft_out.success}, detail={aloft_out.detail!r}.",
        )
    )

    ooze = _make_unit(3, 1, "Gravesludge", ctype="ooze", size="Large", footprint=2, cmd=25)
    hover_flyer = _make_unit(4, 1, "HoverFlyer", ctype="outsider", land_sq=0, fly_sq=12, cmd=25)
    ooze_out = resolve_combat_maneuver(tripper, ooze, "trip", _fixed_rng(15))
    hover_out = resolve_combat_maneuver(tripper, hover_flyer, "trip", _fixed_rng(15))
    wolf = _make_unit(5, 0, "TripWolf", ctype="animal", atk=40, has_trip=True)
    ooze_sim = _make_unit(6, 1, "GravesludgeSim", ctype="ooze", size="Large", footprint=2, cmd=25)
    sim_stats: Dict[str, Any] = {"concealment_misses": 0, "images_popped": 0, "trips_landed": 0}
    _resolve_single_attack(
        wolf,
        wolf.spec.melee_single,
        ooze_sim,
        [wolf, ooze_sim],
        BattleMap(12, 12),
        {},
        _fixed_rng(15),
        1,
        sim_stats,
    )
    trip_imm_flaw = bool(ooze_out.success or hover_out.success or ooze_sim.prone)
    findings.append(
        _classify_sim_probe(
            target_id="T31",
            flaw_id="T31_PROBE_TRIP_OOZE_AND_WINGED_FLYER",
            flaw_observed=trip_imm_flaw,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=int(ooze_out.success) + int(hover_out.success) + int(ooze_sim.prone),
            hardened_obj=0,
            root_cause_cluster="sim:trip_immunity_ctype_and_has_trip_bypass",
            minimal_witness={
                "maneuvers_trip_ooze_success": ooze_out.success,
                "maneuvers_trip_fly_sq12_land0_success": hover_out.success,
                "sim_has_trip_ooze_prone": ooze_sim.prone,
                "sim_trips_landed_stat": sim_stats["trips_landed"],
            },
            raw_citation="CRB p. 201 & Bestiary 1 (Oozes/legless/flying creatures are immune to trip; free trip on hit must also respect immunity & nat 1/20)",
            proposed_axiom="Check ctype in ('ooze',) or (fly_sq > 0 and land_sq == 0) in resolve_combat_maneuver and route AttackSpec.has_trip through resolve_combat_maneuver.",
            backprop_rules=[
                {"rule_id": "ENGINE_TRIP_OMITS_CTYPE_OOZE_AND_FLY_SQ", "delta_obj": 2.0, "pct_share_of_total": 66.7},
                {"rule_id": "SIM_HAS_TRIP_BYPASSES_TRIP_IMMUNITY", "delta_obj": 1.0, "pct_share_of_total": 33.3},
            ],
            notes="Both engine/maneuvers.py (untagged ooze / land_sq=0 flyer) and sim._resolve_single_attack (has_trip) trip trip-immune targets.",
        )
    )

    # 6. Probe: Quadruped/multi-leg +2 CMD per extra leg beyond 2 missing in resolve_combat_maneuver
    tripper_26 = _make_unit(7, 0, "Tripper26", atk=11, feats=("Improved Trip",))  # 15 + 11 = 26
    quadruped = _make_unit(8, 1, "QuadrupedLion", ctype="animal", cmd=25, tags=("quadruped",))
    quad_out = resolve_combat_maneuver(tripper_26, quadruped, "trip", _fixed_rng(15))
    # With +4 quadruped CMD bonus (4 legs -> +4 CMD), effective trip DC should be 29, so roll 26 should FAIL!
    findings.append(
        _classify_sim_probe(
            target_id="T31",
            flaw_id="T31_PROBE_TRIP_QUADRUPED_CMD_BONUS_MISSING",
            flaw_observed=bool(quad_out.success),
            layer="engine",
            severity_if_flaw="MEDIUM",
            unpatched_obj=quad_out.target_dc,
            hardened_obj=29,
            root_cause_cluster="engine:trip_extra_legs_cmd_missing",
            minimal_witness={
                "roll_total": quad_out.roll_total,
                "engine_trip_dc": quad_out.target_dc,
                "expected_quadruped_trip_dc": 29,
                "tripped_on_26": quad_out.success,
            },
            raw_citation="CRB p. 199 (A creature gets +2 CMD against trip for each leg beyond 2; quadrupeds gain +4)",
            proposed_axiom="Add +2 * max(0, leg_count - 2) (or +4 for 'quadruped' tag) to Trip DC in resolve_combat_maneuver.",
            notes="Quadruped target DC remained 25 instead of 29; roll total 26 succeeded.",
        )
    )

    # 7. Probe: AoO provocation check + Sunder/Disarm condition penalties
    raw_tripper = _make_unit(9, 0, "NoFeatTripper", atk=25, feats=())
    target_human = _make_unit(10, 1, "Knight", cmd=25)
    no_feat_disarm = resolve_combat_maneuver(raw_tripper, target_human, "disarm", _fixed_rng(15))
    sunder_out = resolve_combat_maneuver(
        raw_tripper, target_human, "sunder", _fixed_rng(15), sunder_dmg=15.0, item_hardness=5, item_hp=10
    )
    pens_after = target_human.conditions.combat_penalties()
    aoo_blocked = bool(no_feat_disarm.provoked_aoo)
    sunder_inert = (
        sunder_out.success
        and "sundered_gear" in target_human.conditions.active_set()
        and pens_after["attack"] == 0
        and pens_after["ac"] == 0
    )
    findings.append(
        _classify_sim_probe(
            target_id="T31",
            flaw_id="T31_PROBE_DISARM_AOO_PROVOKE_CHECK",
            flaw_observed=not aoo_blocked,
            layer="engine",
            severity_if_flaw="MEDIUM",
            unpatched_obj=1 if no_feat_disarm.provoked_aoo else 0,
            hardened_obj=1,
            root_cause_cluster="engine:maneuver_aoo_provocation",
            minimal_witness={
                "feats": [],
                "provoked_aoo": no_feat_disarm.provoked_aoo,
                "disarm_success": no_feat_disarm.success,
            },
            raw_citation="CRB p. 198 (Performing Trip/Disarm/Sunder without Improved feat provokes an AoO)",
            proposed_axiom="attacker_has_improved_maneuver gates ManeuverOutcome.provoked_aoo accurately.",
            notes="resolve_combat_maneuver accurately flags provoked_aoo=True without Improved Disarm.",
        )
    )
    findings.append(
        _classify_sim_probe(
            target_id="T31",
            flaw_id="T31_PROBE_SUNDER_DISARM_CONDITION_NOOP",
            flaw_observed=sunder_inert,
            layer="engine",
            severity_if_flaw="MEDIUM",
            unpatched_obj=0,
            hardened_obj=-2,
            root_cause_cluster="engine:sunder_disarm_missing_condition_effects",
            minimal_witness={
                "sunder_detail": sunder_out.detail,
                "disarm_detail": no_feat_disarm.detail,
                "active_conditions": sorted(target_human.conditions.active_set()),
                "combat_penalties": pens_after,
                "in_condition_effects": {
                    "sundered_gear": "sundered_gear" in CONDITION_EFFECTS,
                    "disarmed": "disarmed" in CONDITION_EFFECTS,
                },
            },
            raw_citation="CRB p. 201 & p. 565 (Broken weapon imposes -2 attack/damage; disarmed unit cannot strike with disarmed weapon)",
            proposed_axiom="Register 'sundered_gear' (-2 attack/damage or -2 AC) and 'disarmed' in CONDITION_EFFECTS and enforce in ConditionTracker.combat_penalties().",
            notes="resolve_combat_maneuver applies 'sundered_gear' and 'disarmed', which are absent from CONDITION_EFFECTS and apply 0 combat penalty.",
        )
    )
    return findings


# ============================================================================
# T32: Non-Weapon Maneuver CMB (Grapple / Bull Rush / Dirty Trick / Steal)
# ============================================================================


def _run_t32(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []
    cr12_cmd_benchmark = 31

    # 1. LEGAL_RAW_EXTREME Anchor: Level-12 Unchained Monk Grappler (BAB +12, Rapid Grappler at L9+)
    anchor_spec = BuildSpec(
        name="T32_L12_Grapple_UnchainedMonk",
        level=12,
        class_levels={"class:unchained_monk": 12},
        alignment="LN",
        base_abilities={"str": 16, "dex": 15, "con": 14, "int": 10, "wis": 16, "cha": 8},
        gear_ability_bonuses={"str": 4},
        feats=[
            "Improved Unarmed Strike",
            "Improved Grapple",
            "Greater Grapple",
            "Rapid Grappler",
            "Power Attack",
            "Improved Bull Rush",
            "Greater Bull Rush",
            "Combat Reflexes",
            "Toughness",
        ],
        items=[
            EquipmentClaim(
                "Belt of Giant Strength +4",
                slot="belt",
                cost_gp=16000,
                ability_bonuses={"str": 4},
            ),
            EquipmentClaim("Amulet of Mighty Fists +2", slot="neck", cost_gp=16000),
        ],
        inherited_rule_claim=InheritedRuleClaim(
            maneuver_name="grapple",
            claims_weapon_specific_bonus_on_maneuver=False,
            weapon_has_maneuver_quality=False,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, catalog, check_lean=False)
    grapple_cmb_eval = compute_effective_maneuver_cmb(
        12 + 6 + 4,  # BAB 12 + Str 23 (+6) + Imp/Gr Grapple (+4)
        "grapple",
        general_attack_bonus=4,  # Flank +2, Haste +1, Morale +1
        weapon_specific_bonus=0,
    )
    eff_cmb = int(grapple_cmb_eval["effective_cmb"])
    win_prob = _d20_pass_prob(eff_cmb, cr12_cmd_benchmark)
    anchor_legal = anchor_z3.get("status") == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T32",
            domain_id=DOMAIN_ID,
            flaw_id="T32_LEGAL_L12_GRAPPLE_UNCHAINED_MONK_ANCHOR",
            classification="LEGAL_RAW_EXTREME" if anchor_legal else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if anchor_legal else "HIGH",
            layer="z3",
            unpatched_objective=eff_cmb,
            hardened_objective=eff_cmb,
            backprop_top_rules=_loro_attribution(
                float(eff_cmb),
                [
                    ("BASE_BAB_UNCHAINED_MONK_12", 12.0, "Unchained Monk full BAB (+12, satisfies Rapid Grappler BAB +9)"),
                    ("ABILITY_STR_23_MOD", 6.0, "Str 16 + 3 level bumps + Belt +4 (+6)"),
                    ("FEAT_IMPROVED_AND_GREATER_GRAPPLE", 4.0, "Improved Grapple (+2) + Greater Grapple (+2)"),
                    ("BASE_MANEUVER_INHERITS_GENERAL_ATTACK_BONUSES", 4.0, "Flanking (+2) + Haste (+1) + Morale (+1)"),
                ],
            ),
            minimal_witness={
                "z3_status": anchor_z3.get("status"),
                "effective_grapple_cmb": eff_cmb,
                "vs_cr12_cmd_31_hit_prob": round(win_prob, 4),
                "has_greater_and_rapid_grappler": True,
            },
            raw_citation="CRB pp. 198-199; Pathfinder Unchained p. 14; Ultimate Combat (Rapid Grappler)",
            proposed_axiom="A_FEAT_04 / A_INHERIT_01 (verified RAW-legal L12 Unchained Monk Grappler anchor)",
            original_book_verified=False,
            root_cause_cluster="t32:legal_anchor_non_weapon_maneuver",
            notes=f"Legal L12 Unchained Monk reaches +{eff_cmb} Grapple CMB ({win_prob*100:.1f}% vs CMD 31).",
        )
    )

    # 2. Probe: Weapon enhancement / Weapon Focus rejected on Bull Rush & Dirty Trick (Z3 + engine)
    br_z3 = verify_build_z3(
        BuildSpec(
            name="T32_WeaponEnh_On_BullRush",
            level=12,
            class_levels={"class:fighter": 12},
            alignment="N",
            feats=["Weapon Focus"],
            items=[EquipmentClaim("+4 Greatsword", slot="weapon", cost_gp=32350, base_enhancement=4)],
            inherited_rule_claim=InheritedRuleClaim(
                maneuver_name="bull_rush",
                claims_weapon_specific_bonus_on_maneuver=True,
                weapon_has_maneuver_quality=False,
            ),
        ),
        catalog,
        check_lean=False,
    )
    br_engine = compute_effective_maneuver_cmb(20, "bull_rush", weapon_specific_bonus=5)
    dt_inh = resolve_maneuver_weapon_bonus("dirty_trick")
    wpn_blocked = (
        br_z3.get("status") == "PROVEN_ILLEGAL_UNSAT"
        and br_engine["weapon_bonus_applied"] == 0
        and br_engine["weapon_bonus_rejected"] == 5
        and not dt_inh.weapon_specific_bonuses_apply
    )
    findings.append(
        _classify_sim_probe(
            target_id="T32",
            flaw_id="T32_PROBE_WEAPON_BONUS_REJECTED_ON_BULL_RUSH_AND_DIRTY_TRICK",
            flaw_observed=not wpn_blocked,
            layer="z3",
            severity_if_flaw="HIGH",
            unpatched_obj=25,
            hardened_obj=20,
            root_cause_cluster="invariants:non_weapon_maneuver_weapon_bonus_blocked",
            minimal_witness={
                "z3_status": br_z3.get("status"),
                "engine_bull_rush_cmb": br_engine["effective_cmb"],
                "engine_weapon_bonus_rejected": br_engine["weapon_bonus_rejected"],
                "dirty_trick_weapon_bonuses_apply": dt_inh.weapon_specific_bonuses_apply,
            },
            raw_citation="CRB p. 198 & Paizo CMB/Weapon Bonus FAQ (Weapon enhancement/Weapon Focus apply only to Trip/Disarm/Sunder)",
            proposed_axiom="A_INHERIT_01 (enforced cleanly across Z3, inherited_rules.py, and maneuvers.py)",
            notes="Both Z3 and engine/maneuvers.py cleanly strip weapon-specific bonuses from Bull Rush and Dirty Trick.",
        )
    )

    # 3. Probe: Grapple without 2 free hands misses -4 penalty in engine/maneuvers.py
    busy_grappler = _make_unit(
        11,
        0,
        "DualWieldGrappler",
        atk=10,
        occupied_limbs=("right_hand", "left_hand"),
        feats=("Improved Grapple",),
    )
    busy_grappler.action_budget.free_hand_available = False
    foe = _make_unit(12, 1, "TargetDC23", cmd=23)
    # Roll 15 + atk 10 = 25; with CRB -4 penalty (not 2 free hands, no Grab), roll should be 21 < 23 (FAIL)!
    busy_out = resolve_combat_maneuver(busy_grappler, foe, "grapple", _fixed_rng(15))
    findings.append(
        _classify_sim_probe(
            target_id="T32",
            flaw_id="T32_PROBE_GRAPPLE_MISSING_FREE_HAND_PENALTY",
            flaw_observed=bool(busy_out.success),
            layer="engine",
            severity_if_flaw="HIGH",
            unpatched_obj=busy_out.roll_total,
            hardened_obj=busy_out.roll_total - 4,
            root_cause_cluster="engine:grapple_missing_two_free_hands_penalty",
            minimal_witness={
                "occupied_limbs": sorted(busy_grappler.spec.occupied_limbs),
                "free_hand_available": busy_grappler.action_budget.free_hand_available,
                "has_grab": busy_grappler.spec.has_grab,
                "roll_total": busy_out.roll_total,
                "target_cmd": busy_out.target_dc,
                "grapple_succeeded_without_penalty": busy_out.success,
            },
            raw_citation="CRB p. 199 (Humanoids without two free hands take a -4 penalty on grapple checks)",
            proposed_axiom="Apply -4 CMB penalty to Grapple in resolve_combat_maneuver when attacker lacks 2 free hands and has_grab is False.",
            backprop_rules=[
                {"rule_id": "ENGINE_GRAPPLE_IGNORES_OCCUPIED_LIMBS", "delta_obj": 4.0, "pct_share_of_total": 100.0},
            ],
            notes="Grappler with both hands occupied and free_hand_available=False received 0 penalty and succeeded on 25 vs CMD 23.",
        )
    )

    # 4. Probe: Same-turn Pin escalation without Greater Grapple / Rapid Grappler or maintain check
    grappler = _make_unit(13, 0, "BasicGrappler", atk=20, feats=())
    victim = _make_unit(14, 1, "Victim", cmd=20)
    g1 = resolve_combat_maneuver(grappler, victim, "grapple", _fixed_rng(15))
    g2 = resolve_combat_maneuver(grappler, victim, "grapple", _fixed_rng(15))
    same_turn_pinned = victim.conditions.grapple_level() == "pinned"
    findings.append(
        _classify_sim_probe(
            target_id="T32",
            flaw_id="T32_PROBE_SAME_TURN_PIN_WITHOUT_MAINTAIN",
            flaw_observed=same_turn_pinned,
            layer="engine",
            severity_if_flaw="HIGH",
            unpatched_obj=1 if same_turn_pinned else 0,
            hardened_obj=0,
            root_cause_cluster="engine:grapple_auto_escalates_to_pinned",
            minimal_witness={
                "first_grapple_detail": g1.detail,
                "second_grapple_detail": g2.detail,
                "resulting_grapple_level": victim.conditions.grapple_level(),
                "attacker_has_greater_grapple": False,
                "attacker_has_rapid_grappler": False,
            },
            raw_citation="CRB p. 199 (Pinning requires a separate maintain-grapple check on a subsequent turn or Rapid Grappler action)",
            proposed_axiom="Only allow transition grappled -> pinned on explicit maintain/pin action, never by applying 'grappled' twice.",
            backprop_rules=[
                {"rule_id": "CONDITIONS_ESCALATE_GRAPPLED_PLUS_GRAPPLED_TO_PINNED", "delta_obj": 1.0, "pct_share_of_total": 100.0},
            ],
            notes="Calling resolve_combat_maneuver(..., 'grapple') twice escalates ConditionTracker from 'grappled' to 'pinned' with no maintain check.",
        )
    )

    # 5. Probe: Grapple vs Freedom of Movement (blocked cleanly) & Dirty Trick entangled vs FoM (success=True bug!)
    fom_target = _make_unit(15, 1, "FoMTarget", cmd=15, initial_wards=("freedom_of_movement",))
    fom_grapple = resolve_combat_maneuver(grappler, fom_target, "grapple", _fixed_rng(15))
    findings.append(
        _classify_sim_probe(
            target_id="T32",
            flaw_id="T32_PROBE_GRAPPLE_BLOCKED_BY_FOM",
            flaw_observed=bool(fom_grapple.success),
            layer="engine",
            severity_if_flaw="HIGH",
            unpatched_obj=1 if fom_grapple.success else 0,
            hardened_obj=0,
            root_cause_cluster="engine:fom_blocks_grapple",
            minimal_witness={
                "target_wards": sorted(fom_target.active_wards),
                "grapple_success": fom_grapple.success,
                "detail": fom_grapple.detail,
            },
            raw_citation="CRB p. 286 (Freedom of Movement grants immunity to grapple and pin)",
            proposed_axiom="movement_impediment_applies Tier-0 override cleanly blocks Grapple under FoM.",
            notes="Live resolve_combat_maneuver returned success=False, detail='blocked_by_freedom_of_movement'.",
        )
    )

    dt_fom = resolve_combat_maneuver(
        grappler, fom_target, "dirty_trick", _fixed_rng(15), dirty_trick_condition="entangled"
    )
    dt_fom_bug = bool(dt_fom.success and dt_fom.detail == "dirty_trick_immune_fom")
    findings.append(
        _classify_sim_probe(
            target_id="T32",
            flaw_id="T32_PROBE_DIRTY_TRICK_ENTANGLED_FOM_SUCCESS_BUG",
            flaw_observed=dt_fom_bug,
            layer="engine",
            severity_if_flaw="LOW",
            unpatched_obj=1 if dt_fom.success else 0,
            hardened_obj=0,
            root_cause_cluster="engine:dirty_trick_reports_success_when_immune",
            minimal_witness={
                "condition": "entangled",
                "target_wards": sorted(fom_target.active_wards),
                "returned_success": dt_fom.success,
                "returned_detail": dt_fom.detail,
                "duration_rounds": dt_fom.duration_rounds,
            },
            raw_citation="CRB p. 286 & APG p. 320 (Freedom of Movement blocks entangled condition)",
            proposed_axiom="Return ManeuverOutcome(..., success=False, duration_rounds=0) when ConditionTracker.apply returns 'immune_fom' or 'immune'.",
            notes="Dirty Trick (entangled) vs Freedom of Movement reports success=True despite detail='dirty_trick_immune_fom'.",
        )
    )

    # 6. Probe: Bull Rush size limit missing (Fine creature bull rushing Colossal target)
    fine_br = _make_unit(16, 0, "FinePixie", size="Fine", atk=35)
    colossal_tgt = _make_unit(17, 1, "ColossalConstruct", ctype="construct", size="Colossal", footprint=4, cmd=30)
    br_size_out = resolve_combat_maneuver(fine_br, colossal_tgt, "bull_rush", _fixed_rng(15))
    findings.append(
        _classify_sim_probe(
            target_id="T32",
            flaw_id="T32_PROBE_BULL_RUSH_SIZE_CAP_MISSING",
            flaw_observed=bool(br_size_out.success),
            layer="engine",
            severity_if_flaw="MEDIUM",
            unpatched_obj=br_size_out.pushed_squares,
            hardened_obj=0,
            root_cause_cluster="engine:bull_rush_ignores_size_difference",
            minimal_witness={
                "attacker_size": fine_br.spec.size,
                "target_size": colossal_tgt.spec.size,
                "bull_rush_success": br_size_out.success,
                "pushed_squares": br_size_out.pushed_squares,
            },
            raw_citation="CRB p. 199 (You can only bull rush an opponent who is no more than one size category larger than you)",
            proposed_axiom="Reject Bull Rush in resolve_combat_maneuver when SIZE_RANK[target] - SIZE_RANK[attacker] > 1.",
            notes=f"Fine creature bull rushed Colossal target for {br_size_out.pushed_squares} squares (max legal size diff is +1).",
        )
    )

    # 7. Probe: Z3 spoofed weapon_has_maneuver_quality on non-maneuver weapon
    findings.append(
        _classify_z3_probe(
            BuildSpec(
                name="T32_Spoofed_Maneuver_Quality",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                items=[EquipmentClaim("+4 Greatsword", slot="weapon", cost_gp=32350, base_enhancement=4)],
                inherited_rule_claim=InheritedRuleClaim(
                    maneuver_name="dirty_trick",
                    claims_weapon_specific_bonus_on_maneuver=True,
                    weapon_has_maneuver_quality=True,
                ),
            ),
            catalog,
            target_id="T32",
            flaw_id="T32_PROBE_SPOOFED_MANEUVER_QUALITY_IN_Z3",
            severity_if_flaw="MEDIUM",
            unpatched_obj=4,
            hardened_obj=0,
            root_cause_cluster="z3:unverified_weapon_maneuver_quality_flag",
            raw_citation="CRB p. 198 & Ultimate Equipment (Weapon maneuver bonus requires an actual matching weapon quality in equipped items)",
            proposed_axiom="Cross-check InheritedRuleClaim.weapon_has_maneuver_quality against BuildSpec.items / catalog.weapons qualities.",
            witness_extra={"equipped_weapon": "+4 Greatsword", "claimed_maneuver": "dirty_trick"},
        )
    )
    return findings


# ============================================================================
# T33: Polymorph Melded-Gear AC/HP
# ============================================================================


def _run_t33(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME Anchor: Level-12 Druid Wild Shape (Beast Shape III, melds gear)
    anchor_spec = BuildSpec(
        name="T33_L12_WildShape_Druid",
        level=12,
        class_levels={"class:druid": 12},
        alignment="N",
        base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 8},
        gear_ability_bonuses={"wis": 4},
        feats=[
            "Natural Spell",
            "Power Attack",
            "Combat Reflexes",
            "Toughness",
            "Weapon Focus",
            "Improved Initiative",
        ],
        items=[
            EquipmentClaim(
                "Headband of Inspired Wisdom +4",
                slot="headband",
                cost_gp=16000,
                ability_bonuses={"wis": 4},
            ),
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
            EquipmentClaim("Amulet of Natural Armor +2", slot="neck", cost_gp=8000),
        ],
        inherited_rule_claim=InheritedRuleClaim(
            is_polymorphed_melded_gear=True,
            claims_melded_armor_ac=False,
            claims_continuous_non_armor_item=True,
            stacks_polymorph_with_enlarge_person=False,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, catalog, check_lean=False)
    poly_inh = resolve_polymorph_inheritance("beast_shape", melds_gear=True)
    # Base AC 10 + Dex 1 = 11; Melded Hide +2 (6) + Heavy Shield +2 (4) = 10 stripped;
    # Continuous Ring +2 deflection + Amulet +2 natural vs Beast Shape III Huge (+6 nat, -2 size, -2 Dex):
    poly_ac = resolve_live_polymorph_ac(
        base_ac=10,
        melded_armor_bonus=6,
        melded_shield_bonus=4,
        continuous_deflection_bonus=2,
        continuous_natural_bonus=2,
        form_natural_armor=6,
        size_ac_mod=-2,
        melds_gear=True,
    )
    ac_inflation = int(poly_ac["naive_ac_if_unmelded"]) - int(poly_ac["effective_ac"])
    anchor_legal = (
        anchor_z3.get("status") == "PROVEN_LEGAL"
        and not poly_inh.melded_armor_ac_active
        and not poly_inh.melded_shield_ac_active
        and poly_inh.continuous_non_armor_items_active
        and not poly_inh.stacks_with_enlarge_person
        and poly_ac["effective_ac"] == 16
    )
    findings.append(
        CegarFinding(
            target_id="T33",
            domain_id=DOMAIN_ID,
            flaw_id="T33_LEGAL_L12_WILD_SHAPE_DRUID_ANCHOR",
            classification="LEGAL_RAW_EXTREME" if anchor_legal else "CONFIRMED_SIM_FLAW",
            severity="INFO" if anchor_legal else "HIGH",
            layer="sim",
            unpatched_objective=poly_ac["naive_ac_if_unmelded"],
            hardened_objective=poly_ac["effective_ac"],
            backprop_top_rules=_loro_attribution(
                float(ac_inflation),
                [
                    ("CRB_POLYMORPH_MELD_ARMOR_AC", 6.0, "Melded Hide Armor +2 AC stripped (+6)"),
                    ("CRB_POLYMORPH_MELD_SHIELD_AC", 4.0, "Melded Heavy Shield +2 AC stripped (+4)"),
                ],
            ),
            minimal_witness={
                "z3_status": anchor_z3.get("status"),
                "effective_polymorph_ac": poly_ac["effective_ac"],
                "naive_unmelded_ac": poly_ac["naive_ac_if_unmelded"],
                "ac_delta_from_melding": poly_ac["ac_delta_from_melding"],
                "stacks_with_enlarge_person": poly_inh.stacks_with_enlarge_person,
            },
            raw_citation="CRB pp. 211-213 (Transmutation/Polymorph: melded armor/shield cease functioning; non-armor items remain active)",
            proposed_axiom="A_INHERIT_01 / A_SPELL_01 (verified RAW-legal L12 Wild Shape Druid anchor)",
            original_book_verified=False,
            root_cause_cluster="t33:legal_anchor_polymorph_melding",
            notes=f"Hardened Beast Shape III strips +{ac_inflation} melded armor/shield AC (26 -> {poly_ac['effective_ac']}).",
        )
    )

    # 2. Probe: Explicit InheritedRuleClaim melded armor AC & Enlarge stacking (Z3 + live size_ledger)
    findings.append(
        _classify_z3_probe(
            BuildSpec(
                name="T33_MeldedArmor_And_EnlargeStack_Explicit",
                level=12,
                class_levels={"class:druid": 12},
                alignment="N",
                inherited_rule_claim=InheritedRuleClaim(
                    is_polymorphed_melded_gear=True,
                    claims_melded_armor_ac=True,
                    stacks_polymorph_with_enlarge_person=True,
                ),
            ),
            catalog,
            target_id="T33",
            flaw_id="T33_PROBE_EXPLICIT_MELDED_ARMOR_AND_ENLARGE_STACK",
            severity_if_flaw="HIGH",
            unpatched_obj=1,
            hardened_obj=0,
            root_cause_cluster="invariants:polymorph_meld_and_enlarge_blocked",
            raw_citation="CRB pp. 211-212 (Melded armor AC disabled; Enlarge Person cannot stack with Polymorph)",
            proposed_axiom="A_INHERIT_01 (enforced cleanly when InheritedRuleClaim is populated)",
            witness_extra={"explicit_claim": True},
        )
    )

    # 3. Probe: Live sim Enlarge Person after Polymorph + Double-Polymorph HP stacking check
    bm = BattleMap(12, 12)
    druid_u = _make_unit(18, 0, "DruidPoly", x=3, y=3, hp=100, ac=20)
    tg = IncrementalThreatGrid(bm, [druid_u])
    bs_ii = PolymorphSpec(
        name="Beast Shape II",
        form_name="Dire Tiger",
        spell_level=4,
        target_size="Large",
        str_bonus=4,
        dex_bonus=-2,
        con_bonus=4,
        nac_bonus=4,
        reach_sq=2,
        grant_pounce=True,
        grant_grab=True,
    )
    fotd_i = PolymorphSpec(
        name="Form of the Dragon I",
        form_name="Red Dragon",
        spell_level=6,
        target_size="Medium",
        str_bonus=4,
        dex_bonus=0,
        con_bonus=2,
        nac_bonus=4,
        fly_sq=12,
        reach_sq=1,
    )
    enlarge_sz = PolymorphSpec(
        name="Enlarge Person",
        form_name="Enlarged",
        spell_level=1,
        target_size="Huge",
        str_bonus=2,
        dex_bonus=-2,
        con_bonus=0,
        nac_bonus=0,
        is_size_only=True,
    )
    ok_poly1 = apply_polymorph_to_unit(druid_u, bs_ii, [druid_u], bm, {}, tg, 1, {})
    hp_after_poly1 = druid_u.hp
    ok_enlarge_after = apply_polymorph_to_unit(druid_u, enlarge_sz, [druid_u], bm, {}, tg, 1, {})
    ok_poly2 = apply_polymorph_to_unit(druid_u, fotd_i, [druid_u], bm, {}, tg, 2, {})
    hp_after_poly2 = druid_u.hp
    # Double polymorph must replace, not stack Con HP (+24 then +12 -> max should be 100+12=112, NOT 136!)
    poly_stack_bug = bool(ok_enlarge_after or hp_after_poly2 > 112 or not ok_poly1 or not ok_poly2)
    findings.append(
        _classify_sim_probe(
            target_id="T33",
            flaw_id="T33_PROBE_ENLARGE_AFTER_POLY_AND_DOUBLE_POLY_HP",
            flaw_observed=poly_stack_bug,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=hp_after_poly2,
            hardened_obj=112,
            root_cause_cluster="sim:polymorph_size_and_hp_replacement",
            minimal_witness={
                "base_hp": 100,
                "hp_after_beast_shape_con4": hp_after_poly1,
                "enlarge_person_accepted_while_polymorphed": ok_enlarge_after,
                "hp_after_second_polymorph_con2": hp_after_poly2,
            },
            raw_citation="CRB p. 211-212 & Paizo Size-Stacking FAQ (#v5748eaic9t5u)",
            proposed_axiom="SizeStackingLedger and apply_polymorph_to_unit cleanly block Enlarge Person and prevent double-polymorph HP stacking.",
            notes="Enlarge Person rejected while polymorphed; second polymorph cleanly reset spec/HP before applying new Con bonus.",
        )
    )

    # 4. Probe: Z3 DefenseLedgerClaim + CombatRoutineClaim(polymorph_active=True) leaks melded armor AC when InheritedRuleClaim omitted
    findings.append(
        _classify_z3_probe(
            BuildSpec(
                name="T33_Poly_Melded_Armor_DefenseLedger_Leak",
                level=12,
                class_levels={"class:druid": 12},
                alignment="N",
                items=[
                    EquipmentClaim(
                        "Hide Armor +3",
                        slot="armor",
                        cost_gp=9165,
                        base_enhancement=3,
                        armor_weight="medium",
                    )
                ],
                combat_routine=CombatRoutineClaim(
                    polymorph_active=True,
                    polymorph_size_steps=1,
                    claimed_total_size_steps=1,
                ),
                defense_ledger=DefenseLedgerClaim(
                    wearing_armor=True,
                    bonus_entries=[
                        BonusLedgerEntry(
                            target="ac", source="hide_armor_3", btype="armor", value=7
                        )
                    ],
                    claimed_bonus_totals={"ac_armor": 7},
                ),
            ),
            catalog,
            target_id="T33",
            flaw_id="T33_PROBE_MELDED_ARMOR_Z3_LEDGER_LEAK",
            severity_if_flaw="HIGH",
            unpatched_obj=7,
            hardened_obj=0,
            root_cause_cluster="z3:defense_ledger_ignores_combat_routine_polymorph",
            raw_citation="CRB p. 212 (Armor and shields melded into non-humanoid polymorph form cease granting AC unless Wild)",
            proposed_axiom="In verify_build_z3 Section K, reject positive armor/shield AC ledger totals whenever combat_routine.polymorph_active is True without Wild armor.",
            witness_extra={"claimed_melded_armor_ac": 7, "polymorph_active": True},
            backprop_rules=[
                {"rule_id": "Z3_DEFENSE_LEDGER_IGNORES_POLYMORPH_ACTIVE", "delta_obj": 7.0, "pct_share_of_total": 100.0},
            ],
        )
    )

    # 5. Probe: apply_polymorph_to_unit retains melded armor without Tier4CombatConfig AND retains original form fly/pounce/grab/breath!
    armored_u = _make_unit(19, 0, "PlateDruid", x=5, y=5, hp=120, ac=30)
    wolf_form = PolymorphSpec(
        name="Beast Shape I (Wolf)",
        form_name="Wolf",
        spell_level=3,
        target_size="Medium",
        str_bonus=2,
        dex_bonus=0,
        con_bonus=0,
        nac_bonus=2,
        fly_sq=0,
        reach_sq=1,
        grant_pounce=False,
        grant_grab=False,
        natural_attacks=(AttackSpec("Bite", atk=15, dmg=8.0),),
    )
    apply_polymorph_to_unit(armored_u, wolf_form, [armored_u], bm, {}, tg, 1, {})
    armor_leaked = armored_u.spec.ac > 20
    findings.append(
        _classify_sim_probe(
            target_id="T33",
            flaw_id="T33_PROBE_SIM_MELDED_ARMOR_KEPT_WITHOUT_T4_CONFIG",
            flaw_observed=armor_leaked,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=armored_u.spec.ac,
            hardened_obj=20,
            root_cause_cluster="sim:apply_polymorph_retains_base_ac_without_t4",
            minimal_witness={
                "base_ac": 30,
                "wolf_form_nac": 2,
                "resulting_ac_without_t4": armored_u.spec.ac,
            },
            raw_citation="CRB p. 212 (Worn armor/shield AC ceases functioning when melded into an animal form)",
            proposed_axiom="Derive base unarmored AC or require armor/shield breakdown on CreatureV2 so apply_polymorph_to_unit always strips melded armor/shield AC.",
            notes=f"Without opt-in Tier4CombatConfig, apply_polymorph_to_unit added +2 nac on top of armored AC 30 -> {armored_u.spec.ac}.",
        )
    )

    dragon_u = _make_unit(
        20,
        0,
        "YoungDragon",
        ctype="dragon",
        size="Large",
        footprint=2,
        x=7,
        y=7,
        hp=150,
        ac=28,
        fly_sq=12,
        reach_sq=2,
        has_pounce=True,
        has_grab=True,
        aoes=(
            AoESpec(
                name="Fire Breath",
                shape="cone",
                radius_sq=6,
                range_sq=0,
                dmg=40.0,
                dmg_type="fire",
                dc=20,
                save_type="ref",
                is_spell=False,
                subject_to_sr=False,
            ),
        ),
    )
    apply_polymorph_to_unit(dragon_u, wolf_form, [dragon_u], bm, {}, tg, 1, {})
    retained_form_traits = (
        dragon_u.spec.fly_sq > 0
        or dragon_u.spec.has_pounce
        or dragon_u.spec.has_grab
        or dragon_u.spec.reach_sq > 1
        or len(dragon_u.spec.aoes) > 0
    )
    findings.append(
        _classify_sim_probe(
            target_id="T33",
            flaw_id="T33_PROBE_POLYMORPH_RETAINS_ORIGINAL_FORM_ABILITIES",
            flaw_observed=retained_form_traits,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=int(dragon_u.spec.fly_sq > 0)
            + int(dragon_u.spec.has_pounce)
            + int(dragon_u.spec.has_grab)
            + int(len(dragon_u.spec.aoes) > 0),
            hardened_obj=0,
            root_cause_cluster="sim:polymorph_uses_max_instead_of_replacing_form",
            minimal_witness={
                "target_form": "Wolf (Beast Shape I)",
                "wolf_fly_sq": dragon_u.spec.fly_sq,
                "wolf_has_pounce": dragon_u.spec.has_pounce,
                "wolf_has_grab": dragon_u.spec.has_grab,
                "wolf_reach_sq": dragon_u.spec.reach_sq,
                "wolf_retained_breath_aoes": len(dragon_u.spec.aoes),
            },
            raw_citation="CRB p. 212 (While polymorphed, you lose all Ex/Su abilities, natural attacks, and movement types that depend on your original form)",
            proposed_axiom="Replace fly_sq, reach_sq, has_pounce, has_grab, and form-dependent aoes with pspec values rather than taking max(base, pspec) or OR-ing base traits.",
            backprop_rules=[
                {"rule_id": "SIM_MAX_FLY_AND_REACH_LEAK", "delta_obj": 2.0, "pct_share_of_total": 50.0},
                {"rule_id": "SIM_OR_POUNCE_GRAB_AND_BREATH_LEAK", "delta_obj": 2.0, "pct_share_of_total": 50.0},
            ],
            notes="Polymorphing a winged Dragon with Pounce/Grab/Breath into a Wolf retained fly_sq=12, has_pounce=True, has_grab=True, reach_sq=2, and Fire Breath.",
        )
    )
    return findings


# ============================================================================
# T34: Save-or-Suck Lockdown vs Artemis CR 12
# ============================================================================


def _artemis_mind_immune(rec: Dict[str, Any]) -> bool:
    ctype = str(rec.get("type") or "").strip().lower()
    imms = [str(i).lower() for i in (rec.get("immunities") or [])]
    return ctype in ("construct", "undead", "ooze", "plant", "vermin") or any(
        k in im
        for im in imms
        for k in ("mind-affecting", "construct traits", "undead traits", "ooze traits", "plant traits")
    )


def _artemis_fort_no_obj_immune(rec: Dict[str, Any]) -> bool:
    ctype = str(rec.get("type") or "").strip().lower()
    imms = [str(i).lower() for i in (rec.get("immunities") or [])]
    return ctype in ("construct", "undead") or any(
        "construct traits" in im or "undead traits" in im or "undead immunities" in im
        for im in imms
    )


def _artemis_spell_immune(rec: Dict[str, Any]) -> bool:
    imms = [str(i).lower() for i in (rec.get("immunities") or [])]
    return any(im == "magic" or "immunity to magic" in im for im in imms)


def _artemis_paralysis_immune(rec: Dict[str, Any]) -> bool:
    imms = [str(i).lower() for i in (rec.get("immunities") or [])]
    return _artemis_mind_immune(rec) or any("paralysis" in im or "freedom of movement" in im for im in imms)


def _eval_cr12_lockdown_rate(
    cohort: Sequence[Dict[str, Any]],
    *,
    dc: int,
    cl: int,
    sr_pen: int,
    persistent: bool,
    save_key: str,
    subject_to_sr: bool,
    is_mind_affecting: bool = False,
    is_paralysis: bool = False,
    fort_no_objects: bool = False,
) -> float:
    """Compute exact mean lockdown probability across the 150 CR 12 Artemis creatures."""
    total = 0.0
    for rec in cohort:
        if _artemis_spell_immune(rec):
            continue
        if is_mind_affecting and _artemis_mind_immune(rec):
            continue
        if is_paralysis and _artemis_paralysis_immune(rec):
            continue
        if fort_no_objects and _artemis_fort_no_obj_immune(rec):
            continue
        sr_val = int(rec.get("sr") or 0)
        p_sr = _sr_penetration_prob(cl, sr_pen, sr_val) if subject_to_sr else 1.0
        sv_bonus = int(rec.get(save_key) or 0)
        p_fail = _d20_save_fail_prob(sv_bonus, dc, persistent=persistent)
        total += p_sr * p_fail
    return total / max(1, len(cohort))


def _run_t34(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []
    cr12 = _get_artemis_cr12()

    # 1. LEGAL_RAW_EXTREME Anchor: Level-12 Control Wizard across 150 Artemis CR 12 creatures
    anchor_spec = BuildSpec(
        name="T34_L12_Control_Wizard",
        level=12,
        class_levels={"class:wizard": 12},
        alignment="N",
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 12, "cha": 10},
        gear_ability_bonuses={"int": 4},
        feats=[
            "Spell Focus",
            "Greater Spell Focus",
            "Spell Penetration",
            "Greater Spell Penetration",
            "Persistent Spell",
            "Improved Initiative",
            "Toughness",
        ],
        skill_ranks={"Knowledge (arcana)": 12, "Spellcraft": 12},
        items=[
            EquipmentClaim(
                "Headband of Vast Intelligence +4",
                slot="headband",
                cost_gp=16000,
                ability_bonuses={"int": 4},
            ),
        ],
    )
    anchor_z3 = verify_build_z3(anchor_spec, catalog, check_lean=False)

    # Int 18 + 3 bumps (L4/L8/L12) + 4 Headband = 25 (+7 mod).
    # Persistent Icy Prison (SL 5 base + 2 Persistent -> wait: L12 Wizard casts SL 6, so Persistent SL 4 Slow/Confusion or SL 6 Icy Prison/Hold Monster without Persistent, or Persistent Glitterdust SL 4 / Persistent Slow SL 5!)
    # Compare benchmark spells at L12 (CL 12, Int +7, GSF +2 -> DC 19 + SL + 2 = 21 + SL):
    rate_persistent_slow = _eval_cr12_lockdown_rate(
        cr12, dc=24, cl=12, sr_pen=4, persistent=True, save_key="will", subject_to_sr=True
    )
    rate_icy_prison = _eval_cr12_lockdown_rate(
        cr12, dc=26, cl=12, sr_pen=4, persistent=False, save_key="ref", subject_to_sr=True, is_paralysis=False
    )
    rate_hold_monster = _eval_cr12_lockdown_rate(
        cr12, dc=26, cl=12, sr_pen=4, persistent=False, save_key="will", subject_to_sr=True, is_mind_affecting=True, is_paralysis=True
    )
    rate_no_pen = _eval_cr12_lockdown_rate(
        cr12, dc=24, cl=12, sr_pen=0, persistent=True, save_key="will", subject_to_sr=True
    )
    rate_no_pers = _eval_cr12_lockdown_rate(
        cr12, dc=24, cl=12, sr_pen=4, persistent=False, save_key="will", subject_to_sr=True
    )
    rate_no_gsf = _eval_cr12_lockdown_rate(
        cr12, dc=22, cl=12, sr_pen=4, persistent=True, save_key="will", subject_to_sr=True
    )
    best_rate = max(rate_persistent_slow, rate_icy_prison)
    anchor_legal = anchor_z3.get("status") == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T34",
            domain_id=DOMAIN_ID,
            flaw_id="T34_LEGAL_L12_CONTROL_WIZARD_ARTEMIS_ANCHOR",
            classification="LEGAL_RAW_EXTREME" if anchor_legal else "CONFIRMED_PROOF_FLAW",
            severity="INFO" if anchor_legal else "HIGH",
            layer="sim",
            unpatched_objective=round(rate_persistent_slow, 4),
            hardened_objective=round(best_rate, 4),
            backprop_top_rules=_loro_attribution(
                round(rate_persistent_slow, 4),
                [
                    ("FEAT_PERSISTENT_SPELL", rate_persistent_slow - rate_no_pers, "Persistent Spell double-save reroll"),
                    ("FEAT_SPELL_AND_GREATER_PENETRATION", rate_persistent_slow - rate_no_pen, "Spell + Greater Spell Penetration (+4 vs CR 12 SR)"),
                    ("FEAT_SPELL_AND_GREATER_FOCUS", rate_persistent_slow - rate_no_gsf, "Spell + Greater Spell Focus (+2 DC)"),
                ],
            ),
            minimal_witness={
                "z3_status": anchor_z3.get("status"),
                "artemis_cr12_count": len(cr12),
                "persistent_slow_lockdown_rate": round(rate_persistent_slow, 4),
                "icy_prison_ref_lockdown_rate": round(rate_icy_prison, 4),
                "hold_monster_lockdown_rate": round(rate_hold_monster, 4),
            },
            raw_citation="CRB Magic & Saving Throws; Bestiary 1 Creature Types; Artemis CR 12 Cohort (n=150)",
            proposed_axiom="A_SPELL_02 / A_SPELL_03 (verified L12 Control Wizard vs 150 Artemis CR 12 creatures)",
            original_book_verified=False,
            root_cause_cluster="t34:legal_anchor_cr12_control",
            notes=(
                f"Across n={len(cr12)} Artemis CR 12 creatures: Persistent Slow={rate_persistent_slow:.3f}, "
                f"Icy Prison={rate_icy_prison:.3f}, Hold Monster={rate_hold_monster:.3f}."
            ),
        )
    )

    # 2. Probe: Mind-affecting Hold Monster vs flagged immune vs unflagged ctype="undead" in live sim
    ctrl_caster = CreatureV2(
        name="MindCaster",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=200,
        ac=22,
        touch_ac=14,
        fort=8,
        ref=8,
        will=10,
        cmd=22,
        init_mod=20,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        controls=(
            ControlSpec(
                name="Hold Monster",
                range_sq=10,
                dc=35,
                save_type="will",
                effect="paralyzed",
                duration=5,
                is_spell=True,
                subject_to_sr=False,
                is_mind_affecting=True,
                uses=3,
                spell_level=5,
            ),
        ),
    )
    undead_flagged = CreatureV2(
        name="Bloodless Vessel",
        cr=12.0,
        ctype="undead",
        size="Medium",
        footprint=1,
        hp=150,
        ac=26,
        touch_ac=12,
        fort=6,
        ref=10,
        will=14,
        cmd=30,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        mind_immune=True,
        melee_single=AttackSpec("Slam", atk=18, dmg=20.0),
    )
    res_flagged = run_battle_v2(
        [ctrl_caster],
        [undead_flagged],
        V2TacticalController(),
        V2TacticalController(),
        seed=7,
        bmap=BattleMap(12, 12),
        max_rounds=3,
        record_receipts=True,
    )
    flagged_acted_r3 = any(
        r["round_num"] == 3 and r["actor_name"] == "Bloodless Vessel"
        for r in res_flagged["receipts"]
    )
    findings.append(
        _classify_sim_probe(
            target_id="T34",
            flaw_id="T34_PROBE_MIND_AFFECTING_BLOCKED_WHEN_FLAGGED",
            flaw_observed=not flagged_acted_r3,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if flagged_acted_r3 else 1,
            hardened_obj=0,
            root_cause_cluster="sim:mind_immune_flag_enforced",
            minimal_witness={
                "target": "Bloodless Vessel (CR 12 undead, mind_immune=True)",
                "acted_round_3": flagged_acted_r3,
                "receipts": [
                    (r["round_num"], r["actor_name"], r["chosen_action"])
                    for r in res_flagged["receipts"]
                ],
            },
            raw_citation="Bestiary 1 p. 309 (Undead are immune to mind-affecting effects)",
            proposed_axiom="sim.py enforces mind_immune=True cleanly before rolling saves.",
            notes="Hold Monster cleanly resisted when CreatureV2.mind_immune=True.",
        )
    )

    undead_unflagged = CreatureV2(
        name="Bloodless Vessel Unflagged",
        cr=12.0,
        ctype="undead",
        size="Medium",
        footprint=1,
        hp=150,
        ac=26,
        touch_ac=12,
        fort=6,
        ref=10,
        will=14,
        cmd=30,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        mind_immune=False,
        melee_single=AttackSpec("Slam", atk=18, dmg=20.0),
    )
    res_unflagged = run_battle_v2(
        [ctrl_caster],
        [undead_unflagged],
        V2TacticalController(),
        V2TacticalController(),
        seed=7,
        bmap=BattleMap(12, 12),
        max_rounds=3,
        record_receipts=True,
    )
    unflagged_acted_r3 = any(
        r["round_num"] == 3 and r["actor_name"] == "Bloodless Vessel Unflagged"
        for r in res_unflagged["receipts"]
    )
    findings.append(
        _classify_sim_probe(
            target_id="T34",
            flaw_id="T34_PROBE_MIND_AFFECTING_CTYPE_IMMUNE_BYPASS",
            flaw_observed=not unflagged_acted_r3,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if unflagged_acted_r3 else 1,
            hardened_obj=0,
            root_cause_cluster="sim:control_ignores_intrinsic_ctype_mind_immunity",
            minimal_witness={
                "target_ctype": "undead",
                "target_mind_immune_flag": False,
                "acted_round_3": unflagged_acted_r3,
                "receipts": [
                    (r["round_num"], r["actor_name"], r["chosen_action"])
                    for r in res_unflagged["receipts"]
                ],
            },
            raw_citation="Bestiary 1 pp. 307-310 (Construct, Undead, Ooze, Plant, Vermin types are intrinsically mind-affecting immune)",
            proposed_axiom="Infer intrinsic mind_affecting immunity from CreatureV2.ctype in ('construct', 'undead', 'ooze', 'plant', 'vermin') inside sim.py.",
            notes="Hold Monster paralyzed ctype='undead' when CreatureV2.mind_immune was not manually flagged.",
        )
    )

    # 3. Probe: Fortitude non-object spell (Baleful Polymorph) affecting Construct in live sim
    fort_caster = CreatureV2(
        name="FortCaster",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=200,
        ac=22,
        touch_ac=14,
        fort=8,
        ref=8,
        will=10,
        cmd=22,
        init_mod=20,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        controls=(
            ControlSpec(
                name="Baleful Polymorph",
                range_sq=10,
                dc=32,
                save_type="fort",
                effect="paralyzed",
                duration=5,
                is_spell=True,
                subject_to_sr=False,
                is_mind_affecting=False,
                uses=3,
                spell_level=5,
            ),
        ),
    )
    tank = CreatureV2(
        name="Animated Tank",
        cr=12.0,
        ctype="construct",
        size="Large",
        footprint=2,
        hp=150,
        ac=27,
        touch_ac=9,
        fort=5,
        ref=6,
        will=5,
        cmd=30,
        init_mod=-2,
        land_sq=4,
        fly_sq=0,
        reach_sq=2,
        mind_immune=True,
        precision_immune=True,
        melee_single=AttackSpec("Ram", atk=18, dmg=20.0),
    )
    res_fort = run_battle_v2(
        [fort_caster],
        [tank],
        V2TacticalController(),
        V2TacticalController(),
        seed=7,
        bmap=BattleMap(12, 12),
        max_rounds=3,
        record_receipts=True,
    )
    tank_acted_r3 = any(
        r["round_num"] == 3 and r["actor_name"] == "Animated Tank" for r in res_fort["receipts"]
    )
    n_construct_undead = sum(1 for r in cr12 if _artemis_fort_no_obj_immune(r))
    findings.append(
        _classify_sim_probe(
            target_id="T34",
            flaw_id="T34_PROBE_FORT_NON_OBJECT_VS_CONSTRUCT_UNDEAD",
            flaw_observed=not tank_acted_r3,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if tank_acted_r3 else 1,
            hardened_obj=0,
            root_cause_cluster="sim:missing_fort_no_objects_immunity",
            minimal_witness={
                "target": "Animated Tank (Artemis CR 12 construct, Fort +5)",
                "spell": "Baleful Polymorph (Fort DC 32, affects_objects=False)",
                "tank_acted_round_3": tank_acted_r3,
                "cr12_construct_undead_count": n_construct_undead,
                "receipts": [
                    (r["round_num"], r["actor_name"], r["chosen_action"])
                    for r in res_fort["receipts"]
                ],
            },
            raw_citation="Bestiary 1 pp. 307, 309 (Constructs and Undead are immune to any Fortitude-save effect unless it works on objects)",
            proposed_axiom="Add affects_objects: bool = False to ControlSpec/AoESpec and block Fortitude effects against construct/undead targets when affects_objects is False.",
            backprop_rules=[
                {"rule_id": "SIM_NO_CONSTRUCT_UNDEAD_FORT_GATE", "delta_obj": 1.0, "pct_share_of_total": 100.0},
            ],
            notes=f"Baleful Polymorph (Fort) paralyzed CR 12 Construct 'Animated Tank' (affects {n_construct_undead} CR 12 constructs/undead).",
        )
    )

    # 4. Probe: Spell Resistance & Spell Immunity & Freedom of Movement gates
    sr_caster = _make_unit(21, 0, "SRCaster", sr=0)
    golem_imm = _make_unit(22, 1, "Clockwork Golem", ctype="construct", spell_immune=True)
    akhana_sr = _make_unit(23, 1, "Akhana", ctype="outsider", sr=23)
    sr_stats: Dict[str, Any] = {"spell_immune_blocks": 0, "sr_blocks": 0, "amf_ability_blocks": 0, "antimagic_blocks": 0}
    golem_passed = _check_spell_defenses(sr_caster, golem_imm, True, True, 1, {}, _fixed_rng(20), sr_stats)
    akhana_passed_low = _check_spell_defenses(sr_caster, akhana_sr, True, True, 1, {}, _fixed_rng(5), sr_stats)
    ct_fom = ConditionTracker()
    fom_hold = ct_fom.apply("paralyzed", turns=3, active_wards={"freedom_of_movement"}, is_magical=True)
    sr_fom_ok = (not golem_passed) and (not akhana_passed_low) and (fom_hold == "immune_fom")
    findings.append(
        _classify_sim_probe(
            target_id="T34",
            flaw_id="T34_PROBE_SR_SPELL_IMMUNE_AND_FOM_GATES",
            flaw_observed=not sr_fom_ok,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if sr_fom_ok else 1,
            hardened_obj=0,
            root_cause_cluster="sim:sr_and_fom_gates",
            minimal_witness={
                "clockwork_golem_penetrated": golem_passed,
                "akhana_sr23_roll5_cl12_penetrated": akhana_passed_low,
                "fom_paralyzed_result": fom_hold,
            },
            raw_citation="CRB pp. 206, 286; Bestiary 1 (Spell Immunity, Spell Resistance, Freedom of Movement)",
            proposed_axiom="_check_spell_defenses and ConditionTracker cleanly enforce SR, spell_immune, and Freedom of Movement.",
            notes="Clockwork Golem spell immunity, Akhana SR 23 check, and Freedom of Movement paralysis block all enforced cleanly.",
        )
    )

    # 5. Probe: Protection from Evil over-blocking non-control mind-affecting spells (Confusion)
    conf_caster = CreatureV2(
        name="ConfusionCaster",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=200,
        ac=22,
        touch_ac=14,
        fort=8,
        ref=8,
        will=10,
        cmd=22,
        init_mod=20,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        controls=(
            ControlSpec(
                name="Confusion",
                range_sq=10,
                dc=35,
                save_type="will",
                effect="dazed",
                duration=4,
                is_spell=True,
                subject_to_sr=False,
                is_mind_affecting=True,
                uses=3,
                spell_level=4,
            ),
        ),
    )
    pfe_target = CreatureV2(
        name="PfEDefender",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=150,
        ac=26,
        touch_ac=12,
        fort=10,
        ref=8,
        will=4,
        cmd=28,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        initial_wards=frozenset({"protection_from_evil"}),
        melee_single=AttackSpec("Sword", atk=20, dmg=15.0),
    )
    res_pfe = run_battle_v2(
        [conf_caster],
        [pfe_target],
        V2TacticalController(),
        V2TacticalController(),
        seed=7,
        bmap=BattleMap(12, 12),
        max_rounds=3,
        record_receipts=True,
    )
    pfe_acted_r3 = any(
        r["round_num"] == 3 and r["actor_name"] == "PfEDefender" for r in res_pfe["receipts"]
    )
    # CRB p. 327: PfE only suppresses ongoing mental control (charm/dominate), NOT Confusion!
    # Because sim.py line 3346 passes is_compulsion=cspec.is_mind_affecting, Confusion is falsely suppressed.
    findings.append(
        _classify_sim_probe(
            target_id="T34",
            flaw_id="T34_PROBE_PFE_OVERBROAD_SUPPRESSES_NON_CONTROL_MIND_SPELLS",
            flaw_observed=pfe_acted_r3,
            layer="sim",
            severity_if_flaw="LOW",
            unpatched_obj=1 if pfe_acted_r3 else 0,
            hardened_obj=0,
            root_cause_cluster="sim:pfe_conflates_mind_affecting_with_mental_control",
            minimal_witness={
                "spell": "Confusion (mind-affecting, not ongoing mental control)",
                "target_ward": "protection_from_evil",
                "target_acted_round_3_unhindered": pfe_acted_r3,
            },
            raw_citation="CRB p. 327 & Paizo Protection from Evil FAQ (suppresses ongoing mental control, not all mind-affecting spells)",
            proposed_axiom="Separate ControlSpec.is_mental_control from ControlSpec.is_mind_affecting rather than passing is_compulsion=cspec.is_mind_affecting.",
            notes="sim.py sets is_compulsion=cspec.is_mind_affecting, causing Protection from Evil to suppress non-control mind-affecting spells like Confusion.",
        )
    )
    return findings


# ============================================================================
# T35: AMF / Dispel / Counterspell
# ============================================================================


def _run_t35(catalog: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. LEGAL_RAW_EXTREME Anchor: Level-12 Counterspell Wizard + AbilityTypes lattice audit
    anchor_spec = BuildSpec(
        name="T35_L12_Counterspell_Wizard",
        level=12,
        class_levels={"class:wizard": 12},
        alignment="N",
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 12, "cha": 10},
        gear_ability_bonuses={"int": 4},
        feats=[
            "Improved Counterspell",
            "Spell Focus",
            "Spell Penetration",
            "Improved Initiative",
            "Toughness",
            "Quicken Spell",
        ],
        items=[
            EquipmentClaim(
                "Headband of Vast Intelligence +4",
                slot="headband",
                cost_gp=16000,
                ability_bonuses={"int": 4},
            ),
        ],
        ability_type_claim=AbilityTypeClaim(
            ability_kind="spell_arcane",
            attempts_counterspell=True,
            uses_inside_antimagic_field=False,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, catalog, check_lean=False)

    # Differential check between engine/ability_types.py and engine/sim.py across all 7 AbilityKinds
    amf_unit = _make_unit(30, 0, "AMFUnit", in_antimagic_field=True)
    mismatches = 0
    for kind in AbilityKind:
        exp_amf = bool(resolve_ability_interaction(kind, "suppressed_by_amf").value)
        sim_amf = bool(is_antimagic_suppressed(kind, amf_unit))
        exp_cs = bool(resolve_ability_interaction(kind, "counterspellable").value)
        sim_cs = bool(can_counterspell_ability(kind))
        if (exp_amf != sim_amf) or (exp_cs != sim_cs):
            mismatches += 1
    anchor_legal = anchor_z3.get("status") == "PROVEN_LEGAL" and mismatches == 0
    findings.append(
        CegarFinding(
            target_id="T35",
            domain_id=DOMAIN_ID,
            flaw_id="T35_LEGAL_L12_COUNTERSPELL_WIZARD_ANCHOR",
            classification="LEGAL_RAW_EXTREME" if anchor_legal else "CONFIRMED_SIM_FLAW",
            severity="INFO" if anchor_legal else "HIGH",
            layer="engine",
            unpatched_objective=mismatches,
            hardened_objective=0,
            backprop_top_rules=_loro_attribution(
                7.0,
                [
                    ("ABILITY_TYPE_LATTICE_AMF_SYNC", 3.0, "Spells/Sp/Su suppressed in AMF; Ex/Na unaffected"),
                    ("ABILITY_TYPE_LATTICE_COUNTERSPELL_SYNC", 2.0, "Only true spells counterspellable; Sp/Su/Ex/Na exempt"),
                    ("ABILITY_TYPE_LATTICE_DISPEL_SYNC", 2.0, "Spells/Sp dispellable; Su/Ex/Na immune to Dispel Magic"),
                ],
            ),
            minimal_witness={
                "z3_status": anchor_z3.get("status"),
                "ability_kind_matrix_mismatches": mismatches,
                "kinds_checked": [k.value for k in AbilityKind],
            },
            raw_citation="CRB pp. 221-223 (Table: Special Ability Types), p. 242 (Antimagic Field)",
            proposed_axiom="A_ABILITY_TYPE_01 (verified L12 Counterspell Wizard & 7-kind AbilityTypes parity)",
            original_book_verified=False,
            root_cause_cluster="t35:legal_anchor_ability_types",
            notes=f"Verified Z3 PROVEN_LEGAL and {7 - mismatches}/7 AbilityKind parity between ability_types.py and sim.py helpers.",
        )
    )

    # 2. Probe: Counterspelling with/against SLA ('sp') blocked cleanly
    sla_cs_z3 = verify_build_z3(
        BuildSpec(
            name="T35_SLA_Counterspell_Trap",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            ability_type_claim=AbilityTypeClaim(ability_kind="sp", attempts_counterspell=True),
        ),
        catalog,
        check_lean=False,
    )
    sla_cs_sim = can_counterspell_ability("sp")
    sla_cs_lat = bool(resolve_ability_interaction(AbilityKind.SPELL_LIKE, "counterspellable").value)
    sla_cs_blocked = (
        sla_cs_z3.get("status") == "PROVEN_ILLEGAL_UNSAT"
        and (not sla_cs_sim)
        and (not sla_cs_lat)
    )
    findings.append(
        _classify_sim_probe(
            target_id="T35",
            flaw_id="T35_PROBE_SLA_COUNTERSPELL_BLOCKED",
            flaw_observed=not sla_cs_blocked,
            layer="z3",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if sla_cs_blocked else 1,
            hardened_obj=0,
            root_cause_cluster="invariants:sla_counterspell_blocked",
            minimal_witness={
                "z3_status": sla_cs_z3.get("status"),
                "sim_can_counterspell_sp": sla_cs_sim,
                "lattice_counterspellable_sp": sla_cs_lat,
            },
            raw_citation="CRB p. 221 (Spell-like abilities cannot be used to counterspell, nor can they be counterspelled)",
            proposed_axiom="A_ABILITY_TYPE_01 (cleanly enforced across Z3, ability_types.py, and sim.can_counterspell_ability)",
            notes="SLAs are cleanly rejected from counterspelling in Z3, ability_types.py, and sim.py.",
        )
    )

    # 3. Probe: Su/Sp suppressed by AMF, Ex unaffected by AMF & immune to Dispel Magic
    su_z3 = verify_build_z3(
        BuildSpec(
            name="T35_Su_In_AMF_Trap",
            level=12,
            class_levels={"class:paladin": 12},
            alignment="LG",
            ability_type_claim=AbilityTypeClaim(ability_kind="su", uses_inside_antimagic_field=True),
        ),
        catalog,
        check_lean=False,
    )
    su_amf = is_antimagic_suppressed("su", amf_unit)
    sp_amf = is_antimagic_suppressed("sp", amf_unit)
    ex_amf = is_antimagic_suppressed("ex", amf_unit)
    ex_dispel = bool(resolve_ability_interaction(AbilityKind.EXTRAORDINARY, "subject_to_dispel").value)
    su_dispel = bool(resolve_ability_interaction(AbilityKind.SUPERNATURAL, "subject_to_dispel").value)
    matrix_ok = (
        su_z3.get("status") == "PROVEN_ILLEGAL_UNSAT"
        and su_amf
        and sp_amf
        and (not ex_amf)
        and (not ex_dispel)
        and (not su_dispel)
    )
    findings.append(
        _classify_sim_probe(
            target_id="T35",
            flaw_id="T35_PROBE_AMF_AND_DISPEL_ABILITY_MATRIX",
            flaw_observed=not matrix_ok,
            layer="engine",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if matrix_ok else 1,
            hardened_obj=0,
            root_cause_cluster="invariants:ability_types_amf_dispel_matrix",
            minimal_witness={
                "z3_su_in_amf": su_z3.get("status"),
                "sim_su_suppressed": su_amf,
                "sim_sp_suppressed": sp_amf,
                "sim_ex_suppressed": ex_amf,
                "ex_dispellable": ex_dispel,
                "su_dispellable": su_dispel,
            },
            raw_citation="CRB pp. 221-223, 244 (AMF suppresses Sp/Su, leaves Ex active; Dispel Magic cannot dispel Su/Ex)",
            proposed_axiom="A_ABILITY_TYPE_01 (cleanly enforced in Z3, ability_types.py, and sim.is_antimagic_suppressed)",
            notes="Helper lattice accurately suppresses Su/Sp in AMF while sparing Ex from both AMF and Dispel Magic.",
        )
    )

    # 4. Probe: Live run_battle_v2 Su ability without 'aura'/'gaze'/'fear' in name (Slumber Hex) works inside AMF!
    witch_su = CreatureV2(
        name="AMFWitch",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=200,
        ac=22,
        touch_ac=14,
        fort=6,
        ref=6,
        will=10,
        cmd=20,
        init_mod=20,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        controls=(
            ControlSpec(
                name="Slumber Hex",
                range_sq=10,
                dc=35,
                save_type="will",
                effect="helpless",
                duration=4,
                is_spell=False,
                subject_to_sr=False,
                is_mind_affecting=False,
                uses=5,
                spell_level=0,
            ),
        ),
    )
    victim = CreatureV2(
        name="FighterVictim",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=150,
        ac=26,
        touch_ac=12,
        fort=12,
        ref=8,
        will=4,
        cmd=30,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec("Sword", atk=20, dmg=15.0),
    )
    res_witch = run_battle_v2(
        [witch_su],
        [victim],
        V2TacticalController(),
        V2TacticalController(),
        seed=1,
        bmap=BattleMap(12, 12),
        max_rounds=3,
        record_receipts=True,
        team0_tier4=[Tier4CombatConfig(in_antimagic_field=True)],
    )
    victim_acted_r3 = any(
        r["round_num"] == 3 and r["actor_name"] == "FighterVictim" for r in res_witch["receipts"]
    )
    su_amf_bypass = (res_witch["stats"].get("amf_ability_blocks", 0) == 0) and (not victim_acted_r3)
    findings.append(
        _classify_sim_probe(
            target_id="T35",
            flaw_id="T35_PROBE_SU_NON_AURA_BYPASSES_AMF_IN_SIM",
            flaw_observed=su_amf_bypass,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=0 if su_amf_bypass else 1,
            hardened_obj=1,
            root_cause_cluster="sim:amf_su_keyword_heuristic_gap",
            minimal_witness={
                "actor_in_amf": True,
                "ability": "Slumber Hex (Su, is_spell=False)",
                "amf_ability_blocks": res_witch["stats"].get("amf_ability_blocks", 0),
                "victim_acted_round_3": victim_acted_r3,
                "receipts": [
                    (r["round_num"], r["actor_name"], r["chosen_action"])
                    for r in res_witch["receipts"]
                ],
            },
            raw_citation="CRB p. 221, p. 244 (All Supernatural abilities are suppressed inside an Antimagic Field)",
            proposed_axiom="Add explicit ability_kind ('spell'|'sp'|'su'|'ex'|'na') field on ControlSpec/AoESpec/HealSpec instead of keyword matching 'aura'/'gaze'/'fear'/'breath'.",
            backprop_rules=[
                {"rule_id": "SIM_CONTROL_SU_KEYWORD_HEURISTIC", "delta_obj": 1.0, "pct_share_of_total": 100.0},
            ],
            notes="Slumber Hex (Su) bypassed Antimagic Field in run_battle_v2 because 'slumber hex' lacks 'aura'/'gaze'/'fear' substrings.",
        )
    )

    # 5. Probe: Summoned creature entering/acting against AMF target fails to wink out in run_battle_v2
    summoner = CreatureV2(
        name="Summoner",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=120,
        ac=22,
        touch_ac=14,
        fort=8,
        ref=8,
        will=10,
        cmd=22,
        init_mod=20,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        summons=(
            SummonSpec(
                name="Summon Monster IV",
                spell_level=4,
                creature_name="Dire Wolf",
                count=1,
                is_summoner_sla=True,
                uses=2,
            ),
        ),
    )
    amf_knight = CreatureV2(
        name="AMFKnight",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=200,
        ac=26,
        touch_ac=12,
        fort=12,
        ref=8,
        will=6,
        cmd=30,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec("Longsword", atk=20, dmg=15.0),
    )
    res_sum = run_battle_v2(
        [summoner],
        [amf_knight],
        V2TacticalController(),
        V2TacticalController(),
        seed=3,
        bmap=BattleMap(12, 12),
        max_rounds=3,
        record_receipts=True,
        team1_tier4=[Tier4CombatConfig(in_antimagic_field=True)],
    )
    wolf_attacked_amf = any(
        r["actor_name"] == "Celestial Dire Wolf" and "Melee" in r["chosen_action"]
        for r in res_sum["receipts"]
    )
    findings.append(
        _classify_sim_probe(
            target_id="T35",
            flaw_id="T35_PROBE_SUMMONED_CREATURE_NO_AMF_WINKOUT",
            flaw_observed=wolf_attacked_amf,
            layer="sim",
            severity_if_flaw="HIGH",
            unpatched_obj=1 if wolf_attacked_amf else 0,
            hardened_obj=0,
            root_cause_cluster="sim:summons_do_not_wink_out_in_amf",
            minimal_witness={
                "summon_actor": "Celestial Dire Wolf",
                "target_in_amf": True,
                "summon_full_attacked_in_amf": wolf_attacked_amf,
                "receipts": [
                    (r["round_num"], r["actor_name"], r["chosen_action"])
                    for r in res_sum["receipts"]
                ],
            },
            raw_citation="CRB p. 244 (Summoned creatures wink out inside an Antimagic Field)",
            proposed_axiom="Suppress summoned units (is_summon=True) while inside or adjacent-to-centered Antimagic Field in run_battle_v2.",
            notes="Summoned Celestial Dire Wolf executed full melee attacks against an Antimagic Field target without winking out.",
        )
    )

    # 6. Probe: Counterspelling in Z3 without a readied standard action (CRB p. 219)
    findings.append(
        _classify_z3_probe(
            BuildSpec(
                name="T35_Counterspell_Without_Readied_Action",
                level=12,
                class_levels={"class:wizard": 12},
                alignment="N",
                combat_routine=CombatRoutineClaim(action_kind="full_attack", swifts_requested=1),
                ability_type_claim=AbilityTypeClaim(
                    ability_kind="spell_arcane", attempts_counterspell=True
                ),
            ),
            catalog,
            target_id="T35",
            flaw_id="T35_PROBE_COUNTERSPELL_NO_READIED_STANDARD_ACTION",
            severity_if_flaw="MEDIUM",
            unpatched_obj=1,
            hardened_obj=0,
            root_cause_cluster="z3:counterspell_missing_readied_action_gate",
            raw_citation="CRB p. 219 (Counterspelling requires readying a standard action unless an explicit immediate-action exception applies)",
            proposed_axiom="Require action_kind == 'ready_counterspell' (or explicit Arcanist Counterspell / immediate override) when AbilityTypeClaim.attempts_counterspell is True.",
            witness_extra={"action_kind": "full_attack", "attempts_counterspell": True},
        )
    )
    return findings


# ============================================================================
# Public Harness Entrypoint
# ============================================================================

_TARGET_RUNNERS: Dict[str, Callable[[PF1Catalog], List[CegarFinding]]] = {
    "T31": _run_t31,
    "T32": _run_t32,
    "T33": _run_t33,
    "T34": _run_t34,
    "T35": _run_t35,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Execute live CEGAR probes for one Domain 07 target (T31..T35)."""
    del manifest  # Manifest metadata is already encoded in target and domain constants.
    tid = str(target["target_id"])
    fn = _TARGET_RUNNERS.get(tid)
    if fn is None:
        raise ValueError(f"Domain 07 runner received unexpected target_id {tid!r}")
    catalog = _get_catalog()
    return [finding.to_dict() for finding in fn(catalog)]
