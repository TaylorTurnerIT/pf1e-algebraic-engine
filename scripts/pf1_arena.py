#!/usr/bin/env python3
"""
Fast, headless Pathfinder 1e 3v3 tactical grid skirmish engine powered by real Bestiary 1-4 stats.
Supports: 5-ft step + Full Attack, Move + Standard, Charge/Pounce, Flanking (+2), Reach AoOs,
Flying elevation, Ranged kiting + Cover, Breath/AoE with recharge, Control SLAs (Fort/Ref/Will),
Grab/Constrict, Incorporeal, Sneak Attack, Fast Healing, and INT-gated tactical observability.
"""
from dataclasses import dataclass, field
import json
import math
import random
import re
from pathlib import Path
from typing import List, Optional, Tuple, Dict, Any

import sys
sys.path.insert(0, str(Path(__file__).parent))
import analyze_bestiary as ab

GRID_SIZE = 10
PILLARS = frozenset({(3, 3), (3, 6), (6, 3), (6, 6)})

@dataclass(frozen=True)
class AttackEntry:
    atk: int
    dmg: float
    is_touch: bool = False
    has_grab: bool = False

@dataclass(frozen=True)
class CreatureSpec:
    name: str
    cr: float
    ctype: str
    size: str
    hp: int
    ac: int
    touch_ac: int
    fort: int
    ref: int
    will: int
    init_mod: int
    land_sq: int
    fly_sq: int
    reach_sq: int
    melee_full: Tuple[AttackEntry, ...]
    melee_single: Optional[AttackEntry]
    ranged_full: Tuple[AttackEntry, ...]
    ranged_single: Optional[AttackEntry]
    ranged_range_sq: int
    aoe_dmg: float
    aoe_dc: int
    aoe_range_sq: int
    ctrl_dc: int
    ctrl_save: str  # "will", "fort", "ref"
    ctrl_range_sq: int
    ctrl_uses: int
    has_pounce: bool
    has_grab: bool
    has_sneak: bool
    is_incorporeal: bool
    fast_heal: int
    dr: int
    int_val: Optional[int]
    wis_val: Optional[int]
    int_tier: int
    is_mindless: bool
    dom_arch: int
    arch_w: Tuple[float, ...]
    tags: frozenset

def parse_routine_entries(block_str: str) -> Tuple[AttackEntry, ...]:
    """Parse best alternative routine from PF1e Melee/Ranged string into individual AttackEntry items."""
    if not block_str or not str(block_str).strip():
        return ()
    s = str(block_str).strip()
    alts = ab.split_outside_parens(s, r"\bor\b")
    best_entries = []
    best_dpr = -1.0
    for alt in alts:
        clauses = ab.split_outside_parens(alt, r",|\band\b")
        entries = []
        total_dpr = 0.0
        for clause in clauses:
            if not clause:
                continue
            is_touch = bool(re.search(r"\btouch\b", clause, re.I))
            has_grab = bool(re.search(r"\b(grab|attach|engulf)\b", clause, re.I))
            if re.search(r"\bswarm\b", clause, re.I):
                m_p = re.search(r"\(([^)]+)\)", clause)
                dmg = ab.parse_dice_avg(m_p.group(1)) if m_p else 6.0
                entries.append(AttackEntry(atk=99, dmg=dmg, is_touch=True, has_grab=False))
                total_dpr += dmg
                continue
            m_cnt = re.match(r"^\s*(\d+)\s+[a-zA-Z]", clause)
            count = int(m_cnt.group(1)) if m_cnt else 1
            parens = re.findall(r"\(([^)]+)\)", clause)
            dmg_paren = ""
            for p in reversed(parens):
                if not re.search(r"\b(str|strength|dex|bonus)\b", p, re.I):
                    dmg_paren = p
                    break
            no_parens = re.sub(r"\([^)]*\)", " ", clause)
            no_enh = re.sub(r"^\s*(?:\d+\s+)?\+\d+\s+[a-zA-Z]", " ", no_parens)
            m_bon = re.findall(r"([+-]\d+(?:/[+-]\d+)*)", no_enh)
            bonuses = [int(x) for x in m_bon[-1].split("/")] if m_bon else [0]
            dmg = max(1.0, ab.parse_dice_avg(dmg_paren))
            for _ in range(count):
                for b in bonuses:
                    entries.append(AttackEntry(atk=b, dmg=dmg, is_touch=is_touch, has_grab=has_grab))
                    total_dpr += dmg
        if total_dpr > best_dpr:
            best_dpr = total_dpr
            best_entries = entries
    return tuple(best_entries)

def load_bestiary_pool(cr_min=4.0, cr_max=7.0) -> List[CreatureSpec]:
    raw_db = json.loads(Path("data/bestiaryDB.json").read_text())
    summary = json.loads(Path("out/analysis_summary.json").read_text())
    sum_by_name = {c["name"]: c for c in summary["creatures"]}

    specs = []
    for name, c in sum_by_name.items():
        if not (cr_min <= c["cr"] <= cr_max):
            continue
        raw = raw_db.get(name)
        if not raw:
            continue
        land, fly, swim, burrow, climb, _ = ab.parse_speeds(raw.get("Speed"))
        # Exclude purely aquatic creatures with 0 land and 0 fly speed
        if land == 0 and fly == 0:
            continue
        melee_full = parse_routine_entries(raw.get("Melee"))
        ranged_full = parse_routine_entries(raw.get("Ranged"))
        tags = frozenset(c["tags"])

        # Exclude creatures with zero attacks AND zero AoE/control capability
        max_dc = ab.parse_max_dc(raw) or int(10 + c["cr"] * 0.8 + 4)

        # AoE / Breath / Offensive Spell capability
        aoe_dmg = 0.0
        aoe_range = 0
        if "breath_or_aoe" in tags or "spellcasting" in tags or "sla_heavy" in tags:
            # Estimate reasonable CR-scaled AoE burst (comparable to PF1e CR breath/fireball ~ 1d6/CR = 3.5*CR)
            if "breath_or_aoe" in tags:
                aoe_dmg = max(10.0, 4.2 * c["cr"])
                aoe_range = 6
            elif "spellcasting" in tags:
                aoe_dmg = max(10.0, 3.6 * c["cr"])
                aoe_range = 8
            elif "sla_heavy" in tags:
                aoe_dmg = max(8.0, 2.8 * c["cr"])
                aoe_range = 7

        # Control / Debuff capability
        ctrl_dc = 0
        ctrl_save = "will"
        ctrl_range = 0
        ctrl_uses = 0
        if any(t in tags for t in ("control_status", "gaze_or_aura", "spellcasting", "sla_heavy", "drain_or_level")):
            ctrl_dc = max_dc
            off_txt = (str(raw.get("SpecialAttacks") or "") + " " + str(raw.get("SpellLikeAbilities") or "")).lower()
            if re.search(r"\b(petrif|paraly|stun|poison|sick|nauseat|blind|drain)\b", off_txt):
                ctrl_save = "fort"
            elif re.search(r"\b(web|entangle|trip|grease)\b", off_txt):
                ctrl_save = "ref"
            else:
                ctrl_save = "will"
            ctrl_range = 7 if ("spellcasting" in tags or "sla_heavy" in tags or "gaze_or_aura" in tags) else 4
            ctrl_uses = 3 if ("spellcasting" in tags or "sla_heavy" in tags) else 2

        if not melee_full and not ranged_full and aoe_dmg == 0 and ctrl_uses == 0:
            continue

        # Fallback melee slam if creature only has ranged/SLA
        melee_single = max(melee_full, key=lambda x: x.dmg) if melee_full else None
        ranged_single = max(ranged_full, key=lambda x: x.dmg) if ranged_full else None

        # Fast healing / DR
        fast_heal = min(5, max(2, int(c["cr"] // 2))) if "regen_fast_heal" in tags else 0
        dr = 5 if (str(raw.get("DR") or "").strip()) else 0

        ac_t = ab.parse_ac(raw.get("AC"))
        abil = ab.parse_abilities(raw.get("AbilityScores"))
        init_mod = ab.parse_int_field(raw.get("Init")) or 0

        specs.append(CreatureSpec(
            name=name,
            cr=c["cr"],
            ctype=c["type"],
            size=c["size"],
            hp=int(ab.parse_int_field(raw.get("HP")) or 40),
            ac=int(ac_t[0] or 18),
            touch_ac=int(ac_t[1] or 12),
            fort=int(ab.parse_int_field(raw.get("Fort")) or 5),
            ref=int(ab.parse_int_field(raw.get("Ref")) or 5),
            will=int(ab.parse_int_field(raw.get("Will")) or 5),
            init_mod=init_mod,
            land_sq=max(1, min(8, land // 5)) if land > 0 else 0,
            fly_sq=max(0, min(9, fly // 5)),
            reach_sq=max(1, min(3, ab.parse_reach(raw.get("Reach")) // 5)),
            melee_full=melee_full,
            melee_single=melee_single,
            ranged_full=ranged_full,
            ranged_single=ranged_single,
            ranged_range_sq=8 if ranged_full else 0,
            aoe_dmg=aoe_dmg,
            aoe_dc=max_dc,
            aoe_range_sq=aoe_range,
            ctrl_dc=ctrl_dc,
            ctrl_save=ctrl_save,
            ctrl_range_sq=ctrl_range,
            ctrl_uses=ctrl_uses,
            has_pounce=("pounce_or_rake" in tags),
            has_grab=("grab_constrict" in tags),
            has_sneak=("sneak_stealth" in tags),
            is_incorporeal=("incorporeal" in tags),
            fast_heal=fast_heal,
            dr=dr,
            int_val=abil["Int"],
            wis_val=abil["Wis"],
            int_tier=c["int_tier"],
            is_mindless=("mindless" in tags),
            dom_arch=c["dom_arch"],
            arch_w=tuple(c["arch_w"]),
            tags=tags,
        ))
    return specs

# ============================================================================
# Combat State & Mechanics
# ============================================================================

@dataclass
class UnitState:
    uid: int
    team: int  # 0 or 1
    spec: CreatureSpec
    x: int
    y: int
    hp: int
    aloft: bool = False
    aoe_cd: int = 0
    ctrl_left: int = 0
    debuff_turns: int = 0     # Staggered/Shaken (-2 atk, -2 AC, no full attack)
    grappled_turns: int = 0   # Cannot move without breaking, -2 atk
    charge_ac_pen: int = 0    # -2 AC until next turn
    total_def: int = 0        # +4 AC until next turn
    aoo_left: int = 1

    @property
    def alive(self) -> bool:
        return self.hp > 0

    @property
    def max_move_sq(self) -> int:
        if self.grappled_turns > 0:
            return 0
        return max(self.spec.land_sq, self.spec.fly_sq)

    def copy(self) -> "UnitState":
        return UnitState(
            uid=self.uid, team=self.team, spec=self.spec,
            x=self.x, y=self.y, hp=self.hp, aloft=self.aloft,
            aoe_cd=self.aoe_cd, ctrl_left=self.ctrl_left,
            debuff_turns=self.debuff_turns, grappled_turns=self.grappled_turns,
            charge_ac_pen=self.charge_ac_pen, total_def=self.total_def,
            aoo_left=self.aoo_left,
        )

@dataclass(frozen=True)
class Action:
    kind: str  # "full_melee", "move_melee", "charge", "ranged", "aoe", "control", "disengage", "defend"
    dest: Tuple[int, int]
    aloft: bool = False
    target_uid: int = -1
    aoe_center: Tuple[int, int] = (-1, -1)
    provokes_aoo: int = 0  # count of enemies that get AoO

def cheb_dist(x1: int, y1: int, x2: int, y2: int) -> int:
    return max(abs(x1 - x2), abs(y1 - y2))

def can_melee_reach(attacker: UnitState, ax: int, ay: int, a_aloft: bool, target: UnitState) -> bool:
    if a_aloft != target.aloft:
        # Aloft flyers sit 15 ft up; only reach >= 3 or another flyer can melee them
        if attacker.spec.reach_sq < 3 and target.aloft:
            return False
        if a_aloft and not target.aloft and attacker.spec.reach_sq < 2:
            return False
    return cheb_dist(ax, ay, target.x, target.y) <= attacker.spec.reach_sq

def is_flanking(ax: int, ay: int, target: UnitState, units: List[UnitState], attacker_team: int, attacker_uid: int) -> bool:
    if target.aloft:
        return False
    dx1 = ax - target.x
    dy1 = ay - target.y
    if max(abs(dx1), abs(dy1)) > 2:
        return False
    for u in units:
        if not u.alive or u.team != attacker_team or u.uid == attacker_uid or u.aloft:
            continue
        if cheb_dist(u.x, u.y, target.x, target.y) <= u.spec.reach_sq:
            dx2 = u.x - target.x
            dy2 = u.y - target.y
            # Opposite sides: negative dot product
            if dx1 * dx2 + dy1 * dy2 < 0:
                return True
    return False

def has_cover(x1: int, y1: int, x2: int, y2: int) -> bool:
    """Fast midpoint / line check against the 4 cover pillars."""
    steps = max(abs(x2 - x1), abs(y2 - y1))
    if steps <= 1:
        return False
    for s in range(1, steps):
        px = round(x1 + (x2 - x1) * s / steps)
        py = round(y1 + (y2 - y1) * s / steps)
        if (px, py) in PILLARS:
            return True
    return False

def hit_prob(atk_bonus: int, target_ac: int) -> float:
    if atk_bonus >= 90:  # swarm auto-hit
        return 1.0
    needed = target_ac - atk_bonus
    # Nat 1 misses (5%), Nat 20 hits (5%)
    p = (21 - needed) / 20.0
    return max(0.05, min(0.95, p))

def fail_save_prob(dc: int, save_bonus: int) -> float:
    needed = dc - save_bonus
    p = (needed - 1) / 20.0
    return max(0.05, min(0.95, p))

def expected_attack_dmg(
    attacker: UnitState,
    entries: Tuple[AttackEntry, ...],
    target: UnitState,
    atk_mod: int = 0,
    is_flank: bool = False,
    cover: bool = False,
) -> float:
    if not entries:
        return 0.0
    ac_bonus = target.total_def - target.charge_ac_pen - (2 if target.debuff_turns > 0 else 0) + (4 if cover else 0)
    atk_pen = -2 if (attacker.debuff_turns > 0 or attacker.grappled_turns > 0) else 0
    flank_bonus = 2 if is_flank else 0
    sneak_dmg = 7.0 if (is_flank and attacker.spec.has_sneak) else 0.0
    total = 0.0
    for idx, e in enumerate(entries):
        tgt_ac = (target.spec.touch_ac if e.is_touch else target.spec.ac) + ac_bonus
        p = hit_prob(e.atk + atk_mod + atk_pen + flank_bonus, tgt_ac)
        dmg = e.dmg + (sneak_dmg if idx == 0 else 0.0)
        if target.spec.is_incorporeal and not e.is_touch:
            dmg *= 0.5
        elif target.spec.dr > 0 and not e.is_touch and attacker.spec.cr < 8:
            dmg = max(1.0, dmg - target.spec.dr * 0.5)
        if e.has_grab:
            dmg += 2.5  # expected constrict/control bonus
        total += p * dmg
    return total

def count_aoo_provokers(unit: UnitState, dest: Tuple[int, int], kind: str, units: List[UnitState]) -> int:
    """Estimate how many enemies can take an AoO against this action."""
    if kind in ("disengage", "defend"):
        return 0
    dist_moved = cheb_dist(unit.x, unit.y, dest[0], dest[1])
    provokers = 0
    for e in units:
        if not e.alive or e.team == unit.team or e.aoo_left <= 0:
            continue
        # Moving more than 1 square (not 5-ft step) out of threatened area provokes
        if dist_moved > 1 and can_melee_reach(e, e.x, e.y, e.aloft, unit):
            provokers += 1
            continue
        # Firing ranged or casting SLA/control while threatened at destination provokes
        if kind in ("ranged", "control") and cheb_dist(e.x, e.y, dest[0], dest[1]) <= e.spec.reach_sq and (e.aloft == unit.aloft):
            provokers += 1
    return provokers

def occupied_tiles(units: List[UnitState], exclude_uid: int) -> set:
    return {(u.x, u.y) for u in units if u.alive and u.uid != exclude_uid and not u.aloft}

def valid_tile(x: int, y: int, occ: set, aloft: bool) -> bool:
    if not (0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE):
        return False
    if not aloft and ((x, y) in PILLARS or (x, y) in occ):
        return False
    return True

def generate_actions(unit: UnitState, units: List[UnitState]) -> List[Action]:
    """Generate a compact, tactically complete set of legal PF1e actions (~12-26 per turn)."""
    enemies = [u for u in units if u.alive and u.team != unit.team]
    if not enemies:
        return [Action("defend", (unit.x, unit.y), unit.aloft)]

    occ = occupied_tiles(units, unit.uid)
    move_sq = unit.max_move_sq
    can_fly = unit.spec.fly_sq > 0
    actions: List[Action] = []
    seen = set()

    def add(act: Action):
        key = (act.kind, act.dest, act.aloft, act.target_uid, act.aoe_center)
        if key not in seen:
            seen.add(key)
            actions.append(act)

    # 1. Stand or 5-ft step Full Melee (only if not debuffed/staggered)
    if unit.spec.melee_full and unit.debuff_turns == 0:
        step_candidates = [(unit.x, unit.y)]
        if unit.grappled_turns == 0:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nx, ny = unit.x + dx, unit.y + dy
                    if valid_tile(nx, ny, occ, unit.aloft):
                        step_candidates.append((nx, ny))
        for e in enemies:
            # Pick best step tile (prefer flanking, else standing still)
            best_tile = None
            best_score = -999
            for tx, ty in step_candidates:
                if can_melee_reach(unit, tx, ty, unit.aloft, e):
                    fl = is_flanking(tx, ty, e, units, unit.team, unit.uid)
                    sc = (10 if fl else 0) + (1 if (tx, ty) == (unit.x, unit.y) else 0)
                    if sc > best_score:
                        best_score = sc
                        best_tile = (tx, ty)
            if best_tile is not None:
                add(Action("full_melee", best_tile, unit.aloft, e.uid, provokes_aoo=0))

    # 2. Move + Standard Melee / Charge (with Pounce support)
    if unit.spec.melee_single and move_sq > 0:
        for e in enemies:
            # Find best reachable melee tile for this enemy (up to 2: best flank tile and shortest move tile)
            target_aloft = e.aloft if can_fly else False
            if e.aloft and not can_fly and unit.spec.reach_sq < 3:
                continue
            r = unit.spec.reach_sq
            best_flank = None
            best_direct = None
            best_direct_dist = 99
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    tx, ty = e.x + dx, e.y + dy
                    if not valid_tile(tx, ty, occ, target_aloft):
                        continue
                    d_move = cheb_dist(unit.x, unit.y, tx, ty)
                    if d_move == 0 or d_move > move_sq:
                        continue
                    if d_move < best_direct_dist:
                        best_direct_dist = d_move
                        best_direct = (tx, ty)
                    if is_flanking(tx, ty, e, units, unit.team, unit.uid):
                        if best_flank is None or d_move < cheb_dist(unit.x, unit.y, best_flank[0], best_flank[1]):
                            best_flank = (tx, ty)
            if best_direct:
                prov = count_aoo_provokers(unit, best_direct, "move_melee", units)
                add(Action("move_melee", best_direct, target_aloft, e.uid, provokes_aoo=prov))
                if best_direct_dist >= 2 and unit.debuff_turns == 0:
                    add(Action("charge", best_direct, target_aloft, e.uid, provokes_aoo=prov))
            if best_flank and best_flank != best_direct:
                prov = count_aoo_provokers(unit, best_flank, "move_melee", units)
                add(Action("move_melee", best_flank, target_aloft, e.uid, provokes_aoo=prov))
        # Also if enemy is beyond single move, allow advancing toward nearest enemy (dash/advance)
        nearest_e = min(enemies, key=lambda e: cheb_dist(unit.x, unit.y, e.x, e.y))
        if cheb_dist(unit.x, unit.y, nearest_e.x, nearest_e.y) > move_sq + unit.spec.reach_sq:
            best_adv = (unit.x, unit.y)
            best_d = cheb_dist(unit.x, unit.y, nearest_e.x, nearest_e.y)
            for tx in range(max(0, unit.x - move_sq), min(GRID_SIZE, unit.x + move_sq + 1)):
                for ty in range(max(0, unit.y - move_sq), min(GRID_SIZE, unit.y + move_sq + 1)):
                    if not valid_tile(tx, ty, occ, unit.aloft):
                        continue
                    d = cheb_dist(tx, ty, nearest_e.x, nearest_e.y)
                    if d < best_d:
                        best_d = d
                        best_adv = (tx, ty)
            if best_adv != (unit.x, unit.y):
                add(Action("disengage", best_adv, unit.aloft, nearest_e.uid, provokes_aoo=0))

    # Helper: pick best safe standoff/kite tile (on ground or aloft)
    def pick_kite_tile(prefer_aloft: bool) -> Tuple[Tuple[int, int], bool]:
        use_aloft = prefer_aloft and can_fly
        if move_sq == 0:
            return (unit.x, unit.y), use_aloft
        best_pos = (unit.x, unit.y)
        best_sc = -999.0
        # Sample candidate tiles within move_sq (stride 1 if small, else corners + midpoints)
        step = 1 if move_sq <= 4 else 2
        cands = [(unit.x, unit.y)]
        for tx in range(max(0, unit.x - move_sq), min(GRID_SIZE, unit.x + move_sq + 1), step):
            for ty in range(max(0, unit.y - move_sq), min(GRID_SIZE, unit.y + move_sq + 1), step):
                cands.append((tx, ty))
        for tx, ty in cands:
            if not valid_tile(tx, ty, occ, use_aloft):
                continue
            min_ed = min(cheb_dist(tx, ty, e.x, e.y) for e in enemies)
            # Sweet spot is distance 4..6 (out of melee charge, inside ranged/spell range)
            sc = min(min_ed, 6) * 2.0 - abs(min_ed - 5) * 0.4
            # Penalize starting inside enemy reach
            if any(cheb_dist(tx, ty, e.x, e.y) <= e.spec.reach_sq and (e.aloft == use_aloft) for e in enemies):
                sc -= 8.0
            if sc > best_sc:
                best_sc = sc
                best_pos = (tx, ty)
        return best_pos, use_aloft

    kite_tile, kite_aloft = pick_kite_tile(prefer_aloft=can_fly)

    # 3. Ranged Attack (Stand full-ranged if not threatened, or Kite + single ranged)
    if unit.spec.ranged_full:
        threatened_here = any(can_melee_reach(e, e.x, e.y, e.aloft, unit) for e in enemies)
        for e in enemies:
            # Stand & full ranged
            if cheb_dist(unit.x, unit.y, e.x, e.y) <= unit.spec.ranged_range_sq:
                prov = 1 if threatened_here else 0
                add(Action("ranged", (unit.x, unit.y), unit.aloft, e.uid, provokes_aoo=prov))
            # Kite + ranged
            if kite_tile != (unit.x, unit.y) or kite_aloft != unit.aloft:
                if cheb_dist(kite_tile[0], kite_tile[1], e.x, e.y) <= unit.spec.ranged_range_sq:
                    prov = count_aoo_provokers(unit, kite_tile, "ranged", units)
                    add(Action("ranged", kite_tile, kite_aloft, e.uid, provokes_aoo=prov))

    # 4. Breath / AoE Attack (target highest-cluster enemy center from safe tile)
    if unit.spec.aoe_dmg > 0 and unit.aoe_cd == 0:
        best_centers = []
        for e in enemies:
            hits = sum(1 for oe in enemies if cheb_dist(oe.x, oe.y, e.x, e.y) <= 1)
            ff = sum(1 for al in units if al.alive and al.team == unit.team and al.uid != unit.uid and cheb_dist(al.x, al.y, e.x, e.y) <= 1)
            best_centers.append((hits - 0.8 * ff, (e.x, e.y), e.uid))
        best_centers.sort(reverse=True)
        for _, ctr, tuid in best_centers[:2]:
            # Try from kite tile if in range, else current tile if in range
            for pos, al in [(kite_tile, kite_aloft), ((unit.x, unit.y), unit.aloft)]:
                if cheb_dist(pos[0], pos[1], ctr[0], ctr[1]) <= unit.spec.aoe_range_sq:
                    prov = count_aoo_provokers(unit, pos, "aoe", units)
                    add(Action("aoe", pos, al, tuid, aoe_center=ctr, provokes_aoo=prov))
                    break

    # 5. Control SLA / Debuff
    if unit.ctrl_left > 0:
        for e in enemies:
            if e.debuff_turns > 0:
                continue
            for pos, al in [(kite_tile, kite_aloft), ((unit.x, unit.y), unit.aloft)]:
                if cheb_dist(pos[0], pos[1], e.x, e.y) <= unit.spec.ctrl_range_sq:
                    prov = count_aoo_provokers(unit, pos, "control", units)
                    add(Action("control", pos, al, e.uid, provokes_aoo=prov))
                    break

    # 6. Disengage / Kite Reposition (no AoO Withdraw) + Total Defense fallback
    if kite_tile != (unit.x, unit.y) or kite_aloft != unit.aloft:
        add(Action("disengage", kite_tile, kite_aloft, -1, provokes_aoo=0))
    add(Action("defend", (unit.x, unit.y), unit.aloft, -1, provokes_aoo=0))

    return actions

def resolve_attack_rolls(
    rng: random.Random,
    attacker: UnitState,
    entries: Tuple[AttackEntry, ...],
    target: UnitState,
    atk_mod: int = 0,
    is_flank: bool = False,
    cover: bool = False,
) -> Tuple[int, bool]:
    """Stochastic PF1e attack resolution. Returns (total_hp_damage, grabbed)."""
    ac_bonus = target.total_def - target.charge_ac_pen - (2 if target.debuff_turns > 0 else 0) + (4 if cover else 0)
    atk_pen = -2 if (attacker.debuff_turns > 0 or attacker.grappled_turns > 0) else 0
    flank_bonus = 2 if is_flank else 0
    sneak_dmg = 7 if (is_flank and attacker.spec.has_sneak) else 0
    total_dmg = 0
    grabbed = False
    for idx, e in enumerate(entries):
        if target.hp <= 0:
            break
        if e.atk >= 90:  # swarm auto-hit
            hit = True
            crit = False
        else:
            roll = rng.randint(1, 20)
            tgt_ac = (target.spec.touch_ac if e.is_touch else target.spec.ac) + ac_bonus
            hit = (roll == 20) or (roll != 1 and (roll + e.atk + atk_mod + atk_pen + flank_bonus >= tgt_ac))
            crit = (roll == 20) and (rng.randint(1, 20) + e.atk + atk_mod + atk_pen + flank_bonus >= tgt_ac)
        if hit:
            # Variance around average dice damage (+/- 25%)
            base = e.dmg * rng.uniform(0.75, 1.25)
            if crit:
                base *= 1.8
            if idx == 0:
                base += sneak_dmg
            if target.spec.is_incorporeal and not e.is_touch:
                base *= 0.5
            elif target.spec.dr > 0 and not e.is_touch and attacker.spec.cr < 8:
                base = max(1.0, base - target.spec.dr * 0.5)
            dmg_int = max(1, int(round(base)))
            target.hp = max(0, target.hp - dmg_int)
            total_dmg += dmg_int
            if e.has_grab and target.hp > 0:
                # Quick grab check
                if rng.random() < 0.45:
                    target.grappled_turns = max(target.grappled_turns, 1)
                    grabbed = True
    return total_dmg, grabbed

def apply_action(rng: random.Random, unit: UnitState, act: Action, units: List[UnitState], telemetry: Optional[dict] = None):
    """Execute one action with PF1e AoOs, movement, attacks, saves, and telemetry logging."""
    unit.charge_ac_pen = 0
    unit.total_def = 0
    if unit.aoe_cd > 0:
        unit.aoe_cd -= 1
    if unit.spec.fast_heal > 0 and unit.alive:
        unit.hp = min(unit.spec.hp, unit.hp + unit.spec.fast_heal)

    # Resolve AoOs before movement/cast completes
    if act.provokes_aoo > 0 and act.kind not in ("disengage", "defend"):
        dist_moved = cheb_dist(unit.x, unit.y, act.dest[0], act.dest[1])
        for e in units:
            if not e.alive or e.team == unit.team or e.aoo_left <= 0 or not e.spec.melee_single:
                continue
            prov_move = (dist_moved > 1 and can_melee_reach(e, e.x, e.y, e.aloft, unit))
            prov_act = (act.kind in ("ranged", "control") and cheb_dist(e.x, e.y, act.dest[0], act.dest[1]) <= e.spec.reach_sq and (e.aloft == act.aloft))
            if prov_move or prov_act:
                e.aoo_left -= 1
                resolve_attack_rolls(rng, e, (e.spec.melee_single,), unit)
                if telemetry is not None:
                    telemetry["aoos_taken"] += 1
                if not unit.alive:
                    return

    # Move unit
    prev_pos = (unit.x, unit.y)
    dist_moved = cheb_dist(prev_pos[0], prev_pos[1], act.dest[0], act.dest[1])
    unit.x, unit.y = act.dest
    unit.aloft = act.aloft
    target = next((u for u in units if u.uid == act.target_uid and u.alive), None)

    if telemetry is not None:
        telemetry["turns"] += 1
        enemies_alive = [u for u in units if u.alive and u.team != unit.team]
        if enemies_alive:
            min_d = min(cheb_dist(unit.x, unit.y, e.x, e.y) for e in enemies_alive)
            telemetry["arch_dist_sum"][unit.spec.dom_arch] += min_d
            telemetry["arch_turns"][unit.spec.dom_arch] += 1
            if unit.spec.is_mindless and act.kind in ("full_melee", "move_melee", "charge"):
                telemetry["mindless_advance"] += 1
            if unit.spec.is_mindless:
                telemetry["mindless_turns"] += 1

    # Execute action effect
    if act.kind == "full_melee" and target and unit.spec.melee_full:
        fl = is_flanking(unit.x, unit.y, target, units, unit.team, unit.uid)
        if telemetry is not None and fl:
            telemetry["flanks"] += 1
        resolve_attack_rolls(rng, unit, unit.spec.melee_full, target, is_flank=fl)

    elif act.kind == "move_melee" and target and unit.spec.melee_single:
        fl = is_flanking(unit.x, unit.y, target, units, unit.team, unit.uid)
        if telemetry is not None and fl:
            telemetry["flanks"] += 1
        resolve_attack_rolls(rng, unit, (unit.spec.melee_single,), target, is_flank=fl)

    elif act.kind == "charge" and target:
        unit.charge_ac_pen = 2
        entries = unit.spec.melee_full if (unit.spec.has_pounce and unit.spec.melee_full) else ((unit.spec.melee_single,) if unit.spec.melee_single else ())
        fl = is_flanking(unit.x, unit.y, target, units, unit.team, unit.uid)
        resolve_attack_rolls(rng, unit, entries, target, atk_mod=2, is_flank=fl)

    elif act.kind == "ranged" and target and unit.spec.ranged_full:
        entries = unit.spec.ranged_full if (dist_moved <= 1 and unit.debuff_turns == 0) else (unit.spec.ranged_single,)
        cov = has_cover(unit.x, unit.y, target.x, target.y)
        resolve_attack_rolls(rng, unit, entries, target, cover=cov)

    elif act.kind == "aoe" and unit.spec.aoe_dmg > 0 and unit.aoe_cd == 0:
        unit.aoe_cd = 3
        cx, cy = act.aoe_center
        if telemetry is not None:
            telemetry["aoe_uses"] += 1
        for u in units:
            if not u.alive or u.uid == unit.uid:
                continue
            if cheb_dist(u.x, u.y, cx, cy) <= 1:
                save_roll = rng.randint(1, 20) + u.spec.ref
                saved = (save_roll >= unit.spec.aoe_dc)
                dmg = unit.spec.aoe_dmg * rng.uniform(0.8, 1.2) * (0.5 if saved else 1.0)
                u.hp = max(0, u.hp - max(1, int(round(dmg))))

    elif act.kind == "control" and target and unit.ctrl_left > 0:
        unit.ctrl_left -= 1
        sv = getattr(target.spec, unit.spec.ctrl_save)
        if telemetry is not None:
            telemetry["ctrl_uses"] += 1
            # Track whether unit targeted the weakest-save enemy!
            enemies_alive = [u for u in units if u.alive and u.team != unit.team]
            min_sv = min(getattr(e.spec, unit.spec.ctrl_save) for e in enemies_alive)
            if sv <= min_sv + 1:
                if unit.spec.int_tier >= 3:
                    telemetry["smart_weak_save_hits"] += 1
                else:
                    telemetry["dumb_weak_save_hits"] += 1
            if unit.spec.int_tier >= 3:
                telemetry["smart_ctrl_total"] += 1
            else:
                telemetry["dumb_ctrl_total"] += 1
        save_roll = rng.randint(1, 20) + sv
        if save_roll < unit.spec.ctrl_dc:
            target.debuff_turns = max(target.debuff_turns, 2)

    elif act.kind == "defend":
        unit.total_def = 4

    # Tick down unit's own end-of-turn conditions
    if unit.debuff_turns > 0:
        unit.debuff_turns -= 1
    if unit.grappled_turns > 0:
        unit.grappled_turns -= 1

def expected_state_after_action(unit: UnitState, act: Action, units: List[UnitState]) -> List[UnitState]:
    """Deterministic expected-value step for fast GOAP / Minimax lookahead (no RNG variance)."""
    new_units = [u.copy() for u in units]
    me = next(u for u in new_units if u.uid == unit.uid)
    me.charge_ac_pen = 0
    me.total_def = 0
    if me.aoe_cd > 0:
        me.aoe_cd -= 1
    if me.spec.fast_heal > 0 and me.alive:
        me.hp = min(me.spec.hp, me.hp + me.spec.fast_heal)

    # Expected AoO damage
    if act.provokes_aoo > 0 and act.kind not in ("disengage", "defend"):
        dist_moved = cheb_dist(me.x, me.y, act.dest[0], act.dest[1])
        for e in new_units:
            if not e.alive or e.team == me.team or e.aoo_left <= 0 or not e.spec.melee_single:
                continue
            prov_move = (dist_moved > 1 and can_melee_reach(e, e.x, e.y, e.aloft, me))
            prov_act = (act.kind in ("ranged", "control") and cheb_dist(e.x, e.y, act.dest[0], act.dest[1]) <= e.spec.reach_sq and (e.aloft == act.aloft))
            if prov_move or prov_act:
                e.aoo_left -= 1
                ed = expected_attack_dmg(e, (e.spec.melee_single,), me)
                me.hp = max(0, me.hp - int(round(ed)))
                if not me.alive:
                    return new_units

    dist_moved = cheb_dist(me.x, me.y, act.dest[0], act.dest[1])
    me.x, me.y = act.dest
    me.aloft = act.aloft
    target = next((u for u in new_units if u.uid == act.target_uid and u.alive), None)

    if act.kind == "full_melee" and target and me.spec.melee_full:
        fl = is_flanking(me.x, me.y, target, new_units, me.team, me.uid)
        ed = expected_attack_dmg(me, me.spec.melee_full, target, is_flank=fl)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "move_melee" and target and me.spec.melee_single:
        fl = is_flanking(me.x, me.y, target, new_units, me.team, me.uid)
        ed = expected_attack_dmg(me, (me.spec.melee_single,), target, is_flank=fl)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "charge" and target:
        me.charge_ac_pen = 2
        entries = me.spec.melee_full if (me.spec.has_pounce and me.spec.melee_full) else ((me.spec.melee_single,) if me.spec.melee_single else ())
        fl = is_flanking(me.x, me.y, target, new_units, me.team, me.uid)
        ed = expected_attack_dmg(me, entries, target, atk_mod=2, is_flank=fl)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "ranged" and target and me.spec.ranged_full:
        entries = me.spec.ranged_full if (dist_moved <= 1 and me.debuff_turns == 0) else (me.spec.ranged_single,)
        cov = has_cover(me.x, me.y, target.x, target.y)
        ed = expected_attack_dmg(me, entries, target, cover=cov)
        target.hp = max(0, target.hp - int(round(ed)))
    elif act.kind == "aoe" and me.spec.aoe_dmg > 0 and me.aoe_cd == 0:
        me.aoe_cd = 3
        cx, cy = act.aoe_center
        for u in new_units:
            if not u.alive or u.uid == me.uid:
                continue
            if cheb_dist(u.x, u.y, cx, cy) <= 1:
                pf = fail_save_prob(me.spec.aoe_dc, u.spec.ref)
                ed = me.spec.aoe_dmg * (pf + 0.5 * (1.0 - pf))
                u.hp = max(0, u.hp - int(round(ed)))
    elif act.kind == "control" and target and me.ctrl_left > 0:
        me.ctrl_left -= 1
        pf = fail_save_prob(me.spec.ctrl_dc, getattr(target.spec, me.spec.ctrl_save))
        if pf >= 0.45:
            target.debuff_turns = max(target.debuff_turns, 2)
    elif act.kind == "defend":
        me.total_def = 4

    if me.debuff_turns > 0:
        me.debuff_turns -= 1
    if me.grappled_turns > 0:
        me.grappled_turns -= 1
    return new_units

def make_telemetry() -> dict:
    return {
        "turns": 0,
        "aoos_taken": 0,
        "flanks": 0,
        "aoe_uses": 0,
        "ctrl_uses": 0,
        "smart_weak_save_hits": 0,
        "smart_ctrl_total": 0,
        "dumb_weak_save_hits": 0,
        "dumb_ctrl_total": 0,
        "mindless_advance": 0,
        "mindless_turns": 0,
        "arch_dist_sum": [0.0] * 6,
        "arch_turns": [0] * 6,
    }

def run_battle(
    team0_specs: List[CreatureSpec],
    team1_specs: List[CreatureSpec],
    policy0,
    policy1,
    seed: int,
    max_rounds: int = 12,
    track_telemetry: bool = False,
) -> Dict[str, Any]:
    """Run one 3v3 PF1e tactical battle and return winner (0, 1, or 0.5 draw), HP ratios, and telemetry."""
    rng = random.Random(seed)
    # Symmetric starting positions across opposite edges
    starts0 = [(1, 2), (1, 5), (1, 7)]
    starts1 = [(8, 7), (8, 4), (8, 2)]

    units: List[UnitState] = []
    uid = 0
    for i, sp in enumerate(team0_specs):
        x, y = starts0[i % len(starts0)]
        units.append(UnitState(uid=uid, team=0, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1
    for i, sp in enumerate(team1_specs):
        x, y = starts1[i % len(starts1)]
        units.append(UnitState(uid=uid, team=1, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1

    # Roll initiative once (deterministic from seed)
    init_order = sorted(
        units,
        key=lambda u: (rng.randint(1, 20) + u.spec.init_mod, u.spec.init_mod, -u.uid),
        reverse=True,
    )
    order_uids = [u.uid for u in init_order]
    tel0 = make_telemetry() if track_telemetry else None
    tel1 = make_telemetry() if track_telemetry else None

    for rnd in range(max_rounds):
        for u in units:
            u.aoo_left = 1
        for uid_turn in order_uids:
            u = units[uid_turn]
            if not u.alive:
                continue
            alive0 = any(x.alive for x in units if x.team == 0)
            alive1 = any(x.alive for x in units if x.team == 1)
            if not alive0 or not alive1:
                break
            pol = policy0 if u.team == 0 else policy1
            act = pol.choose_action(u, units)
            apply_action(rng, u, act, units, telemetry=(tel0 if u.team == 0 else tel1))
        alive0 = any(x.alive for x in units if x.team == 0)
        alive1 = any(x.alive for x in units if x.team == 1)
        if not alive0 or not alive1:
            break

    hp0 = sum(u.hp for u in units if u.team == 0) / sum(u.spec.hp for u in units if u.team == 0)
    hp1 = sum(u.hp for u in units if u.team == 1) / sum(u.spec.hp for u in units if u.team == 1)
    alive0_n = sum(1 for u in units if u.team == 0 and u.alive)
    alive1_n = sum(1 for u in units if u.team == 1 and u.alive)
    if alive0_n > 0 and alive1_n == 0:
        score0 = 1.0
    elif alive1_n > 0 and alive0_n == 0:
        score0 = 0.0
    elif abs(hp0 - hp1) < 0.03:
        score0 = 0.5
    else:
        score0 = 1.0 if hp0 > hp1 else 0.0

    return {
        "score0": score0,
        "hp0": hp0,
        "hp1": hp1,
        "rounds": rnd + 1,
        "tel0": tel0,
        "tel1": tel1,
    }

if __name__ == "__main__":
    import time
    pool = load_bestiary_pool(4.0, 7.0)
    print(f"Loaded {len(pool)} land/flying CR 4-7 Bestiary creatures.")
    class RandomBot:
        def choose_action(self, u, units):
            acts = generate_actions(u, units)
            return acts[0]
    t0 = time.perf_counter()
    for s in range(100):
        r = random.Random(s)
        squad0 = r.sample(pool, 3)
        squad1 = r.sample(pool, 3)
        run_battle(squad0, squad1, RandomBot(), RandomBot(), seed=s)
    dt = time.perf_counter() - t0
    print(f"Smoke test: 100 battles in {dt:.2f}s ({100/dt:.0f} battles/sec)")
