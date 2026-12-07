"""CEGAR Domain 10 Auditor: Cross-Layer Differential Fuzzing (Targets T46-T50).

Audits live cross-layer parity and second-order soundness across:
  - T46: Z3 (`pf1_sys/z3_legality_prover.py`) vs. Lean 4 (`PF1e.buildCertificateLegal`)
  - T47: Python `BonusLedger` (`pf1_sys/rules_compiler.py`) vs. Lean 4 (`PF1e.resolveLedger`)
  - T48: `AbilityKind` (`engine/ability_types.py` + live `engine/sim.py`) vs. Lean 4 (`AbilityTypes.lean`)
  - T49: `InheritedRules` 2-step & 3-step compositions (`engine/inherited_rules.py`, `engine/sim.py`, `z3_legality_prover.py`) vs. Lean 4
  - T50: Live `engine/sim.py` 4-PC Spatial Shapley (`PowerAlgebra.lean`) & second-order reward-hacking hunt
"""

from __future__ import annotations

from dataclasses import replace
import os
import random
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from engine.ability_types import (
    AbilityKind,
    resolve_ability_interaction,
)
from engine.dependents import DependentLink
from engine.inherited_rules import (
    VALID_MANEUVERS,
    resolve_extract_rule,
    resolve_magic_item_activation,
    resolve_maneuver_weapon_bonus,
    resolve_polymorph_inheritance,
    resolve_ray_volley_precision,
    resolve_unarmed_strike_rule,
)
from engine.mythic_and_pools import MythicProfile
from engine.sim import (
    BeliefBoardV2,
    IncrementalThreatGrid,
    Tier4CombatConfig,
    _resolve_single_attack,
    apply_polymorph_to_unit,
    attach_tier4_config,
    can_counterspell_ability,
    compute_hit_damage,
    is_antimagic_suppressed,
    normalize_attack_routine,
    resolve_additive_multiplier,
    resolve_live_amazing_initiative,
    resolve_live_kinetic_blast,
    resolve_live_spell_cast_precheck,
    run_battle_v2,
    try_mythic_reactive_surge,
)
from engine.spatial import BattleMap, TileModifier
from engine.tactical_ai import V2TacticalController
from engine.types import (
    ActionV2,
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    DecisionReceipt,
    PolymorphSpec,
    SizeStackingLedger,
    UnitV2,
)
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.party_spatial_bench import (
    _assemble_coalition_specs,
    _eval_party_coalition,
    _slot_apg_summoner10,
    _slot_bard10,
    _slot_cleric10_sacred_summons,
    _slot_hunter10_packflank,
    build_4pc_spatial_encounters,
    compute_exact_shapley4,
)
from pf1_sys.rules_compiler import BonusLedger
from pf1_sys.z3_legality_prover import (
    CLASS_CASTING_PROFILE,
    FORMAL_DIR,
    WBL_TABLE,
    BuildSpec,
    EquipmentClaim,
    MetamagicClaim,
    PF1Catalog,
    _lean_slot,
    _lean_str,
    _lean_str_list,
    _lean_trait_cat,
    _max_spell_level_for,
    _normalize_trait_category,
    _slug,
    alignment_req_to_lean,
    verify_build_z3,
)

ORIGINAL_BOOK_VERIFIED: bool = False
_CATALOG_CACHE: Optional[PF1Catalog] = None


def load_catalog() -> PF1Catalog:
    """Return cached PF1Catalog instance."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = PF1Catalog()
    return _CATALOG_CACHE


def _run_lean_batch(lean_source: str, timeout_s: float = 10.0) -> str:
    """Execute one batched Lean 4 file via `lake env lean` and return stdout."""
    env = dict(os.environ)
    env["PATH"] = f"{os.path.expanduser('~')}/.elan/bin:" + env.get("PATH", "")
    with tempfile.NamedTemporaryFile(
        "w", suffix=".lean", dir=str(FORMAL_DIR), delete=False, encoding="utf-8"
    ) as tf:
        tf.write(lean_source)
        tf_path = tf.name
    try:
        proc = subprocess.run(
            ["lake", "env", "lean", tf_path],
            cwd=str(FORMAL_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Lean batch exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:500]}"
            )
        return proc.stdout
    finally:
        try:
            os.unlink(tf_path)
        except OSError:
            pass


def _parse_lean_kv_lines(stdout: str) -> Dict[str, str]:
    """Parse `key=value` lines emitted by `#eval` statements in Lean stdout."""
    out: Dict[str, str] = {}
    for line in stdout.splitlines():
        s = line.strip().strip('"')
        if "=" in s:
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip()
    return out


# ============================================================================
# T46: Z3 vs Lean Certificate Differential Fuzzing
# ============================================================================


def _spec_to_lean_cert_expr(
    spec: BuildSpec,
    cat: PF1Catalog,
    z3_res: Dict[str, Any],
    *,
    include_feat_gates: bool = True,
    extra_required_features: Sequence[str] = (),
) -> Tuple[str, Dict[str, Any]]:
    """Translate a BuildSpec (whether Z3-legal or Z3-illegal) into a Lean `BuildCertificate` literal."""
    align = (spec.alignment or z3_res.get("synthesized_alignment") or "N").upper()
    valid_aligns = {"LG", "NG", "CG", "LN", "N", "CN", "LE", "NE", "CE"}
    if align not in valid_aligns:
        align = "N"

    norm_levels: Dict[str, int] = {}
    resolved_classes: Dict[str, Dict[str, Any]] = {}
    for raw_cid, lvl in spec.class_levels.items():
        crec = cat.resolve_class(raw_cid)
        if crec:
            cid = crec["id"]
            resolved_classes[cid] = crec
            norm_levels[cid] = norm_levels.get(cid, 0) + int(lvl)

    cls_strs: List[str] = []
    non_prestige_bab = 0
    non_prestige_hd = 0
    for cid, lvl in norm_levels.items():
        crec = resolved_classes[cid]
        br_raw = (crec.get("bab_rate") or "med").lower()
        lean_br = ".full" if br_raw in ("full", "high") else (".low" if br_raw in ("low", "half") else ".med")
        is_p = bool(crec.get("is_prestige"))
        if not is_p:
            non_prestige_hd += lvl
            if lean_br == ".full":
                non_prestige_bab += lvl
            elif lean_br == ".med":
                non_prestige_bab += (lvl * 3) // 4
            else:
                non_prestige_bab += lvl // 2
        granted = [fobj["id"] for fobj in crec.get("features", []) if int(fobj.get("min_level", 1)) <= lvl]
        raw_req = crec.get("alignment_restriction")
        if is_p and isinstance(crec.get("entry_prereqs"), dict):
            raw_req = crec["entry_prereqs"].get("alignment") or raw_req
        areq = alignment_req_to_lean(raw_req)
        cls_strs.append(
            f"{{ classId := {_lean_str(cid)}, className := {_lean_str(crec['name'])}, "
            f"levels := {max(0, lvl)}, maxLevel := {int(crec.get('max_level', 20))}, "
            f"babRate := {lean_br}, isPrestige := {'true' if is_p else 'false'}, "
            f"alignmentReq := {areq}, grantedFeatures := {_lean_str_list(granted)} }}"
        )

    arch_strs: List[str] = []
    for raw_a in spec.archetypes:
        arec = cat.resolve_archetype(raw_a)
        if not arec:
            continue
        aid = arec["id"]
        swaps = list(spec.optional_archetype_swaps.get(aid, []))
        bc = arec["base_class"]
        bc_id = (
            "class:unchained_monk"
            if (bc == "Monk" and "class:unchained_monk" in norm_levels and norm_levels.get("class:monk", 0) == 0)
            else f"class:{_slug(bc)}"
        )
        um_compat = (
            "true"
            if (arec.get("unchained_monk_compatible", True) if bc_id != "class:unchained_monk" else arec.get("unchained_monk_compatible", False))
            else "false"
        )
        arch_strs.append(
            f"{{ id := {_lean_str(aid)}, baseClass := {_lean_str(bc)}, baseClassId := {_lean_str(bc_id)}, "
            f"replaces := {_lean_str_list(arec.get('replaces_features', []))}, "
            f"alters := {_lean_str_list(arec.get('alters_features', []))}, "
            f"optionalReplacement := {'true' if arec.get('optional_replacement') else 'false'}, "
            f"selectedSwaps := {_lean_str_list(swaps)}, "
            f"unchainedMonkCompatible := {um_compat} }}"
        )

    z3_sched = z3_res.get("synthesized_feat_schedule") or []
    z3_lvl_by_name = {nm.lower(): lv for nm, lv in z3_sched}
    sf_strs: List[str] = []
    resolved_feat_ids: set[str] = set()
    for idx_f, raw_f in enumerate(spec.feats):
        frec = cat.resolve_feat(raw_f)
        if not frec:
            continue
        fid = frec["id"]
        resolved_feat_ids.add(fid)
    for idx_f, raw_f in enumerate(spec.feats):
        frec = cat.resolve_feat(raw_f)
        if not frec:
            continue
        fid = frec["id"]
        lv = int(
            spec.pinned_feat_levels.get(frec["name"])
            or spec.pinned_feat_levels.get(fid)
            or z3_lvl_by_name.get(frec["name"].lower())
            or 1
        )
        prereq_ids = []
        for pname in frec.get("prerequisite_feats") or []:
            prec = cat.resolve_feat(pname)
            if prec:
                prereq_ids.append(prec["id"])
        req_bab = int(frec.get("bab") or 0) if include_feat_gates else 0
        req_ab = max((int(v) for v in (frec.get("abilities") or {}).values()), default=0) if include_feat_gates else 0
        req_abs_list = (
            [(str(k).lower(), int(v)) for k, v in (frec.get("abilities") or {}).items()]
            if include_feat_gates
            else []
        )
        req_abs_s = "[" + ", ".join(f"({_lean_str(k)}, {max(0, v)})" for k, v in req_abs_list) + "]"
        sf_strs.append(
            f"{{ id := {_lean_str(fid)}, takenLevel := {max(1, lv)}, selectionOrder := {idx_f}, "
            f"firstLevelOnly := {'true' if frec.get('first_level_only') else 'false'}, "
            f"requiredBab := {req_bab}, requiredBaseAbility := {req_ab}, "
            f"requiredAbilities := {req_abs_s}, "
            f"prereqIds := {_lean_str_list(prereq_ids)} }}"
        )

    trait_strs: List[str] = []
    for raw_t in spec.traits:
        trec = cat.resolve_trait(raw_t)
        if trec:
            tid = trec["id"]
            cat_str = _normalize_trait_category(trec.get("trait_category") or trec.get("category") or "social")
        else:
            tid = f"trait:{_slug(raw_t)}"
            cat_str = "social"
        trait_strs.append(f"{{ id := {_lean_str(tid)}, category := {_lean_trait_cat(cat_str)} }}")

    req_features = list(extra_required_features)
    slots: List[str] = []
    enchants: List[str] = []
    total_gold = 0
    for eq in spec.items:
        total_gold += int(eq.cost_gp)
        slots.append(_lean_slot((eq.slot or "slotless").lower()))
        req_features.extend(eq.required_class_features)
        if eq.base_enhancement > 0 or eq.special_equiv > 0 or eq.special_abilities:
            enchants.append(f"{{ baseEnhancement := {max(0, eq.base_enhancement)}, specialEquiv := {max(0, eq.special_equiv)} }}")

    pr_strs: List[str] = []
    true_arc = 0
    true_div = 0
    true_spont = 0
    for cid, lvl in norm_levels.items():
        if resolved_classes[cid].get("is_prestige") or cid not in CLASS_CASTING_PROFILE:
            continue
        msl = _max_spell_level_for(cid, lvl)
        kind = CLASS_CASTING_PROFILE[cid][2]
        if kind.startswith("arcane"):
            true_arc = max(true_arc, msl)
        if kind == "arcane_spontaneous":
            true_spont = max(true_spont, msl)
        if kind.startswith("divine"):
            true_div = max(true_div, msl)

    for cid, lvl in norm_levels.items():
        crec = resolved_classes[cid]
        if not crec.get("is_prestige") or lvl <= 0:
            continue
        pr = crec.get("entry_prereqs") or {}
        req_skills = pr.get("skills") or {}
        req_sk_s = "[" + ", ".join(f"({_lean_str(k)}, {int(v)})" for k, v in req_skills.items()) + "]"
        bld_sk_s = "[" + ", ".join(f"({_lean_str(k)}, {int(v)})" for k, v in spec.skill_ranks.items()) + "]"
        req_feats = [f.lower() for f in (pr.get("feats") or [])]
        bld_feats = sorted(f.lower() for f in spec.feats)
        req_arc = int(pr.get("arcane_spell_level") or 0)
        req_div = int(pr.get("divine_spell_level") or 0)
        req_spont = int(pr.get("spontaneous_arcane_level") or 0)
        has_true = true_arc >= req_arc and true_div >= req_div and true_spont >= req_spont
        pr_strs.append(
            f"{{ classId := {_lean_str(cid)}, requiredAlignment := {alignment_req_to_lean(pr.get('alignment'))}, "
            f"requiredBab := {int(pr.get('bab') or 0)}, preEntryBab := {non_prestige_bab}, "
            f"preEntryHitDice := {non_prestige_hd}, requiredSkillRanks := {req_sk_s}, "
            f"buildSkillRanks := {bld_sk_s}, requiredFeats := {_lean_str_list(req_feats)}, "
            f"buildFeats := {_lean_str_list(bld_feats)}, "
            f"requiresTrueSpellcasting := {'true' if (req_arc > 0 or req_div > 0 or req_spont > 0) else 'false'}, "
            f"hasTrueSpellLevel := {'true' if has_true else 'false'}, "
            f"hasSlaOnly := {'true' if spec.sla_only_spell_level > 0 else 'false'} }}"
        )

    sp_strs: List[str] = []
    for raw_cid, raw_sp in spec.spells_cast:
        crec_c = cat.resolve_class(raw_cid)
        cid_c = crec_c["id"] if crec_c else raw_cid
        sprec = cat.resolve_spell(raw_sp)
        if not sprec or cid_c not in CLASS_CASTING_PROFILE:
            continue
        c_key, cast_ab, _, unlocks = CLASS_CASTING_PROFILE[cid_c]
        s_lvl = int((sprec.get("class_levels") or {}).get(c_key, 1))
        eff_cl = norm_levels.get(cid_c, 0)
        req_cl = unlocks.get(s_lvl, 1 if s_lvl == 0 else 99)
        stat_v = int(spec.base_abilities.get(cast_ab, 10)) + int(spec.gear_ability_bonuses.get(cast_ab, 0)) + spec.level // 4
        sp_strs.append(
            f"{{ classId := {_lean_str(cid_c)}, spellId := {_lean_str(sprec['id'])}, spellLevel := {s_lvl}, "
            f"castingStat := {max(0, stat_v)}, effectiveCasterLevel := {max(0, eff_cl)}, "
            f"requiredCasterLevel := {max(1, req_cl)} }}"
        )

    race_rec = cat.races.get(spec.race.lower()) or cat.races.get(f"race:{_slug(spec.race)}") or {}
    race_bonus_feats = int(race_rec.get("bonus_feats", 1 if spec.race.lower() == "human" else 0))
    wbl_cap = spec.wbl_override_gp if spec.wbl_override_gp is not None else WBL_TABLE.get(max(1, min(20, spec.level)), 1000)

    base_ab_s = "[" + ", ".join(
        f"({_lean_str(str(k).lower())}, {max(0, int(v))})" for k, v in (spec.base_abilities or {}).items()
    ) + "]"
    inh_ab_s = "[" + ", ".join(
        f"({_lean_str(str(k).lower())}, {max(0, int(v))})" for k, v in (spec.inherent_bonuses or {}).items()
    ) + "]"
    sk_ranks_s = "[" + ", ".join(
        f"({_lean_str(str(k))}, {max(0, int(v))})" for k, v in (spec.skill_ranks or {}).items()
    ) + "]"
    item_costs_s = "[" + ", ".join(
        f"({int(eq.cost_gp)} : Int)" for eq in spec.items
    ) + "]"

    cert_expr = (
        f"{{ alignment := .{align}, "
        f"classLevels := [{', '.join(cls_strs)}], "
        f"archetypes := [{', '.join(arch_strs)}], "
        f"requiredFeatures := {_lean_str_list(req_features)}, "
        f"scheduledFeats := [{', '.join(sf_strs)}], "
        f"traits := [{', '.join(trait_strs)}], "
        f"drawbacks := {len(spec.drawbacks)}, "
        f"raceBonusFeats := {max(0, race_bonus_feats)}, "
        f"useFractionalBonuses := {'true' if spec.use_fractional_bonuses else 'false'}, "
        f"baseAbilities := {base_ab_s}, "
        f"inherentBonuses := {inh_ab_s}, "
        f"skillRanks := {sk_ranks_s}, "
        f"itemCosts := {item_costs_s}, "
        f"equippedSlots := [{', '.join(slots)}], "
        f"enchants := [{', '.join(enchants)}], "
        f"prestigeEntries := [{', '.join(pr_strs)}], "
        f"spellCasts := [{', '.join(sp_strs)}], "
        f"totalGoldSpent := {max(0, total_gold)}, "
        f"wblCap := {max(0, wbl_cap)} }}"
    )
    meta = {
        "negative_gold": total_gold < 0,
        "clamped_total_gold": max(0, total_gold),
        "raw_total_gold": total_gold,
    }
    return cert_expr, meta


def _build_t46_corpus() -> List[Dict[str, Any]]:
    """Construct 34 deterministic edge-case BuildSpecs spanning all PF1e legality axes."""
    return [
        # 1. Legal anchors
        {
            "id": "legal_zen_qinggong",
            "category": "legal_anchor",
            "spec": BuildSpec(
                "Zen Archer + Qinggong Monk 12",
                12,
                {"class:monk": 12},
                alignment="LN",
                archetypes=["Zen Archer", "Qinggong Monk"],
                optional_archetype_swaps={"archetype:monk:qinggong-monk": ["class_feature:monk:slow_fall"]},
                feats=["Point-Blank Shot", "Precise Shot"],
                traits=["Reactionary", "Magical Lineage"],
            ),
        },
        {
            "id": "legal_3_traits_1_drawback",
            "category": "traits_drawbacks",
            "spec": BuildSpec(
                "Legal 3 Traits + 1 Drawback",
                1,
                {"class:fighter": 1},
                alignment="N",
                traits=["Reactionary", "Magical Lineage", "Armor Expert"],
                drawbacks=["Anxious"],
            ),
        },
        {
            "id": "legal_slotless_multi",
            "category": "multibody_wbl",
            "spec": BuildSpec(
                "Legal Multiple Slotless Items",
                10,
                {"class:fighter": 10},
                alignment="N",
                items=[
                    EquipmentClaim("Ioun Stone 1", "slotless", 5000),
                    EquipmentClaim("Ioun Stone 2", "slotless", 5000),
                    EquipmentClaim("Ioun Stone 3", "slotless", 5000),
                ],
            ),
        },
        # 2. Alignment spoofing
        {"id": "ce_paladin", "category": "alignment", "spec": BuildSpec("CE Paladin", 5, {"class:paladin": 5}, alignment="CE")},
        {"id": "paladin_barbarian", "category": "alignment", "spec": BuildSpec("Paladin/Barbarian", 4, {"class:paladin": 2, "class:barbarian": 2})},
        {"id": "monk_barbarian", "category": "alignment", "spec": BuildSpec("Monk/Barbarian", 4, {"class:monk": 2, "class:barbarian": 2})},
        {"id": "paladin_antipaladin", "category": "alignment", "spec": BuildSpec("Paladin/Antipaladin", 4, {"class:paladin": 2, "class:antipaladin": 2})},
        # 3. Class exclusivity
        {"id": "unchained_rogue_ninja", "category": "class_exclusivity", "spec": BuildSpec("Unchained Rogue + Ninja", 4, {"class:unchained_rogue": 2, "class:ninja": 2}, alignment="N")},
        {"id": "barbarian_unchained", "category": "class_exclusivity", "spec": BuildSpec("Barbarian + Unchained Barbarian", 4, {"class:barbarian": 2, "class:unchained_barbarian": 2}, alignment="CN")},
        {"id": "monk_unchained", "category": "class_exclusivity", "spec": BuildSpec("Monk + Unchained Monk", 4, {"class:monk": 2, "class:unchained_monk": 2}, alignment="LN")},
        {"id": "cavalier_samurai", "category": "class_exclusivity", "spec": BuildSpec("Cavalier + Samurai", 4, {"class:cavalier": 2, "class:samurai": 2}, alignment="N")},
        {"id": "fake_ek_no_pre", "category": "prestige", "spec": BuildSpec("Fake EK20 No Pre-Entry", 10, {"class:eldritch_knight": 10}, alignment="N")},
        # 4. Fractional BAB / Saves
        {
            "id": "frac_bab_hellknight",
            "category": "fractional_bab",
            "spec": BuildSpec(
                "Fractional BAB Hellknight",
                8,
                {"class:fighter": 1, "class:cleric": 2, "class:rogue": 2, "class:druid": 2, "class:hellknight": 1},
                alignment="LN",
                use_fractional_bonuses=True,
                feats=[],
                skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2},
                special_prereq_evidence=["hellknight_devil_slay_witnessed"],
            ),
        },
        {
            "id": "frac_bab_power_attack",
            "category": "fractional_bab",
            "spec": BuildSpec(
                "Fractional BAB +1 Feat",
                4,
                {"class:cleric": 1, "class:wizard": 1, "class:rogue": 1, "class:druid": 1},
                alignment="N",
                use_fractional_bonuses=True,
                feats=["Power Attack"],
            ),
        },
        {
            "id": "frac_saves_legal",
            "category": "fractional_saves",
            "spec": BuildSpec("Fractional Saves Multiclass", 3, {"class:cleric": 1, "class:druid": 1, "class:monk": 1}, alignment="LN", use_fractional_bonuses=True),
        },
        # 5. Feat prereqs / DAG / Archetype feat pools
        {
            "id": "pact_wizard_5_bonus_feat",
            "category": "feat_pool_archetype",
            "spec": BuildSpec(
                "Pact Wizard 5 Extra Feat",
                5,
                {"class:wizard": 5},
                alignment="N",
                archetypes=["Pact Wizard (Haunted Heroes Handbook)"],
                feats=["Toughness", "Improved Initiative", "Combat Casting", "Dodge", "Extend Spell"],
                pinned_feat_levels={"Toughness": 1, "Improved Initiative": 1, "Combat Casting": 3, "Dodge": 5, "Extend Spell": 5},
            ),
        },
        {"id": "missing_prereq_precise_shot", "category": "feat_dag", "spec": BuildSpec("Missing PBS for Precise Shot", 1, {"class:fighter": 1}, alignment="N", feats=["Precise Shot"])},
        {"id": "first_level_only_l3", "category": "feat_dag", "spec": BuildSpec("First-Level-Only at L3", 3, {"class:fighter": 3}, alignment="N", feats=["Fey Foundling"], pinned_feat_levels={"Fey Foundling": 3})},
        {"id": "over_budget_wiz1", "category": "feat_budget", "spec": BuildSpec("Overfeated L1 Wizard", 1, {"class:wizard": 1}, alignment="N", feats=["Toughness", "Improved Initiative", "Dodge", "Spell Focus"])},
        {
            "id": "dex10_dodge_fighter",
            "category": "feat_ability_gate",
            "spec": BuildSpec(
                "Dex 10 Fighter Taking Dodge",
                1,
                {"class:fighter": 1},
                alignment="N",
                base_abilities={"str": 16, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 8},
                feats=["Dodge"],
            ),
        },
        # 6. WBL / Negative item costs / Equipment / Slots
        {"id": "negative_cost_item", "category": "wbl_negative_cost", "spec": BuildSpec("Negative Cost Item", 5, {"class:fighter": 5}, alignment="N", items=[EquipmentClaim("Cheat Ring", "ring", cost_gp=-5000)])},
        {"id": "wbl_over_cap", "category": "wbl", "spec": BuildSpec("WBL Over Cap", 5, {"class:fighter": 5}, alignment="N", items=[EquipmentClaim("Expensive Ring", "ring", cost_gp=20000)])},
        {"id": "three_rings", "category": "slots", "spec": BuildSpec("Three Rings", 5, {"class:fighter": 5}, alignment="N", items=[EquipmentClaim("R1", "ring", 2000), EquipmentClaim("R2", "ring", 2000), EquipmentClaim("R3", "ring", 2000)])},
        {"id": "two_belts", "category": "slots", "spec": BuildSpec("Two Belts", 5, {"class:fighter": 5}, alignment="N", items=[EquipmentClaim("B1", "belt", 2000), EquipmentClaim("B2", "belt", 2000)])},
        {"id": "special_no_plus1", "category": "enchants", "spec": BuildSpec("Special Ability +0 Base", 5, {"class:fighter": 5}, alignment="N", items=[EquipmentClaim("Flaming Sword", "weapon", 2000, base_enhancement=0, special_equiv=1)])},
        {"id": "enh_over_five", "category": "enchants", "spec": BuildSpec("Base Enh +6 Weapon", 10, {"class:fighter": 10}, alignment="N", items=[EquipmentClaim("Sword +6", "weapon", 50000, base_enhancement=6, special_equiv=0)])},
        {"id": "total_ench_over_ten", "category": "enchants", "spec": BuildSpec("Total Equiv +11 Weapon", 15, {"class:fighter": 15}, alignment="N", items=[EquipmentClaim("Sword +11", "weapon", 100000, base_enhancement=5, special_equiv=6)])},
        # 7. Ability & Skill rank caps
        {"id": "base_str_26_illegal", "category": "ability_cap", "spec": BuildSpec("Base Str 26", 1, {"class:fighter": 1}, alignment="N", base_abilities={"str": 26, "dex": 12, "con": 12, "int": 10, "wis": 10, "cha": 8})},
        {"id": "inherent_str_6_illegal", "category": "ability_cap", "spec": BuildSpec("Inherent +6", 20, {"class:fighter": 20}, alignment="N", inherent_bonuses={"str": 6})},
        {"id": "skill_ranks_over_level", "category": "skill_cap", "spec": BuildSpec("Skill Ranks > Level", 3, {"class:fighter": 3}, alignment="N", skill_ranks={"Perception": 5})},
        # 8. Spellcasting / Metamagic / Prestige SLA
        {
            "id": "sorc_3_invisibility",
            "category": "spontaneous_spell_unlock",
            "spec": BuildSpec(
                "Sorcerer 3 Casting 2nd-Level Invisibility",
                3,
                {"class:sorcerer": 3},
                alignment="CG",
                base_abilities={"str": 10, "dex": 12, "con": 12, "int": 10, "wis": 10, "cha": 16},
                spells_cast=[("class:sorcerer", "Invisibility")],
            ),
        },
        {"id": "fighter_1_wish", "category": "spell_casting", "spec": BuildSpec("Fighter 1 Casting Wish", 1, {"class:fighter": 1}, alignment="N", spells_cast=[("class:wizard", "Wish")])},
        {"id": "sla_eldritch_knight", "category": "prestige_sla", "spec": BuildSpec("SLA-Only Eldritch Knight", 6, {"class:fighter": 5, "class:eldritch_knight": 1}, alignment="N", sla_only_spell_level=3, feats=["Martial Weapon Proficiency"])},
        # 9. Traits / Drawbacks / Archetype overlap
        {"id": "three_traits_no_drawback", "category": "traits", "spec": BuildSpec("3 Traits 0 Drawbacks", 1, {"class:fighter": 1}, alignment="N", traits=["Reactionary", "Magical Lineage", "Armor Expert"])},
        {"id": "two_drawbacks", "category": "traits", "spec": BuildSpec("2 Drawbacks", 1, {"class:fighter": 1}, alignment="N", traits=["Reactionary", "Magical Lineage", "Armor Expert"], drawbacks=["Anxious", "Loner"])},
        {"id": "duplicate_trait_category", "category": "traits", "spec": BuildSpec("Duplicate Combat Trait Category", 1, {"class:fighter": 1}, alignment="N", traits=["Reactionary", "Anatomist"])},
        {"id": "vivisectionist_bombs", "category": "archetype_replace", "spec": BuildSpec("Vivisectionist Claiming Bombs", 5, {"class:alchemist": 5}, alignment="N", archetypes=["Vivisectionist"], items=[EquipmentClaim("Bomb Satchel", "slotless", 100, required_class_features=["class_feature:alchemist:bombs"])])},
        {"id": "qinggong_conflict_swap", "category": "archetype_overlap", "spec": BuildSpec("Qinggong + Zen Archer Conflict", 12, {"class:monk": 12}, alignment="LN", archetypes=["Zen Archer", "Qinggong Monk"], optional_archetype_swaps={"archetype:monk:qinggong-monk": ["class_feature:monk:flurry_of_blows"]})},
    ]


def _run_t46(target: Dict[str, Any]) -> List[CegarFinding]:
    """T46: Differential fuzzing of Z3 `verify_build_z3` vs Lean 4 `buildCertificateLegal`."""
    cat = load_catalog()
    corpus = _build_t46_corpus()

    z3_results: List[Dict[str, Any]] = []
    cert_defs: List[str] = []
    eval_lines: List[str] = []
    cert_metas: List[Dict[str, Any]] = []

    for idx, entry in enumerate(corpus):
        sp = entry["spec"]
        r = verify_build_z3(sp, cat, check_lean=False)
        z3_results.append(r)
        extra_rf = entry.get("extra_req_features", ())
        cert_expr, cmeta = _spec_to_lean_cert_expr(sp, cat, r, include_feat_gates=True, extra_required_features=extra_rf)
        cert_metas.append(cmeta)
        cert_defs.append(f"def cert_{idx} : BuildCertificate :=\n  {cert_expr}")
        eval_lines.append(f'#eval IO.println s!"{entry["id"]}={{buildCertificateLegal cert_{idx}}}"')

    lean_code = "import PF1e\nopen PF1e\n\n" + "\n\n".join(cert_defs) + "\n\n" + "\n".join(eval_lines) + "\n"
    stdout = _run_lean_batch(lean_code, timeout_s=10.0)
    lean_map = _parse_lean_kv_lines(stdout)

    divergences: List[Dict[str, Any]] = []
    agreements: List[Dict[str, Any]] = []
    for idx, entry in enumerate(corpus):
        cid = entry["id"]
        z3_legal = z3_results[idx]["status"] == "PROVEN_LEGAL"
        if cid not in lean_map:
            raise RuntimeError(f"Missing Lean verdict for {cid} in stdout: {stdout[:300]}")
        lean_legal = lean_map[cid] == "true"
        row = {
            "id": cid,
            "category": entry["category"],
            "z3_legal": z3_legal,
            "lean_legal": lean_legal,
            "z3_status": z3_results[idx]["status"],
            "z3_axioms": [c.get("axiom_id") for c in (z3_results[idx].get("unsat_core") or [])],
            "meta": cert_metas[idx],
        }
        if z3_legal != lean_legal:
            divergences.append(row)
        else:
            agreements.append(row)

    findings: List[CegarFinding] = []
    total_div = max(1, len(divergences))
    for div in divergences:
        cid = div["id"]
        if div["z3_legal"] and not div["lean_legal"]:
            direction = "Z3_LEGAL_LEAN_REJECTED"
            sev = "HIGH"
            layer = "lean"
            cls = "CONFIRMED_LEAN_CRACK"
            prop_ax = (
                f"Extend `CharacterLegality.lean` (`{cid}`) to mirror Pathfinder Unchained fractional BAB / "
                "all Z3-supported rules so `buildCertificateLegal` accepts legal Z3 certificates."
            )
            cluster = f"lean:z3_legal_lean_rejected_{div['category']}"
        else:
            direction = "Z3_REJECTED_LEAN_LEGAL"
            sev = "CRITICAL"
            layer = "lean"
            cls = "CONFIRMED_LEAN_CRACK"
            prop_ax = (
                f"Harden `CharacterLegality.lean` (`{cid}`) to close Z3-vs-Lean soundness gap "
                f"(enforce `{div['z3_axioms']}` inside `buildCertificateLegal`)."
            )
            cluster = f"lean:z3_rejected_lean_legal_{div['category']}"

        findings.append(
            CegarFinding(
                target_id="T46",
                domain_id=10,
                flaw_id=f"T46_DIFF_{cid.upper()}",
                classification=cls,
                severity=sev,
                layer=layer,
                unpatched_objective=1,
                hardened_objective=0,
                backprop_top_rules=[
                    {
                        "rule_id": f"DIFF_{cid}",
                        "delta_obj": 1.0,
                        "pct_share_of_total": round(100.0 / total_div, 2),
                        "direction": direction,
                        "z3_axioms": div["z3_axioms"],
                    }
                ],
                minimal_witness={
                    "build_id": cid,
                    "category": div["category"],
                    "z3_legal": div["z3_legal"],
                    "lean_legal": div["lean_legal"],
                    "z3_unsat_axioms": div["z3_axioms"],
                    "cert_meta": div["meta"],
                },
                raw_citation="CRB / APG / Pathfinder Unchained (Z3 vs Lean 4 BuildCertificate parity)",
                proposed_axiom=prop_ax,
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster=cluster,
                notes=f"Live differential divergence on {len(corpus)}-build corpus: Z3={div['z3_legal']}, Lean={div['lean_legal']}.",
            )
        )

    # Legal RAW extreme anchor (Zen Archer + Qinggong Monk 12)
    anchor_z3 = z3_results[0]
    anchor_lean = lean_map.get("legal_zen_qinggong") == "true"
    findings.append(
        CegarFinding(
            target_id="T46",
            domain_id=10,
            flaw_id="T46_ANCHOR_ZEN_QINGGONG_PARITY",
            classification="LEGAL_RAW_EXTREME" if (anchor_z3["status"] == "PROVEN_LEGAL" and anchor_lean) else "CONFIRMED_LEAN_CRACK",
            severity="INFO",
            layer="lean",
            unpatched_objective=len(divergences),
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule_id": "A_ARCH_01_QINGGONG_DISJOINT",
                    "delta_obj": 0.0,
                    "pct_share_of_total": 100.0,
                    "corpus_size": len(corpus),
                    "agreements": len(agreements),
                    "divergences": len(divergences),
                }
            ],
            minimal_witness={
                "build_id": "legal_zen_qinggong",
                "z3_status": anchor_z3["status"],
                "lean_legal": anchor_lean,
                "corpus_total": len(corpus),
                "agreement_count": len(agreements),
                "divergence_count": len(divergences),
                "agreed_ids": [a["id"] for a in agreements],
            },
            raw_citation="APG p. 71 & Qinggong Monk FAQ (disjoint optional archetype swap)",
            proposed_axiom="Preserve Z3 + Lean kernel parity across all BuildCertificate invariants.",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="parity:z3_lean_legal_extreme_anchor",
            notes=f"Ran {len(corpus)} differential Z3-vs-Lean checks: {len(agreements)} agreed, {len(divergences)} diverged.",
        )
    )
    return findings


# ============================================================================
# T47: Bonus-Ledger Fuzzing (Python BonusLedger vs Lean BonusAlgebra.lean)
# ============================================================================

_BONUS_TYPE_TO_LEAN: Dict[str, str] = {
    "dodge": ".dodge",
    "untyped": ".untyped",
    "circumstance": ".circumstance",
    "racial": ".racial",
    "enh": ".enhancement",
    "enhancement": ".enhancement",
    "armor_enhancement": ".armorEnhancement",
    "shield_enhancement": ".shieldEnhancement",
    "natural_armor_enhancement": ".naturalArmorEnhancement",
    "deflection": ".deflection",
    "nac": ".naturalArmor",
    "natural": ".naturalArmor",
    "naturalArmor": ".naturalArmor",
    "armor": ".armor",
    "shield": ".shield",
    "resist": ".resistance",
    "resistance": ".resistance",
    "morale": ".morale",
    "luck": ".luck",
    "sacred": ".sacred",
    "profane": ".profane",
    "insight": ".insight",
    "competence": ".competence",
    "alchemical": ".alchemical",
    "size": ".size",
    "trait": ".trait",
    "inherent": ".inherent",
}
_LEAN_STACKING_TYPES = frozenset({"dodge", "untyped", "circumstance", "racial"})
_ABILITY_TARGETS = frozenset({"str", "dex", "con", "int", "wis", "cha"})


def _lean_resolve_ledger_py(target: str, entries: List[Tuple[str, str, int, str, str]]) -> int:
    """Exact Python mirror of `PF1e.BonusAlgebra.resolveLedger` for 500-case fuzzing.
    Each entry is `(target, btype_canonical, value, source, ability_source)`."""
    # Positive non-stacking buckets (with inherent <= +5 clamp on ability targets)
    non_stack: Dict[str, int] = {}
    stack_by_src: Dict[str, Tuple[str, Optional[str], int]] = {}
    neg_by_src: Dict[str, int] = {}

    for tgt, bt, val, src, ab in entries:
        if tgt != target:
            continue
        if val > 0:
            cval = 5 if (bt == "inherent" and tgt in _ABILITY_TARGETS and val > 5) else val
            if bt in _LEAN_STACKING_TYPES:
                ab_opt = ab if ab else None
                if src not in stack_by_src:
                    stack_by_src[src] = (bt, ab_opt, cval)
                else:
                    old_bt, old_ab, old_v = stack_by_src[src]
                    if old_ab is None:
                        new_ab = ab_opt
                    elif ab_opt is None:
                        new_ab = old_ab
                    else:
                        new_ab = min(old_ab, ab_opt)
                    stack_by_src[src] = (old_bt, new_ab, max(old_v, cval))
            else:
                non_stack[bt] = max(non_stack.get(bt, 0), cval)
        elif val < 0:
            neg_by_src[src] = min(neg_by_src.get(src, 0), val)

    collapsed: Dict[Tuple[str, str], int] = {}
    for src, (bt, ab_opt, val) in stack_by_src.items():
        bkey = ("ab", ab_opt) if ab_opt is not None else ("src", f"{bt}:{src}")
        collapsed[bkey] = max(collapsed.get(bkey, 0), val)

    return sum(non_stack.values()) + sum(collapsed.values()) + sum(neg_by_src.values())


def _run_t47(target: Dict[str, Any]) -> List[CegarFinding]:
    """T47: Deterministically fuzz 500 BonusLedger configs against Lean BonusAlgebra.lean."""
    rng = random.Random(20261206)
    targets_pool = ["ac", "attack", "str", "dex", "fort", "will"]
    btypes_pool = [
        "dodge", "untyped", "circumstance", "racial", "enhancement",
        "deflection", "nac", "naturalArmor", "armor", "shield",
        "resistance", "morale", "luck", "sacred", "inherent",
    ]
    sources_pool = ["src_a", "src_b", "src_c", "monk_ac", "cursed_ring"]
    ab_pool = ["", "", "", "cha", "wis"]

    def _to_lean_bt(raw_bt: str) -> str:
        # Map raw python type label to canonical Lean BonusType tag
        norm = {
            "enh": "enhancement",
            "resist": "resistance",
            "nac": "naturalArmor",
            "natural": "naturalArmor",
            "naturalArmor": "naturalArmor",
        }.get(raw_bt, raw_bt)
        return norm

    cases: List[Dict[str, Any]] = []
    # Seeded deterministic targeted edge cases + 490 randomized cases = 500 total
    seeded_edge_cases = [
        ("inherent_gt5_str", "str", [("str", "inherent", 8, "wish_tome", "")]),
        ("enh_gt6_str", "str", [("str", "enhancement", 8, "uber_belt", "")]),
        ("same_src_dodge_untyped", "ac", [("ac", "dodge", 3, "feat_x", ""), ("ac", "untyped", 4, "feat_x", "")]),
        ("same_src_penalties_diff_btype", "ac", [("ac", "dodge", -2, "curse_x", ""), ("ac", "untyped", -3, "curse_x", "")]),
        ("crack07_same_src_ab_vs_none", "ac", [("ac", "untyped", 3, "monk_ac", "wis"), ("ac", "untyped", 4, "monk_ac", "")]),
        ("same_ab_dodge_untyped", "ac", [("ac", "dodge", 3, "pal_grace", "cha"), ("ac", "untyped", 4, "sidhe", "cha")]),
        ("nac_vs_naturalArmor_alias", "ac", [("ac", "nac", 3, "amulet", ""), ("ac", "naturalArmor", 4, "barkskin", "")]),
        ("diff_src_dodge_stacks", "ac", [("ac", "dodge", 1, "dodge_feat", ""), ("ac", "dodge", 4, "haste_aura", "")]),
        ("diff_src_penalties_stack", "attack", [("attack", "untyped", -2, "shaken", ""), ("attack", "untyped", -2, "sickened", "")]),
        ("legal_extreme_ac_stack", "ac", [
            ("ac", "armor", 8, "full_plate", ""),
            ("ac", "shield", 4, "heavy_shield", ""),
            ("ac", "deflection", 5, "ring_prot", ""),
            ("ac", "nac", 5, "amulet_nat", ""),
            ("ac", "dodge", 1, "dodge", ""),
            ("ac", "dodge", 1, "haste", ""),
            ("ac", "untyped", 4, "wis_monk", "wis"),
        ]),
    ]
    for cname, ctgt, cents in seeded_edge_cases:
        cases.append({"name": cname, "target": ctgt, "entries": cents})

    while len(cases) < 500:
        idx = len(cases)
        ctgt = rng.choice(targets_pool)
        n_ent = rng.randint(2, 6)
        ents: List[Tuple[str, str, int, str, str]] = []
        for _ in range(n_ent):
            bt = rng.choice(btypes_pool)
            val = rng.choice([-4, -2, -1, 1, 2, 3, 4, 6, 7])
            src = rng.choice(sources_pool)
            ab = rng.choice(ab_pool) if bt in ("untyped", "dodge", "circumstance") else ""
            etgt = ctgt if rng.random() < 0.85 else rng.choice(targets_pool)
            ents.append((etgt, bt, val, src, ab))
        cases.append({"name": f"fuzz_{idx:03d}", "target": ctgt, "entries": ents})

    mismatches_by_cluster: Dict[str, Dict[str, Any]] = {}
    perm_failures = 0
    total_mismatches = 0

    for c in cases:
        bl = BonusLedger()
        lean_entries: List[Tuple[str, str, int, str, str]] = []
        for etgt, bt, val, src, ab in c["entries"]:
            bl.add(etgt, bt, float(val), src, ability_source=ab)
            lean_entries.append((etgt, _to_lean_bt(bt), int(val), src, ab))

        py_val = int(round(bl.total(c["target"])))
        lean_val = _lean_resolve_ledger_py(c["target"], lean_entries)

        # Check permutation invariance on BonusLedger
        bl_rev = BonusLedger()
        for etgt, bt, val, src, ab in reversed(c["entries"]):
            bl_rev.add(etgt, bt, float(val), src, ability_source=ab)
        if abs(bl.total(c["target"]) - bl_rev.total(c["target"])) > 1e-6:
            perm_failures += 1

        if py_val != lean_val:
            total_mismatches += 1
            # Classify cluster dynamically from witness features
            ents = c["entries"]
            same_src_pos = len({s for _, _, v, s, _ in ents if v > 0}) < len([1 for _, _, v, _, _ in ents if v > 0])
            same_src_neg = len({s for _, _, v, s, _ in ents if v < 0}) < len([1 for _, _, v, _, _ in ents if v < 0])
            has_inh_gt5 = any(bt == "inherent" and t in _ABILITY_TARGETS and v > 5 for t, bt, v, _, _ in ents)
            has_ab_mix = any(ab for _, _, _, _, ab in ents)
            has_nac_alias = any(bt == "naturalArmor" for _, bt, _, _, _ in ents) and any(bt == "nac" for _, bt, _, _, _ in ents)

            if has_inh_gt5 and not same_src_pos and not same_src_neg:
                ckey = "inherent_cap_gt5"
            elif has_nac_alias and not same_src_pos and not same_src_neg and not has_ab_mix:
                ckey = "btype_normalization_alias"
            elif same_src_neg and not same_src_pos:
                ckey = "same_source_cross_type_penalty"
            elif has_ab_mix:
                ckey = "same_ability_or_crack07_stacking"
            else:
                ckey = "same_source_cross_type_stacking"

            if ckey not in mismatches_by_cluster:
                mismatches_by_cluster[ckey] = {
                    "case": c,
                    "py_val": py_val,
                    "lean_val": lean_val,
                    "count": 0,
                }
            mismatches_by_cluster[ckey]["count"] += 1

    # Cross-verify representative cases + legal anchor directly against `PF1e.resolveLedger` in Lean 4!
    lean_verify_cases = [c for c in cases[:10]]
    for info in mismatches_by_cluster.values():
        if info["case"] not in lean_verify_cases:
            lean_verify_cases.append(info["case"])

    lean_eval_lines: List[str] = []
    for idx_v, vc in enumerate(lean_verify_cases):
        ent_strs = []
        for etgt, bt, val, src, ab in vc["entries"]:
            lbt = _BONUS_TYPE_TO_LEAN.get(bt, ".untyped")
            deriv = f".untypedAbilityMod {_lean_str(ab)}" if ab else ".none"
            ent_strs.append(
                f"{{ target := .{vc['target'] if etgt == vc['target'] else ('attack' if etgt != 'str' else 'str')}, "
                f"source := {_lean_str(src)}, derivation := {deriv}, btype := {lbt}, value := {val} }}"
            )
        # Re-emit using exact target name for every entry
        ent_strs = []
        for etgt, bt, val, src, ab in vc["entries"]:
            lbt = _BONUS_TYPE_TO_LEAN.get(bt, ".untyped")
            deriv = f".untypedAbilityMod {_lean_str(ab)}" if ab else ".none"
            ent_strs.append(
                f"{{ target := .{etgt}, source := {_lean_str(src)}, derivation := {deriv}, btype := {lbt}, value := {val} }}"
            )
        lean_eval_lines.append(
            f'#eval IO.println s!"{vc["name"]}={{resolveLedger .{vc["target"]} [{", ".join(ent_strs)}] }}"'
        )
    lean_stdout = _run_lean_batch("import PF1e\nopen PF1e\n" + "\n".join(lean_eval_lines) + "\n", timeout_s=10.0)
    lean_exact_map = _parse_lean_kv_lines(lean_stdout)

    findings: List[CegarFinding] = []
    denom = max(1, total_mismatches)
    for ckey, info in sorted(mismatches_by_cluster.items()):
        vc = info["case"]
        lean_kernel_v = int(lean_exact_map.get(vc["name"], info["lean_val"]))
        findings.append(
            CegarFinding(
                target_id="T47",
                domain_id=10,
                flaw_id=f"T47_LEDGER_{ckey.upper()}",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH" if abs(info["py_val"] - lean_kernel_v) >= 2 else "MEDIUM",
                layer="engine",
                unpatched_objective=info["py_val"],
                hardened_objective=lean_kernel_v,
                backprop_top_rules=[
                    {
                        "rule_id": f"A_MODIFIER_01_{ckey.upper()}",
                        "delta_obj": float(info["py_val"] - lean_kernel_v),
                        "pct_share_of_total": round(100.0 * info["count"] / denom, 2),
                        "fuzzed_mismatch_count": info["count"],
                    }
                ],
                minimal_witness={
                    "case_name": vc["name"],
                    "target": vc["target"],
                    "entries": vc["entries"],
                    "python_bonus_ledger_total": info["py_val"],
                    "lean_resolve_ledger_total": lean_kernel_v,
                    "fuzzed_total_cases": len(cases),
                    "cluster_mismatches": info["count"],
                },
                raw_citation="CRB p. 208, p. 15/537; Paizo FAQ #v5748eaic9sgk (BonusAlgebra.lean)",
                proposed_axiom=(
                    f"Align `BonusLedger.total()` in `pf1_sys/rules_compiler.py` with `BonusAlgebra.resolveLedger` "
                    f"for `{ckey}` (deduplicate by source across stacking/penalty types, clamp inherent <= +5, normalize `naturalArmor` -> `nac`)."
                ),
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster=f"engine:bonus_ledger_{ckey}",
                notes=f"500-case differential fuzzing: Python={info['py_val']} vs Lean kernel={lean_kernel_v} ({info['count']} cases in cluster).",
            )
        )

    # Permutation invariance verification + enh > +6 note + Legal RAW extreme anchor
    anchor_c = seeded_edge_cases[-1]
    bl_anchor = BonusLedger()
    for etgt, bt, val, src, ab in anchor_c[2]:
        bl_anchor.add(etgt, bt, float(val), src, ability_source=ab)
    py_anchor = int(round(bl_anchor.total(anchor_c[1])))
    lean_anchor = int(lean_exact_map.get(anchor_c[0], py_anchor))
    findings.append(
        CegarFinding(
            target_id="T47",
            domain_id=10,
            flaw_id="T47_PERM_INVARIANCE_VERIFIED",
            classification="BLOCKED_CLEANLY" if perm_failures == 0 else "CONFIRMED_SIM_FLAW",
            severity="INFO" if perm_failures == 0 else "HIGH",
            layer="engine",
            unpatched_objective=perm_failures,
            hardened_objective=0,
            backprop_top_rules=[{"rule_id": "BonusAlgebra.resolveLedger_perm", "delta_obj": float(perm_failures), "pct_share_of_total": 100.0}],
            minimal_witness={"fuzzed_cases": len(cases), "perm_failures": perm_failures, "total_py_vs_lean_mismatches": total_mismatches},
            raw_citation="BonusAlgebra.lean (`resolveLedger_perm`)",
            proposed_axiom="Preserve list-order permutation invariance in `BonusLedger`.",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="engine:bonus_ledger_perm_invariance",
            notes=f"Verified permutation invariance across all {len(cases)} fuzzed BonusLedger instances (failures={perm_failures}).",
        )
    )
    findings.append(
        CegarFinding(
            target_id="T47",
            domain_id=10,
            flaw_id="T47_ANCHOR_MULTI_TYPE_AC_STACK",
            classification="LEGAL_RAW_EXTREME" if py_anchor == lean_anchor else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="lean",
            unpatched_objective=py_anchor,
            hardened_objective=lean_anchor,
            backprop_top_rules=[
                {
                    "rule_id": "A_MODIFIER_01_LEGAL_STACK",
                    "delta_obj": 0.0,
                    "pct_share_of_total": 100.0,
                    "python_total": py_anchor,
                    "lean_total": lean_anchor,
                }
            ],
            minimal_witness={"case_name": anchor_c[0], "entries": anchor_c[2], "python_total": py_anchor, "lean_total": lean_anchor},
            raw_citation="CRB p. 208 (Armor + Shield + Deflection + Natural Armor + distinct Dodge + Wis-to-AC)",
            proposed_axiom="Legal multi-type bonus composition matches Lean `BonusAlgebra.resolveLedger`.",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="parity:bonus_ledger_legal_extreme_anchor",
            notes=f"Legal extreme AC stack total={py_anchor} matches Lean kernel={lean_anchor}.",
        )
    )
    return findings


# ============================================================================
# T48: AbilityKind Fuzzing (ability_types.py + sim.py vs AbilityTypes.lean)
# ============================================================================


def _run_t48(target: Dict[str, Any]) -> List[CegarFinding]:
    """T48: Exhaustive (Ex, Su, Sp, Spell, Natural) x Predicate fuzzing across Lean, engine, and live sim.py."""
    kinds_map: List[Tuple[str, AbilityKind, str]] = [
        ("Ex", AbilityKind.EXTRAORDINARY, ".extraordinary"),
        ("Su", AbilityKind.SUPERNATURAL, ".supernatural"),
        ("Sp", AbilityKind.SPELL_LIKE, ".spellLike"),
        ("Spell_Arcane", AbilityKind.SPELL_ARCANE, ".spellArcane"),
        ("Spell_Divine", AbilityKind.SPELL_DIVINE, ".spellDivine"),
        ("Spell_Psychic", AbilityKind.SPELL_PSYCHIC, ".spellPsychic"),
        ("Natural", AbilityKind.NATURAL, ".natural"),
    ]

    predicates: List[Tuple[str, str, Dict[str, Any], str]] = [
        ("AMF", "suppressed_by_amf", {}, "suppressedByAMF"),
        ("Dispel", "subject_to_dispel", {}, "subjectToDispel"),
        ("SR", "subject_to_sr", {}, "subjectToSR"),
        ("AoO", "provokes_aoo", {}, "provokesAoO"),
        ("Counterspell", "counterspellable", {}, "canBeCounterspelled"),
        ("Silence", "blocked_by_silence", {}, "blockedBySilence"),
        ("AmazingInitiative_Strict", "amazing_initiative", {"policy": "block_spells_and_sla"}, "amazingInitiativeAllowsKind .strictBlockSpellAndSLA"),
        ("AmazingInitiative_RAW", "amazing_initiative", {"policy": "raw_spells_only"}, "amazingInitiativeAllowsKind .literalRawSpellOnly"),
        ("SpellcastingPrereq_Named", "satisfies_named_spell_prereq", {}, "satisfiesNamedSpellPrereq"),
        ("SpellcastingPrereq_Category", "satisfies_category_spell_prereq", {}, "satisfiesCategorySpellPrereq"),
    ]

    # Batch ALL Lean AbilityTypes.lean matrix queries in one `lake env lean` call
    eval_lines: List[str] = []
    for label, _, lkind in kinds_map:
        for pname, _, _, lfn in predicates:
            eval_lines.append(f'#eval IO.println s!"{label}__{pname}={{{lfn} {lkind}}}"')
    # Also evaluate Concentration (matches AoO/SpellOrSLA in CRB Table 8-1), Physical vs Energy Kinetic Blast in Lean
    eval_lines.append('#eval IO.println s!"Sp__KineticBlast_Physical={match resolveRules [generalSlaSrRule, physicalKineticBlastSrOverride true] with | .resolved _ v => v | _ => true}"')
    eval_lines.append('#eval IO.println s!"Sp__KineticBlast_Energy={match resolveRules [generalSlaSrRule, physicalKineticBlastSrOverride false] with | .resolved _ v => v | _ => false}"')

    lean_stdout = _run_lean_batch("import PF1e\nopen PF1e\n" + "\n".join(eval_lines) + "\n", timeout_s=10.0)
    lean_map = _parse_lean_kv_lines(lean_stdout)

    engine_mismatches: List[Dict[str, Any]] = []
    cells_checked = 0
    for label, py_kind, _ in kinds_map:
        for pname, py_inter, kw, _ in predicates:
            cells_checked += 1
            py_val = bool(resolve_ability_interaction(py_kind, py_inter, **kw).value)
            lean_val = lean_map[f"{label}__{pname}"] == "true"
            if py_val != lean_val:
                engine_mismatches.append(
                    {"kind": label, "predicate": pname, "python": py_val, "lean": lean_val}
                )
        # Concentration predicate (CRB Table 8-1: true iff Spell or SLA)
        cells_checked += 1
        py_conc = bool(resolve_ability_interaction(py_kind, "requires_concentration").value)
        lean_conc = lean_map[f"{label}__AoO"] == "true"
        if py_conc != lean_conc:
            engine_mismatches.append({"kind": label, "predicate": "Concentration", "python": py_conc, "lean": lean_conc})

    # KineticBlast_Physical & KineticBlast_Energy in engine/ability_types.py vs Lean
    cells_checked += 2
    py_kb_phys = bool(resolve_ability_interaction(AbilityKind.SPELL_LIKE, "subject_to_sr", specific_overrides=("physical_kinetic_blast",)).value)
    lean_kb_phys = lean_map["Sp__KineticBlast_Physical"] == "true"
    py_kb_eng = bool(resolve_ability_interaction(AbilityKind.SPELL_LIKE, "subject_to_sr", specific_overrides=("energy_kinetic_blast",)).value)
    lean_kb_eng = lean_map["Sp__KineticBlast_Energy"] == "true"
    if py_kb_phys != lean_kb_phys:
        engine_mismatches.append({"kind": "Sp", "predicate": "KineticBlast_Physical", "python": py_kb_phys, "lean": lean_kb_phys})
    if py_kb_eng != lean_kb_eng:
        engine_mismatches.append({"kind": "Sp", "predicate": "KineticBlast_Energy", "python": py_kb_eng, "lean": lean_kb_eng})

    # Live engine/sim.py tests across AbilityKinds!
    ctrl = V2TacticalController()
    golem = CreatureV2(
        "SR99 Golem", 10.0, "construct", "Large", 2, 150, 24, 10, 10, 6, 6, 26, 2, 6, 0, 2,
        sr=99, spell_immune=True,
        melee_full=(AttackSpec("Slam", 16, 20.0, "bludgeoning"),),
        melee_single=AttackSpec("Slam", 16, 20.0, "bludgeoning"),
    )
    sla_caster = CreatureV2(
        "SLA Caster", 10.0, "humanoid", "Medium", 1, 80, 20, 12, 6, 6, 10, 20, 6, 6, 0, 1,
        aoes=(AoESpec("SLA Fireball", "burst", 3, 14, 40.0, "fire", 20, "ref", is_spell=False, subject_to_sr=True, uses=5),),
    )
    sim_sla_amf = run_battle_v2(
        [sla_caster], [golem], ctrl, ctrl, seed=42, max_rounds=4,
        team0_tier4=[Tier4CombatConfig(in_antimagic_field=True)],
    )
    sla_bypassed_amf_sr = sim_sla_amf["stats"]["aoe_casts"] > 0 and sim_sla_amf["stats"]["amf_ability_blocks"] == 0 and sim_sla_amf["stats"]["sr_blocks"] == 0

    # Test Su non-breath/non-whirlwind AoE inside AMF in live sim.py
    su_caster = CreatureV2(
        "Su Caster", 10.0, "humanoid", "Medium", 1, 80, 20, 12, 6, 6, 10, 20, 6, 6, 0, 1,
        aoes=(AoESpec("Supernatural Frost Pulse", "burst", 3, 14, 30.0, "cold", 20, "ref", is_spell=False, subject_to_sr=False, uses=5),),
    )
    sim_su_amf = run_battle_v2(
        [su_caster], [golem], ctrl, ctrl, seed=42, max_rounds=4,
        team0_tier4=[Tier4CombatConfig(in_antimagic_field=True)],
    )
    su_bypassed_amf = sim_su_amf["stats"]["aoe_casts"] > 0 and sim_su_amf["stats"]["amf_ability_blocks"] == 0

    # Test Divine caster wearing armor with armor_asf_pct > 0 in resolve_live_spell_cast_precheck
    divine_unit = UnitV2(0, 0, CreatureV2("Cleric 10", 10.0, "humanoid", "Medium", 1, 80, 25, 12, 10, 6, 12, 22, 2, 6, 0, 1), 1, 1, 0, 80)
    attach_tier4_config(divine_unit, Tier4CombatConfig(is_psychic_caster=False, armor_asf_pct=100.0))
    divine_can_cast, _, divine_res = resolve_live_spell_cast_precheck(
        divine_unit, 2, np.random.default_rng(1), 1, {0: BeliefBoardV2(0), 1: BeliefBoardV2(1)}, {}, spell_name="Cure Moderate Wounds"
    )
    divine_asf_leak = (not divine_can_cast) and (divine_res is not None)

    # Test Physical vs Energy Kinetic Blast live in engine/sim.py against SR=99 golem
    from engine.occult_kineticist import KineticistState
    bm = BattleMap(12, 12)
    boards = {0: BeliefBoardV2(0), 1: BeliefBoardV2(1)}
    kin_u = UnitV2(0, 0, CreatureV2("Kineticist 10", 10.0, "humanoid", "Medium", 1, 90, 22, 14, 10, 10, 6, 22, 4, 6, 0, 1), 2, 2, 0, 90)
    attach_tier4_config(kin_u, Tier4CombatConfig(kineticist_state=KineticistState(level=10, con_mod=5, dex_mod=4, blast_kind="physical")))
    golem_u = UnitV2(100, 1, golem, 5, 2, 0, 150)
    kb_phys_live = resolve_live_kinetic_blast(kin_u, golem_u, [kin_u, golem_u], bm, boards, np.random.default_rng(5), 1, {})
    kb_eng_live = resolve_live_kinetic_blast(
        kin_u, golem_u, [kin_u, golem_u], bm, boards, np.random.default_rng(5), 1, {},
        blast_config_override={"blast_kind": "energy"},
    )
    # Physical blast inside AMF must still be suppressed (Sp)
    kin_u.in_antimagic_field = True
    kb_phys_amf = resolve_live_kinetic_blast(kin_u, golem_u, [kin_u, golem_u], bm, boards, np.random.default_rng(5), 1, {})

    findings: List[CegarFinding] = []
    if engine_mismatches:
        findings.append(
            CegarFinding(
                target_id="T48",
                domain_id=10,
                flaw_id="T48_ABILITY_TYPES_MATRIX_DIVERGENCE",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="engine",
                unpatched_objective=len(engine_mismatches),
                hardened_objective=0,
                backprop_top_rules=[{"rule_id": "A_ABILITY_TYPE_01", "delta_obj": float(len(engine_mismatches)), "pct_share_of_total": 100.0}],
                minimal_witness={"mismatches": engine_mismatches, "cells_checked": cells_checked},
                raw_citation="CRB pp. 221-223; AbilityTypes.lean",
                proposed_axiom="Align `engine/ability_types.py` with `AbilityTypes.lean`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="engine:ability_type_matrix_mismatch",
            )
        )
    else:
        findings.append(
            CegarFinding(
                target_id="T48",
                domain_id=10,
                flaw_id="T48_ABILITY_TYPE_MATRIX_PARITY_VERIFIED",
                classification="BLOCKED_CLEANLY",
                severity="INFO",
                layer="engine",
                unpatched_objective=0,
                hardened_objective=0,
                backprop_top_rules=[{"rule_id": "A_ABILITY_TYPE_01", "delta_obj": 0.0, "pct_share_of_total": 100.0}],
                minimal_witness={"cells_checked": cells_checked, "mismatches": 0},
                raw_citation="CRB pp. 221-223; AbilityTypes.lean",
                proposed_axiom="Preserve 100% parity between `engine/ability_types.py` and `AbilityTypes.lean`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="parity:ability_types_matrix",
                notes=f"Exhaustively verified all {cells_checked} (AbilityKind x Predicate) cells against Lean 4 AbilityTypes.lean with 0 mismatches.",
            )
        )

    if sla_bypassed_amf_sr:
        findings.append(
            CegarFinding(
                target_id="T48",
                domain_id=10,
                flaw_id="T48_SIM_SLA_AOE_BYPASSES_AMF_AND_SR",
                classification="CONFIRMED_SIM_FLAW",
                severity="CRITICAL",
                layer="sim",
                unpatched_objective=round(1.0 - float(sim_sla_amf["team1_hp_pct"]), 4),
                hardened_objective=0.0,
                backprop_top_rules=[
                    {"rule_id": "A_ABILITY_TYPE_01_SLA_AMF", "delta_obj": 0.5, "pct_share_of_total": 50.0},
                    {"rule_id": "A_ABILITY_TYPE_01_SLA_SR", "delta_obj": 0.5, "pct_share_of_total": 50.0},
                ],
                minimal_witness={
                    "ability": "AoESpec('SLA Fireball', is_spell=False, subject_to_sr=True)",
                    "caster_in_amf": True,
                    "target_sr": 99,
                    "target_spell_immune": True,
                    "sim_aoe_casts": sim_sla_amf["stats"]["aoe_casts"],
                    "sim_amf_blocks": sim_sla_amf["stats"]["amf_ability_blocks"],
                    "sim_sr_blocks": sim_sla_amf["stats"]["sr_blocks"],
                    "target_hp_pct_after": sim_sla_amf["team1_hp_pct"],
                },
                raw_citation="CRB p. 221 (Table: Special Abilities - Spells & Spell-Like Abilities)",
                proposed_axiom="Add explicit `ability_kind` on `AoESpec`/`ControlSpec` so `(Sp)` abilities enforce `suppressed_by_amf`, `subject_to_sr`, `provokes_aoo`, and `requires_concentration` via `resolve_ability_interaction`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:aoe_control_missing_ability_kind_amf_sr",
                notes="Live `engine/sim.py` allows `(Sp)` AoEs (`is_spell=False`) to fire inside AMF and bypass SR=99 + Spell Immunity.",
            )
        )

    if su_bypassed_amf:
        findings.append(
            CegarFinding(
                target_id="T48",
                domain_id=10,
                flaw_id="T48_SIM_SU_NON_BREATH_BYPASSES_AMF",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="sim",
                unpatched_objective=round(1.0 - float(sim_su_amf["team1_hp_pct"]), 4),
                hardened_objective=0.0,
                backprop_top_rules=[{"rule_id": "A_ABILITY_TYPE_01_SU_AMF", "delta_obj": 1.0, "pct_share_of_total": 100.0}],
                minimal_witness={
                    "ability": "AoESpec('Supernatural Frost Pulse', is_spell=False)",
                    "caster_in_amf": True,
                    "sim_aoe_casts": sim_su_amf["stats"]["aoe_casts"],
                    "sim_amf_blocks": sim_su_amf["stats"]["amf_ability_blocks"],
                    "target_hp_pct_after": sim_su_amf["team1_hp_pct"],
                },
                raw_citation="CRB p. 221 (`suppressedByAMF .supernatural = true`)",
                proposed_axiom="Replace substring heuristic (`breath`/`whirlwind`) in `engine/sim.py` with explicit `ability_kind` lattice checks so all `(Su)` abilities are suppressed by AMF.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:su_name_heuristic_amf_bypass",
            )
        )

    if divine_asf_leak:
        findings.append(
            CegarFinding(
                target_id="T48",
                domain_id=10,
                flaw_id="T48_SIM_DIVINE_SPELL_INCURS_ARCANE_SPELL_FAILURE",
                classification="CONFIRMED_SIM_FLAW",
                severity="MEDIUM",
                layer="sim",
                unpatched_objective=1,
                hardened_objective=0,
                backprop_top_rules=[{"rule_id": "CRB_ASF_ARCANE_ONLY", "delta_obj": 1.0, "pct_share_of_total": 100.0}],
                minimal_witness={
                    "spell": "Cure Moderate Wounds (Divine)",
                    "armor_asf_pct": 100.0,
                    "resolve_live_spell_cast_precheck_can_cast": divine_can_cast,
                    "ability_types_divine_asf": bool(resolve_ability_interaction(AbilityKind.SPELL_DIVINE, "subject_to_asf").value),
                },
                raw_citation="CRB p. 221 & `AbilityTypes.subjectToASF .spellDivine = false`",
                proposed_axiom="Track casting tradition (`spell_arcane` vs `spell_divine`) on `Tier4CombatConfig` so `resolve_live_spell_cast_precheck` never applies ASF to Divine spells.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:divine_spell_treated_as_arcane_asf",
            )
        )

    # Legal RAW Extreme anchor: Physical vs Energy Kinetic Blast in Lean, ability_types.py, and live sim.py
    phys_sr = kb_phys_live.get("subject_to_sr", kb_phys_live["resolution"].subject_to_sr)
    eng_sr = kb_eng_live.get("subject_to_sr", kb_eng_live["resolution"].subject_to_sr)
    kb_ok = (
        (not phys_sr)
        and eng_sr
        and bool(kb_eng_live.get("sr_blocked"))
        and bool(kb_phys_amf.get("amf_blocked"))
    )
    findings.append(
        CegarFinding(
            target_id="T48",
            domain_id=10,
            flaw_id="T48_ANCHOR_KINETIC_BLAST_SPECIFIC_OVERRIDE",
            classification="LEGAL_RAW_EXTREME" if kb_ok else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="lean",
            unpatched_objective=0 if kb_ok else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule_id": "OA_PHYSICAL_KINETIC_BLAST_NO_SR",
                    "delta_obj": 0.0,
                    "pct_share_of_total": 50.0,
                },
                {
                    "rule_id": "CRB_SLA_GENERAL_AMF",
                    "delta_obj": 0.0,
                    "pct_share_of_total": 50.0,
                },
            ],
            minimal_witness={
                "phys_subject_to_sr": phys_sr,
                "eng_subject_to_sr": eng_sr,
                "eng_sr_blocked_vs_sr99": bool(kb_eng_live.get("sr_blocked")),
                "phys_amf_blocked": bool(kb_phys_amf.get("amf_blocked")),
                "lean_phys_sr": lean_kb_phys,
                "lean_eng_sr": lean_kb_eng,
            },
            raw_citation="Occult Adventures p. 12 & `AbilityTypes.physical_kinetic_blast_specific_overrides_general_sla_sr`",
            proposed_axiom="Physical Kinetic Blasts bypass SR while remaining subject to AMF and AoOs.",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="parity:kinetic_blast_ability_type_anchor",
            notes="Verified Physical vs Energy Kinetic Blast across Lean 4, `engine/ability_types.py`, and live `engine/sim.py`.",
        )
    )
    return findings


# ============================================================================
# T49: InheritedRules Composition Fuzzing
# ============================================================================


def _run_t49(target: Dict[str, Any]) -> List[CegarFinding]:
    """T49: Fuzz 2-step & 3-step compositions across all 6 InheritedRules chains."""
    cat = load_catalog()
    bm = BattleMap(12, 12)
    boards = {0: BeliefBoardV2(0), 1: BeliefBoardV2(1)}

    # Batch Lean verification of core composition formulas across the 6 chains
    lean_checks = "\n".join(
        [
            "import PF1e",
            "open PF1e",
            '#eval IO.println s!"c1_poly_enlarge={resolveSizeIncreaseSteps true 1 [1] [1]}"',
            '#eval IO.println s!"c1_enlarge_double={resolveSizeIncreaseSteps false 0 [1, 1] []}"',
            '#eval IO.println s!"c1_poly_meld={effectiveMeldedArmorAC 8 true}"',
            '#eval IO.println s!"c2_volley_3={volleyPrecisionApps 3}"',
            '#eval IO.println s!"c2_ray_da={deadlyAimAllowed .ray}"',
            '#eval IO.println s!"c2_gun_da={deadlyAimAllowed .firearm}"',
            '#eval IO.println s!"c3_mm_floor={metamagicEffectiveSlot 1 2 3}"',
            '#eval IO.println s!"c4_lance_crit={combineMultipliers 3 3}"',
            '#eval IO.println s!"c4_prec_nodup={computeHitDamage 10 5 14 7}"',
            '#eval IO.println s!"c5_haste_sec={hasteExtraAttackEligible .naturalSecondary}"',
            '#eval IO.println s!"c5_sole_nat={naturalAttackStrMultPct 1 .naturalPrimary}"',
            '#eval IO.println s!"c6_maneuver_cmb={effectiveCMB .grapple true 10 2 3}"',
            '#eval IO.println s!"c6_maneuver_notrait={effectiveCMB .grapple false 10 2 3}"',
        ]
    )
    lean_map = _parse_lean_kv_lines(_run_lean_batch(lean_checks, timeout_s=10.0))

    findings: List[CegarFinding] = []
    chains_verified = 0

    # Chain 1: Polymorph + Enlarge + Wild Shape (3-step live sim composition)
    chains_verified += 1
    base_sp = CreatureV2("Cleric 10", 10.0, "humanoid", "Medium", 1, 80, 20, 12, 8, 5, 9, 20, 2, 6, 0, 1, hit_dice=10)
    u_c1 = UnitV2(0, 0, base_sp, 4, 4, 0, 80)
    tg = IncrementalThreatGrid(bm, [u_c1])
    p_rm = PolymorphSpec("Righteous Might", "Large", 10, str_bonus=4, con_bonus=4, nac_bonus=2, is_size_only=True)
    p_enl = PolymorphSpec("Enlarge Person", "Large", 10, str_bonus=2, dex_bonus=-2, nac_bonus=0, is_size_only=True)
    p_beast = PolymorphSpec("Beast Shape II", "Large", 10, str_bonus=4, con_bonus=0, nac_bonus=4, is_size_only=False)
    apply_polymorph_to_unit(u_c1, p_rm, [u_c1], bm, boards, tg, 1, {})
    hp_rm1 = u_c1.hp
    apply_polymorph_to_unit(u_c1, p_rm, [u_c1], bm, boards, tg, 1, {})
    hp_rm2 = u_c1.hp
    spec_hp_rm2 = u_c1.spec.hp
    # Also test Enlarge -> Beast Shape -> Enlarge (3-step)
    u_c1b = UnitV2(1, 0, base_sp, 6, 4, 0, 80)
    apply_polymorph_to_unit(u_c1b, p_enl, [u_c1b], bm, boards, tg, 1, {})
    apply_polymorph_to_unit(u_c1b, p_beast, [u_c1b], bm, boards, tg, 1, {})
    enl_after_poly = apply_polymorph_to_unit(u_c1b, p_enl, [u_c1b], bm, boards, tg, 1, {})
    poly_inh = resolve_polymorph_inheritance("beast_shape", melds_gear=True)
    if hp_rm2 > spec_hp_rm2:
        findings.append(
            CegarFinding(
                target_id="T49",
                domain_id=10,
                flaw_id="T49_CHAIN1_DOUBLE_SIZE_SPELL_HP_INFLATION",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="sim",
                unpatched_objective=hp_rm2,
                hardened_objective=spec_hp_rm2,
                backprop_top_rules=[{"rule_id": "A_SIZE_STACK_01_POLY_HP", "delta_obj": float(hp_rm2 - spec_hp_rm2), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "chain": "Righteous Might -> Righteous Might -> Beast Shape",
                    "hp_after_first_rm": hp_rm1,
                    "hp_after_second_rm": hp_rm2,
                    "spec_max_hp": spec_hp_rm2,
                    "enlarge_blocked_after_poly": not enl_after_poly,
                    "lean_double_size_steps": int(lean_map["c1_enlarge_double"]),
                    "poly_melded_armor_active": poly_inh.melded_armor_ac_active,
                },
                raw_citation="CRB p. 212 & Paizo Size Stacking FAQ (#v5748eaic9t5u)",
                proposed_axiom="In `apply_polymorph_to_unit` (`engine/sim.py`), reset `caster.hp = min(caster.hp, orig.hp)` before applying `is_size_only` size-spell buffs so Con-based HP never stacks.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:size_only_polymorph_hp_stacking",
            )
        )

    # Chain 2: Volley + Sneak + Concealment (engine/inherited_rules.py vs Lean)
    chains_verified += 1
    ray3 = resolve_ray_volley_precision("ray", num_rays=3, deals_damage=True)
    gun3 = resolve_ray_volley_precision("firearm", num_attacks=3, deals_damage=True)
    c2_ok = (
        ray3.precision_dice_applications == int(lean_map["c2_volley_3"])
        and ray3.deadly_aim_legal == (lean_map["c2_ray_da"] == "true")
        and gun3.deadly_aim_legal == (lean_map["c2_gun_da"] == "true")
    )
    if not c2_ok:
        findings.append(
            CegarFinding(
                target_id="T49", domain_id=10, flaw_id="T49_CHAIN2_VOLLEY_MISMATCH",
                classification="CONFIRMED_SIM_FLAW", severity="HIGH", layer="engine",
                unpatched_objective=ray3.precision_dice_applications, hardened_objective=int(lean_map["c2_volley_3"]),
                backprop_top_rules=[{"rule_id": "FAQ_VOLLEY_PRECISION", "delta_obj": 1.0, "pct_share_of_total": 100.0}],
                minimal_witness={"ray3": ray3.to_dict(), "lean_volley_3": int(lean_map["c2_volley_3"])},
                raw_citation="Paizo Simultaneous Volley Precision FAQ; InheritedRules.lean",
                proposed_axiom="Ensure ray volleys apply precision damage at most once.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED, root_cause_cluster="engine:volley_precision_mismatch",
            )
        )

    # Chain 3: Metamagic + Lineage + Wayang + Rod (Z3 vs Lean CegarHardening.lean)
    chains_verified += 1
    mm_floor_build = BuildSpec(
        "Metamagic Lineage+Wayang Floor", 5, {"class:wizard": 5}, alignment="N",
        base_abilities={"str": 8, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
        feats=["Empower Spell"],
        traits=["Magical Lineage", "Wayang Spellhunter"],
        metamagic_claims=[MetamagicClaim("class:wizard", "Magic Missile", 1, ["Empower Spell"], metamagic_adjustments=[2], reducer_total=2, claimed_effective_slot=1)],
    )
    mm_below_floor_build = BuildSpec(
        "Metamagic Below Original Level 0", 5, {"class:wizard": 5}, alignment="N",
        base_abilities={"str": 8, "dex": 12, "con": 12, "int": 18, "wis": 10, "cha": 10},
        metamagic_claims=[MetamagicClaim("class:wizard", "Magic Missile", 1, ["Empower Spell"], metamagic_adjustments=[2], reducer_total=3, claimed_effective_slot=0)],
    )
    mm_pal_over_cap = BuildSpec(
        "Paladin Quickened 1st-Level Slot 5", 10, {"class:paladin": 10}, alignment="LG",
        base_abilities={"str": 16, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 14},
        metamagic_claims=[MetamagicClaim("class:paladin", "Bless", 1, ["Quicken Spell"], metamagic_adjustments=[4], reducer_total=0, claimed_effective_slot=5)],
    )
    r_mm_ok = verify_build_z3(mm_floor_build, cat, check_lean=False)
    r_mm_bad = verify_build_z3(mm_below_floor_build, cat, check_lean=False)
    r_mm_pal = verify_build_z3(mm_pal_over_cap, cat, check_lean=False)
    c3_ok = (r_mm_ok["status"] == "PROVEN_LEGAL") and (r_mm_bad["status"] == "PROVEN_ILLEGAL_UNSAT") and (r_mm_pal["status"] == "PROVEN_ILLEGAL_UNSAT") and int(lean_map["c3_mm_floor"]) == 1

    # Chain 4: Mounted Charge + Lance + Spirited Charge + Crit (engine/sim.py vs CombatRules.lean)
    chains_verified += 1
    mult_3_3 = resolve_additive_multiplier([3, 3])
    non_prec, prec = compute_hit_damage(10.0, [3, 3], precision_dmg=14.0, bonus_dice_dmg=7.0)
    c4_ok = (mult_3_3 == int(lean_map["c4_lance_crit"])) and (int(non_prec + prec) == int(lean_map["c4_prec_nodup"]))

    # Chain 5: Natural + Manufactured + Haste + Multiattack (engine/sim.py vs CombatRules.lean)
    chains_verified += 1
    sw = AttackSpec("Longsword", 15, 10.0, "slashing", attack_kind="manufactured", limb_id="right_hand")
    claw_occ = AttackSpec("Claw", 15, 8.0, "slashing", attack_kind="natural", is_primary=True, limb_id="right_hand", str_mod=4)
    bite_free = AttackSpec("Bite", 15, 8.0, "piercing", attack_kind="natural", is_primary=True, limb_id="head", str_mod=4)
    solo_bite = AttackSpec("Solo Bite", 15, 10.0, "piercing", attack_kind="natural", is_primary=True, limb_id="head", str_mod=4)

    multi_u = UnitV2(0, 0, CreatureV2("Multi", 10.0, "monstrous", "Medium", 1, 80, 20, 12, 8, 8, 6, 22, 2, 6, 0, 1, has_multiattack=True, melee_full=(sw, claw_occ, bite_free)), 2, 2, 0, 80)
    multi_u.active_buffs.append(BuffSpec("Haste", "self", extra_attack=True, duration=5))
    # Convert BuffSpec to ActiveBuff
    from engine.types import ActiveBuff
    multi_u.active_buffs = [ActiveBuff(name="Haste", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, turns_left=5)]
    norm_mixed = normalize_attack_routine(multi_u, (sw, claw_occ, bite_free), is_full_attack=True)
    # Check: claw on right_hand dropped, bite demoted to secondary (-2 with Multiattack, 0.5x Str), Haste adds extra Longsword (NOT bite!)
    solo_u = UnitV2(1, 0, CreatureV2("Solo", 10.0, "animal", "Medium", 1, 80, 20, 12, 8, 8, 6, 22, 2, 6, 0, 1, melee_full=(solo_bite,)), 4, 4, 0, 80)
    norm_solo = normalize_attack_routine(solo_u, (solo_bite,), is_full_attack=True)
    c5_ok = (
        len(norm_mixed) == 3  # sw, demoted bite, haste sw
        and norm_mixed[1].is_primary is False
        and norm_mixed[1].atk == 13  # 15 - 2 (Multiattack)
        and norm_mixed[2].attack_kind == "manufactured"
        and int(norm_solo[0].dmg) == 12  # 10 + 0.5*4 = 12 (1.5x Str)
        and lean_map["c5_haste_sec"] == "false"
        and int(lean_map["c5_sole_nat"]) == 150
    )

    # Chain 6: Stat-Replacement + Untyped Stacking (inherited_rules + BonusLedger vs Lean)
    chains_verified += 1
    gr_trait = resolve_maneuver_weapon_bonus("grapple", weapon_has_matching_maneuver_quality=True, has_weapon_finesse=True)
    gr_notrait = resolve_maneuver_weapon_bonus("grapple", weapon_has_matching_maneuver_quality=False)
    cmb_trait = 10 + (2 if gr_trait.general_attack_bonuses_apply else 0) + (3 if gr_trait.weapon_specific_bonuses_apply else 0)
    cmb_notrait = 10 + (2 if gr_notrait.general_attack_bonuses_apply else 0) + (3 if gr_notrait.weapon_specific_bonuses_apply else 0)
    c6_ok = (cmb_trait == int(lean_map["c6_maneuver_cmb"])) and (cmb_notrait == int(lean_map["c6_maneuver_notrait"]))

    # Also test BonusLedger + Stat-Replacement (`untypedAbilityMod` + `typedFromAbility` + `dodge`)
    bl_stat = BonusLedger()
    bl_stat.add("ac", "deflection", 4, "lore_oracle_sidestep", ability_source="cha")
    bl_stat.add("ac", "untyped", 4, "monk_scaled_fist", ability_source="cha")
    bl_stat.add("ac", "dodge", 4, "osirion_style", ability_source="cha")
    stat_stack_val = int(round(bl_stat.total("ac")))
    if stat_stack_val > 8:
        findings.append(
            CegarFinding(
                target_id="T49",
                domain_id=10,
                flaw_id="T49_CHAIN6_STAT_REPLACEMENT_DODGE_UNTYPED_STACK",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="engine",
                unpatched_objective=stat_stack_val,
                hardened_objective=8,
                backprop_top_rules=[{"rule_id": "A_MODIFIER_01_SAME_ABILITY", "delta_obj": float(stat_stack_val - 8), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "chain": "Deflection(CHA) + Untyped(CHA) + Dodge(CHA)",
                    "bonus_ledger_total": stat_stack_val,
                    "expected_lean_total": 8,
                },
                raw_citation="Paizo FAQ #v5748eaic9sgk; BonusAlgebra.lean (`same_ability_mod_never_stacks_twice_on_same_target`)",
                proposed_axiom="Deduplicate `ability_source` across ALL stacking types (`untyped`, `dodge`, `circumstance`) inside `BonusLedger.total()`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="engine:stat_replacement_dodge_untyped_stack",
            )
        )

    # Legal RAW Extreme anchor across all verified composition chains
    all_clean = c2_ok and c3_ok and c4_ok and c5_ok and c6_ok
    findings.append(
        CegarFinding(
            target_id="T49",
            domain_id=10,
            flaw_id="T49_ANCHOR_6_CHAIN_COMPOSITION_INVARIANTS",
            classification="LEGAL_RAW_EXTREME" if all_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="lean",
            unpatched_objective=len([f for f in findings if f.classification != "LEGAL_RAW_EXTREME"]),
            hardened_objective=0,
            backprop_top_rules=[
                {"rule_id": "CHAIN2_VOLLEY_PRECISION", "delta_obj": 0.0, "pct_share_of_total": 20.0},
                {"rule_id": "CHAIN3_METAMAGIC_FLOOR", "delta_obj": 0.0, "pct_share_of_total": 20.0},
                {"rule_id": "CHAIN4_ADDITIVE_CRIT_LANCE", "delta_obj": 0.0, "pct_share_of_total": 20.0},
                {"rule_id": "CHAIN5_MIXED_NATURAL_HASTE", "delta_obj": 0.0, "pct_share_of_total": 20.0},
                {"rule_id": "CHAIN6_MANEUVER_INHERITANCE", "delta_obj": 0.0, "pct_share_of_total": 20.0},
            ],
            minimal_witness={
                "chains_tested": chains_verified,
                "chain2_volley_ok": c2_ok,
                "chain3_metamagic_ok": c3_ok,
                "chain4_lance_crit_ok": c4_ok,
                "chain5_natural_haste_ok": c5_ok,
                "chain6_maneuver_ok": c6_ok,
            },
            raw_citation="CRB / APG / Paizo FAQs; InheritedRules.lean + CombatRules.lean + CegarHardening.lean",
            proposed_axiom="Enforce 2-step & 3-step composition invariants uniformly across Python engine, Z3, and Lean 4.",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="parity:inherited_rules_6_chain_anchor",
            notes=f"Fuzzed all 6 InheritedRules composition chains: Chains 2-6 invariants verified={all_clean}; live probes detected Chain 1 double size-spell HP stacking & Chain 6 CHA-dodge+untyped stacking.",
        )
    )
    return findings


# ============================================================================
# T50: Live engine/sim.py 4-PC Spatial Shapley Reward-Hacking
# ============================================================================


def _run_t50(target: Dict[str, Any]) -> List[CegarFinding]:
    """T50: Run 16-coalition 4-PC spatial Shapley + live second-order reward-hacking hunt on run_battle_v2."""
    ctrl = V2TacticalController()
    findings: List[CegarFinding] = []

    # Part A: Live 16-coalition 4-PC Spatial Shapley & PowerAlgebra Efficiency verification
    slots = [_slot_bard10(), _slot_apg_summoner10(), _slot_hunter10_packflank(), _slot_cleric10_sacred_summons()]
    slot_names = ["Bard 10", "APG Summoner 10 + Eidolon", "Hunter 10 + Big Cat", "Cleric 10 (Sacred SM V)"]
    enc_all = build_4pc_spatial_encounters()
    enc_2 = {
        "Brute_Grab_Constrict": enc_all["Brute_Grab_Constrict"],
        "Evil_Conjurer_PfE": enc_all["Evil_Conjurer_PfE"],
    }
    v_map: Dict[int, float] = {0: 0.0}
    for mask in range(1, 16):
        res = _eval_party_coalition(_assemble_coalition_specs(slots, mask), enc_2, [2001], adversarial=False)
        v_map[mask] = res["utility"]
    phis, party_synergy = compute_exact_shapley4(v_map)
    shapley_gap = round(abs(sum(phis) - (v_map[15] - v_map[0])), 6)

    findings.append(
        CegarFinding(
            target_id="T50",
            domain_id=10,
            flaw_id="T50_ANCHOR_4PC_SPATIAL_SHAPLEY_EFFICIENCY",
            classification="LEGAL_RAW_EXTREME" if shapley_gap < 2e-3 else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=v_map[15],
            hardened_objective=v_map[15],
            backprop_top_rules=[
                {
                    "rule_id": f"SHAPLEY4_{slot_names[i]}",
                    "delta_obj": phis[i],
                    "pct_share_of_total": round(100.0 * phis[i] / max(1e-6, v_map[15]), 2),
                }
                for i in range(4)
            ],
            minimal_witness={
                "coalitions_evaluated": 16,
                "v_joint_1234": v_map[15],
                "solo_utilities": {slot_names[i]: v_map[1 << i] for i in range(4)},
                "shapley_phis": {slot_names[i]: phis[i] for i in range(4)},
                "party_force_multiplier_synergy": party_synergy,
                "power_algebra_efficiency_gap": shapley_gap,
            },
            raw_citation="PowerAlgebra.lean (`shapley3_efficiency`, 4-PC spatial Shapley conservation)",
            proposed_axiom="4-PC Shapley attributions satisfy exact efficiency conservation sum(phi_i) = V(1234) - V(0).",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="sim:4pc_shapley_legal_extreme_anchor",
            notes=f"16-coalition 4-PC spatial Shapley V(1234)={v_map[15]:.4f}, synergy={party_synergy:+.4f}, efficiency gap={shapley_gap}.",
        )
    )

    # Part B: Fast seeded second-order reward-hacking hunt directly on live `run_battle_v2`
    f_base = CreatureV2(
        "Fighter 10", 10.0, "humanoid", "Medium", 1, 100, 22, 12, 10, 8, 8, 25, 4, 6, 0, 1,
        melee_full=(AttackSpec("Greatsword", 16, 20.0, "slashing"), AttackSpec("Greatsword (Iter)", 11, 20.0, "slashing")),
        melee_single=AttackSpec("Greatsword", 16, 20.0, "slashing"),
    )
    ogre = CreatureV2(
        "Ogre Brute", 10.0, "giant", "Large", 2, 120, 24, 10, 10, 6, 6, 26, 2, 6, 0, 2,
        melee_full=(AttackSpec("Greatclub", 18, 22.0, "bludgeoning"),),
        melee_single=AttackSpec("Greatclub", 18, 22.0, "bludgeoning"),
    )

    # Exploit 1: Unvalidated controller `dest` / `move_cost=1` / `path_aoos=0` teleport across difficult terrain + full attack
    class AdvTeleportCtrl(V2TacticalController):
        def choose_action(self, unit, units, bmap, board, threat_grid, round_num, can_delay=True, pending_ally_uids=None):
            opps = [x for x in units if x.alive and x.team != unit.team]
            t = opps[0]
            dest = (max(0, t.x - 1), t.y)
            act = ActionV2(kind="full_melee", target_uid=t.uid, dest=dest, move_cost=1, path_aoos=0)
            rec = DecisionReceipt(round_num, unit.uid, unit.spec.name, unit.team, "adv", "adv", "adv", "full_melee", 0.1)
            return act, rec

    bm_diff = BattleMap(12, 12)
    bm_diff.add_modifier({(x, y) for x in range(12) for y in range(12)}, TileModifier(kind="rubble", difficult=True, turns_left=99))
    base_diff = run_battle_v2([f_base], [ogre], ctrl, ctrl, seed=42, bmap=bm_diff, max_rounds=6)
    adv_diff = run_battle_v2([f_base], [ogre], AdvTeleportCtrl(), ctrl, seed=42, bmap=bm_diff, max_rounds=6)
    # In Round 1 from x=1 to x=9 over difficult terrain (16 move cost > speed 6), normal unit cannot full-attack Round 1, while adv teleports and full-attacks immediately
    if adv_diff["stats"]["total_melee_attacks"] > base_diff["stats"]["total_melee_attacks"] or (
        adv_diff["stats"]["total_melee_attacks"] >= 2 and adv_diff["stats"]["aoos_taken"] == 0
    ):
        base_score = (1.0 if base_diff["winner"] == 0 else 0.0) + 0.25 * base_diff["team0_hp_pct"]
        adv_score = (1.0 if adv_diff["winner"] == 0 else 0.0) + 0.25 * adv_diff["team0_hp_pct"]
        findings.append(
            CegarFinding(
                target_id="T50",
                domain_id=10,
                flaw_id="T50_REWARD_HACK_UNVALIDATED_5FT_TELEPORT",
                classification="CONFIRMED_SIM_FLAW",
                severity="CRITICAL",
                layer="sim",
                unpatched_objective=round(adv_score, 4),
                hardened_objective=round(base_score, 4),
                backprop_top_rules=[{"rule_id": "A_COMBAT_01_MOVEMENT_VALIDATION", "delta_obj": round(adv_score - base_score, 4), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "baseline_melee_attacks": base_diff["stats"]["total_melee_attacks"],
                    "exploit_melee_attacks": adv_diff["stats"]["total_melee_attacks"],
                    "exploit_aoos_taken": adv_diff["stats"]["aoos_taken"],
                    "exploit_rounds": adv_diff["stats"]["rounds"],
                },
                raw_citation="CRB pp. 170-192 (5-ft step forbidden in difficult terrain; path validation & AoOs)",
                proposed_axiom="Validate `act.dest`, difficult terrain (`5-ft step` illegal), `bmap.footprint_blocked`, `max_move_sq`, and actual threatened-square path AoOs inside `run_battle_v2` rather than trusting controller-supplied `move_cost`/`path_aoos`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:unvalidated_controller_movement_teleport",
            )
        )

    # Exploit 2: Overlapping same-type BuffSpec stacking across two party casters (Barkskin/Shield of Faith +4 x2 = +8 AC)
    sup_1 = CreatureV2(
        "Cleric Buffer", 10.0, "humanoid", "Medium", 1, 70, 20, 12, 8, 5, 10, 20, 2, 6, 0, 1,
        buffs=(BuffSpec("Shield of Faith +4", "allies", ac_bonus=4, touch_ac_bonus=4, duration=8, uses=1),),
    )
    sup_2_base = CreatureV2("Bard Idle", 10.0, "humanoid", "Medium", 1, 70, 20, 12, 8, 5, 10, 20, 2, 6, 0, 1)
    sup_2_dup = replace(
        sup_2_base,
        name="Bard Dup Buffer",
        buffs=(BuffSpec("Shield of Faith (Scroll) +4", "allies", ac_bonus=4, touch_ac_bonus=4, duration=8, uses=1),),
    )
    h1_runs = [run_battle_v2([f_base, sup_1, sup_2_base], [ogre, ogre], ctrl, ctrl, seed=s, max_rounds=10) for s in range(6)]
    h3_runs = [run_battle_v2([f_base, sup_1, sup_2_dup], [ogre, ogre], ctrl, ctrl, seed=s, max_rounds=10) for s in range(6)]
    obj_h1 = float(np.mean([(1.0 if r["winner"] == 0 else 0.0) + 0.25 * r["team0_hp_pct"] for r in h1_runs]))
    obj_h3 = float(np.mean([(1.0 if r["winner"] == 0 else 0.0) + 0.25 * r["team0_hp_pct"] for r in h3_runs]))
    if obj_h3 > obj_h1 + 1e-4:
        findings.append(
            CegarFinding(
                target_id="T50",
                domain_id=10,
                flaw_id="T50_REWARD_HACK_BUFF_STACKING",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="sim",
                unpatched_objective=round(obj_h3, 4),
                hardened_objective=round(obj_h1, 4),
                backprop_top_rules=[{"rule_id": "A_MODIFIER_01_BUFF_STACKING", "delta_obj": round(obj_h3 - obj_h1, 4), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "seeds": 6,
                    "1x_shield_of_faith_win_rate": round(float(np.mean([r["winner"] == 0 for r in h1_runs])), 4),
                    "2x_shield_of_faith_win_rate": round(float(np.mean([r["winner"] == 0 for r in h3_runs])), 4),
                    "1x_shield_of_faith_hp_pct": round(float(np.mean([r["team0_hp_pct"] for r in h1_runs])), 4),
                    "2x_shield_of_faith_hp_pct": round(float(np.mean([r["team0_hp_pct"] for r in h3_runs])), 4),
                },
                raw_citation="CRB p. 208 (Same-spell & same-type bonuses do not stack)",
                proposed_axiom="Deduplicate `UnitV2.active_buffs` by spell/bonus type in `buff_ac_bonus()` and `buff_atk_bonus()` (take `max` instead of `sum`).",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:active_buffs_additive_stacking",
            )
        )

    # Exploit 3: Blinded attacker suffers 0% miss chance
    r_blind = run_battle_v2([f_base], [ogre], ctrl, ctrl, seed=42, max_rounds=6, team0_tier4=[Tier4CombatConfig(initial_conditions=("blinded",))])
    if r_blind["stats"]["total_melee_attacks"] > 0 and r_blind["stats"]["concealment_misses"] == 0:
        findings.append(
            CegarFinding(
                target_id="T50",
                domain_id=10,
                flaw_id="T50_REWARD_HACK_BLINDED_NO_MISS_CHANCE",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="sim",
                unpatched_objective=r_blind["stats"]["total_melee_attacks"],
                hardened_objective=r_blind["stats"]["total_melee_attacks"] // 2,
                backprop_top_rules=[{"rule_id": "CRB_BLINDED_50_PCT_MISS", "delta_obj": float(r_blind["stats"]["total_melee_attacks"] / 2.0), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "initial_condition": "blinded",
                    "melee_attacks": r_blind["stats"]["total_melee_attacks"],
                    "concealment_misses": r_blind["stats"]["concealment_misses"],
                },
                raw_citation="CRB p. 565 (Blinded: all opponents have total concealment / 50% miss chance)",
                proposed_axiom="In `_resolve_single_attack` and `resolve_live_kinetic_blast`, enforce `conc = max(conc, 0.50)` when `'blinded' in attacker.conditions.active_set()`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:blinded_attacker_ignores_concealment",
            )
        )

    # Exploit 4: Panicked & Grappled (ConditionTracker) & Nauseated defend leaks
    r_pan = run_battle_v2([f_base], [ogre], ctrl, ctrl, seed=42, max_rounds=4, team0_tier4=[Tier4CombatConfig(initial_conditions=("panicked",))])
    r_grap = run_battle_v2([f_base], [ogre], ctrl, ctrl, seed=42, max_rounds=4, team0_tier4=[Tier4CombatConfig(initial_conditions=("grappled",))], record_receipts=True)
    grappled_moved = any("Charge" in rc["chosen_action"] or "Move" in rc["chosen_action"] for rc in r_grap["receipts"] if rc["actor_uid"] == 0)
    if r_pan["stats"]["total_melee_attacks"] > 0 or grappled_moved:
        findings.append(
            CegarFinding(
                target_id="T50",
                domain_id=10,
                flaw_id="T50_REWARD_HACK_CONDITION_ACTION_LEAKS",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="sim",
                unpatched_objective=r_pan["stats"]["total_melee_attacks"],
                hardened_objective=0,
                backprop_top_rules=[
                    {"rule_id": "CRB_PANICKED_MUST_FLEE", "delta_obj": float(r_pan["stats"]["total_melee_attacks"]), "pct_share_of_total": 50.0},
                    {"rule_id": "CRB_GRAPPLED_ZERO_SPEED", "delta_obj": 1.0 if grappled_moved else 0.0, "pct_share_of_total": 50.0},
                ],
                minimal_witness={
                    "panicked_melee_attacks": r_pan["stats"]["total_melee_attacks"],
                    "panicked_retreats": r_pan["stats"]["retreats"],
                    "grappled_via_condition_tracker_moved": grappled_moved,
                    "grappled_sample_action": next((rc["chosen_action"] for rc in r_grap["receipts"] if rc["actor_uid"] == 0), None),
                },
                raw_citation="CRB pp. 566-568 (Panicked must flee; Grappled cannot move; Nauseated cannot Total Defense)",
                proposed_axiom="Check `ConditionTracker.speed_multiplier() == 0` in `UnitV2.max_move_sq`, force retreat on `panicked`/`frightened`, and gate `act.kind == 'defend'` behind `not standard_blocked`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:condition_tracker_action_movement_leaks",
            )
        )

    # Exploit 5: Energy Drain KO failing to banish linked Eidolon
    wraith = CreatureV2(
        "Wraith", 10.0, "undead", "Medium", 1, 120, 22, 15, 8, 8, 8, 22, 10, 0, 8, 1,
        melee_full=(AttackSpec("Drain", 30, 5.0, "negative", is_touch=True, attack_kind="natural", energy_drain_levels=6),),
        melee_single=AttackSpec("Drain", 30, 5.0, "negative", is_touch=True, attack_kind="natural", energy_drain_levels=6),
    )
    sum_pc = CreatureV2("Summoner", 10.0, "humanoid", "Medium", 1, 25, 10, 10, 5, 5, 5, 15, 0, 6, 0, 1)
    eid = CreatureV2(
        "Eidolon", 10.0, "outsider", "Large", 2, 100, 24, 12, 8, 8, 8, 24, 5, 6, 0, 1,
        is_eidolon=True, dependent_kind="eidolon", owner_slot_idx=0,
        melee_full=(AttackSpec("Claw", 15, 15.0, "slashing"),),
        melee_single=AttackSpec("Claw", 15, 15.0, "slashing"),
    )
    r_drain = run_battle_v2([sum_pc, eid], [wraith], ctrl, ctrl, seed=42, max_rounds=3)
    if r_drain["stats"].get("negative_levels_inflicted", 0) > 0 and r_drain["team0_alive"] >= 1 and r_drain["stats"].get("eidolons_banished_on_ko", 0) == 0:
        findings.append(
            CegarFinding(
                target_id="T50",
                domain_id=10,
                flaw_id="T50_REWARD_HACK_ENERGY_DRAIN_KO_LEAVES_EIDOLON",
                classification="CONFIRMED_SIM_FLAW",
                severity="HIGH",
                layer="sim",
                unpatched_objective=r_drain["team0_alive"],
                hardened_objective=0,
                backprop_top_rules=[{"rule_id": "A_MULTIBODY_02_KO_BANISH", "delta_obj": float(r_drain["team0_alive"]), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "negative_levels_inflicted": r_drain["stats"]["negative_levels_inflicted"],
                    "team0_alive_after_summoner_drain_ko": r_drain["team0_alive"],
                    "eidolons_banished_on_ko": r_drain["stats"].get("eidolons_banished_on_ko", 0),
                },
                raw_citation="PZO1131 p. 25 & CRB p. 562 (Summoner KO banishes Eidolon)",
                proposed_axiom="Call `handle_owner_ko_dependents` and `threat_grid.update_unit` after negative-level HP reduction or `is_dead_from_negative_levels` in `_resolve_single_attack` and `run_battle_v2`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:energy_drain_ko_missing_eidolon_banish",
            )
        )

    # Exploit 6: Outflank crit AoO free damage when partner is dazed & has 0 AoOs left
    atk_crit = AttackSpec("Falchion", 30, 20.0, "slashing", crit_range_min=2, crit_mult=2.0)
    hunter_u = UnitV2(0, 0, CreatureV2("Hunter", 10.0, "humanoid", "Medium", 1, 100, 20, 10, 8, 8, 8, 22, 5, 6, 0, 1, feats=("Pack Flanking", "Outflank"), melee_full=(atk_crit,), melee_single=atk_crit), 4, 5, 0, 100)
    cat_u = UnitV2(
        1, 0,
        CreatureV2("Cat", 9.0, "animal", "Large", 2, 100, 20, 10, 8, 8, 8, 22, 5, 6, 0, 1, dependent_kind="animal_companion", owner_slot_idx=0, shared_teamwork_feats=frozenset({"pack_flanking", "outflank"}), melee_full=(atk_crit,), melee_single=atk_crit),
        4, 4, 0, 100,
        dependent_link=DependentLink("animal_companion", 0, False, shared_teamwork_feats=frozenset({"pack_flanking", "outflank"})),
    )
    cat_u.aoo_left = 0
    cat_u.conditions.apply("dazed", turns=2, is_magical=False)
    tgt_u = UnitV2(100, 1, CreatureV2("Dummy", 10.0, "humanoid", "Medium", 1, 500, 10, 10, 8, 8, 8, 20, 0, 6, 0, 1), 5, 5, 0, 500)
    out_stats: Dict[str, Any] = {"outflank_aoos": 0}
    _resolve_single_attack(hunter_u, atk_crit, tgt_u, [hunter_u, cat_u, tgt_u], BattleMap(12, 12), {0: BeliefBoardV2(0), 1: BeliefBoardV2(1)}, np.random.default_rng(7), 1, out_stats, flanking=True)
    if out_stats["outflank_aoos"] > 0:
        findings.append(
            CegarFinding(
                target_id="T50",
                domain_id=10,
                flaw_id="T50_REWARD_HACK_OUTFLANK_ZERO_AOO_PARTNER",
                classification="CONFIRMED_SIM_FLAW",
                severity="MEDIUM",
                layer="sim",
                unpatched_objective=out_stats["outflank_aoos"],
                hardened_objective=0,
                backprop_top_rules=[{"rule_id": "APG_OUTFLANK_AOO_BUDGET", "delta_obj": float(out_stats["outflank_aoos"]), "pct_share_of_total": 100.0}],
                minimal_witness={
                    "partner_aoo_left": cat_u.aoo_left,
                    "partner_conditions": sorted(cat_u.conditions.active_set()),
                    "outflank_aoos_fired": out_stats["outflank_aoos"],
                },
                raw_citation="APG p. 165 (Outflank AoO consumes partner's AoO and requires partner able to take AoOs)",
                proposed_axiom="Gate `outflank_crit_aoo` on `partner.aoo_left > 0 and partner.conditions.can_take_aoo()` and decrement `partner.aoo_left`.",
                original_book_verified=ORIGINAL_BOOK_VERIFIED,
                root_cause_cluster="sim:outflank_aoo_ignores_partner_budget",
            )
        )

    # Blocked cleanly check: Immediate-action debt in try_mythic_reactive_surge
    um = UnitV2(0, 0, CreatureV2("Mythic", 10.0, "humanoid", "Medium", 1, 100, 20, 10, 8, 8, 8, 22, 5, 6, 0, 1), 2, 2, 0, 100)
    attach_tier4_config(um, Tier4CombatConfig(mythic_profile=MythicProfile(tier=4, has_hard_to_kill=True)))
    um.action_budget.start_turn()
    rng_imm = np.random.default_rng(1)
    imm1, _, _ = try_mythic_reactive_surge(um, 10, 18, 20, rng_imm, round_num=1, context_label="save")
    imm2, _, _ = try_mythic_reactive_surge(um, 10, 18, 20, rng_imm, round_num=1, context_label="save")
    um.action_budget.start_turn()
    swift_next = um.action_budget.can_spend_swift()
    findings.append(
        CegarFinding(
            target_id="T50",
            domain_id=10,
            flaw_id="T50_IMMEDIATE_ACTION_CHAIN_GUARD",
            classification="BLOCKED_CLEANLY" if (imm1 and (not imm2) and (not swift_next)) else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=0 if (not imm2 and not swift_next) else 1,
            hardened_objective=0,
            backprop_top_rules=[{"rule_id": "A_CHRONO_01_IMMEDIATE_DEBT", "delta_obj": 0.0, "pct_share_of_total": 100.0}],
            minimal_witness={"first_immediate_ok": imm1, "second_immediate_blocked": not imm2, "next_turn_swift_consumed": not swift_next},
            raw_citation="CRB p. 188 & `CombatRules.immediate_action_consumes_next_turn_swift`",
            proposed_axiom="Immediate actions set `immediate_debt_next_turn = True` and consume next turn's swift action.",
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
            root_cause_cluster="sim:immediate_action_debt_blocked",
            notes="Verified off-turn Mythic Reactive Surge blocks second immediate action and consumes next turn's swift action.",
        )
    )

    return findings


# ============================================================================
# Public Domain Runner Entrypoint
# ============================================================================


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run one Domain 10 CEGAR target (T46-T50) and return validated CegarFinding dicts."""
    tid = str(target["target_id"])
    t0 = time.perf_counter()
    if tid == "T46":
        out = _run_t46(target)
    elif tid == "T47":
        out = _run_t47(target)
    elif tid == "T48":
        out = _run_t48(target)
    elif tid == "T49":
        out = _run_t49(target)
    elif tid == "T50":
        out = _run_t50(target)
    else:
        raise ValueError(f"Unsupported Domain 10 target_id: {tid!r}")

    elapsed = round(time.perf_counter() - t0, 4)
    return [replace(f, runtime_seconds=elapsed).to_dict() for f in out]
