#!/usr/bin/env python3
"""Procedural Encounter Director, Tactical Arena Templates, and Bestiary Pool."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from engine.pf1_ingest import load_bestiary_v2
from engine.spatial import BattleMap
from engine.types import ControlSpec, CreatureV2
from pf1_sys.adventuring_day import DungeonTrap
from pf1_sys.roguelike.models import ACT_DEFINITIONS, NodeType
from pf1_sys.rules_compiler import PF1SystemIndex, apply_template

# Official PF1e CR -> XP Table (CRB p. 398)
CR_XP_TABLE: Dict[int, int] = {
    1: 400, 2: 600, 3: 800, 4: 1200, 5: 1600, 6: 2400, 7: 3200,
    8: 4800, 9: 6400, 10: 9600, 11: 12800, 12: 19200, 13: 25600,
    14: 38400, 15: 51200, 16: 76800, 17: 102400,
}

ELITE_TEMPLATES: Tuple[str, ...] = (
    "Advanced (Quick)",
    "Fiendish",
    "Giant (Quick)",
    "Entropic",
    "Resolute",
)


def build_tactical_arena(template: str, party_size: int) -> BattleMap:
    """Build a 14x14 (3-5 PCs) or 16x16 (6-8 PCs) tactical BattleMap from 6 arena archetypes."""
    dim = 16 if party_size >= 6 else 14
    mid = dim // 2
    walls: Set[Tuple[int, int]] = set()
    objectives: Dict[Tuple[int, int], float] = {(mid, mid): 2.5}

    if template == "pillared_hall":
        walls = {
            (mid - 2, 3), (mid - 2, 4),
            (mid + 1, 3), (mid + 1, 4),
            (mid - 2, dim - 5), (mid - 2, dim - 4),
            (mid + 1, dim - 5), (mid + 1, dim - 4),
        }
    elif template == "chokepoint_bridge":
        # Central wall with two 3-square tactical crossings (prevents total blockage for Huge creatures)
        for y in range(dim):
            if y in (mid - 1, mid, mid + 1, 2, dim - 3):
                continue
            walls.add((mid, y))
        objectives = {(mid, mid): 4.0}
    elif template == "flanking_courtyard":
        walls = {
            (mid - 1, mid - 1), (mid, mid - 1),
            (mid - 1, mid), (mid, mid),
        }
        objectives = {(mid, mid - 2): 2.5, (mid, mid + 2): 2.5}
    elif template == "asymmetric_lair":
        walls = {
            (mid - 2, 2), (mid - 2, 3), (mid - 2, 4),
            (mid + 2, dim - 5), (mid + 2, dim - 4), (mid + 2, dim - 3),
            (mid, mid - 2), (mid, mid + 2),
        }
    elif template == "ruined_sanctum":
        walls = {
            (mid - 3, mid - 3), (mid - 2, mid - 3),
            (mid + 2, mid - 3), (mid + 3, mid - 3),
            (mid - 3, mid + 3), (mid - 2, mid + 3),
            (mid + 2, mid + 3), (mid + 3, mid + 3),
        }
        objectives = {(mid, mid): 3.5, (mid - 1, mid): 3.0}
    else:  # open_sky_arena
        walls = {(mid - 2, 2), (mid + 2, dim - 3)}
        objectives = {(mid, mid): 3.0}

    return BattleMap(dim, dim, walls=walls, objectives=objectives)


class EncounterDirector:
    """Data-driven PF1e Encounter Director over the full Bestiary (2,900+ creatures) + 198 templates."""

    def __init__(
        self,
        bestiary: Optional[Dict[str, CreatureV2]] = None,
        sys_index: Optional[PF1SystemIndex] = None,
    ) -> None:
        self.bestiary: Dict[str, CreatureV2] = bestiary if bestiary is not None else load_bestiary_v2()
        self.sys_index: PF1SystemIndex = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
        # Filter playable tactical combat creatures (valid HP, attacks/spells, CR 1..16, non-aquatic-only)
        self.pool: List[CreatureV2] = []
        for c in self.bestiary.values():
            if not (1.0 <= c.cr <= 16.0):
                continue
            if "mythic" in c.name.lower():
                continue
            if c.hp < 10 or c.footprint > 3:
                continue
            if c.land_sq <= 0 and c.fly_sq <= 0:
                continue
            if not (c.melee_single or c.ranged_single or c.aoes):
                continue
            self.pool.append(c)
        self.pool.sort(key=lambda x: (x.cr, x.name))
        self.trap_pool: List[Dict[str, Any]] = sorted(self.sys_index.traps, key=lambda t: t["cr"])

    def _enhance_enemy_tactics(self, c: CreatureV2, is_elite_or_boss: bool, act_num: int) -> CreatureV2:
        """Ensure intelligent high-CR enemy casters/bruisers leverage refined tactical capabilities cleanly."""
        ctrls = list(c.controls)
        feats = list(c.feats)
        tags = set(c.tags)
        changed = False

        # Act 2-3 Elite/Boss intelligent casters gain Dispel Magic if CR >= 7 and none present
        has_spells = bool(c.aoes or c.controls or c.buffs or c.heals)
        if is_elite_or_boss and act_num >= 2 and c.int_tier >= 3 and has_spells and c.cr >= 7.0:
            if not any(x.effect == "dispel" for x in ctrls):
                is_gr = c.cr >= 11.0
                ctrls.append(
                    ControlSpec(
                        name="Greater Dispel Magic" if is_gr else "Dispel Magic",
                        range_sq=20,
                        dc=0,
                        save_type="none",
                        effect="dispel",
                        duration=0,
                        is_spell=True,
                        subject_to_sr=False,
                        is_mind_affecting=False,
                        uses=1,
                        spell_level=6 if is_gr else 3,
                    )
                )
                changed = True

        # Ensure bruisers with Grab / Trip / high CR melee have Improved Trip or Improved Grapple tags when iconic
        if is_elite_or_boss and c.has_grab and not any("improved grapple" in f.lower() for f in feats):
            feats.append("Improved Grapple")
            changed = True
        if is_elite_or_boss and c.has_trip and not any("improved trip" in f.lower() for f in feats):
            feats.append("Improved Trip")
            changed = True

        if not changed:
            return c
        return replace(c, controls=tuple(ctrls), feats=tuple(feats), tags=frozenset(tags))

    def _pick_creatures(
        self,
        target_cr: float,
        biome_tags: Sequence[str],
        rng: np.random.Generator,
        *,
        exclude_names: Set[str],
        prefer_boss_style: bool = False,
        prefer_support: bool = False,
    ) -> CreatureV2:
        bio = set(biome_tags)
        cands = [
            c for c in self.pool
            if abs(c.cr - target_cr) <= 1.0 and c.name not in exclude_names
        ]
        if not cands:
            cands = [c for c in self.pool if abs(c.cr - target_cr) <= 2.0]
        if not cands:
            cands = [min(self.pool, key=lambda c: abs(c.cr - target_cr))]

        # Weight biome match, tactical richness (spells/reach/fly/grab/trip), and role
        weights = np.ones(len(cands), dtype=float)
        for i, c in enumerate(cands):
            if c.ctype in bio:
                weights[i] *= 2.2
            if prefer_boss_style and (c.aoes or c.controls or c.fly_sq > 0 or c.reach_sq >= 2 or c.has_grab):
                weights[i] *= 2.5
            if prefer_support and (c.controls or c.heals or c.buffs or c.ranged_single):
                weights[i] *= 2.4
            if c.cr == round(target_cr):
                weights[i] *= 1.3
        weights /= float(np.sum(weights))
        pick_i = int(rng.choice(len(cands), p=weights))
        return cands[pick_i]

    def build_encounter(
        self,
        *,
        act_num: int,
        node_type: NodeType,
        effective_apl: float,
        party_size: int,
        cr_offset: float,
        rng: np.random.Generator,
        used_boss_names: Set[str],
    ) -> Tuple[List[CreatureV2], float, List[DungeonTrap]]:
        """Build a balanced, multi-body PF1e encounter scaled for 3-8 players using CRB XP budgets.

        Returns `(enemy_specs, encounter_cr, traps)`.
        """
        act_meta = ACT_DEFINITIONS[max(0, min(len(ACT_DEFINITIONS) - 1, act_num - 1))]
        biome = act_meta["biome_tags"]
        target_enc_cr = max(2.0, min(16.0, effective_apl + cr_offset))

        enemies: List[CreatureV2] = []
        traps: List[DungeonTrap] = []

        if node_type == NodeType.BOSS:
            # Centerpiece Act Boss + bodyguards for larger parties (5-8 PCs) so action economy stays lethal!
            if party_size >= 6:
                boss_cr = max(3.0, target_enc_cr - 1.0)
                guard_cr = max(2.0, boss_cr - 2.5)
                boss = self._pick_creatures(boss_cr, biome, rng, exclude_names=used_boss_names, prefer_boss_style=True)
                used_boss_names.add(boss.name)
                if act_num >= 2 and self.sys_index.lookup_template("Advanced (Quick)"):
                    boss = apply_template(boss, "Advanced (Quick)", self.sys_index)
                boss = self._enhance_enemy_tactics(boss, is_elite_or_boss=True, act_num=act_num)
                guard = self._pick_creatures(guard_cr, biome, rng, exclude_names={boss.name}, prefer_support=True)
                guard = self._enhance_enemy_tactics(guard, is_elite_or_boss=False, act_num=act_num)
                n_guards = 3 if party_size >= 8 else 2
                enemies = [boss] + [guard] * n_guards
            else:
                boss_cr = max(3.0, target_enc_cr - (0.5 if party_size >= 4 else 0.0))
                boss = self._pick_creatures(boss_cr, biome, rng, exclude_names=used_boss_names, prefer_boss_style=True)
                used_boss_names.add(boss.name)
                if party_size >= 4 and self.sys_index.lookup_template("Advanced (Quick)"):
                    boss = apply_template(boss, "Advanced (Quick)", self.sys_index)
                boss = self._enhance_enemy_tactics(boss, is_elite_or_boss=True, act_num=act_num)
                if party_size >= 5:
                    aide = self._pick_creatures(max(2.0, boss_cr - 3.0), biome, rng, exclude_names={boss.name}, prefer_support=True)
                    enemies = [boss, aide]
                else:
                    enemies = [boss]

        elif node_type == NodeType.ELITE:
            # Templated Elite leader + flank/support squad (scales 2..5 creatures across 3..8 PCs!)
            tpl = str(ELITE_TEMPLATES[int(rng.integers(0, len(ELITE_TEMPLATES)))])
            lead_cr = max(2.0, target_enc_cr - (2.0 if party_size >= 6 else 1.5))
            lead = self._pick_creatures(lead_cr, biome, rng, exclude_names=set(), prefer_boss_style=True)
            if self.sys_index.lookup_template(tpl):
                lead = apply_template(lead, tpl, self.sys_index)
            lead = self._enhance_enemy_tactics(lead, is_elite_or_boss=True, act_num=act_num)
            minion_cr = max(1.0, lead_cr - 1.5)
            minion = self._pick_creatures(minion_cr, biome, rng, exclude_names={lead.name}, prefer_support=(act_num >= 2))
            n_minions = 1 if party_size <= 3 else (2 if party_size <= 5 else (3 if party_size <= 7 else 4))
            enemies = [lead] + [minion] * n_minions

        elif node_type == NodeType.TRAP_EVENT:
            # 1-2 real PF1e Traps/Haunts + light guardian squad
            tr = self.pick_trap(target_enc_cr - 0.5, rng)
            if tr is not None:
                traps.append(tr)
            if act_num >= 2 and int(rng.integers(0, 2)) == 0:
                tr2 = self.pick_trap(target_enc_cr - 1.0, rng)
                if tr2 is not None and (not traps or tr2.name != traps[0].name):
                    traps.append(tr2)
            # Guardians (~CR - 1.5)
            g_cr = max(1.0, target_enc_cr - 2.0)
            g_mon = self._pick_creatures(g_cr, biome, rng, exclude_names=set())
            cnt = 2 if party_size <= 5 else 3
            enemies = [g_mon] * cnt

        else:  # SKIRMISH
            # Balanced multi-creature skirmish squad (2..5 enemies scaled by party size)
            n_foes = 2 if party_size <= 3 else (3 if party_size <= 5 else (4 if party_size <= 7 else 5))
            cr_shift = 2.0 if n_foes == 2 else (3.0 if n_foes == 3 else 4.0)
            base_cr = max(1.0, target_enc_cr - cr_shift)
            front = self._pick_creatures(base_cr, biome, rng, exclude_names=set())
            if n_foes >= 3:
                supp = self._pick_creatures(base_cr, biome, rng, exclude_names={front.name}, prefer_support=True)
                enemies = [front] * (n_foes - 1) + [supp]
            else:
                enemies = [front] * n_foes

        return enemies, round(target_enc_cr, 1), traps

    def pick_trap(self, target_cr: float, rng: np.random.Generator) -> Optional[DungeonTrap]:
        if not self.trap_pool:
            return None
        cands = [t for t in self.trap_pool if abs(t["cr"] - target_cr) <= 2.5]
        if not cands:
            cands = self.trap_pool
        t = cands[int(rng.integers(0, len(cands)))]
        return DungeonTrap(
            name=t["name"],
            x=6,
            y=6,
            cr=float(t["cr"]),
            perception_dc=int(t["perception_dc"]),
            save_dc=int(t["save_dc"]),
            save_type=str(t["save_type"]),
            dmg=float(t["dmg"]),
            dmg_type=str(t["dmg_type"]),
            is_haunt=bool(t["is_haunt"]),
        )
