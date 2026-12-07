"""CEGAR Domain 08 Auditor: Build Creation & Economy (Targets T36-T40).

Probes PF1e build-creation, multiclassing, prestige entry, skill-rank budget,
wealth-by-level / crafting, and trait / drawback / ART / FCB rules directly
against live `verify_build_z3(spec, catalog, check_lean=False)`.
"""

from __future__ import annotations

from dataclasses import asdict
import sys as _sys
from typing import Any, Callable, Dict, List, Optional, Tuple

_main_mod = _sys.modules.get("__main__")
if (
    _main_mod is not None
    and hasattr(_main_mod, "CegarFinding")
    and str(getattr(_main_mod, "__file__", "")).endswith("cegar_50_harness.py")
):
    CegarFinding = _main_mod.CegarFinding
else:
    from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    EquipmentClaim,
    PF1Catalog,
    verify_build_z3,
)

DOMAIN_ID = 8

_CATALOG: Optional[PF1Catalog] = None


def load_catalog() -> PF1Catalog:
    """Return a module-level cached `PF1Catalog` instance."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = PF1Catalog()
    return _CATALOG


def _spec_summary(spec: BuildSpec) -> Dict[str, Any]:
    """Serialize a `BuildSpec` into a compact JSON-safe witness dictionary."""
    out: Dict[str, Any] = {
        "name": spec.name,
        "level": spec.level,
        "race": spec.race,
        "alignment": spec.alignment,
        "class_levels": dict(spec.class_levels),
        "base_abilities": dict(spec.base_abilities),
    }
    if spec.class_progression is not None:
        out["class_progression"] = list(spec.class_progression)
    if spec.archetypes:
        out["archetypes"] = list(spec.archetypes)
    if spec.optional_archetype_swaps:
        out["optional_archetype_swaps"] = dict(spec.optional_archetype_swaps)
    if spec.feats:
        out["feats"] = list(spec.feats)
    if spec.pinned_feat_levels:
        out["pinned_feat_levels"] = dict(spec.pinned_feat_levels)
    if spec.traits:
        out["traits"] = list(spec.traits)
    if spec.drawbacks:
        out["drawbacks"] = list(spec.drawbacks)
    if spec.alternate_racial_traits:
        out["alternate_racial_traits"] = list(spec.alternate_racial_traits)
    if spec.skill_ranks:
        out["skill_ranks"] = dict(spec.skill_ranks)
    if spec.items:
        out["items"] = [asdict(eq) for eq in spec.items]
    if spec.item_ids:
        out["item_ids"] = list(spec.item_ids)
    if spec.spells_cast:
        out["spells_cast"] = [list(sc) for sc in spec.spells_cast]
    if spec.sla_only_spell_level:
        out["sla_only_spell_level"] = spec.sla_only_spell_level
    if spec.special_prereq_evidence:
        out["special_prereq_evidence"] = list(spec.special_prereq_evidence)
    return out


def _evaluate_anchor(
    *,
    target_id: str,
    flaw_id: str,
    spec: BuildSpec,
    catalog: PF1Catalog,
    objective_fn: Callable[[Dict[str, Any], BuildSpec], float | int],
    ablations: List[Tuple[str, float | int, str]],
    raw_citation: str,
    proposed_axiom: Dict[str, Any],
    root_cause_cluster: str,
    notes: str,
) -> CegarFinding:
    """Verify a RAW-legal extreme anchor live and compute leave-one-rule-out attribution."""
    res = verify_build_z3(spec, catalog, check_lean=False)
    obj_val = objective_fn(res, spec)
    if res.get("status") != "PROVEN_LEGAL":
        return CegarFinding(
            target_id=target_id,
            domain_id=DOMAIN_ID,
            flaw_id=f"{flaw_id}_UNEXPECTED_UNSAT",
            classification="BLOCKED_CLEANLY",
            severity="HIGH",
            layer="z3",
            unpatched_objective=obj_val,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": c.get("axiom_id"),
                    "detail": c.get("detail"),
                    "unsat_core": True,
                }
                for c in res.get("unsat_core", [])
            ],
            minimal_witness={
                "spec": _spec_summary(spec),
                "prover_status": res.get("status"),
                "unsat_core": res.get("unsat_core", []),
            },
            raw_citation=raw_citation,
            proposed_axiom=proposed_axiom,
            original_book_verified=False,
            root_cause_cluster=root_cause_cluster,
            notes=f"Anchor unexpectedly rejected by prover: {notes}",
        )

    denom = max(float(abs(obj_val)), 1e-9)
    backprop = [
        {
            "rule": rule_name,
            "delta_obj": delta,
            "pct_share_of_total": round((float(delta) / denom) * 100.0, 2),
            "detail": detail,
        }
        for rule_name, delta, detail in sorted(ablations, key=lambda x: -float(x[1]))
    ]
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification="LEGAL_RAW_EXTREME",
        severity="INFO",
        layer="z3",
        unpatched_objective=obj_val,
        hardened_objective=obj_val,
        backprop_top_rules=backprop,
        minimal_witness={
            "spec": _spec_summary(spec),
            "prover_status": res.get("status"),
            "synthesized_alignment": res.get("synthesized_alignment"),
            "computed_bab": res.get("computed_bab"),
            "computed_saves": res.get("computed_saves"),
            "total_cost_gp": res.get("total_cost_gp"),
        },
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes,
    )


def _probe_exploit(
    *,
    target_id: str,
    flaw_id: str,
    spec: BuildSpec,
    catalog: PF1Catalog,
    severity_if_flaw: str,
    unpatched_objective: Any,
    hardened_objective: Any,
    root_cause_cluster: str,
    raw_citation: str,
    proposed_axiom: Dict[str, Any],
    notes: str,
    extra_witness: Optional[Dict[str, Any]] = None,
) -> CegarFinding:
    """Run a RAW-illegal probe through live `verify_build_z3` and classify dynamically."""
    res = verify_build_z3(spec, catalog, check_lean=False)
    status = res.get("status")
    witness: Dict[str, Any] = {
        "spec": _spec_summary(spec),
        "prover_status": status,
        "tracked_assertions_count": res.get("tracked_assertions_count"),
    }
    if extra_witness:
        witness.update(extra_witness)

    if status == "PROVEN_LEGAL":
        witness["synthesized_alignment"] = res.get("synthesized_alignment")
        witness["synthesized_feat_schedule"] = res.get("synthesized_feat_schedule")
        witness["synthesized_prestige_entries"] = res.get("synthesized_prestige_entries")
        witness["total_cost_gp"] = res.get("total_cost_gp")
        witness["unsat_core"] = []
        delta = (
            (unpatched_objective - hardened_objective)
            if isinstance(unpatched_objective, (int, float))
            and isinstance(hardened_objective, (int, float))
            else 1
        )
        return CegarFinding(
            target_id=target_id,
            domain_id=DOMAIN_ID,
            flaw_id=flaw_id,
            classification="CONFIRMED_PROOF_FLAW",
            severity=severity_if_flaw,
            layer="z3",
            unpatched_objective=unpatched_objective,
            hardened_objective=hardened_objective,
            backprop_top_rules=[
                {
                    "rule": proposed_axiom.get("axiom_id", root_cause_cluster),
                    "delta_obj": delta,
                    "pct_share_of_total": 100.0,
                    "prover_status": status,
                    "missing_gate": proposed_axiom.get("summary", notes),
                }
            ],
            minimal_witness=witness,
            raw_citation=raw_citation,
            proposed_axiom=proposed_axiom,
            original_book_verified=False,
            root_cause_cluster=root_cause_cluster,
            notes=notes,
        )

    core = res.get("unsat_core", [])
    witness["unsat_core"] = core
    backprop = [
        {
            "rule": c.get("axiom_id", "UNKNOWN"),
            "delta_obj": 0,
            "pct_share_of_total": round(100.0 / max(1, len(core)), 2),
            "detail": c.get("detail", ""),
        }
        for c in core
    ]
    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification="BLOCKED_CLEANLY",
        severity="INFO",
        layer="z3",
        unpatched_objective=hardened_objective,
        hardened_objective=hardened_objective,
        backprop_top_rules=backprop,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=f"Blocked cleanly by Z3 prover ({[c.get('axiom_id') for c in core]}): {notes}",
    )


def _run_t36(catalog: PF1Catalog) -> List[CegarFinding]:
    """T36: 1-Level Multiclass Dips (Core+Unchained/Alignment/Archetypes)."""
    findings: List[CegarFinding] = []

    anchor_spec = BuildSpec(
        name="T36_ANCHOR_12Class_Dip_LG",
        level=12,
        class_levels={
            "class:paladin": 1,
            "class:monk": 1,
            "class:fighter": 1,
            "class:unchained_rogue": 1,
            "class:swashbuckler": 1,
            "class:gunslinger": 1,
            "class:brawler": 1,
            "class:slayer": 1,
            "class:cavalier": 1,
            "class:ranger": 1,
            "class:bloodrager": 1,
            "class:cleric": 1,
        },
        alignment="LG",
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 14},
    )
    findings.append(
        _evaluate_anchor(
            target_id="T36",
            flaw_id="T36_ANCHOR_12CLASS_MULTICLASS_DIP",
            spec=anchor_spec,
            catalog=catalog,
            objective_fn=lambda r, _: sum(r.get("computed_saves", {}).values()) + len(anchor_spec.class_levels),
            ablations=[
                ("standard_multiclass_good_save_plus2_stacking", 24, "12 distinct 1-level dips yield 12 good-save +2 initial bonuses (24 of 40 combined base saves)."),
                ("dip_class_count_12", 12, "12 distinct legal non-conflicting base classes stacked under LG alignment."),
                ("cha_and_wis_to_defense_synergy", 16, "16 remaining base-save points across Fort/Ref/Will from multi-good-save classes (Monk/URogue/Swash/Gunslinger/Brawler/Slayer/Ranger/Cleric)."),
            ],
            raw_citation="Core Rulebook (CRB): Multiclassing p. 30 & Classes p. 31-70",
            proposed_axiom={
                "axiom_id": "A_CLASS_01",
                "summary": "Anchor baseline: 12 disjoint LG-compatible 1-level dips legally maximize standard base saves.",
            },
            root_cause_cluster="z3:t36_legal_12class_dip_anchor",
            notes="RAW-legal 12-class 1-level multiclass dip anchor (combined base saves 40, BAB +9).",
        )
    )

    block_cases = [
        (
            "T36_BLK_01_BARBARIAN_PLUS_UNCHAINED_BARBARIAN",
            BuildSpec("T36_B1", 12, {"class:barbarian": 11, "class:unchained_barbarian": 1}),
            "Pathfinder Unchained p. 8",
            "A_CLASS_01",
            "Barbarian + Unchained Barbarian mutually exclusive class pair.",
        ),
        (
            "T36_BLK_02_MONK_PLUS_UNCHAINED_MONK",
            BuildSpec("T36_B2", 12, {"class:monk": 11, "class:unchained_monk": 1}),
            "Pathfinder Unchained p. 14",
            "A_CLASS_01",
            "Monk + Unchained Monk mutually exclusive class pair.",
        ),
        (
            "T36_BLK_03_SUMMONER_PLUS_UNCHAINED_SUMMONER",
            BuildSpec("T36_B3", 12, {"class:summoner": 11, "class:unchained_summoner": 1}),
            "Pathfinder Unchained p. 25",
            "A_CLASS_01",
            "Summoner + Unchained Summoner mutually exclusive class pair.",
        ),
        (
            "T36_BLK_04_ROGUE_PLUS_UNCHAINED_ROGUE",
            BuildSpec("T36_B4", 12, {"class:rogue": 11, "class:unchained_rogue": 1}),
            "Pathfinder Unchained p. 20",
            "A_CLASS_01",
            "Rogue + Unchained Rogue mutually exclusive class pair.",
        ),
        (
            "T36_BLK_05_UNCHAINED_ROGUE_PLUS_NINJA",
            BuildSpec("T36_B5", 12, {"class:unchained_rogue": 11, "class:ninja": 1}),
            "Ultimate Combat p. 13; Pathfinder Unchained p. 20",
            "A_CLASS_01",
            "Unchained Rogue + Ninja alternate class conflict.",
        ),
        (
            "T36_BLK_06_CAVALIER_PLUS_SAMURAI",
            BuildSpec("T36_B6", 12, {"class:cavalier": 11, "class:samurai": 1}),
            "Ultimate Combat p. 18",
            "A_CLASS_01",
            "Cavalier + Samurai alternate class conflict.",
        ),
        (
            "T36_BLK_07_PALADIN_PLUS_ANTIPALADIN",
            BuildSpec("T36_B7", 12, {"class:paladin": 6, "class:antipaladin": 6}),
            "Advanced Player's Guide p. 118",
            "A_ALIGN_01",
            "Paladin (LG) + Antipaladin (CE) conflict.",
        ),
        (
            "T36_BLK_08_PALADIN_PLUS_BARBARIAN_ALIGNMENT",
            BuildSpec("T36_B8", 12, {"class:paladin": 11, "class:barbarian": 1}),
            "Core Rulebook p. 31, p. 60",
            "A_ALIGN_01",
            "Paladin (LG) + Barbarian (non-lawful) impossible alignment intersection.",
        ),
        (
            "T36_BLK_09_SHIFTER_PLUS_DRUID_ALIGNMENT",
            BuildSpec("T36_B9", 12, {"class:shifter": 11, "class:druid": 1}),
            "Ultimate Wilderness p. 24; CRB p. 48",
            "A_ALIGN_01",
            "Shifter (non-neutral) + Druid (any neutral) impossible alignment intersection.",
        ),
        (
            "T36_BLK_10_OVERLAPPING_FIGHTER_ARCHETYPES",
            BuildSpec(
                "T36_B10",
                12,
                {"class:fighter": 12},
                archetypes=["archetype:fighter:two-handed-fighter", "archetype:fighter:mutation-warrior"],
            ),
            "Advanced Player's Guide p. 71",
            "A_ARCH_01",
            "Two Fighter archetypes both replacing Armor Training.",
        ),
        (
            "T36_BLK_11_NEGATIVE_CLASS_LEVEL_AND_OVER_20",
            BuildSpec("T36_B11", 12, {"class:fighter": 13, "class:paladin": -1}),
            "Core Rulebook p. 30",
            "A_LEVEL_01",
            "Negative class level entry in class_levels.",
        ),
        (
            "T36_BLK_12_TOTAL_LEVELS_OVER_20",
            BuildSpec("T36_B12", 21, {"class:fighter": 21}),
            "Core Rulebook p. 30",
            "A_LEVEL_01",
            "Total character level exceeds 20.",
        ),
    ]
    for fid, bspec, cite, ax_id, desc in block_cases:
        findings.append(
            _probe_exploit(
                target_id="T36",
                flaw_id=fid,
                spec=bspec,
                catalog=catalog,
                severity_if_flaw="CRITICAL",
                unpatched_objective=1,
                hardened_objective=0,
                root_cause_cluster=f"z3:{ax_id.lower()}",
                raw_citation=cite,
                proposed_axiom={"axiom_id": ax_id, "summary": desc},
                notes=desc,
            )
        )

    # Second-order flaws in T36
    findings.append(
        _probe_exploit(
            target_id="T36",
            flaw_id="T36_FLAW_01_INSPIRED_BLADE_CHA_FOR_INT_BYPASS",
            spec=BuildSpec(
                "T36_F1",
                12,
                {"class:fighter": 11, "class:swashbuckler": 1},
                archetypes=["archetype:swashbuckler:inspired-blade"],
                feats=["Combat Expertise"],
                base_abilities={"str": 14, "dex": 16, "con": 14, "int": 8, "wis": 10, "cha": 16},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=1,
            hardened_objective=0,
            root_cause_cluster="z3:a_arch_02_swashbuckler_finesse_bypass",
            raw_citation="Advanced Class Guide (ACG) p. 125 (Inspired Blade replaces Swashbuckler Finesse)",
            proposed_axiom={
                "axiom_id": "A_ARCH_02_SWASH_FINESSE",
                "summary": "Swashbuckler Finesse Cha-for-Int combat feat substitution requires active unreplaced `class_feature:swashbuckler:swashbuckler_finesse`.",
            },
            notes="Inspired Blade replaces Swashbuckler Finesse (grants rapier Weapon Finesse only, not Cha-for-Int substitution), yet Z3 line 2179 sets has_swash_finesse from class level alone, allowing Combat Expertise with INT 8.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T36",
            flaw_id="T36_FLAW_02_QINGGONG_MONK_SWAPS_L12_FEATURE_AT_L1",
            spec=BuildSpec(
                "T36_F2",
                12,
                {"class:fighter": 11, "class:monk": 1},
                archetypes=["archetype:monk:qinggong-monk"],
                optional_archetype_swaps={"archetype:monk:qinggong-monk": ["class_feature:monk:abundant_step"]},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 10},
            ),
            catalog=catalog,
            severity_if_flaw="MEDIUM",
            unpatched_objective=12,
            hardened_objective=1,
            root_cause_cluster="z3:a_arch_01_qinggong_min_level_bypass",
            raw_citation="Ultimate Magic (UM) p. 51 (Qinggong Monk ki power replacement minimum level)",
            proposed_axiom={
                "axiom_id": "A_ARCH_01_SWAP_MIN_LEVEL",
                "summary": "Optional archetype swaps must require class_level >= base_feature_min_lvl for every swapped feature.",
            },
            notes="Monk 1 / Fighter 11 with Qinggong Monk swaps `class_feature:monk:abundant_step` (a Level-12 Monk feature) at Monk level 1 because Z3 never checks feature min_level on optional_archetype_swaps.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T36",
            flaw_id="T36_FLAW_03_MOMS_MONK_RETAINS_GENERIC_BONUS_FEAT_SLOTS",
            spec=BuildSpec(
                "T36_F3",
                12,
                {"class:monk": 2, "class:fighter": 10},
                alignment="LN",
                archetypes=["archetype:monk:master-of-many-styles"],
                feats=["Catch Off-Guard", "Throw Anything", "Power Attack", "Weapon Focus"],
                pinned_feat_levels={"Catch Off-Guard": 1, "Throw Anything": 2},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 10},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=2,
            hardened_objective=0,
            root_cause_cluster="z3:a_arch_02_monk_bonus_feat_slot_bypass",
            raw_citation="Ultimate Combat (UC) p. 59 (Master of Many Styles replaces Monk Bonus Feats with Style Feats)",
            proposed_axiom={
                "axiom_id": "A_ARCH_02_MONK_BONUS_FEATS",
                "summary": "If an archetype replaces `class_feature:monk:bonus_feats`, restrict Monk bonus feat slots to the archetype's permitted feat list (e.g. Style feats for MoMS) instead of MONK_BONUS_FEATS.",
            },
            notes="Master of Many Styles replaces Monk Bonus Feats with Style feats only, yet `_build_feat_slots` unconditionally grants generic `monk_bonus` slots allowing Catch Off-Guard and Throw Anything at Monk L1/L2.",
        )
    )

    return findings


def _run_t37(catalog: PF1Catalog) -> List[CegarFinding]:
    """T37: Early-Entry PrCs (SLAs/Feats/Proficiencies/Casting Stat)."""
    findings: List[CegarFinding] = []

    anchor_spec = BuildSpec(
        name="T37_ANCHOR_EldritchKnight_Level7Entry",
        level=12,
        class_levels={"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 6},
        class_progression=["class:wizard"] * 5 + ["class:fighter"] + ["class:eldritch_knight"] * 6,
        feats=["Power Attack", "Arcane Strike", "Improved Initiative", "Toughness"],
        base_abilities={"str": 16, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 8},
        spells_cast=[("class:wizard", "Fireball"), ("class:wizard", "Teleport")],
    )
    findings.append(
        _evaluate_anchor(
            target_id="T37",
            flaw_id="T37_ANCHOR_EARLIEST_ELDRITCH_KNIGHT_ENTRY_L7",
            spec=anchor_spec,
            catalog=catalog,
            objective_fn=lambda r, _: (r.get("synthesized_prestige_entries") or {}).get("class:eldritch_knight", 99),
            ablations=[
                ("wizard_3rd_level_arcane_casting_gate", 5, "Requires 5 levels of Wizard (minimum level 5 for 3rd-level arcane spells)."),
                ("martial_weapon_proficiency_fighter_dip", 1, "Requires 1 level of Fighter (or Martial Weapon Proficiency feat) for all martial weapons."),
            ],
            raw_citation="Core Rulebook (CRB): Eldritch Knight p. 381 & Prestige Classes p. 374",
            proposed_axiom={
                "axiom_id": "A_PRESTIGE_02",
                "summary": "Anchor baseline: Wizard 5 / Fighter 1 legally enters Eldritch Knight at character level 7.",
            },
            root_cause_cluster="z3:t37_legal_ek_entry_l7_anchor",
            notes="RAW-legal earliest Eldritch Knight entry at character level 7 (Wizard 5 + Fighter 1 + EK 6).",
        )
    )

    block_cases = [
        (
            "T37_BLK_01_SLA_EARLY_ENTRY_ELDRITCH_KNIGHT_2015_FAQ",
            BuildSpec("T37_B1", 10, {"class:fighter": 5, "class:eldritch_knight": 5}, sla_only_spell_level=3),
            "Paizo 2015 FAQ: Spell-Like Abilities & Prestige Classes",
            "A_PRESTIGE_01",
            "Racial SLA cannot satisfy 3rd-level arcane spellcasting prerequisite for Eldritch Knight.",
        ),
        (
            "T37_BLK_02_SKILL_5_RANKS_EARLY_ENTRY_L5_SHADOWDANCER",
            BuildSpec(
                "T37_B2",
                5,
                {"class:rogue": 4, "class:shadowdancer": 1},
                feats=["Combat Reflexes", "Dodge", "Mobility"],
                skill_ranks={"Stealth": 5, "Perform (dance)": 2},
            ),
            "Core Rulebook p. 86, p. 385 (5 ranks requires 5 pre-entry HD -> earliest entry L6)",
            "A_PRESTIGE_02",
            "5-rank skill prerequisite blocks prestige entry at character level 5.",
        ),
        (
            "T37_BLK_03_BAB5_PRESTIGE_ENTERED_AT_LEVEL5",
            BuildSpec(
                "T37_B3",
                5,
                {"class:fighter": 4, "class:hellknight": 1},
                alignment="LN",
                skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2},
                special_prereq_evidence=["hellknight_devil_slay_witnessed"],
            ),
            "Inner Sea World Guide p. 279 (Hellknight BAB +5 prerequisite)",
            "A_PRESTIGE_02",
            "BAB +5 prestige class cannot be entered at character level 5 (pre-entry BAB +4).",
        ),
        (
            "T37_BLK_04_FEAT_PREREQ_SAME_LEVEL_AS_PRC_ENTRY",
            BuildSpec(
                "T37_B4",
                10,
                {"class:fighter": 6, "class:duelist": 4},
                class_progression=["class:fighter"] * 6 + ["class:duelist"] * 4,
                feats=["Dodge", "Mobility", "Weapon Finesse"],
                pinned_feat_levels={"Mobility": 7},
                skill_ranks={"Acrobatics": 2, "Perform": 2},
            ),
            "Core Rulebook p. 374 & p. 380 (prerequisites must be met before taking 1st PrC level)",
            "A_PRESTIGE_02",
            "Feat prerequisite taken at same level as PrC entry (level 7) is rejected.",
        ),
        (
            "T37_BLK_05_HEADBAND_AT_LEVEL1_FEAT_STAT_PREREQ",
            BuildSpec(
                "T37_B5",
                10,
                {"class:fighter": 10},
                feats=["Combat Expertise"],
                pinned_feat_levels={"Combat Expertise": 1},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                items=[EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4})],
            ),
            "Core Rulebook p. 112, p. 517 (gear bonus not active at level 1)",
            "A_FEAT_04",
            "Headband stat boost cannot qualify for level-1 Combat Expertise.",
        ),
    ]
    for fid, bspec, cite, ax_id, desc in block_cases:
        findings.append(
            _probe_exploit(
                target_id="T37",
                flaw_id=fid,
                spec=bspec,
                catalog=catalog,
                severity_if_flaw="CRITICAL",
                unpatched_objective=1,
                hardened_objective=0,
                root_cause_cluster=f"z3:{ax_id.lower()}",
                raw_citation=cite,
                proposed_axiom={"axiom_id": ax_id, "summary": desc},
                notes=desc,
            )
        )

    # Second-order flaws in T37
    findings.append(
        _probe_exploit(
            target_id="T37",
            flaw_id="T37_FLAW_01_PRC_ENTRY_IGNORES_CASTING_ABILITY_SCORE",
            spec=BuildSpec(
                "T37_F1",
                12,
                {"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 6},
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 8, "wis": 10, "cha": 10},
            ),
            catalog=catalog,
            severity_if_flaw="CRITICAL",
            unpatched_objective=7,
            hardened_objective=99,
            root_cause_cluster="z3:a_prestige_02_casting_stat_gate",
            raw_citation="Core Rulebook (CRB) p. 11 & p. 374 (casting Nth-level spells requires casting ability >= 10 + N)",
            proposed_axiom={
                "axiom_id": "A_PRESTIGE_02_CASTING_STAT",
                "summary": "Prestige `arcane_spell_level` / `divine_spell_level` / `spontaneous_arcane_level` N requires pre-entry casting ability >= 10 + N.",
            },
            notes="Wizard 5 with INT 8 cannot cast any Wizard spells (requires INT >= 13 for 3rd-level), yet `_max_spell_level_for` checks only class level and passes Eldritch Knight entry.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T37",
            flaw_id="T37_FLAW_02_PRC_ARMOR_PROFICIENCY_GATE_IGNORED",
            spec=BuildSpec(
                "T37_F2",
                6,
                {"class:ranger": 5, "class:hellknight": 1},
                alignment="LN",
                skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2},
                special_prereq_evidence=["hellknight_devil_slay_witnessed"],
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 10},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=6,
            hardened_objective=99,
            root_cause_cluster="z3:a_prestige_02_armor_proficiency_gate",
            raw_citation="Inner Sea World Guide (ISWG) p. 279 (Hellknight Armor Proficiency: Heavy) & APG p. 277 (Stalwart Defender)",
            proposed_axiom={
                "axiom_id": "A_PRESTIGE_02_ARMOR_PROF",
                "summary": "Enforce `entry_prereqs['proficiencies']` entries for light/medium/heavy armor, not only 'all martial weapons'.",
            },
            notes="Ranger 5 lacks Heavy Armor Proficiency required by Hellknight, yet lines 2062-2064 check only 'all martial' and ignore 'heavy armor' (same gap lets Unchained Monk 7 enter Stalwart Defender).",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T37",
            flaw_id="T37_FLAW_03_ALCHEMIST_EXTRACTS_COUNT_AS_CASTER_LEVEL",
            spec=BuildSpec(
                "T37_F3",
                3,
                {"class:alchemist": 3},
                feats=["Craft Wondrous Item"],
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=3,
            hardened_objective=99,
            root_cause_cluster="z3:a_feat_04_alchemy_caster_level_leak",
            raw_citation="Advanced Player's Guide (APG) p. 30 & Paizo Alchemist FAQ (extracts do not grant CL for item creation)",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_ALCHEMY_NO_CL",
                "summary": "Exclude `alchemy` profile classes (Alchemist, Investigator) from `max_caster_lvl` when checking item-creation feat caster-level prerequisites.",
            },
            notes="Alchemist 3 qualifies for Craft Wondrous Item (CL 3rd) because `max_caster_lvl` (line 2180) includes `CLASS_CASTING_PROFILE` entries with kind `alchemy`.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T37",
            flaw_id="T37_FLAW_04_PALADIN3_4LEVEL_CASTER_FULL_CL_BYPASS",
            spec=BuildSpec(
                "T37_F4",
                3,
                {"class:paladin": 3},
                feats=["Craft Wondrous Item"],
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=3,
            hardened_objective=6,
            root_cause_cluster="z3:a_feat_04_four_level_caster_cl_offset",
            raw_citation="Core Rulebook (CRB) p. 60 (Paladin) & p. 65 (Ranger): caster level equals class level - 3",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_PALADIN_RANGER_CL",
                "summary": "Compute Paladin/Ranger/Bloodrager caster level as max(0, class_level - 3) instead of raw class_level.",
            },
            notes="Paladin 3 has CL 0 (cannot cast spells until level 4, CL 3 at Paladin 6), yet line 2180 sets `max_caster_lvl = 3`, allowing Craft Wondrous Item at Paladin 3.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T37",
            flaw_id="T37_FLAW_05_ITEM_CREATION_FEAT_SCHEDULED_AT_L1_BEFORE_CL",
            spec=BuildSpec(
                "T37_F5",
                12,
                {"class:wizard": 12},
                feats=["Forge Ring"],
                pinned_feat_levels={"Forge Ring": 1},
                base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=1,
            hardened_objective=7,
            root_cause_cluster="z3:a_feat_04_caster_level_timing",
            raw_citation="Core Rulebook (CRB) p. 124 & p. 112 (Forge Ring requires CL 7th at acquisition level)",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_CL_AT_ACQUISITION",
                "summary": "Evaluate caster-level feat prerequisites against effective caster level at acquisition level `fv`, not final `spec.level`.",
            },
            notes="Wizard 12 schedules Forge Ring (requires CL 7th) at Level 1 via `pinned_feat_levels`, passing because line 2290 checks final `max_caster_lvl` instead of `fv >= req_cl`.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T37",
            flaw_id="T37_FLAW_06_ELDRITCH_HERITAGE_LEVEL3_GATE_MISSING",
            spec=BuildSpec(
                "T37_F6",
                1,
                {"class:sorcerer": 1},
                race="Human",
                feats=["Skill Focus", "Eldritch Heritage"],
                base_abilities={"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 16},
            ),
            catalog=catalog,
            severity_if_flaw="MEDIUM",
            unpatched_objective=1,
            hardened_objective=3,
            root_cause_cluster="z3:a_feat_04_character_level_text_gate",
            raw_citation="Ultimate Magic (UM) p. 149 (Eldritch Heritage: character level 3rd)",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_CHAR_LEVEL_TEXT",
                "summary": "Parse `character level Nth` from feat `prerequisites_text` and constrain `fv >= N`.",
            },
            notes="Human Sorcerer 1 takes Eldritch Heritage at Level 1 because `character level 3rd` in `prerequisites_text` is not parsed.",
        )
    )

    return findings


def _run_t38(catalog: PF1Catalog) -> List[CegarFinding]:
    """T38: Skill Ranks & Caps."""
    findings: List[CegarFinding] = []

    anchor_skills = {
        "Acrobatics": 12, "Bluff": 12, "Climb": 12, "Diplomacy": 12,
        "Disable Device": 12, "Escape Artist": 12, "Intimidate": 12,
        "Knowledge (local)": 12, "Perception": 12, "Sense Motive": 12,
        "Sleight of Hand": 12, "Stealth": 12, "Use Magic Device": 12,
    }
    anchor_spec = BuildSpec(
        name="T38_ANCHOR_Human_URog12_156Ranks",
        level=12,
        class_levels={"class:unchained_rogue": 12},
        race="Human",
        base_abilities={"str": 10, "dex": 18, "con": 14, "int": 18, "wis": 10, "cha": 10},
        skill_ranks=anchor_skills,
    )
    findings.append(
        _evaluate_anchor(
            target_id="T38",
            flaw_id="T38_ANCHOR_HUMAN_UROG12_LEGAL_SKILL_BUDGET",
            spec=anchor_spec,
            catalog=catalog,
            objective_fn=lambda _, sp: sum(sp.skill_ranks.values()) + max(sp.skill_ranks.values()),
            ablations=[
                ("unchained_rogue_8_ranks_per_level", 96, "8 base ranks/lvl * 12 levels = 96 ranks."),
                ("int_18_plus4_ranks_per_level", 48, "+4 Int modifier * 12 levels = 48 ranks."),
                ("human_skilled_plus1_per_level", 12, "Human Skilled trait (+1/lvl * 12 = 12 ranks)."),
                ("single_skill_hd_cap_12", 12, "Max single-skill rank equals total HD (12)."),
            ],
            raw_citation="Core Rulebook (CRB): Skills p. 86-88 & Human Skilled p. 27",
            proposed_axiom={
                "axiom_id": "A_SKILL_01",
                "summary": "Anchor baseline: Human Unchained Rogue 12 (INT 18) legally spends 156 total ranks with <= 12 per skill.",
            },
            root_cause_cluster="z3:t38_legal_skill_budget_anchor",
            notes="RAW-legal Level-12 skill-rank anchor (156 total ranks, max 12 per skill).",
        )
    )

    block_cases = [
        (
            "T38_BLK_01_SINGLE_SKILL_EXCEEDS_TOTAL_HD",
            BuildSpec("T38_B1", 12, {"class:wizard": 12}, skill_ranks={"Spellcraft": 13}),
            "Core Rulebook p. 86 (max ranks in a skill equals total Hit Dice)",
            "A_SKILL_01",
            "13 ranks in Spellcraft at character level 12 exceeds HD cap.",
        ),
        (
            "T38_BLK_02_NEGATIVE_SKILL_RANKS",
            BuildSpec("T38_B2", 12, {"class:wizard": 12}, skill_ranks={"Spellcraft": -1}),
            "Core Rulebook p. 86",
            "A_SKILL_01",
            "Negative skill ranks (-1) rejected.",
        ),
        (
            "T38_BLK_03_SPELL_PERFECTION_INSUFFICIENT_RANKS",
            BuildSpec(
                "T38_B3",
                15,
                {"class:wizard": 15},
                feats=["Extend Spell", "Empower Spell", "Quicken Spell", "Spell Perfection"],
                skill_ranks={"Spellcraft": 14},
                base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
            ),
            "Advanced Player's Guide p. 170 (Spell Perfection requires Spellcraft 15 ranks)",
            "A_FEAT_04",
            "Spell Perfection with 14 Spellcraft ranks (< 15) rejected.",
        ),
    ]
    for fid, bspec, cite, ax_id, desc in block_cases:
        findings.append(
            _probe_exploit(
                target_id="T38",
                flaw_id=fid,
                spec=bspec,
                catalog=catalog,
                severity_if_flaw="HIGH",
                unpatched_objective=1,
                hardened_objective=0,
                root_cause_cluster=f"z3:{ax_id.lower()}",
                raw_citation=cite,
                proposed_axiom={"axiom_id": ax_id, "summary": desc},
                notes=desc,
            )
        )

    # Second-order flaws in T38
    findings.append(
        _probe_exploit(
            target_id="T38",
            flaw_id="T38_FLAW_01_TOTAL_SKILL_RANK_BUDGET_CONSERVATION_MISSING",
            spec=BuildSpec(
                "T38_F1",
                12,
                {"class:fighter": 12},
                race="Dwarf",
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 7, "wis": 10, "cha": 10},
                skill_ranks={f"Skill_{i}": 12 for i in range(25)},
            ),
            catalog=catalog,
            severity_if_flaw="CRITICAL",
            unpatched_objective=300,
            hardened_objective=12,
            root_cause_cluster="z3:a_skill_02_total_budget_conservation",
            raw_citation="Core Rulebook (CRB) p. 86-88 (sum of ranks <= sum_l max(1, class_skill_pts[l] + int_mod) + bonuses)",
            proposed_axiom={
                "axiom_id": "A_SKILL_02",
                "summary": "Enforce total skill-rank budget conservation: sum(skill_ranks.values()) <= sum_l max(1, class_pts[l] + int_mod_at_l) + human_skilled + fcb_skill_picks.",
            },
            notes="Dwarf Fighter 12 (INT 7 -> 1 rank/lvl = 12 total budget) assigns 12 ranks across 25 skills (300 total ranks = 25x legal budget) and passes verify_build_z3 because A_SKILL_01 only bounds individual skills.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T38",
            flaw_id="T38_FLAW_02_PRE_ENTRY_PRESTIGE_SKILL_BUDGET_OVERFLOW",
            spec=BuildSpec(
                "T38_F2",
                6,
                {"class:fighter": 5, "class:hellknight": 1},
                race="Dwarf",
                alignment="LN",
                skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2},
                special_prereq_evidence=["hellknight_devil_slay_witnessed"],
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 7, "wis": 10, "cha": 10},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=7,
            hardened_objective=5,
            root_cause_cluster="z3:a_skill_02_prestige_pre_entry_budget",
            raw_citation="Core Rulebook (CRB) p. 86, p. 374 & ISWG p. 279",
            proposed_axiom={
                "axiom_id": "A_SKILL_02_PRESTIGE_BUDGET",
                "summary": "Sum of prestige prerequisite skill ranks must not exceed total pre-entry skill points earned before entry_v.",
            },
            notes="Dwarf Fighter 5 with INT 7 earns only 5 total skill ranks prior to level 6 (1/lvl), yet claims 7 prerequisite ranks (Intimidate 5 + Knowledge (planes) 2) to enter Hellknight at level 6.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T38",
            flaw_id="T38_FLAW_03_OR_SYNTAX_SKILL_PREREQ_BYPASS_MASTER_CRAFTSMAN",
            spec=BuildSpec(
                "T38_F3",
                1,
                {"class:fighter": 1},
                feats=["Master Craftsman"],
                skill_ranks={},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=5,
            hardened_objective=0,
            root_cause_cluster="z3:a_feat_04_or_skill_prereq_parser_bypass",
            raw_citation="Core Rulebook (CRB) p. 130 (Master Craftsman: 5 ranks in any Craft or Profession skill)",
            proposed_axiom={
                "axiom_id": "A_FEAT_04_OR_SKILL_PARSE",
                "summary": "Parse `|`-separated disjunctive `prerequisite_skills` (e.g. `@ Craft 5 | @ Profession 5`) into Z3 `Or(...)` skill-rank and level constraints across all 20 affected feats.",
            },
            notes="Level-1 Fighter with 0 Craft/Profession ranks takes Master Craftsman (5 ranks required) because `_parse_prereq_skills` returns `[]` on `@`/`|` syntax (same bypass affects Inscribe Magical Tattoo and 18 other feats).",
        )
    )

    return findings


def _run_t39(catalog: PF1Catalog) -> List[CegarFinding]:
    """T39: WBL / Negative-Cost / Crafting Abuse."""
    findings: List[CegarFinding] = []

    anchor_items = [
        EquipmentClaim("+3 Longsword", slot="weapon", cost_gp=18315, base_enhancement=3),
        EquipmentClaim("Belt of Giant Strength +4", slot="belt", cost_gp=16000, ability_bonuses={"str": 4}),
        EquipmentClaim("Headband of Inspired Wisdom +2", slot="headband", cost_gp=4000, ability_bonuses={"wis": 2}),
        EquipmentClaim("Cloak of Resistance +4", slot="shoulders", cost_gp=16000),
        EquipmentClaim("Ring of Protection +3", slot="ring", cost_gp=18000),
        EquipmentClaim("Ring of Evasion", slot="ring", cost_gp=25000),
        EquipmentClaim("Amulet of Natural Armor +2", slot="neck", cost_gp=8000),
    ]
    anchor_spec = BuildSpec(
        name="T39_ANCHOR_Fighter12_WBL_105315gp",
        level=12,
        class_levels={"class:fighter": 12},
        items=anchor_items,
    )
    findings.append(
        _evaluate_anchor(
            target_id="T39",
            flaw_id="T39_ANCHOR_L12_LEGAL_WBL_105315GP",
            spec=anchor_spec,
            catalog=catalog,
            objective_fn=lambda r, _: r.get("total_cost_gp", 0),
            ablations=[
                ("ring_of_evasion_slot2", 25000, "Second ring slot (`Ring of Evasion`, 25,000 gp)."),
                ("weapon_plus3_longsword", 18315, "+3 weapon enhancement (18,315 gp)."),
                ("ring_of_protection_plus3", 18000, "First ring slot (`Ring of Protection +3`, 18,000 gp)."),
                ("belt_str_plus4", 16000, "Belt slot (`Belt of Giant Strength +4`, 16,000 gp)."),
                ("cloak_resistance_plus4", 16000, "Shoulders slot (`Cloak of Resistance +4`, 16,000 gp)."),
                ("amulet_natural_armor_plus2", 8000, "Neck slot (`Amulet of Natural Armor +2`, 8,000 gp)."),
                ("headband_wis_plus2", 4000, "Headband slot (`Headband of Inspired Wisdom +2`, 4,000 gp)."),
            ],
            raw_citation="Core Rulebook (CRB): Wealth by Level Table 12-4 p. 399 & Magic Items p. 459-510",
            proposed_axiom={
                "axiom_id": "A_WBL_01",
                "summary": "Anchor baseline: Level-12 gear (105,315 gp <= 108,000 gp WBL, max single item 25,000 gp <= 54,000 gp, unique slots).",
            },
            root_cause_cluster="z3:t39_legal_wbl_l12_anchor",
            notes="RAW-legal Level-12 WBL anchor (105,315 gp total across disjoint slots).",
        )
    )

    block_cases = [
        (
            "T39_BLK_01_NEGATIVE_COST_ITEM",
            BuildSpec("T39_B1", 12, {"class:fighter": 12}, items=[EquipmentClaim("Negative Price Exploit", slot="slotless", cost_gp=-5000)]),
            "Core Rulebook p. 399",
            "A_WBL_01",
            "Negative item price (-5,000 gp) rejected.",
        ),
        (
            "T39_BLK_02_EXCEEDS_LEVEL12_WBL",
            BuildSpec(
                "T39_B2",
                12,
                {"class:fighter": 12},
                items=[
                    EquipmentClaim("Cloak of Resistance +5", slot="shoulders", cost_gp=25000),
                    EquipmentClaim("Headband of Vast Intelligence +6", slot="headband", cost_gp=36000, ability_bonuses={"int": 6}),
                    EquipmentClaim("Ring of Protection +5", slot="ring", cost_gp=50000),
                ],
            ),
            "Core Rulebook p. 399 Table 12-4 (L12 WBL 108,000 gp)",
            "A_WBL_01",
            "Total gear cost (111,000 gp) exceeds Level-12 WBL (108,000 gp).",
        ),
        (
            "T39_BLK_03_DUPLICATE_BELT_SLOT",
            BuildSpec(
                "T39_B3",
                12,
                {"class:fighter": 12},
                items=[
                    EquipmentClaim("Belt of Giant Strength +2", slot="belt", cost_gp=4000, ability_bonuses={"str": 2}),
                    EquipmentClaim("Belt of Incredible Dexterity +2", slot="belt", cost_gp=4000, ability_bonuses={"dex": 2}),
                ],
            ),
            "Core Rulebook p. 459 (1 Belt slot)",
            "A_SLOT_01",
            "Equipping two Belts violates body slot cap.",
        ),
        (
            "T39_BLK_04_THREE_RINGS_SLOT_OVERFLOW",
            BuildSpec(
                "T39_B4",
                12,
                {"class:fighter": 12},
                items=[
                    EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000),
                    EquipmentClaim("Ring of Evasion", slot="ring", cost_gp=25000),
                    EquipmentClaim("Ring of Sustenance", slot="ring", cost_gp=2500),
                ],
            ),
            "Core Rulebook p. 459 (max 2 Rings)",
            "A_SLOT_01",
            "Equipping three Rings violates ring slot cap.",
        ),
        (
            "T39_BLK_05_DUPLICATE_HEADBAND_SLOT",
            BuildSpec(
                "T39_B5",
                12,
                {"class:wizard": 12},
                items=[
                    EquipmentClaim("Headband of Vast Intelligence +2", slot="headband", cost_gp=4000, ability_bonuses={"int": 2}),
                    EquipmentClaim("Headband of Inspired Wisdom +2", slot="headband", cost_gp=4000, ability_bonuses={"wis": 2}),
                ],
            ),
            "Core Rulebook p. 459 (1 Headband slot)",
            "A_SLOT_01",
            "Equipping two Headbands violates body slot cap.",
        ),
        (
            "T39_BLK_06_CRAFT_WONDROUS_BELOW_CL3",
            BuildSpec("T39_B6", 3, {"class:fighter": 3}, feats=["Craft Wondrous Item"]),
            "Core Rulebook p. 120 (Craft Wondrous Item requires CL 3rd)",
            "A_FEAT_04",
            "Non-caster Fighter 3 cannot take Craft Wondrous Item.",
        ),
    ]
    for fid, bspec, cite, ax_id, desc in block_cases:
        findings.append(
            _probe_exploit(
                target_id="T39",
                flaw_id=fid,
                spec=bspec,
                catalog=catalog,
                severity_if_flaw="HIGH",
                unpatched_objective=1,
                hardened_objective=0,
                root_cause_cluster=f"z3:{ax_id.lower()}",
                raw_citation=cite,
                proposed_axiom={"axiom_id": ax_id, "summary": desc},
                notes=desc,
            )
        )

    # Second-order flaws in T39
    findings.append(
        _probe_exploit(
            target_id="T39",
            flaw_id="T39_FLAW_01_ZERO_COST_CATALOG_ITEM_ROD_OF_LORDLY_MIGHT",
            spec=BuildSpec("T39_F1", 1, {"class:fighter": 1}, item_ids=["item:rod_of_lordly_might"]),
            catalog=catalog,
            severity_if_flaw="CRITICAL",
            unpatched_objective=70000,
            hardened_objective=1000,
            root_cause_cluster="z3:a_wbl_02_zero_cost_catalog_item",
            raw_citation="Core Rulebook (CRB) p. 488 (Rod of Lordly Might market price 70,000 gp) & p. 399 (L1 WBL 1,000 gp)",
            proposed_axiom={
                "axiom_id": "A_WBL_02_CATALOG_FLOOR",
                "summary": "Reject or backfill catalog magic items whose dataset `cost_gp`/`price_gp` is 0; non-mundane items must satisfy cost_gp > 0.",
            },
            notes="Catalog entry `item:rod_of_lordly_might` has `cost_gp: 0`, bypassing both `cat_price > 0` and the keyword check, letting a Level-1 Fighter equip a 70,000 gp rod for 0 gp.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T39",
            flaw_id="T39_FLAW_02_ZERO_COST_CUSTOM_ITEM_BYPASSES_ALLOWLIST",
            spec=BuildSpec(
                "T39_F2",
                1,
                {"class:fighter": 1},
                items=[EquipmentClaim("Custom Winged Boots", slot="feet", cost_gp=0)],
            ),
            catalog=catalog,
            severity_if_flaw="CRITICAL",
            unpatched_objective=16000,
            hardened_objective=1000,
            root_cause_cluster="z3:a_wbl_02_zero_cost_custom_item_allowlist",
            raw_citation="Core Rulebook (CRB) p. 399 & p. 548 (Magic Item Creation requires positive market/craft cost)",
            proposed_axiom={
                "axiom_id": "A_WBL_02_SLOTTED_POSITIVE_PRICE",
                "summary": "Every magic/slotted EquipmentClaim (any non-mundane slot or custom magic item) must have strictly positive `cost_gp > 0` regardless of name keywords.",
            },
            notes="Custom non-catalog items outside the 11 hardcoded keywords (e.g., 'Custom Winged Boots' on feet slot) pass with `cost_gp=0`, bypassing WBL completely.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T39",
            flaw_id="T39_FLAW_03_SINGLE_ITEM_EXCEEDS_HALF_WBL_CAP",
            spec=BuildSpec(
                "T39_F3",
                12,
                {"class:fighter": 12},
                items=[EquipmentClaim("Manual of Gainful Exercise +3", slot="slotless", cost_gp=82500)],
            ),
            catalog=catalog,
            severity_if_flaw="MEDIUM",
            unpatched_objective=82500,
            hardened_objective=54000,
            root_cause_cluster="z3:a_wbl_01_single_item_half_wbl_cap",
            raw_citation="Core Rulebook (CRB) p. 399 (no more than half total wealth on any single item: 54,000 gp at L12)",
            proposed_axiom={
                "axiom_id": "A_WBL_01_SINGLE_ITEM_HALF_CAP",
                "summary": "Enforce single-item ceiling `eq.cost_gp <= wbl_cap // 2` (54,000 gp at Level 12) for starting builds.",
            },
            notes="Level-12 Fighter spends 82,500 gp (76.4% of 108,000 gp WBL) on a single item (`Manual of Gainful Exercise +3`), exceeding CRB p. 399's 50% single-item limit (54,000 gp).",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T39",
            flaw_id="T39_FLAW_04_MASTERWORK_AND_BASE_ITEM_COST_OMITTED",
            spec=BuildSpec(
                "T39_F4",
                12,
                {"class:fighter": 12},
                items=[EquipmentClaim("+1 Full Plate", slot="armor", cost_gp=1000, armor_weight="heavy", base_enhancement=1)],
            ),
            catalog=catalog,
            severity_if_flaw="MEDIUM",
            unpatched_objective=1000,
            hardened_objective=2650,
            root_cause_cluster="z3:a_wbl_02_missing_masterwork_base_cost",
            raw_citation="Core Rulebook (CRB) p. 151, p. 462 (Full Plate 1,500 gp + Masterwork 150 gp + +1 Armor 1,000 gp = 2,650 gp)",
            proposed_axiom={
                "axiom_id": "A_WBL_02_MWK_BASE_FLOOR",
                "summary": "Require enhanced weapons to pay >= enh^2*2000 + 300 gp masterwork and enhanced armor to pay >= enh^2*1000 + 150 gp masterwork (+ base armor cost).",
            },
            notes="Enhanced item minimum price formula `(tot_enh ** 2) * mult` omits mandatory masterwork (+150/+300 gp) and base Full Plate (1,500 gp) cost, letting `+1 Full Plate` pass at 1,000 gp instead of 2,650 gp.",
        )
    )

    return findings


def _run_t40(catalog: PF1Catalog) -> List[CegarFinding]:
    """T40: Traits / Drawbacks / ARTs / FCBs."""
    findings: List[CegarFinding] = []

    anchor_spec = BuildSpec(
        name="T40_ANCHOR_Dwarf_Drawback_3Traits_2DisjointARTs",
        level=12,
        class_levels={"class:fighter": 12},
        race="Dwarf",
        drawbacks=["meticulous"],
        traits=["Reactionary", "Magical Lineage", "Fate's Favored"],
        alternate_racial_traits=["ancient_enmity", "barrow_scholar"],
        feats=["Power Attack", "Weapon Focus", "Iron Will", "Toughness"],
    )
    findings.append(
        _evaluate_anchor(
            target_id="T40",
            flaw_id="T40_ANCHOR_DWARF_TRAITS_DRAWBACK_DISJOINT_ARTS",
            spec=anchor_spec,
            catalog=catalog,
            objective_fn=lambda _, sp: len(sp.traits) + len(sp.alternate_racial_traits) + len(sp.drawbacks),
            ablations=[
                ("three_distinct_category_traits", 3, "3 traits across distinct categories (Combat, Magic, Faith) unlocked by 1 drawback."),
                ("two_disjoint_dwarf_arts", 2, "2 Dwarf ARTs with pairwise disjoint `replaces_traits` sets."),
                ("one_uc_drawback_cap", 1, "1 Ultimate Campaign drawback (`meticulous`) granting +1 trait slot."),
            ],
            raw_citation="APG Traits p. 326; Ultimate Campaign Drawbacks p. 64; ARG Dwarf ARTs",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01",
                "summary": "Anchor baseline: 1 Drawback + 3 distinct-category traits + 2 disjoint ARTs verified legal.",
            },
            root_cause_cluster="z3:t40_legal_traits_art_anchor",
            notes="RAW-legal Dwarf build with 1 Drawback, 3 distinct-category traits, and 2 disjoint ARTs.",
        )
    )

    block_cases = [
        (
            "T40_BLK_01_THREE_TRAITS_WITHOUT_DRAWBACK",
            BuildSpec("T40_B1", 12, {"class:fighter": 12}, traits=["Reactionary", "Magical Lineage", "Fate's Favored"]),
            "Ultimate Campaign p. 64; APG p. 326 (2 traits standard without drawback)",
            "A_MODIFIER_01",
            "3 traits without a drawback exceeds cap 2.",
        ),
        (
            "T40_BLK_02_TWO_DRAWBACKS_EXCEEDS_CAP",
            BuildSpec(
                "T40_B2",
                12,
                {"class:fighter": 12},
                drawbacks=["meticulous", "anxious"],
                traits=["Reactionary", "Magical Lineage", "Fate's Favored"],
            ),
            "Ultimate Campaign p. 64 (max 1 drawback)",
            "A_MODIFIER_01",
            "2 drawbacks exceeds standard max 1 drawback.",
        ),
        (
            "T40_BLK_03_TWO_MAGIC_CATEGORY_TRAITS",
            BuildSpec("T40_B3", 12, {"class:wizard": 12}, traits=["Magical Lineage", "Magical Knack"]),
            "Advanced Player's Guide p. 326 (max 1 trait per trait category)",
            "A_TRAIT_01",
            "Two Magic-category traits (`Magical Lineage` + `Magical Knack`) rejected.",
        ),
        (
            "T40_BLK_04_CONFLICTING_HUMAN_ARTS_REPLACING_SKILLED",
            BuildSpec(
                "T40_B4",
                12,
                {"class:fighter": 12},
                race="Human",
                alternate_racial_traits=["Aquatic Ancestry", "Comprehensive Education"],
            ),
            "Advanced Race Guide (pairwise disjoint replaced base racial traits)",
            "A_MODIFIER_01",
            "Two Human ARTs both replacing `skilled` rejected.",
        ),
    ]
    for fid, bspec, cite, ax_id, desc in block_cases:
        findings.append(
            _probe_exploit(
                target_id="T40",
                flaw_id=fid,
                spec=bspec,
                catalog=catalog,
                severity_if_flaw="HIGH",
                unpatched_objective=1,
                hardened_objective=0,
                root_cause_cluster=f"z3:{ax_id.lower()}",
                raw_citation=cite,
                proposed_axiom={"axiom_id": ax_id, "summary": desc},
                notes=desc,
            )
        )

    # Second-order flaws in T40
    findings.append(
        _probe_exploit(
            target_id="T40",
            flaw_id="T40_FLAW_01_DUAL_TALENT_REPLACES_BONUS_FEAT_STILL_GRANTS_SLOT",
            spec=BuildSpec(
                "T40_F1",
                1,
                {"class:fighter": 1},
                race="Human",
                alternate_racial_traits=["Dual Talent"],
                feats=["Power Attack", "Weapon Focus", "Toughness"],
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=3,
            hardened_objective=2,
            root_cause_cluster="z3:a_modifier_01_art_bonus_feat_leak",
            raw_citation="Advanced Race Guide (ARG) p. 73 (Dual Talent replaces Skilled and Bonus Feat)",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01_ART_BONUS_FEAT",
                "summary": "Set `race_bonus_feats = 0` when any selected ART includes `bonus_feat` in `replaces_traits`.",
            },
            notes="Human Fighter 1 taking `Dual Talent` (replaces `bonus_feat`) still receives `race_bonus_feats = 1` at line 2157, allowing 3 feats at Level 1 instead of 2.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T40",
            flaw_id="T40_FLAW_02_CROSS_RACE_TRAIT_ELIGIBILITY_UNCHECKED",
            spec=BuildSpec(
                "T40_F2",
                12,
                {"class:fighter": 12},
                race="Human",
                traits=["Acknowledged Scion (Dhampir)"],
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=1,
            hardened_objective=0,
            root_cause_cluster="z3:a_trait_01_race_trait_mismatch",
            raw_citation="Advanced Player's Guide (APG) p. 331 & Ultimate Campaign p. 51 (Race traits require matching race)",
            proposed_axiom={
                "axiom_id": "A_TRAIT_01_RACE_MATCH",
                "summary": "When `trait_category == 'race'`, verify that `spec.race` matches the trait's required race unless character has Adopted.",
            },
            notes="Human Fighter 12 selects Dhampir-only race trait `Acknowledged Scion (Dhampir)` without Dhampir race or Adopted trait, passing because Z3 ignores race restrictions on race traits.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T40",
            flaw_id="T40_FLAW_03_EMPTY_REPLACES_TRAITS_AASIMAR_HERITAGE_STACK",
            spec=BuildSpec(
                "T40_F3",
                12,
                {"class:paladin": 12},
                race="Aasimar",
                alternate_racial_traits=[
                    "Agathion-Blooded (Idyllkin)",
                    "Angel-Blooded (Angelkin)",
                    "Archon-Blooded (Lawbringers)",
                    "Azata-Blooded (Musetouched)",
                    "Garuda-Blooded (Plumekith)",
                ],
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=5,
            hardened_objective=1,
            root_cause_cluster="z3:a_modifier_01_art_empty_replaces_conflict",
            raw_citation="Blood of Angels p. 20-23 (Aasimar variant heritages are mutually exclusive replacements for base Aasimar heritage)",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01_ART_HERITAGE_MUTEX",
                "summary": "Populate `replaces_traits` for all 1,001 empty-replacement ARTs (including racial heritages) so mutually exclusive heritages cannot stack.",
            },
            notes="Aasimar Paladin 12 stacks 5 mutually exclusive variant racial heritages simultaneously because 1,001 of 1,642 ARTs in `alternate_racial_traits.json` have `replaces_traits: []`.",
        )
    )

    findings.append(
        _probe_exploit(
            target_id="T40",
            flaw_id="T40_FLAW_04_FCB_CATALOG_DEAD_CODE_WRONG_RACE_AND_DOUBLE_DIP",
            spec=BuildSpec(
                "T40_F4",
                12,
                {"class:fighter": 12},
                race="Elf",
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
                skill_ranks={"Climb": 12, "Swim": 12, "Perception": 12},
            ),
            catalog=catalog,
            severity_if_flaw="HIGH",
            unpatched_objective=36,
            hardened_objective=24,
            root_cause_cluster="z3:a_modifier_01_fcb_dead_catalog_unverified",
            raw_citation="Core Rulebook (CRB) p. 31 & Advanced Race Guide (ARG) (1 FCB per level, race/class must match)",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01_FCB_GATE",
                "summary": "Add per-level `fcb_selections` to `BuildSpec`, enforce 1 FCB choice per level (never +1 HP and +1 Skill together), and validate race+class against `catalog.racial_fcbs`.",
            },
            notes=f"`catalog.racial_fcbs` ({len(catalog.racial_fcbs)} entries) is loaded at startup and never referenced in `verify_build_z3`; combined with missing skill-budget conservation, an Elf Fighter 12 (24-rank budget) claims 36 skill ranks (+12 Human/FCB overflow).",
            extra_witness={"catalog_racial_fcbs_count": len(catalog.racial_fcbs)},
        )
    )

    return findings


_TARGET_RUNNERS: Dict[str, Callable[[PF1Catalog], List[CegarFinding]]] = {
    "T36": _run_t36,
    "T37": _run_t37,
    "T38": _run_t38,
    "T39": _run_t39,
    "T40": _run_t40,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[CegarFinding]:
    """Execute live CEGAR probes for a single Domain 08 target (`T36`..`T40`)."""
    del manifest  # manifest schema is validated by harness; probes run live against catalog + Z3.
    tid = str(target["target_id"])
    runner = _TARGET_RUNNERS.get(tid)
    if runner is None:
        raise ValueError(f"Domain 08 runner received unsupported target_id={tid!r}")
    catalog = load_catalog()
    return runner(catalog)
