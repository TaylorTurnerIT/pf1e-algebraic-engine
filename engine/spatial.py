#!/usr/bin/env python3
"""
Spatial Geometry, Multi-Square Footprints, 3D Altitude, LoS/Cover/Concealment,
Dijkstra Pathfinding with Path-Level AoOs, Full-Grid Zero-FF Templates,
and Incremental Dirty-Tile Threat Grid for PF1e Tactical Engine v2.
"""
from __future__ import annotations

import heapq
import math
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

import numpy as np

from engine.types import AoESpec, TerrainSpec, TileModifier, UnitV2


# ============================================================================
# 1. BattleMap (Static Walls, Dynamic Terrain Modifiers, Objective Tiles)
# ============================================================================

class BattleMap:
    def __init__(
        self,
        width: int = 10,
        height: int = 10,
        walls: Optional[Set[Tuple[int, int]]] = None,
        objectives: Optional[Dict[Tuple[int, int], float]] = None,
    ):
        self.width: int = width
        self.height: int = height
        self.walls: Set[Tuple[int, int]] = set(walls) if walls else set()
        self.modifiers: Dict[Tuple[int, int], TileModifier] = {}
        self.objectives: Dict[Tuple[int, int], float] = dict(objectives) if objectives else {}

    def in_bounds(self, x: int, y: int, footprint: int = 1) -> bool:
        return 0 <= x and 0 <= y and (x + footprint) <= self.width and (y + footprint) <= self.height

    def is_blocked(self, x: int, y: int) -> bool:
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return True
        if (x, y) in self.walls:
            return True
        mod = self.modifiers.get((x, y))
        return bool(mod and mod.blocks_move)

    def footprint_blocked(self, x: int, y: int, footprint: int = 1) -> bool:
        if not self.in_bounds(x, y, footprint):
            return True
        for dx in range(footprint):
            for dy in range(footprint):
                if self.is_blocked(x + dx, y + dy):
                    return True
        return False

    def blocks_los_tile(self, x: int, y: int) -> bool:
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return True
        if (x, y) in self.walls:
            return True
        mod = self.modifiers.get((x, y))
        return bool(mod and mod.blocks_los)

    def tile_move_cost(self, x: int, y: int) -> int:
        mod = self.modifiers.get((x, y))
        return 2 if (mod and mod.difficult) else 1

    def footprint_move_cost(self, x: int, y: int, footprint: int = 1) -> int:
        c = 1
        for dx in range(footprint):
            for dy in range(footprint):
                tc = self.tile_move_cost(x + dx, y + dy)
                if tc > c:
                    c = tc
        return c

    def tile_concealment(self, x: int, y: int) -> float:
        mod = self.modifiers.get((x, y))
        return mod.concealment if mod else 0.0

    def add_modifier(self, tiles: Iterable[Tuple[int, int]], mod: TileModifier) -> None:
        for (tx, ty) in tiles:
            if 0 <= tx < self.width and 0 <= ty < self.height and (tx, ty) not in self.walls:
                self.modifiers[(tx, ty)] = TileModifier(
                    kind=mod.kind,
                    difficult=mod.difficult,
                    concealment=mod.concealment,
                    blocks_move=mod.blocks_move,
                    blocks_los=mod.blocks_los,
                    turns_left=mod.turns_left,
                    owner_team=mod.owner_team,
                )

    def tick_modifiers(self) -> None:
        expired = []
        for pos, mod in self.modifiers.items():
            mod.turns_left -= 1
            if mod.turns_left <= 0:
                expired.append(pos)
        for pos in expired:
            del self.modifiers[pos]

    def copy(self) -> "BattleMap":
        nm = BattleMap(self.width, self.height, self.walls, self.objectives)
        nm.modifiers = {
            pos: TileModifier(
                kind=m.kind,
                difficult=m.difficult,
                concealment=m.concealment,
                blocks_move=m.blocks_move,
                blocks_los=m.blocks_los,
                turns_left=m.turns_left,
                owner_team=m.owner_team,
            )
            for pos, m in self.modifiers.items()
        }
        return nm


# ============================================================================
# 2. Multi-Square Footprints, 3D Distance, LoS, Cover, Concealment & Flanking
# ============================================================================

def footprint_dist_2d(ax: int, ay: int, afp: int, bx: int, by: int, bfp: int) -> int:
    """Exact PF1e edge-to-edge Chebyshev distance in 5-ft squares (0 overlap, 1 adjacent)."""
    dx = max(0, bx - (ax + afp - 1), ax - (bx + bfp - 1))
    dy = max(0, by - (ay + afp - 1), ay - (by + bfp - 1))
    return max(dx, dy)


def unit_dist_2d(
    a: UnitV2,
    b: UnitV2,
    ax: Optional[int] = None,
    ay: Optional[int] = None,
    bx: Optional[int] = None,
    by: Optional[int] = None,
) -> int:
    x1 = a.x if ax is None else ax
    y1 = a.y if ay is None else ay
    x2 = b.x if bx is None else bx
    y2 = b.y if by is None else by
    return footprint_dist_2d(x1, y1, a.spec.footprint, x2, y2, b.spec.footprint)


def unit_dist_3d(
    a: UnitV2,
    b: UnitV2,
    ax: Optional[int] = None,
    ay: Optional[int] = None,
    az: Optional[int] = None,
    bx: Optional[int] = None,
    by: Optional[int] = None,
    bz: Optional[int] = None,
) -> int:
    d2 = unit_dist_2d(a, b, ax=ax, ay=ay, bx=bx, by=by)
    z1 = a.z if az is None else az
    z2 = b.z if bz is None else bz
    return max(d2, abs(z1 - z2))


def _bresenham_cells(x0: int, y0: int, x1: int, y1: int) -> List[Tuple[int, int]]:
    cells: List[Tuple[int, int]] = []
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    cx, cy = x0, y0
    while True:
        cells.append((cx, cy))
        if cx == x1 and cy == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            cx += sx
        if e2 < dx:
            err += dx
            cy += sy
    return cells


def has_los(
    bmap: BattleMap,
    ax: int,
    ay: int,
    afp: int,
    bx: int,
    by: int,
    bfp: int,
) -> bool:
    """Line-of-sight between two footprints using center-to-center Bresenham ray."""
    if not bmap.walls and not bmap.modifiers:
        return True
    x0 = ax + afp // 2
    y0 = ay + afp // 2
    x1 = bx + bfp // 2
    y1 = by + bfp // 2
    cells = _bresenham_cells(x0, y0, x1, y1)
    if len(cells) <= 2:
        return True
    for cx, cy in cells[1:-1]:
        if ax <= cx < ax + afp and ay <= cy < ay + afp:
            continue
        if bx <= cx < bx + bfp and by <= cy < by + bfp:
            continue
        if bmap.blocks_los_tile(cx, cy):
            return False
    return True


def has_cover(
    bmap: BattleMap,
    ax: int,
    ay: int,
    afp: int,
    bx: int,
    by: int,
    bfp: int,
    units: List[UnitV2],
    ignore_uids: Optional[Set[int]] = None,
) -> bool:
    """Soft cover (+4 AC vs ranged) from intervening creatures or wall corners at range >= 2."""
    if footprint_dist_2d(ax, ay, afp, bx, by, bfp) < 2:
        return False
    x0 = ax + afp // 2
    y0 = ay + afp // 2
    x1 = bx + bfp // 2
    y1 = by + bfp // 2
    cells = _bresenham_cells(x0, y0, x1, y1)
    if len(cells) <= 2:
        return False
    ign = ignore_uids or set()
    mid_cells = []
    for cx, cy in cells[1:-1]:
        if ax <= cx < ax + afp and ay <= cy < ay + afp:
            continue
        if bx <= cx < bx + bfp and by <= cy < by + bfp:
            continue
        if bmap.is_blocked(cx, cy):
            return True
        mid_cells.append((cx, cy))
    if not mid_cells:
        return False
    mid_set = set(mid_cells)
    for u in units:
        if not u.alive or u.uid in ign or u.z > 0:
            continue
        fp = u.spec.footprint
        for dx in range(fp):
            for dy in range(fp):
                if (u.x + dx, u.y + dy) in mid_set:
                    return True
    return False


def total_concealment(bmap: BattleMap, attacker: UnitV2, target: UnitV2) -> float:
    """Combines active buff concealment (Blur/Invisibility) and Obscuring Mist rules."""
    best = target.buff_concealment()
    if bmap.modifiers:
        d2 = unit_dist_2d(attacker, target)
        # Check target footprint and attacker footprint for mist/concealment
        mist_hit = False
        for tx, ty in target.footprint_tiles():
            c = bmap.tile_concealment(tx, ty)
            if c > 0:
                mist_hit = True
                eff = 0.20 if d2 <= 1 else c
                if eff > best:
                    best = eff
        if not mist_hit:
            for tx, ty in attacker.footprint_tiles():
                c = bmap.tile_concealment(tx, ty)
                if c > 0:
                    eff = 0.20 if d2 <= 1 else c
                    if eff > best:
                        best = eff
        if not mist_hit and d2 >= 2:
            x0 = attacker.x + attacker.spec.footprint // 2
            y0 = attacker.y + attacker.spec.footprint // 2
            x1 = target.x + target.spec.footprint // 2
            y1 = target.y + target.spec.footprint // 2
            for cx, cy in _bresenham_cells(x0, y0, x1, y1)[1:-1]:
                c = bmap.tile_concealment(cx, cy)
                if c > best:
                    best = c
    return min(0.50, best)


_REACH_WEAPON_TOKENS = (
    "guisarme", "glaive", "longspear", "ranseur", "bardiche", "fauchard",
    "lucerne", "bec de corbin", "horsechopper", "naginata", "awl pike",
    "spetum", "lance", "bill", "reach", "pike", "polearm",
)


def _effective_min_reach_sq(spec: object) -> int:
    """Minimum melee reach in 5-ft squares (2 for Medium reach weapons lacking adjacent backup)."""
    explicit = getattr(spec, "min_reach_sq", None)
    if explicit is not None:
        return max(1, int(explicit))
    reach_sq = max(1, int(getattr(spec, "reach_sq", 1)))
    fp = max(1, int(getattr(spec, "footprint", 1)))
    tags = {str(t).lower() for t in (getattr(spec, "tags", ()) or ())}
    if "adjacent_threat" in tags or "natural_reach" in tags or "armor_spikes" in tags:
        return 1
    if fp == 1 and reach_sq >= 2:
        melee_single = getattr(spec, "melee_single", None)
        melee_full = tuple(getattr(spec, "melee_full", ()) or ())
        all_melee = ([melee_single] if melee_single is not None else []) + list(melee_full)
        has_reach_weapon = any(
            any(tok in str(getattr(a, "name", "")).lower() for tok in _REACH_WEAPON_TOKENS)
            and getattr(a, "attack_kind", "manufactured") != "natural"
            for a in all_melee
        )
        has_adjacent_backup = any(
            not any(tok in str(getattr(a, "name", "")).lower() for tok in _REACH_WEAPON_TOKENS)
            for a in all_melee
        )
        if has_reach_weapon and not has_adjacent_backup:
            return 2
    return 1


def pf1_within_reach(dx: int, dy: int, reach_sq: int, min_reach_sq: int = 1) -> bool:
    """Exact PF1e CRB p. 193 1-2-1-2 diagonal reach check (with 10-ft 2-diagonal exception)."""
    cheb = max(dx, dy)
    if min_reach_sq > 1 and cheb < min_reach_sq:
        return False
    if reach_sq == 2 and dx == 2 and dy == 2:
        return True
    pf1_d = cheb + (min(dx, dy) // 2)
    return pf1_d <= reach_sq


def can_melee_reach(
    attacker: UnitV2,
    target: UnitV2,
    bmap: BattleMap,
    ax: Optional[int] = None,
    ay: Optional[int] = None,
    az: Optional[int] = None,
) -> bool:
    if attacker.spec.melee_single is None:
        return False
    reach = max(1, attacker.spec.reach_sq)
    min_reach = _effective_min_reach_sq(attacker.spec)
    x1 = attacker.x if ax is None else ax
    y1 = attacker.y if ay is None else ay
    z1 = attacker.z if az is None else az
    dx = max(0, target.x - (x1 + attacker.spec.footprint - 1), x1 - (target.x + target.spec.footprint - 1))
    dy = max(0, target.y - (y1 + attacker.spec.footprint - 1), y1 - (target.y + target.spec.footprint - 1))
    dz = abs(z1 - target.z)
    if dz > reach:
        return False
    if dz == 0:
        if not pf1_within_reach(dx, dy, reach, min_reach):
            return False
    else:
        if min_reach > 1 and max(dx, dy, dz) < min_reach:
            return False
        if not pf1_within_reach(dx, dy, reach, 1):
            return False
    return has_los(bmap, x1, y1, attacker.spec.footprint, target.x, target.y, target.spec.footprint)


def _opposite_side(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    tx: float,
    ty: float,
) -> bool:
    v1x, v1y = ax - tx, ay - ty
    v2x, v2y = bx - tx, by - ty
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 < 1e-6 or n2 < 1e-6:
        return False
    return (v1x * v2x + v1y * v2y) / (n1 * n2) <= -0.35


def is_flanking_v2(
    attacker: UnitV2,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    ax: Optional[int] = None,
    ay: Optional[int] = None,
    az: Optional[int] = None,
) -> bool:
    """Multi-square 3D PF1e flanking check."""
    if attacker.spec.melee_single is None or attacker.grappled_turns > 0:
        return False
    if not can_melee_reach(attacker, target, bmap, ax=ax, ay=ay, az=az):
        return False
    x1 = attacker.x if ax is None else ax
    y1 = attacker.y if ay is None else ay
    acx = x1 + 0.5 * attacker.spec.footprint
    acy = y1 + 0.5 * attacker.spec.footprint
    tcx = target.x + 0.5 * target.spec.footprint
    tcy = target.y + 0.5 * target.spec.footprint

    for ally in units:
        if (
            not ally.alive
            or ally.team != attacker.team
            or ally.uid == attacker.uid
            or ally.spec.melee_single is None
            or ally.debuff_turns > 0
            or ally.grappled_turns > 0
        ):
            continue
        if not can_melee_reach(ally, target, bmap):
            continue
        bcx = ally.x + 0.5 * ally.spec.footprint
        bcy = ally.y + 0.5 * ally.spec.footprint
        if _opposite_side(acx, acy, bcx, bcy, tcx, tcy):
            return True
    return False


def has_open_opposite_lane(
    attacker: UnitV2,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    ax: Optional[int] = None,
    ay: Optional[int] = None,
) -> bool:
    """True if at least one passable, unoccupied 1x1 square opposite `attacker` across `target` exists."""
    x1 = attacker.x if ax is None else ax
    y1 = attacker.y if ay is None else ay
    acx = x1 + 0.5 * attacker.spec.footprint
    acy = y1 + 0.5 * attacker.spec.footprint
    tfp = target.spec.footprint
    tcx = target.x + 0.5 * tfp
    tcy = target.y + 0.5 * tfp

    occ: Set[Tuple[int, int]] = set()
    for u in units:
        if u.alive and u.uid != attacker.uid and u.z == target.z:
            for tile in u.footprint_tiles():
                occ.add(tile)
    for dx in range(attacker.spec.footprint):
        for dy in range(attacker.spec.footprint):
            occ.add((x1 + dx, y1 + dy))

    for cx in range(target.x - 1, target.x + tfp + 1):
        for cy in range(target.y - 1, target.y + tfp + 1):
            if not bmap.in_bounds(cx, cy, 1):
                continue
            if footprint_dist_2d(cx, cy, 1, target.x, target.y, tfp) != 1:
                continue
            if bmap.is_blocked(cx, cy) or (cx, cy) in occ:
                continue
            if _opposite_side(acx, acy, cx + 0.5, cy + 0.5, tcx, tcy):
                return True
    return False


# ============================================================================
# 3. Incremental Dirty-Tile Threat & Occupancy Grid (DBSP/Salsa Style)
# ============================================================================

class IncrementalThreatGrid:
    """
    O(local) dirty-tile cache for melee threat zones and unit occupancy.
    Moving or killing one token updates only its old and new reach bounding boxes.
    """

    def __init__(self, bmap: BattleMap, units: List[UnitV2]):
        self.bmap: BattleMap = bmap
        self.unit_threat: Dict[int, Set[Tuple[int, int]]] = {}
        self.unit_team: Dict[int, int] = {}
        self.unit_z: Dict[int, int] = {}
        self.unit_reach: Dict[int, int] = {}
        self.unit_aoo_ready: Dict[int, bool] = {}
        self.unit_occ: Dict[int, Set[Tuple[int, int]]] = {}
        self.team_threat: Dict[int, Dict[Tuple[int, int], Set[int]]] = {0: {}, 1: {}}
        self.occ_map: Dict[Tuple[int, int], int] = {}
        self.air_occ_map: Dict[Tuple[int, int, int], int] = {}

        for u in units:
            self.update_unit(u)

    def _compute_threat_tiles(self, u: UnitV2) -> Set[Tuple[int, int]]:
        if not u.alive or u.spec.melee_single is None or u.grappled_turns > 0:
            return set()
        r = max(1, u.spec.reach_sq)
        min_r = _effective_min_reach_sq(u.spec)
        if u.z > r:
            return set()
        fp = u.spec.footprint
        own_tiles = {(u.x + dx, u.y + dy) for dx in range(fp) for dy in range(fp)}
        x_lo = max(0, u.x - r)
        x_hi = min(self.bmap.width - 1, u.x + fp - 1 + r)
        y_lo = max(0, u.y - r)
        y_hi = min(self.bmap.height - 1, u.y + fp - 1 + r)
        has_walls = bool(self.bmap.walls or self.bmap.modifiers)
        tiles: Set[Tuple[int, int]] = set()
        for tx in range(x_lo, x_hi + 1):
            for ty in range(y_lo, y_hi + 1):
                if (tx, ty) in own_tiles:
                    continue
                dx = max(0, tx - (u.x + fp - 1), u.x - tx)
                dy = max(0, ty - (u.y + fp - 1), u.y - ty)
                if not pf1_within_reach(dx, dy, r, min_r):
                    continue
                if has_walls and self.bmap.is_blocked(tx, ty):
                    continue
                if has_walls and not has_los(self.bmap, u.x, u.y, fp, tx, ty, 1):
                    continue
                tiles.add((tx, ty))
        return tiles

    def remove_unit(self, uid: int) -> None:
        old_team = self.unit_team.get(uid)
        old_tiles = self.unit_threat.pop(uid, None)
        if old_tiles is not None and old_team is not None:
            tmap = self.team_threat[old_team]
            for pos in old_tiles:
                s = tmap.get(pos)
                if s is not None:
                    s.discard(uid)
                    if not s:
                        del tmap[pos]
        old_occ = self.unit_occ.pop(uid, None)
        old_z = self.unit_z.get(uid, 0)
        if old_occ is not None:
            if old_z == 0:
                for pos in old_occ:
                    if self.occ_map.get(pos) == uid:
                        del self.occ_map[pos]
            else:
                for pos in old_occ:
                    key = (pos[0], pos[1], old_z)
                    if self.air_occ_map.get(key) == uid:
                        del self.air_occ_map[key]
        self.unit_team.pop(uid, None)
        self.unit_z.pop(uid, None)
        self.unit_reach.pop(uid, None)
        self.unit_aoo_ready.pop(uid, None)

    def update_unit(self, u: UnitV2) -> None:
        self.remove_unit(u.uid)
        if not u.alive:
            return
        self.unit_team[u.uid] = u.team
        self.unit_z[u.uid] = u.z
        self.unit_reach[u.uid] = max(1, u.spec.reach_sq)
        self.unit_aoo_ready[u.uid] = u.aoo_left > 0

        occ_tiles = set(u.footprint_tiles())
        self.unit_occ[u.uid] = occ_tiles
        if u.z == 0:
            for pos in occ_tiles:
                self.occ_map[pos] = u.uid
        else:
            for pos in occ_tiles:
                self.air_occ_map[(pos[0], pos[1], u.z)] = u.uid

        new_tiles = self._compute_threat_tiles(u)
        self.unit_threat[u.uid] = new_tiles
        tmap = self.team_threat[u.team]
        for pos in new_tiles:
            s = tmap.get(pos)
            if s is None:
                tmap[pos] = {u.uid}
            else:
                s.add(u.uid)

    def threateners_at(
        self,
        enemy_team: int,
        x: int,
        y: int,
        footprint: int = 1,
        z: int = 0,
        require_aoo_ready: bool = False,
    ) -> Set[int]:
        tmap = self.team_threat[enemy_team]
        found: Set[int] = set()
        if footprint == 1:
            s = tmap.get((x, y))
            if s:
                found.update(s)
        else:
            for dx in range(footprint):
                for dy in range(footprint):
                    s = tmap.get((x + dx, y + dy))
                    if s:
                        found.update(s)
        if not found:
            return found
        if z == 0 and not require_aoo_ready:
            return found
        filtered: Set[int] = set()
        for uid in found:
            if require_aoo_ready and not self.unit_aoo_ready.get(uid, False):
                continue
            if abs(self.unit_z.get(uid, 0) - z) <= self.unit_reach.get(uid, 1):
                filtered.add(uid)
        return filtered

    def is_threatened(
        self,
        enemy_team: int,
        x: int,
        y: int,
        footprint: int = 1,
        z: int = 0,
        require_aoo_ready: bool = False,
    ) -> bool:
        return bool(self.threateners_at(enemy_team, x, y, footprint, z, require_aoo_ready))

    def copy(self) -> "IncrementalThreatGrid":
        ng = IncrementalThreatGrid.__new__(IncrementalThreatGrid)
        ng.bmap = self.bmap
        ng.unit_threat = {uid: set(ts) for uid, ts in self.unit_threat.items()}
        ng.unit_team = dict(self.unit_team)
        ng.unit_z = dict(self.unit_z)
        ng.unit_reach = dict(self.unit_reach)
        ng.unit_aoo_ready = dict(self.unit_aoo_ready)
        ng.unit_occ = {uid: set(ts) for uid, ts in self.unit_occ.items()}
        ng.team_threat = {
            t: {pos: set(uids) for pos, uids in tmap.items()}
            for t, tmap in self.team_threat.items()
        }
        ng.occ_map = dict(self.occ_map)
        ng.air_occ_map = dict(self.air_occ_map)
        return ng


def brute_force_threat_map(
    bmap: BattleMap,
    units: List[UnitV2],
) -> Dict[int, Dict[Tuple[int, int], Set[int]]]:
    """Reference brute-force threat computation for exact incremental parity verification."""
    out: Dict[int, Dict[Tuple[int, int], Set[int]]] = {0: {}, 1: {}}
    for u in units:
        if not u.alive or u.spec.melee_single is None or u.grappled_turns > 0:
            continue
        r = max(1, u.spec.reach_sq)
        min_r = _effective_min_reach_sq(u.spec)
        if u.z > r:
            continue
        fp = u.spec.footprint
        own = set(u.footprint_tiles())
        tmap = out[u.team]
        for tx in range(bmap.width):
            for ty in range(bmap.height):
                if (tx, ty) in own or bmap.is_blocked(tx, ty):
                    continue
                dx = max(0, tx - (u.x + fp - 1), u.x - tx)
                dy = max(0, ty - (u.y + fp - 1), u.y - ty)
                if pf1_within_reach(dx, dy, r, min_r) and has_los(bmap, u.x, u.y, fp, tx, ty, 1):
                    tmap.setdefault((tx, ty), set()).add(u.uid)
    return out


# ============================================================================
# 4. Dijkstra Pathfinding with Path-Level AoOs & Multi-Square Footprints
# ============================================================================

_DIRS8 = (
    (-1, -1), (0, -1), (1, -1),
    (-1, 0),           (1, 0),
    (-1, 1),  (0, 1),  (1, 1),
)


def dijkstra_move_map(
    unit: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    threat_grid: Optional[IncrementalThreatGrid] = None,
    max_cost: Optional[int] = None,
    dest_z: int = 0,
) -> Dict[Tuple[int, int], Tuple[int, int]]:
    """
    Computes all valid destination anchor tiles `(x, y) -> (move_cost, path_aoos)`
    within `max_cost`, routing around enemy reach by minimizing `(path_aoos, move_cost)`.
    """
    conds = getattr(unit, "conditions", None)
    immobilized = unit.grappled_turns > 0 or (
        conds is not None and (conds.grapple_level() in ("grappled", "pinned") or not conds.can_act())
    )
    if immobilized:
        budget = 0
    elif max_cost is not None:
        budget = max_cost
    elif dest_z > 0:
        budget = min(unit.spec.fly_sq, 12)
    else:
        # Use land speed on ground (or fly speed if creature only flies like Will-o'-Wisp), capped for huge flyers
        spd = unit.spec.land_sq if unit.spec.land_sq > 0 else unit.spec.fly_sq
        budget = min(spd, 14)

    if not immobilized and budget > 0 and max_cost is None and conds is not None:
        smult = float(conds.speed_multiplier())
        if smult < 1.0:
            budget = max(1, int(budget * smult))

    z_delta = abs(dest_z - unit.z)
    if z_delta > budget:
        return {}
    if dest_z > 0 and unit.spec.fly_sq <= 0:
        return {}

    fp = unit.spec.footprint
    max_x = bmap.width - fp
    max_y = bmap.height - fp
    enemy_team = 1 - unit.team
    flying = (dest_z > 0) or (unit.z > 0 and unit.spec.fly_sq > 0) or (unit.spec.land_sq == 0 and unit.spec.fly_sq > 0)
    tg = threat_grid if threat_grid is not None else IncrementalThreatGrid(bmap, units)

    # Precompute flat blocked & difficult tile sets once (zero repeated method overhead)
    blocked_tiles: Set[Tuple[int, int]] = set(bmap.walls) if not flying else set()
    diff_tiles: Set[Tuple[int, int]] = set()
    if not flying and bmap.modifiers:
        for pos, mod in bmap.modifiers.items():
            if mod.blocks_move:
                blocked_tiles.add(pos)
            if mod.difficult:
                diff_tiles.add(pos)

    enemy_occ: Set[Tuple[int, int]] = set()
    all_occ: Set[Tuple[int, int]] = set()
    for u in units:
        if not u.alive or u.uid == unit.uid:
            continue
        if u.z == dest_z:
            for tile in u.footprint_tiles():
                all_occ.add(tile)
                if u.team != unit.team:
                    enemy_occ.add(tile)
        elif not flying and u.z == 0 and u.team != unit.team:
            for tile in u.footprint_tiles():
                enemy_occ.add(tile)

    no_transit = blocked_tiles | enemy_occ
    has_diff = bool(diff_tiles)

    # Precompute enemy threat map lookup for fast leaving_aoos
    tmap = tg.team_threat[enemy_team]
    has_threats = bool(tmap)
    unit_aoo_ready = tg.unit_aoo_ready
    unit_z_map = tg.unit_z
    unit_reach_map = tg.unit_reach

    if fp == 1:
        def can_transit(ax: int, ay: int) -> bool:
            return 0 <= ax <= max_x and 0 <= ay <= max_y and (ax, ay) not in no_transit

        def can_stop(ax: int, ay: int) -> bool:
            return (ax, ay) not in all_occ

        def step_cost(ax: int, ay: int) -> int:
            return 2 if (has_diff and (ax, ay) in diff_tiles) else 1
    else:
        def can_transit(ax: int, ay: int) -> bool:
            if ax < 0 or ay < 0 or ax > max_x or ay > max_y:
                return False
            for dx in range(fp):
                for dy in range(fp):
                    if (ax + dx, ay + dy) in no_transit:
                        return False
            return True

        def can_stop(ax: int, ay: int) -> bool:
            for dx in range(fp):
                for dy in range(fp):
                    if (ax + dx, ay + dy) in all_occ:
                        return False
            return True

        def step_cost(ax: int, ay: int) -> int:
            if not has_diff:
                return 1
            for dx in range(fp):
                for dy in range(fp):
                    if (ax + dx, ay + dy) in diff_tiles:
                        return 2
            return 1

    # Precompute enemy threat bitmask lookup so leaving >1 square of the SAME enemy counts <= 1 AoO
    uid_to_bit = {
        uid: (1 << idx)
        for idx, uid in enumerate(sorted(uid for uid, ready in unit_aoo_ready.items() if ready))
    }
    mask_cache: Dict[Tuple[int, int], int] = {}

    def leaving_mask(ax: int, ay: int) -> int:
        if not has_threats or not uid_to_bit:
            return 0
        v = mask_cache.get((ax, ay))
        if v is not None:
            return v
        m = 0
        if fp == 1:
            s = tmap.get((ax, ay))
            if s:
                for uid in s:
                    bit = uid_to_bit.get(uid, 0)
                    if bit and (dest_z == 0 or abs(unit_z_map.get(uid, 0) - dest_z) <= unit_reach_map.get(uid, 1)):
                        m |= bit
        else:
            for dx in range(fp):
                for dy in range(fp):
                    s = tmap.get((ax + dx, ay + dy))
                    if s:
                        for uid in s:
                            bit = uid_to_bit.get(uid, 0)
                            if bit and (dest_z == 0 or abs(unit_z_map.get(uid, 0) - dest_z) <= unit_reach_map.get(uid, 1)):
                                m |= bit
        mask_cache[(ax, ay)] = m
        return m

    start = (unit.x, unit.y)
    best: Dict[Tuple[int, int], Tuple[int, int]] = {start: (0, z_delta)}
    best_state_cost: Dict[Tuple[int, int, int], int] = {(unit.x, unit.y, 0): z_delta}
    pareto_states: Dict[Tuple[int, int], List[Tuple[int, int]]] = {start: [(z_delta, 0)]}
    pq: List[Tuple[int, int, int, int, int]] = [(0, z_delta, 0, unit.x, unit.y)]

    # 5-ft step guarantee: adjacent non-difficult square at same z provokes 0 AoOs
    five_ft_valid: Set[Tuple[int, int]] = set()
    if dest_z == unit.z and budget >= 1:
        for ddx, ddy in _DIRS8:
            nx, ny = unit.x + ddx, unit.y + ddy
            if can_transit(nx, ny) and can_stop(nx, ny) and step_cost(nx, ny) == 1:
                five_ft_valid.add((nx, ny))

    heappop = heapq.heappop
    heappush = heapq.heappush
    while pq:
        cur_aoos, cur_cost, cur_mask, cx, cy = heappop(pq)
        prev_state = best_state_cost.get((cx, cy, cur_mask))
        if prev_state is not None and cur_cost > prev_state:
            continue
        if cur_cost >= budget:
            continue

        leave_bits = leaving_mask(cx, cy)
        nmask = cur_mask | leave_bits
        naoos = nmask.bit_count() if nmask != cur_mask else cur_aoos
        for ddx, ddy in _DIRS8:
            nx, ny = cx + ddx, cy + ddy
            if not can_transit(nx, ny):
                continue
            ncost = cur_cost + step_cost(nx, ny)
            if ncost > budget:
                continue
            old_sc = best_state_cost.get((nx, ny, nmask))
            if old_sc is not None and old_sc <= ncost:
                continue
            plist = pareto_states.get((nx, ny))
            if plist and any(oc <= ncost and (om & nmask) == om for oc, om in plist):
                continue
            best_state_cost[(nx, ny, nmask)] = ncost
            if plist is None:
                pareto_states[(nx, ny)] = [(ncost, nmask)]
            else:
                pareto_states[(nx, ny)] = [
                    (oc, om) for oc, om in plist if not (ncost <= oc and (nmask & om) == nmask)
                ] + [(ncost, nmask)]
            old_best = best.get((nx, ny))
            if old_best is None or (naoos, ncost) < old_best:
                best[(nx, ny)] = (naoos, ncost)
            heappush(pq, (naoos, ncost, nmask, nx, ny))

    result: Dict[Tuple[int, int], Tuple[int, int]] = {}
    for pos, (aoos, cost) in best.items():
        if pos == start:
            result[pos] = (z_delta, 0)
        elif can_stop(pos[0], pos[1]):
            if pos in five_ft_valid:
                result[pos] = (1, 0)
            else:
                result[pos] = (cost, aoos)
    return result


# ============================================================================
# 5. Full-Grid Exact Zero-FF AoE & Terrain Placement Solvers
# ============================================================================

def aoe_affected_tiles(
    bmap: BattleMap,
    origin: Tuple[int, int],
    center: Tuple[int, int],
    spec: AoESpec,
) -> Set[Tuple[int, int]]:
    """Exact PF1e tile footprint for burst, directional line, and 90-degree cone."""
    tiles: Set[Tuple[int, int]] = set()
    r = max(1, spec.radius_sq)

    if spec.shape == "burst":
        cx, cy = center
        r2_lim = r * r + 1  # r=2 -> 21-sq 10-ft PF1e burst; r=3 -> 37-sq 15-ft burst
        for tx in range(max(0, cx - r), min(bmap.width, cx + r + 1)):
            for ty in range(max(0, cy - r), min(bmap.height, cy + r + 1)):
                dx, dy = tx - cx, ty - cy
                if dx * dx + dy * dy <= r2_lim and not bmap.is_blocked(tx, ty):
                    if has_los(bmap, cx, cy, 1, tx, ty, 1):
                        tiles.add((tx, ty))
        return tiles

    ox, oy = origin
    vx, vy = center[0] - ox, center[1] - oy
    vlen = math.hypot(vx, vy)
    if vlen < 1e-6:
        return tiles

    if spec.shape == "line":
        ux, uy = vx / vlen, vy / vlen
        end_x = int(round(ox + ux * r))
        end_y = int(round(oy + uy * r))
        for tx, ty in _bresenham_cells(ox, oy, end_x, end_y)[1:]:
            if not bmap.in_bounds(tx, ty, 1):
                break
            if bmap.blocks_los_tile(tx, ty):
                break
            if math.hypot(tx - ox, ty - oy) <= r + 0.5:
                tiles.add((tx, ty))
        return tiles

    if spec.shape == "cone":
        ux, uy = vx / vlen, vy / vlen
        for tx in range(max(0, ox - r), min(bmap.width, ox + r + 1)):
            for ty in range(max(0, oy - r), min(bmap.height, oy + r + 1)):
                if tx == ox and ty == oy:
                    continue
                dx, dy = tx - ox, ty - oy
                d = math.hypot(dx, dy)
                if d > r + 0.35:
                    continue
                if (dx * ux + dy * uy) / d >= 0.7071:
                    if not bmap.is_blocked(tx, ty) and has_los(bmap, ox, oy, 1, tx, ty, 1):
                        tiles.add((tx, ty))
        return tiles

    return tiles


def find_best_aoe_v2(
    caster: UnitV2,
    spec: AoESpec,
    units: List[UnitV2],
    bmap: BattleMap,
    enemy_weights: Optional[Dict[int, float]] = None,
    allow_ff: bool = False,
) -> Optional[Tuple[Tuple[int, int], List[int], List[int], float]]:
    """
    Full-grid exact template placement scanning EVERY candidate square (including empty tiles).
    Strictly enforces zero friendly fire when `allow_ff=False`.
    """
    alive_units = [u for u in units if u.alive]
    enemies = [u for u in alive_units if u.team != caster.team]
    if not enemies:
        return None

    ox = caster.x + caster.spec.footprint // 2
    oy = caster.y + caster.spec.footprint // 2
    origin = (ox, oy)
    unit_tiles = {u.uid: set(u.footprint_tiles()) for u in alive_units}
    z_lim = max(2, spec.radius_sq)

    # Candidate centers / directional anchors
    candidates: List[Tuple[int, int]] = []
    if spec.shape == "burst":
        # Restrict scan to bounding box around enemies expanded by radius (exact superset of all hitting centers!)
        ex_min = min(u.x for u in enemies) - spec.radius_sq
        ex_max = max(u.x + u.spec.footprint - 1 for u in enemies) + spec.radius_sq
        ey_min = min(u.y for u in enemies) - spec.radius_sq
        ey_max = max(u.y + u.spec.footprint - 1 for u in enemies) + spec.radius_sq
        x0 = max(0, ex_min)
        x1 = min(bmap.width - 1, ex_max)
        y0 = max(0, ey_min)
        y1 = min(bmap.height - 1, ey_max)
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                if footprint_dist_2d(caster.x, caster.y, caster.spec.footprint, cx, cy, 1) > spec.range_sq:
                    continue
                if bmap.is_blocked(cx, cy):
                    continue
                if not has_los(bmap, caster.x, caster.y, caster.spec.footprint, cx, cy, 1):
                    continue
                candidates.append((cx, cy))
    else:
        # Line or Cone: test every enemy footprint tile plus 16-angle compass anchors around caster
        cand_set: Set[Tuple[int, int]] = set()
        for e in enemies:
            for tile in unit_tiles[e.uid]:
                if tile != origin:
                    cand_set.add(tile)
        ring = min(max(3, spec.radius_sq), 5)
        for dx in range(-ring, ring + 1):
            for dy in range(-ring, ring + 1):
                if max(abs(dx), abs(dy)) == ring:
                    tx, ty = ox + dx, oy + dy
                    if bmap.in_bounds(tx, ty, 1):
                        cand_set.add((tx, ty))
        candidates = list(cand_set)

    best_res: Optional[Tuple[Tuple[int, int], List[int], List[int], float]] = None
    best_score = 0.0

    for center in candidates:
        affected = aoe_affected_tiles(bmap, origin, center, spec)
        if not affected:
            continue
        hit_e: List[int] = []
        hit_a: List[int] = []
        aborted = False
        for u in alive_units:
            if abs(u.z - caster.z) > z_lim:
                continue
            if u.uid == caster.uid and spec.shape in ("line", "cone"):
                continue
            if unit_tiles[u.uid] & affected:
                if u.team != caster.team:
                    hit_e.append(u.uid)
                else:
                    if not allow_ff:
                        aborted = True
                        break
                    hit_a.append(u.uid)
        if aborted or not hit_e:
            continue
        e_val = sum(enemy_weights.get(uid, 1.0) for uid in hit_e) if enemy_weights else float(len(hit_e))
        ff_pen = 2.5 * len(hit_a) if allow_ff else 0.0
        # Slight tie-break favoring hitting more enemies cleanly
        score = e_val - ff_pen + 0.01 * len(hit_e)
        if score > best_score:
            best_score = score
            best_res = (center, hit_e, hit_a, score)

    return best_res


def find_best_terrain_v2(
    caster: UnitV2,
    spec: TerrainSpec,
    units: List[UnitV2],
    bmap: BattleMap,
) -> Optional[Tuple[Tuple[int, int], Set[Tuple[int, int]], float]]:
    """Finds optimal tile footprint for Web/Grease, Obscuring Mist, or tactical Wall."""
    alive = [u for u in units if u.alive]
    enemies = [u for u in alive if u.team != caster.team]
    allies = [u for u in alive if u.team == caster.team]
    if not enemies:
        return None

    # Case 1: Blocking Wall (3-tile segment separating closest enemy bruiser from caster/allies)
    if spec.blocks_move:
        nearest_e = min(enemies, key=lambda e: unit_dist_2d(caster, e))
        mx = (caster.x + nearest_e.x) // 2
        my = (caster.y + nearest_e.y) // 2
        occ = {tile for u in alive if u.z == 0 for tile in u.footprint_tiles()}
        # Orient wall perpendicular to vector from caster to enemy
        dx, dy = nearest_e.x - caster.x, nearest_e.y - caster.y
        segs = [
            [(mx + k, my) for k in (-1, 0, 1)],
            [(mx, my + k) for k in (-1, 0, 1)],
        ]
        if abs(dx) >= abs(dy):
            segs = [segs[1], segs[0]]
        for seg in segs:
            valid = {
                (tx, ty)
                for (tx, ty) in seg
                if bmap.in_bounds(tx, ty, 1)
                and not bmap.is_blocked(tx, ty)
                and (tx, ty) not in occ
                and footprint_dist_2d(caster.x, caster.y, caster.spec.footprint, tx, ty, 1) <= spec.range_sq
            }
            if len(valid) >= 2:
                return ((mx, my), valid, float(len(valid)))
        return None

    # Case 2: Concealment cloud (Obscuring Mist / Fog Cloud)
    if spec.concealment > 0.0 and not spec.difficult:
        # Center on caster/allies if enemies have ranged threats or caster is wounded/ranged
        dummy_aoe = AoESpec(
            name=spec.name, shape="burst", radius_sq=spec.radius_sq,
            range_sq=spec.range_sq, dmg=0.0, dmg_type="force", dc=spec.dc,
        )
        # Prefer covering caster + wounded/squishy allies without helping enemy melee close freely
        best_c = (caster.x, caster.y)
        best_tiles = aoe_affected_tiles(bmap, best_c, best_c, dummy_aoe)
        covered_allies = sum(1 for a in allies if set(a.footprint_tiles()) & best_tiles)
        score = float(covered_allies)
        return (best_c, best_tiles, score) if best_tiles else None

    # Case 3: Difficult terrain / Entangle (Web / Grease) — maximize enemy overlap, zero allies!
    dummy_aoe = AoESpec(
        name=spec.name, shape="burst", radius_sq=spec.radius_sq,
        range_sq=spec.range_sq, dmg=0.0, dmg_type="force", dc=spec.dc,
    )
    res = find_best_aoe_v2(caster, dummy_aoe, units, bmap, allow_ff=False)
    if res is None:
        return None
    center, hit_e, _, sc = res
    tiles = aoe_affected_tiles(bmap, (caster.x, caster.y), center, dummy_aoe)
    return (center, tiles, sc)


# ============================================================================
# 6. Self-Tests & 30x30 / 15-Token Incremental Parity + Scaling Benchmark
# ============================================================================

def _run_self_tests() -> None:
    from engine.types import AttackSpec, CreatureV2

    melee_atk = AttackSpec("claw", atk=10, dmg=10.0)
    bruiser_1x1 = CreatureV2(
        name="Bruiser1", cr=5, ctype="humanoid", size="Medium", footprint=1,
        hp=50, ac=18, touch_ac=12, fort=6, ref=4, will=3, cmd=18, init_mod=2,
        land_sq=6, fly_sq=0, reach_sq=2, melee_full=(melee_atk,), melee_single=melee_atk,
    )
    large_2x2 = CreatureV2(
        name="LargeBoss", cr=6, ctype="dragon", size="Large", footprint=2,
        hp=80, ac=20, touch_ac=11, fort=8, ref=6, will=6, cmd=22, init_mod=2,
        land_sq=6, fly_sq=12, reach_sq=2, melee_full=(melee_atk,), melee_single=melee_atk,
    )
    huge_3x3 = CreatureV2(
        name="HugeDino", cr=6, ctype="animal", size="Huge", footprint=3,
        hp=90, ac=22, touch_ac=8, fort=12, ref=7, will=4, cmd=27, init_mod=0,
        land_sq=6, fly_sq=0, reach_sq=3, melee_full=(melee_atk,), melee_single=melee_atk,
    )

    # 1. Footprint distance, 3D reach, LoS through wall, multi-square flanking
    assert footprint_dist_2d(4, 4, 2, 6, 5, 1) == 1
    assert footprint_dist_2d(4, 4, 2, 7, 5, 1) == 2
    bmap = BattleMap(12, 12, walls={(5, 4), (5, 5), (5, 6)})
    assert not has_los(bmap, 3, 5, 1, 7, 5, 1)
    assert has_los(bmap, 3, 2, 1, 7, 2, 1)

    open_map = BattleMap(12, 12)
    boss = UnitV2(uid=10, team=1, spec=large_2x2, x=4, y=4, z=0, hp=80)
    f1 = UnitV2(uid=0, team=0, spec=bruiser_1x1, x=3, y=4, z=0, hp=50)
    f2 = UnitV2(uid=1, team=0, spec=bruiser_1x1, x=6, y=5, z=0, hp=50)
    assert is_flanking_v2(f1, boss, [boss, f1, f2], open_map), "2x2 multi-square flanking failed"
    assert has_open_opposite_lane(f1, boss, [boss, f1], open_map), "open opposite lane failed"

    # 3D reach check: boss aloft at z=3 (15 ft) cannot be reached by ground melee with reach 2 (10 ft)
    boss_aloft = UnitV2(uid=10, team=1, spec=large_2x2, x=4, y=4, z=3, hp=80)
    assert not can_melee_reach(f1, boss_aloft, open_map)
    assert unit_dist_3d(f1, boss_aloft) == 3

    # 2. Dijkstra routing around enemy reach + difficult terrain + 5-ft step
    guard = UnitV2(uid=20, team=1, spec=bruiser_1x1, x=4, y=4, z=0, hp=50, aoo_left=2)
    runner = UnitV2(uid=0, team=0, spec=bruiser_1x1, x=1, y=4, z=0, hp=50)
    dmap = dijkstra_move_map(runner, [runner, guard], open_map, max_cost=10)
    # Straight line (1,4)->(7,4) is 6 steps through guard's reach-2 ring [2..6]x[2..6];
    # detour via y=1 is 10 steps with 0 AoOs!
    assert (7, 4) in dmap
    cost_around, aoos_around = dmap[(7, 4)]
    assert aoos_around == 0 and cost_around == 10, f"Expected 10-step 0-AoO detour, got cost={cost_around}, aoos={aoos_around}"
    # 5-ft step out of threat must provoke 0 AoOs
    adj_runner = UnitV2(uid=0, team=0, spec=bruiser_1x1, x=3, y=4, z=0, hp=50)
    dmap_step = dijkstra_move_map(adj_runner, [adj_runner, guard], open_map)
    assert dmap_step[(2, 4)] == (1, 0), f"5-ft step should provoke 0 AoOs, got {dmap_step[(2, 4)]}"
    # Web difficult terrain doubles movement cost
    web_map = BattleMap(12, 12)
    web_map.add_modifier([(2, 4), (3, 4)], TileModifier("web", difficult=True, turns_left=4))
    dmap_web = dijkstra_move_map(runner, [runner], web_map, max_cost=3)
    assert dmap_web[(2, 4)][0] == 2, f"Expected difficult terrain cost 2, got {dmap_web[(2, 4)]}"

    # 3. Full-grid exact Zero-FF Fireball & 60-ft Breath Line
    wiz = UnitV2(uid=0, team=0, spec=bruiser_1x1, x=1, y=5, z=0, hp=34)
    ally = UnitV2(uid=1, team=0, spec=bruiser_1x1, x=5, y=5, z=0, hp=58)
    e1 = UnitV2(uid=10, team=1, spec=bruiser_1x1, x=6, y=5, z=0, hp=40)
    e2 = UnitV2(uid=11, team=1, spec=bruiser_1x1, x=7, y=6, z=0, hp=40)
    fb = AoESpec("Fireball", "burst", radius_sq=2, range_sq=20, dmg=21.0, dmg_type="fire", dc=17)
    res = find_best_aoe_v2(wiz, fb, [wiz, ally, e1, e2], open_map, allow_ff=False)
    assert res is not None
    center, hit_e, hit_a, _ = res
    assert len(hit_a) == 0 and set(hit_e) == {10, 11}, f"Zero-FF Fireball missed: {res}"
    # Center must be an offset EMPTY square so ally at (5,5) is spared while both enemies are hit!
    occupied = {(1, 5), (5, 5), (6, 5), (7, 6)}
    assert center not in occupied, f"Expected offset empty-square center, got {center}"

    line_spec = AoESpec("Acid Breath", "line", radius_sq=12, range_sq=0, dmg=21.0, dmg_type="acid", dc=16)
    res_line = find_best_aoe_v2(wiz, line_spec, [wiz, e1, UnitV2(12, 1, bruiser_1x1, 9, 5, 0, 40)], open_map)
    assert res_line is not None and len(res_line[1]) == 2

    # 4. IncrementalThreatGrid: 100% Parity & 30x30 / 15-Token Scaling Benchmark
    rng = np.random.default_rng(42)
    big_walls = {(15, y) for y in range(6, 20)} | {(x, 12) for x in range(4, 11)}
    big_map = BattleMap(30, 30, walls=big_walls)
    specs = [bruiser_1x1, large_2x2, huge_3x3]
    tokens: List[UnitV2] = []
    for i in range(15):
        sp = specs[i % 3]
        while True:
            rx = int(rng.integers(0, 30 - sp.footprint))
            ry = int(rng.integers(0, 30 - sp.footprint))
            if not big_map.footprint_blocked(rx, ry, sp.footprint):
                tokens.append(UnitV2(uid=i, team=i % 2, spec=sp, x=rx, y=ry, z=0, hp=60))
                break

    grid = IncrementalThreatGrid(big_map, tokens)
    assert grid.team_threat == brute_force_threat_map(big_map, tokens), "Initial parity mismatch!"

    inc_times: List[float] = []
    bf_times: List[float] = []
    for step in range(200):
        u = tokens[int(rng.integers(0, len(tokens)))]
        if step % 35 == 0 and u.alive:
            u.hp = 0
        elif u.alive:
            nx = int(np.clip(u.x + int(rng.integers(-3, 4)), 0, 30 - u.spec.footprint))
            ny = int(np.clip(u.y + int(rng.integers(-3, 4)), 0, 30 - u.spec.footprint))
            if not big_map.footprint_blocked(nx, ny, u.spec.footprint):
                u.x, u.y = nx, ny
        t0 = time.perf_counter()
        grid.update_unit(u)
        inc_times.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        bf = brute_force_threat_map(big_map, tokens)
        bf_times.append((time.perf_counter() - t1) * 1000.0)

        assert grid.team_threat == bf, f"Parity mismatch at step {step} for uid={u.uid}!"

    inc_ms = float(np.mean(inc_times))
    bf_ms = float(np.mean(bf_times))
    print(f"SPATIAL GEOMETRY, DIJKSTRA & ZERO-FF AOE: PASS")
    print(
        f"INCREMENTAL THREAT GRID 30x30/15-TOKEN PARITY (200 steps): PASS | "
        f"incremental={inc_ms:.4f} ms/update vs brute_force={bf_ms:.4f} ms/update "
        f"({bf_ms / max(inc_ms, 1e-6):.1f}x speedup)"
    )


if __name__ == "__main__":
    _run_self_tests()
