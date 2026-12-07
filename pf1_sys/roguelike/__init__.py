"""PF1e Multi-Fight Tactical Roguelike Engine (`pf1_sys/roguelike`).

Headless 3-Act branching dungeon roguelike built directly on the refined
`engine/sim.py` + `engine/tactical_ai.py` + `engine/belief.py` combat core,
supporting 3-8 player parties across balanced, undertuned, and disproportionate
(carry + undertuned) power distributions under Paizo 1PP and EitR 2021.
"""
from pf1_sys.roguelike.models import (
    ACT_DEFINITIONS,
    ActMap,
    EncounterOutcome,
    MapNode,
    NodeType,
    PartyMemberConfig,
    RoguelikeRunReport,
    RunConfig,
)
from pf1_sys.roguelike.party_factory import (
    PARTY_PRESETS,
    VERIFIED_CARRY_ARCHETYPES,
    build_party_for_level,
    parse_custom_party_spec,
)

__all__ = [
    "ACT_DEFINITIONS",
    "ActMap",
    "EncounterOutcome",
    "MapNode",
    "NodeType",
    "PARTY_PRESETS",
    "PartyMemberConfig",
    "RoguelikeRunReport",
    "RunConfig",
    "VERIFIED_CARRY_ARCHETYPES",
    "build_party_for_level",
    "parse_custom_party_spec",
]
