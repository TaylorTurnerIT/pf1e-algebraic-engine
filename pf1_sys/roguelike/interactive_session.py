#!/usr/bin/env python3
"""Stateful Interactive 3-Act PF1e Roguelike Session Engine (`pf1_sys/roguelike/interactive_session.py`).

Wraps the core PF1e combat engine (`engine.sim.run_battle_v2`), branching DAG generator
(`pf1_sys.roguelike.map_gen.generate_act_map`), EncounterDirector, and 41-build verified
roster loader (`pf1_sys.roguelike.roster_loader`) into a step-by-step playable session
with turn-by-turn 2D tactical grid replay frames, interactive Merchant shopping,
Campfire Rest / Shrine / Trap choices, and live Spotlight / Gini analytics.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from engine.belief import BeliefBoardV2
from engine.sim import effective_aoos_per_round, run_battle_v2
from engine.spatial import BattleMap, IncrementalThreatGrid
from engine.tactical_ai import V2TacticalController
from engine.types import (
    ActionV2,
    ActiveBuff,
    CreatureV2,
    DecisionReceipt,
    UnitV2,
)
from pf1_sys.adventuring_day import ResourceAwareController, resolve_room_traps
from pf1_sys.roguelike.encounter_director import (
    CR_XP_TABLE,
    EncounterDirector,
    build_tactical_arena,
)
from pf1_sys.roguelike.map_gen import generate_act_map
from pf1_sys.roguelike.models import (
    ACT_DEFINITIONS,
    ActMap,
    EncounterOutcome,
    MapNode,
    NodeType,
    PartyMemberConfig,
)
from pf1_sys.roguelike.party_factory import (
    PARTY_PRESETS,
    build_party_for_level,
    compute_effective_apl,
    compute_role_coverage,
    infer_member_role,
)
from pf1_sys.roguelike.roster_loader import (
    ROSTER_PRESETS,
    build_roster_party,
    describe_roster_party,
    is_eitr_ruleset,
    normalize_ruleset,
)
from pf1_sys.roguelike.runner import (
    _apply_loot_item_to_unit,
    _apply_pre_act_long_buffs,
    _compute_slot_fraction,
    _draft_loot_drop,
    _seed_starting_consumables,
    compute_gini,
)
from pf1_sys.rules_compiler import BonusLedger, PF1SystemIndex

APEX_ACT_LEVELS: Dict[int, Tuple[int, int, int]] = {
    1: (11, 11, 11),
    2: (12, 12, 12),
    3: (13, 13, 13),
}


def _classify_action_category(kind: str, text: str) -> str:
    kl = (kind or "").strip().lower()
    tl = (text or "").strip().lower()
    if "dispel" in tl:
        return "dispel"
    if kl in ("trip", "grapple", "disarm", "bull_rush", "sunder", "maneuver") or any(
        w in tl for w in ("trip", "grapple", "disarm", "bull rush", "maneuver")
    ):
        return "maneuver"
    if kl == "spring_attack" or "spring" in tl:
        return "spring_attack"
    if kl in ("use_consumable", "consumable", "drink_potion") or "potion" in tl:
        return "consumable"
    if kl in ("aoe", "control", "terrain"):
        return "spell"
    if kl == "buff":
        return "buff"
    if kl == "heal":
        return "heal"
    if kl == "summon":
        return "summon"
    if kl == "polymorph":
        return "polymorph"
    if kl in ("full_melee", "move_melee", "charge", "ranged", "probe"):
        return "attack"
    if kl == "delay":
        return "delay"
    return "move"


def _serialize_unit_for_frame(u: UnitV2) -> Dict[str, Any]:
    conds = sorted(u.conditions.active_set())
    if u.prone and "prone" not in conds:
        conds.append("prone")
    if u.grappled_turns > 0 and "grappled" not in conds:
        conds.append("grappled")
    if u.debuff_turns > 0 and "incapacitated" not in conds:
        conds.append("incapacitated")
    if u.hidden and "hidden" not in conds:
        conds.append("hidden")
    return {
        "uid": int(u.uid),
        "name": u.spec.name,
        "team": int(u.team),
        "x": int(u.x),
        "y": int(u.y),
        "z": int(u.z),
        "hp": int(u.hp),
        "max_hp": int(u.spec.hp),
        "fp": int(u.spec.footprint),
        "alive": bool(u.alive),
        "prone": bool(u.prone),
        "hidden": bool(u.hidden),
        "is_summon": bool(u.is_summon),
        "is_dependent": bool(u.spec.dependent_kind),
        "polymorph_form": str(u.polymorph_form or ""),
        "mirror_images": int(u.mirror_images_count()),
        "conditions": conds,
        "active_buffs": [b.name for b in u.active_buffs],
    }


def _serialize_modifiers(bmap: BattleMap) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for (mx, my), mod in bmap.modifiers.items():
        out.append(
            {
                "x": int(mx),
                "y": int(my),
                "kind": str(mod.kind),
                "difficult": bool(mod.difficult),
                "concealment": float(mod.concealment),
                "blocks_move": bool(mod.blocks_move),
                "blocks_los": bool(mod.blocks_los),
            }
        )
    return out


class _RecordingPartyController(ResourceAwareController):
    """Zero-interference observer subclass capturing turn-by-turn grid replay frames."""

    def __init__(self, frames_sink: List[Dict[str, Any]], encounters_remaining: int = 0, **kwargs: Any) -> None:
        super().__init__(encounters_remaining=encounters_remaining, **kwargs)
        self._frames_sink = frames_sink

    def choose_action(
        self,
        unit: UnitV2,
        units: List[UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
        threat_grid: IncrementalThreatGrid,
        round_num: int,
        can_delay: bool = True,
        pending_ally_uids: Optional[Set[int]] = None,
    ) -> Tuple[ActionV2, DecisionReceipt]:
        act, receipt = super().choose_action(
            unit, units, bmap, board, threat_grid, round_num,
            can_delay=can_delay, pending_ally_uids=pending_ally_uids,
        )
        self._frames_sink.append(
            {
                "frame_idx": len(self._frames_sink),
                "round": int(round_num),
                "actor_uid": int(unit.uid),
                "actor_name": unit.spec.name,
                "actor_team": int(unit.team),
                "action_kind": str(act.kind),
                "action_text": str(receipt.chosen_action),
                "category": _classify_action_category(act.kind, receipt.chosen_action),
                "dest": [int(act.dest[0]), int(act.dest[1])],
                "target_uid": int(act.target_uid),
                "aoe_center": [int(act.aoe_center[0]), int(act.aoe_center[1])],
                "units": [_serialize_unit_for_frame(x) for x in units],
                "modifiers": _serialize_modifiers(bmap),
                "outcome_notes": [],
            }
        )
        return act, receipt


class _RecordingEnemyController(V2TacticalController):
    """Zero-interference enemy observer capturing turn-by-turn grid replay frames."""

    def __init__(self, frames_sink: List[Dict[str, Any]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._frames_sink = frames_sink

    def choose_action(
        self,
        unit: UnitV2,
        units: List[UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
        threat_grid: IncrementalThreatGrid,
        round_num: int,
        can_delay: bool = True,
        pending_ally_uids: Optional[Set[int]] = None,
    ) -> Tuple[ActionV2, DecisionReceipt]:
        act, receipt = super().choose_action(
            unit, units, bmap, board, threat_grid, round_num,
            can_delay=can_delay, pending_ally_uids=pending_ally_uids,
        )
        self._frames_sink.append(
            {
                "frame_idx": len(self._frames_sink),
                "round": int(round_num),
                "actor_uid": int(unit.uid),
                "actor_name": unit.spec.name,
                "actor_team": int(unit.team),
                "action_kind": str(act.kind),
                "action_text": str(receipt.chosen_action),
                "category": _classify_action_category(act.kind, receipt.chosen_action),
                "dest": [int(act.dest[0]), int(act.dest[1])],
                "target_uid": int(act.target_uid),
                "aoe_center": [int(act.aoe_center[0]), int(act.aoe_center[1])],
                "units": [_serialize_unit_for_frame(x) for x in units],
                "modifiers": _serialize_modifiers(bmap),
                "outcome_notes": [],
            }
        )
        return act, receipt


def _annotate_replay_deltas(frames: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compute per-turn HP deltas, KOs, heals, and build a synchronized event feed."""
    event_feed: List[Dict[str, Any]] = []
    for i in range(len(frames)):
        cur = frames[i]
        notes: List[str] = []
        if i + 1 < len(frames):
            nxt = frames[i + 1]
            cur_u = {u["uid"]: u for u in cur["units"]}
            nxt_u = {u["uid"]: u for u in nxt["units"]}
            for uid, u0 in cur_u.items():
                u1 = nxt_u.get(uid)
                if u1 is None:
                    continue
                dhp = int(u1["hp"]) - int(u0["hp"])
                if dhp < 0:
                    ko_tag = " [KO!]" if (u0["alive"] and not u1["alive"]) else ""
                    notes.append(f"{u0['name']} {dhp} HP{ko_tag}")
                elif dhp > 0:
                    notes.append(f"{u0['name']} +{dhp} HP")
                new_conds = set(u1.get("conditions") or []) - set(u0.get("conditions") or [])
                for c in sorted(new_conds):
                    if c not in ("hidden",):
                        notes.append(f"{u0['name']} [{c}]")
                lost_buffs = set(u0.get("active_buffs") or []) - set(u1.get("active_buffs") or [])
                if cur["category"] == "dispel" and lost_buffs:
                    notes.append(f"Dispelled {', '.join(sorted(lost_buffs))} from {u0['name']}")
        cur["outcome_notes"] = notes
        summary = f"R{cur['round']} · {cur['actor_name']}: {cur['action_text']}"
        if notes:
            summary += " -> " + "; ".join(notes[:3])
        event_feed.append(
            {
                "frame_idx": cur["frame_idx"],
                "round": cur["round"],
                "actor_name": cur["actor_name"],
                "actor_team": cur["actor_team"],
                "category": cur["category"],
                "action_kind": cur["action_kind"],
                "summary": summary,
                "notes": notes,
            }
        )
    return event_feed


def _unit_slot_summary(u: UnitV2) -> Tuple[int, int]:
    """Return `(remaining_slots, max_slots)` across spell/ability pools for one unit."""
    max_s = (
        sum(max(0, a.uses) for a in u.spec.aoes)
        + sum(c.uses for c in u.spec.controls)
        + sum(b.uses for b in u.spec.buffs)
        + sum(h.uses for h in u.spec.heals)
        + sum(t.uses for t in u.spec.terrains)
        + sum(s.uses for s in u.spec.summons)
        + sum(p.uses for p in u.spec.polymorphs)
    )
    cur_s = (
        sum(max(0, x) for x in u.aoe_uses)
        + sum(max(0, x) for x in u.ctrl_uses)
        + sum(max(0, x) for x in u.buff_uses)
        + sum(max(0, x) for x in u.heal_uses)
        + sum(max(0, x) for x in u.terrain_uses)
        + sum(max(0, x) for x in u.summon_uses)
        + sum(max(0, x) for x in u.poly_uses)
    )
    return int(cur_s), int(max_s)


class RoguelikeSession:
    """Stateful, interactive 3-Act PF1e Roguelike Session backed by real combat & 41 verified builds."""

    def __init__(
        self,
        *,
        director: Optional[EncounterDirector] = None,
        sys_index: Optional[PF1SystemIndex] = None,
    ) -> None:
        self.sys_index: PF1SystemIndex = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
        self.director: EncounterDirector = director if director is not None else EncounterDirector(sys_index=self.sys_index)

        self.session_id: str = ""
        self.active: bool = False
        self.status: str = "idle"  # "idle" | "in_progress" | "victory" | "defeat"
        self.ruleset: str = "paizo_1pp"
        self.seed: int = 42
        self.level_mode: str = "classic_4_12"  # "classic_4_12" | "apex_11_13"
        self.max_rounds_per_fight: int = 16
        self.rng: np.random.Generator = np.random.default_rng(42)

        # Party provenance
        self.source_mode: str = "roster"  # "roster" | "classic_preset"
        self.preset_name: str = ""
        self.build_ids: List[str] = []
        self.classic_members: Tuple[PartyMemberConfig, ...] = ()
        self.party_size: int = 0
        self.member_labels: List[str] = []
        self.member_roles: List[str] = []
        self.member_build_ids: List[str] = []
        self.member_meta: List[Dict[str, Any]] = []
        self.role_pillars_covered: List[str] = []
        self.role_balance_score: float = 0.0

        # Live dungeon state
        self.act_maps: Dict[int, ActMap] = {}
        self.current_act: int = 1
        self.current_level: int = 4
        self.current_node_id: Optional[str] = None
        self.unlocked_node_ids: List[str] = []
        self.visited_path: Dict[int, List[str]] = {1: [], 2: [], 3: []}
        self.party_units: List[UnitV2] = []
        self.core_indices: List[int] = []
        self.hero_ledgers: List[BonusLedger] = []
        self.used_boss_names: Set[str] = set()

        # Economy & progress
        self.clock_minutes: float = 0.0
        self.gold: int = 0
        self.total_gold_earned: int = 0
        self.total_gold_spent: int = 0
        self.total_xp: int = 0
        self.wand_charges: int = 35
        self.wand_charges_used: int = 0
        self.potions_used: int = 0
        self.campfire_rests: int = 0
        self.merchant_visits: int = 0
        self.elites_cleared: int = 0
        self.acts_cleared: int = 0
        self.nodes_cleared: int = 0
        self.combats_won: int = 0
        self.combats_total: int = 0
        self.cleared_all_acts: bool = False
        self.tpk_node: Optional[str] = None

        # Spotlight & tactical telemetry
        self.member_total_damage: Dict[str, int] = {}
        self.member_total_kills: Dict[str, int] = {}
        self.member_total_healing: Dict[str, int] = {}
        self.member_control_actions: Dict[str, int] = {}
        self.member_buff_actions: Dict[str, int] = {}
        self.member_ko_counts: Dict[str, int] = {}
        self.member_turns_acted: Dict[str, int] = {}
        self.total_maneuvers_landed: int = 0
        self.total_grapple_escapes: int = 0
        self.total_dispels_landed: int = 0
        self.total_spring_attacks: int = 0
        self.total_traps_spotted: int = 0
        self.total_traps_triggered: int = 0
        self.buff_carryover_events: int = 0

        # Interactive UI state
        self.active_merchant: Optional[Dict[str, Any]] = None
        self.last_combat_replay: Optional[Dict[str, Any]] = None
        self.last_message: str = "Draft 3–8 verified builds or select a preset to begin."
        self.encounters: List[EncounterOutcome] = []

    def _act_levels(self, act_num: int) -> Tuple[int, int, int]:
        if self.level_mode == "apex_11_13":
            return APEX_ACT_LEVELS.get(act_num, (12, 12, 12))
        ad = ACT_DEFINITIONS[max(0, min(len(ACT_DEFINITIONS) - 1, act_num - 1))]
        return int(ad["start_level"]), int(ad["mid_level"]), int(ad["boss_level"])

    def _compile_party(self, level: int) -> Tuple[List[CreatureV2], List[int]]:
        if self.source_mode == "roster":
            return build_roster_party(self.build_ids, level=level, ruleset=self.ruleset, index=self.sys_index)
        pf_ruleset = "eitr_2021" if is_eitr_ruleset(self.ruleset) else "paizo_1pp"
        return build_party_for_level(self.classic_members, level, self.sys_index, ruleset=pf_ruleset, enable_prestige=True)

    def start_session(
        self,
        build_ids_or_preset: Any = "verified_classic_4",
        ruleset: str = "paizo_1pp",
        seed: int = 42,
        *,
        level_mode: str = "classic_4_12",
        max_rounds_per_fight: int = 16,
    ) -> Dict[str, Any]:
        """Initialize a new interactive 3-Act branching roguelike run."""
        self.session_id = uuid.uuid4().hex[:12]
        self.ruleset = normalize_ruleset(ruleset)
        self.seed = int(seed)
        self.level_mode = "apex_11_13" if str(level_mode).strip().lower() == "apex_11_13" else "classic_4_12"
        self.max_rounds_per_fight = max(4, min(30, int(max_rounds_per_fight)))
        self.rng = np.random.default_rng(self.seed)

        # Resolve build IDs or preset
        if isinstance(build_ids_or_preset, (list, tuple)):
            self.source_mode = "roster"
            self.build_ids = [str(b).strip() for b in build_ids_or_preset if str(b).strip()]
            self.preset_name = "custom_roster"
            self.classic_members = ()
        else:
            key = str(build_ids_or_preset or "verified_classic_4").strip()
            if key in ROSTER_PRESETS:
                self.source_mode = "roster"
                self.build_ids = list(ROSTER_PRESETS[key]["build_ids"])
                self.preset_name = key
                self.classic_members = ()
            elif key in PARTY_PRESETS:
                self.source_mode = "classic_preset"
                self.build_ids = []
                self.preset_name = key
                self.classic_members = tuple(PARTY_PRESETS[key]["members"])
            else:
                raise ValueError(f"Unknown preset or build selection: {build_ids_or_preset!r}")

        start_lvl, _, _ = self._act_levels(1)
        self.current_level = start_lvl
        all_specs, core_indices = self._compile_party(self.current_level)
        self.core_indices = list(core_indices)
        self.party_size = len(core_indices)

        if self.source_mode == "roster":
            desc = describe_roster_party(self.build_ids)
            self.member_meta = desc["members"]
            self.member_labels = [all_specs[i].name for i in core_indices]
            self.member_roles = [m["role"] for m in self.member_meta]
            self.member_build_ids = list(self.build_ids)
            self.role_pillars_covered = list(desc["role_pillars_covered"])
            self.role_balance_score = float(desc["role_balance_score"])
        else:
            self.member_meta = [
                {
                    "build_id": f"classic_{m.class_name.lower()}_{m.slot_idx}",
                    "name": m.label,
                    "role": infer_member_role(m),
                    "source_collection": "party_factory",
                    "balance_band": m.tier.upper(),
                    "normal_day_pi": 55.0,
                    "original_book_verified": False,
                }
                for m in self.classic_members
            ]
            self.member_labels = [m.label for m in self.classic_members]
            self.member_roles = [infer_member_role(m) for m in self.classic_members]
            self.member_build_ids = [m["build_id"] for m in self.member_meta]
            pillars, bal = compute_role_coverage(self.classic_members)
            self.role_pillars_covered = list(pillars)
            self.role_balance_score = float(bal)

        # Generate all 3 Act branching DAGs upfront
        self.act_maps = {
            1: generate_act_map(1, self.rng),
            2: generate_act_map(2, self.rng),
            3: generate_act_map(3, self.rng),
        }
        self.current_act = 1
        self.current_node_id = None
        self.unlocked_node_ids = [self.act_maps[1].start_node_id]
        self.visited_path = {1: [], 2: [], 3: []}

        # Instantiate persistent UnitV2 party
        self.party_units = [
            UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
            for i, sp in enumerate(all_specs)
        ]
        _seed_starting_consumables(self.party_units, self.party_size, self.current_level)
        self.hero_ledgers = [BonusLedger() for _ in range(self.party_size)]
        self.used_boss_names = set()

        # Reset economy & telemetry
        self.clock_minutes = 0.0
        self.gold = 500 * self.party_size
        self.total_gold_earned = self.gold
        self.total_gold_spent = 0
        self.total_xp = 0
        self.wand_charges = 35
        self.wand_charges_used = 0
        self.potions_used = 0
        self.campfire_rests = 0
        self.merchant_visits = 0
        self.elites_cleared = 0
        self.acts_cleared = 0
        self.nodes_cleared = 0
        self.combats_won = 0
        self.combats_total = 0
        self.cleared_all_acts = False
        self.tpk_node = None

        self.member_total_damage = {lbl: 0 for lbl in self.member_labels}
        self.member_total_kills = {lbl: 0 for lbl in self.member_labels}
        self.member_total_healing = {lbl: 0 for lbl in self.member_labels}
        self.member_control_actions = {lbl: 0 for lbl in self.member_labels}
        self.member_buff_actions = {lbl: 0 for lbl in self.member_labels}
        self.member_ko_counts = {lbl: 0 for lbl in self.member_labels}
        self.member_turns_acted = {lbl: 0 for lbl in self.member_labels}
        self.total_maneuvers_landed = 0
        self.total_grapple_escapes = 0
        self.total_dispels_landed = 0
        self.total_spring_attacks = 0
        self.total_traps_spotted = 0
        self.total_traps_triggered = 0
        self.buff_carryover_events = 0

        self.active_merchant = None
        self.last_combat_replay = None
        self.encounters = []
        self.active = True
        self.status = "in_progress"

        pre_buffs = _apply_pre_act_long_buffs(self.party_units, self.current_level)
        pb_txt = f" Pre-cast buffs: {', '.join(pre_buffs[:4])}." if pre_buffs else ""
        self.last_message = f"Act I begun at Level {self.current_level} ({self.party_size} PCs, {self.ruleset}).{pb_txt} Click Entry Vanguard to engage."
        return self.get_state()

    def _level_up_in_place(self, target_lvl: int) -> None:
        if target_lvl <= self.current_level:
            return
        old_fracs = [u.hp / max(1.0, float(u.spec.hp)) for u in self.party_units[:self.party_size]]
        old_buffs = [list(u.active_buffs) for u in self.party_units[:self.party_size]]
        old_cons = [list(u.combat_consumables) for u in self.party_units[:self.party_size]]
        self.current_level = target_lvl
        all_specs, _ = self._compile_party(self.current_level)
        new_units: List[UnitV2] = []
        for i, sp in enumerate(all_specs):
            nu = UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
            if i < self.party_size:
                nu.hp = max(1, min(sp.hp, int(round(sp.hp * max(0.35, old_fracs[i])))))
                nu.active_buffs = old_buffs[i]
                nu.combat_consumables = old_cons[i]
            new_units.append(nu)
        self.party_units = new_units

    def _transition_to_next_act(self) -> str:
        self.current_act += 1
        next_start_lvl, _, _ = self._act_levels(self.current_act)
        old_cons = [list(u.combat_consumables) for u in self.party_units[:self.party_size]]
        self.current_level = next_start_lvl
        all_specs, _ = self._compile_party(self.current_level)
        self.party_units = [
            UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
            for i, sp in enumerate(all_specs)
        ]
        for i in range(self.party_size):
            self.party_units[i].combat_consumables = old_cons[i]
        self.hero_ledgers = [BonusLedger() for _ in range(self.party_size)]
        self.clock_minutes += 480.0
        self.wand_charges = min(50, self.wand_charges + 15)
        _apply_pre_act_long_buffs(self.party_units, self.current_level)
        self.current_node_id = None
        self.unlocked_node_ids = [self.act_maps[self.current_act].start_node_id]
        return f"Advanced to Act {self.current_act} (Level {self.current_level})! Party rested, leveled up, and refilled +15 Wand CLW charges."

    def _generate_merchant_offers(self) -> Dict[str, Any]:
        offers: List[Dict[str, Any]] = []
        # 1. Wand of Cure Light Wounds charge refill
        missing_ch = max(0, 50 - self.wand_charges)
        refill_ch = min(20, max(10, missing_ch)) if missing_ch > 0 else 10
        offers.append(
            {
                "offer_id": "wand_clw_refill",
                "kind": "wand_clw",
                "name": f"Wand of Cure Light Wounds (+{refill_ch} charges)",
                "slot": "party_utility",
                "price": refill_ch * 15,
                "charges": refill_ch,
                "desc": "Restores between-combat healing charges (1d8+1 HP per charge).",
                "purchased": False,
                "needs_target": False,
            }
        )
        # 2. Combat Healing Potion
        pot_cost = 750 if self.current_level >= 9 else 300
        pot_name = "Potion of Cure Serious Wounds" if self.current_level >= 9 else "Potion of Cure Moderate Wounds"
        pot_avg = 18.5 if self.current_level >= 9 else 12.0
        offers.append(
            {
                "offer_id": "potion_heal_1",
                "kind": "potion_heal",
                "name": pot_name,
                "slot": "consumable",
                "price": pot_cost,
                "heal_avg": pot_avg,
                "desc": f"Emergency in-combat healing potion (~{pot_avg:.1f} HP).",
                "purchased": False,
                "needs_target": True,
            }
        )
        # 3. Combat Buff Potion
        offers.append(
            {
                "offer_id": "potion_shield_faith",
                "kind": "potion_buff",
                "name": "Potion of Shield of Faith +3",
                "slot": "consumable",
                "price": 450,
                "ac_bonus": 3,
                "desc": "+3 deflection bonus to AC & Touch AC for 6 minutes.",
                "purchased": False,
                "needs_target": True,
            }
        )
        # 4. Curated Wondrous Magic Items from PF1SystemIndex
        lo_gp = 1000
        hi_gp = max(6000, self.gold + 3000)
        pool = [
            it for it in self.sys_index.magic_items
            if it.get("changes") and lo_gp <= float(it.get("price", 0)) <= hi_gp
        ]
        if not pool:
            pool = [it for it in self.sys_index.magic_items if it.get("changes") and float(it.get("price", 0)) >= 1000]
        if pool:
            k = min(4, len(pool))
            idxs = self.rng.choice(len(pool), size=k, replace=False)
            for j, idx_i in enumerate(idxs):
                it = pool[int(idx_i)]
                ch_desc = ", ".join(
                    f"+{ch.get('formula', '?')} {ch.get('target', '')} ({ch.get('type', 'untyped')})"
                    for ch in (it.get("changes") or [])[:2]
                )
                offers.append(
                    {
                        "offer_id": f"wondrous_{j}",
                        "kind": "wondrous",
                        "name": str(it["name"]),
                        "slot": str(it.get("slot") or "wondrous"),
                        "price": int(it["price"]),
                        "desc": ch_desc or "Wondrous passive bonus via BonusLedger (non-stacking).",
                        "purchased": False,
                        "needs_target": True,
                        "_raw_item": it,
                    }
                )
        return {
            "node_id": self.current_node_id,
            "title": "Dungeon Quartermaster & Planar Outfitter",
            "offers": offers,
        }

    def buy_item(self, offer_id: str, target_unit_name: Optional[str] = None) -> Dict[str, Any]:
        """Purchase an offer from the currently active Merchant node."""
        if not self.active or self.active_merchant is None:
            raise ValueError("No active merchant shop is currently open.")
        offers = self.active_merchant["offers"]
        offer = next((o for o in offers if o["offer_id"] == offer_id), None)
        if offer is None:
            raise ValueError(f"Unknown merchant offer_id: {offer_id!r}")
        if offer.get("purchased"):
            raise ValueError(f"Offer {offer_id!r} has already been purchased.")
        price = int(offer["price"])
        if self.gold < price:
            raise ValueError(f"Insufficient gold: need {price} gp, have {self.gold} gp.")

        # Resolve target core hero index
        target_idx = 0
        if target_unit_name:
            t_low = target_unit_name.strip().lower()
            for i in range(self.party_size):
                if self.party_units[i].spec.name.lower() == t_low or t_low in self.party_units[i].spec.name.lower():
                    target_idx = i
                    break
        else:
            # Default to lowest-AC alive hero
            target_idx = min(range(self.party_size), key=lambda k: (self.party_units[k].spec.ac, self.party_units[k].hp))

        target_u = self.party_units[target_idx]
        kind = offer["kind"]

        if kind == "wand_clw":
            ch = int(offer["charges"])
            self.wand_charges = min(50, self.wand_charges + ch)
            self.gold -= price
            self.total_gold_spent += price
            offer["purchased"] = True
            self.last_message = f"Bought {offer['name']} for {price} gp (Wand now {self.wand_charges}/50 charges)."
        elif kind == "potion_heal":
            target_u.combat_consumables.append(
                {
                    "name": offer["name"],
                    "kind": "heal",
                    "heal_avg": float(offer["heal_avg"]),
                    "qty": 1,
                    "is_potion": True,
                }
            )
            self.gold -= price
            self.total_gold_spent += price
            offer["purchased"] = True
            self.last_message = f"Bought {offer['name']} for {target_u.spec.name} ({price} gp)."
        elif kind == "potion_buff":
            target_u.combat_consumables.append(
                {
                    "name": offer["name"],
                    "kind": "buff",
                    "ac_bonus": int(offer.get("ac_bonus", 3)),
                    "touch_ac_bonus": int(offer.get("ac_bonus", 3)),
                    "bonus_type": "deflection",
                    "duration": 10,
                    "duration_minutes": 6.0,
                    "cl": 6,
                    "qty": 1,
                    "is_potion": True,
                }
            )
            self.gold -= price
            self.total_gold_spent += price
            offer["purchased"] = True
            self.last_message = f"Bought {offer['name']} for {target_u.spec.name} ({price} gp)."
        elif kind == "wondrous":
            raw_item = offer["_raw_item"]
            _, gained = _apply_loot_item_to_unit(
                target_u, self.hero_ledgers[target_idx], raw_item, self.current_level
            )
            self.gold -= price
            self.total_gold_spent += price
            offer["purchased"] = True
            if gained:
                self.last_message = f"Equipped {offer['name']} on {target_u.spec.name} ({price} gp; BonusLedger stat upgrade applied!)."
            else:
                self.last_message = f"Purchased {offer['name']} for {target_u.spec.name} ({price} gp; bonus overlapped existing typed gear)."
        return self.get_state()

    def leave_merchant(self) -> Dict[str, Any]:
        """Close the active merchant modal so the player can pick the next node."""
        self.active_merchant = None
        self.last_message = "Departed merchant camp. Choose your next path on the Act map."
        return self.get_state()

    def use_wand_heal(self) -> Dict[str, Any]:
        """Spend Wand of CLW charges out of combat to heal wounded party members."""
        if not self.active or self.status != "in_progress":
            return self.get_state()
        used = 0
        healed_hp = 0
        for u in self.party_units:
            if not u.alive and self.wand_charges >= 2:
                u.hp = 1
                u.fled = False
                self.wand_charges -= 2
                self.wand_charges_used += 2
                used += 2
            while u.alive and u.hp < u.spec.hp and self.wand_charges > 0:
                amt = int(self.rng.integers(2, 10))
                before = u.hp
                u.hp = min(u.spec.hp, u.hp + amt)
                healed_hp += (u.hp - before)
                self.wand_charges -= 1
                self.wand_charges_used += 1
                used += 1
        if used > 0:
            mins = round(used * 0.1, 2)
            self.clock_minutes += mins
            for u in self.party_units:
                u.advance_dungeon_minutes(mins)
            self.last_message = f"Wand of CLW spent {used} charges (+{healed_hp} HP restored, {self.wand_charges} charges left)."
        else:
            self.last_message = "Party is already at full HP or Wand of CLW has 0 charges."
        return self.get_state()

    def choose_node(self, node_id: str, *, choice: Optional[str] = None) -> Dict[str, Any]:
        """Advance into an unlocked DAG node and resolve it live (Combat, Merchant, Rest/Shrine, Trap)."""
        if not self.active or self.status != "in_progress":
            raise ValueError(f"Cannot choose node when session status is {self.status!r}.")
        if node_id not in self.unlocked_node_ids:
            raise ValueError(f"Node {node_id!r} is not unlocked. Available choices: {self.unlocked_node_ids}")

        act_map = self.act_maps[self.current_act]
        node: MapNode = act_map.nodes[node_id]
        act_def = ACT_DEFINITIONS[self.current_act - 1]
        travel_min = float(act_def["travel_minutes"])

        self.active_merchant = None
        node.visited = True
        self.current_node_id = node_id
        self.visited_path[self.current_act].append(node_id)

        # Mid-act / Boss level scaling check
        s_lvl, m_lvl, b_lvl = self._act_levels(self.current_act)
        target_lvl = b_lvl if node.layer >= 6 else (m_lvl if node.layer >= 3 else s_lvl)
        if target_lvl > self.current_level:
            self._level_up_in_place(target_lvl)

        eff_apl = compute_effective_apl(self.current_level, self.party_size)
        hp_before_pct = sum(max(0, u.hp) for u in self.party_units[:self.party_size]) / max(
            1.0, float(sum(u.spec.hp for u in self.party_units[:self.party_size]))
        )

        # ---- 1. CAMPFIRE (REST / SHRINE / TRIAGE) ----
        if node.node_type == NodeType.CAMPFIRE:
            self.campfire_rests += 1
            mode = (choice or "rest").strip().lower()
            notes: List[str] = []
            if mode == "shrine":
                self.clock_minutes += 20.0
                self.wand_charges = min(50, self.wand_charges + 10)
                for u in self.party_units:
                    u.advance_dungeon_minutes(20.0)
                    if not u.alive:
                        u.hp = max(1, int(u.spec.hp * 0.50))
                        u.fled = False
                    else:
                        u.hp = min(u.spec.hp, u.hp + int(round(u.spec.hp * 0.55)))
                    u.active_buffs.append(
                        ActiveBuff(
                            name="Shrine Blessing",
                            ac_bonus=1,
                            touch_ac_bonus=1,
                            atk_bonus=1,
                            turns_left=100,
                            bonus_type="sacred",
                            duration_minutes_left=60.0,
                            caster_level=self.current_level,
                        )
                    )
                notes.append("Sanctified Shrine Blessing: +55% HP healed, +1 sacred AC/Atk (60m), +10 Wand CLW charges (long buffs preserved!).")
            elif mode == "triage":
                self.clock_minutes += 15.0
                for u in self.party_units:
                    u.advance_dungeon_minutes(15.0)
                    if not u.alive:
                        u.hp = max(1, int(u.spec.hp * 0.35))
                        u.fled = False
                    else:
                        u.hp = min(u.spec.hp, u.hp + int(round(u.spec.hp * 0.45)))
                    for i, a in enumerate(u.spec.aoes):
                        if i < len(u.aoe_uses) and a.uses > 0:
                            u.aoe_uses[i] = min(a.uses, u.aoe_uses[i] + 1)
                    for i, c in enumerate(u.spec.controls):
                        if i < len(u.ctrl_uses):
                            u.ctrl_uses[i] = min(c.uses, u.ctrl_uses[i] + 1)
                    for i, h in enumerate(u.spec.heals):
                        if i < len(u.heal_uses):
                            u.heal_uses[i] = min(h.uses, u.heal_uses[i] + 1)
                notes.append("Rapid Field Triage (15m): +45% HP healed, +1 daily slot recovered per pool while preserving active buffs.")
            else:
                self.clock_minutes += 480.0
                notes.append("8-hour Campfire Rest: full HP, all daily spell slots & bomb charges restored.")
                for u in self.party_units:
                    u.advance_dungeon_minutes(480.0)
                    u.hp = u.spec.hp
                    u.fled = False
                    u.aoe_uses = [a.uses for a in u.spec.aoes]
                    u.aoe_cds = [0 for _ in u.spec.aoes]
                    u.ctrl_uses = [c.uses for c in u.spec.controls]
                    u.heal_uses = [h.uses for h in u.spec.heals]
                    u.buff_uses = [b.uses for b in u.spec.buffs]
                    u.terrain_uses = [t.uses for t in u.spec.terrains]
                    u.summon_uses = [s.uses for s in u.spec.summons]
                    u.poly_uses = [p.uses for p in u.spec.polymorphs]
                    if u.bomb_charges_left >= 0:
                        lvl = u.spec.hit_dice if u.spec.hit_dice > 0 else self.current_level
                        int_m = max(0, ((u.spec.int_val or 10) - 10) // 2)
                        ex_b = 2 * sum(1 for f in u.spec.feats if "extra bombs" in f.lower())
                        u.bomb_charges_left = lvl + int_m + ex_b
                    u.conditions.durations.pop("fatigued", None)
                    u.conditions.durations.pop("exhausted", None)
                    if u.conditions.negative_levels > 0:
                        u.conditions.negative_levels = max(0, u.conditions.negative_levels - 1)
                pre_b = _apply_pre_act_long_buffs(self.party_units, self.current_level)
                if pre_b:
                    notes.append("Pre-cast long buffs: " + ", ".join(pre_b))

            hp_after_pct = sum(max(0, u.hp) for u in self.party_units[:self.party_size]) / max(
                1.0, float(sum(u.spec.hp for u in self.party_units[:self.party_size]))
            )
            self.encounters.append(
                EncounterOutcome(
                    act=self.current_act, layer=node.layer, node_id=node.node_id, node_type=node.node_type.value,
                    title=node.title, party_level=self.current_level, effective_apl=eff_apl, encounter_cr=0.0,
                    arena_template="camp", enemies=[], won=True, rounds=0,
                    clock_minutes_after=round(self.clock_minutes, 1),
                    party_hp_pct_before=round(hp_before_pct, 3), party_hp_pct_after=round(hp_after_pct, 3),
                    team0_alive=sum(1 for u in self.party_units[:self.party_size] if u.alive),
                    team0_total=self.party_size, collateral_kos=0, notes=notes,
                )
            )
            self.nodes_cleared += 1
            self.unlocked_node_ids = list(node.next_ids)
            self.last_message = notes[0]
            return self.get_state()

        # ---- 2. MERCHANT ----
        if node.node_type == NodeType.MERCHANT:
            self.merchant_visits += 1
            self.clock_minutes += 20.0
            expired_all: List[str] = []
            for u in self.party_units:
                adv = u.advance_dungeon_minutes(20.0)
                expired_all.extend(adv["expired_buffs"])
            self.active_merchant = self._generate_merchant_offers()
            self.encounters.append(
                EncounterOutcome(
                    act=self.current_act, layer=node.layer, node_id=node.node_id, node_type=node.node_type.value,
                    title=node.title, party_level=self.current_level, effective_apl=eff_apl, encounter_cr=0.0,
                    arena_template="shop", enemies=[], won=True, rounds=0,
                    clock_minutes_after=round(self.clock_minutes, 1),
                    party_hp_pct_before=round(hp_before_pct, 3), party_hp_pct_after=round(hp_before_pct, 3),
                    team0_alive=sum(1 for u in self.party_units[:self.party_size] if u.alive),
                    team0_total=self.party_size, collateral_kos=0,
                    buffs_expired_after=expired_all,
                    notes=[f"Arrived at {node.title} ({self.gold:,} gp available). Buy upgrades or proceed onward."],
                )
            )
            self.nodes_cleared += 1
            self.unlocked_node_ids = list(node.next_ids)
            self.last_message = f"Arrived at {node.title} ({self.gold:,} gp). Browse offers or click the next map node."
            return self.get_state()

        # ---- 3. COMBAT NODES (SKIRMISH / ELITE / TRAP_EVENT / BOSS) ----
        self.combats_total += 1
        buffs_in = sorted({f"{u.spec.name}:{b.name}" for u in self.party_units[:self.party_size] for b in u.active_buffs})
        if buffs_in:
            self.buff_carryover_events += len(buffs_in)

        enemies, enc_cr, room_traps = self.director.build_encounter(
            act_num=self.current_act,
            node_type=node.node_type,
            effective_apl=eff_apl,
            party_size=self.party_size,
            cr_offset=node.cr_offset,
            rng=self.rng,
            used_boss_names=self.used_boss_names,
        )

        t_spotted, t_triggered = 0, 0
        trap_notes: List[str] = []
        serialized_traps: List[Dict[str, Any]] = []
        if room_traps:
            trap_choice = (choice or "cautious").strip().lower()
            if trap_choice == "cautious":
                self.clock_minutes += 10.0
                for u in self.party_units:
                    u.advance_dungeon_minutes(10.0)
                # Cautious scouting lowers effective trap Perception DC by 2
                for tr in room_traps:
                    tr.perception_dc = max(5, tr.perception_dc - 2)
            tres = resolve_room_traps(self.party_units[:self.party_size], room_traps, self.rng)
            t_spotted = int(tres["spotted"])
            t_triggered = int(tres["triggered"])
            self.total_traps_spotted += t_spotted
            self.total_traps_triggered += t_triggered
            trap_notes = list(tres["events"])
            serialized_traps = [
                {
                    "name": tr.name, "x": int(tr.x), "y": int(tr.y),
                    "cr": float(tr.cr), "spotted": bool(tr.spotted), "triggered": bool(tr.triggered),
                }
                for tr in room_traps
            ]

        bmap = build_tactical_arena(node.arena_template, self.party_size)
        rem_to_boss = max(0, 6 - node.layer)
        enc_rem_hint = 0 if node.node_type in (NodeType.BOSS, NodeType.ELITE) else min(2, rem_to_boss)

        replay_frames: List[Dict[str, Any]] = []
        ctrl_party = _RecordingPartyController(replay_frames, encounters_remaining=enc_rem_hint)
        ctrl_enemy = _RecordingEnemyController(replay_frames)

        res = run_battle_v2(
            [u.spec for u in self.party_units],
            enemies,
            ctrl_party,
            ctrl_enemy,
            seed=int(self.rng.integers(1, 10_000_000)),
            bmap=bmap,
            belief_mode0="realistic",
            belief_mode1="realistic",
            max_rounds=self.max_rounds_per_fight,
            record_receipts=True,
            initial_team0_units=self.party_units,
        )

        self.party_units = res["team0_final_units"]
        t1_final = res["team1_final_units"]
        st = res["stats"]
        rounds = int(st.get("rounds", 1))
        won = int(res["winner"]) == 0

        # Append final post-battle resolution frame for the 2D grid replay viewer!
        replay_frames.append(
            {
                "frame_idx": len(replay_frames),
                "round": rounds,
                "actor_uid": -1,
                "actor_name": "Encounter Complete",
                "actor_team": 0 if won else 1,
                "action_kind": "victory" if won else "defeat",
                "action_text": f"VICTORY in {rounds} rounds!" if won else f"DEFEAT (TPK) on round {rounds}.",
                "category": "buff" if won else "attack",
                "dest": [-1, -1],
                "target_uid": -1,
                "aoe_center": [-1, -1],
                "units": [_serialize_unit_for_frame(x) for x in (self.party_units + t1_final)],
                "modifiers": [],
                "outcome_notes": [],
            }
        )
        event_feed = _annotate_replay_deltas(replay_frames)

        # Count control & buff spotlight contributions from recorded party frames
        for fr in replay_frames:
            if fr["actor_team"] != 0 or fr["actor_uid"] < 0:
                continue
            slot_i = int(fr["actor_uid"])
            if slot_i < self.party_size:
                lbl = self.member_labels[slot_i]
            else:
                owner_slot = self.party_units[slot_i].spec.owner_slot_idx if slot_i < len(self.party_units) else 0
                lbl = self.member_labels[owner_slot] if 0 <= owner_slot < self.party_size else self.member_labels[0]
            if fr["category"] in ("spell", "dispel", "maneuver"):
                self.member_control_actions[lbl] += 1
            elif fr["category"] in ("buff", "heal", "summon"):
                self.member_buff_actions[lbl] += 1

        # Per-member damage / kill / heal / KO accounting
        per_u = res.get("per_unit_stats", {})
        per_member_dmg: Dict[str, int] = {lbl: 0 for lbl in self.member_labels}
        for uid_k, u_st in per_u.items():
            if u_st["team"] != 0:
                continue
            slot_i = int(uid_k)
            if slot_i < self.party_size:
                lbl = self.member_labels[slot_i]
            else:
                owner_slot = self.party_units[slot_i].spec.owner_slot_idx if slot_i < len(self.party_units) else 0
                lbl = self.member_labels[owner_slot] if 0 <= owner_slot < self.party_size else self.member_labels[0]
            per_member_dmg[lbl] += int(u_st["damage_dealt"])
            self.member_total_damage[lbl] += int(u_st["damage_dealt"])
            self.member_total_kills[lbl] += int(u_st["kills"])
            self.member_total_healing[lbl] += int(u_st["healing_done"])
            self.member_turns_acted[lbl] += int(u_st["turns_acted"])
            if slot_i < self.party_size and int(u_st["ko_count"]) > 0:
                self.member_ko_counts[lbl] += int(u_st["ko_count"])

        core_alive_n = sum(1 for u in self.party_units[:self.party_size] if u.alive)
        coll_kos = sum(1 for u in self.party_units[:self.party_size] if not u.alive) if won else 0

        man_l = int(st.get("maneuvers_landed", 0))
        grp_e = int(st.get("grapple_escapes", 0))
        dsp_l = int(st.get("dispels_landed", 0))
        spr_a = int(st.get("spring_attacks", 0))
        con_u = int(st.get("consumables_used", 0))
        self.total_maneuvers_landed += man_l
        self.total_grapple_escapes += grp_e
        self.total_dispels_landed += dsp_l
        self.total_spring_attacks += spr_a
        self.potions_used += con_u

        hp_after_pct = sum(max(0, u.hp) for u in self.party_units[:self.party_size]) / max(
            1.0, float(sum(u.spec.hp for u in self.party_units[:self.party_size]))
        )
        self.clock_minutes += round(rounds * 0.1, 2)

        gold_gain = 0
        xp_gain = 0
        loot_dropped: List[str] = []
        expired_after: List[str] = []

        if won:
            self.combats_won += 1
            self.nodes_cleared += 1
            if node.node_type == NodeType.ELITE:
                self.elites_cleared += 1
            xp_gain = sum(CR_XP_TABLE.get(max(1, min(17, int(round(e.cr)))), 1200) for e in enemies)
            self.total_xp += xp_gain
            mult = 2.0 if node.node_type == NodeType.BOSS else (1.5 if node.node_type == NodeType.ELITE else 1.0)
            gold_gain = int(round(act_def["base_gold_per_room"] * mult * (self.party_size / 4.0)))
            self.gold += gold_gain
            self.total_gold_earned += gold_gain

            if node.node_type in (NodeType.ELITE, NodeType.BOSS, NodeType.TRAP_EVENT):
                loot_dropped = _draft_loot_drop(
                    self.party_units, self.party_size, self.hero_ledgers, self.current_level, self.sys_index, self.rng,
                    is_boss_or_elite=(node.node_type in (NodeType.ELITE, NodeType.BOSS)),
                )

            if node.node_type != NodeType.BOSS:
                # Stabilize KO'd allies cleanly via Wand CLW + advance room travel clock
                wand_here = 0
                for u in self.party_units:
                    if not u.alive and self.wand_charges >= 2:
                        u.hp = 1
                        u.fled = False
                        self.wand_charges -= 2
                        self.wand_charges_used += 2
                        wand_here += 2
                step_mins = travel_min + wand_here * 0.1
                self.clock_minutes += step_mins
                for u in self.party_units:
                    adv = u.advance_dungeon_minutes(step_mins)
                    expired_after.extend(adv["expired_buffs"])

        self.encounters.append(
            EncounterOutcome(
                act=self.current_act,
                layer=node.layer,
                node_id=node.node_id,
                node_type=node.node_type.value,
                title=node.title,
                party_level=self.current_level,
                effective_apl=eff_apl,
                encounter_cr=enc_cr,
                arena_template=node.arena_template,
                enemies=[e.name for e in enemies],
                won=won,
                rounds=rounds,
                clock_minutes_after=round(self.clock_minutes, 1),
                party_hp_pct_before=round(hp_before_pct, 3),
                party_hp_pct_after=round(hp_after_pct, 3),
                team0_alive=core_alive_n,
                team0_total=self.party_size,
                collateral_kos=coll_kos,
                traps_spotted=t_spotted,
                traps_triggered=t_triggered,
                gold_delta=gold_gain,
                xp_gained=xp_gain,
                loot_acquired=loot_dropped,
                buffs_persisted_in=buffs_in,
                buffs_expired_after=expired_after,
                maneuvers_landed=man_l,
                grapple_escapes=grp_e,
                dispels_landed=dsp_l,
                spring_attacks=spr_a,
                consumables_used=con_u,
                per_member_damage=per_member_dmg,
                notes=trap_notes,
            )
        )

        self.last_combat_replay = {
            "node_id": node.node_id,
            "title": node.title,
            "act": self.current_act,
            "layer": node.layer,
            "node_type": node.node_type.value,
            "arena_template": node.arena_template,
            "map_w": int(bmap.width),
            "map_h": int(bmap.height),
            "walls": [[int(w[0]), int(w[1])] for w in sorted(bmap.walls)],
            "objectives": [[int(o[0]), int(o[1])] for o in sorted(bmap.objectives.keys())],
            "traps": serialized_traps,
            "trap_notes": trap_notes,
            "winner": int(res["winner"]),
            "won": won,
            "rounds": rounds,
            "encounter_cr": float(enc_cr),
            "enemies": [e.name for e in enemies],
            "gold_delta": gold_gain,
            "xp_gained": xp_gain,
            "loot_acquired": loot_dropped,
            "per_member_damage": per_member_dmg,
            "stats": {
                "rounds": rounds,
                "maneuvers_landed": man_l,
                "grapple_escapes": grp_e,
                "dispels_landed": dsp_l,
                "spring_attacks": spr_a,
                "consumables_used": con_u,
                "aoe_casts": int(st.get("aoe_casts", 0)),
                "flank_attacks": int(st.get("flank_attacks", 0)),
                "heals_cast": int(st.get("heals_cast", 0)),
                "buffs_cast": int(st.get("buffs_cast", 0)),
                "summons_spawned": int(st.get("summons_spawned", 0)),
            },
            "frames": replay_frames,
            "event_feed": event_feed,
        }

        if not won:
            self.status = "defeat"
            self.tpk_node = f"Act {self.current_act} L{node.layer}: {node.title} ({', '.join(e.name for e in enemies)})"
            self.unlocked_node_ids = []
            self.last_message = f"TPK DEFEAT at {self.tpk_node} after {rounds} rounds. Review the replay & Spotlight Dashboard."
        elif node.node_id == act_map.boss_node_id:
            self.acts_cleared += 1
            if self.current_act < len(ACT_DEFINITIONS):
                act_msg = self._transition_to_next_act()
                self.last_message = f"BOSS DEFEATED (+{gold_gain:,} gp, +{xp_gain:,} XP)! {act_msg}"
            else:
                self.status = "victory"
                self.cleared_all_acts = True
                self.unlocked_node_ids = []
                self.last_message = f"3-ACT EXPEDITION VICTORY! All 3 Act Bosses conquered (+{gold_gain:,} gp). Inspect the Spotlight Dashboard!"
        else:
            self.unlocked_node_ids = list(node.next_ids)
            loot_txt = f" Loot: {loot_dropped[0]}." if loot_dropped else ""
            self.last_message = f"Victory at {node.title} in {rounds}r (+{gold_gain:,} gp, +{xp_gain:,} XP).{loot_txt}"

        return self.get_state()

    def _build_spotlight_metrics(self) -> Dict[str, Any]:
        dmg_vals = [self.member_total_damage.get(lbl, 0) for lbl in self.member_labels]
        tot_dmg = float(sum(dmg_vals))
        sorted_dmgs = sorted(dmg_vals, reverse=True)
        top1_share = (sorted_dmgs[0] / tot_dmg) if tot_dmg > 0 else 0.0
        top2_share = (sum(sorted_dmgs[:2]) / tot_dmg) if tot_dmg > 0 else 0.0
        dmg_gini = compute_gini(dmg_vals)

        # Blended spotlight score (damage + 1.15 * healing + 28 * control + 18 * buff actions)
        blended_vals: List[float] = []
        per_member: List[Dict[str, Any]] = []
        for idx, lbl in enumerate(self.member_labels):
            d = int(self.member_total_damage.get(lbl, 0))
            k = int(self.member_total_kills.get(lbl, 0))
            h = int(self.member_total_healing.get(lbl, 0))
            c = int(self.member_control_actions.get(lbl, 0))
            b = int(self.member_buff_actions.get(lbl, 0))
            ko = int(self.member_ko_counts.get(lbl, 0))
            bl = d + 1.15 * h + 28.0 * c + 18.0 * b
            blended_vals.append(bl)
            per_member.append(
                {
                    "slot_idx": idx,
                    "name": lbl,
                    "build_id": self.member_build_ids[idx] if idx < len(self.member_build_ids) else "",
                    "role": self.member_roles[idx] if idx < len(self.member_roles) else "frontliner",
                    "damage": d,
                    "damage_share": round(d / tot_dmg, 4) if tot_dmg > 0 else 0.0,
                    "kills": k,
                    "healing": h,
                    "control_actions": c,
                    "buff_actions": b,
                    "ko_count": ko,
                    "turns_acted": int(self.member_turns_acted.get(lbl, 0)),
                    "spotlight_points": round(bl, 1),
                }
            )
        tot_spot = sum(blended_vals)
        for row, bl in zip(per_member, blended_vals):
            row["spotlight_share"] = round(bl / tot_spot, 4) if tot_spot > 0 else 0.0

        spot_gini = compute_gini(blended_vals)
        if dmg_gini <= 0.25:
            health_band = "BALANCED_SPOTLIGHT"
        elif dmg_gini <= 0.42:
            health_band = "MILD_SKEW"
        else:
            health_band = "CARRY_DOMINATED"

        return {
            "damage_gini": round(dmg_gini, 4),
            "spotlight_gini": round(spot_gini, 4),
            "top1_damage_share": round(top1_share, 4),
            "top2_damage_share": round(top2_share, 4),
            "spotlight_health": health_band,
            "role_pillars_covered": list(self.role_pillars_covered),
            "role_balance_score": round(self.role_balance_score, 2),
            "per_member": per_member,
        }

    def _serialize_act_map(self, act_num: int) -> Dict[str, Any]:
        am = self.act_maps[act_num]
        unlocked_set = set(self.unlocked_node_ids) if act_num == self.current_act else set()
        nodes_out: Dict[str, Dict[str, Any]] = {}
        for nid, nd in am.nodes.items():
            nodes_out[nid] = {
                "node_id": nd.node_id,
                "act": nd.act,
                "layer": nd.layer,
                "lane": nd.lane,
                "node_type": nd.node_type.value,
                "title": nd.title,
                "arena_template": nd.arena_template,
                "cr_offset": float(nd.cr_offset),
                "next_ids": list(nd.next_ids),
                "visited": bool(nd.visited),
                "unlocked": nid in unlocked_set,
                "is_current": (act_num == self.current_act and nid == self.current_node_id),
            }
        return {
            "act": am.act,
            "title": am.title,
            "start_node_id": am.start_node_id,
            "boss_node_id": am.boss_node_id,
            "layers": [list(lyr) for lyr in am.layers],
            "visited_path": list(self.visited_path.get(act_num, [])),
            "nodes": nodes_out,
        }

    def _serialize_merchant(self) -> Optional[Dict[str, Any]]:
        if self.active_merchant is None:
            return None
        return {
            "node_id": self.active_merchant["node_id"],
            "title": self.active_merchant["title"],
            "offers": [
                {k: v for k, v in o.items() if not k.startswith("_")}
                for o in self.active_merchant["offers"]
            ],
        }

    def get_state(self) -> Dict[str, Any]:
        """Return complete JSON-serializable snapshot of the active interactive roguelike session."""
        if not self.active:
            return {
                "original_book_verified": False,
                "active": False,
                "status": "idle",
                "last_message": self.last_message,
            }

        party_cards: List[Dict[str, Any]] = []
        for idx, u in enumerate(self.party_units):
            is_core = idx < self.party_size
            cur_s, max_s = _unit_slot_summary(u)
            eff_ac = u.spec.ac + u.buff_ac_bonus()
            eff_touch = u.spec.touch_ac + u.buff_touch_bonus()
            party_cards.append(
                {
                    "uid": int(u.uid),
                    "slot_idx": idx,
                    "is_core": is_core,
                    "owner_slot_idx": int(u.spec.owner_slot_idx),
                    "dependent_kind": str(u.spec.dependent_kind or ""),
                    "build_id": self.member_build_ids[idx] if is_core and idx < len(self.member_build_ids) else "",
                    "name": u.spec.name,
                    "role": self.member_roles[idx] if is_core and idx < len(self.member_roles) else "companion",
                    "alive": bool(u.alive),
                    "hp": int(u.hp),
                    "max_hp": int(u.spec.hp),
                    "ac": int(eff_ac),
                    "base_ac": int(u.spec.ac),
                    "touch_ac": int(eff_touch),
                    "fort": int(u.spec.fort),
                    "ref": int(u.spec.ref),
                    "will": int(u.spec.will),
                    "slots_left": cur_s,
                    "slots_max": max_s,
                    "bomb_charges_left": int(u.bomb_charges_left),
                    "active_buffs": [
                        {
                            "name": b.name,
                            "minutes_left": round(float(b.duration_minutes_left), 1),
                            "ac_bonus": int(b.ac_bonus),
                            "atk_bonus": int(b.atk_bonus),
                            "bonus_type": str(b.bonus_type),
                        }
                        for b in u.active_buffs
                    ],
                    "consumables": [dict(c) for c in u.combat_consumables if int(c.get("qty", 1)) > 0],
                    "conditions": sorted(u.conditions.active_set()),
                }
            )

        return {
            "original_book_verified": False,
            "active": True,
            "session_id": self.session_id,
            "status": self.status,
            "ruleset": self.ruleset,
            "seed": self.seed,
            "level_mode": self.level_mode,
            "preset_name": self.preset_name,
            "current_act": self.current_act,
            "current_level": self.current_level,
            "effective_apl": compute_effective_apl(self.current_level, self.party_size),
            "party_size": self.party_size,
            "current_node_id": self.current_node_id,
            "unlocked_node_ids": list(self.unlocked_node_ids),
            "clock_minutes": round(self.clock_minutes, 1),
            "gold": int(self.gold),
            "total_gold_earned": int(self.total_gold_earned),
            "total_gold_spent": int(self.total_gold_spent),
            "total_xp": int(self.total_xp),
            "wand_charges": int(self.wand_charges),
            "wand_charges_used": int(self.wand_charges_used),
            "potions_used": int(self.potions_used),
            "acts_cleared": int(self.acts_cleared),
            "nodes_cleared": int(self.nodes_cleared),
            "combats_won": int(self.combats_won),
            "combats_total": int(self.combats_total),
            "elites_cleared": int(self.elites_cleared),
            "campfire_rests": int(self.campfire_rests),
            "merchant_visits": int(self.merchant_visits),
            "cleared_all_acts": bool(self.cleared_all_acts),
            "tpk_node": self.tpk_node,
            "slot_fraction": round(_compute_slot_fraction(self.party_units, self.party_size), 3),
            "tactical_telemetry": {
                "maneuvers_landed": self.total_maneuvers_landed,
                "grapple_escapes": self.total_grapple_escapes,
                "dispels_landed": self.total_dispels_landed,
                "spring_attacks": self.total_spring_attacks,
                "traps_spotted": self.total_traps_spotted,
                "traps_triggered": self.total_traps_triggered,
                "buff_carryover_events": self.buff_carryover_events,
            },
            "party": party_cards,
            "acts": {str(a): self._serialize_act_map(a) for a in (1, 2, 3)},
            "merchant": self._serialize_merchant(),
            "last_combat_replay": self.last_combat_replay,
            "spotlight": self._build_spotlight_metrics(),
            "encounter_history": [asdict(e) for e in self.encounters],
            "last_message": self.last_message,
        }


__all__ = [
    "APEX_ACT_LEVELS",
    "RoguelikeSession",
]
