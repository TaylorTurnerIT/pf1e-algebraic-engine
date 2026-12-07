#!/usr/bin/env python3
"""Data contracts for the PF1e 3-Act Branching Multi-Fight Roguelike."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class NodeType(str, Enum):
    SKIRMISH = "skirmish"
    ELITE = "elite"
    TRAP_EVENT = "trap_event"
    MERCHANT = "merchant"
    CAMPFIRE = "campfire"
    BOSS = "boss"


ACT_DEFINITIONS: Tuple[Dict[str, Any], ...] = (
    {
        "act": 1,
        "title": "Act I: Borderlands & Sunken Crypts",
        "start_level": 4,
        "mid_level": 5,
        "boss_level": 6,
        "biome_tags": ("undead", "humanoid", "animal", "magical beast", "monstrous humanoid", "giant"),
        "cr_floor": 2.0,
        "cr_ceil": 8.0,
        "travel_minutes": 15.0,
        "base_gold_per_room": 1600,
    },
    {
        "act": 2,
        "title": "Act II: Underdark Vaults & Cursed Sanctum",
        "start_level": 7,
        "mid_level": 8,
        "boss_level": 9,
        "biome_tags": ("aberration", "outsider", "dragon", "construct", "monstrous humanoid", "undead", "ooze"),
        "cr_floor": 5.0,
        "cr_ceil": 11.5,
        "travel_minutes": 20.0,
        "base_gold_per_room": 3800,
    },
    {
        "act": 3,
        "title": "Act III: Planar Crucible & Apex Lair",
        "start_level": 10,
        "mid_level": 11,
        "boss_level": 12,
        "biome_tags": ("outsider", "dragon", "construct", "undead", "aberration", "magical beast"),
        "cr_floor": 8.0,
        "cr_ceil": 15.0,
        "travel_minutes": 25.0,
        "base_gold_per_room": 7500,
    },
)


@dataclass(frozen=True)
class PartyMemberConfig:
    """Declarative specification for one player character slot (3-8 players)."""
    slot_idx: int
    class_name: str
    tier: str = "optimized"             # "undertuned" | "standard" | "optimized" | "verified_carry"
    carry_archetype: str = ""           # "cave_ooze_druid" | "spring_heeled_reaper" | "valet_vivisectionist" | "metamagic_wizard"
    label: str = ""
    role: str = ""                      # "tank" | "frontliner" | "flanker" | "ranged" | "support" | "controller"


@dataclass(frozen=True)
class RunConfig:
    """Configuration for a complete 3-Act branching roguelike run."""
    preset_name: str = "balanced_4"
    ruleset: str = "paizo_1pp"          # "paizo_1pp" | "eitr_2021"
    route_policy: str = "balanced"      # "balanced" | "aggressive" | "cautious"
    enable_prestige: bool = True
    seed: int = 42
    max_rounds_per_fight: int = 16
    belief_mode_party: str = "realistic"
    belief_mode_enemy: str = "realistic"
    custom_members: Tuple[PartyMemberConfig, ...] = ()


@dataclass
class MapNode:
    """Single node inside an Act's Slay-the-Spire branching DAG."""
    node_id: str
    act: int
    layer: int
    lane: int
    node_type: NodeType
    next_ids: List[str] = field(default_factory=list)
    title: str = ""
    arena_template: str = "pillared_hall"
    cr_offset: float = 0.0
    visited: bool = False


@dataclass
class ActMap:
    """Branching DAG for one Act (layers 0..6, culminating in Act Boss)."""
    act: int
    title: str
    nodes: Dict[str, MapNode]
    start_node_id: str
    boss_node_id: str
    layers: List[List[str]]


@dataclass
class EncounterOutcome:
    """Detailed log & telemetry for one resolved node in a roguelike run."""
    act: int
    layer: int
    node_id: str
    node_type: str
    title: str
    party_level: int
    effective_apl: float
    encounter_cr: float
    arena_template: str
    enemies: List[str]
    won: bool
    rounds: int
    clock_minutes_after: float
    party_hp_pct_before: float
    party_hp_pct_after: float
    team0_alive: int
    team0_total: int
    collateral_kos: int
    traps_spotted: int = 0
    traps_triggered: int = 0
    gold_delta: int = 0
    xp_gained: int = 0
    loot_acquired: List[str] = field(default_factory=list)
    buffs_persisted_in: List[str] = field(default_factory=list)
    buffs_expired_after: List[str] = field(default_factory=list)
    maneuvers_landed: int = 0
    grapple_escapes: int = 0
    dispels_landed: int = 0
    spring_attacks: int = 0
    consumables_used: int = 0
    per_member_damage: Dict[str, int] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)


@dataclass
class RoguelikeRunReport:
    """Full structured result of one 3-Act multi-fight roguelike run."""
    original_book_verified: bool
    preset_name: str
    ruleset: str
    route_policy: str
    seed: int
    party_size: int
    party_profile: str                  # "balanced" | "role_balanced" | "role_skewed" | "standard" | "undertuned" | "disproportionate" | "all_verified" | "custom"
    member_labels: List[str]
    member_tiers: List[str]
    member_roles: List[str]
    role_pillars_covered: List[str]     # Subset of ["tank", "frontliner", "support", "controller"]
    role_balance_score: float           # 0.0..1.0 coverage of the 4 core PF1e tactical pillars
    cleared_all_acts: bool
    acts_cleared: int
    nodes_cleared: int
    combats_won: int
    combats_total: int
    final_level: int
    total_clock_minutes: float
    total_gold_earned: int
    total_gold_spent: int
    total_xp: int
    wand_charges_used: int
    potions_used: int
    campfire_rests: int
    merchant_visits: int
    elites_cleared: int
    tpk_node: Optional[str]
    # Party balance & spotlight metrics (especially critical for disproportionate teams!)
    member_total_damage: Dict[str, int]
    member_total_kills: Dict[str, int]
    member_total_healing: Dict[str, int]
    member_ko_counts: Dict[str, int]
    top1_damage_share: float
    top2_damage_share: float
    damage_gini: float
    total_collateral_kos: int
    carry_damage_share: float
    undertuned_ko_rate_per_fight: float
    # Refined enemy & tactical combat telemetry
    total_maneuvers_landed: int
    total_grapple_escapes: int
    total_dispels_landed: int
    total_spring_attacks: int
    total_traps_spotted: int
    total_traps_triggered: int
    buff_carryover_events: int
    encounters: List[EncounterOutcome] = field(default_factory=list)
