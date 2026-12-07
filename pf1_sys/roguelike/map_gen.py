#!/usr/bin/env python3
"""Slay-the-Spire Style Branching DAG Generator & Route Policies for 3-Act Roguelike."""
from __future__ import annotations

from typing import Dict, List, Sequence

import numpy as np

from pf1_sys.roguelike.models import ACT_DEFINITIONS, ActMap, MapNode, NodeType

ARENA_TEMPLATES: Tuple[str, ...] = (
    "pillared_hall",
    "chokepoint_bridge",
    "flanking_courtyard",
    "asymmetric_lair",
    "ruined_sanctum",
    "open_sky_arena",
)


def generate_act_map(act_num: int, rng: np.random.Generator) -> ActMap:
    """Generate a 7-layer branching Slay-the-Spire DAG for Act 1, 2, or 3.

    Layout:
      - Layer 0: Entry Skirmish (1 node)
      - Layer 1: 3 branching lanes (Skirmish / Skirmish / Trap Event)
      - Layer 2: 3 branching lanes (Elite / Skirmish / Merchant)
      - Layer 3: 3 branching lanes (Trap Event / Campfire / Elite)
      - Layer 4: 3 branching lanes (Skirmish / Elite / Merchant)
      - Layer 5: 2 pre-boss preparation lanes (Campfire Rest vs Merchant Outfitter)
      - Layer 6: Act Boss (1 node)
    """
    act_meta = ACT_DEFINITIONS[max(0, min(len(ACT_DEFINITIONS) - 1, act_num - 1))]
    nodes: Dict[str, MapNode] = {}
    layers: List[List[str]] = []

    def _add(layer: int, lane: int, ntype: NodeType, title: str, cr_off: float = 0.0) -> str:
        nid = f"a{act_num}_L{layer}_{lane}"
        arena = str(ARENA_TEMPLATES[int(rng.integers(0, len(ARENA_TEMPLATES)))])
        if ntype == NodeType.BOSS:
            arena = "open_sky_arena" if act_num >= 2 else "ruined_sanctum"
        nodes[nid] = MapNode(
            node_id=nid,
            act=act_num,
            layer=layer,
            lane=lane,
            node_type=ntype,
            title=title,
            arena_template=arena,
            cr_offset=cr_off,
        )
        return nid

    # Layer 0: Entry Skirmish
    l0 = [_add(0, 1, NodeType.SKIRMISH, f"Act {act_num} Entry Vanguard", cr_off=-0.5)]
    layers.append(l0)

    # Layer 1: 3 lanes (shuffled)
    l1_specs = [
        (NodeType.SKIRMISH, "Patrol Skirmish", 0.0),
        (NodeType.TRAP_EVENT, "Trapped Vault & Guardians", -0.5),
        (NodeType.SKIRMISH, "Ambush Corridor", 0.5),
    ]
    perm1 = rng.permutation(len(l1_specs))
    l1 = [_add(1, lane, *l1_specs[int(perm1[lane])]) for lane in range(3)]
    layers.append(l1)

    # Layer 2: 3 lanes (Elite, Merchant, Skirmish)
    l2_specs = [
        (NodeType.ELITE, "Templated Elite Squad", 1.5),
        (NodeType.MERCHANT, "Dungeon Quartermaster", 0.0),
        (NodeType.SKIRMISH, "Guardhouse Clash", 0.5),
    ]
    perm2 = rng.permutation(len(l2_specs))
    l2 = [_add(2, lane, *l2_specs[int(perm2[lane])]) for lane in range(3)]
    layers.append(l2)

    # Layer 3: 3 lanes (Campfire, Trap Event, Elite)
    l3_specs = [
        (NodeType.CAMPFIRE, "Sanctified Campfire", 0.0),
        (NodeType.TRAP_EVENT, "Haunted Reliquary", 0.0),
        (NodeType.ELITE, "Champion Warband", 1.5),
    ]
    perm3 = rng.permutation(len(l3_specs))
    l3 = [_add(3, lane, *l3_specs[int(perm3[lane])]) for lane in range(3)]
    layers.append(l3)

    # Layer 4: 3 lanes (Skirmish, Elite, Merchant)
    l4_specs = [
        (NodeType.SKIRMISH, "Inner Sanctum Guard", 1.0),
        (NodeType.ELITE, "Apex Enforcer Pack", 2.0),
        (NodeType.MERCHANT, "Planar Peddler", 0.0),
    ]
    perm4 = rng.permutation(len(l4_specs))
    l4 = [_add(4, lane, *l4_specs[int(perm4[lane])]) for lane in range(3)]
    layers.append(l4)

    # Layer 5: 2 pre-boss lanes (Campfire vs Merchant)
    l5 = [
        _add(5, 0, NodeType.CAMPFIRE, "Pre-Boss Campfire Rest", 0.0),
        _add(5, 2, NodeType.MERCHANT, "Pre-Boss War Merchant", 0.0),
    ]
    layers.append(l5)

    # Layer 6: Act Boss
    l6 = [_add(6, 1, NodeType.BOSS, f"Act {act_num} Boss Sanctum", cr_off=2.0 + 0.5 * (act_num - 1))]
    layers.append(l6)

    # Wire branching edges (every node has 1-2 forward choices; every node is reachable!)
    nodes[l0[0]].next_ids = list(l1)
    for l_idx in (1, 2, 3):
        cur = layers[l_idx]
        nxt = layers[l_idx + 1]
        for lane in range(3):
            # Connect to own lane + 1 adjacent lane for genuine Slay-the-Spire branching
            targets = [nxt[lane]]
            if lane == 0:
                targets.append(nxt[1])
            elif lane == 2:
                targets.append(nxt[1])
            else:
                targets.append(nxt[0 if int(rng.integers(0, 2)) == 0 else 2])
            nodes[cur[lane]].next_ids = targets

    # Layer 4 -> Layer 5 (Campfire or Merchant)
    nodes[l4[0]].next_ids = [l5[0], l5[1]]
    nodes[l4[1]].next_ids = [l5[0], l5[1]]
    nodes[l4[2]].next_ids = [l5[0], l5[1]]

    # Layer 5 -> Boss
    nodes[l5[0]].next_ids = [l6[0]]
    nodes[l5[1]].next_ids = [l6[0]]

    return ActMap(
        act=act_num,
        title=act_meta["title"],
        nodes=nodes,
        start_node_id=l0[0],
        boss_node_id=l6[0],
        layers=layers,
    )


def choose_next_node(
    act_map: ActMap,
    current_node: MapNode,
    *,
    policy: str,
    party_hp_pct: float,
    slot_frac: float,
    gold: int,
    wand_charges: int,
    rng: np.random.Generator,
) -> MapNode:
    """Choose the next branching node according to `balanced`, `aggressive`, or `cautious` policy."""
    cands = [act_map.nodes[nid] for nid in current_node.next_ids]
    if len(cands) == 1:
        return cands[0]

    pol = (policy or "balanced").strip().lower()
    scored: List[tuple] = []
    for n in cands:
        nt = n.node_type
        sc = 0.0
        if pol == "aggressive":
            if nt == NodeType.ELITE:
                sc = 10.0 if party_hp_pct >= 0.45 else 2.0
            elif nt == NodeType.SKIRMISH:
                sc = 6.0
            elif nt == NodeType.TRAP_EVENT:
                sc = 5.0
            elif nt == NodeType.MERCHANT:
                sc = 7.0 if gold >= 1500 else 2.5
            elif nt == NodeType.CAMPFIRE:
                sc = 9.0 if (party_hp_pct < 0.50 or slot_frac < 0.30) else 1.5
        elif pol == "cautious":
            if nt == NodeType.CAMPFIRE:
                sc = 12.0 if (party_hp_pct < 0.85 or slot_frac < 0.70) else 6.0
            elif nt == NodeType.MERCHANT:
                sc = 9.5 if (gold >= 800 or wand_charges < 15) else 5.0
            elif nt == NodeType.TRAP_EVENT:
                sc = 6.5
            elif nt == NodeType.SKIRMISH:
                sc = 5.5
            elif nt == NodeType.ELITE:
                sc = 1.0
        else:  # balanced (adaptive)
            if nt == NodeType.CAMPFIRE:
                sc = 13.0 if (party_hp_pct < 0.62 or slot_frac < 0.42) else 3.5
            elif nt == NodeType.MERCHANT:
                sc = 10.0 if (gold >= 2000 or wand_charges < 12) else 4.0
            elif nt == NodeType.ELITE:
                sc = 8.5 if (party_hp_pct >= 0.72 and slot_frac >= 0.50) else 2.0
            elif nt == NodeType.TRAP_EVENT:
                sc = 6.0
            elif nt == NodeType.SKIRMISH:
                sc = 5.5
        # Small deterministic tie-break jitter
        sc += float(rng.uniform(0.0, 0.35))
        scored.append((sc, n))

    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]
