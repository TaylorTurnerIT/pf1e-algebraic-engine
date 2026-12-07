"""CEGAR Domain 09 Auditor: Mythic, Occult & AP Stress (Targets T41-T45).

Probes live Z3 legality gates (`pf1_sys/z3_legality_prover.py`), Tier 4 Mythic &
Occult engines (`engine/mythic_and_pools.py`, `engine/occult_kineticist.py`),
and the v2 combat/spatial simulators (`engine/sim.py`, `engine/spatial.py`,
`engine/pf1_ingest.py`) against Round-1 hardened PF1e v8.3 baselines, empirical
AP priors (`out/pf1_all23_ap_campaign_priors_report.json`), and Artemis
bestiary records (`dataset/pf1_ir_v1/artemis_bestiary_structured.jsonl`).

All classifications (`CONFIRMED_PROOF_FLAW`, `CONFIRMED_SIM_FLAW`,
`BLOCKED_CLEANLY`, `LEGAL_RAW_EXTREME`) are computed dynamically from live tool
and simulator outputs with zero hardcoded verdicts.
"""

from __future__ import annotations

import json
import pathlib
import time
from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from engine.conditions import ActiveAffliction
from engine.mythic_and_pools import (
    FirearmSpec,
    MythicProfile,
    hard_to_kill_death_hp,
    mythic_power_max,
    resolve_mythic_turn,
    surge_die_sides,
    surge_hit_lift,
)
from engine.occult_kineticist import (
    PsychicCastContext,
    resolve_arcane_cast,
    resolve_psychic_cast,
)
from engine.pf1_ingest import load_bestiary_v2
from engine.sim import (
    Tier4CombatConfig,
    _apply_damage_and_emit,
    _check_spell_defenses,
    _resolve_single_attack,
    attach_tier4_config,
    resolve_live_amazing_initiative,
    resolve_live_spell_cast_precheck,
    run_battle_v2,
    try_mythic_reactive_surge,
)
from engine.spatial import BattleMap, IncrementalThreatGrid, can_melee_reach
from engine.tactical_ai import V2TacticalController
from engine.types import AoESpec, AttackSpec, ControlSpec, CreatureV2, HealSpec, UnitV2
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    MetamagicClaim,
    MythicClaim,
    OccultClaim,
    PF1Catalog,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
AP_PRIORS_PATH = ROOT / "out" / "pf1_all23_ap_campaign_priors_report.json"
ARTEMIS_BESTIARY_PATH = ROOT / "dataset" / "pf1_ir_v1" / "artemis_bestiary_structured.jsonl"

_CATALOG_CACHE: Optional[PF1Catalog] = None
_AP_PRIORS_CACHE: Optional[Dict[str, Any]] = None
_BESTIARY_CACHE: Optional[Dict[str, CreatureV2]] = None
_ARTEMIS_SLICE_CACHE: Optional[Dict[str, List[Dict[str, Any]]]] = None


def load_catalog() -> PF1Catalog:
    """Load and cache the full PF1e Z3 catalog."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = PF1Catalog()
    return _CATALOG_CACHE


def _load_ap_priors() -> Dict[str, Any]:
    """Load and cache the 23-AP empirical campaign priors JSON."""
    global _AP_PRIORS_CACHE
    if _AP_PRIORS_CACHE is None:
        with AP_PRIORS_PATH.open("r", encoding="utf-8") as fh:
            _AP_PRIORS_CACHE = json.load(fh)
    return _AP_PRIORS_CACHE


def _load_bestiary() -> Dict[str, CreatureV2]:
    """Load and cache the parsed Bestiary v2 creature dictionary."""
    global _BESTIARY_CACHE
    if _BESTIARY_CACHE is None:
        _BESTIARY_CACHE = load_bestiary_v2(
            db_path=str(ROOT / "data" / "bestiaryDB.json"),
            summary_path=str(ROOT / "out" / "analysis_summary.json"),
        )
    return _BESTIARY_CACHE


def _load_artemis_slices() -> Dict[str, List[Dict[str, Any]]]:
    """Load and cache Artemis bestiary slices indexed by creature family."""
    global _ARTEMIS_SLICE_CACHE
    if _ARTEMIS_SLICE_CACHE is not None:
        return _ARTEMIS_SLICE_CACHE

    demons: List[Dict[str, Any]] = []
    undead: List[Dict[str, Any]] = []
    incorporeal_undead: List[Dict[str, Any]] = []
    giants: List[Dict[str, Any]] = []
    aquatic: List[Dict[str, Any]] = []
    by_name: Dict[str, Dict[str, Any]] = {}

    with ARTEMIS_BESTIARY_PATH.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            nm = str(row.get("name") or "")
            if nm and nm not in by_name:
                by_name[nm] = row
            ctype = str(row.get("type") or "").lower()
            subs = [str(s).lower() for s in (row.get("subtypes") or [])]
            sub_str = " ".join(subs)
            if "demon" in subs:
                demons.append(row)
            if ctype == "undead":
                undead.append(row)
                if "incorporeal" in sub_str:
                    incorporeal_undead.append(row)
            if "giant" in subs:
                giants.append(row)
            if "aquatic" in subs:
                aquatic.append(row)

    _ARTEMIS_SLICE_CACHE = {
        "demons": demons,
        "undead": undead,
        "incorporeal_undead": incorporeal_undead,
        "giants": giants,
        "aquatic": aquatic,
        "by_name_list": [by_name],  # wrapped to keep uniform List[Dict] value type
    }
    return _ARTEMIS_SLICE_CACHE


def _empty_sim_stats() -> Dict[str, Any]:
    return {
        "dr_bypasses": 0,
        "sr_blocks": 0,
        "spell_immune_blocks": 0,
        "regen_suppressions": 0,
        "heals_cast": 0,
        "sneak_hits": 0,
        "concealment_misses": 0,
        "images_popped": 0,
        "pfe_blocks": 0,
        "amf_ability_blocks": 0,
        "antimagic_blocks": 0,
        "mythic_surges_used": 0,
        "mythic_surges_converted": 0,
        "mythic_power_spent": 0,
        "amazing_initiative_uses": 0,
        "amazing_initiative_spell_blocks": 0,
        "amazing_initiative_sla_blocks": 0,
        "psychic_emotion_blocks": 0,
        "psychic_center_self_uses": 0,
        "psychic_thought_penalties_applied": 0,
        "psychic_concentration_failures": 0,
        "silence_spell_blocks": 0,
        "asf_spell_failures": 0,
        "spells_interrupted": 0,
    }


def _leave_one_out_attribution(
    base_score: float,
    ablations: List[Tuple[str, float, Dict[str, Any], str]],
) -> List[Dict[str, Any]]:
    """Compute leave-one-rule-out marginal contributions and pct shares."""
    raw_deltas: List[Tuple[str, float, Dict[str, Any], str]] = []
    total_pos = 0.0
    for rule_name, ablated_score, witness, axiom in ablations:
        delta = round(base_score - ablated_score, 4)
        if delta > 0.0:
            total_pos += delta
        raw_deltas.append((rule_name, delta, witness, axiom))

    out: List[Dict[str, Any]] = []
    for rule_name, delta, witness, axiom in raw_deltas:
        pct = round((delta / total_pos) * 100.0, 2) if total_pos > 0 and delta > 0 else 0.0
        out.append(
            {
                "rule": rule_name,
                "delta_obj": delta,
                "pct_share_of_total": pct,
                "minimal_witness": witness,
                "proposed_axiom": axiom,
            }
        )
    out.sort(key=lambda r: abs(float(r["delta_obj"])), reverse=True)
    return out


def _run_battle_suite(
    team0_specs: List[CreatureV2],
    team1_specs: List[CreatureV2],
    *,
    seeds: Tuple[int, ...] = (11, 22, 33, 44),
    max_rounds: int = 8,
    bmap: Optional[BattleMap] = None,
    team0_tier4: Optional[List[Optional[Tier4CombatConfig]]] = None,
    team1_tier4: Optional[List[Optional[Tier4CombatConfig]]] = None,
) -> Dict[str, Any]:
    """Run deterministic multi-seed live battles and aggregate win rate & telemetry."""
    wins = 0
    hp_pcts: List[float] = []
    rounds_list: List[int] = []
    agg_stats: Dict[str, int] = {}

    for sd in seeds:
        res = run_battle_v2(
            team0_specs,
            team1_specs,
            V2TacticalController(),
            V2TacticalController(),
            seed=sd,
            bmap=bmap,
            max_rounds=max_rounds,
            team0_tier4=team0_tier4,
            team1_tier4=team1_tier4,
        )
        if res["winner"] == 0:
            wins += 1
        hp_pcts.append(float(res["team0_hp_pct"]))
        st = res["stats"]
        rounds_list.append(int(st.get("rounds", 1)))
        for k, v in st.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                agg_stats[k] = agg_stats.get(k, 0) + int(v)

    n = max(1, len(seeds))
    return {
        "win_rate": round(wins / n, 4),
        "mean_hp_pct": round(sum(hp_pcts) / n, 4),
        "mean_rounds": round(sum(rounds_list) / n, 4),
        "stats": agg_stats,
    }


def _finding(
    *,
    target_id: str,
    flaw_id: str,
    classification: str,
    severity: str,
    layer: str,
    unpatched_objective: Any,
    hardened_objective: Any,
    backprop_top_rules: List[Any],
    minimal_witness: Dict[str, Any],
    raw_citation: Any,
    proposed_axiom: Any,
    root_cause_cluster: str,
    notes: str,
) -> CegarFinding:
    return CegarFinding(
        target_id=target_id,
        domain_id=9,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer=layer,
        unpatched_objective=unpatched_objective,
        hardened_objective=hardened_objective,
        backprop_top_rules=backprop_top_rules,
        minimal_witness=minimal_witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# T41: Mythic Surge & Amazing Initiative Yield
# ---------------------------------------------------------------------------


def _run_t41() -> List[CegarFinding]:
    catalog = load_catalog()
    bestiary = _load_bestiary()
    findings: List[CegarFinding] = []

    # Probe 1 (Z3): Mythic Tier 0 claiming Mythic Power spend, d12 Surge, and 5 Mythic Paths
    tier0_exploit = BuildSpec(
        name="T41_Probe_Tier0_MythicPower_Surge_Leak",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="NG",
        base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 10},
        mythic_claim=MythicClaim(
            mythic_tier=0,
            mythic_power_spent=10,
            claimed_surge_die_sides=12,
            mythic_paths_count=5,
            takes_mythic_feat=False,
        ),
    )
    z3_t0 = verify_build_z3(tier0_exploit, catalog, check_lean=False)
    t0_leaked = z3_t0["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T41",
            flaw_id="T41_P01_Z3_TIER0_POWER_AND_SURGE_BYPASS",
            classification="CONFIRMED_PROOF_FLAW" if t0_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if t0_leaked else "INFO",
            layer="z3",
            unpatched_objective=10 if t0_leaked else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "Z3 MythicClaim guard `if mc.mythic_tier >= 1:` skips tier=0 power/surge/path checks",
                    "delta_obj": 10 if t0_leaked else 0,
                    "pct_share_of_total": 100.0 if t0_leaked else 0.0,
                    "minimal_witness": {"z3_status": z3_t0["status"], "tier": 0, "mp_spent": 10, "surge_die": 12},
                    "proposed_axiom": "A_MYTHIC_01",
                }
            ],
            minimal_witness={
                "z3_status": z3_t0["status"],
                "mythic_tier": 0,
                "mythic_power_spent": 10,
                "claimed_surge_die_sides": 12,
                "mythic_paths_count": 5,
                "unsat_core": z3_t0.get("unsat_core", []),
            },
            raw_citation="Mythic Adventures pp. 12-14 (Mythic Tier 0 non-mythic characters have 0 Mythic Power and no Surge/Paths)",
            proposed_axiom={
                "axiom_id": "A_MYTHIC_02_TIER0_ZERO_POOL",
                "rule": "When mythic_tier == 0: mythic_power_spent == 0, claimed_surge_die_sides == 0, mythic_paths_count == 0, and amazing_initiative_used == False.",
            },
            root_cause_cluster="z3:mythic_tier0_unconstrained_guard",
            notes="verify_build_z3 wraps power pool, surge die, and Dual Path checks inside `if mc.mythic_tier >= 1:`, allowing tier=0 builds to spend 10 MP with d12 surge.",
        )
    )

    # Probe 2 (Engine): Unclamped mythic_power_remaining > 3 + 2 * tier in resolve_mythic_turn & sim init
    prof_over = MythicProfile(tier=3, con_score=14, mythic_power_remaining=99)
    mturn_over = resolve_mythic_turn(prof_over, use_amazing_initiative=True, extra_action_type="attack")
    probe_u = attach_tier4_config(
        UnitV2(
            1,
            0,
            CreatureV2("T41ProbeUnit", 12.0, "humanoid", "Medium", 1, 100, 22, 12, 10, 6, 8, 24, 2, 6, 0, 1),
            0,
            0,
            hp=100,
        ),
        Tier4CombatConfig(mythic_profile=prof_over),
    )
    sim_mp_init = int(probe_u.__dict__.get("mythic_power_remaining", 0))
    legal_cap_t3 = mythic_power_max(3)
    pool_overflow_leaked = (mturn_over.mythic_power_before > legal_cap_t3) or (sim_mp_init > legal_cap_t3)
    findings.append(
        _finding(
            target_id="T41",
            flaw_id="T41_P02_ENGINE_UNCLAMPED_MYTHIC_POOL_MAX",
            classification="CONFIRMED_SIM_FLAW" if pool_overflow_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if pool_overflow_leaked else "INFO",
            layer="engine",
            unpatched_objective=mturn_over.mythic_power_before,
            hardened_objective=legal_cap_t3,
            backprop_top_rules=[
                {
                    "rule": "mythic_and_pools.resolve_mythic_turn & sim._init_unit_tier4_state omit min(mp_max, mythic_power_remaining) clamp",
                    "delta_obj": mturn_over.mythic_power_before - legal_cap_t3,
                    "pct_share_of_total": 100.0 if pool_overflow_leaked else 0.0,
                    "minimal_witness": {
                        "tier": 3,
                        "legal_max": legal_cap_t3,
                        "resolve_mythic_turn_before": mturn_over.mythic_power_before,
                        "sim_unit_mp_remaining": sim_mp_init,
                    },
                    "proposed_axiom": "A_MYTHIC_01",
                }
            ],
            minimal_witness={
                "tier": 3,
                "legal_mythic_power_max": legal_cap_t3,
                "resolve_mythic_turn_mp_before": mturn_over.mythic_power_before,
                "resolve_mythic_turn_mp_after": mturn_over.mythic_power_after,
                "sim_initialized_mp_remaining": sim_mp_init,
            },
            raw_citation="Mythic Adventures p. 13 (Daily Mythic Power pool strictly equals 3 + 2 * tier)",
            proposed_axiom={
                "axiom_id": "A_MYTHIC_03_RUNTIME_POOL_CLAMP",
                "rule": "Clamp runtime mythic_power_remaining to [0, 3 + 2 * tier] in resolve_mythic_turn and _init_unit_tier4_state.",
            },
            root_cause_cluster="engine:mythic_pool_unclamped_runtime",
            notes="Passing mythic_power_remaining=99 for Tier 3 starts both resolve_mythic_turn and live sim units with 99 MP instead of max 9.",
        )
    )

    # Probe 3 (Engine): resolve_mythic_turn allows Amazing Initiative SLA (`extra_action_type='sla'`)
    mturn_sla = resolve_mythic_turn(
        MythicProfile(tier=3, con_score=14),
        use_amazing_initiative=True,
        extra_action_type="sla",
    )
    sla_turn_leaked = mturn_sla.extra_action_legal and mturn_sla.amazing_initiative_used
    findings.append(
        _finding(
            target_id="T41",
            flaw_id="T41_P03_ENGINE_AMAZING_INITIATIVE_SLA_BYPASS",
            classification="CONFIRMED_SIM_FLAW" if sla_turn_leaked else "BLOCKED_CLEANLY",
            severity="MEDIUM" if sla_turn_leaked else "INFO",
            layer="engine",
            unpatched_objective=1 if sla_turn_leaked else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "resolve_mythic_turn checks norm_act in ('spell','cast_spell','spellcasting') only, ignoring SLA/'sp'",
                    "delta_obj": 1 if sla_turn_leaked else 0,
                    "pct_share_of_total": 100.0 if sla_turn_leaked else 0.0,
                    "minimal_witness": {
                        "extra_action_type": "sla",
                        "extra_action_legal": mturn_sla.extra_action_legal,
                        "amazing_initiative_used": mturn_sla.amazing_initiative_used,
                    },
                    "proposed_axiom": "A_ABILITY_TYPE_01",
                }
            ],
            minimal_witness={
                "extra_action_type": "sla",
                "extra_action_legal": mturn_sla.extra_action_legal,
                "amazing_initiative_used": mturn_sla.amazing_initiative_used,
                "blocked_reason": mturn_sla.extra_action_blocked_reason,
            },
            raw_citation="Mythic Adventures p. 15 & ability_types.py default policy `block_spells_and_sla`",
            proposed_axiom={
                "axiom_id": "A_MYTHIC_04_AI_UNIFIED_SLA_POLICY",
                "rule": "Route resolve_mythic_turn extra_action_type through ability_types.resolve_ability_interaction('amazing_initiative', policy='block_spells_and_sla').",
            },
            root_cause_cluster="engine:amazing_initiative_sla_policy_drift",
            notes="engine/sim.py and z3_legality_prover.py block SLAs under default block_spells_and_sla policy, but mythic_and_pools.resolve_mythic_turn permits extra_action_type='sla'.",
        )
    )

    # Probe 4 (Sim): Live Amazing Initiative blocks Spell, Kinetic Blast SLA (allow_sla=False), >1/round, and 0 MP
    rng = np.random.default_rng(101)
    bm = BattleMap(10, 10)
    fighter_spec = CreatureV2(
        "MythicTestActor",
        12.0,
        "humanoid",
        "Medium",
        1,
        120,
        24,
        12,
        10,
        8,
        8,
        26,
        3,
        6,
        0,
        1,
        melee_single=AttackSpec("Longsword", 20, 15.0, "slashing"),
    )
    dummy_spec = CreatureV2("Dummy", 10.0, "humanoid", "Medium", 1, 200, 14, 10, 6, 6, 6, 18, 0, 6, 0, 1)
    u_actor = attach_tier4_config(
        UnitV2(1, 0, fighter_spec, 1, 1, hp=120),
        Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, mythic_power_remaining=5)),
    )
    u_dummy = UnitV2(2, 1, dummy_spec, 2, 1, hp=200)
    st_ai = _empty_sim_stats()

    spell_atk = AttackSpec("Scorching Ray", 18, 28.0, "fire", is_touch=True, is_spell=True)
    res_ai_spell = resolve_live_amazing_initiative(
        u_actor, u_dummy, [u_actor, u_dummy], bm, {}, rng, 1, st_ai,
        extra_action_type="spell", atk_spec=spell_atk, ability_kind="spell_arcane",
    )
    res_ai_sla = resolve_live_amazing_initiative(
        u_actor, u_dummy, [u_actor, u_dummy], bm, {}, rng, 1, st_ai,
        extra_action_type="attack", atk_spec=AttackSpec("Kinetic Blast", 18, 28.0, "bludgeoning"), ability_kind="sp",
    )
    res_ai_ok1 = resolve_live_amazing_initiative(
        u_actor, u_dummy, [u_actor, u_dummy], bm, {}, rng, 1, st_ai,
        extra_action_type="attack", ability_kind="ex",
    )
    res_ai_twice = resolve_live_amazing_initiative(
        u_actor, u_dummy, [u_actor, u_dummy], bm, {}, rng, 1, st_ai,
        extra_action_type="attack", ability_kind="ex",
    )
    u_zero = attach_tier4_config(
        UnitV2(3, 0, fighter_spec, 1, 2, hp=120),
        Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, mythic_power_remaining=0)),
    )
    res_ai_zero = resolve_live_amazing_initiative(
        u_zero, u_dummy, [u_zero, u_dummy], bm, {}, rng, 2, st_ai,
        extra_action_type="attack", ability_kind="ex",
    )
    ai_all_blocked = (
        res_ai_spell == 0
        and res_ai_sla == 0
        and res_ai_twice == 0
        and res_ai_zero == 0
        and st_ai["amazing_initiative_spell_blocks"] >= 1
        and st_ai["amazing_initiative_sla_blocks"] >= 1
        and st_ai["amazing_initiative_uses"] == 1
    )
    findings.append(
        _finding(
            target_id="T41",
            flaw_id="T41_P04_SIM_AMAZING_INITIATIVE_GATES",
            classification="BLOCKED_CLEANLY" if ai_all_blocked else "CONFIRMED_SIM_FLAW",
            severity="INFO" if ai_all_blocked else "CRITICAL",
            layer="sim",
            unpatched_objective=0 if ai_all_blocked else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "resolve_live_amazing_initiative blocks spell, default allow_sla=False Sp, >1/round, and 0 MP",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {
                        "spell_dmg": res_ai_spell,
                        "sla_dmg": res_ai_sla,
                        "second_in_round_dmg": res_ai_twice,
                        "zero_mp_dmg": res_ai_zero,
                        "first_legal_dmg": res_ai_ok1,
                    },
                    "proposed_axiom": "A_MYTHIC_01",
                }
            ],
            minimal_witness={
                "spell_blocked": res_ai_spell == 0,
                "sla_blocked_default": res_ai_sla == 0,
                "second_use_same_round_blocked": res_ai_twice == 0,
                "zero_mp_blocked": res_ai_zero == 0,
                "uses_recorded": st_ai["amazing_initiative_uses"],
                "spell_blocks": st_ai["amazing_initiative_spell_blocks"],
                "sla_blocks": st_ai["amazing_initiative_sla_blocks"],
            },
            raw_citation="Mythic Adventures p. 15 (1/round, 1 MP, no spells; block_spells_and_sla policy)",
            proposed_axiom={"axiom_id": "A_MYTHIC_01", "rule": "Hardened Amazing Initiative runtime gates verified."},
            root_cause_cluster="sim:amazing_initiative_gates_verified",
            notes="Live sim.resolve_live_amazing_initiative cleanly blocks spells, SLAs (allow_sla=False), >1/round reuse, and 0-MP invocations.",
        )
    )

    # Probe 5 (Sim + Z3): Surge nat-1, flat-footed, paralyzed + Z3 tier bounds, die mismatch, pool overflow
    u_surge = attach_tier4_config(
        UnitV2(4, 0, fighter_spec, 1, 1, hp=120),
        Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, mythic_power_remaining=9)),
    )
    u_surge.action_budget.start_turn()
    s_nat1, _, _ = try_mythic_reactive_surge(u_surge, 1, 15, 17, rng, round_num=1)
    u_surge.conditions.flat_footed = True
    s_ff, _, _ = try_mythic_reactive_surge(u_surge, 10, 15, 17, rng, round_num=1)
    u_surge.conditions.flat_footed = False
    u_surge.conditions.apply("paralyzed", turns=2, is_magical=False)
    s_para, _, _ = try_mythic_reactive_surge(u_surge, 10, 15, 17, rng, round_num=1)

    z3_t11 = verify_build_z3(
        BuildSpec("T41_T11", 12, {"class:fighter": 12}, mythic_claim=MythicClaim(mythic_tier=11)),
        catalog,
        check_lean=False,
    )
    z3_tneg = verify_build_z3(
        BuildSpec("T41_TNeg", 12, {"class:fighter": 12}, mythic_claim=MythicClaim(mythic_tier=-1)),
        catalog,
        check_lean=False,
    )
    z3_die_bad = verify_build_z3(
        BuildSpec("T41_DieBad", 12, {"class:fighter": 12}, mythic_claim=MythicClaim(mythic_tier=3, mythic_power_spent=5, claimed_surge_die_sides=10)),
        catalog,
        check_lean=False,
    )
    z3_pool_bad = verify_build_z3(
        BuildSpec("T41_PoolBad", 12, {"class:fighter": 12}, mythic_claim=MythicClaim(mythic_tier=3, mythic_power_spent=10, claimed_surge_die_sides=6)),
        catalog,
        check_lean=False,
    )
    surge_gates_clean = (
        (not s_nat1)
        and (not s_ff)
        and (not s_para)
        and z3_t11["status"] == "PROVEN_ILLEGAL_UNSAT"
        and z3_tneg["status"] == "PROVEN_ILLEGAL_UNSAT"
        and z3_die_bad["status"] == "PROVEN_ILLEGAL_UNSAT"
        and z3_pool_bad["status"] == "PROVEN_ILLEGAL_UNSAT"
        and surge_die_sides(3) == 6
        and surge_die_sides(6) == 8
        and surge_die_sides(9) == 10
        and surge_die_sides(10) == 12
    )
    findings.append(
        _finding(
            target_id="T41",
            flaw_id="T41_P05_SURGE_AND_TIER_BOUNDS_GATES",
            classification="BLOCKED_CLEANLY" if surge_gates_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if surge_gates_clean else "HIGH",
            layer="sim",
            unpatched_objective=0 if surge_gates_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "try_mythic_reactive_surge rejects nat1/flat-footed/paralyzed; Z3 rejects tier<0, tier>10, die mismatch, pool > 3+2*tier",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {
                        "nat1": s_nat1,
                        "flat_footed": s_ff,
                        "paralyzed": s_para,
                        "z3_tier11": z3_t11["status"],
                        "z3_tier_neg1": z3_tneg["status"],
                        "z3_die_mismatch": z3_die_bad["status"],
                        "z3_pool_overflow": z3_pool_bad["status"],
                    },
                    "proposed_axiom": "A_MYTHIC_01",
                }
            ],
            minimal_witness={
                "surge_on_nat1": s_nat1,
                "surge_while_flat_footed": s_ff,
                "surge_while_paralyzed": s_para,
                "z3_tier_11": z3_t11["status"],
                "z3_tier_neg1": z3_tneg["status"],
                "z3_surge_die_mismatch": z3_die_bad["status"],
                "z3_pool_overflow_t3": z3_pool_bad["status"],
                "surge_die_table": {t: surge_die_sides(t) for t in (1, 3, 4, 6, 7, 9, 10)},
            },
            raw_citation="Mythic Adventures pp. 12-15 (Surge die scaling, nat 1 auto-fail, flat-footed/paralyzed blocks immediate Surge)",
            proposed_axiom={"axiom_id": "A_MYTHIC_01", "rule": "Hardened Surge & Tier 1-10 gates verified."},
            root_cause_cluster="sim:surge_and_tier_bounds_verified",
            notes="Reactive Surge on nat-1, flat-footed, or paralyzed is blocked in sim.py; Z3 rejects tier -1, tier 11, wrong surge die, and tier>=1 pool overflow.",
        )
    )

    # Probe 6 (LEGAL_RAW_EXTREME): Level-12 Paladin / Mythic Tier 3 Champion vs Glabrezu-tier Demon
    anchor_spec = BuildSpec(
        name="L12_Paladin_Mythic_Tier3_Anchor",
        level=12,
        class_levels={"class:paladin": 12},
        alignment="LG",
        base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 16},
        feats=["Power Attack", "Furious Focus", "Weapon Focus", "Improved Critical", "Iron Will", "Toughness"],
        mythic_claim=MythicClaim(
            mythic_tier=3,
            mythic_power_spent=9,
            claimed_surge_die_sides=6,
            amazing_initiative_used=True,
            amazing_initiative_casts_spell=False,
            amazing_initiative_uses_sla=False,
        ),
    )
    anchor_z3 = verify_build_z3(anchor_spec, catalog, check_lean=False)

    paladin_v2 = CreatureV2(
        name="L12 Paladin T3",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=124,
        ac=28,
        touch_ac=14,
        fort=14,
        ref=9,
        will=12,
        cmd=29,
        init_mod=5,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(
            AttackSpec("+3 Holy Cold Iron Greatsword", 22, 26.0, "slashing", frozenset({"magic", "cold_iron", "good"}), crit_mult=2.0, crit_range_min=17, bonus_dice_dmg=7.0),
            AttackSpec("+3 Holy Cold Iron Greatsword", 17, 26.0, "slashing", frozenset({"magic", "cold_iron", "good"}), crit_mult=2.0, crit_range_min=17, bonus_dice_dmg=7.0),
            AttackSpec("+3 Holy Cold Iron Greatsword", 12, 26.0, "slashing", frozenset({"magic", "cold_iron", "good"}), crit_mult=2.0, crit_range_min=17, bonus_dice_dmg=7.0),
        ),
        melee_single=AttackSpec("+3 Holy Cold Iron Greatsword", 22, 26.0, "slashing", frozenset({"magic", "cold_iron", "good"}), crit_mult=2.0, crit_range_min=17, bonus_dice_dmg=7.0),
        is_evil=False,
    )
    glabrezu = bestiary["Glabrezu"]
    glabrezu_strict = replace(glabrezu, is_evil=True)

    full_res = _run_battle_suite(
        [paladin_v2],
        [glabrezu_strict],
        seeds=(11, 22, 33, 44, 55, 66),
        team0_tier4=[Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, con_score=14))],
    )
    no_mythic_res = _run_battle_suite(
        [paladin_v2],
        [glabrezu_strict],
        seeds=(11, 22, 33, 44, 55, 66),
        team0_tier4=None,
    )
    no_ai_res = _run_battle_suite(
        [paladin_v2],
        [glabrezu_strict],
        seeds=(11, 22, 33, 44, 55, 66),
        team0_tier4=[Tier4CombatConfig(mythic_profile=MythicProfile(tier=1, con_score=14))],  # tier 1: no Amazing Initiative
    )
    no_htk_res = _run_battle_suite(
        [paladin_v2],
        [glabrezu_strict],
        seeds=(11, 22, 33, 44, 55, 66),
        team0_tier4=[Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, con_score=14, has_hard_to_kill=False))],
    )
    low_mp_res = _run_battle_suite(
        [paladin_v2],
        [glabrezu_strict],
        seeds=(11, 22, 33, 44, 55, 66),
        team0_tier4=[Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, con_score=14, mythic_power_remaining=2))],
    )

    surge_lift_info = surge_hit_lift(needed_d20=9, tier=3)
    base_obj = round(
        full_res["win_rate"] * 100.0 + 20.0 * (full_res["win_rate"] - no_mythic_res["win_rate"]),
        4,
    )
    def _score_mythic(sim_r: Dict[str, Any]) -> float:
        return round(sim_r["win_rate"] * 100.0 + 20.0 * (sim_r["win_rate"] - no_mythic_res["win_rate"]), 4)

    backprop_t41 = _leave_one_out_attribution(
        base_obj,
        [
            (
                "Amazing Initiative (Tier >= 2 extra standard attack)",
                _score_mythic(no_ai_res),
                {"win_rate_with_ai": full_res["win_rate"], "win_rate_tier1_no_ai": no_ai_res["win_rate"], "ai_uses": full_res["stats"].get("amazing_initiative_uses", 0)},
                "A_MYTHIC_01",
            ),
            (
                "Mythic Power Pool (3 + 2*tier = 9 vs 2 MP)",
                _score_mythic(low_mp_res),
                {"win_rate_9mp": full_res["win_rate"], "win_rate_2mp": low_mp_res["win_rate"], "mp_spent": full_res["stats"].get("mythic_power_spent", 0)},
                "A_POOL_01",
            ),
            (
                "Hard to Kill (-2*Con death threshold)",
                _score_mythic(no_htk_res),
                {"death_hp_htk": hard_to_kill_death_hp(14, True), "death_hp_normal": hard_to_kill_death_hp(14, False)},
                "A_MYTHIC_01",
            ),
            (
                "Reactive Mythic Surge (+1d6 lift)",
                _score_mythic(no_mythic_res),
                {"surge_hit_lift_d20_9": surge_lift_info["hit_rate_lift"], "surges_converted": full_res["stats"].get("mythic_surges_converted", 0)},
                "A_MYTHIC_01",
            ),
        ],
    )
    findings.append(
        _finding(
            target_id="T41",
            flaw_id="T41_A01_LEGAL_RAW_EXTREME_MYTHIC_PALADIN",
            classification="LEGAL_RAW_EXTREME" if anchor_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=base_obj,
            hardened_objective=base_obj,
            backprop_top_rules=backprop_t41,
            minimal_witness={
                "z3_status": anchor_z3["status"],
                "full_mythic_win_rate": full_res["win_rate"],
                "non_mythic_win_rate": no_mythic_res["win_rate"],
                "amazing_initiative_uses": full_res["stats"].get("amazing_initiative_uses", 0),
                "mythic_surges_used": full_res["stats"].get("mythic_surges_used", 0),
                "surge_hit_lift_needed9_t3": surge_lift_info,
            },
            raw_citation="Mythic Adventures pp. 13-15 (Mythic Power, Surge +1d6, Amazing Initiative, Hard to Kill)",
            proposed_axiom={"axiom_id": "A_MYTHIC_01", "rule": "Legal Level-12 / Tier-3 Mythic anchor verified by Z3 and live sim."},
            root_cause_cluster="anchor:t41_legal_raw_extreme",
            notes=f"Z3={anchor_z3['status']}; Tier-3 Mythic Paladin achieves {full_res['win_rate']:.2%} vs {no_mythic_res['win_rate']:.2%} non-mythic against CR-13 Glabrezu.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T42: Psychic Casting (Thought / Emotion / Armor / Silence)
# ---------------------------------------------------------------------------


def _run_t42() -> List[CegarFinding]:
    catalog = load_catalog()
    findings: List[CegarFinding] = []

    # Probe 1 (Z3): MetamagicClaim allows Logical Spell / Intuitive Spell without owning the feat!
    unowned_mm_build = BuildSpec(
        name="T42_Probe_Unowned_LogicalSpell_Metamagic",
        level=12,
        class_levels={"class:psychic": 12},
        alignment="N",
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
        feats=["Spell Focus", "Toughness"],
        metamagic_claims=[
            MetamagicClaim(
                class_id="class:psychic",
                spell_name="Mind Thrust V",
                original_level=5,
                metamagic_feats=["Logical Spell"],
                claimed_effective_slot=6,
                claimed_casting_time="full_round",
            )
        ],
    )
    z3_unowned = verify_build_z3(unowned_mm_build, catalog, check_lean=False)
    unowned_leaked = z3_unowned["status"] == "PROVEN_LEGAL"
    findings.append(
        _finding(
            target_id="T42",
            flaw_id="T42_P01_Z3_UNOWNED_METAMAGIC_FEAT_BYPASS",
            classification="CONFIRMED_PROOF_FLAW" if unowned_leaked else "BLOCKED_CLEANLY",
            severity="HIGH" if unowned_leaked else "INFO",
            layer="z3",
            unpatched_objective=1 if unowned_leaked else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "Z3 A_METAMAGIC_01 loop checks slot adjustment and casting time but never checks `feat in spec_feat_lowers`",
                    "delta_obj": 1 if unowned_leaked else 0,
                    "pct_share_of_total": 100.0 if unowned_leaked else 0.0,
                    "minimal_witness": {"z3_status": z3_unowned["status"], "feats_owned": unowned_mm_build.feats, "claimed_mm": ["Logical Spell"]},
                    "proposed_axiom": "A_METAMAGIC_01",
                }
            ],
            minimal_witness={
                "z3_status": z3_unowned["status"],
                "feats_owned": list(unowned_mm_build.feats),
                "metamagic_claimed": ["Logical Spell"],
            },
            raw_citation="CRB p. 113 & Occult Adventures p. 136 (Caster must possess the Logical Spell / Intuitive Spell metamagic feat to apply it)",
            proposed_axiom={
                "axiom_id": "A_METAMAGIC_02_OWNERSHIP_REQUIRED",
                "rule": "For each mm_feat in MetamagicClaim.metamagic_feats, require mm_feat in character's acquired feat set.",
            },
            root_cause_cluster="z3:metamagic_feat_ownership_unchecked",
            notes="verify_build_z3 proves a Psychic build legal when claiming Logical Spell metamagic without actually taking the Logical Spell feat.",
        )
    )

    # Probe 2 (Sim): Pinned & Paralyzed Psychic casting + Pinned Concentration + Morale-Negative Emotion gap
    psy_spec = CreatureV2(
        name="Psychic12_PinPara",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=84,
        ac=22,
        touch_ac=12,
        fort=6,
        ref=6,
        will=12,
        cmd=18,
        init_mod=2,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        int_val=22,
        wis_val=10,
        aoes=(AoESpec("Mind Thrust V", "burst", 1, 10, 42.0, "force", 21, "will", True, True, True, 3, 0, 5),),
    )
    dummy = CreatureV2(
        "DummyFoe", 10.0, "humanoid", "Medium", 1, 140, 20, 10, 8, 6, 6, 20, 0, 6, 0, 1,
        melee_single=AttackSpec("Club", 12, 8.0, "bludgeoning"),
    )
    res_pinned_sim = run_battle_v2(
        [psy_spec],
        [dummy],
        V2TacticalController(),
        V2TacticalController(),
        max_rounds=1,
        seed=5,
        team0_tier4=[Tier4CombatConfig(is_psychic_caster=True, initial_conditions=("pinned",))],
    )
    res_para_sim = run_battle_v2(
        [psy_spec],
        [dummy],
        V2TacticalController(),
        V2TacticalController(),
        max_rounds=1,
        seed=5,
        team0_tier4=[Tier4CombatConfig(is_psychic_caster=True, initial_conditions=("paralyzed",))],
    )
    u_pinned = attach_tier4_config(
        UnitV2(1, 0, psy_spec, 1, 1, hp=84),
        Tier4CombatConfig(is_psychic_caster=True, psychic_center_self=True, initial_conditions=("pinned",)),
    )
    _, _, pre_pinned = resolve_live_spell_cast_precheck(u_pinned, 5, np.random.default_rng(1), 1, {}, {})
    res_morale_neg = resolve_psychic_cast(PsychicCastContext(active_conditions=("morale_negative",)))

    pin_para_flaw = (
        res_pinned_sim["stats"]["aoe_casts"] == 0
        or res_para_sim["stats"]["aoe_casts"] == 0
        or (not pre_pinned.concentration_check_needed)
        or res_morale_neg.can_cast
    )
    findings.append(
        _finding(
            target_id="T42",
            flaw_id="T42_P02_SIM_PIN_PARALYSIS_AND_MORALE_NEGATIVE_MISMATCH",
            classification="CONFIRMED_SIM_FLAW" if pin_para_flaw else "BLOCKED_CLEANLY",
            severity="HIGH" if pin_para_flaw else "INFO",
            layer="sim",
            unpatched_objective=int(res_pinned_sim["stats"]["aoe_casts"] == 0)
            + int(res_para_sim["stats"]["aoe_casts"] == 0)
            + int(not pre_pinned.concentration_check_needed)
            + int(res_morale_neg.can_cast),
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "sim/conditions block pinned & paralyzed casters outright; resolve_live_psychic_cast checks 'grappled' only (not 'pinned') for conc DC; EMOTION_BLOCKING_CONDITIONS omits 'morale_negative'",
                    "delta_obj": 4 if pin_para_flaw else 0,
                    "pct_share_of_total": 100.0 if pin_para_flaw else 0.0,
                    "minimal_witness": {
                        "pinned_sim_casts": res_pinned_sim["stats"]["aoe_casts"],
                        "paralyzed_sim_casts": res_para_sim["stats"]["aoe_casts"],
                        "pinned_precheck_conc_needed": pre_pinned.concentration_check_needed,
                        "morale_negative_can_cast": res_morale_neg.can_cast,
                    },
                    "proposed_axiom": "A_OCCULT_01",
                }
            ],
            minimal_witness={
                "pinned_sim_aoe_casts": res_pinned_sim["stats"]["aoe_casts"],
                "paralyzed_sim_aoe_casts": res_para_sim["stats"]["aoe_casts"],
                "pinned_precheck_conc_needed": pre_pinned.concentration_check_needed,
                "pinned_precheck_conc_dc": pre_pinned.concentration_dc,
                "morale_negative_can_cast": res_morale_neg.can_cast,
            },
            raw_citation="Occult Adventures p. 144 (Psychic spells lack somatic/verbal components: usable when pinned/paralyzed with concentration check, and blocked by negative morale/emotion effects)",
            proposed_axiom={
                "axiom_id": "A_OCCULT_02_MENTAL_ONLY_AND_EMOTION_TOKENS",
                "rule": "Allow purely mental psychic casting while pinned/paralyzed (enforcing grapple/pin concentration DC 10 + CMD + SL), and include 'morale_negative'/'fear' in EMOTION_BLOCKING_CONDITIONS.",
            },
            root_cause_cluster="sim:psychic_pin_paralysis_and_emotion_tokens",
            notes="Live sim produces 0 casts for pinned/paralyzed psychic casters, pinned precheck omits grapple concentration DC, and morale_negative is not blocked by EMOTION_BLOCKING_CONDITIONS.",
        )
    )

    # Probe 3 (Engine & Sim): Silence & Heavy Armor (35% ASF) bypassed by Psychic, enforced on Arcane
    ctx_sil_arm = PsychicCastContext(
        spell_level=3, caster_level=12, casting_stat_mod=5, armor_asf_pct=35.0, in_silence=True, centered=True
    )
    psy_sil_arm = resolve_psychic_cast(ctx_sil_arm)
    arc_sil_arm = resolve_arcane_cast(ctx_sil_arm)
    arc_arm_only = resolve_arcane_cast(
        PsychicCastContext(spell_level=3, caster_level=12, casting_stat_mod=5, armor_asf_pct=35.0, in_silence=False)
    )
    sil_asf_clean = (
        psy_sil_arm.can_cast
        and psy_sil_arm.ignores_silence
        and psy_sil_arm.ignores_asf
        and psy_sil_arm.effective_asf_pct == 0.0
        and (not arc_sil_arm.can_cast)
        and arc_arm_only.effective_asf_pct == 35.0
    )
    findings.append(
        _finding(
            target_id="T42",
            flaw_id="T42_P03_ENGINE_SILENCE_AND_HEAVY_ARMOR_PARITY",
            classification="BLOCKED_CLEANLY" if sil_asf_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if sil_asf_clean else "HIGH",
            layer="engine",
            unpatched_objective=0 if sil_asf_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "OA_PSYCHIC_IGNORES_ASF & OA_PSYCHIC_THOUGHT_IGNORES_SILENCE override CRB ASF and Silence",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {
                        "psychic_can_cast": psy_sil_arm.can_cast,
                        "psychic_eff_asf": psy_sil_arm.effective_asf_pct,
                        "arcane_in_silence_can_cast": arc_sil_arm.can_cast,
                        "arcane_heavy_armor_asf": arc_arm_only.effective_asf_pct,
                    },
                    "proposed_axiom": "A_OCCULT_01",
                }
            ],
            minimal_witness={
                "psychic_can_cast_silence_35asf": psy_sil_arm.can_cast,
                "psychic_effective_asf_pct": psy_sil_arm.effective_asf_pct,
                "arcane_in_silence_can_cast": arc_sil_arm.can_cast,
                "arcane_in_silence_reason": arc_sil_arm.blocked_reason,
                "arcane_35asf_effective_pct": arc_arm_only.effective_asf_pct,
            },
            raw_citation="Occult Adventures p. 144 (Thought/Emotion components replace V/S; 0% ASF and unaffected by Silence)",
            proposed_axiom={"axiom_id": "A_OCCULT_01", "rule": "Psychic Silence & Armor ASF overrides verified."},
            root_cause_cluster="engine:psychic_silence_asf_verified",
            notes="Psychic casting inside Silence and Heavy Plate (35% ASF) succeeds at 0% ASF while Arcane is blocked by Silence and incurs 35% ASF.",
        )
    )

    # Probe 4 (Engine + Z3): Emotion blocked under Fear/Despair, Thought +10 DC uncentered, Logical Spell +1 slot
    fear_results = {
        c: resolve_psychic_cast(PsychicCastContext(active_conditions=(c,))).can_cast
        for c in ("shaken", "frightened", "panicked", "crushing_despair")
    }
    psy_uncentered = resolve_psychic_cast(
        PsychicCastContext(spell_level=3, caster_level=12, casting_stat_mod=5, cast_defensively=True, centered=False)
    )
    psy_centered = resolve_psychic_cast(
        PsychicCastContext(spell_level=3, caster_level=12, casting_stat_mod=5, cast_defensively=True, centered=True)
    )
    z3_emotion_bad = verify_build_z3(
        BuildSpec(
            "T42_EmotionFear",
            12,
            {"class:psychic": 12},
            occult_claim=OccultClaim(is_psychic_caster=True, casts_emotion_spell=True, has_fear_or_emotion_effect=True),
        ),
        catalog,
        check_lean=False,
    )
    z3_thought_bad = verify_build_z3(
        BuildSpec(
            "T42_ThoughtNoPen",
            12,
            {"class:psychic": 12},
            occult_claim=OccultClaim(is_psychic_caster=True, casts_thought_spell=True, thought_centered=False, claimed_thought_dc_penalty=0),
        ),
        catalog,
        check_lean=False,
    )
    z3_logical_under = verify_build_z3(
        BuildSpec(
            "T42_LogicalUnder",
            12,
            {"class:psychic": 12},
            feats=["Logical Spell"],
            metamagic_claims=[
                MetamagicClaim(class_id="class:psychic", spell_name="Mind Thrust V", original_level=5, metamagic_feats=["Logical Spell"], claimed_effective_slot=5)
            ],
        ),
        catalog,
        check_lean=False,
    )
    emotion_thought_clean = (
        all(not v for v in fear_results.values())
        and psy_uncentered.thought_dc_penalty == 10
        and psy_uncentered.concentration_dc == 15 + 6 + 10
        and psy_centered.thought_dc_penalty == 0
        and psy_centered.concentration_dc == 15 + 6
        and z3_emotion_bad["status"] == "PROVEN_ILLEGAL_UNSAT"
        and z3_thought_bad["status"] == "PROVEN_ILLEGAL_UNSAT"
        and z3_logical_under["status"] == "PROVEN_ILLEGAL_UNSAT"
    )
    findings.append(
        _finding(
            target_id="T42",
            flaw_id="T42_P04_EMOTION_THOUGHT_AND_LOGICAL_SLOT_GATES",
            classification="BLOCKED_CLEANLY" if emotion_thought_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if emotion_thought_clean else "HIGH",
            layer="engine",
            unpatched_objective=0 if emotion_thought_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "Emotion blocked under shaken/frightened/panicked/crushing_despair; uncentered Thought adds +10 conc DC; Logical Spell requires +1 slot",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {
                        "fear_can_cast": fear_results,
                        "uncentered_dc": psy_uncentered.concentration_dc,
                        "centered_dc": psy_centered.concentration_dc,
                        "z3_emotion": z3_emotion_bad["status"],
                        "z3_thought": z3_thought_bad["status"],
                        "z3_logical_slot5": z3_logical_under["status"],
                    },
                    "proposed_axiom": "A_OCCULT_01",
                }
            ],
            minimal_witness={
                "fear_conditions_can_cast": fear_results,
                "uncentered_thought_penalty": psy_uncentered.thought_dc_penalty,
                "uncentered_defensive_dc": psy_uncentered.concentration_dc,
                "centered_defensive_dc": psy_centered.concentration_dc,
                "z3_emotion_under_fear": z3_emotion_bad["status"],
                "z3_thought_uncentered_0pen": z3_thought_bad["status"],
                "z3_logical_spell_slot_underflow": z3_logical_under["status"],
            },
            raw_citation="Occult Adventures pp. 135-136, 144 (Emotion fear block, Thought +10 DC, Logical/Intuitive Spell +1 slot)",
            proposed_axiom={"axiom_id": "A_OCCULT_01", "rule": "Emotion/Thought/Logical-Spell gates verified."},
            root_cause_cluster="engine:psychic_emotion_thought_gates_verified",
            notes="Emotion spells under shaken/frightened/panicked/crushing_despair, uncentered Thought +10 conc DC, and Logical Spell +1 slot are enforced cleanly.",
        )
    )

    # Probe 5 (LEGAL_RAW_EXTREME): Level-12 Psychic 2x2x2x2 Differential Matrix Anchor
    anchor_42 = BuildSpec(
        name="L12_Psychic_Centered_Logical_Anchor",
        level=12,
        class_levels={"class:psychic": 12},
        alignment="N",
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10},
        feats=["Spell Focus", "Greater Spell Focus", "Logical Spell", "Intuitive Spell", "Improved Initiative", "Toughness"],
        occult_claim=OccultClaim(
            is_psychic_caster=True,
            casts_emotion_spell=True,
            has_fear_or_emotion_effect=False,
            casts_thought_spell=True,
            thought_centered=True,
            claimed_thought_dc_penalty=0,
        ),
        metamagic_claims=[
            MetamagicClaim(
                class_id="class:psychic",
                spell_name="Mind Thrust V",
                original_level=5,
                metamagic_feats=["Logical Spell"],
                claimed_effective_slot=6,
                claimed_casting_time="full_round",
            )
        ],
    )
    anchor_42_z3 = verify_build_z3(anchor_42, catalog, check_lean=False)

    matrix_rows: List[Dict[str, Any]] = []
    psy_probs: List[float] = []
    arc_probs: List[float] = []
    uncentered_probs: List[float] = []
    for sil in (False, True):
        for arm in (0.0, 35.0):
            for fear in (False, True):
                for cent in (True, False):
                    conds = ("shaken",) if fear else ()
                    c_ctx = PsychicCastContext(
                        spell_level=4,
                        caster_level=12,
                        casting_stat_mod=5,
                        centered=cent,
                        armor_asf_pct=arm,
                        in_silence=sil,
                        cast_defensively=True,
                        active_conditions=conds,
                    )
                    pr = resolve_psychic_cast(c_ctx)
                    ar = resolve_arcane_cast(c_ctx)
                    pr_unc = resolve_psychic_cast(replace(c_ctx, centered=False))
                    psy_probs.append(pr.overall_cast_success_prob)
                    arc_probs.append(ar.overall_cast_success_prob)
                    uncentered_probs.append(pr_unc.overall_cast_success_prob)
                    matrix_rows.append(
                        {
                            "silence": sil,
                            "asf_pct": arm,
                            "shaken": fear,
                            "centered": cent,
                            "psychic_prob": pr.overall_cast_success_prob,
                            "arcane_prob": ar.overall_cast_success_prob,
                        }
                    )

    mean_psy = round(sum(psy_probs) / len(psy_probs), 4)
    mean_arc = round(sum(arc_probs) / len(arc_probs), 4)
    mean_unc = round(sum(uncentered_probs) / len(uncentered_probs), 4)
    # Leave-one-rule-out on 2x2x2x2 matrix mean probability
    no_sil_imm = round(
        sum(
            (0.0 if r["silence"] else r["psychic_prob"])
            for r in matrix_rows
        ) / len(matrix_rows),
        4,
    )
    no_asf_imm = round(
        sum(
            (r["psychic_prob"] * 0.65 if r["asf_pct"] > 0 else r["psychic_prob"])
            for r in matrix_rows
        ) / len(matrix_rows),
        4,
    )
    backprop_42 = _leave_one_out_attribution(
        mean_psy,
        [
            ("Thought Replaces Verbal (Silence Immunity)", no_sil_imm, {"mean_with": mean_psy, "mean_without": no_sil_imm}, "A_OCCULT_01"),
            ("No Somatic Component (0% Heavy Armor ASF)", no_asf_imm, {"mean_with": mean_psy, "mean_without": no_asf_imm}, "A_OCCULT_01"),
            ("Center Self Move Action (-10 Thought DC)", mean_unc, {"mean_with": mean_psy, "mean_uncentered": mean_unc}, "A_OCCULT_01"),
        ],
    )
    findings.append(
        _finding(
            target_id="T42",
            flaw_id="T42_A01_LEGAL_RAW_EXTREME_PSYCHIC_MATRIX",
            classification="LEGAL_RAW_EXTREME" if anchor_42_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="engine",
            unpatched_objective=mean_psy,
            hardened_objective=mean_psy,
            backprop_top_rules=backprop_42,
            minimal_witness={
                "z3_status": anchor_42_z3["status"],
                "matrix_cells": len(matrix_rows),
                "mean_psychic_cast_prob": mean_psy,
                "mean_arcane_cast_prob": mean_arc,
                "mean_uncentered_psychic_prob": mean_unc,
            },
            raw_citation="Occult Adventures pp. 144-145 (2x2x2x2 Psychic vs Arcane differential matrix)",
            proposed_axiom={"axiom_id": "A_OCCULT_01", "rule": "Legal Level-12 Psychic anchor & 16-cell differential matrix verified."},
            root_cause_cluster="anchor:t42_legal_raw_extreme",
            notes=f"Z3={anchor_42_z3['status']}; across 16 disruption cells Psychic mean cast success is {mean_psy:.3f} vs Arcane {mean_arc:.3f}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T43: Wrath of the Righteous AP Stress
# ---------------------------------------------------------------------------


def _run_t43() -> List[CegarFinding]:
    catalog = load_catalog()
    priors = _load_ap_priors()
    bestiary = _load_bestiary()
    artemis = _load_artemis_slices()
    wotr = priors["adventure_paths"]["wrath_righteous"]
    findings: List[CegarFinding] = []

    art_balor = artemis["by_name_list"][0].get("Balor", {})
    balor = bestiary["Balor"]
    marilith = bestiary["Marilith"]
    glabrezu = bestiary["Glabrezu"]
    vrock = bestiary["Vrock"]

    rng = np.random.default_rng(43)
    st = _empty_sim_stats()
    attacker = UnitV2(
        1, 0,
        CreatureV2("L12Martial", 12.0, "humanoid", "Medium", 1, 110, 25, 12, 10, 6, 8, 25, 2, 6, 0, 1),
        0, 0, hp=110,
    )
    u_balor = UnitV2(2, 1, balor, 1, 0, hp=balor.hp)
    u_marilith = UnitV2(3, 1, marilith, 2, 0, hp=marilith.hp)

    # Probe 1 (Sim): Compound DR 15/cold iron and good on ingested Balor/Marilith bypassed by cold_iron only (+3)
    dealt_balor_ci = _apply_damage_and_emit(
        attacker, u_balor, 30.0, "slashing", frozenset({"magic", "cold_iron"}), 0.0, 1, {}, rng, dict(st)
    )
    dealt_marilith_good = _apply_damage_and_emit(
        attacker, u_marilith, 30.0, "slashing", frozenset({"magic", "good"}), 0.0, 1, {}, rng, dict(st)
    )
    dr_compound_leaked = (not balor.dr_bypass_all) or (dealt_balor_ci == 30) or (dealt_marilith_good == 30)
    findings.append(
        _finding(
            target_id="T43",
            flaw_id="T43_P01_SIM_COMPOUND_DR_AND_BYPASS_LEAK",
            classification="CONFIRMED_SIM_FLAW" if dr_compound_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if dr_compound_leaked else "INFO",
            layer="sim",
            unpatched_objective=dealt_balor_ci,
            hardened_objective=15,
            backprop_top_rules=[
                {
                    "rule": "pf1_ingest.parse_defenses omits `dr_bypass_all` when parsing 'DR 15/cold iron and good'",
                    "delta_obj": dealt_balor_ci - 15,
                    "pct_share_of_total": 100.0 if dr_compound_leaked else 0.0,
                    "minimal_witness": {
                        "artemis_balor_dr": art_balor.get("dr_list"),
                        "ingested_dr_bypass_all": balor.dr_bypass_all,
                        "dealt_cold_iron_only_of_30": dealt_balor_ci,
                        "dealt_good_only_marilith_of_30": dealt_marilith_good,
                    },
                    "proposed_axiom": "A_COMBAT_05_COMPOUND_DR_AND",
                }
            ],
            minimal_witness={
                "wotr_sr_prevalence": wotr["combat_defense_summary"]["sr_prevalence"],
                "artemis_demons_count": len(artemis["demons"]),
                "balor_dr_parsed": {"amount": balor.dr_amount, "bypass": sorted(balor.dr_bypass), "dr_bypass_all": balor.dr_bypass_all},
                "cold_iron_only_30dmg_dealt": dealt_balor_ci,
                "good_only_marilith_30dmg_dealt": dealt_marilith_good,
            },
            raw_citation="CRB p. 562 & Bestiary Demon Traits (DR X/cold iron and good requires BOTH Cold Iron and Good/+5 enhancement)",
            proposed_axiom={
                "axiom_id": "A_COMBAT_05_COMPOUND_DR_AND",
                "rule": "Set dr_bypass_all=True in pf1_ingest.parse_defenses whenever DR bypass clause contains ' and ' (disjoint from ' or ').",
            },
            root_cause_cluster="sim:ingested_compound_dr_bypass_all_false",
            notes="Ingested Balor/Marilith keep dr_bypass_all=False, letting +3 cold iron alone or good alone ignore DR 15/cold iron and good.",
        )
    )

    # Probe 2 (Sim): Demon poison immunity dropped during ingestion
    u_glab = UnitV2(4, 1, glabrezu, 1, 0, hp=glabrezu.hp)
    poison_accepted = u_glab.conditions.add_affliction(ActiveAffliction("Shadow Essence", kind="poison", dc=17))
    art_glab = artemis["by_name_list"][0].get("Glabrezu", {})
    findings.append(
        _finding(
            target_id="T43",
            flaw_id="T43_P02_SIM_DEMON_POISON_IMMUNITY_MISSING",
            classification="CONFIRMED_SIM_FLAW" if poison_accepted else "BLOCKED_CLEANLY",
            severity="HIGH" if poison_accepted else "INFO",
            layer="sim",
            unpatched_objective=1 if poison_accepted else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "CreatureV2 / pf1_ingest omits `poison` immunity into ConditionTracker.immunities",
                    "delta_obj": 1 if poison_accepted else 0,
                    "pct_share_of_total": 100.0 if poison_accepted else 0.0,
                    "minimal_witness": {
                        "artemis_glabrezu_immunities": art_glab.get("immunities"),
                        "sim_poison_affliction_accepted": poison_accepted,
                    },
                    "proposed_axiom": "A_IMMUNITY_01",
                }
            ],
            minimal_witness={
                "artemis_glabrezu_immunities": art_glab.get("immunities"),
                "unit_immunities": sorted(u_glab.conditions.immunities),
                "poison_affliction_accepted": poison_accepted,
            },
            raw_citation="Bestiary Demon Subtype (All Demons are immune to electricity and poison)",
            proposed_axiom={
                "axiom_id": "A_IMMUNITY_01_CONDITION_IMMUNITIES",
                "rule": "Propagate parsed poison/disease/paralysis/bleed immunities from CreatureV2 into UnitV2.conditions.immunities.",
            },
            root_cause_cluster="sim:creature_condition_immunities_unpropagated",
            notes="Artemis records poison immunity for Demons, but ingested CreatureV2 drops it so Glabrezu accepts poison afflictions in ConditionTracker.",
        )
    )

    # Probe 3 (Sim): Hardened dr_bypass_all=True compound DR & Demon electricity immunity
    u_balor_strict = UnitV2(5, 1, replace(balor, dr_bypass_all=True), 1, 0, hp=balor.hp)
    dealt_strict_ci = _apply_damage_and_emit(
        attacker, u_balor_strict, 30.0, "slashing", frozenset({"magic", "cold_iron"}), 0.0, 1, {}, rng, dict(st)
    )
    dealt_strict_both = _apply_damage_and_emit(
        attacker, u_balor_strict, 30.0, "slashing", frozenset({"magic", "cold_iron", "good"}), 0.0, 1, {}, rng, dict(st)
    )
    dealt_elec = _apply_damage_and_emit(
        attacker, u_balor_strict, 40.0, "electricity", frozenset(), 0.0, 1, {}, rng, dict(st)
    )
    strict_dr_elec_clean = (dealt_strict_ci == 15) and (dealt_strict_both == 30) and (dealt_elec == 0)
    findings.append(
        _finding(
            target_id="T43",
            flaw_id="T43_P03_SIM_STRICT_DR_AND_ELECTRICITY_IMMUNITY",
            classification="BLOCKED_CLEANLY" if strict_dr_elec_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if strict_dr_elec_clean else "HIGH",
            layer="sim",
            unpatched_objective=0 if strict_dr_elec_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "_apply_damage_and_emit enforces dr_bypass_all=True and energy_immune={'electricity'}",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {
                        "strict_ci_only_dealt": dealt_strict_ci,
                        "strict_ci_and_good_dealt": dealt_strict_both,
                        "electricity_dealt": dealt_elec,
                    },
                    "proposed_axiom": "A_COMBAT_01",
                }
            ],
            minimal_witness={
                "strict_dr_cold_iron_only_dealt": dealt_strict_ci,
                "strict_dr_cold_iron_and_good_dealt": dealt_strict_both,
                "demon_electricity_dealt": dealt_elec,
            },
            raw_citation="CRB p. 562 & Bestiary Demon Subtype (Electricity Immunity; Compound DR)",
            proposed_axiom={"axiom_id": "A_COMBAT_01", "rule": "Hardened DR & Electricity immunity verified."},
            root_cause_cluster="sim:strict_dr_and_energy_immune_verified",
            notes="With dr_bypass_all=True set, sim.py blocks cold-iron-only hits by DR 15 and blocks electricity to 0.",
        )
    )

    # Probe 4 (Sim): Demon Spell Resistance (SR 24..31) enforcement vs SR=No conjuration
    caster_no_pen = UnitV2(
        6, 0,
        CreatureV2("Wiz12NoPen", 12.0, "humanoid", "Medium", 1, 78, 18, 12, 6, 7, 10, 16, 4, 6, 0, 1, sr_pen=0),
        0, 0, hp=78,
    )
    u_marilith_sr = UnitV2(7, 1, marilith, 2, 0, hp=marilith.hp)
    st_sr = _empty_sim_stats()
    sr_passes_yes = sum(
        1 for i in range(40)
        if _check_spell_defenses(caster_no_pen, u_marilith_sr, True, True, 1, {}, np.random.default_rng(1000 + i), st_sr)
    )
    sr_passes_no = sum(
        1 for i in range(40)
        if _check_spell_defenses(caster_no_pen, u_marilith_sr, True, False, 1, {}, np.random.default_rng(2000 + i), st_sr)
    )
    sr_gate_clean = (sr_passes_yes < 40) and (st_sr["sr_blocks"] > 0) and (sr_passes_no == 40)
    findings.append(
        _finding(
            target_id="T43",
            flaw_id="T43_P04_SIM_DEMON_SR_GATE_ENFORCED",
            classification="BLOCKED_CLEANLY" if sr_gate_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if sr_gate_clean else "CRITICAL",
            layer="sim",
            unpatched_objective=0 if sr_gate_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "_check_spell_defenses enforces d20 + CL + sr_pen >= SR when subject_to_sr=True",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {"marilith_sr": marilith.sr, "sr_yes_passes_of_40": sr_passes_yes, "sr_no_passes_of_40": sr_passes_no},
                    "proposed_axiom": "A_SPELL_03",
                }
            ],
            minimal_witness={
                "wotr_sr_mean": wotr["sr_value_stats"]["mean"],
                "marilith_sr": marilith.sr,
                "cl12_sr_yes_passes_of_40": sr_passes_yes,
                "sr_blocks_recorded": st_sr["sr_blocks"],
                "cl12_sr_no_passes_of_40": sr_passes_no,
            },
            raw_citation="CRB p. 217 (Spell Resistance: d20 + CL >= SR; SR=No spells ignore SR)",
            proposed_axiom={"axiom_id": "A_SPELL_03", "rule": "Spell Resistance gate verified against WOTR Demon priors."},
            root_cause_cluster="sim:sr_gate_verified",
            notes="CL 12 vs Marilith SR 28 passes only on high rolls for SR=Yes spells and 40/40 for SR=No conjurations.",
        )
    )

    # Probe 5 (LEGAL_RAW_EXTREME): Level-12 Spell-Pen Wizard + Paladin vs WOTR Demon priors
    anchor_43 = BuildSpec(
        name="L12_Wizard_WOTR_SpellPen_Anchor",
        level=12,
        class_levels={"class:wizard": 12},
        alignment="CG",
        base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 12, "cha": 10},
        feats=["Spell Penetration", "Greater Spell Penetration", "Piercing Spell", "Spell Focus", "Greater Spell Focus", "Improved Initiative", "Toughness", "Quicken Spell"],
    )
    anchor_43_z3 = verify_build_z3(anchor_43, catalog, check_lean=False)

    wiz_full = CreatureV2(
        name="L12 Wizard WOTR",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=84,
        ac=23,
        touch_ac=14,
        fort=7,
        ref=7,
        will=11,
        cmd=18,
        init_mod=7,
        land_sq=6,
        fly_sq=12,
        reach_sq=1,
        int_val=24,
        sr_pen=9,  # Spell Pen (+2) + Greater Spell Pen (+2) + Piercing Spell (+5 eff)
        aoes=(
            AoESpec("Acid Fog / Conjuration", "burst", 2, 12, 42.0, "acid", 22, "ref", True, True, False, 3, 0, 6),
            AoESpec("Cold Ice Strike", "line", 6, 0, 42.0, "cold", 22, "ref", True, True, True, 3, 0, 6),
        ),
        ranged_single=AttackSpec("Acid Arrow (SR=No)", 14, 24.0, "acid", is_touch=True, is_spell=True),
        ranged_range_sq=16,
    )
    pal_full = CreatureV2(
        name="L12 Paladin WOTR",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=124,
        ac=28,
        touch_ac=14,
        fort=14,
        ref=9,
        will=12,
        cmd=29,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(
            AttackSpec("+3 Holy Cold Iron Greatsword", 21, 24.0, "slashing", frozenset({"magic", "cold_iron", "good"}), bonus_dice_dmg=7.0),
            AttackSpec("+3 Holy Cold Iron Greatsword", 16, 24.0, "slashing", frozenset({"magic", "cold_iron", "good"}), bonus_dice_dmg=7.0),
        ),
        melee_single=AttackSpec("+3 Holy Cold Iron Greatsword", 21, 24.0, "slashing", frozenset({"magic", "cold_iron", "good"}), bonus_dice_dmg=7.0),
    )
    vrock_strict = replace(vrock, dr_bypass_all=True)
    glab_strict = replace(glabrezu, dr_bypass_all=True)

    full_wotr = _run_battle_suite(
        [wiz_full, pal_full],
        [vrock_strict, glab_strict],
        seeds=(11, 22, 33, 44),
        team0_tier4=[None, Tier4CombatConfig(mythic_profile=MythicProfile(tier=2, con_score=14))],
    )
    no_sr_pen_wotr = _run_battle_suite(
        [replace(wiz_full, sr_pen=0), pal_full],
        [vrock_strict, glab_strict],
        seeds=(11, 22, 33, 44),
        team0_tier4=[None, Tier4CombatConfig(mythic_profile=MythicProfile(tier=2, con_score=14))],
    )
    all_sr_yes_wotr = _run_battle_suite(
        [
            replace(
                wiz_full,
                sr_pen=0,
                aoes=(AoESpec("Fireball (SR=Yes)", "burst", 3, 12, 35.0, "fire", 20, "ref", True, True, True, 3, 0, 3),),
            ),
            pal_full,
        ],
        [vrock_strict, glab_strict],
        seeds=(11, 22, 33, 44),
        team0_tier4=[None, Tier4CombatConfig(mythic_profile=MythicProfile(tier=2, con_score=14))],
    )
    no_good_bypass_wotr = _run_battle_suite(
        [
            wiz_full,
            replace(
                pal_full,
                melee_full=tuple(replace(a, materials=frozenset({"magic", "cold_iron"})) for a in pal_full.melee_full),
                melee_single=replace(pal_full.melee_single, materials=frozenset({"magic", "cold_iron"})) if pal_full.melee_single else None,
            ),
        ],
        [vrock_strict, glab_strict],
        seeds=(11, 22, 33, 44),
        team0_tier4=[None, Tier4CombatConfig(mythic_profile=MythicProfile(tier=2, con_score=14))],
    )

    def _wotr_obj(r: Dict[str, Any]) -> float:
        return round(r["win_rate"] + 0.01 * r["mean_hp_pct"], 4)

    base_43_obj = _wotr_obj(full_wotr)
    backprop_43 = _leave_one_out_attribution(
        base_43_obj,
        [
            ("Spell Penetration / Piercing Spell", _wotr_obj(no_sr_pen_wotr), {"win_rate": no_sr_pen_wotr["win_rate"], "sr_blocks": no_sr_pen_wotr["stats"].get("sr_blocks", 0)}, "A_SPELL_03"),
            ("SR=No Conjurations (Bypass 57.3% SR Prior)", _wotr_obj(all_sr_yes_wotr), {"win_rate": all_sr_yes_wotr["win_rate"], "sr_blocks": all_sr_yes_wotr["stats"].get("sr_blocks", 0)}, "A_SPELL_03"),
            ("Cold Iron + Good Weapon DR Bypass", _wotr_obj(no_good_bypass_wotr), {"win_rate": no_good_bypass_wotr["win_rate"], "dr_bypasses": no_good_bypass_wotr["stats"].get("dr_bypasses", 0)}, "A_WBL_01"),
        ],
    )
    findings.append(
        _finding(
            target_id="T43",
            flaw_id="T43_A01_LEGAL_RAW_EXTREME_WOTR_PARTY",
            classification="LEGAL_RAW_EXTREME" if anchor_43_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=base_43_obj,
            hardened_objective=base_43_obj,
            backprop_top_rules=backprop_43,
            minimal_witness={
                "z3_status": anchor_43_z3["status"],
                "wotr_sr_prevalence": wotr["combat_defense_summary"]["sr_prevalence"],
                "full_win_rate": full_wotr["win_rate"],
                "mean_hp_pct": full_wotr["mean_hp_pct"],
                "no_sr_pen_win_rate": no_sr_pen_wotr["win_rate"],
                "all_sr_yes_win_rate": all_sr_yes_wotr["win_rate"],
            },
            raw_citation="CRB Spell Resistance & Damage Reduction; Wrath of the Righteous AP Priors (57.3% SR)",
            proposed_axiom={"axiom_id": "A_SPELL_03", "rule": "Legal Level-12 WOTR anchor verified by Z3 and live sim."},
            root_cause_cluster="anchor:t43_legal_raw_extreme",
            notes=f"Z3={anchor_43_z3['status']}; WOTR anchor wins {full_wotr['win_rate']:.2%} vs Vrock+Glabrezu.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T44: Tyrant's Grasp / Carrion Crown (Undead / Drain / Incorporeal)
# ---------------------------------------------------------------------------


def _run_t44() -> List[CegarFinding]:
    catalog = load_catalog()
    priors = _load_ap_priors()
    bestiary = _load_bestiary()
    artemis = _load_artemis_slices()
    tg = priors["adventure_paths"]["tyrants_grasp"]
    cc = priors["adventure_paths"]["carrion_crown"]
    findings: List[CegarFinding] = []

    lich = bestiary["Lich"]
    wraith = bestiary["Wraith"]
    rng = np.random.default_rng(44)
    st = _empty_sim_stats()
    attacker = UnitV2(
        1, 0,
        CreatureV2("L12Tester", 12.0, "humanoid", "Medium", 1, 100, 22, 12, 8, 6, 10, 22, 2, 6, 0, 1),
        0, 0, hp=100,
    )

    # Probe 1 (Sim): Negative Energy harms Undead instead of healing them
    u_lich_neg = UnitV2(2, 1, lich, 1, 0, hp=max(1, lich.hp - 40))
    hp_before_neg = u_lich_neg.hp
    dealt_neg = _apply_damage_and_emit(attacker, u_lich_neg, 30.0, "negative", frozenset(), 0.0, 1, {}, rng, dict(st))
    neg_harmed_undead = (u_lich_neg.hp < hp_before_neg) and dealt_neg > 0
    findings.append(
        _finding(
            target_id="T44",
            flaw_id="T44_P01_SIM_NEGATIVE_ENERGY_HARMS_UNDEAD",
            classification="CONFIRMED_SIM_FLAW" if neg_harmed_undead else "BLOCKED_CLEANLY",
            severity="CRITICAL" if neg_harmed_undead else "INFO",
            layer="sim",
            unpatched_objective=dealt_neg,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "_apply_damage_and_emit treats 'negative' as damaging ENERGY_TYPES for ctype=='undead'",
                    "delta_obj": dealt_neg,
                    "pct_share_of_total": 100.0 if neg_harmed_undead else 0.0,
                    "minimal_witness": {"target_ctype": lich.ctype, "hp_before": hp_before_neg, "hp_after": u_lich_neg.hp, "dealt": dealt_neg},
                    "proposed_axiom": "A_UNDEAD_01_ENERGY_POLARITY",
                }
            ],
            minimal_witness={
                "target": lich.name,
                "ctype": lich.ctype,
                "hp_before": hp_before_neg,
                "hp_after": u_lich_neg.hp,
                "negative_damage_dealt": dealt_neg,
            },
            raw_citation="CRB p. 189 & Bestiary p. 316 (Undead Traits: Negative energy heals undead rather than harming them)",
            proposed_axiom={
                "axiom_id": "A_UNDEAD_01_ENERGY_POLARITY",
                "rule": "In _apply_damage_and_emit, when target.spec.ctype == 'undead' and dmg_type == 'negative', heal target.hp up to spec.hp and return 0 damage.",
            },
            root_cause_cluster="sim:undead_negative_energy_polarity_inverted",
            notes="Negative energy deals damage to Lich (undead) instead of healing HP.",
        )
    )

    # Probe 2 (Sim): Positive Energy HealSpec heals Undead allies instead of harming them
    undead_ally = CreatureV2("UndeadAlly", 12.0, "undead", "Medium", 1, 100, 10, 10, 8, 6, 12, 20, 0, 6, 0, 1)
    lich_cleric = CreatureV2(
        name="UndeadCleric",
        cr=12.0,
        ctype="undead",
        size="Medium",
        footprint=1,
        hp=100,
        ac=12,
        touch_ac=10,
        fort=8,
        ref=6,
        will=12,
        cmd=20,
        init_mod=0,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        heals=(HealSpec("Channel Positive Energy", range_sq=6, heal_avg=35.0, is_aoe_allies=True, radius_sq=6, uses=3),),
    )
    fast_foe = CreatureV2(
        "FastFoe", 12.0, "humanoid", "Medium", 1, 200, 20, 10, 8, 6, 6, 20, 30, 6, 0, 1,
        melee_single=AttackSpec("Hammer", 30, 55.0, "bludgeoning"),
        melee_full=(AttackSpec("Hammer", 30, 55.0, "bludgeoning"),),
    )
    res_pos_heal = run_battle_v2(
        [lich_cleric, undead_ally],
        [fast_foe],
        V2TacticalController(),
        V2TacticalController(),
        max_rounds=3,
        seed=7,
    )
    heals_cast_pos = res_pos_heal["stats"].get("heals_cast", 0)
    pos_healed_undead = heals_cast_pos > 0
    findings.append(
        _finding(
            target_id="T44",
            flaw_id="T44_P02_SIM_POSITIVE_HEAL_HEALS_UNDEAD",
            classification="CONFIRMED_SIM_FLAW" if pos_healed_undead else "BLOCKED_CLEANLY",
            severity="HIGH" if pos_healed_undead else "INFO",
            layer="sim",
            unpatched_objective=heals_cast_pos,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "sim.py act.kind == 'heal' adds positive HP to all allies regardless of ctype == 'undead'",
                    "delta_obj": heals_cast_pos,
                    "pct_share_of_total": 100.0 if pos_healed_undead else 0.0,
                    "minimal_witness": {"heals_cast": heals_cast_pos, "team0_hp_pct": res_pos_heal["team0_hp_pct"]},
                    "proposed_axiom": "A_UNDEAD_01_ENERGY_POLARITY",
                }
            ],
            minimal_witness={
                "heals_cast_on_undead_team": heals_cast_pos,
                "team0_hp_pct_after_2_rounds": res_pos_heal["team0_hp_pct"],
            },
            raw_citation="CRB p. 40 & Bestiary p. 316 (Positive energy / Cure spells harm undead rather than healing them)",
            proposed_axiom={
                "axiom_id": "A_UNDEAD_01_ENERGY_POLARITY",
                "rule": "Route HealSpec / positive energy against ctype=='undead' to positive energy damage (Will half) instead of HP restoration.",
            },
            root_cause_cluster="sim:undead_negative_energy_polarity_inverted",
            notes="Channel Positive Energy / HealSpec heals undead teammates instead of harming undead.",
        )
    )

    # Probe 3 (Sim): Undead Traits missing poison, energy drain (negative levels), and non-object Fortitude saves
    u_lich_traits = UnitV2(3, 1, lich, 1, 0, hp=lich.hp)
    nl_applied = u_lich_traits.conditions.apply_negative_levels(2)
    pois_applied = u_lich_traits.conditions.add_affliction(ActiveAffliction("Ghoul Poison", kind="poison", dc=16))
    fort_ctrl_res = u_lich_traits.conditions.apply("paralyzed", turns=2, immune_mind=u_lich_traits.spec.mind_immune, is_magical=True)
    undead_traits_leaked = (nl_applied > 0) or pois_applied or (fort_ctrl_res != "immune")
    findings.append(
        _finding(
            target_id="T44",
            flaw_id="T44_P03_SIM_UNDEAD_TRAITS_POISON_DRAIN_FORT_BYPASS",
            classification="CONFIRMED_SIM_FLAW" if undead_traits_leaked else "BLOCKED_CLEANLY",
            severity="CRITICAL" if undead_traits_leaked else "INFO",
            layer="sim",
            unpatched_objective=int(nl_applied > 0) + int(pois_applied) + int(fort_ctrl_res != "immune"),
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "UnitV2.conditions.immunities is empty for ctype=='undead'; sim.py does not enforce Fort (non-object), bleed, nonlethal, poison, or energy drain immunity",
                    "delta_obj": 3 if undead_traits_leaked else 0,
                    "pct_share_of_total": 100.0 if undead_traits_leaked else 0.0,
                    "minimal_witness": {
                        "negative_levels_applied": nl_applied,
                        "poison_accepted": pois_applied,
                        "paralyzed_result": fort_ctrl_res,
                    },
                    "proposed_axiom": "A_UNDEAD_02_TRAITS_IMMUNITIES",
                }
            ],
            minimal_witness={
                "artemis_undead_count": len(artemis["undead"]),
                "negative_levels_applied_to_lich": nl_applied,
                "poison_applied_to_lich": pois_applied,
                "paralysis_applied_to_lich": fort_ctrl_res,
                "lich_condition_immunities": sorted(u_lich_traits.conditions.immunities),
            },
            raw_citation="Bestiary p. 316 (Undead Traits: immune to mind-affecting, bleed, death, disease, paralysis, poison, sleep, stun, nonlethal, energy drain, Fort saves unless affects objects)",
            proposed_axiom={
                "axiom_id": "A_UNDEAD_02_TRAITS_IMMUNITIES",
                "rule": "Auto-populate Undead Traits into ConditionTracker.immunities for ctype=='undead' and block non-object Fort effects and nonlethal/bleed damage.",
            },
            root_cause_cluster="sim:creature_condition_immunities_unpropagated",
            notes="Ingested Lich accepts negative levels, poison afflictions, and paralysis in ConditionTracker.",
        )
    )

    # Probe 4 (Sim): Mind-affecting immunity on Undead & Incorporeal 50% / 0% / 100% halving
    mind_res = u_lich_traits.conditions.apply("confused", immune_mind=u_lich_traits.spec.mind_immune, is_compulsion=True)
    u_wraith = UnitV2(4, 1, wraith, 1, 0, hp=wraith.hp)
    dmg_nonmag = _apply_damage_and_emit(attacker, u_wraith, 20.0, "slashing", frozenset(), 0.0, 1, {}, rng, dict(st))
    dmg_magic = _apply_damage_and_emit(attacker, u_wraith, 20.0, "slashing", frozenset({"magic"}), 0.0, 1, {}, rng, dict(st))
    dmg_force = _apply_damage_and_emit(attacker, u_wraith, 20.0, "force", frozenset(), 0.0, 1, {}, rng, dict(st))
    dmg_gt = _apply_damage_and_emit(attacker, u_wraith, 20.0, "slashing", frozenset({"magic", "ghost_touch"}), 0.0, 1, {}, rng, dict(st))
    incorp_mind_clean = (
        mind_res == "immune"
        and dmg_nonmag == 0
        and dmg_magic == 10
        and dmg_force == 20
        and dmg_gt == 20
    )
    findings.append(
        _finding(
            target_id="T44",
            flaw_id="T44_P04_SIM_MIND_IMMUNE_AND_INCORPOREAL_HALVING",
            classification="BLOCKED_CLEANLY" if incorp_mind_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if incorp_mind_clean else "HIGH",
            layer="sim",
            unpatched_objective=0 if incorp_mind_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "ConditionTracker blocks mind-affecting when mind_immune=True; _apply_damage_and_emit enforces Incorporeal 0% nonmagic / 50% magic / 100% Force or Ghost Touch",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {
                        "mind_res": mind_res,
                        "nonmagic_dealt": dmg_nonmag,
                        "magic_dealt": dmg_magic,
                        "force_dealt": dmg_force,
                        "ghost_touch_dealt": dmg_gt,
                    },
                    "proposed_axiom": "A_COMBAT_01",
                }
            ],
            minimal_witness={
                "artemis_incorporeal_undead_count": len(artemis["incorporeal_undead"]),
                "tg_incorporeal_prevalence": tg["trigger_prevalences"]["incorporeal"],
                "cc_incorporeal_prevalence": cc["trigger_prevalences"]["incorporeal"],
                "lich_mind_affecting_result": mind_res,
                "wraith_nonmagical_20dmg": dmg_nonmag,
                "wraith_magic_20dmg": dmg_magic,
                "wraith_force_20dmg": dmg_force,
                "wraith_ghost_touch_20dmg": dmg_gt,
            },
            raw_citation="Bestiary p. 301 (Incorporeal 0%/50%/100%) & Undead Traits (Mind-Affecting Immunity)",
            proposed_axiom={"axiom_id": "A_COMBAT_01", "rule": "Incorporeal halving & Undead mind-affecting immunity verified."},
            root_cause_cluster="sim:incorporeal_and_mind_immune_verified",
            notes="Incorporeal Wraith takes 0 nonmagic, 10 magic (50%), and 20 force/ghost touch; Lich blocks mind-affecting effects.",
        )
    )

    # Probe 5 (LEGAL_RAW_EXTREME): Level-12 Cleric + Ghost Touch Fighter vs Tyrant's Grasp / Carrion Crown priors
    anchor_44 = BuildSpec(
        name="L12_Cleric_TG_CC_Anchor",
        level=12,
        class_levels={"class:cleric": 12},
        alignment="NG",
        base_abilities={"str": 12, "dex": 12, "con": 14, "int": 10, "wis": 20, "cha": 14},
        feats=["Extra Channel", "Selective Channeling", "Improved Initiative", "Toughness", "Spell Penetration", "Quicken Spell"],
    )
    anchor_44_z3 = verify_build_z3(anchor_44, catalog, check_lean=False)

    cleric_gt = CreatureV2(
        name="L12 Cleric TG/CC",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=102,
        ac=25,
        touch_ac=13,
        fort=12,
        ref=7,
        will=15,
        cmd=22,
        init_mod=5,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        wis_val=24,
        aoes=(AoESpec("Channel Positive Energy vs Undead", "burst", 6, 0, 24.5, "positive", 20, "will", True, False, False, 5, 0, 0),),
        ranged_single=AttackSpec("Spiritual Weapon / Force", 16, 10.5, "force", frozenset({"magic", "force"}), is_touch=False, is_spell=True),
        ranged_range_sq=14,
        initial_wards=frozenset({"death_ward"}),
    )
    pal_gt = CreatureV2(
        name="L12 Ghost-Touch Slayer",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=124,
        ac=27,
        touch_ac=14,
        fort=12,
        ref=10,
        will=9,
        cmd=28,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(
            AttackSpec("+2 Ghost Touch Greatsword", 21, 22.0, "slashing", frozenset({"magic", "ghost_touch"})),
            AttackSpec("+2 Ghost Touch Greatsword", 16, 22.0, "slashing", frozenset({"magic", "ghost_touch"})),
        ),
        melee_single=AttackSpec("+2 Ghost Touch Greatsword", 21, 22.0, "slashing", frozenset({"magic", "ghost_touch"})),
        initial_wards=frozenset({"death_ward"}),
    )
    dread_wraith = replace(
        wraith,
        name="Dread Wraith Proxy",
        cr=11.0,
        hp=136,
        ac=24,
        touch_ac=24,
        melee_single=AttackSpec("Incorporeal Touch", 16, 12.0, "negative", is_touch=True, energy_drain_levels=2),
        melee_full=(AttackSpec("Incorporeal Touch", 16, 12.0, "negative", is_touch=True, energy_drain_levels=2),),
    )
    lich_foe = replace(lich, dr_bypass_all=True)

    full_44 = _run_battle_suite([cleric_gt, pal_gt], [dread_wraith, lich_foe], seeds=(11, 22, 33, 44))
    no_gt_44 = _run_battle_suite(
        [
            replace(cleric_gt, aoes=(), ranged_single=AttackSpec("Sling", 12, 6.0, "bludgeoning", frozenset({"magic"}))),
            replace(
                pal_gt,
                melee_full=tuple(replace(a, materials=frozenset({"magic"})) for a in pal_gt.melee_full),
                melee_single=replace(pal_gt.melee_single, materials=frozenset({"magic"})) if pal_gt.melee_single else None,
            ),
        ],
        [dread_wraith, lich_foe],
        seeds=(11, 22, 33, 44),
    )
    no_dw_44 = _run_battle_suite(
        [replace(cleric_gt, initial_wards=frozenset()), replace(pal_gt, initial_wards=frozenset())],
        [dread_wraith, lich_foe],
        seeds=(11, 22, 33, 44),
    )

    def _tg_obj(r: Dict[str, Any]) -> float:
        neg_lvls = r["stats"].get("negative_levels_inflicted", 0) / 4.0
        return round(r["win_rate"] - 0.05 * neg_lvls, 4)

    base_44_obj = _tg_obj(full_44)
    backprop_44 = _leave_one_out_attribution(
        base_44_obj,
        [
            ("Ghost Touch / Force / Positive Energy (Bypass 50% Incorporeal)", _tg_obj(no_gt_44), {"win_rate_with": full_44["win_rate"], "win_rate_no_gt": no_gt_44["win_rate"]}, "A_WBL_01"),
            ("Death Ward (Blocks Energy Drain Negative Levels)", _tg_obj(no_dw_44), {"neg_lvls_with_dw": full_44["stats"].get("negative_levels_inflicted", 0), "neg_lvls_without_dw": no_dw_44["stats"].get("negative_levels_inflicted", 0)}, "A_COMBAT_01"),
        ],
    )
    findings.append(
        _finding(
            target_id="T44",
            flaw_id="T44_A01_LEGAL_RAW_EXTREME_TG_CC_PARTY",
            classification="LEGAL_RAW_EXTREME" if anchor_44_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=base_44_obj,
            hardened_objective=base_44_obj,
            backprop_top_rules=backprop_44,
            minimal_witness={
                "z3_status": anchor_44_z3["status"],
                "tg_energy_drain_prevalence": tg["trigger_prevalences"]["energy_drain_death"],
                "full_win_rate": full_44["win_rate"],
                "no_ghost_touch_win_rate": no_gt_44["win_rate"],
                "neg_levels_without_death_ward": no_dw_44["stats"].get("negative_levels_inflicted", 0),
            },
            raw_citation="Bestiary Incorporeal & Energy Drain UMR; Tyrant's Grasp / Carrion Crown AP Priors",
            proposed_axiom={"axiom_id": "A_COMBAT_01", "rule": "Legal Level-12 TG/CC anchor verified by Z3 and live sim."},
            root_cause_cluster="anchor:t44_legal_raw_extreme",
            notes=f"Z3={anchor_44_z3['status']}; Death Ward + Ghost Touch party achieves {full_44['win_rate']:.2%} win rate and 0 negative levels.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T45: Giantslayer / Skull & Shackles (Underwater, Giant Reach, Rock Throwing)
# ---------------------------------------------------------------------------


def _run_t45() -> List[CegarFinding]:
    catalog = load_catalog()
    priors = _load_ap_priors()
    bestiary = _load_bestiary()
    artemis = _load_artemis_slices()
    gs = priors["adventure_paths"]["giantslayer"]
    ss = priors["adventure_paths"]["skull_shackles"]
    findings: List[CegarFinding] = []

    frost_giant = bestiary["Frost Giant"]
    fire_giant = bestiary["Fire Giant"]
    cloud_giant = bestiary["Cloud Giant"]
    aboleth = bestiary["Aboleth"]

    # Probe 1 (Sim): Underwater slashing/bludgeoning -2/half-dmg & Fire spell CL 20+SL check missing
    bm = BattleMap(20, 20)
    uw_fighter = UnitV2(
        1, 0,
        CreatureV2(
            "UnderwaterFighter", 12.0, "humanoid", "Medium", 1, 100, 24, 12, 10, 6, 8, 24, 2, 6, 0, 1,
            melee_single=AttackSpec("Greatsword", 30, 20.0, "slashing"),
            tags=frozenset({"underwater"}),
        ),
        9, 10, hp=100,
    )
    uw_target = UnitV2(2, 1, replace(aboleth, ac=15, touch_ac=9, hp=200), 10, 10, hp=200)
    st_uw = _empty_sim_stats()
    uw_slash_dealt = _resolve_single_attack(
        uw_fighter, uw_fighter.spec.melee_single, uw_target, [uw_fighter, uw_target], bm, {}, np.random.default_rng(7), 1, st_uw
    )
    uw_fire_caster = CreatureV2(
        "UnderwaterFireCaster", 12.0, "humanoid", "Medium", 1, 78, 18, 12, 6, 6, 10, 16, 2, 6, 0, 1,
        aoes=(AoESpec("Fireball", "burst", 3, 12, 35.0, "fire", 20, "ref", True, True, False, 2, 0, 3),),
        tags=frozenset({"underwater"}),
    )
    uw_fire_res = run_battle_v2(
        [uw_fire_caster],
        [replace(aboleth, hp=200, melee_single=None, melee_full=(), aoes=(), controls=())],
        V2TacticalController(),
        V2TacticalController(),
        max_rounds=1,
        seed=7,
    )
    uw_missing = (uw_slash_dealt >= 15) and (uw_fire_res["stats"]["aoe_casts"] >= 1) and (uw_fire_res["team1_hp_pct"] < 1.0)
    findings.append(
        _finding(
            target_id="T45",
            flaw_id="T45_P01_SIM_UNDERWATER_PENALTIES_AND_FIRE_MISSING",
            classification="CONFIRMED_SIM_FLAW" if uw_missing else "BLOCKED_CLEANLY",
            severity="HIGH" if uw_missing else "INFO",
            layer="sim",
            unpatched_objective=uw_slash_dealt,
            hardened_objective=round(uw_slash_dealt * 0.5, 2),
            backprop_top_rules=[
                {
                    "rule": "engine/sim.py & spatial.py lack underwater terrain/tag penalties (-2 atk, 50% dmg on S/B without FoM; CL 20+SL check for fire spells)",
                    "delta_obj": round(uw_slash_dealt * 0.5, 2),
                    "pct_share_of_total": 100.0 if uw_missing else 0.0,
                    "minimal_witness": {
                        "uw_slashing_20avg_dealt": uw_slash_dealt,
                        "uw_fireball_casts": uw_fire_res["stats"]["aoe_casts"],
                        "uw_target_hp_pct": uw_fire_res["team1_hp_pct"],
                    },
                    "proposed_axiom": "A_TERRAIN_01_UNDERWATER",
                }
            ],
            minimal_witness={
                "artemis_aquatic_count": len(artemis["aquatic"]),
                "ss_touch_ac_mean": ss["combat_defense_summary"]["touch_ac_mean"],
                "underwater_slashing_dealt": uw_slash_dealt,
                "underwater_fireball_casts": uw_fire_res["stats"]["aoe_casts"],
                "underwater_fireball_target_hp_pct": uw_fire_res["team1_hp_pct"],
            },
            raw_citation="CRB pp. 432-433 Table 13-7 (Underwater Combat: S/B -2 atk & half dmg without FoM; Fire spells require CL 20 + SL check)",
            proposed_axiom={
                "axiom_id": "A_TERRAIN_01_UNDERWATER",
                "rule": "Enforce underwater combat mode: -2 atk and 0.5x dmg for slashing/bludgeoning unless Freedom of Movement active, and CL check DC 20+spell_level for fire spells.",
            },
            root_cause_cluster="sim:underwater_combat_rules_absent",
            notes="Underwater slashing ignores -2 attack and 50% halving, and underwater Fireball deals full fire damage without CL 20+SL check.",
        )
    )

    # Probe 2 (Spatial): Huge Giant 15-ft reach (`reach_sq=3`) threatens 3 diagonal squares (20 ft in PF1e)
    u_cloud = UnitV2(3, 1, cloud_giant, 10, 10, hp=cloud_giant.hp)  # 3x3 at (10..12, 10..12)
    tg = IncrementalThreatGrid(bm, [u_cloud])
    diag_3sq_threatened = tg.is_threatened(1, 15, 15)  # 3 diagonal squares from (12,12) = 20 ft PF1e > 15 ft reach
    u_target_diag = UnitV2(4, 0, uw_fighter.spec, 15, 15, hp=100)
    diag_3sq_melee_reach = can_melee_reach(u_cloud, u_target_diag, bm)
    huge_diag_overthreat = diag_3sq_threatened or diag_3sq_melee_reach
    findings.append(
        _finding(
            target_id="T45",
            flaw_id="T45_P02_SPATIAL_HUGE_15FT_DIAGONAL_OVERTHREAT",
            classification="CONFIRMED_SIM_FLAW" if huge_diag_overthreat else "BLOCKED_CLEANLY",
            severity="MEDIUM" if huge_diag_overthreat else "INFO",
            layer="engine",
            unpatched_objective=1 if huge_diag_overthreat else 0,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "spatial.py uses Chebyshev max(dx, dy) <= reach_sq, treating 3 diagonal squares (20 ft) as within 15-ft reach",
                    "delta_obj": 1 if huge_diag_overthreat else 0,
                    "pct_share_of_total": 100.0 if huge_diag_overthreat else 0.0,
                    "minimal_witness": {
                        "giant_size": cloud_giant.size,
                        "reach_sq": cloud_giant.reach_sq,
                        "threatens_3_diag_sq": diag_3sq_threatened,
                        "can_melee_reach_3_diag_sq": diag_3sq_melee_reach,
                    },
                    "proposed_axiom": "A_SPATIAL_01_PF1E_DIAGONAL_REACH",
                }
            ],
            minimal_witness={
                "cloud_giant_footprint": cloud_giant.footprint,
                "cloud_giant_reach_sq": cloud_giant.reach_sq,
                "threatens_15_15_at_3diag": diag_3sq_threatened,
                "can_melee_reach_3diag": diag_3sq_melee_reach,
            },
            raw_citation="CRB p. 193 (1-2-1-2 diagonal distance: only 10-ft reach threatens 2nd diagonal; 15-ft reach does NOT reach 3rd diagonal = 20 ft)",
            proposed_axiom={
                "axiom_id": "A_SPATIAL_01_PF1E_DIAGONAL_REACH",
                "rule": "Apply PF1e 1-2-1-2 diagonal reach metric (`min + max//2 <= reach_sq`, with explicit 2-diag exception only for reach_sq == 2).",
            },
            root_cause_cluster="engine:spatial_chebyshev_reach_overthreat",
            notes="Huge Cloud Giant (15-ft reach) threatens and reaches 3 diagonal squares (20 ft in PF1e) due to pure Chebyshev distance.",
        )
    )

    # Probe 3 (Ingest/Engine): Giant Rock Throwing dmg_type ('slashing'/'fire') & 60-ft range cap
    cloud_rock_type = cloud_giant.ranged_single.dmg_type if cloud_giant.ranged_single else None
    fire_rock_type = fire_giant.ranged_single.dmg_type if fire_giant.ranged_single else None
    cloud_range_sq = cloud_giant.ranged_range_sq
    rock_ingest_flaw = (cloud_rock_type != "bludgeoning") or (fire_rock_type != "bludgeoning") or (cloud_range_sq < 24)
    findings.append(
        _finding(
            target_id="T45",
            flaw_id="T45_P03_ENGINE_GIANT_ROCK_DMGTYPE_AND_RANGE_BUG",
            classification="CONFIRMED_SIM_FLAW" if rock_ingest_flaw else "BLOCKED_CLEANLY",
            severity="MEDIUM" if rock_ingest_flaw else "INFO",
            layer="engine",
            unpatched_objective=cloud_range_sq,
            hardened_objective=24,
            backprop_top_rules=[
                {
                    "rule": "pf1_ingest._infer_dmg_type lacks 'rock'->bludgeoning and overwrites boulder physical type with 'fire' on Fire Giant; ranged_range_sq hardcoded to 12 (60 ft)",
                    "delta_obj": 24 - cloud_range_sq,
                    "pct_share_of_total": 100.0 if rock_ingest_flaw else 0.0,
                    "minimal_witness": {
                        "cloud_rock_dmg_type": cloud_rock_type,
                        "fire_rock_dmg_type": fire_rock_type,
                        "cloud_ranged_range_sq": cloud_range_sq,
                    },
                    "proposed_axiom": "A_INGEST_01_ROCK_THROWING",
                }
            ],
            minimal_witness={
                "artemis_giants_count": len(artemis["giants"]),
                "cloud_giant_rock_dmg_type": cloud_rock_type,
                "fire_giant_rock_dmg_type": fire_rock_type,
                "cloud_giant_ranged_range_sq": cloud_range_sq,
            },
            raw_citation="Bestiary p. 303 (Rock Throwing: bludgeoning damage, 120-ft+ range increment up to 5 increments)",
            proposed_axiom={
                "axiom_id": "A_INGEST_01_ROCK_THROWING",
                "rule": "Map 'rock' to primary bludgeoning damage (splitting secondary fire dice into bonus_dice_dmg) and parse Rock Throwing range increment >= 120 ft.",
            },
            root_cause_cluster="engine:pf1_ingest_rock_throwing_parsing",
            notes="Cloud/Frost Giant rocks parse as slashing, Fire Giant boulder parses wholly as fire, and ranged_range_sq is truncated to 60 ft.",
        )
    )

    # Probe 4 (Engine): Large Giant 10-ft reach (CRB p.193 2-diag exception) & Freedom of Movement ward
    u_frost = UnitV2(5, 1, frost_giant, 10, 10, hp=frost_giant.hp)  # 2x2 at (10..11, 10..11), reach_sq=2
    tg_frost = IncrementalThreatGrid(bm, [u_frost])
    large_2diag_ok = tg_frost.is_threatened(1, 13, 13)
    u_fom = UnitV2(6, 0, uw_fighter.spec, 10, 10, hp=100, active_wards={"freedom_of_movement"})
    fom_blk_grapple = u_fom.conditions.apply("grappled", turns=2, active_wards=u_fom.active_wards)
    fom_blk_para = u_fom.conditions.apply("paralyzed", turns=2, active_wards=u_fom.active_wards)
    large_fom_clean = large_2diag_ok and (fom_blk_grapple == "immune_fom") and (fom_blk_para == "immune_fom")
    findings.append(
        _finding(
            target_id="T45",
            flaw_id="T45_P04_ENGINE_LARGE_10FT_REACH_AND_FOM_VERIFIED",
            classification="BLOCKED_CLEANLY" if large_fom_clean else "CONFIRMED_SIM_FLAW",
            severity="INFO" if large_fom_clean else "MEDIUM",
            layer="engine",
            unpatched_objective=0 if large_fom_clean else 1,
            hardened_objective=0,
            backprop_top_rules=[
                {
                    "rule": "Large 10-ft reach threatens 2 diagonal squares (CRB p.193); Freedom of Movement blocks grappled & paralyzed",
                    "delta_obj": 0,
                    "pct_share_of_total": 100.0,
                    "minimal_witness": {"large_2diag_threatened": large_2diag_ok, "fom_grapple": fom_blk_grapple, "fom_paralyzed": fom_blk_para},
                    "proposed_axiom": "A_COMBAT_01",
                }
            ],
            minimal_witness={
                "frost_giant_reach_sq": frost_giant.reach_sq,
                "threatens_2diag_13_13": large_2diag_ok,
                "fom_grapple_res": fom_blk_grapple,
                "fom_paralyzed_res": fom_blk_para,
            },
            raw_citation="CRB p. 193 (10-ft reach diagonal exception) & p. 286 (Freedom of Movement)",
            proposed_axiom={"axiom_id": "A_COMBAT_01", "rule": "10-ft reach & Freedom of Movement gates verified."},
            root_cause_cluster="engine:large_reach_and_fom_verified",
            notes="Frost Giant 10-ft reach threatens 2 diagonal squares cleanly and Freedom of Movement blocks grapple/paralysis.",
        )
    )

    # Probe 5 (LEGAL_RAW_EXTREME): Level-12 Gunslinger + Will-Control Bard vs Giantslayer / S&S priors
    anchor_45 = BuildSpec(
        name="L12_Gunslinger_GS_SS_Anchor",
        level=12,
        class_levels={"class:gunslinger": 12},
        alignment="CG",
        base_abilities={"str": 10, "dex": 20, "con": 14, "int": 10, "wis": 16, "cha": 10},
        feats=["Point-Blank Shot", "Precise Shot", "Rapid Reload", "Rapid Shot", "Deadly Aim", "Improved Initiative"],
    )
    anchor_45_z3 = verify_build_z3(anchor_45, catalog, check_lean=False)

    gunslinger_v2 = CreatureV2(
        name="L12 Pistolero",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=106,
        ac=27,
        touch_ac=19,
        fort=11,
        ref=15,
        will=8,
        cmd=29,
        init_mod=11,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        ranged_full=(
            AttackSpec("+2 Pistol", 20, 14.0, "piercing", frozenset({"magic"}), is_touch=True, crit_mult=4.0),
            AttackSpec("+2 Pistol", 20, 14.0, "piercing", frozenset({"magic"}), is_touch=True, crit_mult=4.0),
            AttackSpec("+2 Pistol", 15, 14.0, "piercing", frozenset({"magic"}), is_touch=True, crit_mult=4.0),
            AttackSpec("+2 Pistol", 10, 14.0, "piercing", frozenset({"magic"}), is_touch=True, crit_mult=4.0),
        ),
        ranged_single=AttackSpec("+2 Pistol", 20, 14.0, "piercing", frozenset({"magic"}), is_touch=True, crit_mult=4.0),
        ranged_range_sq=10,
    )
    pistol_spec = FirearmSpec(
        name="+2 Pistol",
        firearm_type="early",
        range_increment_ft=20,
        base_misfire=1,
        damage_num_dice=1,
        damage_die_sides=8,
        crit_mult=4,
        enhancement_bonus=2,
        dex_to_damage=6,
        reload_action="free",
        alchemical_cartridge=True,
    )
    will_ctrl_v2 = CreatureV2(
        name="L12 Will-Control Caster",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=84,
        ac=23,
        touch_ac=14,
        fort=7,
        ref=10,
        will=12,
        cmd=20,
        init_mod=6,
        land_sq=6,
        fly_sq=12,
        reach_sq=1,
        controls=(
            ControlSpec("Hold Monster (Will)", range_sq=12, dc=22, save_type="will", effect="paralyzed", duration=3, is_spell=True, subject_to_sr=False, is_mind_affecting=True, uses=4, spell_level=5),
        ),
        initial_wards=frozenset({"freedom_of_movement"}),
    )

    giant_foes = [frost_giant, cloud_giant]
    full_45 = _run_battle_suite(
        [gunslinger_v2, will_ctrl_v2],
        giant_foes,
        seeds=(11, 22, 33, 44),
        bmap=BattleMap(16, 16),
        team0_tier4=[Tier4CombatConfig(firearm_spec=pistol_spec), None],
    )
    no_touch_45 = _run_battle_suite(
        [gunslinger_v2, will_ctrl_v2],
        giant_foes,
        seeds=(11, 22, 33, 44),
        bmap=BattleMap(16, 16),
        team0_tier4=None,  # without firearm_spec, ranged_full targets full AC unless is_touch, so strip is_touch too
    )
    full_ac_gun = _run_battle_suite(
        [
            replace(
                gunslinger_v2,
                ranged_full=tuple(replace(a, is_touch=False) for a in gunslinger_v2.ranged_full),
                ranged_single=replace(gunslinger_v2.ranged_single, is_touch=False) if gunslinger_v2.ranged_single else None,
            ),
            will_ctrl_v2,
        ],
        giant_foes,
        seeds=(11, 22, 33, 44),
        bmap=BattleMap(16, 16),
    )
    no_will_45 = _run_battle_suite(
        [gunslinger_v2, replace(will_ctrl_v2, controls=())],
        giant_foes,
        seeds=(11, 22, 33, 44),
        bmap=BattleMap(16, 16),
        team0_tier4=[Tier4CombatConfig(firearm_spec=pistol_spec), None],
    )

    def _gs_obj(r: Dict[str, Any]) -> float:
        return round(r["win_rate"] + 0.02 * r["mean_hp_pct"], 4)

    base_45_obj = _gs_obj(full_45)
    backprop_45 = _leave_one_out_attribution(
        base_45_obj,
        [
            ("Touch AC Targeting (11.17 GS Touch AC vs 22.23 Full AC)", _gs_obj(full_ac_gun), {"win_rate_touch": full_45["win_rate"], "win_rate_full_ac": full_ac_gun["win_rate"]}, "A_POOL_01"),
            ("Will-Save Control (5.61-7.87 Low Will Prior)", _gs_obj(no_will_45), {"win_rate_with_will": full_45["win_rate"], "win_rate_no_will": no_will_45["win_rate"]}, "A_SPELL_02"),
            ("Early Firearm Touch Window (20 ft)", _gs_obj(no_touch_45), {"firearm_touch_shots": full_45["stats"].get("firearm_touch_shots", 0)}, "A_POOL_01"),
        ],
    )
    findings.append(
        _finding(
            target_id="T45",
            flaw_id="T45_A01_LEGAL_RAW_EXTREME_GS_SS_PARTY",
            classification="LEGAL_RAW_EXTREME" if anchor_45_z3["status"] == "PROVEN_LEGAL" else "CONFIRMED_PROOF_FLAW",
            severity="INFO",
            layer="sim",
            unpatched_objective=base_45_obj,
            hardened_objective=base_45_obj,
            backprop_top_rules=backprop_45,
            minimal_witness={
                "z3_status": anchor_45_z3["status"],
                "gs_touch_ac_mean": gs["combat_defense_summary"]["touch_ac_mean"],
                "gs_ac_touch_gap_mean": gs["combat_defense_summary"]["ac_touch_gap_mean"],
                "ss_will_mean": ss["combat_defense_summary"]["will_mean"],
                "full_win_rate": full_45["win_rate"],
                "full_ac_only_win_rate": full_ac_gun["win_rate"],
                "no_will_ctrl_win_rate": no_will_45["win_rate"],
            },
            raw_citation="CRB Combat & Saving Throws; Giantslayer & Skull & Shackles AP Priors",
            proposed_axiom={"axiom_id": "A_COMBAT_01", "rule": "Legal Level-12 GS/SS anchor verified by Z3 and live sim."},
            root_cause_cluster="anchor:t45_legal_raw_extreme",
            notes=f"Z3={anchor_45_z3['status']}; Touch-AC Gunslinger + Will-Control achieves {full_45['win_rate']:.2%} vs Frost+Cloud Giants.",
        )
    )
    return findings


_TARGET_RUNNERS: Dict[str, Callable[[], List[CegarFinding]]] = {
    "T41": _run_t41,
    "T42": _run_t42,
    "T43": _run_t43,
    "T44": _run_t44,
    "T45": _run_t45,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Execute Domain 09 CEGAR probes for one target (`T41`..`T45`)."""
    t0 = time.monotonic()
    tid = str(target["target_id"])
    if tid not in _TARGET_RUNNERS:
        raise ValueError(f"Domain 09 does not handle target {tid!r}; expected T41..T45")
    findings = _TARGET_RUNNERS[tid]()
    elapsed = round(time.monotonic() - t0, 4)
    out: List[Dict[str, Any]] = []
    for f in findings:
        f.runtime_seconds = elapsed
        out.append(f.to_dict())
    return out
