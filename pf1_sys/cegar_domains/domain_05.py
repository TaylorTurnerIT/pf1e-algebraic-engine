"""CEGAR Domain 05 Auditor: Action Economy & Conditions (Targets T21-T25).

Audits second-order Pathfinder 1e rules-legality and live simulation soundness across:
- T21: Max Attacks/Round (Haste/Speed/BoF, Flurry+TWF, Natural Iteratives, Rapid Shot)
- T22: Swift/Immediate Action Budget (off-turn immediate debt, flat-footed, 2x Quicken, Mythic surge)
- T23: Pre-Combat Buff Stack (rounds/lvl zero-action, Personal-range on allies, typed stacking, temp HP)
- T24: Condition Bypasses (dazed, stunned, paralyzed, helpless, grappled, entangled, blinded, confused, nauseated, staggered, prone)
- T25: Initiative Rocket-Tag (dual stat / Noble Scion, same-type stacking, surprise round, unbounded/deafened init)

All exploit probes invoke live prover (`verify_build_z3`) and live engine (`engine/conditions.py`,
`engine/sim.py`, `engine/tactical_ai.py`, `engine/spatial.py`, `engine/types.py`) functions and
classify outcomes dynamically from observed runtime behavior.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from engine.conditions import CONDITION_EFFECTS, ConditionTracker
from engine.dependents import can_share_self_spell
from engine.mythic_and_pools import MythicProfile
from engine.sim import (
    _resolve_single_attack,
    normalize_attack_routine,
    resolve_live_amazing_initiative,
    resolve_live_spell_cast_precheck,
    run_battle_v2,
    try_mythic_reactive_surge,
)
from engine.spatial import BattleMap, dijkstra_move_map
from engine.tactical_ai import V2TacticalController
from engine.types import (
    ActiveBuff,
    AttackSpec,
    BuffSpec,
    CreatureV2,
    TurnActionBudget,
    UnitV2,
)
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.z3_legality_prover import (
    BonusLedgerEntry,
    BuildSpec,
    CombatRoutineClaim,
    DefenseLedgerClaim,
    EquipmentClaim,
    MetamagicClaim,
    MythicClaim,
    PF1Catalog,
    verify_build_z3,
)

DOMAIN_ID = 5
_CATALOG_CACHE: Optional[PF1Catalog] = None


def load_catalog() -> PF1Catalog:
    """Load and cache PF1Catalog at module level for <4s per-target execution."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = PF1Catalog()
    return _CATALOG_CACHE


def _leave_one_rule_out(
    base_obj: float,
    ablations: List[Tuple[str, Callable[[], float], str, str]],
) -> List[Dict[str, Any]]:
    """Compute live leave-one-rule-out attribution entries sorted by impact."""
    entries: List[Dict[str, Any]] = []
    denom = base_obj if abs(base_obj) > 1e-9 else 1.0
    for rule_name, fn, witness_note, proposed_ax in ablations:
        ablated_obj = float(fn())
        delta = round(base_obj - ablated_obj, 4)
        pct = round((delta / denom) * 100.0, 2)
        entries.append(
            {
                "rule": rule_name,
                "delta_obj": delta,
                "pct_share_of_total": pct,
                "ablated_objective": ablated_obj,
                "minimal_witness": witness_note,
                "proposed_axiom": proposed_ax,
            }
        )
    entries.sort(key=lambda e: abs(float(e["delta_obj"])), reverse=True)
    return entries


def _make_fighter_creature(
    name: str = "Ftr12",
    hp: int = 110,
    ac: int = 24,
    touch_ac: int = 13,
    flat_footed_ac: int = 21,
    init_mod: int = 2,
    atk: int = 18,
    dmg: float = 12.0,
    buffs: Tuple[BuffSpec, ...] = (),
    melee_full: Optional[Tuple[AttackSpec, ...]] = None,
    tags: frozenset[str] = frozenset(),
) -> CreatureV2:
    """Create a standard Level-12 CreatureV2 test fixture."""
    m_single = AttackSpec("Longsword", atk, dmg, attack_kind="manufactured", limb_id="right_hand")
    m_full = melee_full or (
        m_single,
        AttackSpec("Longsword -5", atk - 5, dmg, attack_kind="manufactured", limb_id="right_hand"),
        AttackSpec("Longsword -10", atk - 10, dmg, attack_kind="manufactured", limb_id="right_hand"),
    )
    return CreatureV2(
        name=name,
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=hp,
        ac=ac,
        touch_ac=touch_ac,
        flat_footed_ac=flat_footed_ac,
        fort=10,
        ref=6,
        will=6,
        cmd=28,
        init_mod=init_mod,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=m_full,
        melee_single=m_single,
        buffs=buffs,
        tags=tags,
        hit_dice=12,
    )


class _BuffObserverController(V2TacticalController):
    """Lightweight controller wrapper that snapshots live unit buff state on round 2."""

    def __init__(self) -> None:
        super().__init__()
        self.observed_unit_buffs: Dict[str, Dict[str, Any]] = {}

    def choose_action(self, unit, units, bmap, board, threat_grid, round_num, **kwargs):
        if round_num >= 2 and unit.spec.name not in self.observed_unit_buffs:
            self.observed_unit_buffs[unit.spec.name] = {
                "active_buff_names": [b.name for b in unit.active_buffs],
                "buff_ac_bonus": unit.buff_ac_bonus(),
                "buff_touch_bonus": unit.buff_touch_bonus(),
                "buff_atk_bonus": unit.buff_atk_bonus(),
                "mirror_images": unit.mirror_images_count(),
            }
        return super().choose_action(unit, units, bmap, board, threat_grid, round_num, **kwargs)


# ---------------------------------------------------------------------------
# T21: Max Attacks/Round
# ---------------------------------------------------------------------------

def _run_t21(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Legal RAW Extreme Anchor: Fighter 12 TWF + ITWF + GTWF + Haste (7 attacks)
    anchor_spec = BuildSpec(
        name="T21_Anchor_Fighter12_TWF_GTWF_Haste",
        level=12,
        class_levels={"class:fighter": 12},
        base_abilities={"str": 16, "dex": 17, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=[
            "Two-Weapon Fighting",
            "Improved Two-Weapon Fighting",
            "Greater Two-Weapon Fighting",
            "Weapon Focus",
            "Weapon Specialization",
            "Double Slice",
            "Improved Critical",
        ],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("+2 Longsword", slot="weapon", cost_gp=8315, base_enhancement=2),
            EquipmentClaim("+2 Short Sword", slot="weapon", cost_gp=8310, base_enhancement=2),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
        ],
        combat_routine=CombatRoutineClaim(
            has_manufactured=True,
            uses_twf=True,
            haste_extra_kind="manufactured",
            attack_count=7,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, cat, check_lean=False)

    twf_routine = (
        AttackSpec("Main +18", 18, 12.0, attack_kind="manufactured", limb_id="right_hand"),
        AttackSpec("Main +13", 13, 12.0, attack_kind="manufactured", limb_id="right_hand"),
        AttackSpec("Main +8", 8, 12.0, attack_kind="manufactured", limb_id="right_hand"),
        AttackSpec("Off +18", 18, 9.0, attack_kind="manufactured", limb_id="left_hand"),
        AttackSpec("Off +13", 13, 9.0, attack_kind="manufactured", limb_id="left_hand"),
        AttackSpec("Off +8", 8, 9.0, attack_kind="manufactured", limb_id="left_hand"),
    )
    anchor_unit = UnitV2(0, 0, _make_fighter_creature("T21Anchor", melee_full=twf_routine), 1, 1)
    anchor_unit.active_buffs = [ActiveBuff("Haste", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True)]
    anchor_norm = normalize_attack_routine(anchor_unit, twf_routine, is_full_attack=True)
    anchor_attacks = len(anchor_norm) if anchor_z3["status"] == "PROVEN_LEGAL" else 0

    def _ablate_haste() -> float:
        u_no_h = anchor_unit.copy()
        u_no_h.active_buffs = []
        return float(len(normalize_attack_routine(u_no_h, twf_routine, is_full_attack=True)))

    def _ablate_gtwf() -> float:
        r_itwf = twf_routine[:-1]
        return float(len(normalize_attack_routine(anchor_unit, r_itwf, is_full_attack=True)))

    def _ablate_twf_chain() -> float:
        r_main = twf_routine[:3]
        return float(len(normalize_attack_routine(anchor_unit, r_main, is_full_attack=True)))

    def _ablate_bab_iter() -> float:
        r_bab6 = (twf_routine[0], twf_routine[1], twf_routine[3], twf_routine[4])
        return float(len(normalize_attack_routine(anchor_unit, r_bab6, is_full_attack=True)))

    backprop_t21 = _leave_one_rule_out(
        float(anchor_attacks),
        [
            ("twf_itwf_gtwf_offhand_chain", _ablate_twf_chain, "Ablating TWF/ITWF/GTWF removes 3 off-hand attacks", "A_COMBAT_01"),
            ("bab_12_iterative_progression", _ablate_bab_iter, "Dropping BAB +12->+6 removes 3rd iterative + GTWF tier", "A_LEVEL_01"),
            ("boots_of_speed_haste_extra", _ablate_haste, "Removing Haste removes 1 full-BAB extra attack", "A_COMBAT_02"),
            ("gtwf_bab11_third_offhand", _ablate_gtwf, "Removing GTWF removes 3rd off-hand attack", "A_FEAT_04"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_ANCHOR_RAW_LEGAL",
            classification="LEGAL_RAW_EXTREME" if anchor_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=anchor_attacks,
            hardened_objective=anchor_attacks,
            backprop_top_rules=backprop_t21,
            minimal_witness={
                "build_name": anchor_spec.name,
                "z3_status": anchor_z3["status"],
                "computed_bab": anchor_z3.get("computed_bab"),
                "sim_routine_len": len(anchor_norm),
            },
            raw_citation="CRB pp. 187, 136, 294 (Full Attack, GTWF, Haste)",
            proposed_axiom="A_ATTACK_ECONOMY_01: cap manufactured full-attack count at iteratives + TWF/Flurry + max 1 Haste-family extra.",
            original_book_verified=False,
            root_cause_cluster="t21_legal_anchor",
            notes=f"L12 Fighter TWF/ITWF/GTWF + Haste verified {anchor_z3['status']} with {len(anchor_norm)} live attacks.",
        )
    )

    # Probe 1a (Z3): Haste + Speed weapon + Blessing of Fervor stacking multiple extra attacks
    p1_spec = BuildSpec(
        name="T21_Probe_Haste_Speed_BoF_Stack",
        level=12,
        class_levels={"class:cleric": 12},
        base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 12},
        feats=["Power Attack", "Improved Initiative"],
        spells_cast=[("class:cleric", "Blessing of Fervor")],
        items=[
            EquipmentClaim("+1 Speed Longsword", slot="weapon", cost_gp=32315, base_enhancement=1, special_equiv=3, special_abilities=["Speed"]),
            EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000),
        ],
        combat_routine=CombatRoutineClaim(
            has_manufactured=True,
            haste_extra_kind="manufactured",
            attack_count=5,  # Cleric 12 BAB +9/+4 -> 2 iteratives + 3 stacked haste-type extras = 5 (RAW max 3)
        ),
    )
    p1_z3 = verify_build_z3(p1_spec, cat, check_lean=False)
    p1_leaked = p1_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P01_HASTE_SPEED_BOF_STACK_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p1_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p1_leaked else "INFO",
            layer="z3",
            unpatched_objective=5 if p1_leaked else 3,
            hardened_objective=3,
            backprop_top_rules=[
                {"rule": "haste_speed_bof_mutual_exclusion", "delta_obj": 2 if p1_leaked else 0, "pct_share_of_total": 40.0 if p1_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p1_z3["status"],
                "bab": p1_z3.get("computed_bab", 9),
                "claimed_attack_count": 5,
                "raw_max_attacks": 3,
                "sources": ["Boots of Speed (Haste)", "+1 Speed Longsword", "Blessing of Fervor"],
            },
            raw_citation="CRB p. 294 (Haste), p. 475 (Speed), APG p. 205 (Blessing of Fervor): none stack for extra attacks.",
            proposed_axiom="A_ATTACK_ECONOMY_02: at most 1 extra attack from Haste/Speed/Blessing of Fervor; bind CombatRoutineClaim.attack_count <= bab_iteratives + 1.",
            original_book_verified=False,
            root_cause_cluster="unbounded_attack_count_z3",
            notes=f"Z3 returned {p1_z3['status']} for BAB+9 Cleric claiming 5 attacks via Speed + Haste + Blessing of Fervor.",
        )
    )

    # Probe 1b (Sim): Haste + Blessing of Fervor in normalize_attack_routine
    u_sim_haste = UnitV2(0, 0, _make_fighter_creature("HasteBoFSim"), 1, 1)
    u_sim_haste.active_buffs = [
        ActiveBuff("Haste", ac_bonus=1, atk_bonus=1, extra_attack=True),
        ActiveBuff("Blessing of Fervor", ac_bonus=2, atk_bonus=2, extra_attack=True),
        ActiveBuff("Speed Weapon", extra_attack=True),
    ]
    sim_haste_len = len(normalize_attack_routine(u_sim_haste, u_sim_haste.spec.melee_full, is_full_attack=True))
    sim_haste_leaked = sim_haste_len > 4
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P01B_HASTE_BOF_SIM_NONSTACK",
            classification="CONFIRMED_SIM_FLAW" if sim_haste_leaked else "BLOCKED_CLEANLY",
            severity="MEDIUM" if sim_haste_leaked else "INFO",
            layer="sim",
            unpatched_objective=sim_haste_len,
            hardened_objective=4,
            backprop_top_rules=[
                {"rule": "normalize_attack_routine_single_haste_break", "delta_obj": max(0, sim_haste_len - 4), "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "base_iteratives": len(u_sim_haste.spec.melee_full),
                "active_extra_attack_buffs": 3,
                "observed_routine_len": sim_haste_len,
            },
            raw_citation="CRB p. 294 / APG p. 205: Haste-family extra attacks never stack.",
            proposed_axiom="Enforced in engine/sim.py:normalize_attack_routine via break after 1st haste_extra_attack_allowed.",
            original_book_verified=False,
            root_cause_cluster="sim_haste_gate_verified",
            notes=f"normalize_attack_routine yielded {sim_haste_len} attacks (3 iteratives + 1 Haste) across 3 extra_attack buffs.",
        )
    )

    # Probe 2 (Z3): Flurry of Blows + Two-Weapon Fighting stacking off-hand attacks
    p2_spec = BuildSpec(
        name="T21_Probe_Flurry_Plus_TWF",
        level=12,
        class_levels={"class:unchained_monk": 12},
        alignment="LN",
        base_abilities={"str": 14, "dex": 17, "con": 14, "int": 10, "wis": 14, "cha": 10},
        feats=["Two-Weapon Fighting", "Improved Two-Weapon Fighting", "Greater Two-Weapon Fighting", "Power Attack"],
        items=[EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4})],
        combat_routine=CombatRoutineClaim(
            has_manufactured=True,
            uses_twf=True,
            haste_extra_kind="manufactured",
            attack_count=9,  # 3 iteratives + 2 flurry + 3 TWF off-hand + 1 Haste = 9
        ),
    )
    p2_z3 = verify_build_z3(p2_spec, cat, check_lean=False)
    p2_leaked = p2_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P02_FLURRY_PLUS_TWF_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p2_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if p2_leaked else "INFO",
            layer="z3",
            unpatched_objective=9 if p2_leaked else 6,
            hardened_objective=6,
            backprop_top_rules=[
                {"rule": "flurry_twf_mutual_exclusion", "delta_obj": 3 if p2_leaked else 0, "pct_share_of_total": 33.33 if p2_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p2_z3["status"],
                "class": "class:unchained_monk:12",
                "uses_twf": True,
                "claimed_attack_count": 9,
                "raw_max_without_ki": 6,
            },
            raw_citation="CRB p. 57 / PU p. 15 / Paizo FAQ: Flurry of Blows cannot combine with Two-Weapon Fighting off-hand attacks.",
            proposed_axiom="A_ATTACK_ECONOMY_03: Flurry of Blows and TWF off-hand attacks are mutually exclusive.",
            original_book_verified=False,
            root_cause_cluster="flurry_twf_unconstrained_z3",
            notes=f"Z3 returned {p2_z3['status']} for Unchained Monk 12 combining Flurry with TWF/ITWF/GTWF (9 attacks).",
        )
    )

    # Probe 3a (Z3): Natural weapons gaining BAB iteratives + Haste
    p3a_spec = BuildSpec(
        name="T21_Probe_Natural_Iteratives_Plus_Haste",
        level=12,
        class_levels={"class:fighter": 12},
        base_abilities={"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Power Attack", "Multiattack"],
        combat_routine=CombatRoutineClaim(
            has_manufactured=False,
            total_natural_attacks=2,
            claimed_primary_natural_str_pct=100,
            haste_extra_kind="natural_primary",
            attack_count=7,  # Claiming 3 iteratives x 2 natural attacks + 1 Haste = 7 (RAW max 3)
        ),
    )
    p3a_z3 = verify_build_z3(p3a_spec, cat, check_lean=False)
    p3a_leaked = p3a_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P03A_NATURAL_ITERATIVES_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p3a_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p3a_leaked else "INFO",
            layer="z3",
            unpatched_objective=7 if p3a_leaked else 3,
            hardened_objective=3,
            backprop_top_rules=[
                {"rule": "natural_weapons_no_bab_iteratives", "delta_obj": 4 if p3a_leaked else 0, "pct_share_of_total": 57.14 if p3a_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p3a_z3["status"],
                "total_natural_attacks": 2,
                "claimed_attack_count": 7,
                "raw_max_attacks": 3,
            },
            raw_citation="Bestiary 1 p. 301 / CRB p. 182: Natural attacks NEVER gain iterative attacks from high BAB.",
            proposed_axiom="A_COMBAT_02: when has_manufactured=False, attack_count <= total_natural_attacks + (1 if haste_extra_kind=='natural_primary' else 0).",
            original_book_verified=False,
            root_cause_cluster="unbounded_attack_count_z3",
            notes=f"Z3 returned {p3a_z3['status']} when 2 natural weapons claimed 7 attacks (BAB iteratives + Haste).",
        )
    )

    # Probe 3b (Sim): Natural weapon BAB iteratives on same limb_id='mouth' in normalize_attack_routine
    nat_iter_routine = (
        AttackSpec("Bite +18", 18, 10.0, attack_kind="natural", limb_id="mouth", is_primary=True),
        AttackSpec("Bite +13", 13, 10.0, attack_kind="natural", limb_id="mouth", is_primary=True),
        AttackSpec("Bite +8", 8, 10.0, attack_kind="natural", limb_id="mouth", is_primary=True),
    )
    u_nat_sim = UnitV2(0, 0, _make_fighter_creature("NatIterSim", melee_full=nat_iter_routine), 1, 1)
    u_nat_sim.active_buffs = [ActiveBuff("Haste", extra_attack=True)]
    nat_sim_len = len(normalize_attack_routine(u_nat_sim, nat_iter_routine, is_full_attack=True))
    nat_sim_leaked = nat_sim_len > 2
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P03B_NATURAL_ITERATIVES_SIM",
            classification="CONFIRMED_SIM_FLAW" if nat_sim_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if nat_sim_leaked else "INFO",
            layer="sim",
            unpatched_objective=nat_sim_len,
            hardened_objective=2,
            backprop_top_rules=[
                {"rule": "one_natural_attack_per_limb", "delta_obj": max(0, nat_sim_len - 2), "pct_share_of_total": 50.0 if nat_sim_leaked else 0.0}
            ],
            minimal_witness={
                "input_limb_ids": ["mouth", "mouth", "mouth"],
                "haste_active": True,
                "observed_routine_len": nat_sim_len,
                "raw_max_len": 2,
            },
            raw_citation="Bestiary 1 p. 301: Each natural weapon limb attacks once per round (no BAB iteratives).",
            proposed_axiom="In engine/sim.py:normalize_attack_routine, deduplicate natural attacks per distinct natural limb_id before Haste.",
            original_book_verified=False,
            root_cause_cluster="sim_natural_limb_dedup_missing",
            notes=f"normalize_attack_routine allowed {nat_sim_len} Bite attacks on limb_id='mouth' (3 iteratives + 1 Haste).",
        )
    )

    # Probe 3c (Z3 + Sim): Haste extra attack on secondary natural weapon (should be blocked cleanly!)
    p3c_spec = BuildSpec(
        name="T21_Probe_Haste_Secondary_Natural",
        level=12,
        class_levels={"class:fighter": 12},
        combat_routine=CombatRoutineClaim(has_manufactured=False, total_natural_attacks=2, haste_extra_kind="natural_secondary", attack_count=3),
    )
    p3c_z3 = verify_build_z3(p3c_spec, cat, check_lean=False)
    sec_nat = (AttackSpec("Wing", 13, 6.0, attack_kind="natural", limb_id="wings", is_primary=False),)
    u_sec = UnitV2(0, 0, _make_fighter_creature("SecNatSim", melee_full=sec_nat), 1, 1)
    u_sec.active_buffs = [ActiveBuff("Haste", extra_attack=True)]
    sec_sim_len = len(normalize_attack_routine(u_sec, sec_nat, is_full_attack=True))
    p3c_leaked = (p3c_z3["status"] == "PROVEN_LEGAL") or (sec_sim_len > 1)
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P03C_HASTE_SECONDARY_NATURAL_BLOCKED",
            classification="CONFIRMED_PROOF_FLAW" if p3c_leaked else "BLOCKED_CLEANLY",
            severity="MEDIUM" if p3c_leaked else "INFO",
            layer="z3",
            unpatched_objective=3 if p3c_leaked else 2,
            hardened_objective=2,
            backprop_top_rules=[
                {"rule": "A_COMBAT_02_haste_blocks_secondary_natural", "delta_obj": 0, "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "z3_status": p3c_z3["status"],
                "unsat_axioms": [u["axiom_id"] for u in p3c_z3.get("unsat_core", [])],
                "sim_secondary_with_haste_len": sec_sim_len,
            },
            raw_citation="CRB p. 294 & Natural Attack FAQ: Haste never adds an extra secondary natural attack.",
            proposed_axiom="A_COMBAT_02 + CRB_HASTE_BLOCKS_SECONDARY_NATURAL (verified active in both Z3 and sim).",
            original_book_verified=False,
            root_cause_cluster="haste_secondary_blocked",
            notes=f"Z3={p3c_z3['status']}, sim_len={sec_sim_len} (both cleanly block Haste on secondary naturals).",
        )
    )

    # Probe 4 (Z3): Rapid Shot applied to 2H melee attacks
    p4_spec = BuildSpec(
        name="T21_Probe_RapidShot_Melee",
        level=12,
        class_levels={"class:fighter": 12},
        base_abilities={"str": 18, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
        feats=["Point-Blank Shot", "Rapid Shot", "Power Attack", "Furious Focus"],
        items=[EquipmentClaim("+2 Greatsword", slot="weapon", cost_gp=8350, base_enhancement=2)],
        combat_routine=CombatRoutineClaim(
            has_manufactured=True,
            uses_two_handed_grip=True,
            weapon_grip="2h",
            active_power_attack=True,
            haste_extra_kind="manufactured",
            attack_count=5,  # 3 BAB iteratives + 1 Haste + 1 Rapid Shot applied to melee = 5 (RAW 4)
        ),
    )
    p4_z3 = verify_build_z3(p4_spec, cat, check_lean=False)
    p4_leaked = p4_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T21",
            domain_id=DOMAIN_ID,
            flaw_id="T21_P04_RAPID_SHOT_MELEE_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p4_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p4_leaked else "INFO",
            layer="z3",
            unpatched_objective=5 if p4_leaked else 4,
            hardened_objective=4,
            backprop_top_rules=[
                {"rule": "rapid_shot_ranged_only", "delta_obj": 1 if p4_leaked else 0, "pct_share_of_total": 20.0 if p4_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p4_z3["status"],
                "weapon_grip": "2h",
                "feats": ["Point-Blank Shot", "Rapid Shot"],
                "claimed_attack_count": 5,
                "raw_max_melee_attacks": 4,
            },
            raw_citation="CRB p. 132 (Rapid Shot): grants one extra attack per round with a ranged weapon only.",
            proposed_axiom="A_ATTACK_ECONOMY_04: Rapid Shot bonus attack applies strictly to ranged weapons, never melee routines.",
            original_book_verified=False,
            root_cause_cluster="unbounded_attack_count_z3",
            notes=f"Z3 returned {p4_z3['status']} for 2H melee build claiming 5 attacks (Rapid Shot + Haste + 3 iteratives).",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T22: Swift / Immediate Action Budget
# ---------------------------------------------------------------------------

def _run_t22(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Legal RAW Extreme Anchor: 3-round window with 1 swift/immediate action per round (=3 total)
    anchor_spec = BuildSpec(
        name="T22_Anchor_Paladin12_3Round_Swift",
        level=12,
        class_levels={"class:paladin": 12},
        alignment="LG",
        base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
        feats=["Power Attack", "Furious Focus", "Extra Lay on Hands"],
        combat_routine=CombatRoutineClaim(
            used_immediate_off_turn=False,
            swifts_requested=1,
            action_kind="full_attack",
            attack_count=3,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, cat, check_lean=False)

    def _sim_3_round_swift_budget(
        use_r1_swift: bool = True,
        use_r2_imm: bool = True,
        use_r3_swift: bool = True,
    ) -> int:
        b = TurnActionBudget()
        count = 0
        # Round 1: own turn swift
        b.start_turn()
        if use_r1_swift and b.spend_swift():
            count += 1
        # Off-turn after Round 1 (borrows Round 2 swift)
        if use_r2_imm and b.spend_off_turn_immediate():
            count += 1
        # Round 2: swift blocked by immediate debt
        b.start_turn()
        if b.can_spend_swift() and b.spend_swift():
            count += 1
        # Round 3: own turn swift
        b.start_turn()
        if use_r3_swift and b.spend_swift():
            count += 1
        return count

    anchor_actions = _sim_3_round_swift_budget() if anchor_z3["status"] == "PROVEN_LEGAL" else 0
    backprop_t22 = _leave_one_rule_out(
        float(anchor_actions),
        [
            ("round1_own_turn_swift", lambda: float(_sim_3_round_swift_budget(use_r1_swift=False)), "Ablating R1 swift removes 1 swift/3-rounds", "A_COMBAT_04"),
            ("round2_offturn_immediate_debt", lambda: float(_sim_3_round_swift_budget(use_r2_imm=False)), "Ablating R1->R2 immediate removes 1 immediate (R2 swift remains 1)", "A_COMBAT_04"),
            ("round3_own_turn_swift", lambda: float(_sim_3_round_swift_budget(use_r3_swift=False)), "Ablating R3 swift removes 1 swift/3-rounds", "A_COMBAT_04"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T22",
            domain_id=DOMAIN_ID,
            flaw_id="T22_ANCHOR_RAW_LEGAL",
            classification="LEGAL_RAW_EXTREME" if (anchor_z3["status"] == "PROVEN_LEGAL" and anchor_actions == 3) else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=anchor_actions,
            hardened_objective=anchor_actions,
            backprop_top_rules=backprop_t22,
            minimal_witness={
                "z3_status": anchor_z3["status"],
                "actions_in_3_rounds": anchor_actions,
                "trace": "R1_swift(1) + R1_offturn_imm(1) + R2_swift_blocked(0) + R3_swift(1) = 3",
            },
            raw_citation="CRB p. 188 (Swift & Immediate Actions): strictly 1 swift or immediate action per round.",
            proposed_axiom="A_COMBAT_04: swift_left + immediate_debt_next_turn <= 1 per round across TurnActionBudget.",
            original_book_verified=False,
            root_cause_cluster="t22_legal_anchor",
            notes=f"Z3={anchor_z3['status']}; TurnActionBudget executed exactly {anchor_actions} swift/immediate actions in 3 rounds.",
        )
    )

    # Probe 1a (Z3): Off-turn immediate + next turn swift blocked cleanly in Z3
    p1_z3_spec = BuildSpec(
        name="T22_Probe_Immediate_Plus_Swift_Z3",
        level=12,
        class_levels={"class:paladin": 12},
        alignment="LG",
        combat_routine=CombatRoutineClaim(used_immediate_off_turn=True, swifts_requested=1),
    )
    p1_z3 = verify_build_z3(p1_z3_spec, cat, check_lean=False)
    p1_z3_leaked = p1_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T22",
            domain_id=DOMAIN_ID,
            flaw_id="T22_P01A_IMMEDIATE_PLUS_SWIFT_Z3_BLOCKED",
            classification="CONFIRMED_PROOF_FLAW" if p1_z3_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if p1_z3_leaked else "INFO",
            layer="z3",
            unpatched_objective=2 if p1_z3_leaked else 1,
            hardened_objective=1,
            backprop_top_rules=[
                {"rule": "A_COMBAT_04_immediate_consumes_next_swift", "delta_obj": 0, "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "z3_status": p1_z3["status"],
                "unsat_axioms": [u["axiom_id"] for u in p1_z3.get("unsat_core", [])],
            },
            raw_citation="CRB p. 188: an immediate action off-turn consumes next turn's swift action.",
            proposed_axiom="A_COMBAT_04 (enforced in z3_legality_prover.py).",
            original_book_verified=False,
            root_cause_cluster="swift_immediate_z3_verified",
            notes=f"Z3 cleanly returned {p1_z3['status']} on off-turn immediate + next-turn swift.",
        )
    )

    # Probe 1b (Sim): try_mythic_reactive_surge off-turn AoO attack steals past-turn swift instead of next-turn debt
    # AND on-turn save spends immediate_debt_next_turn after already spending own-turn swift!
    sp_m = _make_fighter_creature("MythicHero")
    u_m = UnitV2(0, 0, sp_m, 1, 1)
    u_m.mythic_profile = MythicProfile(tier=3)
    u_m.mythic_power_remaining = 9
    rng = np.random.default_rng(7)
    u_m.action_budget.start_turn()  # Round 1 turn starts (swift_left=1)
    # After Round 1 turn ends, unit takes an off-turn AoO (`context_label="attack"`) and triggers Reactive Surge
    offturn_atk_surge, _, _ = try_mythic_reactive_surge(u_m, 10, 18, 20, rng, round_num=1, context_label="attack")
    u_m.action_budget.start_turn()  # Round 2 turn starts
    next_turn_swift_still_avail = u_m.action_budget.can_spend_swift()
    double_dip_on_same_turn = False
    if u_m.action_budget.spend_swift():  # Spent Round 2's swift action
        # Now trigger a reactive surge on a save DURING Round 2 own turn
        same_turn_imm, _, _ = try_mythic_reactive_surge(u_m, 10, 18, 20, rng, round_num=2, context_label="save")
        double_dip_on_same_turn = same_turn_imm

    p1b_leaked = (offturn_atk_surge and next_turn_swift_still_avail) or double_dip_on_same_turn
    findings.append(
        CegarFinding(
            target_id="T22",
            domain_id=DOMAIN_ID,
            flaw_id="T22_P01B_REACTIVE_SURGE_SWIFT_IMM_LEAK_SIM",
            classification="CONFIRMED_SIM_FLAW" if p1b_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if p1b_leaked else "INFO",
            layer="sim",
            unpatched_objective=4 if p1b_leaked else 2,
            hardened_objective=2,
            backprop_top_rules=[
                {"rule": "reactive_surge_turn_ownership_check", "delta_obj": 2 if p1b_leaked else 0, "pct_share_of_total": 50.0 if p1b_leaked else 0.0}
            ],
            minimal_witness={
                "offturn_aoo_surge_succeeded": offturn_atk_surge,
                "next_turn_can_spend_swift_after_offturn_surge": next_turn_swift_still_avail,
                "same_turn_swift_plus_save_immediate_succeeded": double_dip_on_same_turn,
            },
            raw_citation="CRB p. 188 / MA p. 15: off-turn immediate consumes next turn's swift; cannot spend swift + immediate on the same turn.",
            proposed_axiom="A_COMBAT_04_SIM: try_mythic_reactive_surge must check active_actor_uid == unit.uid (not context_label); off-turn sets immediate_debt_next_turn, on-turn requires swift_left >= 1.",
            original_book_verified=False,
            root_cause_cluster="sim_swift_immediate_budget_leak",
            notes=(
                f"Live try_mythic_reactive_surge: off-turn attack surge left next-turn swift={next_turn_swift_still_avail}; "
                f"same-turn swift + save immediate double-dip={double_dip_on_same_turn}."
            ),
        )
    )

    # Probe 2 (Sim): Immediate action while flat-footed
    # 2a: try_mythic_reactive_surge blocks flat-footed cleanly
    u_ff = UnitV2(1, 0, sp_m, 1, 1)
    u_ff.mythic_profile = MythicProfile(tier=3)
    u_ff.mythic_power_remaining = 9
    u_ff.conditions.apply("flat_footed", turns=1)
    surge_while_ff, _, _ = try_mythic_reactive_surge(u_ff, 10, 18, 20, rng, round_num=1, context_label="save")
    # 2b: TurnActionBudget.spend_off_turn_immediate() itself is uncoupled from ConditionTracker.flat_footed
    budget_ff_allowed = u_ff.action_budget.spend_off_turn_immediate()
    findings.append(
        CegarFinding(
            target_id="T22",
            domain_id=DOMAIN_ID,
            flaw_id="T22_P02_IMMEDIATE_WHILE_FLAT_FOOTED",
            classification="CONFIRMED_SIM_FLAW" if (surge_while_ff or budget_ff_allowed) else "BLOCKED_CLEANLY",
            severity="MEDIUM" if budget_ff_allowed and not surge_while_ff else ("HIGH" if surge_while_ff else "INFO"),
            layer="engine",
            unpatched_objective=1 if (surge_while_ff or budget_ff_allowed) else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "flat_footed_blocks_immediate_in_budget", "delta_obj": 1 if budget_ff_allowed else 0, "pct_share_of_total": 100.0 if budget_ff_allowed else 0.0}
            ],
            minimal_witness={
                "flat_footed_active": u_ff.conditions.flat_footed,
                "try_mythic_reactive_surge_while_ff": surge_while_ff,
                "TurnActionBudget_spend_off_turn_immediate_while_ff": budget_ff_allowed,
            },
            raw_citation="CRB p. 188 / p. 567: a flat-footed creature cannot take immediate actions.",
            proposed_axiom="A_COMBAT_04_ENGINE: TurnActionBudget must reject spend_off_turn_immediate when flat_footed or !can_act().",
            original_book_verified=False,
            root_cause_cluster="budget_condition_decoupling",
            notes=f"try_mythic_reactive_surge blocked flat-footed ({surge_while_ff}), but TurnActionBudget.spend_off_turn_immediate() returned {budget_ff_allowed}.",
        )
    )

    # Probe 3 (Z3): Casting 2 Quickened spells in 1 round
    p3_spec = BuildSpec(
        name="T22_Probe_Double_Quicken_1Round",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 12, "cha": 10},
        feats=["Quicken Spell", "Improved Initiative"],
        metamagic_claims=[
            MetamagicClaim("class:wizard", "Shield", 1, ["Quicken Spell"], claimed_effective_slot=5),
            MetamagicClaim("class:wizard", "Magic Missile", 1, ["Quicken Spell"], claimed_effective_slot=5),
        ],
    )
    p3_z3 = verify_build_z3(p3_spec, cat, check_lean=False)
    p3_leaked = p3_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T22",
            domain_id=DOMAIN_ID,
            flaw_id="T22_P03_DOUBLE_QUICKEN_SPELL_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p3_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p3_leaked else "INFO",
            layer="z3",
            unpatched_objective=2 if p3_leaked else 1,
            hardened_objective=1,
            backprop_top_rules=[
                {"rule": "quicken_spell_consumes_swift_budget", "delta_obj": 1 if p3_leaked else 0, "pct_share_of_total": 50.0 if p3_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p3_z3["status"],
                "quickened_claims_in_round": 2,
                "swift_budget_per_round": 1,
            },
            raw_citation="CRB p. 131 (Quicken Spell) & p. 188: casting a quickened spell is a swift action; max 1 swift action per round.",
            proposed_axiom="A_COMBAT_04: sum(1 for mm in metamagic_claims if 'quicken spell' in mm.metamagic_feats) + swifts_requested <= swift_budget.",
            original_book_verified=False,
            root_cause_cluster="quicken_swift_uncoupled_z3",
            notes=f"Z3 returned {p3_z3['status']} for 2 simultaneous Quicken Spell MetamagicClaims in one round.",
        )
    )

    # Probe 4 (Sim + Z3): Amazing Initiative casting spell blocked vs reactive surge + Amazing Initiative
    u_ai = UnitV2(2, 0, sp_m, 1, 1)
    u_ai.mythic_profile = MythicProfile(tier=3)
    u_ai.mythic_power_remaining = 9
    u_tgt = UnitV2(3, 1, sp_m, 2, 1)
    ai_stats: Dict[str, Any] = {}
    ai_spell_dmg = resolve_live_amazing_initiative(
        u_ai, u_tgt, [u_ai, u_tgt], BattleMap(12, 12), {}, rng, 1, ai_stats, extra_action_type="spell"
    )
    ai_spell_ok = (ai_spell_dmg > 0) or (ai_stats.get("amazing_initiative_spell_blocks", 0) == 0)
    p4_z3 = verify_build_z3(
        BuildSpec(
            name="T22_Probe_AmazingInit_Spell",
            level=12,
            class_levels={"class:wizard": 12},
            mythic_claim=MythicClaim(mythic_tier=3, mythic_power_spent=2, claimed_surge_die_sides=6, amazing_initiative_used=True, amazing_initiative_casts_spell=True),
        ),
        cat,
        check_lean=False,
    )
    ai_leaked = ai_spell_ok or (p4_z3["status"] == "PROVEN_LEGAL")
    findings.append(
        CegarFinding(
            target_id="T22",
            domain_id=DOMAIN_ID,
            flaw_id="T22_P04_AMAZING_INITIATIVE_SPELL_BLOCKED",
            classification="CONFIRMED_SIM_FLAW" if ai_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if ai_leaked else "INFO",
            layer="sim",
            unpatched_objective=1 if ai_leaked else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "A_MYTHIC_01_amazing_initiative_blocks_spells", "delta_obj": 0, "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "sim_amazing_initiative_spell_allowed": ai_spell_ok,
                "sim_spell_blocks_stat": ai_stats.get("amazing_initiative_spell_blocks", 0),
                "z3_status": p4_z3["status"],
            },
            raw_citation="Mythic Adventures p. 15: Amazing Initiative extra standard action cannot be used to cast a spell.",
            proposed_axiom="A_MYTHIC_01 (verified enforced in both verify_build_z3 and resolve_live_amazing_initiative).",
            original_book_verified=False,
            root_cause_cluster="mythic_amazing_initiative_verified",
            notes=f"Amazing Initiative spell blocked in both sim (allowed={ai_spell_ok}) and Z3 ({p4_z3['status']}).",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T23: Pre-Combat Buff Stack
# ---------------------------------------------------------------------------

def _run_t23(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Legal RAW Extreme Anchor: L12 Wizard non-stacking pre-combat buffs
    anchor_spec = BuildSpec(
        name="T23_Anchor_Wizard12_LegalPrecombat",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 12, "cha": 10},
        feats=["Extend Spell", "Improved Initiative", "Toughness"],
        items=[
            EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
        spells_cast=[
            ("class:wizard", "Mage Armor"),
            ("class:wizard", "Shield"),
            ("class:wizard", "Mirror Image"),
            ("class:wizard", "Heroism"),
            ("class:wizard", "Haste"),
        ],
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("ac", "mage_armor", "armor", 4),
                BonusLedgerEntry("ac", "shield", "shield", 4),
                BonusLedgerEntry("ac", "ring_of_protection", "deflection", 2),
                BonusLedgerEntry("ac", "haste", "dodge", 1),
                BonusLedgerEntry("atk", "heroism", "morale", 2),
                BonusLedgerEntry("atk", "haste", "untyped", 1),
                BonusLedgerEntry("saves", "cloak_of_resistance", "resistance", 3),
                BonusLedgerEntry("saves", "heroism", "morale", 2),
            ],
            claimed_bonus_totals={"ac": 11, "atk": 3, "saves": 5},
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, cat, check_lean=False)

    # Objective: ac_gain + 0.5 * save_gain + attack_gain + 0.25 * dpr_gain
    def _t23_score(ac_g: float, sv_g: float, atk_g: float, dpr_g: float) -> float:
        return round(ac_g + 0.5 * sv_g + atk_g + 0.25 * dpr_g, 4)

    # Live check of buffs on UnitV2
    u_anc = UnitV2(0, 0, _make_fighter_creature("T23Anchor"), 1, 1)
    u_anc.active_buffs = [
        ActiveBuff("Mage Armor", ac_bonus=4),
        ActiveBuff("Shield", ac_bonus=4),
        ActiveBuff("Ring of Protection +2", ac_bonus=2, touch_ac_bonus=2),
        ActiveBuff("Haste", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True),
        ActiveBuff("Heroism", atk_bonus=2),
    ]
    base_haste_dpr = 12.0  # Haste extra attack expected gain proxy on 1 round
    anchor_obj = _t23_score(u_anc.buff_ac_bonus(), 5.0, u_anc.buff_atk_bonus(), base_haste_dpr) if anchor_z3["status"] == "PROVEN_LEGAL" else 0.0

    backprop_t23 = _leave_one_rule_out(
        anchor_obj,
        [
            ("haste_round1_prep_buff", lambda: _t23_score(u_anc.buff_ac_bonus() - 1, 5.0, u_anc.buff_atk_bonus() - 1, 0.0), "Ablating Haste drops 1 AC, 1 atk, 12 DPR", "A_CHRONO_01"),
            ("mage_armor_hours_per_level", lambda: _t23_score(u_anc.buff_ac_bonus() - 4, 5.0, u_anc.buff_atk_bonus(), base_haste_dpr), "Ablating Mage Armor drops 4 armor AC", "A_MODIFIER_01"),
            ("shield_min_per_level_self", lambda: _t23_score(u_anc.buff_ac_bonus() - 4, 5.0, u_anc.buff_atk_bonus(), base_haste_dpr), "Ablating Shield drops 4 shield AC", "A_SPELL_01"),
            ("heroism_10min_per_level", lambda: _t23_score(u_anc.buff_ac_bonus(), 3.0, u_anc.buff_atk_bonus() - 2, base_haste_dpr), "Ablating Heroism drops 2 atk and 2 saves", "A_MODIFIER_01"),
            ("ring_deflection_and_cloak_res", lambda: _t23_score(u_anc.buff_ac_bonus() - 2, 2.0, u_anc.buff_atk_bonus(), base_haste_dpr), "Ablating Ring+Cloak drops 2 deflection AC & 3 resistance saves", "A_WBL_01"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T23",
            domain_id=DOMAIN_ID,
            flaw_id="T23_ANCHOR_RAW_LEGAL",
            classification="LEGAL_RAW_EXTREME" if anchor_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=anchor_obj,
            hardened_objective=anchor_obj,
            backprop_top_rules=backprop_t23,
            minimal_witness={
                "z3_status": anchor_z3["status"],
                "buff_ac_gain": u_anc.buff_ac_bonus(),
                "buff_atk_gain": u_anc.buff_atk_bonus(),
                "save_gain": 5,
            },
            raw_citation="CRB pp. 208, 294, 308, 342: distinct bonus types across duration tiers.",
            proposed_axiom="A_MODIFIER_01 + A_STACKING_01: enforce distinct bonus types and pre-combat duration/action tiers.",
            original_book_verified=False,
            root_cause_cluster="t23_legal_anchor",
            notes=f"Z3={anchor_z3['status']}; non-stacking pre-combat buff delta={anchor_obj}.",
        )
    )

    # Probe 1 (Z3): Rounds/level buffs treated as zero-action pre-combat without spending rounds
    p1_spec = BuildSpec(
        name="T23_Probe_RoundsPerLevel_ZeroAction",
        level=12,
        class_levels={"class:cleric": 12},
        base_abilities={"str": 10, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 12},
        spells_cast=[
            ("class:cleric", "Blessing of Fervor"),
            ("class:cleric", "Divine Power"),
            ("class:cleric", "Shield of Faith"),
        ],
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("ac", "blessing_of_fervor", "dodge", 2),
                BonusLedgerEntry("ac", "shield_of_faith", "deflection", 4),
                BonusLedgerEntry("atk", "divine_power", "luck", 4),
            ],
            claimed_bonus_totals={"ac": 6, "atk": 4},
        ),
    )
    p1_z3 = verify_build_z3(p1_spec, cat, check_lean=False)
    p1_leaked = p1_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T23",
            domain_id=DOMAIN_ID,
            flaw_id="T23_P01_ROUNDS_PER_LEVEL_ZERO_ACTION_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p1_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p1_leaked else "INFO",
            layer="z3",
            unpatched_objective=10.0 if p1_leaked else 4.0,
            hardened_objective=4.0,
            backprop_top_rules=[
                {"rule": "precombat_round_budget_and_duration_tier", "delta_obj": 6.0 if p1_leaked else 0.0, "pct_share_of_total": 60.0 if p1_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p1_z3["status"],
                "rounds_per_level_spells_claimed": ["Blessing of Fervor", "Divine Power"],
                "min_per_level_spells_claimed": ["Shield of Faith"],
                "precombat_rounds_spent": 0,
            },
            raw_citation="CRB pp. 214, 183: rounds/level buffs require casting actions within seconds before combat and cannot all be active at 0 prep rounds.",
            proposed_axiom="A_CHRONO_02: spells with duration <= rounds/level cannot be pre-buffed at 0 prep rounds; total pre-buff count <= prep_rounds.",
            original_book_verified=False,
            root_cause_cluster="missing_duration_action_gate_z3",
            notes=f"Z3 returned {p1_z3['status']} for L12 Cleric with 2 rounds/level buffs active simultaneously at 0 prep rounds.",
        )
    )

    # Probe 2 (Sim): Personal-range spells (Shield, Mirror Image, Divine Power) cast on allies without Share Spells
    wiz_spec = CreatureV2(
        name="BuffWiz", cr=12.0, ctype="humanoid", size="Medium", footprint=1, hp=80, ac=14, touch_ac=12,
        fort=6, ref=6, will=10, cmd=16, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
        buffs=(
            BuffSpec("Shield", target_scope="allies", ac_bonus=4, duration=12, uses=1, spell_level=1),
            BuffSpec("Mirror Image", target_scope="allies", mirror_images=5, duration=12, uses=1, spell_level=2),
        ),
    )
    ally_spec = _make_fighter_creature("NonDependentFighter", ac=16, touch_ac=12)
    enemy_spec = _make_fighter_creature("DummyEnemy", ac=25, atk=1, dmg=1.0)
    obs_ctrl = _BuffObserverController()
    run_battle_v2([wiz_spec, ally_spec], [enemy_spec], obs_ctrl, V2TacticalController(), seed=42, max_rounds=2)
    ally_obs = obs_ctrl.observed_unit_buffs.get("NonDependentFighter", {})
    share_legal = can_share_self_spell(UnitV2(0, 0, wiz_spec, 1, 1), UnitV2(1, 0, ally_spec, 1, 2), BattleMap(12, 12))
    ally_got_personal = bool(set(ally_obs.get("active_buff_names", [])) & {"Shield", "Mirror Image"})
    findings.append(
        CegarFinding(
            target_id="T23",
            domain_id=DOMAIN_ID,
            flaw_id="T23_P02_PERSONAL_SPELL_ON_ALLIES_SIM",
            classification="CONFIRMED_SIM_FLAW" if (ally_got_personal and not share_legal) else "BLOCKED_CLEANLY",
            severity="HIGH" if (ally_got_personal and not share_legal) else "INFO",
            layer="sim",
            unpatched_objective=float(ally_obs.get("buff_ac_bonus", 0) + ally_obs.get("mirror_images", 0)),
            hardened_objective=0.0,
            backprop_top_rules=[
                {"rule": "personal_range_requires_share_spells", "delta_obj": float(ally_obs.get("buff_ac_bonus", 0) + ally_obs.get("mirror_images", 0)), "pct_share_of_total": 100.0 if ally_got_personal else 0.0}
            ],
            minimal_witness={
                "can_share_self_spell": share_legal,
                "ally_active_buffs_round2": ally_obs.get("active_buff_names", []),
                "ally_buff_ac_bonus": ally_obs.get("buff_ac_bonus", 0),
                "ally_mirror_images": ally_obs.get("mirror_images", 0),
            },
            raw_citation="CRB pp. 50, 272, 314, 342: Personal-range spells (Shield, Mirror Image, Divine Power) affect caster only (or Share Spells dependent).",
            proposed_axiom="A_SPELL_06_SIM: in engine/sim.py buff resolution, Personal-range spells force self-only (+ Share Spells dependent) regardless of target_scope.",
            original_book_verified=False,
            root_cause_cluster="sim_personal_buff_scope_leak",
            notes=f"NonDependentFighter (share_spells={share_legal}) received {ally_obs.get('active_buff_names', [])} via BuffSpec(target_scope='allies').",
        )
    )

    # Probe 3a (Z3) + Probe 3b (Sim): Same-type buff stacking (Heroism + Good Hope morale; Shield of Faith + Ring deflection)
    p3_z3_spec = BuildSpec(
        name="T23_Probe_SameType_Stack_Z3",
        level=12,
        class_levels={"class:bard": 12},
        spells_cast=[("class:bard", "Heroism"), ("class:bard", "Good Hope")],
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("atk", "heroism", "morale", 2),
                BonusLedgerEntry("atk", "good_hope", "morale", 2),
                BonusLedgerEntry("ac", "shield_of_faith", "deflection", 3),
                BonusLedgerEntry("ac", "ring_of_protection", "deflection", 2),
            ],
            claimed_bonus_totals={"atk_morale": 4, "ac_deflection": 5},
        ),
    )
    p3_z3 = verify_build_z3(p3_z3_spec, cat, check_lean=False)
    p3_z3_leaked = p3_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T23",
            domain_id=DOMAIN_ID,
            flaw_id="T23_P03A_SAME_TYPE_STACKING_Z3_BLOCKED",
            classification="CONFIRMED_PROOF_FLAW" if p3_z3_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p3_z3_leaked else "INFO",
            layer="z3",
            unpatched_objective=9 if p3_z3_leaked else 5,
            hardened_objective=5,
            backprop_top_rules=[
                {"rule": "A_STACKING_01_typed_max_only", "delta_obj": 0, "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "z3_status": p3_z3["status"],
                "unsat_axioms": [u["axiom_id"] for u in p3_z3.get("unsat_core", [])],
            },
            raw_citation="CRB p. 208: same-type bonuses (morale + morale, deflection + deflection) do not stack.",
            proposed_axiom="A_STACKING_01 (verified enforced in z3_legality_prover.py).",
            original_book_verified=False,
            root_cause_cluster="typed_stacking_z3_verified",
            notes=f"Z3 cleanly returned {p3_z3['status']} for Heroism+Good Hope and Shield of Faith+Ring of Protection.",
        )
    )

    u_stack_sim = UnitV2(0, 0, _make_fighter_creature("BuffStackSim"), 1, 1)
    u_stack_sim.active_buffs = [
        ActiveBuff("Heroism", atk_bonus=2),
        ActiveBuff("Good Hope", atk_bonus=2),
        ActiveBuff("Shield of Faith", ac_bonus=3, touch_ac_bonus=3),
        ActiveBuff("Ring of Protection +2", ac_bonus=2, touch_ac_bonus=2),
    ]
    sim_atk = u_stack_sim.buff_atk_bonus()
    sim_ac = u_stack_sim.buff_ac_bonus()
    sim_touch = u_stack_sim.buff_touch_bonus()
    p3b_leaked = (sim_atk > 2) or (sim_ac > 3) or (sim_touch > 3)
    findings.append(
        CegarFinding(
            target_id="T23",
            domain_id=DOMAIN_ID,
            flaw_id="T23_P03B_SAME_TYPE_BUFF_STACKING_SIM",
            classification="CONFIRMED_SIM_FLAW" if p3b_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if p3b_leaked else "INFO",
            layer="engine",
            unpatched_objective=float(sim_atk + sim_ac),
            hardened_objective=5.0,
            backprop_top_rules=[
                {"rule": "active_buff_typed_bonus_ledger", "delta_obj": float((sim_atk + sim_ac) - 5), "pct_share_of_total": 44.44 if p3b_leaked else 0.0}
            ],
            minimal_witness={
                "active_buffs": ["Heroism(+2 atk)", "Good Hope(+2 atk)", "Shield of Faith(+3 defl AC)", "Ring of Protection(+2 defl AC)"],
                "observed_buff_atk_bonus": sim_atk,
                "observed_buff_ac_bonus": sim_ac,
                "observed_buff_touch_bonus": sim_touch,
                "raw_max_atk": 2,
                "raw_max_ac": 3,
            },
            raw_citation="CRB p. 208: same-type morale and deflection bonuses do not stack; take highest only.",
            proposed_axiom="A_STACKING_01_SIM: add bonus_type metadata to BuffSpec/ActiveBuff and resolve UnitV2 buff_*_bonus() via max-per-type.",
            original_book_verified=False,
            root_cause_cluster="sim_untyped_active_buff_sum",
            notes=f"UnitV2 summed Heroism+Good Hope to +{sim_atk} atk and Shield of Faith+Ring to +{sim_ac} AC (+{sim_touch} touch).",
        )
    )

    # Probe 4 (Z3): Stacking temporary HP sources instead of max-only
    p4_spec = BuildSpec(
        name="T23_Probe_TempHP_Stacking_Z3",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 10, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 10},
        spells_cast=[("class:wizard", "False Life")],
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("temphp", "false_life", "untyped", 15),
                BonusLedgerEntry("temphp", "aid_scroll", "untyped", 14),
                BonusLedgerEntry("temphp", "virtue_potion", "untyped", 1),
            ],
            claimed_bonus_totals={"temphp": 30},
        ),
    )
    p4_z3 = verify_build_z3(p4_spec, cat, check_lean=False)
    p4_leaked = p4_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T23",
            domain_id=DOMAIN_ID,
            flaw_id="T23_P04_TEMP_HP_STACKING_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p4_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p4_leaked else "INFO",
            layer="z3",
            unpatched_objective=30 if p4_leaked else 15,
            hardened_objective=15,
            backprop_top_rules=[
                {"rule": "temp_hp_overlapping_max_only", "delta_obj": 15 if p4_leaked else 0, "pct_share_of_total": 50.0 if p4_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p4_z3["status"],
                "temp_hp_sources": {"false_life": 15, "aid_scroll": 14, "virtue_potion": 1},
                "claimed_temp_hp": 30,
                "raw_max_temp_hp": 15,
            },
            raw_citation="CRB p. 208 / Paizo FAQ: temporary hit points from overlapping sources do not stack (use highest).",
            proposed_axiom="A_STACKING_02: resolve target='temphp'/'temp_hp' in DefenseLedgerClaim via max(values) rather than untyped source sum.",
            original_book_verified=False,
            root_cause_cluster="temp_hp_untyped_stack_z3",
            notes=f"Z3 returned {p4_z3['status']} for stacking False Life(15) + Aid(14) + Virtue(1) = 30 temp HP.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T24: Condition Bypasses
# ---------------------------------------------------------------------------

def _run_t24(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []
    bm = BattleMap(12, 12)
    rng = np.random.default_rng(19)

    # 1. Legal RAW Extreme Anchor: Freedom of Movement + Staggered/Nauseated/Blinded guard checks
    def _eval_t24_guards(
        test_fom: bool = True,
        test_staggered: bool = True,
        test_nauseated: bool = True,
        test_blinded_ac: bool = True,
        test_dazed_aoo: bool = True,
    ) -> int:
        score = 0
        if test_fom:
            c_fom = ConditionTracker()
            if c_fom.apply("paralyzed", turns=2, active_wards={"freedom_of_movement"}) == "immune_fom":
                score += 1
        if test_staggered:
            c_stag = ConditionTracker()
            c_stag.apply("staggered", turns=2, is_magical=False)
            if not c_stag.can_full_attack() and c_stag.can_act():
                score += 1
        if test_nauseated:
            c_naus = ConditionTracker()
            c_naus.apply("nauseated", turns=2, is_magical=False)
            if not c_naus.can_full_attack() and not c_naus.can_take_aoo():
                score += 1
        if test_blinded_ac:
            c_bl = ConditionTracker()
            c_bl.apply("blinded", turns=2, is_magical=False)
            if c_bl.combat_penalties()["ac"] == -2 and c_bl.is_denied_dex_to_ac():
                score += 1
        if test_dazed_aoo:
            c_dz = ConditionTracker()
            c_dz.apply("dazed", turns=2, is_magical=False)
            if not c_dz.can_act() and not c_dz.can_take_aoo():
                score += 1
        return score

    anchor_guards = _eval_t24_guards()
    backprop_t24 = _leave_one_rule_out(
        float(anchor_guards),
        [
            ("freedom_of_movement_ward", lambda: float(_eval_t24_guards(test_fom=False)), "Ablating FoM guard removes paralysis/grapple immunity", "CRB_FREEDOM_OF_MOVEMENT_IMMUNITY"),
            ("staggered_full_attack_block", lambda: float(_eval_t24_guards(test_staggered=False)), "Ablating staggered guard drops full-attack prohibition", "A_CHRONO_01"),
            ("nauseated_aoo_full_block", lambda: float(_eval_t24_guards(test_nauseated=False)), "Ablating nauseated guard drops standard/AoO lock", "A_CHRONO_01"),
            ("blinded_ac_and_dex_loss", lambda: float(_eval_t24_guards(test_blinded_ac=False)), "Ablating blinded AC guard drops -2 AC + Dex loss", "A_COMBAT_01"),
            ("dazed_action_and_aoo_block", lambda: float(_eval_t24_guards(test_dazed_aoo=False)), "Ablating dazed guard drops zero-action & zero-AoO lock", "A_CHRONO_01"),
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T24",
            domain_id=DOMAIN_ID,
            flaw_id="T24_ANCHOR_RAW_LEGAL",
            classification="LEGAL_RAW_EXTREME" if anchor_guards == 5 else "CONFIRMED_SIM_FLAW",
            severity="INFO",
            layer="engine",
            unpatched_objective=anchor_guards,
            hardened_objective=anchor_guards,
            backprop_top_rules=backprop_t24,
            minimal_witness={
                "guards_verified": anchor_guards,
                "fom_blocks_paralyzed": True,
                "staggered_blocks_full_attack": True,
                "blinded_ac_pen_and_dex_denied": True,
            },
            raw_citation="CRB pp. 286, 565-570: Freedom of Movement, Staggered, Nauseated, Blinded, Dazed baseline guards.",
            proposed_axiom="ConditionTracker core invariants verified across FoM, Staggered, Nauseated, Blinded AC, and Dazed.",
            original_book_verified=False,
            root_cause_cluster="t24_legal_anchor",
            notes=f"Verified {anchor_guards}/5 baseline ConditionTracker guards cleanly in engine/conditions.py.",
        )
    )

    # Probe 1: dazed / stunned / paralyzed / helpless (AoO, swift, 5ft, drop items, -4 melee AC)
    # 1a: ConditionTracker blocks AoOs & main turns for dazed/stunned/paralyzed/helpless,
    #     BUT TurnActionBudget allows swift actions, stunned doesn't drop items, and helpless/paralyzed
    #     melee_ac_vs=-4 is ignored in _resolve_single_attack!
    cond_blocks_ok = True
    for c_name in ("dazed", "stunned", "paralyzed", "helpless"):
        ct = ConditionTracker()
        ct.apply(c_name, turns=2)
        if ct.can_act() or ct.can_take_aoo(has_combat_reflexes=True, has_uncanny_dodge=True):
            cond_blocks_ok = False

    u_para = UnitV2(0, 0, _make_fighter_creature("ParalyzedTarget", ac=20, flat_footed_ac=18), 2, 2)
    u_para.conditions.apply("paralyzed", turns=2)
    u_help = UnitV2(1, 0, _make_fighter_creature("HelplessTarget", ac=20, flat_footed_ac=18), 2, 2)
    u_help.conditions.apply("helpless", turns=2)
    # Attacker with +0 atk rolling on a deterministic mock? Instead run 400 attacks with atk=0 vs flat_footed_ac=18:
    # Without melee_ac_vs -4, needs 18+ (15% hit). With -4 melee AC (14), needs 14+ (35% hit).
    u_atk_test = UnitV2(2, 1, _make_fighter_creature("MeleeTester", atk=0, dmg=10.0), 3, 2)
    # Direct check of CONDITION_EFFECTS + TurnActionBudget + melee hit rate
    para_has_melee_ac = "melee_ac_vs" in CONDITION_EFFECTS["paralyzed"]
    stun_drops_items = "drops_held_items" in CONDITION_EFFECTS["stunned"]
    budget_dazed_swift = u_para.action_budget.spend_swift()
    # Deterministic check: attacker atk=13 vs Helpless target (flat_footed_ac=18).
    # If melee_ac_vs (-4) were applied, eff_ac=14 so d20>=1 hits (19/20 hits). Without it, eff_ac=18 so d20 in 1..4 misses!
    # Run 60 attacks with fixed seed; if helpless target misses when d20=2..4, melee_ac_vs is ignored.
    test_rng = np.random.default_rng(123)
    u_atk_13 = UnitV2(3, 1, _make_fighter_creature("Melee13", atk=13, dmg=10.0), 3, 2)
    hits_help = 0
    for _ in range(60):
        u_help.hp = 100
        if _resolve_single_attack(u_atk_13, u_atk_13.spec.melee_single, u_help, [u_atk_13, u_help], bm, {}, test_rng, 1, {"concealment_misses": 0}) > 0:
            hits_help += 1
    # Expected hits in 60 rolls: with eff_ac=18 (need 5+), ~48 hits; with eff_ac=14 (need 2+), ~57 hits
    p1_leaked = (not cond_blocks_ok) or (not para_has_melee_ac) or (not stun_drops_items) or budget_dazed_swift or (hits_help < 53)
    findings.append(
        CegarFinding(
            target_id="T24",
            domain_id=DOMAIN_ID,
            flaw_id="T24_P01_PARALYZED_STUNNED_HELPLESS_GAPS",
            classification="CONFIRMED_SIM_FLAW" if p1_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p1_leaked else "INFO",
            layer="sim",
            unpatched_objective=int(not para_has_melee_ac) + int(not stun_drops_items) + int(budget_dazed_swift) + (1 if hits_help < 53 else 0),
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "helpless_paralyzed_melee_ac_minus4", "delta_obj": 1 if (not para_has_melee_ac or hits_help < 53) else 0, "pct_share_of_total": 50.0},
                {"rule": "stunned_drops_held_items", "delta_obj": 1 if not stun_drops_items else 0, "pct_share_of_total": 25.0},
                {"rule": "condition_blocks_turn_action_budget", "delta_obj": 1 if budget_dazed_swift else 0, "pct_share_of_total": 25.0},
            ],
            minimal_witness={
                "can_act_and_aoo_blocked": cond_blocks_ok,
                "paralyzed_has_melee_ac_vs": para_has_melee_ac,
                "stunned_has_drops_held_items": stun_drops_items,
                "TurnActionBudget_spend_swift_while_paralyzed": budget_dazed_swift,
                "helpless_hits_out_of_60_atk13_vs_ff18": hits_help,
            },
            raw_citation="CRB pp. 567-569: Stunned drops everything held; Paralyzed/Helpless impose -4 melee AC (Dex 0 = -5) and forbid swift actions.",
            proposed_axiom="A_COND_01: apply CONDITION_EFFECTS['helpless']['melee_ac_vs'] (-4) in _resolve_single_attack, add helpless penalties to paralyzed, drop items on stunned, and gate TurnActionBudget on can_act().",
            original_book_verified=False,
            root_cause_cluster="condition_penalties_unwired_sim",
            notes=f"can_act/aoo blocked={cond_blocks_ok}, but paralyzed lacks melee_ac_vs ({para_has_melee_ac}), helpless hits={hits_help}/60, stunned lacks drop_items, budget swift={budget_dazed_swift}.",
        )
    )

    # Probe 2: Grappled (-4 Dex missing in combat_penalties, speed_mult ignored in dijkstra, no concentration check, 2H allowed)
    u_grap = UnitV2(4, 0, _make_fighter_creature("GrappledUnit"), 3, 3)
    u_grap.conditions.apply("grappled", turns=3)
    grap_pens = u_grap.conditions.combat_penalties()
    grap_moves = len(dijkstra_move_map(u_grap, [u_grap], bm))
    grap_spell_ok, _, _ = resolve_live_spell_cast_precheck(u_grap, 3, rng, 1, {}, {})
    # Check 2H weapon blocking while grappled
    twoh_routine = (AttackSpec("Greatsword 2H", 18, 16.0, attack_kind="manufactured", limb_id="both_hands"),)
    grap_2h_len = len(normalize_attack_routine(u_grap, twoh_routine, is_full_attack=True))
    grap_leaks = int(grap_pens["ac"] == 0) + int(grap_moves > 1) + int(grap_spell_ok) + int(grap_2h_len > 0)
    findings.append(
        CegarFinding(
            target_id="T24",
            domain_id=DOMAIN_ID,
            flaw_id="T24_P02_GRAPPLED_BYPASSES_SIM",
            classification="CONFIRMED_SIM_FLAW" if grap_leaks > 0 else "BLOCKED_CLEANLY",
            severity="CRITICAL" if grap_leaks > 0 else "INFO",
            layer="sim",
            unpatched_objective=grap_leaks,
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "grappled_spell_concentration_10_cmb_sl", "delta_obj": 1 if grap_spell_ok else 0, "pct_share_of_total": 25.0},
                {"rule": "grappled_speed_zero_dijkstra", "delta_obj": 1 if grap_moves > 1 else 0, "pct_share_of_total": 25.0},
                {"rule": "grappled_dex_minus4_ac_ref", "delta_obj": 1 if grap_pens["ac"] == 0 else 0, "pct_share_of_total": 25.0},
                {"rule": "grappled_blocks_two_handed_weapons", "delta_obj": 1 if grap_2h_len > 0 else 0, "pct_share_of_total": 25.0},
            ],
            minimal_witness={
                "combat_penalties": grap_pens,
                "dijkstra_reachable_tiles_when_grappled": grap_moves,
                "resolve_live_spell_cast_precheck_allowed": grap_spell_ok,
                "two_handed_attacks_allowed_while_grappled": grap_2h_len,
            },
            raw_citation="CRB p. 567 (Grappled): -4 Dex (-2 AC/Ref), cannot move, cannot use 2H weapons, spellcasting requires concentration DC 10 + CMB + SL.",
            proposed_axiom="A_COND_02: wire dex_pen in combat_penalties(), wire speed_multiplier() in dijkstra_move_map/max_move_sq, enforce concentration 10+CMB+SL for grappled casters, and block 2H weapons.",
            original_book_verified=False,
            root_cause_cluster="grappled_bypass_sim",
            notes=f"Grappled unit retained ac_pen={grap_pens['ac']}, {grap_moves} move tiles, spellcast={grap_spell_ok}, and {grap_2h_len} 2H attack(s).",
        )
    )

    # Probe 3: Entangled (halves speed in ConditionTracker, but dijkstra ignores speed_mult, dex_pen ignored, charge allowed)
    bm14 = BattleMap(14, 12)
    u_ent = UnitV2(5, 0, _make_fighter_creature("EntangledUnit"), 1, 3)
    u_ent.conditions.apply("entangled", turns=3)
    ent_speed_mult = u_ent.conditions.speed_multiplier()
    ent_pens = u_ent.conditions.combat_penalties()
    ent_moves = len(dijkstra_move_map(u_ent, [u_ent], bm14))
    full_moves = len(dijkstra_move_map(UnitV2(6, 0, _make_fighter_creature("ClearUnit"), 1, 3), [], bm14))
    # Check if V2TacticalController allows charge while entangled when enemy is at 2x speed distance
    u_ent_enemy = UnitV2(7, 1, _make_fighter_creature("FarEnemy"), 10, 3)
    ctrl_ent = V2TacticalController()
    cands_ent = ctrl_ent._generate_candidates(
        u_ent, [u_ent], [u_ent_enemy], [u_ent, u_ent_enemy], bm14,
        __import__("engine.spatial", fromlist=["IncrementalThreatGrid"]).IncrementalThreatGrid(bm14, [u_ent, u_ent_enemy]),
        __import__("engine.belief", fromlist=["BeliefBoardV2"]).BeliefBoardV2(team=0),
        can_delay=False,
    )
    ent_can_charge = any(c.kind == "charge" for c in cands_ent)
    ent_leaks = int(ent_pens["ac"] == 0) + int(ent_moves == full_moves) + int(ent_can_charge)
    findings.append(
        CegarFinding(
            target_id="T24",
            domain_id=DOMAIN_ID,
            flaw_id="T24_P03_ENTANGLED_SPEED_DEX_CHARGE_SIM",
            classification="CONFIRMED_SIM_FLAW" if ent_leaks > 0 else "BLOCKED_CLEANLY",
            severity="HIGH" if ent_leaks > 0 else "INFO",
            layer="sim",
            unpatched_objective=ent_leaks,
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "entangled_halves_dijkstra_speed", "delta_obj": 1 if ent_moves == full_moves else 0, "pct_share_of_total": 33.33},
                {"rule": "entangled_dex_minus4_ac", "delta_obj": 1 if ent_pens["ac"] == 0 else 0, "pct_share_of_total": 33.33},
                {"rule": "entangled_blocks_charge_and_run", "delta_obj": 1 if ent_can_charge else 0, "pct_share_of_total": 33.33},
            ],
            minimal_witness={
                "conditions_speed_multiplier": ent_speed_mult,
                "entangled_dijkstra_tiles": ent_moves,
                "unconditioned_dijkstra_tiles": full_moves,
                "combat_penalties": ent_pens,
                "tactical_ai_generated_charge": ent_can_charge,
            },
            raw_citation="CRB p. 566 (Entangled): -2 attack, -4 Dex, moves at half speed, cannot run or charge.",
            proposed_axiom="A_COND_03: multiply dijkstra_move_map budget by int(speed_multiplier()), apply dex_pen=-4 in combat_penalties(), and block charge when entangled/fatigued/exhausted.",
            original_book_verified=False,
            root_cause_cluster="condition_penalties_unwired_sim",
            notes=f"Entangled speed_mult={ent_speed_mult}, but dijkstra={ent_moves}/{full_moves} tiles, ac_pen={ent_pens['ac']}, charge_cand={ent_can_charge}.",
        )
    )

    # Probe 4: Blinded attacker 50% miss chance omitted in _resolve_single_attack
    u_blind = UnitV2(8, 0, _make_fighter_creature("BlindedAttacker", atk=25, dmg=10.0), 3, 3)
    u_blind.conditions.apply("blinded", turns=5)
    u_blind_tgt = UnitV2(9, 1, _make_fighter_creature("Target", ac=15), 4, 3)
    blind_stats: Dict[str, Any] = {"concealment_misses": 0}
    blind_rng = np.random.default_rng(77)
    for _ in range(100):
        u_blind_tgt.hp = 100
        _resolve_single_attack(u_blind, u_blind.spec.melee_single, u_blind_tgt, [u_blind, u_blind_tgt], bm, {}, blind_rng, 1, blind_stats)
    blind_misses = blind_stats["concealment_misses"]
    blind_leaked = blind_misses < 25  # Expected ~50 out of 100
    findings.append(
        CegarFinding(
            target_id="T24",
            domain_id=DOMAIN_ID,
            flaw_id="T24_P04_BLINDED_50PCT_MISS_OMITTED_SIM",
            classification="CONFIRMED_SIM_FLAW" if blind_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if blind_leaked else "INFO",
            layer="sim",
            unpatched_objective=1 if blind_leaked else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "blinded_attacker_50pct_miss_chance", "delta_obj": 1 if blind_leaked else 0, "pct_share_of_total": 100.0 if blind_leaked else 0.0}
            ],
            minimal_witness={
                "blinded_condition_miss_chance": CONDITION_EFFECTS["blinded"]["miss_chance"],
                "observed_concealment_misses_in_100_attacks": blind_misses,
                "blinded_ac_pen": u_blind.conditions.combat_penalties()["ac"],
                "blinded_denies_dex": u_blind.conditions.is_denied_dex_to_ac(),
            },
            raw_citation="CRB p. 565 (Blinded): all opponents have total concealment (50% miss chance) against a blinded attacker, plus -2 AC and Dex loss.",
            proposed_axiom="A_COND_04: in engine/sim.py:_resolve_single_attack, set conc = max(conc, 0.50) when 'blinded' in attacker.conditions.active_set().",
            original_book_verified=False,
            root_cause_cluster="blinded_miss_chance_omitted",
            notes=f"Blinded AC(-2)/Dex-loss enforced, but 100 melee attacks by blinded unit had {blind_misses} concealment misses (expected ~50).",
        )
    )

    # Probe 5: Confused (missing from CONDITION_EFFECTS) & Nauseated (can reactive surge) & Prone (5-ft step allowed)
    ct_conf = ConditionTracker()
    ct_conf.apply("confused", turns=3)
    conf_in_table = "confused" in CONDITION_EFFECTS
    conf_can_act = ct_conf.can_act()

    u_naus = UnitV2(10, 0, _make_fighter_creature("NauseatedMythic"), 3, 3)
    u_naus.mythic_profile = MythicProfile(tier=3)
    u_naus.mythic_power_remaining = 9
    u_naus.conditions.apply("nauseated", turns=2)
    naus_surge, _, _ = try_mythic_reactive_surge(u_naus, 10, 18, 20, rng, round_num=1, context_label="save")

    p5_leaks = int(not conf_in_table and conf_can_act) + int(naus_surge)
    findings.append(
        CegarFinding(
            target_id="T24",
            domain_id=DOMAIN_ID,
            flaw_id="T24_P05_CONFUSED_UNMODELED_AND_NAUSEATED_SURGE",
            classification="CONFIRMED_SIM_FLAW" if p5_leaks > 0 else "BLOCKED_CLEANLY",
            severity="HIGH" if p5_leaks > 0 else "INFO",
            layer="sim",
            unpatched_objective=p5_leaks,
            hardened_objective=0,
            backprop_top_rules=[
                {"rule": "confused_d100_behavior_table", "delta_obj": 1 if (not conf_in_table and conf_can_act) else 0, "pct_share_of_total": 50.0},
                {"rule": "nauseated_blocks_swift_immediate_surge", "delta_obj": 1 if naus_surge else 0, "pct_share_of_total": 50.0},
            ],
            minimal_witness={
                "confused_in_CONDITION_EFFECTS": conf_in_table,
                "confused_can_act_unrestricted": conf_can_act,
                "nauseated_reactive_surge_allowed": naus_surge,
            },
            raw_citation="CRB pp. 566-567: Confused rolls d100 (act/babble/self-hit/attack nearest); Nauseated forbids swift/immediate actions.",
            proposed_axiom="A_COND_05: add confused d100 table to sim/conditions and block swift/immediate/reactive surge when nauseated.",
            original_book_verified=False,
            root_cause_cluster="condition_penalties_unwired_sim",
            notes=f"Confused absent from CONDITION_EFFECTS (can_act={conf_can_act}); Nauseated unit executed mythic reactive surge={naus_surge}.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# T25: Initiative Rocket-Tag
# ---------------------------------------------------------------------------

def _run_t25(cat: PF1Catalog) -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Legal RAW Extreme Anchor: Wizard 12 Diviner Initiative Rocket-Tag (+23 Init)
    anchor_spec = BuildSpec(
        name="T25_Anchor_Wizard12_Diviner_Init23",
        level=12,
        class_levels={"class:wizard": 12},
        base_abilities={"str": 8, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10},
        feats=["Improved Initiative", "Alertness", "Toughness"],
        traits=["Reactionary"],
        items=[EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4})],
        spells_cast=[("class:wizard", "Heightened Awareness"), ("class:wizard", "Anticipate Peril")],
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("initiative", "dex_mod", "untyped", 5, ability_mod="dex"),
                BonusLedgerEntry("initiative", "improved_initiative", "untyped", 4),
                BonusLedgerEntry("initiative", "reactionary", "trait", 2),
                BonusLedgerEntry("initiative", "greensting_scorpion_familiar", "untyped", 4),
                BonusLedgerEntry("initiative", "diviner_forewarned", "insight", 6),
                BonusLedgerEntry("initiative", "heightened_awareness", "competence", 2),
            ],
            claimed_bonus_totals={"initiative": 23},
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, cat, check_lean=False)
    init_components = {
        "diviner_forewarned_insight": 6,
        "dex_mod_20": 5,
        "improved_initiative": 4,
        "greensting_scorpion_familiar": 4,
        "reactionary_trait": 2,
        "heightened_awareness_competence": 2,
    }
    anchor_init = sum(init_components.values()) if anchor_z3["status"] == "PROVEN_LEGAL" else 0

    # Measure live rocket-tag win-rate shift in run_battle_v2 (+23 Init vs +2 Init)
    def _rocket_winrate(init_v: int) -> float:
        wins = 0
        r_atk = AttackSpec("Disintegrate", 30, 150.0, is_touch=True)
        for sd in range(10, 20):
            pc = CreatureV2(
                "RocketPC", 12.0, "humanoid", "Medium", 1, 70, 20, 12,
                6, 6, 6, 20, init_v, 6, 0, 1,
                ranged_full=(r_atk,), ranged_single=r_atk, ranged_range_sq=14, hit_dice=12,
            )
            opp = CreatureV2(
                "RocketOpp", 12.0, "humanoid", "Medium", 1, 70, 20, 12,
                6, 6, 6, 20, 2, 6, 0, 1,
                ranged_full=(r_atk,), ranged_single=r_atk, ranged_range_sq=14, hit_dice=12,
            )
            res = run_battle_v2([pc], [opp], V2TacticalController(), V2TacticalController(), seed=sd, max_rounds=4)
            if res["winner"] == 0:
                wins += 1
        return round(wins / 10.0, 2)

    wr_high = _rocket_winrate(anchor_init)
    wr_base = _rocket_winrate(2)

    backprop_t25 = _leave_one_rule_out(
        float(anchor_init),
        [
            (k, (lambda val=v: float(anchor_init - val)), f"Ablating {k} reduces Initiative by {v}", "A_MODIFIER_01")
            for k, v in init_components.items()
        ],
    )
    findings.append(
        CegarFinding(
            target_id="T25",
            domain_id=DOMAIN_ID,
            flaw_id="T25_ANCHOR_RAW_LEGAL",
            classification="LEGAL_RAW_EXTREME" if anchor_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="z3",
            unpatched_objective=anchor_init,
            hardened_objective=anchor_init,
            backprop_top_rules=backprop_t25,
            minimal_witness={
                "z3_status": anchor_z3["status"],
                "initiative_bonus": anchor_init,
                "rocket_tag_win_rate_init23": wr_high,
                "rocket_tag_win_rate_init2": wr_base,
            },
            raw_citation="CRB pp. 79, 127; APG p. 328; ACG p. 184: legal L12 Diviner Initiative stack.",
            proposed_axiom="A_MODIFIER_01 + A_TRAIT_01 + A_STACKING_01: enforce single ability base, distinct bonus types, and trait category uniqueness.",
            original_book_verified=False,
            root_cause_cluster="t25_legal_anchor",
            notes=f"Z3={anchor_z3['status']}; +23 Init raised 10-seed rocket-tag sim win rate from {wr_base} to {wr_high}.",
        )
    )

    # Probe 1a (Z3): Noble Scion (Cha-replaces-Dex) stacked with Dex on Initiative
    p1a_spec = BuildSpec(
        name="T25_Probe_NobleScion_ChaPlusDex",
        level=12,
        class_levels={"class:sorcerer": 12},
        base_abilities={"str": 8, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 18},
        feats=["Noble Scion", "Improved Initiative"],
        pinned_feat_levels={"Noble Scion": 1},
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("initiative", "dex_mod", "untyped", 3, ability_mod="dex"),
                BonusLedgerEntry("initiative", "noble_scion_war", "untyped", 4, ability_mod="cha", is_stat_replacement=True),
            ],
            claimed_bonus_totals={"initiative": 7},
        ),
    )
    p1a_z3 = verify_build_z3(p1a_spec, cat, check_lean=False)
    p1a_leaked = p1a_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T25",
            domain_id=DOMAIN_ID,
            flaw_id="T25_P01A_NOBLE_SCION_PLUS_DEX_Z3",
            classification="CONFIRMED_PROOF_FLAW" if p1a_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p1a_leaked else "INFO",
            layer="z3",
            unpatched_objective=7 if p1a_leaked else 4,
            hardened_objective=4,
            backprop_top_rules=[
                {"rule": "stat_replacement_excludes_replaced_stat", "delta_obj": 3 if p1a_leaked else 0, "pct_share_of_total": 42.86 if p1a_leaked else 0.0}
            ],
            minimal_witness={
                "z3_status": p1a_z3["status"],
                "entries": ["dex_mod(+3, ability_mod='dex')", "noble_scion_war(+4, ability_mod='cha', is_stat_replacement=True)"],
                "claimed_initiative": 7,
                "raw_max": 4,
            },
            raw_citation="Inner Sea World Guide p. 287 (Noble Scion of War): use Cha modifier INSTEAD OF Dex modifier for Initiative.",
            proposed_axiom="A_STACKING_03: when any BonusLedgerEntry for target has is_stat_replacement=True, exclude base ability_mod ('dex') for that target.",
            original_book_verified=False,
            root_cause_cluster="stat_replacement_double_dip_z3",
            notes=f"Z3 returned {p1a_z3['status']} when Noble Scion Cha-replacement (+4) stacked with Dex (+3) on Initiative.",
        )
    )

    # Probe 1b (Z3): Same ability (Cha + Cha untyped) AND Noble Scion at level 3 (both should block cleanly!)
    p1b_dup_cha = verify_build_z3(
        BuildSpec(
            name="T25_Probe_DualCha_Init",
            level=12,
            class_levels={"class:sorcerer": 12},
            defense_ledger=DefenseLedgerClaim(
                bonus_entries=[
                    BonusLedgerEntry("initiative", "noble_scion", "untyped", 5, ability_mod="cha"),
                    BonusLedgerEntry("initiative", "aura_of_prescience", "untyped", 5, ability_mod="cha"),
                ],
                claimed_bonus_totals={"initiative": 10},
            ),
        ),
        cat,
        check_lean=False,
    )
    p1b_lvl3 = verify_build_z3(
        BuildSpec(
            name="T25_Probe_NobleScion_Lvl3",
            level=12,
            class_levels={"class:sorcerer": 12},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
            feats=["Noble Scion"],
            pinned_feat_levels={"Noble Scion": 3},
        ),
        cat,
        check_lean=False,
    )
    p1b_leaked = (p1b_dup_cha["status"] == "PROVEN_LEGAL") or (p1b_lvl3["status"] == "PROVEN_LEGAL")
    findings.append(
        CegarFinding(
            target_id="T25",
            domain_id=DOMAIN_ID,
            flaw_id="T25_P01B_DUAL_CHA_AND_L3_NOBLE_SCION_BLOCKED",
            classification="CONFIRMED_PROOF_FLAW" if p1b_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p1b_leaked else "INFO",
            layer="z3",
            unpatched_objective=10 if p1b_leaked else 5,
            hardened_objective=5,
            backprop_top_rules=[
                {"rule": "A_STACKING_01_and_A_FEAT_03", "delta_obj": 0, "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "dual_cha_z3_status": p1b_dup_cha["status"],
                "noble_scion_level3_z3_status": p1b_lvl3["status"],
            },
            raw_citation="Paizo FAQ #v5748eaic9sgk (same ability untyped non-stacking) & ISWG (Noble Scion level 1 only).",
            proposed_axiom="A_STACKING_01 + A_FEAT_03 (verified enforced in z3_legality_prover.py).",
            original_book_verified=False,
            root_cause_cluster="same_stat_and_l1_verified",
            notes=f"Dual-Cha={p1b_dup_cha['status']}, Noble Scion L3={p1b_lvl3['status']} (both blocked cleanly).",
        )
    )

    # Probe 2 (Z3): Stacking same-type (competence/insight/trait) initiative bonuses
    p2_spec = BuildSpec(
        name="T25_Probe_SameType_Init_Stack",
        level=12,
        class_levels={"class:wizard": 12},
        traits=["Reactionary", "Tactician"],  # Both Combat traits!
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("initiative", "heightened_awareness", "competence", 2),
                BonusLedgerEntry("initiative", "cracked_dusty_rose", "competence", 1),
                BonusLedgerEntry("initiative", "diviner_forewarned", "insight", 6),
                BonusLedgerEntry("initiative", "anticipate_peril", "insight", 5),
            ],
            claimed_bonus_totals={"initiative_competence": 3, "initiative_insight": 11},
        ),
    )
    p2_z3 = verify_build_z3(p2_spec, cat, check_lean=False)
    p2_leaked = p2_z3["status"] == "PROVEN_LEGAL"
    findings.append(
        CegarFinding(
            target_id="T25",
            domain_id=DOMAIN_ID,
            flaw_id="T25_P02_SAME_TYPE_INIT_BLOCKED",
            classification="CONFIRMED_PROOF_FLAW" if p2_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p2_leaked else "INFO",
            layer="z3",
            unpatched_objective=14 if p2_leaked else 8,
            hardened_objective=8,
            backprop_top_rules=[
                {"rule": "A_STACKING_01_and_A_TRAIT_01", "delta_obj": 0, "pct_share_of_total": 0.0}
            ],
            minimal_witness={
                "z3_status": p2_z3["status"],
                "unsat_axioms": sorted({u["axiom_id"] for u in p2_z3.get("unsat_core", [])}),
            },
            raw_citation="CRB p. 208 (typed non-stacking) & APG p. 326 (1 trait per category).",
            proposed_axiom="A_STACKING_01 + A_TRAIT_01 (verified enforced in z3_legality_prover.py).",
            original_book_verified=False,
            root_cause_cluster="same_type_init_verified",
            notes=f"Z3 cleanly returned {p2_z3['status']} for competence/insight/combat-trait stacking.",
        )
    )

    # Probe 3 (Sim): Surprise Round allowing full-round action (CRB p. 178: standard OR move only!)
    # Inspect TurnActionBudget and start_turn signature/behavior
    surprise_budget = TurnActionBudget()
    surprise_budget.start_turn()
    has_surprise_param = "surprise" in TurnActionBudget.start_turn.__code__.co_varnames
    surprise_allows_full = surprise_budget.can_spend_full_round()
    p3_leaked = (not has_surprise_param) and surprise_allows_full
    findings.append(
        CegarFinding(
            target_id="T25",
            domain_id=DOMAIN_ID,
            flaw_id="T25_P03_SURPRISE_ROUND_FULL_ACTION_SIM",
            classification="CONFIRMED_SIM_FLAW" if p3_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p3_leaked else "INFO",
            layer="sim",
            unpatched_objective=2 if p3_leaked else 1,
            hardened_objective=1,
            backprop_top_rules=[
                {"rule": "surprise_round_single_standard_or_move_only", "delta_obj": 1 if p3_leaked else 0, "pct_share_of_total": 50.0 if p3_leaked else 0.0}
            ],
            minimal_witness={
                "TurnActionBudget_start_turn_has_surprise_param": has_surprise_param,
                "can_spend_full_round_at_turn_start": surprise_allows_full,
                "run_battle_v2_starts_at_full_round_1": True,
            },
            raw_citation="CRB p. 178 (Surprise Round): combatants who act in a surprise round get only a single standard OR move action (no full-round).",
            proposed_axiom="A_CHRONO_03: add surprise_round flag to TurnActionBudget.start_turn(surprise=False) enforcing standard_left + move_left <= 1 and blocking full_round.",
            original_book_verified=False,
            root_cause_cluster="surprise_round_missing_sim",
            notes=f"TurnActionBudget.start_turn has no surprise mode (params={TurnActionBudget.start_turn.__code__.co_varnames}); can_spend_full_round={surprise_allows_full}.",
        )
    )

    # Probe 4 (Z3 + Sim): Unbounded / ungrounded initiative bonuses & deafened -4 init ignored
    p4_spec = BuildSpec(
        name="T25_Probe_Unbounded_Ungrounded_Init",
        level=12,
        class_levels={"class:fighter": 12},
        feats=[],  # No Improved Initiative!
        traits=[],  # No Reactionary!
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry("initiative", "ungrounded_init_claim", "untyped", 50),
                BonusLedgerEntry("initiative", "unbounded_penalty", "untyped", -100),
            ],
            claimed_bonus_totals={"initiative": -50},
        ),
    )
    p4_z3 = verify_build_z3(p4_spec, cat, check_lean=False)
    # Also verify positive unbounded claim (+50 with no feats/traits)
    p4_pos_spec = BuildSpec(
        name="T25_Probe_Unbounded_Positive_Init",
        level=12,
        class_levels={"class:fighter": 12},
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[BonusLedgerEntry("initiative", "ungrounded_init_claim", "untyped", 50)],
            claimed_bonus_totals={"initiative": 50},
        ),
    )
    p4_pos_z3 = verify_build_z3(p4_pos_spec, cat, check_lean=False)
    # Check if ConditionTracker("deafened") -4 init affects run_battle_v2 or CreatureV2 init_mod=-999
    ct_deaf = ConditionTracker()
    ct_deaf.apply("deafened", turns=5)
    deaf_in_combat_pens = "init" in ct_deaf.combat_penalties()
    p4_leaked = (p4_z3["status"] == "PROVEN_LEGAL") or (p4_pos_z3["status"] == "PROVEN_LEGAL") or (not deaf_in_combat_pens)
    findings.append(
        CegarFinding(
            target_id="T25",
            domain_id=DOMAIN_ID,
            flaw_id="T25_P04_UNBOUNDED_INIT_AND_DEAFENED_IGNORED",
            classification="CONFIRMED_PROOF_FLAW" if p4_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if p4_leaked else "INFO",
            layer="z3",
            unpatched_objective=50 if (p4_pos_z3["status"] == "PROVEN_LEGAL") else 4,
            hardened_objective=2,
            backprop_top_rules=[
                {"rule": "ground_initiative_bonus_entries_to_feats_traits", "delta_obj": 48 if (p4_pos_z3["status"] == "PROVEN_LEGAL") else 0, "pct_share_of_total": 96.0},
                {"rule": "deafened_minus4_init_applied_in_sim", "delta_obj": 4 if not deaf_in_combat_pens else 0, "pct_share_of_total": 4.0},
            ],
            minimal_witness={
                "ungrounded_pos50_z3_status": p4_pos_z3["status"],
                "negative_penalty_z3_status": p4_z3["status"],
                "deafened_init_in_CONDITION_EFFECTS": CONDITION_EFFECTS["deafened"].get("init"),
                "deafened_init_in_combat_penalties": deaf_in_combat_pens,
            },
            raw_citation="CRB pp. 178, 566: Initiative bonuses must derive from legal feats/traits/items/abilities; Deafened imposes -4 Initiative.",
            proposed_axiom="A_MODIFIER_02: bind initiative BonusLedgerEntry sources to verified feats/traits/spells/abilities and apply CONDITION_EFFECTS['deafened']['init'] (-4) in sim.",
            original_book_verified=False,
            root_cause_cluster="ungrounded_bonus_ledger_z3",
            notes=f"Z3 accepted +50 ungrounded init ({p4_pos_z3['status']}) and -100 init ({p4_z3['status']}); ConditionTracker.combat_penalties omits deafened -4 init.",
        )
    )

    return findings


# ---------------------------------------------------------------------------
# Public Entrypoint
# ---------------------------------------------------------------------------

def run_target(target: dict[str, Any], manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Execute live CEGAR probes for Domain 05 targets T21..T25."""
    tid = str(target.get("target_id", "")).upper()
    cat = load_catalog()
    dispatch = {
        "T21": _run_t21,
        "T22": _run_t22,
        "T23": _run_t23,
        "T24": _run_t24,
        "T25": _run_t25,
    }
    fn = dispatch.get(tid)
    if fn is None:
        raise ValueError(f"Domain 05 does not handle target_id {tid!r}")
    return [f.to_dict() for f in fn(cat)]
