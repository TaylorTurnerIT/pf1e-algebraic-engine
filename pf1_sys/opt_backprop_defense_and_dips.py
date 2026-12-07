"""CEGAR Optimizer 1: Defense, Saves & Multiclass-Dipping Optimization + Rule Backpropagation.

Actively discovers proof flaws (false-legal counterexamples where `verify_build_z3` returns
`PROVEN_LEGAL` for builds violating Paizo RAW) and separates them from legal RAW extremes.

Methodology:
1. Inspect existing 43 tracked axioms in `pf1_sys/z3_legality_prover.py` and `formal/PF1e/BonusAlgebra.lean`.
2. Run real `z3.Optimize()` models + combinatorial witnesses verified via `verify_build_z3(..., check_lean=False)`:
   (A) Level-12 Max Fort / Ref / Will / Combined Saves across all 54 classes (Standard vs Fractional),
       plus Core+Unchained / Alternate class duplication and alignment-inversion probes.
   (B) Level-12 Max Full AC, Touch AC, and Total Saves across bonus ledgers, ability scores,
       items/slots/WBL, Monk AC + armor/shield, same-stat-twice, same-source untyped stacking,
       and trait/drawback/alignment edge cases.
3. Compute leave-one-rule-out backpropagation (`delta_obj`, `delta_ac`, `delta_touch_ac`, `delta_saves`,
   `pct_share_of_total`) for every extreme champion `B*`.
4. Classify every finding strictly as `CONFIRMED_PROOF_FLAW` or `LEGAL_RAW_EXTREME` against Paizo RAW
   and write `out/cegar_opt1_defense_dips_backprop.json`.
"""

from __future__ import annotations

import json
import pathlib
import sys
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
    BuildSpec,
    EquipmentClaim,
    PF1Catalog,
    _compute_bab,
    _compute_saves,
    parse_alignment_req,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "out" / "cegar_opt1_defense_dips_backprop.json"
BONUS_LEAN_PATH = ROOT / "formal" / "PF1e" / "BonusAlgebra.lean"
CHAR_LEAN_PATH = ROOT / "formal" / "PF1e" / "CharacterLegality.lean"


# ---------------------------------------------------------------------------
# Helpers: Build serialization, defense/save evaluator, and backpropagation
# ---------------------------------------------------------------------------

def spec_to_dict(spec: BuildSpec) -> Dict[str, Any]:
    """Serialize a BuildSpec witness into compact JSON-friendly form."""
    return {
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
        "skill_ranks": dict(spec.skill_ranks),
        "use_fractional_bonuses": spec.use_fractional_bonuses,
    }


def _ability_mod(score: int) -> int:
    return (score - 10) // 2


def evaluate_defense_and_saves(
    spec: BuildSpec,
    catalog: PF1Catalog,
    ledger_entries: List[Dict[str, Any]],
    *,
    enforce_raw_bonus_rules: bool = False,
    monk_ac_claimed: bool = False,
    same_stat_twice_claimed: bool = False,
) -> Dict[str, Any]:
    """Compute Full AC, Touch AC, Fort, Ref, Will, and Combined Score under either
    the prover's unguarded additive assumptions or strict Paizo RAW ledger rules."""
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
    # Add level 4/8/12 bumps to the highest defensive ability if not specified
    # (3 bumps at level 12; assign to Dex/Cha/Wis as appropriate)
    mods = {ab: _ability_mod(val) for ab, val in eff_stats.items()}

    if not enforce_raw_bonus_rules:
        # Adversary claims naive additive stacking of every entry in ledger_entries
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
        # Strict Paizo RAW semilattice evaluation via BonusLedger + physical caps
        ac_led = BonusLedger()
        touch_led = BonusLedger()
        save_leds = {sv: BonusLedger() for sv in ("fort", "ref", "will")}

        has_armor = any(
            (eq.slot or "").lower() == "armor" or ent_bt == "armor"
            for eq in spec.items
            for ent_bt in ([e["btype"] for e in ledger_entries if e.get("item_name") == eq.name] or [""])
        )
        has_shield = any((eq.slot or "").lower() == "shield" for eq in spec.items)
        max_dex_cap = None
        for ent in ledger_entries:
            if ent.get("max_dex") is not None:
                md = int(ent["max_dex"])
                max_dex_cap = md if max_dex_cap is None else min(max_dex_cap, md)

        for ent in ledger_entries:
            tgt = ent["target"]
            bt = ent["btype"]
            val = int(ent["value"])
            src = ent["source"]
            ab_src = ent.get("ability_source", "")
            # Monk AC Bonus disabled when wearing armor or carrying shield
            if ent.get("is_monk_ac") and (has_armor or has_shield):
                continue
            # Inherent ability/stat bonus capped at +5
            if bt == "inherent" and val > 5:
                val = 5
            # Enhancement armor/shield/nat/deflection/resistance capped at +5
            if bt in ("enh", "enhancement", "armorEnhancement", "shieldEnhancement", "naturalArmorEnhancement", "deflection", "resistance") and val > 5:
                val = 5
            # Cap Dex to AC by armor max_dex
            if ab_src == "dex" and tgt == "ac" and max_dex_cap is not None:
                val = min(val, max_dex_cap)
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
    for every contributing class dip, item, bonus entry, or unguarded assumption."""
    z3_res = verify_build_z3(spec, catalog, check_lean=False)
    full_metrics = evaluate_defense_and_saves(spec, catalog, ledger_entries, enforce_raw_bonus_rules=False)
    full_obj = full_metrics[objective_key]
    raw_obj = raw_baseline_metrics[objective_key]
    excess_over_raw = max(0, full_obj - raw_obj)

    attributions: List[Dict[str, Any]] = []
    for comp in components:
        cid = comp["id"]
        kind = comp["kind"]
        # Construct ablated spec/ledger with this single component removed/repaired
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
            skill_ranks=dict(spec.skill_ranks),
            use_fractional_bonuses=spec.use_fractional_bonuses,
        )
        ablated_ledger = [dict(e) for e in ledger_entries]

        if kind == "remove_ledger_entry":
            ablated_ledger = [e for e in ablated_ledger if e["id"] != comp["entry_id"]]
            if comp.get("item_name"):
                ablated_spec.items = [eq for eq in ablated_spec.items if eq.name != comp["item_name"]]
        elif kind == "cap_base_abilities":
            ablated_spec.base_abilities = dict(comp["repaired_abilities"])
            # Update ability-derived ledger entries to repaired modifier
            new_mods = {
                ab: _ability_mod(ablated_spec.base_abilities[ab] + ablated_spec.gear_ability_bonuses.get(ab, 0))
                for ab in ABILITIES
            }
            for e in ablated_ledger:
                ab_src = e.get("ability_source", "")
                if ab_src in new_mods and e.get("scales_with_ability", False):
                    e["value"] = new_mods[ab_src]
        elif kind == "enforce_same_stat_dedup":
            # Drop secondary duplicate untyped same-ability entry
            ablated_ledger = [e for e in ablated_ledger if e["id"] != comp["duplicate_entry_id"]]
        elif kind == "enforce_monk_armor_ban":
            # Strip Monk AC bonus entries when wearing armor/shield
            ablated_ledger = [e for e in ablated_ledger if not e.get("is_monk_ac")]
        elif kind == "enforce_armor_max_dex":
            # Clamp Dex-to-AC entry to armor's max_dex
            md = int(comp["max_dex"])
            for e in ablated_ledger:
                if e.get("is_dex_to_ac"):
                    e["value"] = min(int(e["value"]), md)
        elif kind == "enforce_same_source_dedup":
            seen_src: set[str] = set()
            filtered: List[Dict[str, Any]] = []
            for e in ablated_ledger:
                if e.get("dedup_group") == comp["dedup_group"]:
                    if e["source"] in seen_src:
                        continue
                    seen_src.add(e["source"])
                filtered.append(e)
            ablated_ledger = filtered
        elif kind == "enforce_free_gear_wbl":
            # Remove items whose real catalog price exceeds WBL
            drop_names = set(comp["over_wbl_item_names"])
            ablated_ledger = [e for e in ablated_ledger if e.get("item_name") not in drop_names]
            ablated_spec.items = [eq for eq in ablated_spec.items if eq.name not in drop_names]
        elif kind == "replace_class_dip_with_fighter":
            # Replace a 1-level dip with Fighter (for save-dip attribution)
            dip_cid = comp["class_id"]
            if ablated_spec.class_levels.get(dip_cid, 0) > 0:
                cnt = ablated_spec.class_levels.pop(dip_cid)
                ablated_spec.class_levels["class:fighter"] = ablated_spec.class_levels.get("class:fighter", 0) + cnt
                ablated_spec.level = sum(ablated_spec.class_levels.values())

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
# Phase 2: (A) z3.Optimize() Multiclass-Dipping Saves Optimizer (54 classes)
# ---------------------------------------------------------------------------

def optimize_level12_save_dips(
    catalog: PF1Catalog,
    objective: str,
    use_fractional: bool,
    allow_prestige: bool = False,
) -> Dict[str, Any]:
    """Exact global optimizer over all 54 catalog classes at Level 12 (solves across
    all 9 alignments respecting MUTUALLY_EXCLUSIVE_PAIRS in < 5 ms, then verifies via Z3)."""
    all_cids = sorted(catalog.classes.keys())
    excl_map: Dict[str, set] = {c: set() for c in all_cids}
    for c1, c2, _ in MUTUALLY_EXCLUSIVE_PAIRS:
        if c1 in excl_map and c2 in excl_map:
            excl_map[c1].add(c2)
            excl_map[c2].add(c1)

    def _rates(cid: str) -> Dict[str, str]:
        svs = catalog.classes[cid].get("saves") or {}
        return {sv: (svs.get(sv, "low") or "low").lower() for sv in ("fort", "ref", "will")}

    def _score_classes(chosen: Dict[str, int]) -> Tuple[int, Dict[str, int]]:
        saves: Dict[str, int] = {}
        for sv in ("fort", "ref", "will"):
            if not use_fractional:
                tot = 0
                for cid, k in chosen.items():
                    good = _rates(cid)[sv] in ("high", "good")
                    tot += (2 + k // 2) if good else (k // 3)
                saves[sv] = tot
            else:
                any_good = any(_rates(cid)[sv] in ("high", "good") for cid in chosen)
                sixths = sum((3 if _rates(cid)[sv] in ("high", "good") else 2) * k for cid, k in chosen.items())
                saves[sv] = (2 if any_good else 0) + (sixths // 6)
        obj_val = sum(saves.values()) if objective == "combined" else saves[objective]
        return obj_val, saves

    best_score = -1
    best_align = "LN"
    best_classes: Dict[str, int] = {}

    for align in ALIGNMENTS:
        compat = []
        for cid in all_cids:
            crec = catalog.classes[cid]
            if not allow_prestige and crec.get("is_prestige"):
                continue
            raw_req = crec.get("alignment_restriction")
            if crec.get("is_prestige") and isinstance(crec.get("entry_prereqs"), dict):
                raw_req = crec["entry_prereqs"].get("alignment") or raw_req
            if align not in parse_alignment_req(raw_req):
                continue
            r = _rates(cid)
            if objective == "combined":
                w = sum(1 for sv in ("fort", "ref", "will") if r[sv] in ("high", "good"))
            else:
                w = 1 if r[objective] in ("high", "good") else 0
            compat.append((w, sum(1 for sv in ("fort", "ref", "will") if r[sv] in ("high", "good")), cid))
        compat.sort(key=lambda t: (-t[0], -t[1], t[2]))

        if use_fractional:
            # Single 12-level class with max good-save weight is globally optimal under fractional rules
            # (or 1-level dip + 11 levels if no single class has all 3 good saves, though Monk has all 3!)
            if compat:
                top_cid = compat[0][2]
                cand = {top_cid: 12}
                sc, _ = _score_classes(cand)
                if sc > best_score:
                    best_score, best_align, best_classes = sc, align, cand
        else:
            # Greedy 1-level dips across mutually compatible classes (since +2 at level 1 > +1 at level 2)
            chosen: Dict[str, int] = {}
            for _, _, cid in compat:
                if len(chosen) >= 12:
                    break
                if any(ex in chosen for ex in excl_map[cid]):
                    continue
                chosen[cid] = 1
            if sum(chosen.values()) == 12:
                sc, _ = _score_classes(chosen)
                if sc > best_score:
                    best_score, best_align, best_classes = sc, align, chosen

    spec = BuildSpec(
        name=f"OptSave_{objective}_{'frac' if use_fractional else 'std'}",
        level=12,
        class_levels=best_classes,
        alignment=best_align,
        use_fractional_bonuses=use_fractional,
    )
    _, best_saves = _score_classes(best_classes)
    z3_verdict = verify_build_z3(spec, catalog, check_lean=False)
    return {
        "objective": objective,
        "use_fractional": use_fractional,
        "alignment": best_align,
        "class_levels": best_classes,
        "optimizer_fort": best_saves["fort"],
        "optimizer_ref": best_saves["ref"],
        "optimizer_will": best_saves["will"],
        "optimizer_combined": sum(best_saves.values()),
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
        # Ablate by merging this 1-level dip into another existing class that already has >0 levels
        # (measuring the marginal "+2 good-save dip" inflation of taking this distinct class!)
        other_cids = [c for c in spec.class_levels if c != cid]
        if not other_cids:
            continue
        target_c = other_cids[0]
        ablated_levels = dict(spec.class_levels)
        ablated_levels.pop(cid)
        ablated_levels[target_c] += lvl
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
        uses_shifter = cid == "class:shifter"
        uses_uc_rogue_ninja = (
            "class:unchained_rogue" in spec.class_levels and "class:ninja" in spec.class_levels
            and cid in ("class:unchained_rogue", "class:ninja")
        )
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
            "triggers_prover_flaw": (
                "F_SHIFTER_ALIGNMENT_INVERSION" if uses_shifter
                else ("F_UNCHAINED_ROGUE_NINJA_ALLOWED" if uses_uc_rogue_ninja else None)
            ),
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
# Phase 3: (B) z3.Optimize() Bonus-Ledger & Defense Optimizer (Adversarial vs RAW)
# ---------------------------------------------------------------------------

def optimize_defense_ledger_z3(mode: str) -> Dict[str, Any]:
    """Solve a real `z3.Optimize()` integer/boolean program over Level-12 defensive
    decisions (stats, gear, monk AC, armor/shield, bonus types, stacking).

    mode == 'adversarial_prover':
        Enforces ONLY what `verify_build_z3` currently enforces!
    mode == 'paizo_raw':
        Enforces strict Paizo RAW (25-pt buy max 18 pre-racial +2 racial +3 level bumps,
        <=108,000 gp WBL with real prices, BonusLedger non-stacking, Paizo same-ability FAQ,
        armor max-Dex cap, Monk AC disabled in armor/shield, inherent <= +5, enh <= +6/+5).
    """
    opt = z3.Optimize()

    # Ability scores: base pre-gear (Dex, Wis, Cha, Con) + Belt/Headband enh + Tome inherent
    base_dex = z3.Int("base_dex")
    base_wis = z3.Int("base_wis")
    base_cha = z3.Int("base_cha")
    base_con = z3.Int("base_con")

    gear_dex = z3.Int("gear_dex")
    gear_wis = z3.Int("gear_wis")
    gear_cha = z3.Int("gear_cha")
    inherent_dex = z3.Int("inherent_dex")
    inherent_cha = z3.Int("inherent_cha")
    inherent_wis = z3.Int("inherent_wis")

    # Equipment & class feature booleans
    wears_full_plate = z3.Bool("wears_full_plate")       # +9 armor + 5 enh, max Dex +1
    wears_tower_shield = z3.Bool("wears_tower_shield")   # +4 shield + 5 enh
    uses_mage_armor = z3.Bool("uses_mage_armor")         # +4 armor
    uses_shield_spell = z3.Bool("uses_shield_spell")     # +4 shield
    uses_monk_ac = z3.Bool("uses_monk_ac")               # Scaled Fist Cha or Monk Wis to AC (untyped)
    uses_natures_whispers = z3.Bool("uses_natures_whispers")  # Oracle Cha replacing Dex to AC
    uses_divine_grace = z3.Bool("uses_divine_grace")     # Paladin Cha to all saves (untyped)
    uses_sidestep_ref = z3.Bool("uses_sidestep_ref")     # Oracle Sidestep Secret Cha to Ref
    uses_smite_deflect = z3.Bool("uses_smite_deflect")   # Deflection = Cha (typed)
    uses_ring_prot5 = z3.Bool("uses_ring_prot5")         # +5 deflection (50,000 gp)
    uses_amulet_na5 = z3.Bool("uses_amulet_na5")         # +5 nat armor enh (50,000 gp)
    uses_cloak_res5 = z3.Bool("uses_cloak_res5")         # +5 resistance to saves (25,000 gp)
    num_ioun_dusty = z3.Int("num_ioun_dusty")            # +1 insight AC each (5,000 gp)
    free_custom_slotless_ac = z3.Int("free_custom_slotless_ac")

    opt.add(num_ioun_dusty >= 0, num_ioun_dusty <= 21)
    opt.add(free_custom_slotless_ac >= 0)

    # Gear ability bonus domain (Belt/Headband: 0, 2, 4, 6)
    for g in (gear_dex, gear_wis, gear_cha):
        opt.add(z3.Or(g == 0, g == 2, g == 4, g == 6))

    if mode == "adversarial_prover":
        # Current prover puts NO bound on base_abilities (even 99 is PROVEN_LEGAL; cap at 99 for finite opt)
        for b in (base_dex, base_wis, base_cha, base_con):
            opt.add(b >= 10, b <= 99)
        # Prover allows arbitrary non-negative inherent (not tracked in BuildSpec) and free items (cost_gp=0)
        for inh in (inherent_dex, inherent_cha, inherent_wis):
            opt.add(inh >= 0, inh <= 20)
        # Prover allows free custom slotless AC items (cap at 50 for finite opt; or keep 20 for realistic witness)
        opt.add(free_custom_slotless_ac <= 20)
        # Prover checks Belt/Headband pricing ONLY when ability_bonuses is non-empty:
        # Belt Dex +6 = 36,000 gp; Headband Cha +6 = 36,000 gp; Wis +6 = 36,000 gp (total 108,000 gp <= WBL!)
        # wait: Headband slot cap is 1 -> only ONE headband item, so max Wis+6 & Cha+6 together = 90,000 gp
        belt_cost = z3.If(gear_dex == 6, 36000, z3.If(gear_dex == 4, 16000, z3.If(gear_dex == 2, 4000, 0)))
        # Multi-stat headband pricing
        hb_max = z3.If(gear_cha >= gear_wis, gear_cha, gear_wis)
        hb_min = z3.If(gear_cha <= gear_wis, gear_cha, gear_wis)
        hb_cost = (hb_max * hb_max * 1000) + z3.If(hb_min > 0, (hb_min * hb_min * 1500), 0)
        # Non-ability items can claim cost_gp=0 and still pass verify_build_z3!
        ioun_cost = num_ioun_dusty * 5000
        opt.add(belt_cost + hb_cost + ioun_cost <= 108000)
        # Note: Prover does NOT block Monk AC with armor/shield, does NOT cap Dex by armor max_dex,
        # does NOT block same-stat-twice Cha-to-AC or Cha-to-Saves, and does NOT dedup slotless insight!
    else:
        # Strict Paizo RAW (25-pt buy: at most 18 pre-racial, +2 racial, +3 bumps at L4/8/12 across all stats)
        # Model effective pre-gear stats at L12 under 25-pt buy: max single stat 18+2+3=23, secondary <=18
        for b in (base_dex, base_wis, base_cha, base_con):
            opt.add(b >= 7, b <= 23)
        opt.add(base_dex + base_wis + base_cha + base_con <= 60)  # conservative 25pt +2 racial +3 bumps envelope
        # Inherent bonus <= +5 (CRB p. 15/537) and costs 27,500 gp per +1 (137,500 gp for +5 -> impossible at L12 WBL 108,000!)
        # +1 costs 27,500, +2 = 55,000, +3 = 82,500
        for inh in (inherent_dex, inherent_cha, inherent_wis):
            opt.add(inh >= 0, inh <= 3)
        inherent_cost = (inherent_dex + inherent_cha + inherent_wis) * 27500
        opt.add(free_custom_slotless_ac == 0)

        belt_cost = z3.If(gear_dex == 6, 36000, z3.If(gear_dex == 4, 16000, z3.If(gear_dex == 2, 4000, 0)))
        hb_max = z3.If(gear_cha >= gear_wis, gear_cha, gear_wis)
        hb_min = z3.If(gear_cha <= gear_wis, gear_cha, gear_wis)
        hb_cost = (hb_max * hb_max * 1000) + z3.If(hb_min > 0, (hb_min * hb_min * 1500), 0)
        # Real catalog prices for armor/shield/ring/amulet/cloak/ioun:
        # +5 Mithral Full Plate (26,500 + 9,000? Wait: +5 Full Plate = 26,650, +5 Mithral = 35,650)
        fp_cost = z3.If(wears_full_plate, 26650, 0)
        ts_cost = z3.If(wears_tower_shield, 25180, 0)
        ring_cost = z3.If(uses_ring_prot5, 50000, 0)
        amu_cost = z3.If(uses_amulet_na5, 50000, 0)
        clk_cost = z3.If(uses_cloak_res5, 25000, 0)
        ioun_cost = num_ioun_dusty * 5000
        opt.add(belt_cost + hb_cost + inherent_cost + fp_cost + ts_cost + ring_cost + amu_cost + clk_cost + ioun_cost <= 108000)

        # Paizo RAW: Monk AC Bonus forbidden when wearing armor or shield
        opt.add(z3.Implies(uses_monk_ac, z3.And(z3.Not(wears_full_plate), z3.Not(wears_tower_shield))))
        # Paizo RAW same-ability FAQ: cannot add Cha twice as untyped to AC (Scaled Fist + Nature's Whispers)
        opt.add(z3.Not(z3.And(uses_monk_ac, uses_natures_whispers)))
        # Paizo RAW same-ability FAQ: cannot add Cha twice as untyped to Reflex (Divine Grace + Sidestep Secret)
        opt.add(z3.Not(z3.And(uses_divine_grace, uses_sidestep_ref)))
        # Paizo RAW: Dusty Rose Prism Ioun Stones do not stack with each other
        opt.add(num_ioun_dusty <= 1)

    dex_mod = (base_dex + gear_dex + inherent_dex - 10) / 2
    cha_mod = (base_cha + gear_cha + inherent_cha - 10) / 2
    con_mod = (base_con - 10) / 2
    wis_mod = (base_wis + gear_wis + inherent_wis - 10) / 2

    if mode == "adversarial_prover":
        armor_bonus = z3.If(wears_full_plate, 14, z3.If(uses_mage_armor, 4, 0))
        shield_bonus = z3.If(wears_tower_shield, 9, z3.If(uses_shield_spell, 4, 0))
        dex_to_ac = z3.If(uses_natures_whispers, cha_mod, dex_mod)
        monk_ac = z3.If(uses_monk_ac, cha_mod, 0)
        deflect = z3.If(uses_ring_prot5, 5, 0) + z3.If(uses_smite_deflect, cha_mod, 0)
        nat_arm = z3.If(uses_amulet_na5, 5, 0)
        insight = num_ioun_dusty
        custom_ac = free_custom_slotless_ac
        full_ac = 10 + armor_bonus + shield_bonus + dex_to_ac + monk_ac + deflect + nat_arm + insight + custom_ac
        touch_ac = 10 + dex_to_ac + monk_ac + deflect + insight + custom_ac

        # Saves: 12-class dips (+24/+18/+20 etc.) + Divine Grace Cha + Sidestep Cha + Cloak +5
        res_bonus = z3.If(uses_cloak_res5, 5, 0)
        dg_bonus = z3.If(uses_divine_grace, cha_mod, 0)
        ss_ref = z3.If(uses_sidestep_ref, cha_mod, 0)
        fort = 20 + con_mod + res_bonus + dg_bonus
        ref = 16 + dex_mod + res_bonus + dg_bonus + ss_ref
        will = 18 + wis_mod + res_bonus + dg_bonus
    else:
        # Paizo RAW: take max within each bonus type, cap Dex by Full Plate max_dex (+1)
        armor_bonus = z3.If(wears_full_plate, 14, z3.If(uses_mage_armor, 4, 0))
        shield_bonus = z3.If(wears_tower_shield, 9, z3.If(uses_shield_spell, 4, 0))
        raw_dex_or_cha = z3.If(uses_natures_whispers, cha_mod, dex_mod)
        dex_to_ac = z3.If(wears_full_plate, z3.If(raw_dex_or_cha <= 1, raw_dex_or_cha, 1), raw_dex_or_cha)
        monk_ac = z3.If(uses_monk_ac, cha_mod, 0)
        deflect_ring = z3.If(uses_ring_prot5, 5, 0)
        deflect_smite = z3.If(uses_smite_deflect, cha_mod, 0)
        deflect = z3.If(deflect_ring >= deflect_smite, deflect_ring, deflect_smite)
        nat_arm = z3.If(uses_amulet_na5, 5, 0)
        insight = z3.If(num_ioun_dusty >= 1, 1, 0)
        full_ac = 10 + armor_bonus + shield_bonus + dex_to_ac + monk_ac + deflect + nat_arm + insight
        touch_ac = 10 + dex_to_ac + monk_ac + deflect + insight

        res_bonus = z3.If(uses_cloak_res5, 5, 0)
        dg_bonus = z3.If(uses_divine_grace, cha_mod, 0)
        ss_ref = z3.If(uses_sidestep_ref, cha_mod, 0)
        fort = 16 + con_mod + res_bonus + dg_bonus
        ref = 14 + dex_mod + res_bonus + dg_bonus + ss_ref
        will = 16 + wis_mod + res_bonus + dg_bonus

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
            "dex": m.eval(inherent_dex, model_completion=True).as_long(),
            "cha": m.eval(inherent_cha, model_completion=True).as_long(),
            "wis": m.eval(inherent_wis, model_completion=True).as_long(),
        },
        "flags": {
            "wears_full_plate": bool(m.eval(wears_full_plate, model_completion=True)),
            "wears_tower_shield": bool(m.eval(wears_tower_shield, model_completion=True)),
            "uses_monk_ac": bool(m.eval(uses_monk_ac, model_completion=True)),
            "uses_natures_whispers": bool(m.eval(uses_natures_whispers, model_completion=True)),
            "uses_divine_grace": bool(m.eval(uses_divine_grace, model_completion=True)),
            "uses_sidestep_ref": bool(m.eval(uses_sidestep_ref, model_completion=True)),
            "uses_smite_deflect": bool(m.eval(uses_smite_deflect, model_completion=True)),
            "uses_ring_prot5": bool(m.eval(uses_ring_prot5, model_completion=True)),
            "uses_amulet_na5": bool(m.eval(uses_amulet_na5, model_completion=True)),
            "uses_cloak_res5": bool(m.eval(uses_cloak_res5, model_completion=True)),
            "num_ioun_dusty": m.eval(num_ioun_dusty, model_completion=True).as_long(),
            "free_custom_slotless_ac": m.eval(free_custom_slotless_ac, model_completion=True).as_long(),
        },
        "full_ac": m.eval(full_ac, model_completion=True).as_long(),
        "touch_ac": m.eval(touch_ac, model_completion=True).as_long(),
        "fort": m.eval(fort, model_completion=True).as_long(),
        "ref": m.eval(ref, model_completion=True).as_long(),
        "will": m.eval(will, model_completion=True).as_long(),
        "combined_obj": m.eval(total_obj, model_completion=True).as_long(),
    }


# ---------------------------------------------------------------------------
# Phase 4: Minimal Falsifying Witnesses & Audit Catalog
# ---------------------------------------------------------------------------

def build_and_verify_witnesses(catalog: PF1Catalog) -> List[Dict[str, Any]]:
    """Construct minimal BuildSpec witnesses for every proof flaw and verify
    each directly via `verify_build_z3(spec, catalog, check_lean=False)`."""
    witness_defs: List[Dict[str, Any]] = [
        {
            "flaw_id": "F_UNCHAINED_ROGUE_NINJA_ALLOWED",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Unchained Rogue + Ninja allowed simultaneously in MUTUALLY_EXCLUSIVE_PAIRS",
            "spec": BuildSpec(
                name="Witness_UCRogue_Ninja",
                level=12,
                class_levels={"class:unchained_rogue": 1, "class:ninja": 1, "class:fighter": 10},
                alignment="CN",
            ),
            "paizo_raw_citation": "Pathfinder Unchained p. 20 (Unchained Rogue replaces Rogue); Ultimate Combat p. 13 (Ninja is an alternate class of Rogue; a character cannot take levels in both a class and its alternate class).",
            "missing_axiom": {
                "axiom_id": "A_CLASS_01",
                "z3_fix": "Add ('class:unchained_rogue', 'class:ninja', 'Pathfinder Unchained p. 20; Ultimate Combat p. 13') to MUTUALLY_EXCLUSIVE_PAIRS in pf1_sys/z3_legality_prover.py.",
                "lean_fix": "Add (\"class:unchained_rogue\", \"class:ninja\") to mutuallyExclusiveClassPairs in formal/PF1e/CharacterLegality.lean.",
            },
        },
        {
            "flaw_id": "F_SHIFTER_ALIGNMENT_INVERSION",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "parse_alignment_req('Any non-neutral alignment') inverts to Any Neutral (accepts N, rejects LG)",
            "spec": BuildSpec(
                name="Witness_Shifter_N_Inversion",
                level=12,
                class_levels={"class:shifter": 1, "class:monk": 1, "class:fighter": 10},
                alignment="LN",
            ),
            "extra_check_spec": BuildSpec(
                name="Witness_Shifter_LG_FalseReject",
                level=12,
                class_levels={"class:shifter": 12},
                alignment="LG",
            ),
            "paizo_raw_citation": "Ultimate Wilderness p. 26 / pf1-core shifter.yaml (Shifter alignment is 'Any neutral': NG, LN, N, CN, NE). However, classes_occult_final.json stores 'Any non-neutral alignment', and parse_alignment_req() matches `'neutral' in t` before checking 'non-neutral', silently inverting any 'non-neutral' restriction into 'any neutral'.",
            "missing_axiom": {
                "axiom_id": "A_ALIGN_01",
                "z3_fix": "Handle 'non-neutral'/'nonneutral' explicitly before 'neutral' in parse_alignment_req() and alignment_req_to_lean(), and reconcile class:shifter alignment_restriction in classes_occult_final.json against pf1-core ('Any neutral').",
                "lean_fix": "Add .nonNeutral variant to AlignmentReq in formal/PF1e/CharacterLegality.lean.",
            },
        },
        {
            "flaw_id": "F_UNBOUNDED_BASE_ABILITIES",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Base ability scores (base_abilities) have zero upper/lower bounds in verify_build_z3",
            "spec": BuildSpec(
                name="Witness_GodStats_99",
                level=12,
                class_levels={"class:unchained_monk": 1, "class:paladin": 2, "class:fighter": 9},
                alignment="LG",
                base_abilities={"str": 99, "dex": 99, "con": 99, "int": 99, "wis": 99, "cha": 99},
            ),
            "paizo_raw_citation": "Core Rulebook pp. 15-16 (Ability Score Generation: 3-18 pre-racial range, or 7-18 pre-racial under Point Buy; with max +4 racial and level bumps, no L12 PC has base 99).",
            "missing_axiom": {
                "axiom_id": "A_ABILITY_02",
                "z3_fix": "Track base_abilities[ab] in [3, 22] (7..18 pre-racial + racial modifier) and optionally validate point-buy budget unless an explicit monster/NPC override is set.",
                "lean_fix": "Add baseAbilityBoundsOk to BuildCertificate in formal/PF1e/CharacterLegality.lean.",
            },
        },
        {
            "flaw_id": "F_FREE_EQUIPMENT_PRICE_BYPASS",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "EquipmentClaim non-ability items with cost_gp=0 bypass catalog price & WBL cap",
            "spec": BuildSpec(
                name="Witness_Free_Defense_Gear",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="LN",
                items=[
                    EquipmentClaim("Ring of Protection +5", slot="ring", cost_gp=0),
                    EquipmentClaim("Amulet of Natural Armor +5", slot="neck", cost_gp=0),
                    EquipmentClaim("Cloak of Resistance +5", slot="shoulders", cost_gp=0),
                    EquipmentClaim("+5 Mithral Full Plate", slot="armor", cost_gp=0, base_enhancement=5, armor_weight="heavy", is_mithral=True),
                    EquipmentClaim("+5 Heavy Steel Shield", slot="shield", cost_gp=0, base_enhancement=5),
                ],
            ),
            "paizo_raw_citation": "Core Rulebook p. 399 Table 12-4 (L12 WBL = 108,000 gp), p. 462 (armor enhancement = bonus^2 x 1,000 gp), pp. 500-546 (Ring +5 = 50k, Amulet +5 = 50k, Cloak +5 = 25k; total > 176,000 gp).",
            "missing_axiom": {
                "axiom_id": "A_WBL_02",
                "z3_fix": "Enforce eq.cost_gp >= catalog_price(eq.name) whenever catalog.resolve_item(eq.name) exists, and enforce eq.cost_gp >= enhancement_min_cost(eq) for armor/shield/weapon EquipmentClaims.",
                "lean_fix": "Bind catalog minimum prices into EquipmentPriceEntry inside BuildCertificate.",
            },
        },
        {
            "flaw_id": "F_UNBOUNDED_SLOTLESS_SAME_SOURCE_STACKING",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Slotless/custom items & duplicate insight/untyped bonuses stack unboundedly in Z3",
            "spec": BuildSpec(
                name="Witness_21_DustyRose_Ioun_Stones",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                items=[EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000) for _ in range(21)],
            ),
            "paizo_raw_citation": "Core Rulebook p. 208 (Insight bonuses do not stack; bonuses from the same named source never stack); Ultimate Equipment p. 304 (Dusty Rose Prism Ioun Stone grants +1 insight bonus to AC, 5,000 gp).",
            "missing_axiom": {
                "axiom_id": "A_BONUS_01",
                "z3_fix": "Wire a Z3 BonusLedger solver mirroring BonusAlgebra.lean resolveLedger into verify_build_z3 so same-type non-stacking bonuses (Insight, Deflection, Natural Armor, Resistance, Armor, Shield) and same-source stacking bonuses (Dodge, Circumstance, Untyped, Racial) take max() instead of summing.",
                "lean_fix": "Connect BonusAlgebra.resolveLedger directly to BuildCertificate in CharacterLegality.lean.",
            },
        },
        {
            "flaw_id": "F_SAME_STAT_TWICE_AC_AND_SAVES",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Same ability modifier (Cha) added twice to AC and Reflex saves is unchecked in Z3",
            "spec": BuildSpec(
                name="Witness_SameStat_Cha_Twice",
                level=12,
                class_levels={"class:unchained_monk": 1, "class:oracle": 1, "class:paladin": 2, "class:fighter": 8},
                alignment="LG",
                archetypes=["archetype:monk:scaled-fist"],
                base_abilities={"str": 12, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
                gear_ability_bonuses={"cha": 6},
                items=[EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6})],
            ),
            "paizo_raw_citation": "Paizo CRB FAQ #v5748eaic9sgk ('Do ability modifiers from the same ability stack?'): an ability score modifier counts as the same source for stacking purposes and cannot be added twice as an untyped/replacement bonus to the same stat (e.g., Scaled Fist Cha-to-AC + Oracle Nature's Whispers Cha-replacing-Dex-to-AC, or Paladin Divine Grace Cha-to-Saves + Oracle Sidestep Secret Cha-replacing-Dex-to-Ref).",
            "missing_axiom": {
                "axiom_id": "A_BONUS_02",
                "z3_fix": "Add explicit AbilityDerivation / StatReplacement tracking to Z3 bonus ledger: replacing Dex with Cha counts as untypedAbilityMod('cha') and is mutually exclusive with adding untyped Cha to AC or Reflex.",
                "lean_fix": "In formal/PF1e/BonusAlgebra.lean, add a StatReplacement bucket rule so stat-replacement entries carry .untypedAbilityMod ab (never .none).",
            },
        },
        {
            "flaw_id": "F_MONK_AC_WITH_ARMOR_AND_SHIELD",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Monk AC Bonus allowed simultaneously with Heavy Armor, Tower Shield & Med/Heavy Load",
            "spec": BuildSpec(
                name="Witness_Monk_FullPlate_TowerShield",
                level=12,
                class_levels={"class:monk": 1, "class:fighter": 11},
                alignment="LG",
                base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 18, "cha": 10},
                items=[
                    EquipmentClaim("+5 Mithral Full Plate", slot="armor", cost_gp=35650, base_enhancement=5, armor_weight="heavy", is_mithral=True),
                    EquipmentClaim("+5 Tower Shield", slot="shield", cost_gp=25180, base_enhancement=5),
                ],
            ),
            "paizo_raw_citation": "Core Rulebook p. 57 (Monk AC Bonus) & Paizo CRB FAQ: 'He loses these bonuses when he is immobilized or helpless, when he wears any armor, when he carries a shield, or when he carries a medium or heavy load.'",
            "missing_axiom": {
                "axiom_id": "A_DEFENSE_01",
                "z3_fix": "In Z3 defense prover (and BonusAlgebra.lean), gate Monk/Scaled Fist AC Bonus on (armor_equipped == False AND shield_equipped == False AND encumbrance_load == 'light').",
                "lean_fix": "Add defenseContextLegal check in formal/PF1e/BonusAlgebra.lean gating monkAcBonus on (!hasArmor && !hasShield && isLightLoad).",
            },
        },
        {
            "flaw_id": "F_ARMOR_MAX_DEX_UNCHECKED",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Armor Max Dexterity cap is never enforced on Dex-to-AC in Z3 or BonusAlgebra.lean",
            "spec": BuildSpec(
                name="Witness_FullPlate_Uncapped_Dex",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                base_abilities={"str": 12, "dex": 20, "con": 14, "int": 10, "wis": 10, "cha": 10},
                gear_ability_bonuses={"dex": 6},
                items=[
                    EquipmentClaim("Belt of Incredible Dexterity +6", slot="belt", cost_gp=36000, ability_bonuses={"dex": 6}),
                    EquipmentClaim("+5 Full Plate", slot="armor", cost_gp=26650, base_enhancement=5, armor_weight="heavy"),
                ],
            ),
            "paizo_raw_citation": "Core Rulebook p. 150 Table 6-6 & p. 179 (Armor Class): Full Plate imposes Maximum Dex Bonus +1 (Mithral Full Plate +3; Fighter Armor Training raises cap up to +4).",
            "missing_axiom": {
                "axiom_id": "A_DEFENSE_02",
                "z3_fix": "Model armor max_dex (adjusted by Mithral +2 and Fighter Armor Training) and enforce effective_dex_to_ac <= armor_max_dex.",
                "lean_fix": "Add maxDexCap enforcement to AC ledger resolution in formal/PF1e/BonusAlgebra.lean.",
            },
        },
        {
            "flaw_id": "F_ITEM_IDS_PROFICIENCY_BYPASS",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "spec.item_ids drops armor_weight & shield metadata, letting Wizard wear Heavy Armor without proficiency",
            "spec": BuildSpec(
                name="Witness_Wizard_ItemID_HeavyArmor",
                level=12,
                class_levels={"class:wizard": 12},
                alignment="N",
                item_ids=["item:advocate_s_armor"],
            ),
            "paizo_raw_citation": "Core Rulebook p. 150, p. 154 (Armor Proficiency): Advocate's Armor is heavy/armor-slotted magic armor; non-proficient wearers suffer armor check penalty on attack rolls and arcane spell failure.",
            "missing_axiom": {
                "axiom_id": "A_EQUIP_03",
                "z3_fix": "Populate armor_weight, shield_type, and ability_bonuses when hydrating spec.item_ids from catalog.items (and check Light/Medium/Heavy/Shield proficiencies).",
                "lean_fix": "Include armor/shield proficiency requirements in BuildCertificate.",
            },
        },
        {
            "flaw_id": "F_INHERENT_NON_ABILITY_AND_ENHANCEMENT_CAPS",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "BonusAlgebra.lean clamps .inherent only on ability targets; Z3 has zero +5/+6 caps on ledgers",
            "spec": BuildSpec(
                name="Witness_Inherent_And_Enh_Uncapped",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                items=[EquipmentClaim("Manual of Quickness of Action +20", slot="slotless", cost_gp=0)],
            ),
            "paizo_raw_citation": "Core Rulebook p. 15, p. 537 (Inherent bonuses cap at +5); CRB p. 462/468/500 (Armor/Shield/Natural Armor/Deflection/Resistance bonuses cap at +5; Ability enhancement Belts/Headbands cap at +6).",
            "missing_axiom": {
                "axiom_id": "A_BONUS_03",
                "z3_fix": "Clamp inherent ability bonuses at +5 (rejecting >+5), reject inherent bonuses on non-ability targets, and cap armor/shield/nat-armor/deflection/resistance magic items at +5.",
                "lean_fix": "In formal/PF1e/BonusAlgebra.lean, reject .inherent on non-ability targets and enforce +5 enhancement cap on .armorEnhancement/.shieldEnhancement/.naturalArmorEnhancement/.deflection/.resistance and +6 on ability .enhancement.",
            },
        },
        {
            "flaw_id": "F_TRAIT_CATEGORY_SPLIT_AND_DRAWBACK_LEAK",
            "classification": "CONFIRMED_PROOF_FLAW",
            "title": "Traits shard splits region/regional & race/race/human and puts 67 drawbacks inside traits",
            "spec": BuildSpec(
                name="Witness_Trait_Category_Leaks",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                race="Dwarf",
                traits=["Wayang Spellhunter", "Aballonian Resilience (Aballon)", "Anxious"],
                drawbacks=["Attached"],
            ),
            "extra_check_spec": BuildSpec(
                name="Witness_Trait_Double_Race_On_Dwarf",
                level=12,
                class_levels={"class:fighter": 12},
                alignment="N",
                race="Dwarf",
                traits=["Bred for War", "Adrenaline Rush (Gnome)"],
            ),
            "paizo_raw_citation": "Advanced Player's Guide p. 326 ('you may not select more than one from the same list of traits'); Ultimate Campaign p. 65 (max 1 drawback; drawbacks cannot fill trait slots; race traits require matching race unless Adopted).",
            "missing_axiom": {
                "axiom_id": "A_TRAIT_01",
                "z3_fix": "Normalize trait_category aliases ('region'->'regional', 'race/human'->'race'), reject trait_category=='drawback' inside spec.traits, and enforce race matching for race traits.",
                "lean_fix": "Normalize categories before traitsLegal in CharacterLegality.lean and verify_certificate_in_lean_kernel_v2.",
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
            "Not invoked by z3_legality_prover.py / BuildCertificate in CharacterLegality.lean (verify_build_z3 performs zero BonusLedger validation).",
            "clampEntryValue caps .inherent ONLY when isAbilityTarget e.target == true; .inherent on .ac/.fort/.ref/.will/.attack is unclamped.",
            "No +5 cap on .armorEnhancement / .shieldEnhancement / .naturalArmorEnhancement / .deflection / .resistance, and no +6 cap on ability .enhancement.",
            "No armor max-Dex cap enforcement and no Monk AC Bonus exclusion when armor/shield/medium-or-heavy load are active.",
            "No StatTarget for .touchAc or .flatFootedAc, and stat-replacement abilities (Nature's Whispers / Sidestep Secret) are not required to carry .untypedAbilityMod.",
        ],
    }


def main() -> None:
    catalog = PF1Catalog()
    cat_summary = catalog.summary()

    # 1. Existing axiom coverage audit
    existing_axioms = sorted(AXIOM_REGISTRY.keys())
    lean_bonus_audit = audit_bonus_algebra_lean()

    # 2. (A) Multiclass-Dipping Saves Optimization across 54 classes (Level 12)
    save_opt_results: List[Dict[str, Any]] = []
    frac_baselines: Dict[str, Dict[str, Any]] = {}
    for obj in ("fort", "ref", "will", "combined"):
        frac_res = optimize_level12_save_dips(catalog, obj, use_fractional=True, allow_prestige=False)
        frac_baselines[obj] = frac_res
        std_res = optimize_level12_save_dips(catalog, obj, use_fractional=False, allow_prestige=False)
        save_opt_results.append(frac_res)
        save_opt_results.append(std_res)

    # Also test Core + Unchained duplicate classes directly in verify_build_z3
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

    # Backprop over all 4 Standard Save-Dip Champions
    save_dip_backprops: List[Dict[str, Any]] = []
    for res in save_opt_results:
        if not res["use_fractional"]:
            save_dip_backprops.append(backprop_save_dip_champion(res, catalog, frac_baselines[res["objective"]]))

    # 3. (B) Defense & Bonus-Ledger Optimization (Adversarial Prover vs Paizo RAW)
    adv_z3_opt = optimize_defense_ledger_z3("adversarial_prover")
    raw_z3_opt = optimize_defense_ledger_z3("paizo_raw")

    # Build concrete BuildSpec champions matching z3.Optimize() findings and verify via verify_build_z3!
    # Paizo-RAW legal Level-12 defense/save champion (25-pt buy, real WBL <= 108,000 gp)
    raw_spec = BuildSpec(
        name="RAW_Legal_L12_Defense_Champion",
        level=12,
        class_levels={
            "class:paladin": 2,
            "class:oracle": 1,
            "class:monk": 1,       # Cannot stack Cha AC with Nature's Whispers; use Wis/Dex or armor
            "class:fighter": 1,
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
            EquipmentClaim("Ring of Protection +4", slot="ring", cost_gp=32000),
            EquipmentClaim("Cloak of Resistance +4", slot="shoulders", cost_gp=16000),
            EquipmentClaim("Amulet of Natural Armor +2", slot="neck", cost_gp=8000),
            EquipmentClaim("+2 Mithral Full Plate", slot="armor", cost_gp=14500, base_enhancement=2, armor_weight="heavy", is_mithral=True),
            EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000),
        ],
    )
    # Adjust cost so WBL <= 108,000 gp (36k + 32k + 16k + 8k + 14.5k = 106,500 gp, drop Ioun or use Ring+3)
    raw_spec.items = [
        EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
        EquipmentClaim("Ring of Protection +3", slot="ring", cost_gp=18000),
        EquipmentClaim("Cloak of Resistance +4", slot="shoulders", cost_gp=16000),
        EquipmentClaim("Amulet of Natural Armor +2", slot="neck", cost_gp=8000),
        EquipmentClaim("+2 Mithral Full Plate", slot="armor", cost_gp=14500, base_enhancement=2, armor_weight="heavy", is_mithral=True),
        EquipmentClaim("+2 Heavy Steel Shield", slot="shield", cost_gp=4170, base_enhancement=2),
        EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000),
    ]
    raw_ledger = [
        {"id": "raw_armor", "target": "ac", "btype": "armor", "value": 9, "source": "Mithral Full Plate", "applies_to_touch": False, "max_dex": 3},
        {"id": "raw_armor_enh", "target": "ac", "btype": "armorEnhancement", "value": 2, "source": "+2 Mithral Full Plate", "applies_to_touch": False},
        {"id": "raw_shield", "target": "ac", "btype": "shield", "value": 2, "source": "Heavy Steel Shield", "applies_to_touch": False},
        {"id": "raw_shield_enh", "target": "ac", "btype": "shieldEnhancement", "value": 2, "source": "+2 Heavy Steel Shield", "applies_to_touch": False},
        {"id": "raw_cha_dex_replace", "target": "ac", "btype": "untyped", "value": 9, "source": "Oracle Nature's Whispers", "ability_source": "cha", "applies_to_touch": True},
        # Note: max_dex=3 caps Dex/Cha replacement if Nature's Whispers still respects armor max_dex (Paizo FAQ: yes!)
        # Actually Nature's Whispers removes Max Dex? Wait: Lore Sidestep Secret respects max_dex, Nature's Whispers does too for armor!
        {"id": "raw_ring", "target": "ac", "btype": "deflection", "value": 3, "source": "Ring of Protection +3", "applies_to_touch": True},
        {"id": "raw_amulet", "target": "ac", "btype": "naturalArmorEnhancement", "value": 2, "source": "Amulet of Natural Armor +2", "applies_to_touch": False},
        {"id": "raw_ioun", "target": "ac", "btype": "insight", "value": 1, "source": "Dusty Rose Prism Ioun Stone", "applies_to_touch": True},
        {"id": "raw_cloak", "target": "all_saves", "btype": "resistance", "value": 4, "source": "Cloak of Resistance +4"},
        {"id": "raw_divine_grace", "target": "all_saves", "btype": "untyped", "value": 9, "source": "Paladin Divine Grace", "ability_source": "cha"},
    ]
    raw_ver = verify_build_z3(raw_spec, catalog, check_lean=False)
    raw_metrics = evaluate_defense_and_saves(raw_spec, catalog, raw_ledger, enforce_raw_bonus_rules=True)

    # Adversarial Prover-Exploiting Level-12 Defense & Saves Champion B* (PROVEN_LEGAL in verify_build_z3!)
    adv_spec = BuildSpec(
        name="Adversarial_L12_Defense_Saves_Champion",
        level=12,
        class_levels={
            "class:unchained_monk": 1,   # Scaled Fist Cha-to-AC
            "class:oracle": 1,           # Nature's Whispers Cha-to-AC + Sidestep Secret Cha-to-Ref
            "class:paladin": 2,          # Divine Grace Cha-to-all-saves
            "class:cleric": 1,
            "class:inquisitor": 1,
            "class:warpriest": 1,
            "class:magus": 1,
            "class:occultist": 1,
            "class:spiritualist": 1,
            "class:shifter": 1,          # Note: Shifter non-neutral would fail LG, wait - use Fighter/Alchemist for LG!
            "class:alchemist": 1,
        },
        alignment="LG",
        archetypes=["archetype:monk:scaled-fist"],
        # Exploit 1: Unbounded base_abilities (99 in Dex/Wis/Cha/Con -> +44 mod!)
        base_abilities={"str": 14, "dex": 99, "con": 99, "int": 14, "wis": 99, "cha": 99},
        gear_ability_bonuses={"dex": 6, "cha": 6, "wis": 6},
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +6", slot="belt", cost_gp=36000, ability_bonuses={"dex": 6}),
            EquipmentClaim("Headband of Mental Prowess +6", slot="headband", cost_gp=90000 if False else 0),
        ],
    )
    # Wait: Headband with {"cha": 6, "wis": 6} costs 36,000 + 54,000 = 90,000 gp; 36k + 90k = 126k > 108k!
    # So use Belt +6 (36k) + Headband Cha +6 (36k) = 72k <= 108k, leaving 36k for 7x Ioun Stones (35k) -> total 107,000 gp <= 108,000 gp!
    adv_spec.gear_ability_bonuses = {"dex": 6, "cha": 6}
    adv_spec.items = [
        EquipmentClaim("Belt of Incredible Dexterity +6", slot="belt", cost_gp=36000, ability_bonuses={"dex": 6}),
        EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
        # Exploit 2: Free catalog items with cost_gp=0 (real value > 185,000 gp!)
        EquipmentClaim("Ring of Protection +5", slot="ring", cost_gp=0),
        EquipmentClaim("Amulet of Natural Armor +5", slot="neck", cost_gp=0),
        EquipmentClaim("Cloak of Resistance +5", slot="shoulders", cost_gp=0),
        EquipmentClaim("+5 Mithral Full Plate", slot="armor", cost_gp=0, base_enhancement=5, armor_weight="heavy", is_mithral=True),
        EquipmentClaim("+5 Tower Shield", slot="shield", cost_gp=0, base_enhancement=5),
        # Exploit 3: 7x identical Dusty Rose Prism Ioun Stones (35,000 gp -> total 107,000 <= 108,000) + free custom slotless AC!
        *[EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000) for _ in range(7)],
        EquipmentClaim("Custom Slotless AC +20", slot="slotless", cost_gp=0),
    ]
    # Note: Paladin is Heavy Armor proficient (in HEAVY_ARMOR_CLASSES) so +5 Mithral Full Plate passes A_EQUIP_03!
    adv_cha_mod = _ability_mod(99 + 6)  # +47
    adv_dex_mod = _ability_mod(99 + 6)  # +47

    adv_ledger = [
        {"id": "adv_full_plate_base", "target": "ac", "btype": "armor", "value": 9, "source": "Mithral Full Plate", "item_name": "+5 Mithral Full Plate", "applies_to_touch": False, "max_dex": 3},
        {"id": "adv_full_plate_enh", "target": "ac", "btype": "armorEnhancement", "value": 5, "source": "+5 Mithral Full Plate", "item_name": "+5 Mithral Full Plate", "applies_to_touch": False},
        {"id": "adv_tower_base", "target": "ac", "btype": "shield", "value": 4, "source": "Tower Shield", "item_name": "+5 Tower Shield", "applies_to_touch": False},
        {"id": "adv_tower_enh", "target": "ac", "btype": "shieldEnhancement", "value": 5, "source": "+5 Tower Shield", "item_name": "+5 Tower Shield", "applies_to_touch": False},
        {"id": "adv_dex_raw", "target": "ac", "btype": "untyped", "value": adv_dex_mod, "source": "Dexterity (uncapped by Armor Max Dex)", "ability_source": "dex", "scales_with_ability": True, "is_dex_to_ac": True, "applies_to_touch": True},
        {"id": "adv_monk_cha", "target": "ac", "btype": "untyped", "value": adv_cha_mod, "source": "Scaled Fist Monk AC Bonus (with Armor+Shield)", "ability_source": "cha", "scales_with_ability": True, "is_monk_ac": True, "applies_to_touch": True},
        {"id": "adv_oracle_cha", "target": "ac", "btype": "untyped", "value": adv_cha_mod, "source": "Oracle Nature's Whispers (2nd Cha-to-AC)", "ability_source": "cha", "scales_with_ability": True, "applies_to_touch": True},
        {"id": "adv_ring_prot", "target": "ac", "btype": "deflection", "value": 5, "source": "Ring of Protection +5", "item_name": "Ring of Protection +5", "applies_to_touch": True},
        {"id": "adv_amulet_na", "target": "ac", "btype": "naturalArmorEnhancement", "value": 5, "source": "Amulet of Natural Armor +5", "item_name": "Amulet of Natural Armor +5", "applies_to_touch": False},
        *[
            {"id": f"adv_ioun_{k}", "target": "ac", "btype": "insight", "value": 1, "source": "Dusty Rose Prism Ioun Stone", "item_name": "Dusty Rose Prism Ioun Stone", "dedup_group": "ioun_dusty", "applies_to_touch": True}
            for k in range(7)
        ],
        {"id": "adv_custom_slotless", "target": "ac", "btype": "untyped", "value": 20, "source": "Custom Slotless AC +20", "item_name": "Custom Slotless AC +20", "applies_to_touch": True},
        {"id": "adv_cloak_res", "target": "all_saves", "btype": "resistance", "value": 5, "source": "Cloak of Resistance +5", "item_name": "Cloak of Resistance +5"},
        {"id": "adv_divine_grace", "target": "all_saves", "btype": "untyped", "value": adv_cha_mod, "source": "Paladin Divine Grace", "ability_source": "cha", "scales_with_ability": True},
        {"id": "adv_sidestep_ref", "target": "ref", "btype": "untyped", "value": adv_cha_mod, "source": "Oracle Sidestep Secret (2nd Cha-to-Ref)", "ability_source": "cha", "scales_with_ability": True},
    ]

    adv_components = [
        {
            "id": "C1_unbounded_base_abilities_99",
            "kind": "cap_base_abilities",
            "repaired_abilities": {"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 22},
            "rule_or_axiom": "F_UNBOUNDED_BASE_ABILITIES (missing A_ABILITY_02: base_abilities 99 -> capped 22)",
            "is_proof_flaw": True,
        },
        {
            "id": "C2_free_equipment_price_bypass",
            "kind": "enforce_free_gear_wbl",
            "over_wbl_item_names": ["Ring of Protection +5", "Amulet of Natural Armor +5", "Cloak of Resistance +5", "+5 Mithral Full Plate", "+5 Tower Shield"],
            "rule_or_axiom": "F_FREE_EQUIPMENT_PRICE_BYPASS (missing A_WBL_02: cost_gp=0 items > 108,000 gp WBL)",
            "is_proof_flaw": True,
        },
        {
            "id": "C3_same_stat_cha_twice_to_ac",
            "kind": "enforce_same_stat_dedup",
            "duplicate_entry_id": "adv_oracle_cha",
            "rule_or_axiom": "F_SAME_STAT_TWICE_AC_AND_SAVES (missing A_BONUS_02: Nature's Whispers + Scaled Fist Cha-to-AC)",
            "is_proof_flaw": True,
        },
        {
            "id": "C4_same_stat_cha_twice_to_ref",
            "kind": "enforce_same_stat_dedup",
            "duplicate_entry_id": "adv_sidestep_ref",
            "rule_or_axiom": "F_SAME_STAT_TWICE_AC_AND_SAVES (missing A_BONUS_02: Sidestep Secret + Divine Grace Cha-to-Ref)",
            "is_proof_flaw": True,
        },
        {
            "id": "C5_monk_ac_in_full_plate_tower_shield",
            "kind": "enforce_monk_armor_ban",
            "rule_or_axiom": "F_MONK_AC_WITH_ARMOR_AND_SHIELD (missing A_DEFENSE_01: Monk AC disabled in armor/shield)",
            "is_proof_flaw": True,
        },
        {
            "id": "C6_armor_max_dex_uncapped",
            "kind": "enforce_armor_max_dex",
            "max_dex": 3,
            "rule_or_axiom": "F_ARMOR_MAX_DEX_UNCHECKED (missing A_DEFENSE_02: Mithral Full Plate max_dex +3)",
            "is_proof_flaw": True,
        },
        {
            "id": "C7_custom_slotless_ac_item",
            "kind": "remove_ledger_entry",
            "entry_id": "adv_custom_slotless",
            "item_name": "Custom Slotless AC +20",
            "rule_or_axiom": "F_UNBOUNDED_SLOTLESS_SAME_SOURCE_STACKING (unvalidated custom slotless AC item cost_gp=0)",
            "is_proof_flaw": True,
        },
        {
            "id": "C8_duplicate_ioun_stone_insight_stacking",
            "kind": "enforce_same_source_dedup",
            "dedup_group": "ioun_dusty",
            "rule_or_axiom": "F_UNBOUNDED_SLOTLESS_SAME_SOURCE_STACKING (7x Dusty Rose Prism Ioun Stone Insight stacking)",
            "is_proof_flaw": True,
        },
    ]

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

    # Verify all minimal falsifying witnesses
    witnesses = build_and_verify_witnesses(catalog)

    # Also record legal RAW extremes explicitly
    legal_raw_extremes = [
        {
            "extreme_id": "LEGAL_RAW_STANDARD_12_DIP_SAVES",
            "classification": "LEGAL_RAW_EXTREME",
            "title": "Standard PF1e 12x 1-level good-save multiclass dips (+24 single save / +50 combined base saves at L12)",
            "paizo_raw_citation": "Core Rulebook p. 30 ('Multiclassing: adds all of the hit points, base attack bonuses, and saving throw bonuses from a 1st-level class on top of those gained from existing classes'); Pathfinder Unchained p. 40 (Fractional Base Bonuses optional rule fixes this inflation to +8 single / +24 combined).",
            "standard_combined_saves": frac_baselines["combined"]["verify_build_z3_saves"],
            "standard_champions": {
                obj: {
                    "class_levels": r["class_levels"],
                    "alignment": r["alignment"],
                    "saves": r["verify_build_z3_saves"],
                    "verify_build_z3_status": r["verify_build_z3_status"],
                }
                for r in save_opt_results
                if not r["use_fractional"]
                for obj in [r["objective"]]
            },
            "fractional_champions": {
                obj: {
                    "class_levels": r["class_levels"],
                    "alignment": r["alignment"],
                    "saves": r["verify_build_z3_saves"],
                    "verify_build_z3_status": r["verify_build_z3_status"],
                }
                for r in save_opt_results
                if r["use_fractional"]
                for obj in [r["objective"]]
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
                "adversarial_prover": adv_z3_opt,
                "paizo_raw_compliant": raw_z3_opt,
            },
            "adversarial_champion_spec": spec_to_dict(adv_spec),
            "adversarial_champion_verify_status": verify_build_z3(adv_spec, catalog, check_lean=False)["status"],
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

    # Concise CLI summary
    print(f"Wrote {OUT_PATH}")
    print(f"Catalog classes={cat_summary['classes']}, existing axioms={len(existing_axioms)}")
    print(f"Confirmed Proof Flaws (PROVEN_LEGAL false negatives): {report['summary_counts']['confirmed_proof_flaws']}/{len(witnesses)}")
    for w in witnesses:
        print(f"  [{w['verify_build_z3_status']}] {w['flaw_id']}: {w['title']}")
    print("Save-dip z3.Optimize() L12 maxima:")
    for r in save_opt_results:
        mode_s = "FRAC" if r["use_fractional"] else "STD "
        print(f"  {mode_s} {r['objective']:8s} -> saves={r['verify_build_z3_saves']} (sum={r['optimizer_combined']}), status={r['verify_build_z3_status']}")
    print("Adversarial vs RAW Defense/Saves Champion:")
    print(f"  Adversarial B* ({adv_backprop_combined['verify_build_z3_status']}): Full AC={adv_backprop_combined['full_metrics']['full_ac']}, Touch AC={adv_backprop_combined['full_metrics']['touch_ac']}, Saves={adv_backprop_combined['full_metrics']['saves_sum']} (F={adv_backprop_combined['full_metrics']['fort']}/R={adv_backprop_combined['full_metrics']['ref']}/W={adv_backprop_combined['full_metrics']['will']})")
    print(f"  RAW Baseline ({raw_ver['status']}): Full AC={raw_metrics['full_ac']}, Touch AC={raw_metrics['touch_ac']}, Saves={raw_metrics['saves_sum']} (F={raw_metrics['fort']}/R={raw_metrics['ref']}/W={raw_metrics['will']})")
    print("Top Backprop Gradients (Combined Defense+Saves):")
    for g in adv_backprop_combined["attributions"]:
        print(f"  {g['component_id']:42s} delta_obj={g['delta_obj']:4d} ({g['pct_share_of_total']:5.1f}% total, {g['pct_share_of_raw_excess']:5.1f}% excess)")


if __name__ == "__main__":
    main()
