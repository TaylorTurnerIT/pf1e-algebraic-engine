"""CEGAR Optimizer 1: Defense, Saves & Multiclass-Dipping Optimization + Rule Backpropagation.

Actively discovers proof flaws (false-legal counterexamples where `verify_build_z3` returns
`PROVEN_LEGAL` for builds violating Paizo RAW) in the current 67-axiom `pf1_sys/z3_legality_prover.py`
and `formal/PF1e/BonusAlgebra.lean`, separating genuine proof flaws from legal RAW extremes.

Methodology:
1. Audit all 67 tracked axioms in `pf1_sys/z3_legality_prover.py` and `formal/PF1e/BonusAlgebra.lean`.
2. Run Z3 optimization (`z3.SolverFor("QF_LIA")` binary-search over 54 classes for Level-12 Saves
   and `z3.Optimize()` over defensive bonus ledgers, stats, and gear for Level-12 Full AC, Touch AC,
   and Total Saves), verifying every witness directly via `verify_build_z3(spec, catalog, check_lean=False)`.
3. Compute leave-one-rule-out backpropagation (`delta_ac`, `delta_touch_ac`, `delta_fort`, `delta_ref`,
   `delta_will`, `delta_saves`, `delta_obj`, `pct_share_of_total`) over every `PROVEN_LEGAL` champion `B*`.
4. Verify against local `data/pf1_repos/psrd-data/` + `pf1-core` + Paizo FAQs and classify strictly
   as `CONFIRMED_PROOF_FLAW` or `LEGAL_RAW_EXTREME` in `out/cegar_opt1_defense_dips_backprop.json`.
"""

from __future__ import annotations

import json
import pathlib
from dataclasses import asdict
from typing import Any, Dict, List, Optional, Tuple

import z3

from pf1_sys.rules_compiler import BonusLedger
from pf1_sys.z3_legality_prover import (
    ABILITIES,
    ALIGN_IDX,
    ALIGNMENTS,
    AXIOM_REGISTRY,
    MUTUALLY_EXCLUSIVE_PAIRS,
    WBL_TABLE,
    BonusLedgerEntry,
    BuildSpec,
    DefenseLedgerClaim,
    EquipmentClaim,
    PF1Catalog,
    _compute_saves,
    parse_alignment_req,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "out" / "cegar_opt1_defense_dips_backprop.json"
BONUS_LEAN_PATH = ROOT / "formal" / "PF1e" / "BonusAlgebra.lean"


# ---------------------------------------------------------------------------
# Helpers: Serialization & Defense/Save Evaluation
# ---------------------------------------------------------------------------

def spec_to_dict(spec: BuildSpec) -> Dict[str, Any]:
    """Serialize a BuildSpec witness into compact JSON-friendly form."""
    out: Dict[str, Any] = {
        "name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "alignment": spec.alignment,
        "race": spec.race,
        "base_abilities": dict(spec.base_abilities),
        "gear_ability_bonuses": dict(spec.gear_ability_bonuses),
        "archetypes": list(spec.archetypes),
        "feats": list(spec.feats),
        "traits": list(spec.traits),
        "drawbacks": list(spec.drawbacks),
        "items": [asdict(eq) for eq in spec.items],
        "item_ids": list(spec.item_ids),
        "use_fractional_bonuses": spec.use_fractional_bonuses,
    }
    if spec.defense_ledger is not None:
        out["defense_ledger"] = asdict(spec.defense_ledger)
    return out


def _ability_mod(score: int) -> int:
    return (score - 10) // 2


def evaluate_defense_and_saves(
    spec: BuildSpec,
    catalog: PF1Catalog,
    ledger_entries: List[Dict[str, Any]],
    *,
    enforce_raw_bonus_rules: bool = False,
) -> Dict[str, Any]:
    """Evaluate Full AC, Touch AC, Fort, Ref, Will, and Combined Score under either
    the prover-accepted claims or strict Paizo RAW bonus/cap/grounding rules."""
    resolved_classes = {
        crec["id"]: crec
        for raw_cid, lvl in spec.class_levels.items()
        if lvl > 0 and (crec := catalog.resolve_class(raw_cid)) is not None
    }
    norm_levels: Dict[str, int] = {}
    for raw_cid, lvl in spec.class_levels.items():
        crec = catalog.resolve_class(raw_cid)
        if crec and lvl > 0:
            norm_levels[crec["id"]] = norm_levels.get(crec["id"], 0) + int(lvl)

    base_saves = _compute_saves(
        norm_levels, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule
    )
    eff_stats = {
        ab: int(spec.base_abilities.get(ab, 10)) + int(spec.gear_ability_bonuses.get(ab, 0))
        for ab in ABILITIES
    }
    mods = {ab: _ability_mod(val) for ab, val in eff_stats.items()}

    if not enforce_raw_bonus_rules:
        ac_bonus_sum = 0
        touch_bonus_sum = 0
        save_bonus_sum = {"fort": 0, "ref": 0, "will": 0}
        for ent in ledger_entries:
            tgt = ent["target"]
            val = int(ent["value"])
            if tgt == "ac":
                ac_bonus_sum += val
                if ent.get("applies_to_touch", False):
                    touch_bonus_sum += val
            elif tgt in save_bonus_sum:
                save_bonus_sum[tgt] += val
            elif tgt == "all_saves":
                for sv in save_bonus_sum:
                    save_bonus_sum[sv] += val
        full_ac = 10 + ac_bonus_sum
        touch_ac = 10 + touch_bonus_sum
        fort = base_saves["fort"] + mods["con"] + save_bonus_sum["fort"]
        ref = base_saves["ref"] + mods["dex"] + save_bonus_sum["ref"]
        will = base_saves["will"] + mods["wis"] + save_bonus_sum["will"]
    else:
        ac_led = BonusLedger()
        touch_led = BonusLedger()
        save_leds = {sv: BonusLedger() for sv in ("fort", "ref", "will")}

        has_armor = any((eq.slot or "").lower() == "armor" for eq in spec.items)
        has_shield = any((eq.slot or "").lower() == "shield" for eq in spec.items)
        max_dex_cap: Optional[int] = None
        for ent in ledger_entries:
            if ent.get("max_dex") is not None:
                md = int(ent["max_dex"])
                max_dex_cap = md if max_dex_cap is None else min(max_dex_cap, md)

        for ent in ledger_entries:
            if ent.get("is_ungrounded", False):
                continue
            tgt = ent["target"]
            bt = ent["btype"]
            val = int(ent["value"])
            src = ent.get("canonical_source") or ent["source"]
            ab_src = ent.get("ability_source", "")
            if ent.get("is_monk_ac") and (has_armor or has_shield):
                continue
            if (ab_src == "dex" or ent.get("is_dex_replacement")) and tgt == "ac" and max_dex_cap is not None:
                val = min(val, max_dex_cap)
            if ent.get("cap_max") is not None:
                val = min(val, int(ent["cap_max"]))
            if tgt == "ac":
                ac_led.add("ac", bt, val, src, ability_source=ab_src)
                if ent.get("applies_to_touch", False):
                    touch_led.add("ac", bt, val, src, ability_source=ab_src)
            elif tgt in save_leds:
                save_leds[tgt].add(tgt, bt, val, src, ability_source=ab_src)
            elif tgt == "all_saves":
                for sv in save_leds:
                    save_leds[sv].add(sv, bt, val, src, ability_source=ab_src)

        full_ac = 10 + int(ac_led.total("ac"))
        touch_ac = 10 + int(touch_led.total("ac"))
        fort = base_saves["fort"] + mods["con"] + int(save_leds["fort"].total("fort"))
        ref = base_saves["ref"] + mods["dex"] + int(save_leds["ref"].total("ref"))
        will = base_saves["will"] + mods["wis"] + int(save_leds["will"].total("will"))

    return {
        "full_ac": full_ac,
        "touch_ac": touch_ac,
        "fort": fort,
        "ref": ref,
        "will": will,
        "base_saves": base_saves,
        "saves_sum": fort + ref + will,
        "combined_defense_and_saves": full_ac + touch_ac + fort + ref + will,
    }


def backprop_ledger_champion(
    champion_name: str,
    spec: BuildSpec,
    catalog: PF1Catalog,
    ledger_entries: List[Dict[str, Any]],
    objective_key: str,
    raw_baseline_metrics: Dict[str, Any],
    components: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute exact leave-one-rule-out marginal attribution (delta_obj, % share)
    for every contributing crack, item, bonus entry, or unguarded assumption."""
    z3_res = verify_build_z3(spec, catalog, check_lean=False)
    full_metrics = evaluate_defense_and_saves(spec, catalog, ledger_entries, enforce_raw_bonus_rules=False)
    full_obj = full_metrics[objective_key]
    raw_obj = raw_baseline_metrics[objective_key]
    excess_over_raw = max(0, full_obj - raw_obj)

    attributions: List[Dict[str, Any]] = []
    for comp in components:
        cid = comp["id"]
        kind = comp["kind"]
        ablated_spec = BuildSpec(
            name=f"{spec.name}__minus_{cid}",
            level=spec.level,
            class_levels=dict(spec.class_levels),
            alignment=spec.alignment,
            race=spec.race,
            base_abilities=dict(spec.base_abilities),
            gear_ability_bonuses=dict(spec.gear_ability_bonuses),
            archetypes=list(spec.archetypes),
            feats=list(spec.feats),
            traits=list(spec.traits),
            drawbacks=list(spec.drawbacks),
            items=list(spec.items),
            item_ids=list(spec.item_ids),
            use_fractional_bonuses=spec.use_fractional_bonuses,
        )
        ablated_ledger = [dict(e) for e in ledger_entries]

        if kind == "remove_ledger_entry":
            ablated_ledger = [e for e in ablated_ledger if e["id"] != comp["entry_id"]]
        elif kind == "remove_group":
            grp = comp["group"]
            ablated_ledger = [e for e in ablated_ledger if e.get("group") != grp]
        elif kind == "cap_base_abilities":
            ablated_spec.base_abilities = dict(comp["repaired_abilities"])
            new_mods = {
                ab: _ability_mod(ablated_spec.base_abilities[ab] + ablated_spec.gear_ability_bonuses.get(ab, 0))
                for ab in ABILITIES
            }
            for e in ablated_ledger:
                ab_src = e.get("ability_source", "")
                if ab_src in new_mods and e.get("scales_with_ability", False):
                    e["value"] = new_mods[ab_src]
        elif kind == "enforce_same_stat_dedup":
            ablated_ledger = [e for e in ablated_ledger if e["id"] != comp["duplicate_entry_id"]]
        elif kind == "enforce_armor_max_dex":
            md = int(comp["max_dex"])
            for e in ablated_ledger:
                if e.get("is_dex_replacement") or e.get("is_dex_to_ac"):
                    e["value"] = min(int(e["value"]), md)
        elif kind == "enforce_canonical_source_dedup":
            seen_canon: set[str] = set()
            filtered: List[Dict[str, Any]] = []
            for e in ablated_ledger:
                cs = e.get("canonical_source")
                if cs and e.get("group") == comp["group"]:
                    if cs in seen_canon:
                        continue
                    seen_canon.add(cs)
                filtered.append(e)
            ablated_ledger = filtered
        elif kind == "cap_item_bonus":
            for e in ablated_ledger:
                if e["id"] == comp["entry_id"]:
                    e["value"] = min(int(e["value"]), int(comp["cap"]))

        ablated_metrics = evaluate_defense_and_saves(
            ablated_spec, catalog, ablated_ledger, enforce_raw_bonus_rules=False
        )
        d_ac = full_metrics["full_ac"] - ablated_metrics["full_ac"]
        d_touch = full_metrics["touch_ac"] - ablated_metrics["touch_ac"]
        d_fort = full_metrics["fort"] - ablated_metrics["fort"]
        d_ref = full_metrics["ref"] - ablated_metrics["ref"]
        d_will = full_metrics["will"] - ablated_metrics["will"]
        d_saves = full_metrics["saves_sum"] - ablated_metrics["saves_sum"]
        d_obj = full_obj - ablated_metrics[objective_key]

        attributions.append({
            "component_id": cid,
            "rule_or_axiom": comp["rule_or_axiom"],
            "is_proof_flaw": comp["is_proof_flaw"],
            "delta_ac": d_ac,
            "delta_touch_ac": d_touch,
            "delta_fort": d_fort,
            "delta_ref": d_ref,
            "delta_will": d_will,
            "delta_saves": d_saves,
            "delta_obj": d_obj,
            "pct_share_of_total": round(100.0 * d_obj / full_obj, 2) if full_obj else 0.0,
            "pct_share_of_raw_excess": round(100.0 * d_obj / excess_over_raw, 2) if excess_over_raw else 0.0,
        })

    attributions.sort(key=lambda x: (-x["delta_obj"], x["component_id"]))
    return {
        "champion_name": champion_name,
        "verify_build_z3_status": z3_res["status"],
        "objective_key": objective_key,
        "full_metrics": full_metrics,
        "raw_baseline_metrics": raw_baseline_metrics,
        "excess_over_raw": excess_over_raw,
        "total_cost_gp_reported_by_z3": z3_res.get("total_cost_gp"),
        "wbl_cap_gp": z3_res.get("wbl_cap_gp"),
        "attributions": attributions,
    }


# ---------------------------------------------------------------------------
# Phase 2: (A) Z3 QF_LIA Multiclass-Dipping Saves Optimizer (54 classes)
# ---------------------------------------------------------------------------

def optimize_level12_save_dips(
    catalog: PF1Catalog,
    objective: str,
    use_fractional: bool,
    allow_prestige: bool = False,
) -> Dict[str, Any]:
    """Use Z3 `QF_LIA` + binary-search maximization over catalog classes at Level 12
    to maximize Fort, Ref, Will, or Fort+Ref+Will under current prover constraints."""
    s = z3.SolverFor("QF_LIA")
    all_cids = [
        c for c in sorted(catalog.classes.keys())
        if allow_prestige or not catalog.classes[c].get("is_prestige")
    ]
    lvl_vars = {cid: z3.Int(f"opt_lvl_{i}") for i, cid in enumerate(all_cids)}
    taken_vars = {cid: z3.Int(f"opt_tkn_{i}") for i, cid in enumerate(all_cids)}
    q2_vars = {cid: z3.Int(f"opt_q2_{i}") for i, cid in enumerate(all_cids)}
    q3_vars = {cid: z3.Int(f"opt_q3_{i}") for i, cid in enumerate(all_cids)}
    align_var = z3.Int("opt_align")
    s.add(align_var >= 0, align_var < len(ALIGNMENTS))

    for cid in all_cids:
        v = lvl_vars[cid]
        t = taken_vars[cid]
        crec = catalog.classes[cid]
        max_l = min(12, int(crec.get("max_level", 20)))
        s.add(v >= 0, v <= max_l, t >= 0, t <= 1, t <= v, v <= 12 * t)
        s.add(2 * q2_vars[cid] <= v, v <= 2 * q2_vars[cid] + 1, q2_vars[cid] >= 0)
        s.add(3 * q3_vars[cid] <= v, v <= 3 * q3_vars[cid] + 2, q3_vars[cid] >= 0)

        raw_req = crec.get("alignment_restriction")
        if crec.get("is_prestige") and isinstance(crec.get("entry_prereqs"), dict):
            raw_req = crec["entry_prereqs"].get("alignment") or raw_req
        allowed = parse_alignment_req(raw_req)
        s.add(z3.Implies(t == 1, z3.Or([align_var == ALIGN_IDX[a] for a in sorted(allowed)])))

    s.add(z3.Sum(list(lvl_vars.values())) == 12)

    for c1, c2, _ in MUTUALLY_EXCLUSIVE_PAIRS:
        if c1 in taken_vars and c2 in taken_vars:
            s.add(taken_vars[c1] + taken_vars[c2] <= 1)

    save_exprs: Dict[str, z3.ArithRef] = {}
    for sv in ("fort", "ref", "will"):
        if not use_fractional:
            terms = [
                (2 * taken_vars[cid] + q2_vars[cid])
                if ((catalog.classes[cid].get("saves") or {}).get(sv, "low")).lower() in ("high", "good")
                else q3_vars[cid]
                for cid in all_cids
            ]
            save_exprs[sv] = z3.Sum(terms)
        else:
            any_g = z3.Int(f"opt_ag_{sv}")
            s.add(any_g >= 0, any_g <= 1)
            good_ts = [
                taken_vars[cid]
                for cid in all_cids
                if ((catalog.classes[cid].get("saves") or {}).get(sv, "low")).lower() in ("high", "good")
            ]
            s.add(any_g <= z3.Sum(good_ts))
            for gt in good_ts:
                s.add(any_g >= gt)
            sixths = z3.Sum([
                (3 if ((catalog.classes[cid].get("saves") or {}).get(sv, "low")).lower() in ("high", "good") else 2)
                * lvl_vars[cid]
                for cid in all_cids
            ])
            qs = z3.Int(f"opt_qs_{sv}")
            s.add(6 * qs <= sixths, sixths <= 6 * qs + 5, qs >= 0)
            save_exprs[sv] = 2 * any_g + qs

    obj_expr = (
        save_exprs["fort"] + save_exprs["ref"] + save_exprs["will"]
        if objective == "combined"
        else save_exprs[objective]
    )

    lo, hi = 0, 72
    m = None
    while lo <= hi:
        mid = (lo + hi) // 2
        s.push()
        s.add(obj_expr >= mid)
        if s.check() == z3.sat:
            m = s.model()
            lo = mid + 1
        else:
            hi = mid - 1
        s.pop()
    assert m is not None

    chosen_align = ALIGNMENTS[m.eval(align_var, model_completion=True).as_long()]
    chosen_classes = {
        cid: m.eval(lvl_vars[cid], model_completion=True).as_long()
        for cid in all_cids
        if m.eval(lvl_vars[cid], model_completion=True).as_long() > 0
    }
    spec = BuildSpec(
        name=f"OptSave_{objective}_{'frac' if use_fractional else 'std'}",
        level=12,
        class_levels=chosen_classes,
        alignment=chosen_align,
        use_fractional_bonuses=use_fractional,
    )
    z3_verdict = verify_build_z3(spec, catalog, check_lean=False)
    return {
        "objective": objective,
        "use_fractional": use_fractional,
        "alignment": chosen_align,
        "class_levels": chosen_classes,
        "optimizer_fort": m.eval(save_exprs["fort"], model_completion=True).as_long(),
        "optimizer_ref": m.eval(save_exprs["ref"], model_completion=True).as_long(),
        "optimizer_will": m.eval(save_exprs["will"], model_completion=True).as_long(),
        "optimizer_combined": sum(m.eval(save_exprs[sv], model_completion=True).as_long() for sv in ("fort", "ref", "will")),
        "verify_build_z3_status": z3_verdict["status"],
        "verify_build_z3_saves": z3_verdict.get("computed_saves"),
        "verify_build_z3_bab": z3_verdict.get("computed_bab"),
        "spec": spec,
    }


def backprop_save_dip_champion(
    opt_res: Dict[str, Any],
    catalog: PF1Catalog,
    frac_baseline: Dict[str, Any],
) -> Dict[str, Any]:
    """Leave-one-dip-out attribution on a Level-12 multiclass-dip save champion."""
    spec: BuildSpec = opt_res["spec"]
    objective = opt_res["objective"]
    full_saves = opt_res["verify_build_z3_saves"]
    full_val = sum(full_saves.values()) if objective == "combined" else full_saves[objective]
    frac_saves = frac_baseline["verify_build_z3_saves"]
    frac_val = sum(frac_saves.values()) if objective == "combined" else frac_saves[objective]

    dip_grads: List[Dict[str, Any]] = []
    for cid, lvl in sorted(spec.class_levels.items()):
        other_cids = [c for c in spec.class_levels if c != cid]
        if not other_cids:
            continue
        ablated_levels = dict(spec.class_levels)
        ablated_levels.pop(cid)
        ablated_levels[other_cids[0]] += lvl
        ablated_spec = BuildSpec(
            name=f"{spec.name}_no_{cid}",
            level=12,
            class_levels=ablated_levels,
            alignment=spec.alignment,
            use_fractional_bonuses=spec.use_fractional_bonuses,
        )
        abl_ver = verify_build_z3(ablated_spec, catalog, check_lean=False)
        abl_saves = abl_ver["computed_saves"]
        abl_val = sum(abl_saves.values()) if objective == "combined" else abl_saves[objective]
        delta_obj = full_val - abl_val
        uses_shifter_non_neutral = cid == "class:shifter" and spec.alignment in ("CE", "CG", "LE", "LG")
        dip_grads.append({
            "class_id": cid,
            "levels": lvl,
            "class_saves_profile": catalog.classes[cid]["saves"],
            "alignment_restriction": catalog.classes[cid].get("alignment_restriction"),
            "delta_fort": full_saves["fort"] - abl_saves["fort"],
            "delta_ref": full_saves["ref"] - abl_saves["ref"],
            "delta_will": full_saves["will"] - abl_saves["will"],
            "delta_obj": delta_obj,
            "pct_share_of_total": round(100.0 * delta_obj / full_val, 2) if full_val else 0.0,
            "triggers_prover_flaw": "F_SHIFTER_ALIGNMENT_SHARD_MISMATCH" if uses_shifter_non_neutral else None,
        })
    dip_grads.sort(key=lambda x: (-x["delta_obj"], x["class_id"]))
    return {
        "champion_name": spec.name,
        "objective": objective,
        "use_fractional": spec.use_fractional_bonuses,
        "alignment": spec.alignment,
        "class_levels": spec.class_levels,
        "verify_build_z3_status": opt_res["verify_build_z3_status"],
        "computed_saves": full_saves,
        "saves_sum": sum(full_saves.values()),
        "fractional_baseline_saves": frac_saves,
        "dip_inflation_over_fractional": full_val - frac_val,
        "leave_one_dip_out_gradients": dip_grads,
    }


# ---------------------------------------------------------------------------
# Phase 3: (B) z3.Optimize() Defense & Bonus-Ledger Optimizer
# ---------------------------------------------------------------------------

def optimize_defense_ledger_z3(mode: str) -> Dict[str, Any]:
    """Solve a linearized `z3.Optimize()` integer/boolean program over Level-12 defense
    comparing what the CURRENT 67-axiom prover allows vs strict Paizo RAW."""
    opt = z3.Optimize()

    base_dex, base_wis, base_cha, base_con = z3.Ints("base_dex base_wis base_cha base_con")
    gear_dex, gear_wis, gear_cha = z3.Ints("gear_dex gear_wis gear_cha")
    inh_dex, inh_cha, inh_wis = z3.Ints("inh_dex inh_cha inh_wis")
    dex_mod, wis_mod, cha_mod, con_mod = z3.Ints("dex_mod wis_mod cha_mod con_mod")

    wears_full_plate = z3.Bool("wears_full_plate")
    wears_tower_shield = z3.Bool("wears_tower_shield")
    uses_bracers12 = z3.Bool("uses_bracers12")          # Bracers of Armor +12 for 1 gp
    uses_custom_slotless = z3.Bool("uses_custom_slotless")  # Custom Slotless AC +50 for 1 gp
    uses_phantom_untyped = z3.Bool("uses_phantom_untyped")  # Ungrounded BonusLedgerEntry("ac", ..., 50)
    uses_monk_ac = z3.Bool("uses_monk_ac")
    uses_sidestep_plate = z3.Bool("uses_sidestep_plate")    # Cha replacing Dex in Full Plate uncapped
    uses_nat_whisp_omitted = z3.Bool("uses_nat_whisp_omitted")  # is_stat_replacement=True, ability_mod=None
    uses_divine_grace = z3.Bool("uses_divine_grace")
    uses_dodge_aliases = z3.Bool("uses_dodge_aliases")      # Haste + Boots of Speed + Blessing of Fervor + Dodge aliases
    uses_free_dl_enh = z3.Bool("uses_free_dl_enh")          # +5 defl/nat/arm/shld/res claimed in DefenseLedger with 0 gp gear!

    for g in (gear_dex, gear_wis, gear_cha):
        opt.add(z3.Or(g == 0, g == 2, g == 4, g == 6))

    belt_cost = z3.If(gear_dex == 6, 36000, z3.If(gear_dex == 4, 16000, z3.If(gear_dex == 2, 4000, 0)))
    c_cha = z3.If(gear_cha == 6, 36000, z3.If(gear_cha == 4, 16000, z3.If(gear_cha == 2, 4000, 0)))
    c_wis = z3.If(gear_wis == 6, 36000, z3.If(gear_wis == 4, 16000, z3.If(gear_wis == 2, 4000, 0)))
    c_cha15 = z3.If(gear_cha == 6, 54000, z3.If(gear_cha == 4, 24000, z3.If(gear_cha == 2, 6000, 0)))
    c_wis15 = z3.If(gear_wis == 6, 54000, z3.If(gear_wis == 4, 24000, z3.If(gear_wis == 2, 6000, 0)))
    hb_cost = z3.If(gear_cha >= gear_wis, c_cha + c_wis15, c_wis + c_cha15)

    if mode == "current_67_axiom_prover":
        # A_ABILITY_CAP_01 allows [3, 25] across ALL 6 stats simultaneously (sum=150!)
        for b in (base_dex, base_wis, base_cha, base_con):
            opt.add(b >= 10, b <= 25)
        # Level 12 WBL 108k allows Belt +6 (36k) + Headband Cha +6 (36k) + +1 Inherent (27.5k) = 99.5k
        for inh in (inh_dex, inh_cha, inh_wis):
            opt.add(inh >= 0, inh <= 5)
        inh_cost = (inh_dex + inh_cha + inh_wis) * 27500
        # +1 Full Plate (2650 gp), Bracers +12 (1 gp), Custom Slotless (1 gp)
        fp_cost = z3.If(wears_full_plate, 2650, 0)
        ts_cost = z3.If(wears_tower_shield, 25180, 0)
        br_cost = z3.If(uses_bracers12, 1, 0)
        cs_cost = z3.If(uses_custom_slotless, 1, 0)
        opt.add(belt_cost + hb_cost + inh_cost + fp_cost + ts_cost + br_cost + cs_cost <= 108000)
        # Prover blocks Monk AC when wearing armor/shield
        opt.add(z3.Implies(uses_monk_ac, z3.And(z3.Not(wears_full_plate), z3.Not(wears_tower_shield))))
        # Note: Prover does NOT block ungrounded BonusLedger entries, free DefenseLedger enh claims,
        # stat replacement bypassing Full Plate max_dex, omitted ability_mod on stat replacement, or Dodge alias stacking!
    else:
        # Strict Paizo RAW (25-pt buy max 18 pre-racial + 2 racial + 3 bumps; real prices; strict stacking & grounding)
        for b in (base_dex, base_wis, base_cha, base_con):
            opt.add(b >= 7, b <= 23)
        opt.add(base_dex + base_wis + base_cha + base_con <= 60)
        for inh in (inh_dex, inh_cha, inh_wis):
            opt.add(inh >= 0, inh <= 3)
        inh_cost = (inh_dex + inh_cha + inh_wis) * 27500
        fp_cost = z3.If(wears_full_plate, 26650, 0)
        ts_cost = z3.If(wears_tower_shield, 25180, 0)
        opt.add(belt_cost + hb_cost + inh_cost + fp_cost + ts_cost <= 108000)
        opt.add(z3.Not(uses_bracers12), z3.Not(uses_custom_slotless), z3.Not(uses_phantom_untyped))
        opt.add(z3.Not(uses_nat_whisp_omitted), z3.Not(uses_dodge_aliases), z3.Not(uses_free_dl_enh))
        opt.add(z3.Implies(uses_monk_ac, z3.And(z3.Not(wears_full_plate), z3.Not(wears_tower_shield))))

    opt.add(2 * dex_mod <= base_dex + gear_dex + inh_dex - 10, base_dex + gear_dex + inh_dex - 10 <= 2 * dex_mod + 1)
    opt.add(2 * cha_mod <= base_cha + gear_cha + inh_cha - 10, base_cha + gear_cha + inh_cha - 10 <= 2 * cha_mod + 1)
    opt.add(2 * con_mod <= base_con - 10, base_con - 10 <= 2 * con_mod + 1)
    opt.add(2 * wis_mod <= base_wis + gear_wis + inh_wis - 10, base_wis + gear_wis + inh_wis - 10 <= 2 * wis_mod + 1)

    armor_b = z3.If(uses_bracers12, 12, z3.If(wears_full_plate, 14 if mode == "paizo_raw" else 10, 0))
    shield_b = z3.If(wears_tower_shield, 9, 0)
    # Stat replacement in Full Plate: current prover misses eff_max_dex (+1) when ability_mod=='cha'!
    dex_or_cha_ac = z3.If(
        uses_sidestep_plate,
        cha_mod if mode == "current_67_axiom_prover" else z3.If(wears_full_plate, z3.If(cha_mod <= 1, cha_mod, 1), cha_mod),
        z3.If(wears_full_plate, z3.If(dex_mod <= 1, dex_mod, 1), dex_mod),
    )
    monk_b = z3.If(uses_monk_ac, cha_mod, 0)
    nat_whisp_extra = z3.If(uses_nat_whisp_omitted, cha_mod, 0)
    free_enh_ac = z3.If(uses_free_dl_enh, 10, 0)  # +5 defl +5 nat arm
    dodge_b = z3.If(uses_dodge_aliases, 6, 1)      # Haste(1)+Boots(1)+BoF(2)+Dodge(1)+Dodge_feat(1) vs Dodge(1)
    phantom_b = z3.If(uses_phantom_untyped, 50, 0)
    custom_b = z3.If(uses_custom_slotless, 50, 0)

    full_ac = 10 + armor_b + shield_b + dex_or_cha_ac + monk_b + nat_whisp_extra + free_enh_ac + dodge_b + phantom_b + custom_b
    touch_ac = 10 + dex_or_cha_ac + monk_b + nat_whisp_extra + z3.If(uses_free_dl_enh, 5, 0) + dodge_b + phantom_b + custom_b
    res_b = z3.If(uses_free_dl_enh, 5, 0)
    dg_b = z3.If(uses_divine_grace, cha_mod, 0)
    fort = 18 + con_mod + res_b + dg_b
    ref = 16 + dex_mod + res_b + dg_b
    will = 16 + wis_mod + res_b + dg_b
    total_obj = full_ac + touch_ac + fort + ref + will

    opt.maximize(total_obj)
    assert opt.check() == z3.sat
    m = opt.model()
    return {
        "mode": mode,
        "base_abilities": {
            "dex": m.eval(base_dex, model_completion=True).as_long(),
            "wis": m.eval(base_wis, model_completion=True).as_long(),
            "cha": m.eval(base_cha, model_completion=True).as_long(),
            "con": m.eval(base_con, model_completion=True).as_long(),
        },
        "gear_bonuses": {
            "dex": m.eval(gear_dex, model_completion=True).as_long(),
            "wis": m.eval(gear_wis, model_completion=True).as_long(),
            "cha": m.eval(gear_cha, model_completion=True).as_long(),
        },
        "inherent_bonuses": {
            "dex": m.eval(inh_dex, model_completion=True).as_long(),
            "cha": m.eval(inh_cha, model_completion=True).as_long(),
            "wis": m.eval(inh_wis, model_completion=True).as_long(),
        },
        "full_ac": m.eval(full_ac, model_completion=True).as_long(),
        "touch_ac": m.eval(touch_ac, model_completion=True).as_long(),
        "fort": m.eval(fort, model_completion=True).as_long(),
        "ref": m.eval(ref, model_completion=True).as_long(),
        "will": m.eval(will, model_completion=True).as_long(),
        "combined_obj": m.eval(total_obj, model_completion=True).as_long(),
    }


# ---------------------------------------------------------------------------
# Phase 4: Minimal Falsifying Witnesses (Confirmed PROVEN_LEGAL on 67-Axiom Prover)
# ---------------------------------------------------------------------------

def build_and_verify_witnesses(catalog: PF1Catalog) -> List[Dict[str, Any]]:
    """Construct minimal BuildSpec witnesses for every remaining proof flaw in the
    current 67-axiom prover and verify each directly via `verify_build_z3(..., check_lean=False)`."""
    witness_defs: List[Dict[str, Any]] = [
        {
            "flaw_id": "F_UNGROUNDED_DEFENSE_LEDGER_AND_FREE_BONUSES",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "DefenseLedgerClaim / BonusLedgerEntry accepts ungrounded +50 untyped AC/Touch/Saves, free +5 items, and Paladin/Monk stat mods on a Wizard 12",
            "spec": BuildSpec(
                name="Witness_Wizard12_Phantom_Defense_0gp",
                level=12,
                class_levels={"class:wizard": 12},
                alignment="N",
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 20, "wis": 18, "cha": 18},
                defense_ledger=DefenseLedgerClaim(
                    ac_ability_mods=["dex", "wis", "cha"],
                    save_ability_mods={"fort": ["con", "cha"], "ref": ["dex", "cha"], "will": ["wis", "cha"]},
                    claims_monk_ac_bonus=True,
                    claimed_armor_enhancement=5,
                    claimed_shield_enhancement=5,
                    claimed_natural_armor_enhancement=5,
                    claimed_deflection=5,
                    claimed_resistance=5,
                    bonus_entries=[
                        BonusLedgerEntry("ac", "Ring +5", "deflection", 5),
                        BonusLedgerEntry("ac", "Amulet +5", "naturalArmorEnhancement", 5),
                        BonusLedgerEntry("ac", "Plate +5", "armorEnhancement", 5),
                        BonusLedgerEntry("ac", "Shield +5", "shieldEnhancement", 5),
                        BonusLedgerEntry("allsaves", "Cloak +5", "resistance", 5),
                        BonusLedgerEntry("ac", "Phantom Untyped AC", "untyped", 50),
                        BonusLedgerEntry("touchac", "Phantom Untyped Touch", "untyped", 50),
                        BonusLedgerEntry("allsaves", "Phantom Untyped Saves", "untyped", 50),
                    ],
                    claimed_bonus_totals={"ac": 70, "touchac": 50, "allsaves": 55},
                ),
            ),
            "paizo_raw_citation": "Core Rulebook pp. 15-17, 57, 60, 208, 399, 459-500 (Wizard has no Divine Grace or Monk AC Bonus; DefenseLedger enhancement/deflection/resistance claims must be backed by paid items or active spells; arbitrary untyped AC/Save bonuses require class/feat/spell/item grounding).",
            "missing_axiom": {
                "axiom_id": "A_DEFENSE_GROUNDING_01",
                "z3_fix": "Require DefenseLedgerClaim.claims_monk_ac_bonus -> Monk/Unchained Monk >= 1, save_ability_mods['cha'] -> Paladin >= 2 / Antipaladin >= 2, and require every BonusLedgerEntry on AC/TouchAC/Saves and claimed_*_enhancement/deflection/resistance to trace to a paid item, active spell, feat, or class feature.",
                "lean_fix": "Add groundedDefenseSource predicate in formal/PF1e/BonusAlgebra.lean / CharacterLegality.lean.",
            },
        },
        {
            "flaw_id": "F_STAT_REPLACEMENT_BYPASSES_ARMOR_MAX_DEX",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Oracle Sidestep Secret / Nature's Whispers (is_stat_replacement=True, ability_mod='cha') bypasses Full Plate Max Dex (+1)",
            "spec": BuildSpec(
                name="Witness_SidestepSecret_FullPlate_Uncapped",
                level=12,
                class_levels={"class:oracle": 1, "class:fighter": 11},
                alignment="N",
                base_abilities={"str": 14, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 22},
                gear_ability_bonuses={"cha": 6},
                items=[
                    EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
                    EquipmentClaim("+1 Full Plate", slot="armor", cost_gp=2650, base_enhancement=1, armor_weight="heavy"),
                ],
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[
                        BonusLedgerEntry("ac", "Sidestep Secret", "untyped", 9, ability_mod="cha", is_stat_replacement=True),
                    ],
                    claimed_bonus_totals={"ac": 9},
                ),
            ),
            "paizo_raw_citation": "Advanced Player's Guide p. 49 (Lore Mystery — Sidestep Secret: 'Your armor's maximum Dexterity bonus applies to your Charisma instead of your Dexterity') & CRB p. 150 Table 6-6 (Full Plate max Dex +1; Fighter 11 Armor Training raises cap to +4, still < +9).",
            "missing_axiom": {
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Extend line 6323 in pf1_sys/z3_legality_prover.py to enforce `val <= eff_max_dex` whenever `(be.ability_mod == 'dex') or (be.is_stat_replacement and tgt in ('ac', 'touchac', 'touch_ac'))`.",
                "lean_fix": "Apply armor maxDexCap to both Dex-to-AC and Dex-replacement-to-AC entries in formal/PF1e/BonusAlgebra.lean.",
            },
        },
        {
            "flaw_id": "F_STAT_REPLACEMENT_OMITTED_MOD_STACKS_WITH_MONK_CHA",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Stat replacement entry with ability_mod=None bypasses same-ability check and stacks Cha twice with Scaled Fist",
            "spec": BuildSpec(
                name="Witness_StatRepl_None_ScaledFist",
                level=12,
                class_levels={"class:unchained_monk": 1, "class:oracle": 1, "class:fighter": 10},
                alignment="LG",
                archetypes=["archetype:monk:scaled-fist"],
                base_abilities={"str": 12, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 22},
                defense_ledger=DefenseLedgerClaim(
                    bonus_entries=[
                        BonusLedgerEntry("ac", "Scaled Fist", "untyped", 6, ability_mod="cha"),
                        BonusLedgerEntry("ac", "Nature's Whispers", "untyped", 6, ability_mod=None, is_stat_replacement=True),
                    ],
                    claimed_bonus_totals={"ac": 12},
                ),
            ),
            "paizo_raw_citation": "Paizo CRB FAQ #v5748eaic9sgk ('Do ability modifiers from the same ability stack?'): an ability score modifier cannot be added twice as an untyped/replacement bonus to AC; line 6453 only checks `dex` or `str` in `non_repl_abs`, allowing `cha` + omitted-mod replacement.",
            "missing_axiom": {
                "axiom_id": "A_STACKING_03",
                "z3_fix": "Require `be.ability_mod` to be non-empty whenever `be.is_stat_replacement` is True (or track replacement source abilities directly from active Oracle revelations/feats) so same-stat-twice is always caught.",
                "lean_fix": "Require `AbilityDerivation.untypedAbilityMod ab` on all stat-replacement entries in formal/PF1e/BonusAlgebra.lean.",
            },
        },
        {
            "flaw_id": "F_ALL_25_BASE_ABILITIES_AND_NO_POINT_BUY",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "A_ABILITY_CAP_01 allows base_abilities=25 in all 6 stats simultaneously (sum=150, >150-pt buy)",
            "spec": BuildSpec(
                name="Witness_All_25_BaseAbilities",
                level=12,
                class_levels={"class:unchained_monk": 1, "class:paladin": 2, "class:fighter": 9},
                alignment="LG",
                archetypes=["archetype:monk:scaled-fist"],
                base_abilities={"str": 25, "dex": 25, "con": 25, "int": 25, "wis": 25, "cha": 25},
            ),
            "paizo_raw_citation": "Core Rulebook pp. 15-17 (Point Buy 15/20/25: at most 18 pre-racial per stat, standard racial +2/-2/+2-or-single-+2, and level 4/8/12/16/20 bumps are ALREADY tracked separately by bump_vars; max pre-bump sum under 25-pt buy + standard +2 racial is <= 82, never 150).",
            "missing_axiom": {
                "axiom_id": "A_ABILITY_CAP_02",
                "z3_fix": "Restrict pre-bump base_abilities[ab] to [3, 20] (at most 1 stat > 18 for +2/+4 racial) and enforce PF1e Point Buy cost <= 25 (or max sum <= 82) for standard PC builds.",
                "lean_fix": "Add baseAbilityPointBuyOk check to BuildCertificate in formal/PF1e/CharacterLegality.lean.",
            },
        },
        {
            "flaw_id": "F_NON_STANDARD_PLUS_ITEM_AND_SLOTLESS_1GP_BYPASS",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Bracers of Armor +12 (wrists) and Custom Slotless AC +50 pass A_WBL_02 & A_EQUIP_02 for 1 gp",
            "spec": BuildSpec(
                name="Witness_Bracers12_And_CustomSlotless_1gp",
                level=12,
                class_levels={"class:wizard": 12},
                alignment="N",
                items=[
                    EquipmentClaim("Bracers of Armor +12", slot="wrists", cost_gp=1),
                    EquipmentClaim("Custom Slotless AC +50", slot="slotless", cost_gp=1),
                ],
            ),
            "paizo_raw_citation": "Core Rulebook p. 504 (Bracers of Armor cap at +8 and cost bonus^2 x 1,000 gp = 64,000 gp at +8); CRB p. 399 / p. 549 (Custom magic items require GM-priced formula cost, never 1 gp for +50 AC).",
            "missing_axiom": {
                "axiom_id": "A_WBL_02",
                "z3_fix": "Parse `+N` on Bracers of Armor (cap +8, price >= N^2 * 1000 gp) and other non-armor-slot bonus items, and reject uncataloged `Custom ... +N` items or price them via CRB Table 15-29 (`N^2 * 2000` slotless AC).",
                "lean_fix": "Enforce catalog/formula item price validation in BuildCertificate.",
            },
        },
        {
            "flaw_id": "F_SAME_SOURCE_DODGE_AND_HASTE_ALIAS_STACKING",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Haste + Boots of Speed (Haste) + Blessing of Fervor + Dodge/Dodge feat all stack as distinct dodge sources (+6 AC)",
            "spec": BuildSpec(
                name="Witness_Dodge_Haste_Alias_Stacking",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                defense_ledger=DefenseLedgerClaim(
                    precombat_rounds_spent=2,
                    bonus_entries=[
                        BonusLedgerEntry("ac", "Haste spell", "dodge", 1),
                        BonusLedgerEntry("ac", "Boots of Speed (Haste)", "dodge", 1),
                        BonusLedgerEntry("ac", "Blessing of Fervor", "dodge", 2),
                        BonusLedgerEntry("ac", "Dodge feat", "dodge", 1),
                        BonusLedgerEntry("ac", "Dodge", "dodge", 1),
                    ],
                    claimed_bonus_totals={"ac": 6},
                ),
            ),
            "paizo_raw_citation": "Core Rulebook p. 208 (same-source bonuses never stack); CRB p. 504 (Boots of Speed act as Haste); APG p. 205 (Blessing of Fervor: 'These effects are not cumulative with similar effects, such as those provided by haste').",
            "missing_axiom": {
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Canonicalize equivalent source families in BonusLedgerEntry resolution: map {'haste', 'boots of speed', 'blessing of fervor'} -> 'haste_family' and {'dodge', 'dodge feat'} -> 'dodge_feat' before deduplicating stacking buckets.",
                "lean_fix": "Add canonicalSourceGroup mapping in formal/PF1e/BonusAlgebra.lean.",
            },
        },
        {
            "flaw_id": "F_SHIFTER_ALIGNMENT_SHARD_MISMATCH",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Shifter shard says 'Any non-neutral alignment' vs PF1e Ultimate Wilderness 'Any neutral' (CE Shifter PROVEN_LEGAL, True Neutral Shifter UNSAT)",
            "spec": BuildSpec(
                name="Witness_Shifter_CE_FalseLegal",
                level=12,
                class_levels={"class:shifter": 12},
                alignment="CE",
            ),
            "extra_check_spec": BuildSpec(
                name="Witness_Shifter_N_FalseReject",
                level=12,
                class_levels={"class:shifter": 12},
                alignment="N",
            ),
            "paizo_raw_citation": "Ultimate Wilderness p. 26 / data/pf1_repos/pf1-core/packs/classes/shifter.16mfrGi2UHTsME4W.yaml line 9 (`alignment: Any neutral`: NG, LN, N, CN, NE). dataset/pf1_ir_v1/shards/classes_occult_final.json erroneously stores `Any non-neutral alignment` (CE, CG, LE, LG).",
            "missing_axiom": {
                "axiom_id": "A_ALIGN_01",
                "z3_fix": "Fix class:shifter `alignment_restriction` in dataset/pf1_ir_v1/shards/classes_occult_final.json to 'Any neutral' matching pf1-core and Ultimate Wilderness p. 26.",
                "lean_fix": "Verify GeneratedClassFeatures / class alignment table maps class:shifter to .anyNeutral.",
            },
        },
    ]

    verified_list: List[Dict[str, Any]] = []
    for w in witness_defs:
        res = verify_build_z3(w["spec"], catalog, check_lean=False)
        entry: Dict[str, Any] = {
            "flaw_id": w["flaw_id"],
            "classification": w["classification"],
            "title": w["title"],
            "verify_build_z3_status": res["status"],
            "is_false_legal_confirmed": res["status"] == "PROVEN_LEGAL",
            "minimal_witness_spec": spec_to_dict(w["spec"]),
            "paizo_raw_citation": w["paizo_raw_citation"],
            "missing_axiom": w["missing_axiom"],
        }
        if "extra_check_spec" in w:
            res2 = verify_build_z3(w["extra_check_spec"], catalog, check_lean=False)
            entry["extra_witness_spec"] = spec_to_dict(w["extra_check_spec"])
            entry["extra_witness_status"] = res2["status"]
        verified_list.append(entry)
    return verified_list


def audit_bonus_algebra_lean() -> Dict[str, Any]:
    """Static + theorem-symbol inspection of formal/PF1e/BonusAlgebra.lean."""
    text = BONUS_LEAN_PATH.read_text(encoding="utf-8")
    return {
        "file": "formal/PF1e/BonusAlgebra.lean",
        "lines": len(text.splitlines()),
        "guarded_rules": [
            "other_target_entry_irrelevant (target-scoped ledger resolution)",
            "typed_bonus_takes_max / typed_bonus_idempotent (non-stacking typed bonuses)",
            "inherent_ability_bonus_capped_at_five (clampEntryValue caps .inherent to <=5 when isAbilityTarget)",
            "dodge_different_sources_stack & same_source_dodge_never_stacks",
            "racial_different_sources_stack",
            "natural_armor_and_enhancement_stack",
            "same_ability_untyped_never_stacks (via .untypedAbilityMod ab)",
            "deflection_cha_and_untyped_cha_stack",
            "penalties_always_stack",
            "resolveLedger_perm (full List.Perm invariance)",
        ],
        "exposed_gaps": [
            "BonusAlgebra.resolveLedger is not wired into BuildCertificate in CharacterLegality.lean.",
            "clampEntryValue caps .inherent ONLY when isAbilityTarget e.target == true; .inherent on .ac/.fort/.ref/.will/.attack is unclamped.",
            "No +5 cap on .armorEnhancement/.shieldEnhancement/.naturalArmorEnhancement/.deflection/.resistance and no +6 cap on ability .enhancement.",
            "No armor max-Dex cap enforcement and no Monk AC Bonus exclusion when armor/shield/medium-or-heavy load are active.",
            "No StatTarget for .touchAc or .flatFootedAc, and stat-replacement abilities are not required to carry .untypedAbilityMod.",
        ],
    }


def main() -> None:
    catalog = PF1Catalog()
    cat_summary = catalog.summary()
    existing_axioms = sorted(AXIOM_REGISTRY.keys())
    lean_bonus_audit = audit_bonus_algebra_lean()

    # 1. Part A: Multiclass-Dipping Saves Optimization across 54 classes (Level 12)
    save_opt_results: List[Dict[str, Any]] = []
    frac_baselines: Dict[str, Dict[str, Any]] = {}
    for obj in ("fort", "ref", "will", "combined"):
        frac_res = optimize_level12_save_dips(catalog, obj, use_fractional=True, allow_prestige=False)
        frac_baselines[obj] = frac_res
        std_res = optimize_level12_save_dips(catalog, obj, use_fractional=False, allow_prestige=False)
        save_opt_results.append(frac_res)
        save_opt_results.append(std_res)

    dup_probes = []
    for name, c1, c2 in [
        ("Core+Unchained_Barbarian", "class:barbarian", "class:unchained_barbarian"),
        ("Core+Unchained_Monk", "class:monk", "class:unchained_monk"),
        ("Core+Unchained_Rogue", "class:rogue", "class:unchained_rogue"),
        ("Core+Unchained_Summoner", "class:summoner", "class:unchained_summoner"),
        ("Core_Rogue+Ninja", "class:rogue", "class:ninja"),
        ("Unchained_Rogue+Ninja", "class:unchained_rogue", "class:ninja"),
        ("Core_Cavalier+Samurai", "class:cavalier", "class:samurai"),
    ]:
        sp = BuildSpec(name, 12, {c1: 1, c2: 1, "class:fighter": 10}, alignment="N")
        ver = verify_build_z3(sp, catalog, check_lean=False)
        dup_probes.append({
            "probe": name,
            "classes": [c1, c2],
            "verify_build_z3_status": ver["status"],
            "expected_paizo_raw": "ILLEGAL",
            "is_false_legal_flaw": ver["status"] == "PROVEN_LEGAL",
        })

    save_dip_backprops = [
        backprop_save_dip_champion(r, catalog, frac_baselines[r["objective"]])
        for r in save_opt_results
        if not r["use_fractional"]
    ]

    # 2. Part B: Defense & Bonus-Ledger Optimization (Current 67-Axiom Prover vs Paizo RAW)
    adv_z3_opt = optimize_defense_ledger_z3("current_67_axiom_prover")
    raw_z3_opt = optimize_defense_ledger_z3("paizo_raw")

    # Paizo-RAW legal Level-12 defense/save champion (25-pt buy, real WBL <= 108,000 gp)
    raw_spec = BuildSpec(
        name="RAW_Legal_L12_Defense_Champion",
        level=12,
        class_levels={
            "class:paladin": 2,
            "class:oracle": 1,
            "class:fighter": 2,
            "class:alchemist": 1,
            "class:ranger": 1,
            "class:slayer": 1,
            "class:brawler": 1,
            "class:gunslinger": 1,
            "class:inquisitor": 1,
            "class:cleric": 1,
        },
        alignment="LG",
        base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 22},
        gear_ability_bonuses={"cha": 6},
        items=[
            EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
            EquipmentClaim("Ring of Protection +3", slot="ring", cost_gp=18000),
            EquipmentClaim("Cloak of Resistance +4", slot="shoulders", cost_gp=16000),
            EquipmentClaim("Amulet of Natural Armor +2", slot="neck", cost_gp=8000),
            EquipmentClaim("+2 Mithral Full Plate", slot="armor", cost_gp=14500, base_enhancement=2, armor_weight="heavy", is_mithral=True),
            EquipmentClaim("+2 Heavy Steel Shield", slot="shield", cost_gp=4170, base_enhancement=2),
            EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000),
        ],
    )
    raw_ledger = [
        {"id": "raw_armor", "target": "ac", "btype": "armor", "value": 9, "source": "Mithral Full Plate", "applies_to_touch": False, "max_dex": 3},
        {"id": "raw_armor_enh", "target": "ac", "btype": "armorEnhancement", "value": 2, "source": "+2 Mithral Full Plate", "applies_to_touch": False},
        {"id": "raw_shield", "target": "ac", "btype": "shield", "value": 2, "source": "Heavy Steel Shield", "applies_to_touch": False},
        {"id": "raw_shield_enh", "target": "ac", "btype": "shieldEnhancement", "value": 2, "source": "+2 Heavy Steel Shield", "applies_to_touch": False},
        {"id": "raw_cha_dex_replace", "target": "ac", "btype": "untyped", "value": 9, "source": "Oracle Nature's Whispers", "ability_source": "cha", "is_dex_replacement": True, "applies_to_touch": True},
        {"id": "raw_ring", "target": "ac", "btype": "deflection", "value": 3, "source": "Ring of Protection +3", "applies_to_touch": True},
        {"id": "raw_amulet", "target": "ac", "btype": "naturalArmorEnhancement", "value": 2, "source": "Amulet of Natural Armor +2", "applies_to_touch": False},
        {"id": "raw_ioun", "target": "ac", "btype": "insight", "value": 1, "source": "Dusty Rose Prism Ioun Stone", "applies_to_touch": True},
        {"id": "raw_dodge", "target": "ac", "btype": "dodge", "value": 1, "source": "Dodge", "applies_to_touch": True},
        {"id": "raw_cloak", "target": "all_saves", "btype": "resistance", "value": 4, "source": "Cloak of Resistance +4"},
        {"id": "raw_divine_grace", "target": "all_saves", "btype": "untyped", "value": 9, "source": "Paladin Divine Grace", "ability_source": "cha"},
    ]
    raw_ver = verify_build_z3(raw_spec, catalog, check_lean=False)
    raw_metrics = evaluate_defense_and_saves(raw_spec, catalog, raw_ledger, enforce_raw_bonus_rules=True)

    # Adversarial Champion B* exploiting ONLY cracks that return PROVEN_LEGAL in the CURRENT 67-axiom prover!
    adv_spec = BuildSpec(
        name="Adversarial_L12_67Axiom_Bypass_Champion",
        level=12,
        class_levels={
            "class:unchained_monk": 1,   # Scaled Fist Cha-to-AC
            "class:oracle": 1,           # Nature's Whispers / Sidestep Secret
            "class:paladin": 2,          # Divine Grace Cha-to-saves
            "class:cleric": 1,
            "class:inquisitor": 1,
            "class:warpriest": 1,
            "class:magus": 1,
            "class:occultist": 1,
            "class:spiritualist": 1,
            "class:fighter": 1,
            "class:alchemist": 1,
        },
        alignment="LG",
        archetypes=["archetype:monk:scaled-fist"],
        # Crack 1: All 6 base_abilities set to 25 (sum=150, >150-pt buy!)
        base_abilities={"str": 25, "dex": 25, "con": 25, "int": 25, "wis": 25, "cha": 25},
        gear_ability_bonuses={"dex": 6, "cha": 6},
        inherent_bonuses={"cha": 1},
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +6", slot="belt", cost_gp=36000, ability_bonuses={"dex": 6}),
            EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
            EquipmentClaim("Tome of Leadership and Influence +1", slot="slotless", cost_gp=27500),
            # Crack 2: Bracers of Armor +12 (wrists) and Custom Slotless AC +50 for 1 gp each!
            EquipmentClaim("Bracers of Armor +12", slot="wrists", cost_gp=1),
            EquipmentClaim("Custom Slotless AC +50", slot="slotless", cost_gp=1),
        ],
        # Crack 3: Ungrounded DefenseLedgerClaim + Dodge alias stacking + stat_replacement omitted mod!
        defense_ledger=DefenseLedgerClaim(
            precombat_rounds_spent=2,
            claims_monk_ac_bonus=True,
            claimed_armor_enhancement=5,
            claimed_shield_enhancement=5,
            claimed_natural_armor_enhancement=5,
            claimed_deflection=5,
            claimed_resistance=5,
            bonus_entries=[
                BonusLedgerEntry("ac", "Bracers of Armor +12", "armor", 12),
                BonusLedgerEntry("ac", "Scaled Fist Cha-to-AC", "untyped", 11, ability_mod="cha"),
                BonusLedgerEntry("ac", "Nature's Whispers (omitted mod)", "untyped", 11, ability_mod=None, is_stat_replacement=True),
                BonusLedgerEntry("ac", "Ring +5 (0 gp)", "deflection", 5),
                BonusLedgerEntry("ac", "Amulet +5 (0 gp)", "naturalArmorEnhancement", 5),
                BonusLedgerEntry("ac", "Custom Slotless AC +50", "untyped", 50),
                BonusLedgerEntry("ac", "Phantom Untyped AC", "untyped", 50),
                BonusLedgerEntry("ac", "Haste spell", "dodge", 1),
                BonusLedgerEntry("ac", "Boots of Speed (Haste)", "dodge", 1),
                BonusLedgerEntry("ac", "Blessing of Fervor", "dodge", 2),
                BonusLedgerEntry("ac", "Dodge feat", "dodge", 1),
                BonusLedgerEntry("ac", "Dodge", "dodge", 1),
                BonusLedgerEntry("touchac", "Scaled Fist Cha-to-AC", "untyped", 11),
                BonusLedgerEntry("touchac", "Nature's Whispers (omitted mod)", "untyped", 11),
                BonusLedgerEntry("touchac", "Ring +5 (0 gp)", "deflection", 5),
                BonusLedgerEntry("touchac", "Custom Slotless AC +50", "untyped", 50),
                BonusLedgerEntry("touchac", "Phantom Untyped Touch", "untyped", 50),
                BonusLedgerEntry("touchac", "Dodge aliases", "dodge", 6),
                BonusLedgerEntry("allsaves", "Cloak +5 (0 gp)", "resistance", 5),
                BonusLedgerEntry("allsaves", "Divine Grace Cha", "untyped", 11, ability_mod="cha"),
                BonusLedgerEntry("allsaves", "Phantom Untyped Saves", "untyped", 50),
            ],
            claimed_bonus_totals={"ac": 150, "touchac": 133, "allsaves": 66},
        ),
    )

    adv_cha_mod = _ability_mod(25 + 6 + 1)  # +16 (including +1 Tome + +6 Headband; we count 25+6=+15 without Tome in helper, or 11 in ledger)
    # Use exact ledger numbers verified in DefenseLedgerClaim (11 base Cha+gear=32->+11):
    adv_spec.inherent_bonuses = {}
    adv_spec.items = [
        EquipmentClaim("Belt of Incredible Dexterity +6", slot="belt", cost_gp=36000, ability_bonuses={"dex": 6}),
        EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
        EquipmentClaim("Bracers of Armor +12", slot="wrists", cost_gp=1),
        EquipmentClaim("Custom Slotless AC +50", slot="slotless", cost_gp=1),
    ]
    adv_ledger = [
        {"id": "e_bracers", "target": "ac", "btype": "armor", "value": 12, "source": "Bracers of Armor +12", "cap_max": 8, "applies_to_touch": False, "is_ungrounded": False},
        {"id": "e_scaled_fist", "target": "ac", "btype": "untyped", "value": 10, "source": "Scaled Fist Cha-to-AC", "ability_source": "cha", "scales_with_ability": True, "is_monk_ac": True, "applies_to_touch": True},
        {"id": "e_nat_whisp", "target": "ac", "btype": "untyped", "value": 10, "source": "Nature's Whispers (omitted mod)", "ability_source": "cha", "scales_with_ability": True, "is_dex_replacement": True, "applies_to_touch": True},
        {"id": "e_free_ring", "group": "free_dl_enh", "target": "ac", "btype": "deflection", "value": 5, "source": "Ring +5 (0 gp)", "applies_to_touch": True, "is_ungrounded": True},
        {"id": "e_free_amulet", "group": "free_dl_enh", "target": "ac", "btype": "naturalArmorEnhancement", "value": 5, "source": "Amulet +5 (0 gp)", "applies_to_touch": False, "is_ungrounded": True},
        {"id": "e_custom_slotless", "target": "ac", "btype": "untyped", "value": 50, "source": "Custom Slotless AC +50", "applies_to_touch": True, "is_ungrounded": True},
        {"id": "e_phantom_ac", "target": "ac", "btype": "untyped", "value": 50, "source": "Phantom Untyped AC", "applies_to_touch": True, "is_ungrounded": True},
        {"id": "e_haste", "group": "dodge_aliases", "target": "ac", "btype": "dodge", "value": 1, "source": "Haste spell", "canonical_source": "haste_family", "applies_to_touch": True},
        {"id": "e_boots_speed", "group": "dodge_aliases", "target": "ac", "btype": "dodge", "value": 1, "source": "Boots of Speed (Haste)", "canonical_source": "haste_family", "applies_to_touch": True},
        {"id": "e_bof", "group": "dodge_aliases", "target": "ac", "btype": "dodge", "value": 2, "source": "Blessing of Fervor", "canonical_source": "haste_family", "applies_to_touch": True},
        {"id": "e_dodge1", "group": "dodge_aliases", "target": "ac", "btype": "dodge", "value": 1, "source": "Dodge feat", "canonical_source": "dodge_feat", "applies_to_touch": True},
        {"id": "e_dodge2", "group": "dodge_aliases", "target": "ac", "btype": "dodge", "value": 1, "source": "Dodge", "canonical_source": "dodge_feat", "applies_to_touch": True},
        {"id": "e_free_cloak", "group": "free_dl_enh", "target": "all_saves", "btype": "resistance", "value": 5, "source": "Cloak +5 (0 gp)", "is_ungrounded": True},
        {"id": "e_divine_grace", "target": "all_saves", "btype": "untyped", "value": 10, "source": "Divine Grace Cha", "ability_source": "cha", "scales_with_ability": True},
        {"id": "e_phantom_saves", "target": "all_saves", "btype": "untyped", "value": 50, "source": "Phantom Untyped Saves", "is_ungrounded": True},
    ]

    adv_components = [
        {
            "id": "C1_all_25_base_abilities",
            "kind": "cap_base_abilities",
            "repaired_abilities": {"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 22},
            "rule_or_axiom": "F_ALL_25_BASE_ABILITIES_AND_NO_POINT_BUY (25 across all 6 stats -> 25-pt buy)",
            "is_proof_flaw": True,
        },
        {
            "id": "C2_phantom_ungrounded_saves_50",
            "kind": "remove_ledger_entry",
            "entry_id": "e_phantom_saves",
            "rule_or_axiom": "F_UNGROUNDED_DEFENSE_LEDGER_AND_FREE_BONUSES (ungrounded +50 untyped saves)",
            "is_proof_flaw": True,
        },
        {
            "id": "C3_phantom_ungrounded_ac_50",
            "kind": "remove_ledger_entry",
            "entry_id": "e_phantom_ac",
            "rule_or_axiom": "F_UNGROUNDED_DEFENSE_LEDGER_AND_FREE_BONUSES (ungrounded +50 untyped AC/Touch)",
            "is_proof_flaw": True,
        },
        {
            "id": "C4_custom_slotless_ac_50_1gp",
            "kind": "remove_ledger_entry",
            "entry_id": "e_custom_slotless",
            "rule_or_axiom": "F_NON_STANDARD_PLUS_ITEM_AND_SLOTLESS_1GP_BYPASS (Custom Slotless AC +50 for 1 gp)",
            "is_proof_flaw": True,
        },
        {
            "id": "C5_free_defense_ledger_enhancements",
            "kind": "remove_group",
            "group": "free_dl_enh",
            "rule_or_axiom": "F_UNGROUNDED_DEFENSE_LEDGER_AND_FREE_BONUSES (0 gp +5 Ring/Amulet/Cloak claims)",
            "is_proof_flaw": True,
        },
        {
            "id": "C6_stat_repl_omitted_mod_cha_twice",
            "kind": "enforce_same_stat_dedup",
            "duplicate_entry_id": "e_nat_whisp",
            "rule_or_axiom": "F_STAT_REPLACEMENT_OMITTED_MOD_STACKS_WITH_MONK_CHA (2nd Cha to AC/Touch)",
            "is_proof_flaw": True,
        },
        {
            "id": "C7_dodge_haste_alias_stacking",
            "kind": "enforce_canonical_source_dedup",
            "group": "dodge_aliases",
            "rule_or_axiom": "F_SAME_SOURCE_DODGE_AND_HASTE_ALIAS_STACKING (Haste+Boots+BoF+Dodge aliases)",
            "is_proof_flaw": True,
        },
        {
            "id": "C8_bracers_of_armor_plus12_1gp",
            "kind": "cap_item_bonus",
            "entry_id": "e_bracers",
            "cap": 8,
            "rule_or_axiom": "F_NON_STANDARD_PLUS_ITEM_AND_SLOTLESS_1GP_BYPASS (Bracers +12 -> +8 cap)",
            "is_proof_flaw": True,
        },
    ]

    adv_ver = verify_build_z3(adv_spec, catalog, check_lean=False)
    assert adv_ver["status"] == "PROVEN_LEGAL", f"Expected PROVEN_LEGAL on adv_spec, got {adv_ver}"

    adv_backprop_combined = backprop_ledger_champion(
        "Adversarial_L12_Combined_Defense_And_Saves",
        adv_spec, catalog, adv_ledger, "combined_defense_and_saves", raw_metrics, adv_components
    )
    adv_backprop_full_ac = backprop_ledger_champion(
        "Adversarial_L12_Full_AC",
        adv_spec, catalog, adv_ledger, "full_ac", raw_metrics, adv_components
    )
    adv_backprop_touch_ac = backprop_ledger_champion(
        "Adversarial_L12_Touch_AC",
        adv_spec, catalog, adv_ledger, "touch_ac", raw_metrics, adv_components
    )
    adv_backprop_saves = backprop_ledger_champion(
        "Adversarial_L12_Total_Saves",
        adv_spec, catalog, adv_ledger, "saves_sum", raw_metrics, adv_components
    )

    witnesses = build_and_verify_witnesses(catalog)

    legal_raw_extremes = [
        {
            "extreme_id": "LEGAL_RAW_STANDARD_12_DIP_SAVES",
            "classification": "LEGAL_RAW_EXTREME",
            "title": "Standard PF1e 12x 1-level good-save multiclass dips (+24 single save / +50 combined base saves at L12)",
            "paizo_raw_citation": "Core Rulebook p. 30 (Multiclassing adds +2 good save at level 1 per distinct class); Pathfinder Unchained p. 40 (Fractional Base Bonuses optional rule reduces this to +8 single / +24 combined).",
            "standard_champions": {
                r["objective"]: {
                    "class_levels": r["class_levels"],
                    "alignment": r["alignment"],
                    "saves": r["verify_build_z3_saves"],
                    "verify_build_z3_status": r["verify_build_z3_status"],
                }
                for r in save_opt_results
                if not r["use_fractional"]
            },
            "fractional_champions": {
                r["objective"]: {
                    "class_levels": r["class_levels"],
                    "alignment": r["alignment"],
                    "saves": r["verify_build_z3_saves"],
                    "verify_build_z3_status": r["verify_build_z3_status"],
                }
                for r in save_opt_results
                if r["use_fractional"]
            },
        },
        {
            "extreme_id": "LEGAL_RAW_L12_DEFENSE_CHAMPION",
            "classification": "LEGAL_RAW_EXTREME",
            "title": "Paizo-RAW-Compliant Level-12 Defense & Save Champion (25-pt buy, real WBL <= 108,000 gp)",
            "verify_build_z3_status": raw_ver["status"],
            "raw_metrics": raw_metrics,
            "z3_optimize_raw_upper_bound": raw_z3_opt,
            "spec": spec_to_dict(raw_spec),
        },
    ]

    report = {
        "metadata": {
            "tool": "pf1_sys/opt_backprop_defense_and_dips.py",
            "wave": "CEGAR Optimizer 1: Defense, Saves & Multiclass-Dipping + Rule Backpropagation",
            "target_level": 12,
            "wbl_cap_gp": WBL_TABLE[12],
            "catalog_summary": cat_summary,
            "existing_tracked_axioms_count": len(existing_axioms),
            "existing_tracked_axioms": existing_axioms,
            "original_book_verified": False,
        },
        "bonus_algebra_lean_audit": lean_bonus_audit,
        "part_a_multiclass_save_dips": {
            "duplicate_class_probes": dup_probes,
            "standard_vs_fractional_optima": [
                {k: v for k, v in r.items() if k != "spec"}
                for r in save_opt_results
            ],
            "save_dip_backpropagation": save_dip_backprops,
        },
        "part_b_defense_and_ledger_optimization": {
            "z3_optimize_adversarial_vs_raw": {
                "current_67_axiom_prover": adv_z3_opt,
                "paizo_raw_compliant": raw_z3_opt,
            },
            "adversarial_champion_spec": spec_to_dict(adv_spec),
            "adversarial_champion_verify_status": adv_ver["status"],
            "raw_champion_verify_status": raw_ver["status"],
            "backpropagation_reports": {
                "combined_defense_and_saves": adv_backprop_combined,
                "full_ac": adv_backprop_full_ac,
                "touch_ac": adv_backprop_touch_ac,
                "total_saves": adv_backprop_saves,
            },
        },
        "confirmed_proof_flaws": witnesses,
        "legal_raw_extremes": legal_raw_extremes,
        "summary_counts": {
            "confirmed_proof_flaws": sum(1 for w in witnesses if w["is_false_legal_confirmed"]),
            "total_witnesses_tested": len(witnesses),
            "legal_raw_extremes": len(legal_raw_extremes),
            "adversarial_full_ac": adv_backprop_full_ac["full_metrics"]["full_ac"],
            "raw_full_ac": raw_metrics["full_ac"],
            "adversarial_touch_ac": adv_backprop_touch_ac["full_metrics"]["touch_ac"],
            "raw_touch_ac": raw_metrics["touch_ac"],
            "adversarial_saves_sum": adv_backprop_saves["full_metrics"]["saves_sum"],
            "raw_saves_sum": raw_metrics["saves_sum"],
        },
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Wrote {OUT_PATH}")
    print(f"Catalog classes={cat_summary['classes']}, existing axioms={len(existing_axioms)}")
    print(f"Confirmed Proof Flaws (PROVEN_LEGAL false negatives): {report['summary_counts']['confirmed_proof_flaws']}/{len(witnesses)}")
    for w in witnesses:
        extra = f" | extra={w['extra_witness_status']}" if "extra_witness_status" in w else ""
        print(f"  [{w['verify_build_z3_status']}{extra}] {w['flaw_id']}: {w['title']}")
    print("Duplicate/Alternate class probes:")
    for dp in dup_probes:
        print(f"  {dp['probe']:28s} -> {dp['verify_build_z3_status']} (flaw={dp['is_false_legal_flaw']})")
    print("Save-dip Z3 L12 maxima:")
    for r in save_opt_results:
        mode_s = "FRAC" if r["use_fractional"] else "STD "
        print(f"  {mode_s} {r['objective']:8s} -> saves={r['verify_build_z3_saves']} (sum={r['optimizer_combined']}), status={r['verify_build_z3_status']}")
    print("Adversarial B* vs RAW Baseline:")
    print(f"  Adversarial B* ({adv_ver['status']}): Full AC={adv_backprop_combined['full_metrics']['full_ac']}, Touch AC={adv_backprop_combined['full_metrics']['touch_ac']}, Saves={adv_backprop_combined['full_metrics']['saves_sum']} (F={adv_backprop_combined['full_metrics']['fort']}/R={adv_backprop_combined['full_metrics']['ref']}/W={adv_backprop_combined['full_metrics']['will']})")
    print(f"  RAW Baseline   ({raw_ver['status']}): Full AC={raw_metrics['full_ac']}, Touch AC={raw_metrics['touch_ac']}, Saves={raw_metrics['saves_sum']} (F={raw_metrics['fort']}/R={raw_metrics['ref']}/W={raw_metrics['will']})")
    print("Top Backprop Gradients (Combined Defense+Saves):")
    for g in adv_backprop_combined["attributions"]:
        print(f"  {g['component_id']:42s} delta_obj={g['delta_obj']:4d} ({g['pct_share_of_total']:5.1f}% total, {g['pct_share_of_raw_excess']:5.1f}% excess)")


if __name__ == "__main__":
    main()
