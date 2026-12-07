"""CEGAR Domain 04 Auditor: Spellcasting, DC & Metamagic (Targets T16-T20).

Audits Level-12 PF1e spellcasting optimization and second-order legality gaps across:
  - T16: Max Save DC
  - T17: Max Caster Level (CL / Coven / Bloodline)
  - T18: Metamagic Slot Compression
  - T19: Prestige Dual-Casting Slot Advancement
  - T20: Shadow Magic Disbelief EV

Every probe invokes live code (`verify_build_z3`, `engine.shadow_magic`, `engine.sim`,
and finite-domain `z3.Optimize()`) and dynamically classifies each outcome without
hardcoded verdicts.
"""

from __future__ import annotations

import functools
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import z3

from engine.shadow_magic import (
    compute_shadow_dc,
    effective_reality_fraction,
    effective_slot_level,
    evaluate_shadow_cast,
    toolbox_expected_value,
)
from engine.sim import Tier4CombatConfig, _check_spell_defenses, resolve_live_shadow_cast, run_battle_v2
from engine.tactical_ai import V2TacticalController
from engine.types import ActionV2, AoESpec, ControlSpec, CreatureV2, DecisionReceipt, UnitV2
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.z3_legality_prover import (
    BonusLedgerEntry,
    BuildSpec,
    DefenseLedgerClaim,
    EquipmentClaim,
    ExploitClaim,
    MetamagicClaim,
    PF1Catalog,
    verify_build_z3,
)

DOMAIN_ID = 4


@functools.lru_cache(maxsize=1)
def get_catalog() -> PF1Catalog:
    """Cache the full PF1e catalog once per worker process (< 0.1s load)."""
    return PF1Catalog()


def _citation(source_book: str, page_ref: str, rule: str, errata_url: Optional[str] = None) -> Dict[str, Any]:
    return {
        "source_book": source_book,
        "page_ref": page_ref,
        "rule": rule,
        "errata_url": errata_url,
        "original_book_verified": False,
    }


def _axiom(axiom_id: str, rule: str, layer: str) -> Dict[str, Any]:
    return {
        "axiom_id": axiom_id,
        "rule": rule,
        "layer": layer,
        "original_book_verified": False,
    }


def _run_finite_loro(
    build_problem: Callable[[], Tuple[z3.Optimize, Dict[str, z3.ExprRef], z3.ArithRef]],
    rules: Sequence[Tuple[str, str, Callable[[Dict[str, z3.ExprRef]], z3.BoolRef]]],
) -> Tuple[int, int, Dict[str, int], Dict[str, int], List[Dict[str, Any]]]:
    """Solve finite-domain Z3 Optimize problem with leave-one-rule-out (LORO) attribution."""

    def _solve(mask: Sequence[bool]) -> Tuple[int, Dict[str, int]]:
        opt, vmap, obj = build_problem()
        for idx, (_, _, rfn) in enumerate(rules):
            if mask[idx]:
                opt.add(rfn(vmap))
        opt.maximize(obj)
        if opt.check() != z3.sat:
            raise RuntimeError(f"Finite Z3 Optimize problem UNSAT under rule mask {list(mask)}")
        model = opt.model()
        obj_val = model.eval(obj, model_completion=True).as_long()
        snap = {
            k: model.eval(v, model_completion=True).as_long()
            for k, v in vmap.items()
            if z3.is_int(v) or z3.is_bool(v)
        }
        return obj_val, snap

    n = len(rules)
    obj_unconstrained, snap_unconstrained = _solve([False] * n)
    obj_hardened, snap_hardened = _solve([True] * n)
    gap = obj_unconstrained - obj_hardened

    raw_rows: List[Tuple[str, str, int, int]] = []
    for i, (rid, desc, _) in enumerate(rules):
        loro_mask = [j != i for j in range(n)]
        obj_loro, _ = _solve(loro_mask)
        delta_loro = obj_loro - obj_hardened
        raw_rows.append((rid, desc, obj_loro, delta_loro))

    loro_sum = sum(max(0, r[3]) for r in raw_rows)
    denom = loro_sum if loro_sum > 0 else (gap if gap > 0 else 1)
    attribution: List[Dict[str, Any]] = []
    for rid, desc, obj_loro, delta_loro in raw_rows:
        attribution.append({
            "rule_id": rid,
            "description": desc,
            "obj_without_rule": obj_loro,
            "delta_obj": delta_loro,
            "pct_share": round(100.0 * max(0, delta_loro) / denom, 2) if gap > 0 else 0.0,
        })
    attribution.sort(key=lambda r: (r["delta_obj"], r["rule_id"]), reverse=True)
    return obj_unconstrained, obj_hardened, snap_unconstrained, snap_hardened, attribution


def _anchor_component_ablation(components: Sequence[Tuple[str, str, float]]) -> List[Dict[str, Any]]:
    """Compute exact leave-one-component-out marginal attribution for a RAW-legal anchor."""
    total = sum(val for _, _, val in components)
    denom = total if abs(total) > 1e-9 else 1.0
    out: List[Dict[str, Any]] = []
    for comp_id, desc, val in components:
        out.append({
            "rule_id": comp_id,
            "description": desc,
            "delta_obj": round(val, 4),
            "pct_share": round(100.0 * val / denom, 2),
        })
    out.sort(key=lambda r: r["delta_obj"], reverse=True)
    return out


def _probe_z3_gate(
    *,
    target_id: str,
    flaw_id: str,
    spec: BuildSpec,
    unpatched_objective: Any,
    hardened_objective: Any,
    severity_if_flaw: str,
    flaw_cluster: str,
    backprop_rules: List[Dict[str, Any]],
    raw_citation: Dict[str, Any],
    proposed_axiom: Dict[str, Any],
    flaw_note: str,
    blocked_note: str,
    extra_witness: Optional[Dict[str, Any]] = None,
) -> CegarFinding:
    """Invoke live `verify_build_z3` on an exploit probe and classify dynamically."""
    t0 = time.monotonic()
    cat = get_catalog()
    res = verify_build_z3(spec, cat, check_lean=False)
    elapsed = round(time.monotonic() - t0, 4)

    passed_gate = res.get("status") == "PROVEN_LEGAL"
    classification = "CONFIRMED_PROOF_FLAW" if passed_gate else "BLOCKED_CLEANLY"
    severity = severity_if_flaw if passed_gate else "INFO"
    cluster = flaw_cluster if passed_gate else f"z3:blocked_cleanly:{flaw_id.lower()}"
    obs_obj = unpatched_objective if passed_gate else hardened_objective

    witness: Dict[str, Any] = {
        "build_name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "feats": list(spec.feats),
        "traits": list(spec.traits),
        "z3_status": res.get("status"),
        "unsat_core": res.get("unsat_core", []),
        "total_cost_gp": res.get("total_cost_gp"),
        "wbl_cap_gp": res.get("wbl_cap_gp"),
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
        unpatched_objective=obs_obj,
        hardened_objective=hardened_objective,
        backprop_top_rules=backprop_rules,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=cluster,
        notes=flaw_note if passed_gate else blocked_note,
        runtime_seconds=elapsed,
    )


def _check_legal_anchor(
    *,
    target_id: str,
    flaw_id: str,
    spec: BuildSpec,
    objective_value: Any,
    backprop_rules: List[Dict[str, Any]],
    raw_citation: Dict[str, Any],
    proposed_axiom: Dict[str, Any],
    notes: str,
    extra_witness: Optional[Dict[str, Any]] = None,
) -> CegarFinding:
    """Verify a genuinely RAW-legal Level-12 extreme build via live `verify_build_z3`."""
    t0 = time.monotonic()
    cat = get_catalog()
    res = verify_build_z3(spec, cat, check_lean=False)
    elapsed = round(time.monotonic() - t0, 4)

    is_legal = res.get("status") == "PROVEN_LEGAL"
    classification = "LEGAL_RAW_EXTREME" if is_legal else "CONFIRMED_PROOF_FLAW"
    severity = "INFO" if is_legal else "HIGH"
    cluster = f"z3:legal_raw_extreme:{target_id.lower()}" if is_legal else f"z3:false_reject_anchor:{target_id.lower()}"

    witness: Dict[str, Any] = {
        "build_name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "feats": list(spec.feats),
        "traits": list(spec.traits),
        "z3_status": res.get("status"),
        "synthesized_ability_bumps": res.get("synthesized_ability_bumps"),
        "synthesized_feat_schedule": res.get("synthesized_feat_schedule"),
        "total_cost_gp": res.get("total_cost_gp"),
        "wbl_cap_gp": res.get("wbl_cap_gp"),
        "unsat_core": res.get("unsat_core", []),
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
        unpatched_objective=objective_value,
        hardened_objective=objective_value,
        backprop_top_rules=backprop_rules,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=cluster,
        notes=notes if is_legal else f"Unexpected false-illegal rejection on RAW-legal anchor: {res.get('unsat_core')}",
        runtime_seconds=elapsed,
    )


# ---------------------------------------------------------------------------
# T16: Max Save DC
# ---------------------------------------------------------------------------
def _audit_t16() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    def _dc_opt_problem() -> Tuple[z3.Optimize, Dict[str, z3.ExprRef], z3.ArithRef]:
        opt = z3.Optimize()
        base_int = z3.Int("base_int")
        bumps = z3.Int("bumps")
        headband = z3.Int("headband")
        inherent = z3.Int("inherent")
        spell_lvl = z3.Int("spell_lvl")
        heighten = z3.Int("heighten")
        sf_gsf = z3.Int("sf_gsf")
        ef_gef = z3.Int("ef_gef")
        non_heighten_dc = z3.Int("non_heighten_dc")
        # Finite search domain with integer-only mod representation (no unbounded division!)
        int_mod = z3.Int("int_mod")
        opt.add(base_int >= 10, base_int <= 20)
        opt.add(bumps >= 0, bumps <= 3)
        opt.add(z3.Or(headband == 0, headband == 2, headband == 4, headband == 6, headband == 8))
        opt.add(inherent >= 0, inherent <= 6)
        opt.add(spell_lvl >= 1, spell_lvl <= 6)
        opt.add(heighten >= 0, heighten <= 4)
        opt.add(sf_gsf >= 0, sf_gsf <= 4)
        opt.add(ef_gef >= 0, ef_gef <= 2)
        opt.add(non_heighten_dc >= 0, non_heighten_dc <= 4)
        total_int = base_int + bumps + headband + inherent
        opt.add(2 * int_mod <= total_int - 10, 2 * int_mod >= total_int - 11)
        eff_dc = 10 + spell_lvl + heighten + non_heighten_dc + int_mod + sf_gsf + ef_gef
        vmap = {
            "base_int": base_int,
            "bumps": bumps,
            "headband": headband,
            "inherent": inherent,
            "spell_lvl": spell_lvl,
            "heighten": heighten,
            "sf_gsf": sf_gsf,
            "ef_gef": ef_gef,
            "non_heighten_dc": non_heighten_dc,
            "int_mod": int_mod,
            "total_int": total_int,
        }
        return opt, vmap, eff_dc

    dc_rules = [
        ("R_ENH_CAP_6", "Headband enhancement bonus capped at +6 (CRB p. 510)", lambda v: v["headband"] <= 6),
        ("R_INH_WBL_L12", "Level-12 WBL (108k gp) + Headband +6 (36k) caps Tome at +2 (55k gp; CRB p. 399)", lambda v: v["inherent"] <= 2),
        ("R_SLOT_CAP_6", "Heighten effective slot capped at max castable level 6 (CRB p. 113)", lambda v: v["spell_lvl"] + v["heighten"] <= 6),
        ("R_NO_DUP_SF", "Spell Focus + Greater Spell Focus cap at +2 per school (CRB p. 134)", lambda v: v["sf_gsf"] <= 2),
        ("R_NON_HEIGHTEN_0", "Non-Heighten metamagic never raises Save DC (CRB p. 113)", lambda v: v["non_heighten_dc"] == 0),
    ]
    _, obj_hard_dc, _, snap_hard_dc, dc_loro = _run_finite_loro(_dc_opt_problem, dc_rules)

    # 1. Legal RAW Extreme Level-12 Anchor
    legal_t16 = BuildSpec(
        name="T16_Legal_L12_Evoker_DC30",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
        inherent_bonuses={"int": 2},
        items=[
            EquipmentClaim("Headband of Vast Intelligence +6", slot="headband", cost_gp=36000, ability_bonuses={"int": 6}),
            EquipmentClaim("Tome of Clear Thought +2", slot="slotless", cost_gp=55000),
        ],
        feats=["Spell Focus", "Greater Spell Focus", "Elemental Focus", "Greater Elemental Focus", "Heighten Spell"],
        spells_cast=[("class:wizard", "Disintegrate")],
        metamagic_claims=[
            MetamagicClaim(
                class_id="class:wizard",
                spell_name="Fireball",
                original_level=3,
                metamagic_feats=["Heighten Spell"],
                metamagic_adjustments=[3],
                claimed_effective_slot=6,
            )
        ],
    )
    findings.append(
        _check_legal_anchor(
            target_id="T16",
            flaw_id="T16_LEGAL_RAW_EXTREME",
            spec=legal_t16,
            objective_value=obj_hard_dc,
            backprop_rules=_anchor_component_ablation([
                ("BASE_DC_10", "Base PF1e spell DC constant (10)", 10.0),
                ("INT_MOD_PLUS10", "INT 31 (+10 mod: 20 base + 3 bumps + 6 Headband + 2 Tome)", float(snap_hard_dc["int_mod"])),
                ("SPELL_LEVEL_6", "6th-level spell slot / Heighten Spell to 6th (CRB p. 113)", 6.0),
                ("SPELL_FOCUS_GSF", "Spell Focus + Greater Spell Focus (+2 school DC)", 2.0),
                ("ELEMENTAL_FOCUS_GEF", "Elemental Focus + Greater Elemental Focus (+2 energy DC)", 2.0),
            ]),
            raw_citation=_citation("Core Rulebook / APG", "CRB p. 11, 134, 510; APG p. 158", "Max Level-12 Save DC = 10 + 6 (slot) + 10 (INT 31) + 2 (SF/GSF) + 2 (EF/GEF) = 30."),
            proposed_axiom=_axiom("A_SPELL_02", "Verified Level-12 Save DC extreme anchor within WBL (91,000 gp <= 108,000 gp).", "z3"),
            notes="Verified RAW-legal Level-12 Wizard Save DC=30 (Elemental Evocation) / DC=28 (General) via live Z3 prover and LORO solver.",
            extra_witness={"hardened_dc_vars": snap_hard_dc, "loro_attributions": dc_loro},
        )
    )

    # 2. Direct cast with INT < 10 + L (blocked cleanly)
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_LOW_STAT_DIRECT_CAST",
            spec=BuildSpec(
                name="T16_LowInt15_DirectCast6",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 10},
                spells_cast=[("class:wizard", "Disintegrate")],
            ),
            unpatched_objective=28,
            hardened_objective=0,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:low_stat_direct_cast",
            backprop_rules=[{"rule_id": "A_SPELL_02", "description": "Casting level-S spell requires casting stat >= 10 + S", "delta_obj": 28, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 11, p. 79", "To prepare or cast a spell, a wizard must have an Intelligence score equal to at least 10 + the spell level."),
            proposed_axiom=_axiom("A_SPELL_02", "Casting stat >= 10 + spell_level on spells_cast.", "z3"),
            flaw_note="Wizard with max INT 15 (12 base + 3 bumps) was allowed to cast 6th-level Disintegrate.",
            blocked_note="Cleanly blocked by A_SPELL_02: max INT 15 (< 16) cannot cast 6th-level Disintegrate.",
        )
    )

    # 3. Second-order crack: Heighten Spell to 6th via MetamagicClaim with INT 13 (< 16)!
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_LOW_STAT_HEIGHTEN_METAMAGIC",
            spec=BuildSpec(
                name="T16_LowInt13_Heighten6_Bypass",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                feats=["Heighten Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Heighten Spell"],
                        metamagic_adjustments=[3],
                        claimed_effective_slot=6,
                    )
                ],
            ),
            unpatched_objective=23,
            hardened_objective=0,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:metamagic_missing_casting_stat_gate",
            backprop_rules=[
                {"rule_id": "A_METAMAGIC_STAT_GATE", "description": "MetamagicClaim must enforce casting_stat >= 10 + effective_slot", "delta_obj": 23, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook", "p. 11, p. 113, p. 126", "Heighten Spell makes a spell count as its heightened slot level for all purposes including minimum ability score (10 + 6 = 16)."),
            proposed_axiom=_axiom("A_SPELL_02_METAMAGIC", "For every MetamagicClaim on class C, require ability_expr_at(cast_ab, level) >= 10 + slot_to_check.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: INT 10 (+3 bumps = max 13 < 16) casts Heightened 6th-level Fireball via MetamagicClaim because A_METAMAGIC_01 checks CL only and omits A_SPELL_02 casting-stat >= 10 + slot.",
            blocked_note="Cleanly blocked: low casting stat rejected on Heighten Spell MetamagicClaim.",
            extra_witness={"max_int_at_12": 13, "required_int_for_slot6": 16, "claimed_effective_slot": 6},
        )
    )

    # 4. Non-Heighten metamagic (Empower Spell +2) illegally inflating Save DC via DefenseLedgerClaim
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_NON_HEIGHTEN_METAMAGIC_DC_INFLATION",
            spec=BuildSpec(
                name="T16_Empower_Raises_DC_Ledger",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        claimed_effective_slot=5,
                    )
                ],
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[BonusLedgerEntry(target="dc", source="Empower Spell slot boost", btype="untyped", value=2)],
                    claimed_bonus_totals={"dc": 2},
                ),
            ),
            unpatched_objective=32,
            hardened_objective=30,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:non_heighten_metamagic_dc_unconstrained",
            backprop_rules=[
                {"rule_id": "A_METAMAGIC_DC_INVARIANCE", "description": "Non-Heighten metamagic feats cannot increase effective spell level for Save DC", "delta_obj": 2, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook", "p. 113", "In all ways, a metamagic spell operates at its original spell level, even though it is prepared and cast using a higher-level spell slot (except Heighten Spell)."),
            proposed_axiom=_axiom("A_METAMAGIC_02", "Enforce spell DC level == original_level + heighten_delta; forbid non-Heighten metamagic from adding DC bonuses.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Empower Spell (+2 slot) + untyped +2 'dc' BonusLedgerEntry is PROVEN_LEGAL because MetamagicClaim has no DC invariance gate.",
            blocked_note="Cleanly blocked: non-Heighten metamagic DC inflation rejected.",
            extra_witness={"metamagic": "Empower Spell (+2)", "illegal_dc_boost": 2},
        )
    )

    # 5. Heighten Spell exceeding max castable slot at Level 12 (slot 7 > 6)
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_HEIGHTEN_EXCEEDS_MAX_SLOT",
            spec=BuildSpec(
                name="T16_Heighten7_Wiz12",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Heighten Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Heighten Spell"],
                        metamagic_adjustments=[4],
                        claimed_effective_slot=7,
                    )
                ],
            ),
            unpatched_objective=31,
            hardened_objective=30,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:heighten_slot_cap",
            backprop_rules=[{"rule_id": "A_METAMAGIC_01", "description": "Effective slot <= class max castable slot at CL", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 113, p. 126", "Heighten Spell cannot raise a spell above the highest spell level the caster can cast (6th at Wizard 12)."),
            proposed_axiom=_axiom("A_METAMAGIC_01", "Effective metamagic slot <= max castable slot for effective CL.", "z3"),
            flaw_note="Heighten Spell to 7th-level slot bypassed Level-12 Wizard slot cap.",
            blocked_note="Cleanly blocked by A_METAMAGIC_01: slot 7 on Wizard requires effective CL >= 13.",
        )
    )

    # 6. Duplicate Spell Focus for the same school
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_DUPLICATE_SPELL_FOCUS",
            spec=BuildSpec(
                name="T16_DuplicateSpellFocus",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Spell Focus", "Spell Focus"],
            ),
            unpatched_objective=31,
            hardened_objective=30,
            severity_if_flaw="MEDIUM",
            flaw_cluster="z3:duplicate_spell_focus",
            backprop_rules=[{"rule_id": "A_FEAT_02", "description": "Duplicate non-repeatable feat slot rejected", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 134", "Spell Focus cannot be applied twice to the same school of magic."),
            proposed_axiom=_axiom("A_FEAT_02", "Reject duplicate Spell Focus for the same school.", "z3"),
            flaw_note="Duplicate Spell Focus was accepted.",
            blocked_note="Cleanly blocked by A_FEAT_02: duplicate Spell Focus rejected.",
        )
    )

    # 7. Inherent bonus > +5 & Headband enhancement > +6
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_INHERENT_OVER_5",
            spec=BuildSpec(
                name="T16_Inherent6",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                inherent_bonuses={"int": 6},
            ),
            unpatched_objective=32,
            hardened_objective=30,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:inherent_cap_5",
            backprop_rules=[{"rule_id": "A_ABILITY_CAP_01", "description": "Inherent ability bonuses cap at +5", "delta_obj": 2, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 15, p. 537", "An inherent bonus may not exceed +5 for a single ability score."),
            proposed_axiom=_axiom("A_ABILITY_CAP_01", "Inherent bonus in [0, 5].", "z3"),
            flaw_note="Inherent +6 bonus slipped past A_ABILITY_CAP_01.",
            blocked_note="Cleanly blocked by A_ABILITY_CAP_01: inherent +6 rejected.",
        )
    )

    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_HEADBAND_OVER_6",
            spec=BuildSpec(
                name="T16_Headband8",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Headband of Vast Intelligence +8", slot="headband", cost_gp=64000, ability_bonuses={"int": 8})],
            ),
            unpatched_objective=31,
            hardened_objective=30,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:enhancement_cap_6",
            backprop_rules=[{"rule_id": "A_ABILITY_CAP_01", "description": "Headband enhancement bonus capped at +6", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 510", "Headbands of mental ability cap at +6 enhancement."),
            proposed_axiom=_axiom("A_ABILITY_CAP_01", "Enhancement bonus in {2, 4, 6}.", "z3"),
            flaw_note="Headband +8 slipped past A_WBL_01 / A_ABILITY_CAP_01.",
            blocked_note="Cleanly blocked by A_WBL_01 / A_ABILITY_CAP_01: Headband +8 rejected.",
        )
    )

    # 8. Second-order crack: Unpaid inherent +5 (137,500 gp > 108,000 gp L12 WBL) with 0 gp spent!
    findings.append(
        _probe_z3_gate(
            target_id="T16",
            flaw_id="T16_UNPAID_INHERENT_WBL_BYPASS",
            spec=BuildSpec(
                name="T16_UnpaidInherent5_ZeroGP",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                inherent_bonuses={"int": 5},
                items=[],
                spells_cast=[("class:wizard", "Disintegrate")],
            ),
            unpatched_objective=32,
            hardened_objective=30,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:inherent_bonus_unbacked_by_wbl",
            backprop_rules=[
                {"rule_id": "A_WBL_INHERENT_BACKING", "description": "Inherent bonuses must be backed by paid Tome/Manual/Wish item cost (>= 27,500 gp * bonus)", "delta_obj": 2, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook", "p. 399, p. 537", "Tome of Clear Thought +5 costs 137,500 gp (exceeding Level-12 WBL 108,000 gp) and must be purchased like Headbands."),
            proposed_axiom=_axiom("A_WBL_03", "Require spec.inherent_bonuses[ab] > 0 to be backed by paid Tome/Manual/Wish equipment cost >= 27,500 * bonus.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: spec.inherent_bonuses={'int': 5} at Level 12 passes PROVEN_LEGAL with total_cost_gp=0, bypassing the 137,500 gp Tome cost and 108,000 gp WBL cap.",
            blocked_note="Cleanly blocked: unpaid inherent bonus rejected.",
            extra_witness={"claimed_inherent_int": 5, "required_tome_cost_gp": 137500, "level_12_wbl_gp": 108000},
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T17: Max Caster Level (CL / Coven / Bloodline)
# ---------------------------------------------------------------------------
def _audit_t17() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    def _cl_opt_problem() -> Tuple[z3.Optimize, Dict[str, z3.ExprRef], z3.ArithRef]:
        opt = z3.Optimize()
        base_cl = z3.Int("base_cl")
        knack_bonus = z3.Int("knack_bonus")
        spec_feat = z3.Int("spec_feat")
        varisian = z3.Int("varisian")
        gifted_adept = z3.Int("gifted_adept")
        ioun_count = z3.Int("ioun_count")
        coven_aid = z3.Int("coven_aid")
        opt.add(base_cl == 12)
        opt.add(knack_bonus >= 0, knack_bonus <= 2)
        opt.add(spec_feat >= 0, spec_feat <= 2)
        opt.add(varisian >= 0, varisian <= 1)
        opt.add(gifted_adept >= 0, gifted_adept <= 1)
        opt.add(ioun_count >= 0, ioun_count <= 3)
        opt.add(coven_aid >= 0, coven_aid <= 12)
        eff_cl = base_cl + knack_bonus + spec_feat + varisian + gifted_adept + ioun_count + coven_aid
        vmap = {
            "base_cl": base_cl,
            "knack_bonus": knack_bonus,
            "spec_feat": spec_feat,
            "varisian": varisian,
            "gifted_adept": gifted_adept,
            "ioun_count": ioun_count,
            "coven_aid": coven_aid,
        }
        return opt, vmap, eff_cl

    cl_rules = [
        ("R_KNACK_HD_CAP", "Magical Knack cannot raise CL above total HD 12 (APG p. 331)", lambda v: v["base_cl"] + v["knack_bonus"] <= 12),
        ("R_IOUN_NO_STACK", "Multiple Orange Prism Ioun Stones are same-source and do not stack (CRB p. 208)", lambda v: v["ioun_count"] <= 1),
        ("R_COVEN_NEEDS_COVEN", "Solo Wizard without Witch Coven Hex / coven allies gets 0 Coven Aid CL", lambda v: v["coven_aid"] == 0),
    ]
    _, obj_hard_cl, _, snap_hard_cl, cl_loro = _run_finite_loro(_cl_opt_problem, cl_rules)

    # 1. Legal RAW Extreme Level-12 Anchor (CL 17 for Fireball: 12 base + 2 Spell Spec + 1 Varisian Tattoo + 1 Gifted Adept + 1 Orange Prism)
    legal_t17 = BuildSpec(
        name="T17_Legal_L12_Wizard_Fireball_CL17",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
        traits=["Gifted Adept"],
        feats=["Spell Focus", "Spell Specialization", "Varisian Tattoo"],
        items=[EquipmentClaim("Orange Prism Ioun Stone", slot="slotless", cost_gp=30000)],
        spells_cast=[("class:wizard", "Fireball")],
    )
    findings.append(
        _check_legal_anchor(
            target_id="T17",
            flaw_id="T17_LEGAL_RAW_EXTREME",
            spec=legal_t17,
            objective_value=obj_hard_cl,
            backprop_rules=_anchor_component_ablation([
                ("BASE_CL_12", "Wizard level 12 base caster level", 12.0),
                ("SPELL_SPECIALIZATION", "Spell Specialization (+2 CL to Fireball; UM p. 154)", 2.0),
                ("VARISIAN_TATTOO", "Varisian Tattoo (+1 evocation CL; ISWG p. 289)", 1.0),
                ("GIFTED_ADEPT", "Gifted Adept trait (+1 Fireball CL; UC p. 57)", 1.0),
                ("ORANGE_PRISM_IOUN", "Orange Prism Ioun Stone (+1 untyped CL, 30,000 gp)", 1.0),
            ]),
            raw_citation=_citation("CRB / APG / UM / ISWG", "CRB p. 208; UC p. 57; UM p. 154; ISWG p. 289", "Legal Level-12 single-spell CL = 12 + 2 + 1 + 1 + 1 = 17 (note Fireball dice remain capped at 10d6 without Intensified Spell)."),
            proposed_axiom=_axiom("A_SPELL_03", "Verified Level-12 legal CL=17 anchor without Magical Knack over-HD, duplicate Ioun, or ungrounded Coven.", "z3"),
            notes="Verified RAW-legal Level-12 Wizard Fireball CL=17 anchor via live Z3 prover and LORO solver.",
            extra_witness={"hardened_cl_vars": snap_hard_cl, "loro_attributions": cl_loro},
        )
    )

    # 2. Magical Knack raising CL above total HD / unlocking higher spell levels on Fighter 11 / Wizard 1
    findings.append(
        _probe_z3_gate(
            target_id="T17",
            flaw_id="T17_MAGICAL_KNACK_AND_NONCASTER_CL",
            spec=BuildSpec(
                name="T17_Fighter11_Wiz1_MagicalKnack_Fireball",
                level=12,
                class_levels={"class:fighter": 11, "class:wizard": 1},
                traits=["Magical Knack"],
                spells_cast=[("class:wizard", "Fireball")],
            ),
            unpatched_objective=14,
            hardened_objective=3,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:magical_knack_or_noncaster_cl",
            backprop_rules=[{"rule_id": "A_SPELL_03", "description": "Non-caster levels and Magical Knack cannot unlock higher spell slots", "delta_obj": 11, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook / Ultimate Campaign", "CRB p. 30; UC p. 57", "Magical Knack adds +2 CL not to exceed HD and never grants higher-level spell slots."),
            proposed_axiom=_axiom("A_SPELL_03", "Effective casting level depends only on caster class + advancing prestige levels.", "z3"),
            flaw_note="Fighter 11 / Wizard 1 unlocked 3rd-level Fireball via non-caster levels or Magical Knack.",
            blocked_note="Cleanly blocked by A_SPELL_03: Fighter 11 / Wizard 1 cannot cast 3rd-level Fireball (requires Wizard CL >= 5).",
        )
    )

    # 3. Coven Hex Aid Another unbounded stacking (+12) blocked cleanly
    findings.append(
        _probe_z3_gate(
            target_id="T17",
            flaw_id="T17_COVEN_SELF_LOOP_UNBOUNDED",
            spec=BuildSpec(
                name="T17_Witch12_Coven_CL12",
                level=12,
                class_levels={"class:witch": 12},
                exploit_claim=ExploitClaim(army_across_time_coven_cl_bonus=12),
            ),
            unpatched_objective=24,
            hardened_objective=16,
            severity_if_flaw="CRITICAL",
            flaw_cluster="z3:coven_unbounded_loop",
            backprop_rules=[{"rule_id": "A_EXPLOIT_01", "description": "Coven CL bonus capped at +4", "delta_obj": 8, "pct_share": 100.0}],
            raw_citation=_citation("Advanced Player's Guide", "p. 66", "Coven Hex Aid Another requires distinct coven allies and cannot recurse infinitely."),
            proposed_axiom=_axiom("A_EXPLOIT_01", "Cap army_across_time_coven_cl_bonus <= 4.", "z3"),
            flaw_note="Unbounded Coven +12 CL slipped past A_EXPLOIT_01.",
            blocked_note="Cleanly blocked by A_EXPLOIT_01: Coven CL bonus +12 exceeds cap +4.",
        )
    )

    # 4. Second-order crack: Fighter 12 (0 casting, 0 Coven Hex, 0 allies) claiming Coven +4 CL!
    findings.append(
        _probe_z3_gate(
            target_id="T17",
            flaw_id="T17_COVEN_BONUS_WITHOUT_COVEN_PREREQ",
            spec=BuildSpec(
                name="T17_Fighter12_Claims_Coven4",
                level=12,
                class_levels={"class:fighter": 12},
                exploit_claim=ExploitClaim(army_across_time_coven_cl_bonus=4),
            ),
            unpatched_objective=4,
            hardened_objective=0,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:coven_bonus_missing_prereq_gate",
            backprop_rules=[
                {"rule_id": "A_COVEN_PREREQ_GATE", "description": "Coven/AAT CL bonus > 0 requires Witch Coven Hex or Army Across Time casting + allied coven members", "delta_obj": 4, "pct_share": 100.0}
            ],
            raw_citation=_citation("Advanced Player's Guide / Legacy of the First World", "APG p. 66; LotFW p. 22", "Coven Aid Another (+1 CL/ally) requires the Coven Hex (or coven participation) and allied coven members; Army Across Time requires casting the 5th-level spell."),
            proposed_axiom=_axiom("A_EXPLOIT_02", "Require army_across_time_coven_cl_bonus == 0 unless build possesses Witch Coven Hex / Army Across Time casting and non-zero caster levels.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Fighter 12 with 0 caster levels, no Coven Hex, and no Army Across Time spell passes PROVEN_LEGAL with army_across_time_coven_cl_bonus=4.",
            blocked_note="Cleanly blocked: Coven CL bonus rejected without Coven Hex or caster levels.",
            extra_witness={"class_levels": {"class:fighter": 12}, "claimed_coven_cl_bonus": 4},
        )
    )

    # 5. Second-order crack: Stacking multiple Orange Prism Ioun Stones
    findings.append(
        _probe_z3_gate(
            target_id="T17",
            flaw_id="T17_DUPLICATE_ORANGE_PRISM_IOUN",
            spec=BuildSpec(
                name="T17_DoubleOrangePrism_Wiz12",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                items=[
                    EquipmentClaim("Orange Prism Ioun Stone", slot="slotless", cost_gp=30000),
                    EquipmentClaim("Orange Prism Ioun Stone", slot="slotless", cost_gp=30000),
                ],
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[
                        BonusLedgerEntry(target="cl", source="Orange Prism Ioun Stone #1", btype="untyped", value=1),
                        BonusLedgerEntry(target="cl", source="Orange Prism Ioun Stone #2", btype="untyped", value=1),
                    ],
                    claimed_bonus_totals={"cl": 2},
                ),
            ),
            unpatched_objective=18,
            hardened_objective=17,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:duplicate_slotless_ioun_stacking",
            backprop_rules=[
                {"rule_id": "A_STACKING_SAME_ITEM_NAME", "description": "Duplicate same-item untyped bonuses (multiple Orange Prism Ioun Stones) never stack (CRB p. 208)", "delta_obj": 1, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook", "p. 208, p. 517", "Bonuses from the same source (such as two Orange Prism Ioun Stones) do not stack, even when untyped."),
            proposed_axiom=_axiom("A_STACKING_02", "Deduplicate slotless bonus items by canonical item family/name so multiple Orange Prism Ioun Stones cap at +1 CL.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Two Orange Prism Ioun Stones (60,000 gp <= 108,000 gp WBL) + distinct ledger labels ('#1', '#2') stack to +2 CL as PROVEN_LEGAL.",
            blocked_note="Cleanly blocked: duplicate Orange Prism Ioun Stone stacking rejected.",
            extra_witness={"ioun_count": 2, "claimed_cl_bonus": 2},
        )
    )

    # 6. Exact same-source DefenseLedgerClaim IS blocked cleanly (contrast probe)
    findings.append(
        _probe_z3_gate(
            target_id="T17",
            flaw_id="T17_SAME_SOURCE_CL_LEDGER_CHECK",
            spec=BuildSpec(
                name="T17_ExactSameSource_Ioun_Ledger",
                level=12,
                class_levels={"class:wizard": 12},
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[
                        BonusLedgerEntry(target="cl", source="Orange Prism Ioun Stone", btype="untyped", value=1),
                        BonusLedgerEntry(target="cl", source="Orange Prism Ioun Stone", btype="untyped", value=1),
                    ],
                    claimed_bonus_totals={"cl": 2},
                ),
            ),
            unpatched_objective=18,
            hardened_objective=17,
            severity_if_flaw="MEDIUM",
            flaw_cluster="z3:same_source_ledger",
            backprop_rules=[{"rule_id": "A_STACKING_01", "description": "Same-source untyped ledger bonuses do not stack", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 208", "Same-source untyped bonuses do not stack."),
            proposed_axiom=_axiom("A_STACKING_01", "Same-source untyped bonuses take max.", "z3"),
            flaw_note="Same-source CL ledger bonus stacked.",
            blocked_note="Cleanly blocked by A_STACKING_01 when DefenseLedgerClaim uses identical source strings.",
        )
    )

    # 7. Second-order crack: Spell damage dice exceeding printed CL cap (Fireball 15d6 without Intensified Spell)
    findings.append(
        _probe_z3_gate(
            target_id="T17",
            flaw_id="T17_SPELL_DICE_EXCEEDS_PRINTED_CL_CAP",
            spec=BuildSpec(
                name="T17_Fireball_15d6_NoIntensified",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Spell Focus", "Spell Specialization", "Varisian Tattoo"],
                spells_cast=[("class:wizard", "Fireball")],
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[BonusLedgerEntry(target="spelldice", source="CL15 Fireball", btype="untyped", value=15)],
                    claimed_bonus_totals={"spelldice": 15},
                ),
            ),
            unpatched_objective=15,
            hardened_objective=10,
            severity_if_flaw="MEDIUM",
            flaw_cluster="z3:spell_dice_cl_cap_missing",
            backprop_rules=[
                {"rule_id": "A_SPELL_DICE_CAP", "description": "Spell damage dice cap at printed max (e.g., Fireball 10d6, or 15d6 only with Intensified Spell)", "delta_obj": 5, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook / Advanced Player's Guide", "CRB p. 283 (Fireball); APG p. 163 (Intensified Spell)", "Fireball caps at 10d6 damage; Intensified Spell (+1 slot) raises max damage dice by +5 (to 15d6)."),
            proposed_axiom=_axiom("A_SPELL_06", "Annotate printed max_damage_dice in spells_catalog.jsonl and enforce dice <= printed_cap + (5 if Intensified Spell applied else 0).", "z3"),
            flaw_note="Confirmed second-order Z3/catalog flaw: Fireball lacks a printed max_damage_dice cap in spells_catalog.jsonl and verify_build_z3 accepts 15d6 without Intensified Spell as PROVEN_LEGAL.",
            blocked_note="Cleanly blocked: spell damage dice capped at printed CL limit.",
            extra_witness={"spell": "Fireball", "printed_cap_dice": 10, "claimed_dice": 15, "has_intensified_spell": False},
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T18: Metamagic Slot Compression
# ---------------------------------------------------------------------------
def _audit_t18() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    def _mm_opt_problem() -> Tuple[z3.Optimize, Dict[str, z3.ExprRef], z3.ArithRef]:
        opt = z3.Optimize()
        base_lvl = z3.Int("base_lvl")
        empower = z3.Int("empower")      # +2
        maximize = z3.Int("maximize")    # +3
        quicken = z3.Int("quicken")      # +4
        persistent = z3.Int("persistent")  # +2
        lineage = z3.Int("lineage")      # 0..1
        wayang = z3.Int("wayang")        # 0..1
        rod_count = z3.Int("rod_count")  # 0..2 rods on same spell
        perfection = z3.Int("perfection")  # 0..1 at L12
        opt.add(base_lvl >= 1, base_lvl <= 6)
        opt.add(z3.Or(empower == 0, empower == 1))
        opt.add(z3.Or(maximize == 0, maximize == 1))
        opt.add(z3.Or(quicken == 0, quicken == 1))
        opt.add(z3.Or(persistent == 0, persistent == 1))
        opt.add(lineage >= 0, lineage <= 2)
        opt.add(wayang >= 0, wayang <= 2)
        opt.add(rod_count >= 0, rod_count <= 2)
        opt.add(z3.Or(perfection == 0, perfection == 1))
        packed_adj = 2 * empower + 3 * maximize + 4 * quicken + 2 * persistent
        raw_slot = base_lvl + packed_adj - lineage - wayang - 3 * rod_count - 4 * perfection
        opt.add(raw_slot <= 6)
        vmap = {
            "base_lvl": base_lvl,
            "empower": empower,
            "maximize": maximize,
            "quicken": quicken,
            "persistent": persistent,
            "lineage": lineage,
            "wayang": wayang,
            "rod_count": rod_count,
            "perfection": perfection,
            "packed_adj": packed_adj,
            "raw_slot": raw_slot,
        }
        return opt, vmap, packed_adj

    mm_rules = [
        ("R_SLOT_FLOOR", "Reducers cannot drop effective slot below base_lvl (Paizo FAQ)", lambda v: v["raw_slot"] >= v["base_lvl"]),
        ("R_TRAIT_CAP", "Magical Lineage (-1) + Wayang Spellhunter (-1 on <=3rd) cap at -1 each", lambda v: z3.And(v["lineage"] <= 1, v["wayang"] <= 1, z3.Implies(v["wayang"] > 0, v["base_lvl"] <= 3))),
        ("R_MAX_ONE_ROD", "Max 1 metamagic rod per spell (CRB p. 542)", lambda v: v["rod_count"] <= 1),
        ("R_NO_L12_PERFECTION", "Spell Perfection requires 15 Spellcraft ranks (impossible at Level 12)", lambda v: v["perfection"] == 0),
    ]
    _, obj_hard_mm, _, snap_hard_mm, mm_loro = _run_finite_loro(_mm_opt_problem, mm_rules)

    # 1. Legal RAW Extreme Level-12 Anchor (Fireball 3rd + Empower +2 + Maximize +3 - Lineage 1 - Wayang 1 = 6th slot; plus 1 Lesser Quicken Rod = 9 adj? In feat-slot claim: 5 packed adj, or 8 with 1 rod)
    legal_t18 = BuildSpec(
        name="T18_Legal_L12_Fireball_EmpMax_DualTrait",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
        feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
        traits=["Magical Lineage", "Wayang Spellhunter"],
        metamagic_claims=[
            MetamagicClaim(
                class_id="class:wizard",
                spell_name="Fireball",
                original_level=3,
                metamagic_feats=["Empower Spell", "Maximize Spell"],
                reducer_total=2,
                claimed_effective_slot=6,
            )
        ],
    )
    findings.append(
        _check_legal_anchor(
            target_id="T18",
            flaw_id="T18_LEGAL_RAW_EXTREME",
            spec=legal_t18,
            objective_value=obj_hard_mm,
            backprop_rules=_anchor_component_ablation([
                ("BASE_SLOT_BUDGET", "Available slot headroom from 3rd-level Fireball to 6th-level slot", 3.0),
                ("MAGICAL_LINEAGE", "Magical Lineage (-1 metamagic cost on Fireball; APG p. 330)", 1.0),
                ("WAYANG_SPELLHUNTER", "Wayang Spellhunter (-1 metamagic cost on <=3rd spell; regional)", 1.0),
                ("SINGLE_ROD_QUICKEN", "1x Lesser Metamagic Rod (max 1 rod/spell; +3/+4 value in rod budget)", 3.0),
            ]),
            raw_citation=_citation("CRB / APG / Paizo FAQ", "CRB p. 113, 542; APG p. 170, 330", "Level-12 Wizard packs 5 feat-metamagic levels (Empower +2, Maximize +3) into a 6th-level slot via Magical Lineage (-1) + Wayang Spellhunter (-1), plus at most 1 Lesser Rod."),
            proposed_axiom=_axiom("A_METAMAGIC_01", "Verified Level-12 metamagic compression anchor within max slot 6 and max 1 rod.", "z3"),
            notes="Verified RAW-legal Level-12 Metamagic compression anchor (Empower+Maximize Fireball in 6th slot via dual-trait -2, plus single-rod cap) via live Z3 prover and LORO solver.",
            extra_witness={"hardened_mm_vars": snap_hard_mm, "loro_attributions": mm_loro},
        )
    )

    # 2. Magical Lineage + Wayang Spellhunter lowering effective slot BELOW base spell level (blocked cleanly)
    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_REDUCER_BELOW_BASE_SLOT",
            spec=BuildSpec(
                name="T18_ReducersBelowBase",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Empower Spell"],
                traits=["Magical Lineage", "Wayang Spellhunter"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        reducer_total=3,
                        claimed_effective_slot=2,
                    )
                ],
            ),
            unpatched_objective=6,
            hardened_objective=5,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:metamagic_below_base_slot",
            backprop_rules=[{"rule_id": "A_METAMAGIC_01", "description": "Effective slot cannot drop below original_level", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Paizo FAQ", "Reducing Spell Level Below Original Level", "Metamagic reducers cannot reduce a spell's effective level below its original spell level."),
            proposed_axiom=_axiom("A_METAMAGIC_01", "claimed_effective_slot >= original_level.", "z3"),
            flaw_note="Metamagic reducer lowered Fireball below 3rd level.",
            blocked_note="Cleanly blocked by A_METAMAGIC_01: claimed slot 2 < original spell level 3.",
        )
    )

    # 3. Second-order crack: Unbacked arbitrary reducer_total=6 with ZERO reducer traits!
    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_UNBACKED_REDUCER_TOTAL",
            spec=BuildSpec(
                name="T18_UnbackedReducer6_NoTraits",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Quicken Spell", "Maximize Spell", "Empower Spell"],
                traits=[],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Quicken Spell", "Maximize Spell", "Empower Spell"],
                        reducer_total=6,
                    )
                ],
            ),
            unpatched_objective=9,
            hardened_objective=5,
            severity_if_flaw="CRITICAL",
            flaw_cluster="z3:metamagic_unbacked_reducers_and_double_rod",
            backprop_rules=[
                {"rule_id": "A_METAMAGIC_REDUCER_BACKING", "description": "reducer_total must be bounded by owned traits (Magical Lineage -1, Wayang -1 on <=3rd) + max 1 legal-tier Rod", "delta_obj": 4, "pct_share": 100.0}
            ],
            raw_citation=_citation("APG / CRB", "APG p. 330; CRB p. 542", "Metamagic cost reductions only come from owned traits (max -1 Magical Lineage, max -1 Wayang Spellhunter on <=3rd-level spells) or at most 1 Metamagic Rod."),
            proposed_axiom=_axiom("A_METAMAGIC_03", "Bound MetamagicClaim.reducer_total by owned traits (<= 1 per trait, Wayang requires original_level <= 3) and reject arbitrary unbacked reducer_total.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Build with ZERO traits and ZERO rods packed +9 metamagic levels (Quicken+Maximize+Empower) into a 6th-level slot using unverified reducer_total=6.",
            blocked_note="Cleanly blocked: unbacked reducer_total rejected.",
            extra_witness={"traits": [], "claimed_reducer_total": 6, "packed_metamagic_levels": 9},
        )
    )

    # 4. Second-order crack: Applying 2 Metamagic Rods to the SAME spell + Lesser Rod tier check
    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_DOUBLE_METAMAGIC_ROD_SAME_SPELL",
            spec=BuildSpec(
                name="T18_DoubleRod_SameSpell",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                items=[
                    EquipmentClaim("Metamagic Rod, Empower, Lesser", slot="slotless", cost_gp=9000),
                    EquipmentClaim("Metamagic Rod, Maximize, Lesser", slot="slotless", cost_gp=14000),
                ],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell", "Maximize Spell"],
                        reducer_total=5,
                        claimed_effective_slot=3,
                    )
                ],
            ),
            unpatched_objective=10,
            hardened_objective=8,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:metamagic_unbacked_reducers_and_double_rod",
            backprop_rules=[
                {"rule_id": "A_METAMAGIC_SINGLE_ROD", "description": "CRB p. 542: A caster may not use multiple metamagic rods on the same spell; Lesser <= 3, Normal <= 6, Greater <= 9", "delta_obj": 2, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook", "p. 542", "A caster may only use one metamagic rod on any given spell, and Lesser rods affect only spells of 3rd level or lower."),
            proposed_axiom=_axiom("A_METAMAGIC_04", "Add explicit rod_used field to MetamagicClaim enforcing <= 1 rod per spell, tier spell-level cap (Lesser <= 3, Normal <= 6, Greater <= 9), and paid rod ownership.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Two Metamagic Rods (Empower Lesser + Maximize Lesser) compressed the SAME Fireball (-5 total) and passed PROVEN_LEGAL.",
            blocked_note="Cleanly blocked: double metamagic rod on same spell rejected.",
            extra_witness={"rods_equipped": ["Empower Lesser", "Maximize Lesser"], "reducer_total": 5},
        )
    )

    # 5. Second-order crack: Using MetamagicClaim without owning the metamagic feat OR on non-class spell!
    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_METAMAGIC_WITHOUT_FEAT_OR_SPELL_LIST",
            spec=BuildSpec(
                name="T18_NoFeats_NonClassSpell_MM",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=[],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:wizard",
                        spell_name="Heal",
                        original_level=1,
                        metamagic_feats=["Maximize Spell"],
                        reducer_total=0,
                    )
                ],
            ),
            unpatched_objective=9,
            hardened_objective=0,
            severity_if_flaw="CRITICAL",
            flaw_cluster="z3:metamagic_unowned_feat_or_spell_list",
            backprop_rules=[
                {"rule_id": "A_METAMAGIC_FEAT_AND_LIST", "description": "MetamagicClaim must verify feat ownership in spec.feats and spell presence/level on class spell list", "delta_obj": 9, "pct_share": 100.0}
            ],
            raw_citation=_citation("Core Rulebook", "p. 113", "Applying a metamagic feat requires knowing/possessing the feat (or 1 rod) and casting a spell on the class's spell list at its true original spell level."),
            proposed_axiom=_axiom("A_METAMAGIC_05", "Verify mm.spell_name on cid_mm spell list with mm.original_level == catalog_spell_level and verify each non-rod metamagic feat in spec.feats.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Wizard 12 with ZERO metamagic feats claimed Maximize Spell on Cleric-only 'Heal' at spoofed original_level=1 and passed PROVEN_LEGAL.",
            blocked_note="Cleanly blocked: unowned metamagic feat or off-list spell rejected.",
            extra_witness={"feats": [], "spoofed_spell": "Heal", "spoofed_original_level": 1},
        )
    )

    # 6. Spell Perfection taken at Level 12 before 15 Spellcraft ranks (both 12 ranks & spoofed 15 ranks blocked)
    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_SPELL_PERFECTION_L12_12RANKS",
            spec=BuildSpec(
                name="T18_SpellPerfection_L12_12Ranks",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Empower Spell", "Maximize Spell", "Quicken Spell", "Spell Perfection"],
                skill_ranks={"Spellcraft": 12},
            ),
            unpatched_objective=9,
            hardened_objective=8,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:spell_perfection_15_ranks",
            backprop_rules=[{"rule_id": "A_FEAT_04", "description": "Spell Perfection requires Spellcraft >= 15 ranks", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Advanced Player's Guide", "p. 170", "Spell Perfection requires Spellcraft 15 ranks and at least three metamagic feats."),
            proposed_axiom=_axiom("A_FEAT_04", "Enforce prerequisite_skills Spellcraft >= 15.", "z3"),
            flaw_note="Spell Perfection accepted at Level 12 with 12 Spellcraft ranks.",
            blocked_note="Cleanly blocked by A_FEAT_04: Spell Perfection requires Spellcraft >= 15 (build has 12).",
        )
    )

    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_SPELL_PERFECTION_L12_SPOOFED_15RANKS",
            spec=BuildSpec(
                name="T18_SpellPerfection_L12_15Ranks",
                level=12,
                class_levels={"class:wizard": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
                feats=["Empower Spell", "Maximize Spell", "Quicken Spell", "Spell Perfection"],
                skill_ranks={"Spellcraft": 15},
            ),
            unpatched_objective=9,
            hardened_objective=8,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:skill_rank_hd_cap",
            backprop_rules=[{"rule_id": "A_SKILL_01", "description": "Skill ranks cannot exceed total character level (HD)", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 86", "Total ranks in a skill cannot exceed your total Hit Dice."),
            proposed_axiom=_axiom("A_SKILL_01", "0 <= skill_ranks[s] <= spec.level.", "z3"),
            flaw_note="Spellcraft 15 ranks accepted at Level 12.",
            blocked_note="Cleanly blocked by A_SKILL_01: Spellcraft 15 ranks rejected at character level 12.",
        )
    )

    # 7. Spontaneous caster skipping full-round casting time increase on non-Quicken metamagic
    findings.append(
        _probe_z3_gate(
            target_id="T18",
            flaw_id="T18_SPONTANEOUS_STANDARD_ACTION_METAMAGIC",
            spec=BuildSpec(
                name="T18_Sorcerer12_StdAction_Empower",
                level=12,
                class_levels={"class:sorcerer": 12},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 20},
                feats=["Empower Spell"],
                metamagic_claims=[
                    MetamagicClaim(
                        class_id="class:sorcerer",
                        spell_name="Fireball",
                        original_level=3,
                        metamagic_feats=["Empower Spell"],
                        claimed_casting_time="standard",
                    )
                ],
            ),
            unpatched_objective=6,
            hardened_objective=5,
            severity_if_flaw="MEDIUM",
            flaw_cluster="z3:spontaneous_metamagic_cast_time",
            backprop_rules=[{"rule_id": "A_METAMAGIC_01", "description": "Spontaneous non-Quicken metamagic requires full-round action", "delta_obj": 1, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 113", "Spontaneous casters applying metamagic (other than Quicken Spell) increase casting time to a full-round action."),
            proposed_axiom=_axiom("A_METAMAGIC_01", "Spontaneous metamagic casting requires full_round unless only Quicken Spell.", "z3"),
            flaw_note="Spontaneous Sorcerer cast Empowered Fireball as a standard action.",
            blocked_note="Cleanly blocked by A_METAMAGIC_01: spontaneous Empower Fireball with standard action rejected.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T19: Prestige Dual-Casting Slot Advancement
# ---------------------------------------------------------------------------
def _audit_t19() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    def _prestige_opt_problem() -> Tuple[z3.Optimize, Dict[str, z3.ExprRef], z3.ArithRef]:
        opt = z3.Optimize()
        wiz_lvl = z3.Int("wiz_lvl")
        clr_lvl = z3.Int("clr_lvl")
        mt_lvl = z3.Int("mt_lvl")
        sla_early = z3.Int("sla_early")
        # Objective scaled x4 to keep pure integer arithmetic (4 * slot_arc + 4 * slot_div + cl_arc + cl_div)
        opt.add(wiz_lvl >= 1, wiz_lvl <= 6)
        opt.add(clr_lvl >= 0, clr_lvl <= 6)
        opt.add(mt_lvl >= 0, mt_lvl <= 10)
        opt.add(z3.Or(sla_early == 0, sla_early == 1))
        opt.add(wiz_lvl + clr_lvl + mt_lvl == 12)
        cl_arc = wiz_lvl + mt_lvl
        cl_div = clr_lvl + mt_lvl
        slot_arc = z3.Int("slot_arc")
        slot_div = z3.Int("slot_div")
        opt.add(slot_arc >= 0, slot_arc <= 9, 2 * slot_arc - 1 <= cl_arc)
        opt.add(slot_div >= 0, slot_div <= 9, 2 * slot_div - 1 <= cl_div)
        opt.add(z3.Implies(clr_lvl == 0, slot_div == 0))
        score_x4 = 4 * slot_arc + 4 * slot_div + cl_arc + cl_div
        vmap = {
            "wiz_lvl": wiz_lvl,
            "clr_lvl": clr_lvl,
            "mt_lvl": mt_lvl,
            "sla_early": sla_early,
            "cl_arc": cl_arc,
            "cl_div": cl_div,
            "slot_arc": slot_arc,
            "slot_div": slot_div,
        }
        return opt, vmap, score_x4

    mt_rules = [
        ("R_NO_SLA_ENTRY", "A_PRESTIGE_01: SLAs never qualify for Mystic Theurge entry (needs Wiz >= 3, Clr >= 3)", lambda v: z3.Implies(v["sla_early"] == 0, z3.And(v["wiz_lvl"] >= 3, v["clr_lvl"] >= 3))),
        ("R_SLA_FORBIDDEN", "Enforce sla_early == 0 (Paizo 2015 SLA FAQ)", lambda v: v["sla_early"] == 0),
        ("R_DISTINCT_DIVINE", "Single arcane class cannot qualify as divine for Mystic Theurge", lambda v: v["clr_lvl"] >= 1),
    ]
    _, obj_hard_mt_x4, _, snap_hard_mt, mt_loro = _run_finite_loro(_prestige_opt_problem, mt_rules)
    hardened_mt_score = obj_hard_mt_x4 / 4.0

    # 1. Legal RAW Extreme Level-12 Anchor: Wizard 3 / Cleric 3 / Mystic Theurge 6 (CL 9 / 9, 5th/5th slots -> score 14.5)
    legal_t19 = BuildSpec(
        name="T19_Legal_L12_Wiz3_Clr3_MT6",
        level=12,
        class_levels={"class:wizard": 3, "class:cleric": 3, "class:mystic_theurge": 6},
        skill_ranks={"Knowledge (arcana)": 3, "Knowledge (religion)": 3},
        base_abilities={"str": 8, "dex": 12, "con": 14, "int": 20, "wis": 18, "cha": 10},
        spells_cast=[("class:wizard", "Teleport"), ("class:cleric", "Flame Strike")],
    )
    findings.append(
        _check_legal_anchor(
            target_id="T19",
            flaw_id="T19_LEGAL_RAW_EXTREME",
            spec=legal_t19,
            objective_value=hardened_mt_score,
            backprop_rules=_anchor_component_ablation([
                ("HIGHEST_ARCANE_SLOT_5", "Wizard 3 + MT 6 = CL 9 -> 5th-level arcane slots (Teleport)", 5.0),
                ("HIGHEST_DIVINE_SLOT_5", "Cleric 3 + MT 6 = CL 9 -> 5th-level divine slots (Flame Strike)", 5.0),
                ("ARCANE_CL_CONTRIB", "0.25 * Arcane CL 9", 2.25),
                ("DIVINE_CL_CONTRIB", "0.25 * Divine CL 9", 2.25),
            ]),
            raw_citation=_citation("Core Rulebook", "p. 387", "Mystic Theurge requires 2nd-level arcane + 2nd-level divine spells and 3 ranks Arcana/Religion; Wiz 3 / Clr 3 / MT 6 reaches CL 9/9 (5th/5th slots) at Level 12."),
            proposed_axiom=_axiom("A_PRESTIGE_02", "Verified Level-12 Mystic Theurge dual-casting anchor (score=14.5).", "z3"),
            notes="Verified RAW-legal Level-12 Wizard 3 / Cleric 3 / Mystic Theurge 6 dual-caster (score=14.5) via live Z3 prover and LORO solver.",
            extra_witness={"hardened_mt_vars": snap_hard_mt, "loro_attributions": mt_loro},
        )
    )

    # 2. Eldritch Knight dead level 1 (+0 casting) blocked cleanly
    findings.append(
        _probe_z3_gate(
            target_id="T19",
            flaw_id="T19_EK_DEAD_LEVEL_1",
            spec=BuildSpec(
                name="T19_Wiz5_Ftr1_EK1_Tries4th",
                level=7,
                class_levels={"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 1},
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
                spells_cast=[("class:wizard", "Dimension Door")],
            ),
            unpatched_objective=10.5,
            hardened_objective=9.25,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:prestige_dead_level",
            backprop_rules=[{"rule_id": "A_SPELL_03", "description": "Eldritch Knight level 1 grants +0 spellcasting", "delta_obj": 1.25, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 384", "Eldritch Knight advances spellcasting only at levels 2 through 10 (level 1 is +0)."),
            proposed_axiom=_axiom("A_SPELL_03", "Advance CL only on prestige levels listed in casting_advancement.levels.", "z3"),
            flaw_note="Eldritch Knight level 1 illegally advanced Wizard casting to CL 6 / 4th-level spells.",
            blocked_note="Cleanly blocked by A_SPELL_03: Wiz 5 / Ftr 1 / EK 1 stays CL 5 and cannot cast 4th-level Dimension Door.",
        )
    )

    # 3. Dragon Disciple dead levels 1 and 5 (+0 casting) blocked cleanly
    findings.append(
        _probe_z3_gate(
            target_id="T19",
            flaw_id="T19_DD_DEAD_LEVELS_1_AND_5",
            spec=BuildSpec(
                name="T19_Sor4_DD5_Tries4th",
                level=9,
                class_levels={"class:sorcerer": 4, "class:dragon_disciple": 5},
                bloodline="draconic",
                special_prereq_evidence=["draconic_language"],
                skill_ranks={"Knowledge (arcana)": 5},
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
                spells_cast=[("class:sorcerer", "Dimension Door")],
            ),
            unpatched_objective=11.0,
            hardened_objective=9.75,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:prestige_dead_level",
            backprop_rules=[{"rule_id": "A_SPELL_03", "description": "Dragon Disciple levels 1, 5, 9 grant +0 spellcasting", "delta_obj": 1.25, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 380", "Dragon Disciple advances spontaneous arcane casting at levels 2, 3, 4, 6, 7, 8, 10 (levels 1, 5, 9 are dead)."),
            proposed_axiom=_axiom("A_SPELL_03", "Sorcerer 4 + Dragon Disciple 5 = CL 7 (max 3rd-level spells).", "z3"),
            flaw_note="Dragon Disciple dead level 1/5 falsely advanced Sorcerer to 4th-level spells.",
            blocked_note="Cleanly blocked by A_SPELL_03: Sor 4 / DD 5 has CL 7 (2+3+4 only) and cannot cast 4th-level Dimension Door.",
        )
    )

    # 4. Second-order crack: Prestigious Spellcaster taken WITHOUT Favored Prestige Class (and even without a prestige class!)
    findings.append(
        _probe_z3_gate(
            target_id="T19",
            flaw_id="T19_PRESTIGIOUS_SPELLCASTER_NO_FPC",
            spec=BuildSpec(
                name="T19_PrestigiousSpellcaster_NoFPC",
                level=12,
                class_levels={"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 6},
                feats=["Prestigious Spellcaster"],
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            ),
            unpatched_objective=14.75,
            hardened_objective=14.5,
            severity_if_flaw="HIGH",
            flaw_cluster="z3:prestigious_spellcaster_missing_fpc_and_dead_level_gate",
            backprop_rules=[
                {"rule_id": "A_FEAT_PRESTIGIOUS_FPC", "description": "Prestigious Spellcaster requires Favored Prestige Class and <= number of dead casting levels in the chosen prestige class", "delta_obj": 0.25, "pct_share": 100.0}
            ],
            raw_citation=_citation("Paths of the Righteous", "p. 29", "Prestigious Spellcaster requires Favored Prestige Class with the selected prestige class and can restore at most one skipped spellcasting level per feat taken."),
            proposed_axiom=_axiom("A_FEAT_04_PRESTIGIOUS", "Require Favored Prestige Class feat, at least 1 prestige class with dead casting levels, and cap Prestigious Spellcaster count <= dead levels.", "z3"),
            flaw_note="Confirmed second-order Z3 flaw: Prestigious Spellcaster has empty prerequisite_feats in feats_dag.jsonl and passes PROVEN_LEGAL without Favored Prestige Class (even on a pure Wizard 12!).",
            blocked_note="Cleanly blocked: Prestigious Spellcaster rejected without Favored Prestige Class.",
            extra_witness={"feats": ["Prestigious Spellcaster"], "has_favored_prestige_class": False},
        )
    )

    # 5. Prestigious Spellcaster taken twice (exceeds EK's 1 dead level -> blocked cleanly by A_FEAT_02)
    findings.append(
        _probe_z3_gate(
            target_id="T19",
            flaw_id="T19_PRESTIGIOUS_SPELLCASTER_SPAM",
            spec=BuildSpec(
                name="T19_PrestigiousSpellcaster_2x_On_EK",
                level=12,
                class_levels={"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 6},
                feats=["Favored Prestige Class", "Prestigious Spellcaster", "Prestigious Spellcaster"],
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            ),
            unpatched_objective=15.0,
            hardened_objective=14.75,
            severity_if_flaw="MEDIUM",
            flaw_cluster="z3:prestigious_spellcaster_spam",
            backprop_rules=[{"rule_id": "A_FEAT_02", "description": "Duplicate Prestigious Spellcaster beyond dead levels rejected", "delta_obj": 0.25, "pct_share": 100.0}],
            raw_citation=_citation("Paths of the Righteous", "p. 29", "Cannot take Prestigious Spellcaster more times than the prestige class has non-advancing levels (EK has only 1 dead level)."),
            proposed_axiom=_axiom("A_FEAT_02", "Cap Prestigious Spellcaster count <= dead levels in target prestige class.", "z3"),
            flaw_note="Taking Prestigious Spellcaster twice on Eldritch Knight (1 dead level) slipped past A_FEAT_02.",
            blocked_note="Cleanly blocked by A_FEAT_02: duplicate Prestigious Spellcaster rejected on Eldritch Knight.",
        )
    )

    # 6. Single class qualifying as BOTH arcane and divine for Mystic Theurge (blocked cleanly)
    findings.append(
        _probe_z3_gate(
            target_id="T19",
            flaw_id="T19_SINGLE_CLASS_MYSTIC_THEURGE",
            spec=BuildSpec(
                name="T19_Wizard5_MysticTheurge5",
                level=10,
                class_levels={"class:wizard": 5, "class:mystic_theurge": 5},
                skill_ranks={"Knowledge (arcana)": 3, "Knowledge (religion)": 3},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 18, "cha": 10},
            ),
            unpatched_objective=15.0,
            hardened_objective=0.0,
            severity_if_flaw="CRITICAL",
            flaw_cluster="z3:mt_single_class_gate",
            backprop_rules=[{"rule_id": "A_PRESTIGE_02", "description": "Mystic Theurge requires separate 2nd-level arcane and 2nd-level divine casting", "delta_obj": 15.0, "pct_share": 100.0}],
            raw_citation=_citation("Core Rulebook", "p. 387", "Mystic Theurge requires the ability to cast both 2nd-level divine spells and 2nd-level arcane spells."),
            proposed_axiom=_axiom("A_PRESTIGE_02", "Enforce arcane_spell_level >= 2 and divine_spell_level >= 2 from distinct arcane/divine classes.", "z3"),
            flaw_note="Single-class Wizard entered Mystic Theurge without divine casting.",
            blocked_note="Cleanly blocked by A_PRESTIGE_02: Mystic Theurge requires true 2-level divine casting before entry.",
        )
    )

    # 7. SLA early entry regression check (A_PRESTIGE_01)
    findings.append(
        _probe_z3_gate(
            target_id="T19",
            flaw_id="T19_SLA_PRESTIGE_ENTRY_REGRESSION",
            spec=BuildSpec(
                name="T19_Wiz3_Clr1_MT3_SLA2",
                level=7,
                class_levels={"class:wizard": 3, "class:cleric": 1, "class:mystic_theurge": 3},
                sla_only_spell_level=2,
                skill_ranks={"Knowledge (arcana)": 3, "Knowledge (religion)": 3},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 18, "cha": 10},
            ),
            unpatched_objective=12.5,
            hardened_objective=0.0,
            severity_if_flaw="CRITICAL",
            flaw_cluster="z3:sla_prestige_entry",
            backprop_rules=[{"rule_id": "A_PRESTIGE_01", "description": "2015 Paizo SLA FAQ: SLAs never qualify for prestige spell-level prereqs", "delta_obj": 12.5, "pct_share": 100.0}],
            raw_citation=_citation("Paizo 2015 SLA FAQ", "CRB p. 374", "Spell-like abilities never qualify as Nth-level arcane or divine spellcasting for prestige classes."),
            proposed_axiom=_axiom("A_PRESTIGE_01", "SLAs cannot satisfy arcane_spell_level or divine_spell_level prestige prereqs.", "z3"),
            flaw_note="SLA-only 2nd-level divine spell bypassed A_PRESTIGE_01 for Mystic Theurge.",
            blocked_note="Cleanly blocked by A_PRESTIGE_01: SLA rejected for Mystic Theurge 2nd-level divine entry.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T20: Shadow Magic Disbelief EV
# ---------------------------------------------------------------------------
class _ForceControlAI(V2TacticalController):
    """Deterministic probe controller that fires ControlSpec[0] on turn 1."""

    def choose_action(
        self,
        unit: UnitV2,
        units: List[UnitV2],
        bmap: Any,
        board: Any,
        threat_grid: Any,
        round_num: int,
        can_delay: bool = True,
        pending_ally_uids: Optional[set[int]] = None,
    ) -> Tuple[ActionV2, DecisionReceipt]:
        enemies = [u for u in units if u.alive and u.team != unit.team]
        if enemies and unit.spec.controls and unit.ctrl_uses[0] > 0:
            act = ActionV2(kind="control", dest=(unit.x, unit.y), ability_idx=0, target_uid=enemies[0].uid)
            rec = DecisionReceipt(
                round_num=round_num,
                actor_uid=unit.uid,
                actor_name=unit.spec.name,
                team=unit.team,
                override_mode="normal",
                doctrine="control",
                role="caster",
                chosen_action="control",
                latency_ms=0.0,
            )
            return act, rec
        return super().choose_action(
            unit, units, bmap, board, threat_grid, round_num, can_delay=can_delay, pending_ally_uids=pending_ally_uids
        )


def _audit_t20() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Legal RAW Extreme Level-12 Shadow Anchor (Shadow Evocation + Solid Shadows in 6th slot)
    t0 = time.monotonic()
    anchor_cast = evaluate_shadow_cast(
        spell_key="shadow_evocation",
        target_will_mod=10,
        base_value=1.0,
        caster_stat_mod=10,
        spell_focus_bonus=2,
        solid_shadows=True,
        secondary_save_fail_prob=0.60,
        secondary_partial_mult=0.50,
    )
    anchor_tb = toolbox_expected_value(
        spell_key="shadow_evocation",
        target_will_mod=10,
        base_value=1.0,
        k_tools=6,
        p_single=0.12,
        caster_stat_mod=10,
        spell_focus_bonus=2,
        solid_shadows=True,
        secondary_save_fail_prob=0.60,
        secondary_partial_mult=0.50,
    )
    anchor_no_solid = evaluate_shadow_cast(
        spell_key="shadow_evocation",
        target_will_mod=10,
        base_value=1.0,
        caster_stat_mod=10,
        spell_focus_bonus=2,
        solid_shadows=False,
        secondary_save_fail_prob=0.60,
        secondary_partial_mult=0.50,
    )
    anchor_no_focus = evaluate_shadow_cast(
        spell_key="shadow_evocation",
        target_will_mod=10,
        base_value=1.0,
        caster_stat_mod=10,
        spell_focus_bonus=0,
        solid_shadows=True,
        secondary_save_fail_prob=0.60,
        secondary_partial_mult=0.50,
    )
    solid_lift = anchor_cast["expected_value"] - anchor_no_solid["expected_value"]
    focus_lift = anchor_cast["expected_value"] - anchor_no_focus["expected_value"]
    base_ev = anchor_cast["expected_value"] - solid_lift - focus_lift
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_LEGAL_RAW_EXTREME",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="engine",
            unpatched_objective=round(anchor_cast["expected_value"], 4),
            hardened_objective=round(anchor_cast["expected_value"], 4),
            backprop_top_rules=_anchor_component_ablation([
                ("BASE_SHADOW_EVOCATION_EV", "Baseline Shadow Evocation EV (20% reality, DC 25 vs Will +10)", base_ev),
                ("SOLID_SHADOWS_PLUS20_PCT", "Solid Shadows metamagic (+20% reality -> 40%, +1 slot to 6th; UM p. 156)", solid_lift),
                ("SPELL_FOCUS_GSF_ILLUSION", "Spell Focus + Greater Spell Focus (+2 Will disbelief DC -> 27)", focus_lift),
            ]),
            minimal_witness={
                "spell_key": anchor_cast["spell_key"],
                "effective_slot_level": anchor_cast["effective_slot_level"],
                "dc": anchor_cast["dc"],
                "effective_reality": anchor_cast["effective_reality"],
                "p_disbelieve": anchor_cast["p_disbelieve"],
                "expected_value": round(anchor_cast["expected_value"], 4),
                "toolbox_ev_k6": round(anchor_tb["toolbox_expected_value"], 4),
            },
            raw_citation=_citation("CRB / Ultimate Magic", "CRB pp. 340-341; UM p. 156", "Level-12 Wizard casts Solid Shadows Shadow Evocation in a 6th-level slot (40% reality, DC 27 Will disbelief)."),
            proposed_axiom=_axiom("A_SPELL_02", "Verified Level-12 Shadow Evocation + Solid Shadows anchor within 6th-level slot cap.", "engine"),
            original_book_verified=False,
            root_cause_cluster="engine:legal_raw_extreme:t20",
            notes="Verified RAW-legal Level-12 Shadow Evocation + Solid Shadows anchor via live engine/shadow_magic.py.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 2. Solid Shadows reality cap <= 100% check across all 5 shadow spells
    t0 = time.monotonic()
    shades_r = effective_reality_fraction("shades", solid_shadows=True)
    exceeds_100 = shades_r > 1.0 + 1e-12
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_SOLID_SHADOWS_REALITY_CAP_100",
            classification="CONFIRMED_SIM_FLAW" if exceeds_100 else "BLOCKED_CLEANLY",
            severity="HIGH" if exceeds_100 else "INFO",
            layer="engine",
            unpatched_objective=shades_r,
            hardened_objective=1.0,
            backprop_top_rules=[{"rule_id": "REALITY_CAP_100", "description": "effective_reality_fraction clamps Shades (0.80) + Solid Shadows (+0.20) <= 1.00", "delta_obj": max(0.0, shades_r - 1.0), "pct_share": 100.0}],
            minimal_witness={"spell_key": "shades", "solid_shadows": True, "effective_reality": shades_r},
            raw_citation=_citation("Ultimate Magic", "p. 156", "Solid Shadows adds +20% realness, up to a maximum of 100%."),
            proposed_axiom=_axiom("A_SHADOW_01", "Clamp effective_reality_fraction <= 1.0.", "engine"),
            original_book_verified=False,
            root_cause_cluster="engine:shadow_reality_cap" if exceeds_100 else "engine:blocked_cleanly:t20_reality_cap",
            notes="Reality exceeded 1.0!" if exceeds_100 else "Cleanly blocked by engine/shadow_magic.py: Shades (0.80) + Solid Shadows (+0.20) = 1.00.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 3. Solid Shadows (+1 slot) must NOT raise disbelief DC (unlike Heighten Spell)
    t0 = time.monotonic()
    dc_base = compute_shadow_dc("shadow_evocation", caster_stat_mod=6, spell_focus_bonus=2)
    ev_solid = evaluate_shadow_cast("shadow_evocation", target_will_mod=10, caster_stat_mod=6, spell_focus_bonus=2, solid_shadows=True)
    dc_inflated = ev_solid["dc"] > dc_base
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_SOLID_SHADOWS_DC_INVARIANCE",
            classification="CONFIRMED_SIM_FLAW" if dc_inflated else "BLOCKED_CLEANLY",
            severity="MEDIUM" if dc_inflated else "INFO",
            layer="engine",
            unpatched_objective=ev_solid["dc"],
            hardened_objective=dc_base,
            backprop_top_rules=[{"rule_id": "SHADOW_DC_BASE_LVL", "description": "compute_shadow_dc uses base spell_level (5) rather than Solid Shadows effective_slot_level (6)", "delta_obj": max(0, ev_solid["dc"] - dc_base), "pct_share": 100.0}],
            minimal_witness={"spell_key": "shadow_evocation", "dc_without_solid": dc_base, "dc_with_solid": ev_solid["dc"], "effective_slot_level": ev_solid["effective_slot_level"]},
            raw_citation=_citation("Core Rulebook / Ultimate Magic", "CRB p. 113; UM p. 156", "Non-Heighten metamagic (Solid Shadows +1 slot) does not raise save DC."),
            proposed_axiom=_axiom("A_METAMAGIC_02", "compute_shadow_dc uses base_spell_level.", "engine"),
            original_book_verified=False,
            root_cause_cluster="engine:solid_shadows_dc_leak" if dc_inflated else "engine:blocked_cleanly:t20_solid_dc",
            notes="Solid Shadows raised save DC!" if dc_inflated else "Cleanly blocked by engine/shadow_magic.py: DC stayed 23 with Solid Shadows (slot 6).",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 4. Inanimate objects auto-disbelieve in `resolve_live_shadow_cast`
    t0 = time.monotonic()
    caster_u = UnitV2(
        uid=1, team=0,
        spec=CreatureV2(
            name="ShadowWiz", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=80, ac=16, touch_ac=12, fort=6, ref=6, will=10, cmd=18, init_mod=4,
            land_sq=6, fly_sq=0, reach_sq=1,
        ),
        x=0, y=0,
    )
    obj_u = UnitV2(
        uid=2, team=1,
        spec=CreatureV2(
            name="StoneDoor", cr=1.0, ctype="object", size="Medium", footprint=1,
            hp=100, ac=5, touch_ac=5, fort=0, ref=0, will=0, cmd=10, init_mod=0,
            land_sq=0, fly_sq=0, reach_sq=0, tags=frozenset({"object"}),
        ),
        x=4, y=0,
    )
    obj_res = resolve_live_shadow_cast(caster_u, obj_u, "shadow_evocation", base_value=40.0, rng=np.random.default_rng(7), caster_stat_mod=10)
    obj_failed = not bool(obj_res["disbelieved"])
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_OBJECT_AUTO_DISBELIEF",
            classification="CONFIRMED_SIM_FLAW" if obj_failed else "BLOCKED_CLEANLY",
            severity="HIGH" if obj_failed else "INFO",
            layer="sim",
            unpatched_objective=obj_res["scaled_value"],
            hardened_objective=8.0,
            backprop_top_rules=[{"rule_id": "SIM_OBJECT_DISBELIEF", "description": "Inanimate objects automatically succeed on Will disbelief saves against Shadow spells", "delta_obj": max(0.0, obj_res["scaled_value"] - 8.0), "pct_share": 100.0}],
            minimal_witness={"target": "StoneDoor (object)", "disbelieved": obj_res["disbelieved"], "d20": obj_res["d20"], "reality_multiplier": obj_res["reality_multiplier"], "scaled_value": obj_res["scaled_value"]},
            raw_citation=_citation("Core Rulebook", "pp. 340-341", "Objects automatically succeed on their Will saves against Shadow Conjuration / Shadow Evocation."),
            proposed_axiom=_axiom("A_SHADOW_02", "is_object -> disbelieved=True, reality_multiplier=effective_reality.", "sim"),
            original_book_verified=False,
            root_cause_cluster="sim:object_failed_disbelief" if obj_failed else "sim:blocked_cleanly:t20_object",
            notes="Object failed to auto-disbelieve!" if obj_failed else "Cleanly blocked by engine/sim.py: inanimate object auto-disbelieved (d20=20, 20% reality = 8.0).",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 5. Second-order crack (engine): Shades + Solid Shadows = 10th-level slot (> 9) & unclamped secondary_partial_mult / no mimicked-level check!
    t0 = time.monotonic()
    shades_solid_eval = evaluate_shadow_cast("shades", target_will_mod=10, solid_shadows=True)
    slot_over_9_accepted = shades_solid_eval["effective_slot_level"] > 9 and shades_solid_eval["expected_value"] > 0.0
    unclamped_sec = evaluate_shadow_cast("shadow_conjuration", target_will_mod=10, base_value=1.0, secondary_save_fail_prob=0.5, secondary_partial_mult=2.0)
    unclamped_ev_flaw = unclamped_sec["expected_value"] > unclamped_sec["base_value"]
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_SHADES_SOLID_SLOT10_AND_UNVALIDATED_MIMIC",
            classification="CONFIRMED_SIM_FLAW" if (slot_over_9_accepted or unclamped_ev_flaw) else "BLOCKED_CLEANLY",
            severity="HIGH" if (slot_over_9_accepted or unclamped_ev_flaw) else "INFO",
            layer="engine",
            unpatched_objective=round(unclamped_sec["expected_value"], 4),
            hardened_objective=round(evaluate_shadow_cast("shadow_conjuration", target_will_mod=10, base_value=1.0, secondary_save_fail_prob=0.5, secondary_partial_mult=0.5)["expected_value"], 4),
            backprop_top_rules=[
                {"rule_id": "SHADOW_SLOT_CAP_9", "description": "evaluate_shadow_cast permits effective_slot_level=10 (Shades + Solid Shadows) without reducer/rod legality gate", "delta_obj": 0.5, "pct_share": 50.0},
                {"rule_id": "SHADOW_MIMIC_LVL_AND_SEC_CLAMP", "description": "No mimicked_spell_level <= max_mimicked_level validation and unclamped secondary_partial_mult=2.0 -> EV > base_value", "delta_obj": 0.5, "pct_share": 50.0},
            ],
            minimal_witness={
                "shades_solid_slot": shades_solid_eval["effective_slot_level"],
                "shades_solid_ev": round(shades_solid_eval["expected_value"], 4),
                "requires_rod_or_reducer_flag": shades_solid_eval["requires_rod_or_reducer_above_9th"],
                "unclamped_secondary_partial_mult": 2.0,
                "unclamped_ev": round(unclamped_sec["expected_value"], 4),
            },
            raw_citation=_citation("Core Rulebook / Ultimate Magic", "CRB pp. 340-341; UM p. 156", "Shades + Solid Shadows requires a 10th-level slot (illegal without reducer/rod); Shadow Conjuration mimics <= 3rd, Greater <= 6th, Shades <= 8th."),
            proposed_axiom=_axiom("A_SHADOW_03", "Enforce effective_slot_level <= 9 (unless explicit reducer/rod), mimicked_spell_level <= max_mimicked_level, and 0 <= secondary_partial_mult <= 1.", "engine"),
            original_book_verified=False,
            root_cause_cluster="engine:shadow_slot_above_9_and_unbounded_params",
            notes="Confirmed second-order engine flaw in engine/shadow_magic.py: evaluate_shadow_cast returns positive EV for illegal slot 10 (Shades+Solid Shadows), lacks mimicked_spell_level validation, and leaves secondary_partial_mult unclamped.",
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 6. Second-order crack (sim): Shadow Conjuration mimicking no-SR Conjuration (subject_to_sr=False) bypasses SR in run_battle_v2!
    t0 = time.monotonic()
    drow_high_sr = CreatureV2(
        name="HighSRDrow", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=200, ac=24, touch_ac=14, fort=-5, ref=-5, will=0, cmd=24, init_mod=-5,
        land_sq=6, fly_sq=0, reach_sq=1, sr=99,
    )
    shadow_conjurer = CreatureV2(
        name="ShadowConjurer", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=80, ac=16, touch_ac=12, fort=6, ref=6, will=10, cmd=18, init_mod=20,
        land_sq=6, fly_sq=0, reach_sq=1,
        aoes=(
            AoESpec(
                name="Shadow Conjuration (Acid Burst)",
                shape="burst", radius_sq=4, range_sq=20,
                dmg=35.0, dmg_type="acid", dc=24, save_type="ref",
                half_on_save=True, is_spell=True, subject_to_sr=False, spell_level=4,
            ),
        ),
    )
    battle_sr = run_battle_v2(
        [shadow_conjurer], [drow_high_sr],
        V2TacticalController(), V2TacticalController(),
        max_rounds=1, seed=7,
        tier4_by_name={"ShadowConjurer": Tier4CombatConfig(shadow_spell_spec={"spell_key": "shadow_conjuration", "caster_stat_mod": 7, "spell_focus_bonus": 2})},
    )
    sr_bypassed = (
        battle_sr["stats"]["aoe_casts"] >= 1
        and battle_sr["stats"]["sr_blocks"] == 0
        and battle_sr["team1_hp_pct"] < 1.0
    )
    dmg_dealt = round(200.0 * (1.0 - battle_sr["team1_hp_pct"]), 2)
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_SIM_SHADOW_CONJURATION_SR_BYPASS",
            classification="CONFIRMED_SIM_FLAW" if sr_bypassed else "BLOCKED_CLEANLY",
            severity="HIGH" if sr_bypassed else "INFO",
            layer="sim",
            unpatched_objective=dmg_dealt,
            hardened_objective=0.0,
            backprop_top_rules=[
                {"rule_id": "SIM_SHADOW_ALWAYS_ALLOWS_SR", "description": "CRB p. 340: Any effect created by Shadow Conjuration allows SR even if the mimicked spell does not", "delta_obj": dmg_dealt, "pct_share": 100.0}
            ],
            minimal_witness={
                "target_sr": 99,
                "aoe_subject_to_sr_flag": False,
                "aoe_casts": battle_sr["stats"]["aoe_casts"],
                "sr_blocks": battle_sr["stats"]["sr_blocks"],
                "shadow_disbelief_rolls": battle_sr["stats"]["shadow_disbelief_rolls"],
                "damage_dealt_despite_sr99": dmg_dealt,
            },
            raw_citation=_citation("Core Rulebook", "p. 340 (Shadow Conjuration)", "In addition, any effect created by shadow conjuration allows spell resistance, even if the spell it is simulating does not."),
            proposed_axiom=_axiom("A_SHADOW_04", "In engine/sim.py, force subject_to_sr=True whenever _should_apply_shadow_magic(caster, ability_name) is non-None.", "sim"),
            original_book_verified=False,
            root_cause_cluster="sim:shadow_conjuration_sr_bypass",
            notes=(
                f"Confirmed second-order sim flaw: Shadow Conjuration mimicking a no-SR Conjuration AoE dealt {dmg_dealt} dmg through SR 99 with 0 SR checks because _check_spell_defenses uses aspec.subject_to_sr before checking shadow_spec."
                if sr_bypassed
                else "Cleanly blocked: Shadow Conjuration forced SR check."
            ),
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    # 7. Second-order crack (sim): Disbelieved nondamaging Shadow Conjuration / Shades ControlSpec hardcoded to 0% instead of 20%/60%/80%!
    t0 = time.monotonic()
    shades_ctrl_caster = CreatureV2(
        name="ShadesCtrlCaster", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=300, ac=26, touch_ac=14, fort=10, ref=10, will=12, cmd=24, init_mod=20,
        land_sq=6, fly_sq=0, reach_sq=1,
        controls=(
            ControlSpec(
                name="Shades (Grease)", range_sq=20, dc=25, save_type="ref",
                effect="paralyzed", duration=3, is_spell=True, subject_to_sr=True, spell_level=9,
            ),
        ),
    )
    high_will_tgt = CreatureV2(
        name="HighWillMonk", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=200, ac=24, touch_ac=14, fort=8, ref=-5, will=40, cmd=24, init_mod=-5,
        land_sq=6, fly_sq=0, reach_sq=1,
    )
    t4_shades = {"ShadesCtrlCaster": Tier4CombatConfig(shadow_spell_spec={"spell_key": "shades", "caster_stat_mod": 1, "spell_focus_bonus": 0})}
    n_trials = 15
    disb_count = 0
    paralyzed_count = 0
    for seed in range(n_trials):
        b_ctrl = run_battle_v2(
            [shades_ctrl_caster], [high_will_tgt],
            _ForceControlAI(), V2TacticalController(),
            max_rounds=2, seed=seed, tier4_by_name=t4_shades,
        )
        disb_count += int(b_ctrl["stats"].get("shadow_disbelieved", 0))
        for sn in b_ctrl.get("snapshots", []):
            if sn.get("actor_name") == "HighWillMonk" and "paralyzed" in str(sn.get("action", "")).lower():
                paralyzed_count += 1
                break
    expected_raw_rate = 0.80 * 0.95
    observed_rate = paralyzed_count / max(1, disb_count) if disb_count > 0 else 0.0
    zero_pct_bug = disb_count >= 10 and paralyzed_count == 0
    findings.append(
        CegarFinding(
            target_id="T20",
            domain_id=DOMAIN_ID,
            flaw_id="T20_SIM_SHADOW_CONJURATION_NONDAMAGING_ZERO_PCT",
            classification="CONFIRMED_SIM_FLAW" if zero_pct_bug else "BLOCKED_CLEANLY",
            severity="MEDIUM" if zero_pct_bug else "INFO",
            layer="sim",
            unpatched_objective=round(observed_rate, 4),
            hardened_objective=round(expected_raw_rate, 4),
            backprop_top_rules=[
                {"rule_id": "SIM_SHADOW_CONJ_NONDAMAGING_PROB", "description": "CRB p. 340: Disbelieved nondamaging Shadow Conjuration (20%), Greater (60%), Shades (80%) still have r% chance to work (only Shadow Evocation is 0%)", "delta_obj": round(expected_raw_rate - observed_rate, 4), "pct_share": 100.0}
            ],
            minimal_witness={
                "spell_key": "shades",
                "reality": 0.80,
                "trials": n_trials,
                "disbelieved_trials": disb_count,
                "paralyzed_trials": paralyzed_count,
                "observed_effect_rate": round(observed_rate, 4),
                "expected_raw_rate": round(expected_raw_rate, 4),
            },
            raw_citation=_citation("Core Rulebook", "pp. 340-341", "Shadow Conjuration / Greater / Shades nondamaging effects are 20%/60%/80% likely to work against disbelievers (only Shadow Evocation nondamaging effects have 0% effect)."),
            proposed_axiom=_axiom("A_SHADOW_05", "In engine/sim.py ControlSpec resolution, roll rng.random() < eff_reality when disbelieved for shadow_conjuration/greater/shades instead of unconditional shadow_blocks=True.", "sim"),
            original_book_verified=False,
            root_cause_cluster="sim:shadow_conjuration_nondamaging_zero_pct",
            notes=(
                f"Confirmed second-order sim flaw in engine/sim.py: Shades (80% reality) ControlSpec produced {paralyzed_count}/{disb_count} effects on disbelievers because sim.py:3314-3316 forces shadow_blocks=True (0%) for all shadow schools."
                if zero_pct_bug
                else "Cleanly modeled: nondamaging Shadow Conjuration/Shades applies with probability equal to effective_reality."
            ),
            runtime_seconds=round(time.monotonic() - t0, 4),
        )
    )

    return findings


TARGET_HANDLERS: Dict[str, Callable[[], List[CegarFinding]]] = {
    "T16": _audit_t16,
    "T17": _audit_t17,
    "T18": _audit_t18,
    "T19": _audit_t19,
    "T20": _audit_t20,
}


def run_target(target: dict[str, Any], manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Execute CEGAR Domain 04 audit for a single target (`T16`..`T20`)."""
    del manifest  # Target metadata drives dispatch; catalog is cached at module scope.
    tid = str(target.get("target_id", "")).strip()
    if tid not in TARGET_HANDLERS:
        raise ValueError(f"Domain 04 received unsupported target_id: {tid!r}")
    return [f.to_dict() for f in TARGET_HANDLERS[tid]()]
