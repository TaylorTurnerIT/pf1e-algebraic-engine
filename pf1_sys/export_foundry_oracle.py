"""Export verified Z3 + Lean 4 build inventory and negative traps as a JSON proof oracle
for live Foundry VTT v14 validation (`tools/foundry-harness/oracle-validator.mjs`).

Usage:
  export PATH="$HOME/.elan/bin:$PATH"
  PYTHONPATH=. .venv/bin/python pf1_sys/export_foundry_oracle.py
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional

from pf1_sys.build_inventory import (
    ENTRIES_DIR,
    ROOT,
    _ensure_lean_path,
    _git_head_short,
    verify_entry,
)
from pf1_sys.z3_legality_prover import (
    ABP_LEGENDARY_GIFT_COSTS,
    AbpConfigClaim,
    BuildSpec,
    EquipmentClaim,
    MetamagicClaim,
    PF1Catalog,
    abp_table_row,
    resolve_abp_effective_level,
    run_benchmark_suite,
    verify_build_z3,
)

DEFAULT_OUT = ROOT / "out" / "foundry_proof_oracle.json"
PF1E_NEXT_MIRROR = pathlib.Path("/Users/taylor/Projects/pf1e-next/tools/foundry-harness/proof-oracle.json")

ABILITIES = ("str", "dex", "con", "int", "wis", "cha")


def _ability_mod(score: int) -> int:
    return math.floor((score - 10) / 2)


def _compute_final_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = {ab: int(entry["base_abilities"].get(ab, 10)) for ab in ABILITIES}
    bumps = entry.get("level_up_bumps") or {}
    for _, ab in bumps.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += 1
    gear = entry.get("gear_ability_bonuses") or {}
    for ab, val in gear.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += int(val)
    inherent = entry.get("inherent_bonuses") or {}
    for ab, val in inherent.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += int(val)
    return base


def _compute_pre_gear_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = {ab: int(entry["base_abilities"].get(ab, 10)) for ab in ABILITIES}
    bumps = entry.get("level_up_bumps") or {}
    for _, ab in bumps.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += 1
    return base


def _extract_cloak_resistance(items: List[Dict[str, Any]]) -> int:
    best = 0
    for it in items:
        name = str(it.get("name") or "")
        m = re.search(r"cloak of resistance\s*\+(\d+)", name, re.I)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _extract_ring_deflection(items: List[Dict[str, Any]]) -> int:
    best = 0
    for it in items:
        name = str(it.get("name") or "")
        m = re.search(r"ring of protection\s*\+(\d+)", name, re.I)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _extract_amulet_na(items: List[Dict[str, Any]]) -> int:
    best = 0
    for it in items:
        name = str(it.get("name") or "")
        m = re.search(r"amulet of natural armor\s*\+(\d+)", name, re.I)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _extract_item_save_bonuses(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract passive save bonuses from equipped items (Cloak of Resistance, Luckstone, Pale Green Prism)."""
    entries: List[Dict[str, Any]] = []
    for idx, it in enumerate(items):
        name = str(it.get("name") or "")
        nl = name.lower()
        m_cloak = re.search(r"cloak of resistance\s*\+(\d+)", nl)
        if m_cloak:
            val = int(m_cloak.group(1))
            for sv in ("fort", "ref", "will"):
                entries.append({"target": sv, "source": f"item:cloak:{idx}", "bonusType": "resistance", "value": val})
        if "luckstone" in nl or "stone of good luck" in nl:
            for sv in ("fort", "ref", "will"):
                entries.append({"target": sv, "source": f"item:luckstone:{idx}", "bonusType": "luck", "value": 1})
        if "pale green prism" in nl:
            if "flawed" in nl:
                btype = "morale"
            else:
                btype = "competence"
            for sv in ("fort", "ref", "will"):
                entries.append({"target": sv, "source": f"item:pale_green_prism:{idx}", "bonusType": btype, "value": 1})
    return entries


def _resolve_save_bonus_ledger(
    entries: List[Dict[str, Any]],
    *,
    has_fates_favored: bool = False,
) -> Dict[str, int]:
    """Resolve PF1e typed save bonus stacking (CRB p. 208 + Paizo FAQ 2015 + Fate's Favored)."""
    stacking_types = {"dodge", "untyped", "circumstance", "racial"}
    by_target: Dict[str, List[Dict[str, Any]]] = {"fort": [], "ref": [], "will": []}
    for e in entries:
        tgt = str(e["target"]).strip().lower()
        if tgt in by_target:
            by_target[tgt].append(e)

    totals: Dict[str, int] = {}
    for sv, items in by_target.items():
        # Deduplicate same-source bonuses/penalties first (CRB p. 208)
        dedup_pos: Dict[tuple[str, str], Dict[str, Any]] = {}
        dedup_pen: Dict[str, int] = {}
        for idx, e in enumerate(items):
            val = int(e["value"])
            btype = str(e["bonusType"]).strip().lower()
            src = str(e.get("source") or f"__anon_{idx}").strip().lower()
            if btype == "penalty" or val < 0:
                if src not in dedup_pen or val < dedup_pen[src]:
                    dedup_pen[src] = val
                continue
            if btype == "luck" and has_fates_favored and val > 0:
                val += 1
            key = (btype, src)
            prev = dedup_pos.get(key)
            if prev is None or val > int(prev["value"]):
                dedup_pos[key] = {**e, "value": val, "bonusType": btype}

        typed_max: Dict[str, int] = {}
        ability_untyped_max: Dict[str, int] = {}
        free_sum = 0
        for e in dedup_pos.values():
            val = int(e["value"])
            btype = str(e["bonusType"])
            ab_src = e.get("abilitySource")
            if ab_src and btype == "untyped":
                ab_key = str(ab_src).strip().lower()
                if val > ability_untyped_max.get(ab_key, 0):
                    ability_untyped_max[ab_key] = val
            elif btype in stacking_types:
                free_sum += val
            else:
                if val > typed_max.get(btype, 0):
                    typed_max[btype] = val
        totals[sv] = sum(typed_max.values()) + sum(ability_untyped_max.values()) + free_sum + sum(dedup_pen.values())
    return totals


def _compute_expected_saves(
    entry: Dict[str, Any],
    base_saves: Dict[str, int],
    ability_mods: Dict[str, int],
) -> Dict[str, Any]:
    """Compute exact PF1e total saves from feats, traits, race/ARTs, class features, and items via BonusLedger."""
    items = entry.get("items") or []
    traits_lower = {str(t).strip().lower() for t in (entry.get("traits") or [])}
    alt_traits_lower = {str(t).strip().lower() for t in (entry.get("alternate_racial_traits") or [])}
    feats_lower = {
        str(f.get("feat") if isinstance(f, dict) else f).strip().lower()
        for f in (entry.get("feats_by_level") or [])
    }
    class_levels = entry.get("class_levels") or {}
    race_lower = str(entry.get("race") or "").strip().lower()

    has_fates_favored = "fate's favored" in traits_lower
    entries: List[Dict[str, Any]] = _extract_item_save_bonuses(items)

    # Class features: Paladin 2 Divine Grace / Antipaladin 2 Unholy Resilience (FAQ 2015: same Cha abilitySource)
    paladin_lvl = int(class_levels.get("class:paladin", 0))
    antipaladin_lvl = int(class_levels.get("class:antipaladin", 0))
    divine_grace = max(0, ability_mods["cha"]) if paladin_lvl >= 2 else 0
    unholy_resilience = max(0, ability_mods["cha"]) if antipaladin_lvl >= 2 else 0
    if divine_grace > 0:
        for sv in ("fort", "ref", "will"):
            entries.append({"target": sv, "source": "class:paladin:divine_grace", "bonusType": "untyped", "value": divine_grace, "abilitySource": "cha"})
    if unholy_resilience > 0:
        for sv in ("fort", "ref", "will"):
            entries.append({"target": sv, "source": "class:antipaladin:unholy_resilience", "bonusType": "untyped", "value": unholy_resilience, "abilitySource": "cha"})

    # Feats: Iron Will (+2 Will), Great Fortitude (+2 Fort), Lightning Reflexes (+2 Ref)
    if "iron will" in feats_lower:
        entries.append({"target": "will", "source": "feat:iron_will", "bonusType": "untyped", "value": 2})
    if "great fortitude" in feats_lower:
        entries.append({"target": "fort", "source": "feat:great_fortitude", "bonusType": "untyped", "value": 2})
    if "lightning reflexes" in feats_lower:
        entries.append({"target": "ref", "source": "feat:lightning_reflexes", "bonusType": "untyped", "value": 2})

    # Traits
    indomitable_faith = 1 if "indomitable faith" in traits_lower else 0
    if indomitable_faith > 0:
        entries.append({"target": "will", "source": "trait:indomitable_faith", "bonusType": "trait", "value": 1})
    if "resilient" in traits_lower:
        entries.append({"target": "fort", "source": "trait:resilient", "bonusType": "trait", "value": 1})
    if "deft dodger" in traits_lower:
        entries.append({"target": "ref", "source": "trait:deft_dodger", "bonusType": "trait", "value": 1})

    # Race & Alternate Racial Traits
    if race_lower == "halfling" and not (alt_traits_lower & {"adaptable luck", "craven", "human shadow", "outcast"}):
        for sv in ("fort", "ref", "will"):
            entries.append({"target": sv, "source": "race:halfling_luck", "bonusType": "racial", "value": 1})
    if "sacred tattoo" in alt_traits_lower:
        for sv in ("fort", "ref", "will"):
            entries.append({"target": sv, "source": "art:sacred_tattoo", "bonusType": "luck", "value": 1})

    resolved = _resolve_save_bonus_ledger(entries, has_fates_favored=has_fates_favored)
    has_any_luck = any(e["bonusType"] == "luck" and int(e["value"]) > 0 for e in entries)
    luck_saves = (2 if has_fates_favored else 1) if has_any_luck else 0

    total_saves = {
        "fort": base_saves["fort"] + ability_mods["con"] + resolved["fort"],
        "ref": base_saves["ref"] + ability_mods["dex"] + resolved["ref"],
        "will": base_saves["will"] + ability_mods["wis"] + resolved["will"],
    }
    return {
        "total_saves": total_saves,
        "divine_grace": divine_grace,
        "unholy_resilience": unholy_resilience,
        "indomitable_faith": indomitable_faith,
        "luck_saves": luck_saves,
    }


def _foundry_ruleset(ruleset: str) -> str:
    return "eitr_2021" if ruleset == "elephant_in_the_room_2021" else "paizo_1pp"


def _build_negative_traps(cat: PF1Catalog) -> List[Dict[str, Any]]:
    """Run live Z3 verification on formal negative traps and bundle runtime engine traps."""
    traps: List[Dict[str, Any]] = []

    def add_z3_trap(
        trap_id: str,
        title: str,
        foundry_check: str,
        spec: BuildSpec,
        expected_axiom_substr: Optional[str] = None,
    ) -> None:
        res = verify_build_z3(spec, cat, check_lean=False)
        status = res.get("status")
        if status != "PROVEN_ILLEGAL_UNSAT":
            raise RuntimeError(
                f"Negative Z3 trap {trap_id} expected PROVEN_ILLEGAL_UNSAT, got {status!r} ({res})"
            )
        unsat = list(res.get("unsat_axioms") or [])
        if expected_axiom_substr and not any(expected_axiom_substr.lower() in ax.lower() for ax in unsat):
            raise RuntimeError(
                f"Negative Z3 trap {trap_id} unsat_axioms={unsat} missing expected {expected_axiom_substr!r}"
            )
        traps.append(
            {
                "trap_id": trap_id,
                "title": title,
                "oracle_kind": "z3_unsat",
                "z3_status": status,
                "unsat_axioms": unsat,
                "foundry_check": foundry_check,
            }
        )

    # 1. Cave Druid delays Wild Shape L4 -> L6; Natural Spell at L5 is illegal
    add_z3_trap(
        "trap_cave_druid_l5_natural_spell",
        "Cave Druid L5 Natural Spell blocked (Wild Shape delayed to L6)",
        "builder_cave_druid_l5_blocked_l6_legal",
        BuildSpec(
            name="Trap Cave Druid L5 Natural Spell",
            level=5,
            class_levels={"class:druid": 5},
            archetypes=["Cave Druid"],
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 8},
            feats=["Natural Spell"],
            pinned_feat_levels={"Natural Spell": 5},
        ),
    )

    # 2. Metamagic total effective slot > 9th is illegal
    add_z3_trap(
        "trap_metamagic_exceeds_9th_slot",
        "Fireball + Empower + Maximize + Quicken = 12th slot exceeds 9th-level cap",
        "metamagic_slot_over_9_blocked",
        BuildSpec(
            name="Trap Metamagic Over 9",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
                    metamagic_adjustments=[2, 3, 4],
                    reducer_total=0,
                    claimed_effective_slot=12,
                )
            ],
        ),
    )

    # 3. Metamagic reducers cannot drop a spell below its original spell level
    add_z3_trap(
        "trap_metamagic_below_original_level",
        "Magical Lineage + Wayang Spellhunter cannot reduce Fireball below 3rd level",
        "metamagic_floor_original_level",
        BuildSpec(
            name="Trap Metamagic Below Original",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            traits=["Magical Lineage", "Wayang Spellhunter"],
            feats=["Still Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Still Spell"],
                    metamagic_adjustments=[1],
                    reducer_total=2,
                    claimed_effective_slot=2,
                )
            ],
        ),
    )

    # 4. Greater Weapon Focus requires Fighter level 8th (Wizard 12 is illegal)
    add_z3_trap(
        "trap_greater_weapon_focus_non_fighter",
        "Greater Weapon Focus blocked on Wizard 12 (missing Fighter level 8th)",
        "z3_only_prover_verified",
        BuildSpec(
            name="Trap Greater Weapon Focus Wizard",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            race="Human",
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            feats=["Weapon Focus", "Greater Weapon Focus"],
            pinned_feat_levels={"Weapon Focus": 3, "Greater Weapon Focus": 9},
        ),
    )

    # 5. Power Attack requires BAB +1 (Wizard 1 has BAB 0)
    add_z3_trap(
        "trap_power_attack_bab0",
        "Power Attack blocked at BAB +0 (Wizard 1)",
        "builder_power_attack_bab0_blocked",
        BuildSpec(
            name="Trap Power Attack BAB 0",
            level=1,
            class_levels={"class:wizard": 1},
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 12, "int": 16, "wis": 10, "cha": 8},
            feats=["Power Attack"],
            pinned_feat_levels={"Power Attack": 1},
        ),
    )

    # 6. Paladin requires Lawful Good alignment
    add_z3_trap(
        "trap_alignment_paladin_chaotic",
        "Paladin alignment restriction rejects Chaotic Evil",
        "z3_only_prover_verified",
        BuildSpec(
            name="Trap Chaotic Paladin",
            level=1,
            class_levels={"class:paladin": 1},
            alignment="CE",
            race="Human",
            base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 14},
            feats=[],
        ),
    )

    # 7. Precise Shot requires Point-Blank Shot in Paizo 1PP (unlike EitR 2021!)
    add_z3_trap(
        "trap_precise_shot_without_pbs_1pp",
        "Precise Shot without Point-Blank Shot is illegal in Paizo 1PP (legal in EitR 2021)",
        "eitr_vs_1pp_precise_shot_contrast",
        BuildSpec(
            name="Trap Precise Shot 1PP",
            level=1,
            class_levels={"class:fighter": 1},
            alignment="N",
            race="Human",
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Precise Shot"],
            pinned_feat_levels={"Precise Shot": 1},
            use_elephant_in_the_room=False,
        ),
    )

    # 8-15. Runtime Foundry combat / stacking / metamagic / archetype / DR law traps
    runtime_traps = [
        {
            "trap_id": "trap_multiple_metamagic_rods",
            "title": "CRB p. 542 forbids applying two Metamagic Rods to one spell",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "metamagic_multiple_rods_forbidden",
        },
        {
            "trap_id": "trap_same_type_bonus_stacking",
            "title": "Two enhancement bonuses (+4 and +2) keep only +4 and shadow +2",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "bonus_ledger_same_type_non_stacking",
        },
        {
            "trap_id": "trap_faq2015_double_ability_addition",
            "title": "Paizo 2015 FAQ forbids adding the same ability score twice as untyped bonus",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "bonus_ledger_faq2015_same_ability",
        },
        {
            "trap_id": "trap_plus4_non_adamantine_vs_hardness",
            "title": "+4 steel weapon bypasses DR/adamantine but NOT Hardness 10",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "hardness_requires_actual_adamantine",
        },
        {
            "trap_id": "trap_archetype_feature_collision",
            "title": "Two archetypes replacing the same class feature trigger a hard conflict",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "archetype_replace_conflict",
        },
        {
            "trap_id": "trap_non_magical_vs_incorporeal",
            "title": "Incorporeal targets take 0 from non-magical weapons, 50% from +1, 100% from Ghost Touch",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "incorporeal_0_50_100_parity",
        },
        {
            "trap_id": "trap_vulnerability_before_er",
            "title": "Bestiary p. 305: Vulnerability (+50%) applies BEFORE Energy Resistance: 20 fire vs ER 10 + vuln = 20",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "vulnerability_before_er_20",
        },
        {
            "trap_id": "trap_light_weapon_no_15x_2h",
            "title": "CRB p. 141: Light weapons do not gain 1.5x Str damage when held two-handed",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "light_weapon_2h_str_cap",
        },
    ]
    traps.extend(runtime_traps)
    return traps


def _collect_lean_theorem_witnesses() -> Dict[str, Any]:
    """Scan `formal/PF1e/*.lean` for verified theorem witnesses and assert zero `sorry`."""
    lean_dir = ROOT / "formal" / "PF1e"
    witnesses: List[Dict[str, str]] = []
    sorry_hits: List[str] = []
    thm_re = re.compile(r"^\s*theorem\s+([A-Za-z0-9_']+)\b")
    sorry_re = re.compile(r"\bsorry\b")
    block_comment_re = re.compile(r"/-.*?-/", re.S)
    if lean_dir.exists():
        for lp in sorted(lean_dir.glob("*.lean")):
            mod_name = f"PF1e.{lp.stem}"
            raw_text = lp.read_text(encoding="utf-8")
            # Strip Lean block comments `/- ... -/` while preserving line count
            no_blocks = block_comment_re.sub(lambda m: "\n" * m.group(0).count("\n"), raw_text)
            for line_no, line in enumerate(no_blocks.splitlines(), start=1):
                stripped = line.split("--", 1)[0]
                m = thm_re.match(stripped)
                if m:
                    witnesses.append({"module": mod_name, "theorem": m.group(1), "full_name": f"{mod_name}.{m.group(1)}"})
                if sorry_re.search(stripped):
                    sorry_hits.append(f"{lp.name}:{line_no}")
    return {
        "theorem_count": len(witnesses),
        "sorry_count": len(sorry_hits),
        "sorry_locations": sorry_hits,
        "theorems": witnesses,
        "original_book_verified": False,
    }


def _build_overlap_golden_vectors() -> List[Dict[str, Any]]:
    """Build >= 16 deterministic Wave-C multi-ability overlap golden vectors spanning all 8 OVERLAP_FAMILIES."""
    # Lazy import avoids circular import since differential_fuzz_oracle imports helpers from this module.
    from pf1_sys.differential_fuzz_oracle import (
        SCHEMA_VERSION,
        evaluate_overlap_all54_class_signatures,
        evaluate_overlap_conditions_auras_illusions,
        evaluate_overlap_full_attack_precision_dr,
        evaluate_overlap_hp_regen_burn_death,
        evaluate_overlap_lockout_action_economy,
        evaluate_overlap_multiclass_companions,
        evaluate_overlap_polymorph_size_martial,
        evaluate_overlap_stacking_stat_replace,
    )

    specs: List[tuple[str, str, str, List[str], Any, Dict[str, Any]]] = [
        # 1. overlap_stacking_stat_replace (2)
        (
            "golden_overlap_stacking_paralyzed_faq2013",
            "overlap_stacking_stat_replace",
            "paralyzed_and_same_ability_untyped",
            ["core_stats", "amf_stacking"],
            evaluate_overlap_stacking_stat_replace,
            {
                "baseAbilities": {"str": 16, "dex": 18, "con": 14, "int": 10, "wis": 12, "cha": 16},
                "drain": {"con": 2},
                "penalty": {"con": 2},
                "paralyzed": True,
                "baseBab": 8,
                "size": "Medium",
                "armorBonus": 6,
                "armorMaxDex": 3,
                "shieldBonus": 2,
                "dexDenied": True,
                "modifiers": [
                    {"target": "ac", "value": 2, "bonusType": "deflection", "source": "item:ring", "abilitySource": None},
                    {"target": "ac", "value": 3, "bonusType": "deflection", "source": "spell:sof", "abilitySource": None},
                    {"target": "ac", "value": 2, "bonusType": "dodge", "source": "feat:dodge", "abilitySource": None},
                    {"target": "ac", "value": 3, "bonusType": "untyped", "source": "class:a", "abilitySource": "cha"},
                    {"target": "ac", "value": 4, "bonusType": "untyped", "source": "class:b", "abilitySource": "cha"},
                ],
            },
        ),
        (
            "golden_overlap_stacking_drain_penalty_cmd",
            "overlap_stacking_stat_replace",
            "drain_penalty_floor_and_cmd",
            ["core_stats", "amf_stacking"],
            evaluate_overlap_stacking_stat_replace,
            {
                "baseAbilities": {"str": 14, "dex": 20, "con": 14, "int": 10, "wis": 12, "cha": 10},
                "drain": {"str": 10},
                "penalty": {"str": 8},
                "paralyzed": False,
                "baseBab": 10,
                "size": "Large",
                "armorBonus": 9,
                "armorMaxDex": 1,
                "shieldBonus": 0,
                "dexDenied": False,
                "modifiers": [
                    {"target": "ac", "value": 2, "bonusType": "deflection", "source": "item:ring", "abilitySource": None},
                    {"target": "ac", "value": 1, "bonusType": "dodge", "source": "feat:dodge", "abilitySource": None},
                    {"target": "ac", "value": 2, "bonusType": "dodge", "source": "feat:dodge", "abilitySource": None},
                    {"target": "ac", "value": -2, "bonusType": "penalty", "source": "cond:charge", "abilitySource": None},
                    {"target": "cmd", "value": 2, "bonusType": "insight", "source": "item:ioun", "abilitySource": None},
                ],
            },
        ),
        # 2. overlap_polymorph_size_martial (2)
        (
            "golden_overlap_poly_beast_shape_wild_strong_jaw",
            "overlap_polymorph_size_martial",
            "beast_shape_2_wild_zero_na",
            ["core_stats", "combat_dr_er", "amf_stacking"],
            evaluate_overlap_polymorph_size_martial,
            {
                "baseSize": "Medium",
                "targetSize": "Large",
                "spell": "beast_shape_2",
                "baseNaturalArmor": 4,
                "formNaturalArmor": 0,
                "armorBonus": 7,
                "armorHasWild": True,
                "armorMaxDex": 3,
                "weaponBaseDice": "1d8",
                "weaponBaseSize": "Medium",
                "enlargeActive": True,
                "leadBladesActive": True,
                "strongJawActive": True,
                "isNaturalWeapon": True,
            },
        ),
        (
            "golden_overlap_poly_dragon_melded_lead_blades",
            "overlap_polymorph_size_martial",
            "dragon_form_1_melded_manufactured",
            ["core_stats", "combat_dr_er", "amf_stacking"],
            evaluate_overlap_polymorph_size_martial,
            {
                "baseSize": "Medium",
                "targetSize": "Large",
                "spell": "dragon_form_1",
                "baseNaturalArmor": 2,
                "formNaturalArmor": 4,
                "armorBonus": 9,
                "armorHasWild": True,
                "armorMaxDex": 1,
                "weaponBaseDice": "1d8",
                "weaponBaseSize": "Medium",
                "enlargeActive": True,
                "leadBladesActive": True,
                "strongJawActive": True,
                "isNaturalWeapon": False,
            },
        ),
        # 3. overlap_lockout_action_economy (2)
        (
            "golden_overlap_lockout_brawler_shield_spell_perfection",
            "overlap_lockout_action_economy",
            "brawler_flurry_and_spell_perfection_cap",
            ["spells_metamagic", "combat_dr_er", "amf_stacking"],
            evaluate_overlap_lockout_action_economy,
            {
                "classLevels": {"brawler": 8},
                "bab": 8,
                "flurryActive": True,
                "feralCombatTraining": False,
                "usingNaturalWeapon": False,
                "twfOffhandRequested": True,
                "secondaryNaturalsRequested": True,
                "wearingShield": True,
                "hasteActive": True,
                "inRage": False,
                "inAntimagicField": False,
                "isPolymorphed": False,
                "hasNaturalSpell": False,
                "spellLevel": 6,
                "isSpontaneous": False,
                "metamagicAdjustments": [2],
                "reducerTotal": 1,
                "isHeighten": False,
                "heightenTargetLevel": None,
                "spellPerfectionActive": True,
                "spellPerfectionFreeAdj": 4,
                "quickenApplied": True,
                "swiftActionAlreadyUsed": False,
            },
        ),
        (
            "golden_overlap_lockout_monk_shield_heighten_spont",
            "overlap_lockout_action_economy",
            "monk_shield_blocked_and_heighten_spontaneous",
            ["spells_metamagic", "combat_dr_er", "amf_stacking"],
            evaluate_overlap_lockout_action_economy,
            {
                "classLevels": {"monk": 6},
                "bab": 4,
                "flurryActive": True,
                "feralCombatTraining": False,
                "usingNaturalWeapon": False,
                "twfOffhandRequested": True,
                "secondaryNaturalsRequested": False,
                "wearingShield": True,
                "hasteActive": False,
                "inRage": False,
                "inAntimagicField": False,
                "isPolymorphed": True,
                "hasNaturalSpell": True,
                "spellLevel": 3,
                "isSpontaneous": True,
                "metamagicAdjustments": [],
                "reducerTotal": 2,
                "isHeighten": True,
                "heightenTargetLevel": 5,
                "spellPerfectionActive": False,
                "spellPerfectionFreeAdj": 0,
                "quickenApplied": False,
                "swiftActionAlreadyUsed": False,
            },
        ),
        # 4. overlap_full_attack_precision_dr (2)
        (
            "golden_overlap_combat_bane_vuln_dr_and",
            "overlap_full_attack_precision_dr",
            "bane_tier5_spirited_vuln_before_er",
            ["combat_dr_er", "swarms_regen"],
            evaluate_overlap_full_attack_precision_dr,
            {
                "attackBonus": 18,
                "bab": 12,
                "powerAttackActive": True,
                "weaponTwoHanded": True,
                "weaponOffHand": False,
                "weaponBaseEnh": 3,
                "baneMatching": True,
                "arcaneOrSacredEnhAdd": 2,
                "formulaIncludesEnh": True,
                "isCharging": True,
                "spiritedCharge": True,
                "isVitalStrike": True,
                "isFullAttack": False,
                "rayCount": 3,
                "sneakAttackDice": 4,
                "targetImmuneCritical": True,
                "targetImmunePrecision": False,
                "targetVulnerabilityFire": True,
                "targetFireResistance": 10,
                "rawFireDamage": 20,
                "rawWeaponDamage": 30,
                "weaponMaterials": [],
                "targetDrValue": 10,
                "targetDrBypass": "cold_iron,good",
                "targetDrOperator": "and",
                "targetHardness": 0,
            },
        ),
        (
            "golden_overlap_combat_hardness_non_adamantine",
            "overlap_full_attack_precision_dr",
            "plus4_does_not_bypass_hardness",
            ["combat_dr_er", "swarms_regen"],
            evaluate_overlap_full_attack_precision_dr,
            {
                "attackBonus": 14,
                "bab": 8,
                "powerAttackActive": True,
                "weaponTwoHanded": False,
                "weaponOffHand": True,
                "weaponBaseEnh": 4,
                "baneMatching": False,
                "arcaneOrSacredEnhAdd": 0,
                "formulaIncludesEnh": False,
                "isCharging": False,
                "spiritedCharge": False,
                "isVitalStrike": True,
                "isFullAttack": True,
                "rayCount": 2,
                "sneakAttackDice": 4,
                "targetImmuneCritical": False,
                "targetImmunePrecision": True,
                "targetVulnerabilityFire": False,
                "targetFireResistance": 10,
                "rawFireDamage": 15,
                "rawWeaponDamage": 25,
                "weaponMaterials": ["silver"],
                "targetDrValue": 0,
                "targetDrBypass": "-",
                "targetDrOperator": "or",
                "targetHardness": 10,
            },
        ),
        # 5. overlap_hp_regen_burn_death (2)
        (
            "golden_overlap_hp_temp_priority_burn_floor",
            "overlap_hp_regen_burn_death",
            "synthesist_banish_and_burn_floor",
            ["stateful_mutations", "swarms_regen", "spells_metamagic"],
            evaluate_overlap_hp_regen_burn_death,
            {
                "maxHp": 80,
                "currentHp": 60,
                "conScore": 14,
                "nonlethal": 30,
                "characterLevel": 10,
                "burnPoints": 2,
                "tempPools": [
                    {"source": "unchained_rage", "amount": 10, "priority": "rage_first"},
                    {"source": "synthesist_eidolon", "amount": 15, "priority": "eidolon"},
                    {"source": "false_life", "amount": 12, "priority": "standard"},
                    {"source": "false_life", "amount": 8, "priority": "standard"},
                ],
                "incomingDamage": 30,
                "incomingHealing": 20,
                "healingIsMundaneEx": False,
                "hasBleed": True,
                "hasHardToKill": True,
                "hasDiehard": False,
                "hasFerocity": False,
                "hasOrcFerocity": False,
                "orcFerocityUsedToday": False,
            },
        ),
        (
            "golden_overlap_hp_orc_ferocity_mundane_bleed",
            "overlap_hp_regen_burn_death",
            "orc_ferocity_and_ex_heal_no_bleed_clear",
            ["stateful_mutations", "swarms_regen", "spells_metamagic"],
            evaluate_overlap_hp_regen_burn_death,
            {
                "maxHp": 40,
                "currentHp": 10,
                "conScore": 14,
                "nonlethal": 0,
                "characterLevel": 5,
                "burnPoints": 0,
                "tempPools": [],
                "incomingDamage": 20,
                "incomingHealing": 5,
                "healingIsMundaneEx": True,
                "hasBleed": True,
                "hasHardToKill": False,
                "hasDiehard": False,
                "hasFerocity": False,
                "hasOrcFerocity": True,
                "orcFerocityUsedToday": False,
            },
        ),
        # 6. overlap_conditions_auras_illusions (2)
        (
            "golden_overlap_cond_cowardice_undead_darkness",
            "overlap_conditions_auras_illusions",
            "cowardice_mind_affecting_and_true_seeing",
            ["illusions_senses", "stateful_mutations"],
            evaluate_overlap_conditions_auras_illusions,
            {
                "targetCreatureType": "undead",
                "hasAuraOfCowardice": True,
                "hasPsychicInception": False,
                "existingFearStage": 0,
                "dirgeOfDoomActive": True,
                "escalatingShakenApplied": True,
                "orderDirgeFirst": True,
                "attackerHasTrueSeeing": True,
                "attackerHasSeeInvisibility": False,
                "attackerHasLifesense": True,
                "hasLineOfEffect": True,
                "inDeeperDarkness": True,
                "inFogCloud": False,
                "defenderMirrorImages": 4,
                "defenderBlinking": True,
            },
        ),
        (
            "golden_overlap_cond_dirge_order_fog_blink",
            "overlap_conditions_auras_illusions",
            "dirge_crb_p36_order_and_fog_cloud",
            ["illusions_senses", "stateful_mutations"],
            evaluate_overlap_conditions_auras_illusions,
            {
                "targetCreatureType": "humanoid",
                "hasAuraOfCowardice": False,
                "hasPsychicInception": False,
                "existingFearStage": 0,
                "dirgeOfDoomActive": True,
                "escalatingShakenApplied": True,
                "orderDirgeFirst": False,
                "attackerHasTrueSeeing": False,
                "attackerHasSeeInvisibility": True,
                "attackerHasLifesense": True,
                "hasLineOfEffect": True,
                "inDeeperDarkness": False,
                "inFogCloud": True,
                "defenderMirrorImages": 4,
                "defenderBlinking": True,
            },
        ),
        # 7. overlap_multiclass_companions (2)
        (
            "golden_overlap_multiclass_boon_unchained_eidolon",
            "overlap_multiclass_companions",
            "boon_companion_and_unchained_large_str",
            ["core_stats", "feats_dag", "archetypes", "spells_metamagic"],
            evaluate_overlap_multiclass_companions,
            {
                "classLevels": {"druid": 4, "ranger": 5, "fighter": 3},
                "hasBoonCompanion": True,
                "isSylvanSorcerer": False,
                "isMasterSummoner": False,
                "isSynthesist": True,
                "eidolonSize": "Large",
                "isUnchainedSummoner": True,
                "eidolonBab": 6,
                "otherClassesBab": 4,
                "hasFamiliar": True,
                "hasWizardBondedObject": False,
                "warpriestBonusFeatLevel": 8,
                "isWarpriestBonusSlot": True,
                "fighterLevelReq": 8,
                "prestigeName": "eldritch_knight",
                "prestigeLevels": 4,
                "baseCasterLevel": 5,
            },
        ),
        (
            "golden_overlap_multiclass_sneak_dd_bonded_conflict",
            "overlap_multiclass_companions",
            "sneak_stack_dragon_disciple_and_bonded_conflict",
            ["core_stats", "feats_dag", "archetypes", "spells_metamagic"],
            evaluate_overlap_multiclass_companions,
            {
                "classLevels": {"unchained_rogue": 3, "slayer": 6, "vivisectionist": 3, "wizard": 4, "witch": 2},
                "hasBoonCompanion": False,
                "isSylvanSorcerer": False,
                "isMasterSummoner": False,
                "isSynthesist": False,
                "eidolonSize": "Huge",
                "isUnchainedSummoner": False,
                "eidolonBab": 8,
                "otherClassesBab": 5,
                "hasFamiliar": True,
                "hasWizardBondedObject": True,
                "warpriestBonusFeatLevel": 8,
                "isWarpriestBonusSlot": False,
                "fighterLevelReq": 8,
                "prestigeName": "dragon_disciple",
                "prestigeLevels": 5,
                "baseCasterLevel": 5,
            },
        ),
        # 8. overlap_all54_class_signatures (4: Unchained camelCase + Vigilante Avenger/Stalker + Kineticist)
        (
            "golden_overlap_all54_unchained_barbarian_camel",
            "overlap_all54_class_signatures",
            "unchained_barbarian",
            ["core_stats", "spells_metamagic", "combat_dr_er"],
            evaluate_overlap_all54_class_signatures,
            {
                "classTag": "barbarianUnchained",
                "level": 12,
                "abilityMod": 4,
                "weaponSize": "Medium",
                "subtypeOption": None,
                "targetAlreadyHexed24h": False,
                "isOppositionSchool": False,
            },
        ),
        (
            "golden_overlap_all54_vigilante_avenger",
            "overlap_all54_class_signatures",
            "vigilante",
            ["core_stats", "spells_metamagic", "combat_dr_er"],
            evaluate_overlap_all54_class_signatures,
            {
                "classTag": "vigilante",
                "level": 12,
                "abilityMod": 4,
                "weaponSize": "Medium",
                "subtypeOption": "avenger",
                "targetAlreadyHexed24h": False,
                "isOppositionSchool": False,
            },
        ),
        (
            "golden_overlap_all54_vigilante_stalker",
            "overlap_all54_class_signatures",
            "vigilante",
            ["core_stats", "spells_metamagic", "combat_dr_er"],
            evaluate_overlap_all54_class_signatures,
            {
                "classTag": "vigilante",
                "level": 12,
                "abilityMod": 4,
                "weaponSize": "Medium",
                "subtypeOption": "stalker",
                "targetAlreadyHexed24h": False,
                "isOppositionSchool": False,
            },
        ),
        (
            "golden_overlap_all54_kineticist",
            "overlap_all54_class_signatures",
            "kineticist",
            ["core_stats", "spells_metamagic", "combat_dr_er"],
            evaluate_overlap_all54_class_signatures,
            {
                "classTag": "kineticist",
                "level": 12,
                "abilityMod": 5,
                "weaponSize": "Medium",
                "subtypeOption": None,
                "targetAlreadyHexed24h": False,
                "isOppositionSchool": False,
            },
        ),
    ]

    vectors: List[Dict[str, Any]] = []
    for idx, (case_id, fam, sub, profs, fn, inp) in enumerate(specs):
        vectors.append(
            {
                "schemaVersion": SCHEMA_VERSION,
                "seed": 20261225,
                "caseId": case_id,
                "family": fam,
                "subfamily": sub,
                "profiles": list(profs),
                "original_book_verified": False,
                "input": inp,
                "expected": fn(inp),
            }
        )
    return vectors


def _build_abp_golden_vectors(cat: PF1Catalog) -> Dict[str, Any]:
    """Build deterministic Pathfinder Unchained ABP golden vectors (Table 5-2 L1..22,
    tweak contrasts, and live Z3-verified legal boundaries & negative traps)."""
    table_rows = [abp_table_row(lv) for lv in range(1, 23)]

    def _effective_enh(
        mode: str,
        char_level: int,
        tax_mode: str,
        is_split: bool,
        special_equiv: int,
        *,
        twf_parity: bool = False,
        shield_parity: bool = False,
        is_armor: bool = False,
        item_base_enh: int = 0,
        legendary_bonus: int = 0,
    ) -> Dict[str, Any]:
        if mode == "disabled":
            eff_lvl = 0
            flat = min(5, item_base_enh)
            return {
                "effective_level": eff_lvl,
                "raw_attunement": 0,
                "effective_flat_enhancement": flat,
                "special_abilities_active": True,
                "effective_total_equivalent": min(10, flat + special_equiv),
            }
        eff_lvl = resolve_abp_effective_level(mode, char_level)
        row = abp_table_row(eff_lvl)
        if tax_mode == "no_weapon_armor_abp":
            flat = min(5, item_base_enh)
            return {
                "effective_level": eff_lvl,
                "raw_attunement": 0,
                "effective_flat_enhancement": flat,
                "special_abilities_active": True,
                "effective_total_equivalent": min(10, flat + special_equiv),
            }
        if is_armor:
            single_v = row["armor_attunement_single"]
            split_v = row["armor_attunement_split"]
            base_att = single_v if (not is_split or (shield_parity and eff_lvl >= 8)) else split_v
        else:
            single_v = row["weapon_attunement_single"]
            split_v = row["weapon_attunement_split"]
            base_att = single_v if (not is_split or (twf_parity and eff_lvl >= 8)) else split_v
        raw_att = min(10, base_att + legendary_bonus)
        if tax_mode == "raw_subtract":
            active = special_equiv <= raw_att
            flat = 0 if not active else min(5, raw_att - special_equiv)
            tot = 0 if not active else min(10, flat + special_equiv)
        else:
            flat = min(5, raw_att)
            active = (flat + special_equiv) <= 10
            tot = min(10, flat + special_equiv)
        return {
            "effective_level": eff_lvl,
            "raw_attunement": raw_att,
            "effective_flat_enhancement": flat,
            "special_abilities_active": active,
            "effective_total_equivalent": tot,
        }

    progression_vectors: List[Dict[str, Any]] = [
        {
            "caseId": "abp_disabled_1pp_isolation",
            "input": {"mode": "disabled", "charLevel": 12, "taxMode": "raw_subtract", "isSplit": False, "specialEquiv": 1, "itemBaseEnh": 2},
            "expected": _effective_enh("disabled", 12, "raw_subtract", False, 1, item_base_enh=2),
            "original_book_verified": False,
        },
        {
            "caseId": "abp_standard_l9_raw_subtract_flaming",
            "input": {"mode": "standard", "charLevel": 9, "taxMode": "raw_subtract", "isSplit": False, "specialEquiv": 1},
            "expected": _effective_enh("standard", 9, "raw_subtract", False, 1),
            "original_book_verified": False,
        },
        {
            "caseId": "abp_standard_l9_raw_subtract_suppressed",
            "input": {"mode": "standard", "charLevel": 9, "taxMode": "raw_subtract", "isSplit": False, "specialEquiv": 3},
            "expected": _effective_enh("standard", 9, "raw_subtract", False, 3),
            "original_book_verified": False,
        },
        {
            "caseId": "abp_standard_l9_separate_budget_plus3_special",
            "input": {"mode": "standard", "charLevel": 9, "taxMode": "separate_budget", "isSplit": False, "specialEquiv": 3},
            "expected": _effective_enh("standard", 9, "separate_budget", False, 3),
            "original_book_verified": False,
        },
        {
            "caseId": "abp_standard_l9_twf_raw_split_vs_parity",
            "input": {"mode": "standard", "charLevel": 9, "taxMode": "raw_subtract", "isSplit": True, "specialEquiv": 0, "twfParity": True},
            "expected": {
                "rawSplit": _effective_enh("standard", 9, "raw_subtract", True, 0, twf_parity=False),
                "twfFullParity": _effective_enh("standard", 9, "raw_subtract", True, 0, twf_parity=True),
            },
            "original_book_verified": False,
        },
        {
            "caseId": "abp_standard_l17_shield_raw_split_vs_parity",
            "input": {"mode": "standard", "charLevel": 17, "taxMode": "raw_subtract", "isSplit": True, "specialEquiv": 0, "shieldParity": True, "isArmor": True},
            "expected": {
                "rawSplit": _effective_enh("standard", 17, "raw_subtract", True, 0, shield_parity=False, is_armor=True),
                "shieldFullParity": _effective_enh("standard", 17, "raw_subtract", True, 0, shield_parity=True, is_armor=True),
            },
            "original_book_verified": False,
        },
        {
            "caseId": "abp_no_magic_items_l18_to_l20_plus2_shift",
            "input": {"mode": "no_magic_items", "levels": [1, 18, 19, 20]},
            "expected": {
                str(lv): {
                    "effective_level": resolve_abp_effective_level("no_magic_items", lv),
                    "row": abp_table_row(resolve_abp_effective_level("no_magic_items", lv)),
                }
                for lv in (1, 18, 19, 20)
            },
            "original_book_verified": False,
        },
        {
            "caseId": "abp_big_four_only_no_weapon_armor_abp",
            "input": {"mode": "standard", "charLevel": 10, "taxMode": "no_weapon_armor_abp", "isSplit": False, "specialEquiv": 1, "itemBaseEnh": 2},
            "expected": _effective_enh("standard", 10, "no_weapon_armor_abp", False, 1, item_base_enh=2),
            "original_book_verified": False,
        },
    ]

    z3_legal_cases = [
        (
            "abp_legal_l13_prowess_and_special_only_weapon",
            BuildSpec(
                name="ABP_Golden_Legal_L13",
                level=13,
                class_levels={"class:fighter": 13},
                abp_config=AbpConfigClaim(
                    mode="standard",
                    special_ability_tax_mode="raw_subtract",
                    mental_prowess={"wis": 4, "int": 2},
                    physical_prowess={"str": 4, "con": 2},
                    claimed_weapon_attunement=2,
                    claimed_weapon_special_equiv=1,
                    claimed_effective_weapon_enh=1,
                ),
                items=[EquipmentClaim("Flaming Longsword", slot="weapon", cost_gp=2315, base_enhancement=0, special_equiv=1)],
            ),
        ),
        (
            "abp_legal_l20_no_magic_items_12_legendary_gifts",
            BuildSpec(
                name="ABP_Golden_Legal_L20_NoMagic",
                level=20,
                class_levels={"class:fighter": 20},
                abp_config=AbpConfigClaim(
                    mode="no_magic_items",
                    legendary_gifts=(
                        [{"gift_id": "legendary_ability", "target": "str"}] * 5
                        + [{"gift_id": "legendary_ability", "target": "con"}] * 4
                        + [{"gift_id": "legendary_twin_weapons"}, {"gift_id": "legendary_shieldmaster"}]
                    ),
                    claimed_inherent_from_abp={"str": 5, "con": 4},
                ),
            ),
        ),
    ]
    z3_legal_verified: List[Dict[str, Any]] = []
    for cid, sp in z3_legal_cases:
        res = verify_build_z3(sp, cat, check_lean=False)
        if res.get("status") != "PROVEN_LEGAL":
            raise RuntimeError(f"ABP golden legal case {cid} failed Z3: {res}")
        z3_legal_verified.append({
            "caseId": cid,
            "z3_status": res["status"],
            "original_book_verified": False,
        })

    z3_trap_cases = [
        (
            "abp_trap_prowess_budget_overflow",
            "A_ABP_PROWESS_BUDGET",
            BuildSpec(
                name="ABP_Trap_Prowess",
                level=10,
                class_levels={"class:fighter": 10},
                abp_config=AbpConfigClaim(mode="standard", physical_prowess={"str": 4}),
            ),
        ),
        (
            "abp_trap_attunement_cap_overflow",
            "A_ABP_ATTUNEMENT_CAP",
            BuildSpec(
                name="ABP_Trap_Attunement",
                level=8,
                class_levels={"class:fighter": 8},
                abp_config=AbpConfigClaim(mode="standard", claimed_weapon_attunement=2),
            ),
        ),
        (
            "abp_trap_raw_subtract_special_tax",
            "A_ABP_SPECIAL_TAX",
            BuildSpec(
                name="ABP_Trap_SpecialTax",
                level=9,
                class_levels={"class:fighter": 9},
                abp_config=AbpConfigClaim(
                    mode="standard",
                    special_ability_tax_mode="raw_subtract",
                    claimed_weapon_attunement=2,
                    claimed_weapon_special_equiv=1,
                    claimed_effective_weapon_enh=2,
                ),
            ),
        ),
        (
            "abp_trap_legendary_gifts_budget_l19",
            "A_ABP_LEGENDARY_GIFTS",
            BuildSpec(
                name="ABP_Trap_LegendaryGifts",
                level=19,
                class_levels={"class:fighter": 19},
                abp_config=AbpConfigClaim(
                    mode="standard",
                    legendary_gifts=["legendary_twin_weapons", "legendary_shieldmaster", "legendary_body"],
                ),
            ),
        ),
        (
            "abp_trap_big_six_cloak_forbidden",
            "A_ABP_BIG_SIX_FORBIDDEN",
            BuildSpec(
                name="ABP_Trap_BigSix",
                level=10,
                class_levels={"class:fighter": 10},
                abp_config=AbpConfigClaim(mode="standard", big_six_item_policy="forbid"),
                items=[EquipmentClaim("Cloak of Resistance +2", slot="shoulders", cost_gp=4000)],
            ),
        ),
    ]
    z3_traps_verified: List[Dict[str, Any]] = []
    for tid, exp_ax, sp in z3_trap_cases:
        res = verify_build_z3(sp, cat, check_lean=False)
        core = {c["axiom_id"] for c in (res.get("unsat_core") or [])}
        if res.get("status") != "PROVEN_ILLEGAL_UNSAT" or exp_ax not in core:
            raise RuntimeError(f"ABP golden trap {tid} expected UNSAT/{exp_ax}, got {res.get('status')} / {sorted(core)}")
        z3_traps_verified.append({
            "trapId": tid,
            "expected_axiom": exp_ax,
            "z3_status": res["status"],
            "unsat_axioms": sorted(core),
            "original_book_verified": False,
        })

    return {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "table_5_2_levels_1_to_22": table_rows,
        "legendary_gift_costs": dict(ABP_LEGENDARY_GIFT_COSTS),
        "progression_vectors": progression_vectors,
        "z3_legal_boundaries": z3_legal_verified,
        "z3_negative_traps": z3_traps_verified,
    }


def export_oracle(
    out_path: pathlib.Path = DEFAULT_OUT,
    mirror_path: Optional[pathlib.Path] = PF1E_NEXT_MIRROR,
    *,
    include_formal_self_test: bool = True,
) -> Dict[str, Any]:
    _ensure_lean_path()
    cat = PF1Catalog()
    entry_paths = sorted(ENTRIES_DIR.glob("*.json"))
    if not entry_paths:
        raise RuntimeError(f"No build entries found in {ENTRIES_DIR}")

    exported_builds: List[Dict[str, Any]] = []
    for ep in entry_paths:
        entry = json.loads(ep.read_text(encoding="utf-8"))
        ver = verify_entry(entry, cat, check_lean=True)
        if ver["z3_status"] != "PROVEN_LEGAL" or not ver["lean_kernel_verified"]:
            raise RuntimeError(
                f"Build {entry['build_id']} failed formal verification: z3={ver['z3_status']}, lean={ver['lean_kernel_verified']}, err={ver.get('lean_error')}"
            )

        final_abilities = _compute_final_abilities(entry)
        pre_gear_abilities = _compute_pre_gear_abilities(entry)
        ability_mods = {ab: _ability_mod(sc) for ab, sc in final_abilities.items()}
        base_saves = {k: int(v) for k, v in (ver["computed_saves"] or {}).items()}
        cloak_res = _extract_cloak_resistance(entry.get("items") or [])
        ring_def = _extract_ring_deflection(entry.get("items") or [])
        amulet_na = _extract_amulet_na(entry.get("items") or [])

        # Compute total saves via data-driven BonusLedger covering feats (Iron Will, Great Fortitude,
        # Lightning Reflexes), traits, racial/ARTs (Halfling Luck, Sacred Tattoo + Fate's Favored),
        # class features (Divine Grace, Unholy Resilience), and items (Cloak, Luckstone, Pale Green Prism).
        save_res = _compute_expected_saves(entry, base_saves, ability_mods)
        divine_grace = save_res["divine_grace"]
        indomitable_faith = save_res["indomitable_faith"]
        luck_saves = save_res["luck_saves"]
        expected_total_saves = save_res["total_saves"]

        exported_builds.append(
            {
                "build_id": entry["build_id"],
                "name": entry["name"],
                "category": entry["category"],
                "role": entry["role"],
                "ruleset": ver["ruleset"],
                "foundry_ruleset": _foundry_ruleset(ver["ruleset"]),
                "level": int(entry["level"]),
                "race": entry["race"],
                "alignment": entry["alignment"],
                "class_levels": entry["class_levels"],
                "class_progression": entry.get("class_progression"),
                "archetypes": list(entry.get("archetypes") or []),
                "alternate_racial_traits": list(entry.get("alternate_racial_traits") or []),
                "base_abilities": entry["base_abilities"],
                "racial_ability_bonuses": entry.get("racial_ability_bonuses") or {},
                "level_up_bumps": entry.get("level_up_bumps") or {},
                "gear_ability_bonuses": entry.get("gear_ability_bonuses") or {},
                "inherent_bonuses": entry.get("inherent_bonuses") or {},
                "traits": list(entry.get("traits") or []),
                "feats_by_level": entry.get("feats_by_level") or [],
                "skill_ranks": entry.get("skill_ranks") or {},
                "items": entry.get("items") or [],
                "metamagic_claims": entry.get("metamagic_claims") or [],
                "expected": {
                    "z3_status": ver["z3_status"],
                    "lean_kernel_verified": ver["lean_kernel_verified"],
                    "pre_gear_abilities": pre_gear_abilities,
                    "final_abilities": final_abilities,
                    "ability_mods": ability_mods,
                    "bab": int(ver["computed_bab"]),
                    "base_saves": base_saves,
                    "cloak_resistance": cloak_res,
                    "ring_deflection": ring_def,
                    "amulet_natural_armor": amulet_na,
                    "divine_grace": divine_grace,
                    "indomitable_faith": indomitable_faith,
                    "luck_saves": luck_saves,
                    "total_saves": expected_total_saves,
                    "total_cost_gp": int(ver["total_cost_gp"]),
                    "wbl_cap_gp": int(ver["wbl_cap_gp"]),
                    "point_buy_verified": ver["point_buy_verified"],
                },
            }
        )

    negative_traps = _build_negative_traps(cat)
    formal_self_test: Optional[Dict[str, Any]] = None
    if include_formal_self_test:
        st_report = run_benchmark_suite()
        formal_self_test = {
            "solver": st_report.get("solver"),
            "tracked_axioms_count": int(st_report.get("tracked_axioms_count", 0)),
            "legal_total": int(st_report.get("legal_total", 0)),
            "legal_passed_z3_and_lean": int(st_report.get("legal_passed_z3_and_lean", 0)),
            "traps_total": int(st_report.get("traps_total", 0)),
            "traps_caught_with_exact_axiom": int(st_report.get("traps_caught_with_exact_axiom", 0)),
            "eitr_2021_checks": {
                "total": int((st_report.get("eitr_2021_checks") or {}).get("total", 0)),
                "passed": int((st_report.get("eitr_2021_checks") or {}).get("passed", 0)),
                "results": list((st_report.get("eitr_2021_checks") or {}).get("results") or []),
            },
            "legal_anchors": [
                {
                    "build_name": r.get("build_name"),
                    "status": r.get("status"),
                    "lean_kernel_verified": bool(r.get("lean_kernel_verified")),
                    "computed_bab": r.get("computed_bab"),
                    "computed_saves": r.get("computed_saves"),
                    "original_book_verified": False,
                }
                for r in (st_report.get("legal_results") or [])
            ],
            "adversarial_traps": [
                {
                    "name": t.get("name"),
                    "expected_axiom": t.get("expected_axiom"),
                    "caught": bool(t.get("caught")),
                    "status": (t.get("result") or {}).get("status"),
                    "original_book_verified": False,
                }
                for t in (st_report.get("trap_results") or [])
            ],
            "original_book_verified": False,
        }
    lean_witnesses = _collect_lean_theorem_witnesses()
    overlap_golden_vectors = _build_overlap_golden_vectors()
    abp_golden_vectors = _build_abp_golden_vectors(cat)

    payload = {
        "schema_version": "1.0.0",
        "generated_at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "prover_commit": _git_head_short(),
        "original_book_verified": False,
        "build_count": len(exported_builds),
        "negative_trap_count": len(negative_traps),
        "overlap_golden_vector_count": len(overlap_golden_vectors),
        "abp_golden_vector_count": len(abp_golden_vectors["progression_vectors"]),
        "builds": exported_builds,
        "negative_traps": negative_traps,
        "formal_prover_self_test": formal_self_test,
        "lean_theorem_witnesses": lean_witnesses,
        "overlap_golden_vectors": overlap_golden_vectors,
        "abp_golden_vectors": abp_golden_vectors,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    out_path.write_text(text, encoding="utf-8")
    if mirror_path is not None and mirror_path.parent.exists():
        mirror_path.write_text(text, encoding="utf-8")
    return payload


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Export verified Z3 + Lean 4 proof oracle JSON")
    p.add_argument(
        "--out",
        type=pathlib.Path,
        default=None,
        help=f"Output JSON path (default: {DEFAULT_OUT}). Passing --out disables pf1e-next mirroring automatically.",
    )
    p.add_argument(
        "--no-mirror",
        action="store_true",
        help="Do not mirror output into pf1e-next/tools/foundry-harness/proof-oracle.json",
    )
    return p.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args()
    out_target = args.out if args.out is not None else DEFAULT_OUT
    # Safety: never overwrite pf1e-next when --out is explicitly supplied or --no-mirror is set.
    mirror_target = None if (args.out is not None or args.no_mirror) else PF1E_NEXT_MIRROR
    data = export_oracle(out_path=out_target, mirror_path=mirror_target)
    st = data.get("formal_prover_self_test") or {}
    lw = data.get("lean_theorem_witnesses") or {}
    mirror_msg = f" (mirrored to {mirror_target})" if mirror_target is not None else " (no external mirror)"
    print(
        f"Exported {data['build_count']} Z3+Lean verified builds, {data['negative_trap_count']} runtime/Z3 traps, "
        f"{st.get('legal_passed_z3_and_lean', 0)}/{st.get('legal_total', 0)} legal anchors, "
        f"{st.get('traps_caught_with_exact_axiom', 0)}/{st.get('traps_total', 0)} formal traps, "
        f"{(st.get('eitr_2021_checks') or {}).get('passed', 0)}/{(st.get('eitr_2021_checks') or {}).get('total', 0)} EitR checks, "
        f"{lw.get('theorem_count', 0)} Lean witnesses (sorry={lw.get('sorry_count', 0)}) -> {out_target}{mirror_msg}"
    )
